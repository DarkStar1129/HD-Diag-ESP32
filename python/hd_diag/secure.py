# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Security functions, ported from the firmware (bcm_special.cpp, routes_tools.cpp, ecm_special.cpp and the
module VIN helpers): the BCM anti-theft PIN, key-fob assignment, auto-arm, TPMS sensor IDs; ECM / security-module
pairing; and VIN (identity) writes.

These act on the bike's theft protection and identity, so every one of them is gated behind a disclaimer that
the operator must accept first (DISCLAIMER below). Pass ``accepted=True`` only once the operator has agreed; the
CLI asks for it, the GUI shows a dialog. Without it every operation raises DisclaimerNotAccepted and touches
nothing.

    sec = BcmSecurity(client, accepted=True)
    sec.pin_read()                                  # the 5-digit anti-theft PIN (DID 0x0141)
    sec.fob_assign(1, "0102030405060708090A0B0C")   # write + activate key-fob slot 1
    pair = EcmPairing(client, accepted=True); pair.run()
    vin = Identity(client, "ABS", accepted=True); vin.write_vin("1HD1KEL10FB600000")

Reads and writes are retried over a flaky link, every write is read back and the old value is put back if the
check fails, and each operation returns the module to its default session. Broadcast CAN frame 0x532 ("Pin Code")
is never decoded or displayed (MASKED_CAN_IDS); the PIN only ever comes from the secured DID 0x0141 read.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from . import special
from .ecu_session import EcuSession, Refused, nrc_text
from .uds import NegativeResponse, UdsError

# Shown and accepted before any security function (exact wording required by the project).
DISCLAIMER = ("Only use this on a motorcycle you legally own or have the owner's direct consent to work on. "
              "By clicking Accept you take full legal responsibility for its use.")

# Broadcast CAN frames that must never be decoded or shown. 0x532 carries the anti-theft "Pin Code" in the
# clear; the PIN is only ever read through the secured DID 0x0141, never from this frame.
MASKED_CAN_IDS = frozenset({0x532})

READ_TRIES = 6                 # 0x22 reads are idempotent; the WiFi CAN bridge drops frames, so retry often
PIN_DID = 0x0141               # anti-theft PIN block (6 bytes: 5 digits 1-9 + a 0x00)
PIN_DIGITS = 5
FOB_DIDS = {1: 0x0170, 2: 0x0173}          # key-fob serial per slot
FOB_ACTIVATE_BIT = {1: 0x08, 2: 0x10}      # cumulative activation bits
FOB_FLAG_DID = 0x0178
FOB_ROUTINE_DID = 0x3101                    # 2F 31 01 <ctl>: routine start / activate
FOB_STATUS_DIDS = (0x0200, 0x0203)
FOB_SERIAL_LEN = 12
AUTO_ARM_DID = 0x0138
AUTO_ARM_MASK = 0x02
TPMS_STATUS_DID = 0x013C
TPMS_SENSOR_DIDS = {"front": 0x0189, "rear": 0x018A}
TPMS_SENSOR_LEN = 4
PIN_LABEL = "Anti-theft PIN"


def mask_can_id(can_id: int) -> bool:
    """True if a raw frame with this arbitration ID must not be decoded or displayed."""
    return can_id in MASKED_CAN_IDS


class SecurityRefused(Refused):
    """A security function did not run (the message says why)."""


class DisclaimerNotAccepted(SecurityRefused):
    """A security function was called without the operator accepting the disclaimer."""


def _hex_bytes(text: str, length: int) -> bytes | None:
    """Parse `length` bytes of hex, accepting separators (- : space). None if it is not exactly that."""
    cleaned = text.replace("-", "").replace(":", "").replace(" ", "")
    if len(cleaned) != 2 * length:
        return None
    try:
        return bytes.fromhex(cleaned)
    except ValueError:
        return None


class _SecureBase(EcuSession):
    refused = SecurityRefused

    def __init__(self, client, module: str, accepted: bool, clock: Callable[[], float] = time.monotonic):
        super().__init__(client, module, clock)
        self.accepted = accepted

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._end_session()

    def _gate(self) -> None:
        if not self.accepted:
            raise DisclaimerNotAccepted(self._say("The safety disclaimer has not been accepted"))

    def _read_retry(self, did: int, what: str, min_len: int = 1) -> bytes:
        reply = None
        for attempt in range(READ_TRIES):
            try:
                reply = self.client.read_did(self.module, did)
                break
            except NegativeResponse as exc:
                raise self._refuse(f"{what}: {self.name} rejected the read - {nrc_text(exc.nrc)} "
                                   f"(NRC 0x{exc.nrc:02X})") from None
            except UdsError:
                continue
        if reply is None:
            raise self._refuse(f"{what}: no response from the {self.name} after {READ_TRIES} tries")
        self._last_tx = self.clock()
        if len(reply) < min_len:
            raise self._refuse(f"{what}: {self.name} answer too short")
        return reply

    def _write(self, did: int, data: bytes, what: str) -> None:
        try:
            self.client.request(self.module, bytes((0x2E, did >> 8, did & 0xFF)) + data)
        except NegativeResponse as exc:
            raise self._refuse(f"{what} refused: {nrc_text(exc.nrc)} (NRC 0x{exc.nrc:02X})") from None
        except UdsError:
            raise self._refuse(f"{what}: no response from the {self.name} to the write") from None
        self._last_tx = self.clock()

    def _secured(self):
        """Open the extended session and unlock; close on any failure."""
        try:
            self._open_secured()
        except Refused:
            self._end_session()
            raise


@dataclass(frozen=True)
class FobStatus:
    status: str                 # DID 0x0203 payload, hex
    fob1: str                   # slot serials, hex ("" if the read failed)
    fob2: str


@dataclass(frozen=True)
class TpmsSensors:
    front: str
    rear: str


class BcmSecurity(_SecureBase):
    """BCM (0x7E2) theft-protection functions: the anti-theft PIN, key-fob assignment, auto-arm, TPMS sensor IDs."""

    def __init__(self, client, *, accepted: bool = False, clock: Callable[[], float] = time.monotonic):
        super().__init__(client, "BCM", accepted, clock)
        self._pin_backup: bytes | None = None
        self._auto_arm_backup: int | None = None

    # ---- anti-theft PIN (DID 0x0141) --------------------------------------------------------------------------
    @staticmethod
    def _decode_pin(block: bytes) -> str:
        out = []
        for b in block[:PIN_DIGITS]:
            out.append(chr(ord("0") + b) if b <= 9 else (chr(b) if 0x20 <= b < 0x7F else "?"))
        return "".join(out)

    def pin_read(self) -> str:
        self._gate()
        try:
            self._secured()
            block = self._read_retry(PIN_DID, PIN_LABEL, PIN_DIGITS + 1)
        finally:
            self._end_session()
        if self._pin_backup is None:
            self._pin_backup = bytes(block[:PIN_DIGITS + 1])
        pin = self._decode_pin(block)
        self._say(f"{PIN_LABEL}: {pin}")
        return pin

    def pin_write(self, digits: str) -> str:
        """Each digit must be 1-9 (0 is never a valid PIN digit), caught before anything is sent."""
        self._gate()
        if len(digits) != PIN_DIGITS:
            raise self._refuse(f"{PIN_LABEL}: enter exactly {PIN_DIGITS} digits")
        if any(c < "1" or c > "9" for c in digits):
            raise self._refuse("Input number is out of range, valid range is 1 - 9")
        new_block = bytes(ord(c) - ord("0") for c in digits) + b"\x00"
        try:
            self._secured()
            current = self._read_retry(PIN_DID, PIN_LABEL, PIN_DIGITS + 1)[:PIN_DIGITS + 1]
            if self._pin_backup is None:
                self._pin_backup = bytes(current)
            self._write(PIN_DID, new_block, PIN_LABEL)
            check = self._read_retry(PIN_DID, PIN_LABEL, PIN_DIGITS + 1)[:PIN_DIGITS + 1]
            if check != new_block:
                try:
                    self._write(PIN_DID, bytes(current), PIN_LABEL)
                except SecurityRefused:
                    pass
                raise self._refuse(f"{PIN_LABEL}: verification failed - previous value written back")
        finally:
            self._end_session()
        self._say(f"{PIN_LABEL} was changed to {digits}")
        return digits

    def pin_restore(self) -> str:
        self._gate()
        if self._pin_backup is None:
            raise self._refuse(f"{PIN_LABEL}: nothing to restore - read the value first")
        try:
            self._secured()
            current = self._read_retry(PIN_DID, PIN_LABEL, PIN_DIGITS + 1)[:PIN_DIGITS + 1]
            if current != self._pin_backup:
                self._write(PIN_DID, self._pin_backup, PIN_LABEL)
        finally:
            self._end_session()
        return self._say(f"{PIN_LABEL}: original value restored")

    # ---- key fobs ---------------------------------------------------------------------------------------------
    def fob_status(self) -> FobStatus:
        self._gate()
        try:
            self._secured()
            status = self._read_retry(FOB_STATUS_DIDS[1], "FOB status").hex().upper()
            fob1 = self._slot_serial(1)
            fob2 = self._slot_serial(2)
        finally:
            self._end_session()
        self._say(f"Key fobs read (1: {fob1 or '-'}, 2: {fob2 or '-'})")
        return FobStatus(status, fob1, fob2)

    def _slot_serial(self, slot: int) -> str:
        try:
            return self._read_retry(FOB_DIDS[slot], f"FOB {slot} serial").hex().upper()
        except SecurityRefused:
            return ""

    def fob_assign(self, slot: int, serial_hex: str) -> str:
        """Write and RF-activate a key fob into a slot. Success needs both the serial write and the activate
        routine to answer positively - the serial alone is stored even with no fob present; activation is the RF
        handshake, so the fob must stay in antenna range through it (firmware routes_tools.cpp fob_write)."""
        self._gate()
        if slot not in FOB_DIDS:
            raise self._refuse("Key fob slot must be 1 or 2")
        serial = _hex_bytes(serial_hex, FOB_SERIAL_LEN)
        if serial is None:
            raise self._refuse(f"Key fob serial must be {FOB_SERIAL_LEN} hex bytes "
                               f"({2 * FOB_SERIAL_LEN} hex digits)")
        try:
            self._secured()
            self._fob_flag(0x00)                                       # clear the programming flag
            self._write(FOB_DIDS[slot], serial, f"FOB {slot} serial")
            self._read_retry(FOB_STATUS_DIDS[0], "FOB status")
            self._routine(0x01)                                       # routine start
            self._fob_flag(0x01)                                      # set the programming flag
            try:
                self._routine(FOB_ACTIVATE_BIT[slot])                # activate this slot (RF handshake)
            except SecurityRefused as exc:
                raise self._refuse(f"FOB activation failed - hold the fob within antenna range through "
                                   f"activation and check its battery ({exc})") from None
            self._read_retry(FOB_STATUS_DIDS[1], "FOB status")
            self._fob_flag(0x00)                                      # finalize: clear the flag again
            written = self._slot_serial(slot)
        finally:
            self._end_session()
        self._say(f"New key fob assigned to slot {slot}")
        return written

    def _fob_flag(self, value: int) -> None:
        self._write(FOB_FLAG_DID, bytes((value,)), "FOB flag")
        try:
            self._read_retry(FOB_FLAG_DID, "FOB flag")
        except SecurityRefused:
            pass

    def _routine(self, control: int) -> None:
        request = bytes((0x2F, FOB_ROUTINE_DID >> 8, FOB_ROUTINE_DID & 0xFF, control))
        try:
            self.client.request(self.module, request)
        except NegativeResponse as exc:
            raise self._refuse(f"routine 2F 31 01 {control:02X} rejected: {nrc_text(exc.nrc)} "
                               f"(NRC 0x{exc.nrc:02X})") from None
        except UdsError:
            raise self._refuse(f"routine 2F 31 01 {control:02X}: no response from the {self.name}") from None
        self._last_tx = self.clock()

    # ---- auto-arm (DID 0x0138 bit 0x02) -----------------------------------------------------------------------
    def auto_arm_read(self) -> bool:
        self._gate()
        try:
            self._secured()
            block = self._read_retry(AUTO_ARM_DID, "Auto-arm")
        finally:
            self._end_session()
        enabled = bool(block[0] & AUTO_ARM_MASK)
        if self._auto_arm_backup is None:
            self._auto_arm_backup = block[0]
        self._say(f"Auto-arm is {'enabled' if enabled else 'disabled'}")
        return enabled

    def auto_arm_set(self, enable: bool) -> str:
        self._gate()
        word = "enabled" if enable else "disabled"
        try:
            self._secured()
            block = self._read_retry(AUTO_ARM_DID, "Auto-arm")
            current = block[0]
            if self._auto_arm_backup is None:
                self._auto_arm_backup = current
            new = current | AUTO_ARM_MASK if enable else current & ~AUTO_ARM_MASK & 0xFF
            if new == current:
                self._end_session()
                return self._say(f"Auto-arm is already {word} - nothing written")
            self._write(AUTO_ARM_DID, bytes((new,)), "Auto-arm")
            check = self._read_retry(AUTO_ARM_DID, "Auto-arm")[0]
            if bool(check & AUTO_ARM_MASK) != enable:
                try:
                    self._write(AUTO_ARM_DID, bytes((current,)), "Auto-arm")
                except SecurityRefused:
                    pass
                raise self._refuse("Auto-arm: verification failed - previous value written back")
        finally:
            self._end_session()
        return self._say(f"Auto-arm {word}")

    def auto_arm_restore(self) -> str:
        self._gate()
        if self._auto_arm_backup is None:
            raise self._refuse("Auto-arm: nothing to restore - read the value first")
        try:
            self._secured()
            current = self._read_retry(AUTO_ARM_DID, "Auto-arm")[0]
            want = self._auto_arm_backup
            if (current & AUTO_ARM_MASK) != (want & AUTO_ARM_MASK):
                self._write(AUTO_ARM_DID, bytes((current & ~AUTO_ARM_MASK | want & AUTO_ARM_MASK,)), "Auto-arm")
        finally:
            self._end_session()
        return self._say("Auto-arm: original value restored")

    # ---- TPMS -------------------------------------------------------------------------------------------------
    def tpms_status_read(self) -> int:
        """Tire-pressure sensor status byte (DID 0x013C). Read-only: the write encoding is unverified."""
        self._gate()
        try:
            self._secured()
            byte = self._read_retry(TPMS_STATUS_DID, "TPMS status")[0]
        finally:
            self._end_session()
        self._say(f"TPMS status byte 0x{byte:02X}")
        return byte

    def tpms_sensor_read(self) -> TpmsSensors:
        self._gate()
        try:
            self._secured()
            front = self._read_retry(TPMS_SENSOR_DIDS["front"], "Front sensor ID", TPMS_SENSOR_LEN)
            rear = self._read_retry(TPMS_SENSOR_DIDS["rear"], "Rear sensor ID", TPMS_SENSOR_LEN)
        finally:
            self._end_session()
        sensors = TpmsSensors(self._fmt_id(front), self._fmt_id(rear))
        self._say(f"TPMS sensor IDs read (front {sensors.front}, rear {sensors.rear})")
        return sensors

    @staticmethod
    def _fmt_id(data: bytes) -> str:
        return "-".join(f"{b:02X}" for b in data[:TPMS_SENSOR_LEN])

    def tpms_sensor_write(self, front_hex: str, rear_hex: str, confirmed: bool = False) -> TpmsSensors:
        self._gate()
        if not confirmed:
            raise self._refuse("Confirmation required - this changes the vehicle's assigned TPMS sensor IDs")
        front = _hex_bytes(front_hex, TPMS_SENSOR_LEN)
        rear = _hex_bytes(rear_hex, TPMS_SENSOR_LEN)
        if front is None or rear is None:
            raise self._refuse(f"Sensor ID must be {TPMS_SENSOR_LEN} hex byte pairs (e.g. AA-BB-CC-DD)")
        try:
            self._secured()
            self._write(TPMS_SENSOR_DIDS["front"], front, "Front sensor ID")
            self._write(TPMS_SENSOR_DIDS["rear"], rear, "Rear sensor ID")
        finally:
            self._end_session()
        sensors = TpmsSensors(self._fmt_id(front), self._fmt_id(rear))
        self._say(f"TPMS sensor IDs written (front {sensors.front}, rear {sensors.rear})")
        return sensors


# ---- ECM / security-module pairing ------------------------------------------------------------------------------
@lru_cache(maxsize=None)
def _pair_delay_ms() -> int:
    for profile in special.profiles():
        kind = profile.first("pair")
        if kind is not None:
            return kind.delay_ms
    return 600


class EcmPairing(_SecureBase):
    """Security-module (password-learn) pairing after an ECM or security-module replacement.

    The firmware broadcasts the clear-DTC and session frames functionally (0x7DF) so every module follows; the
    laptop port drives the ECM (0x7E0) directly - clear DTCs, extended session, security access, wait, default
    session - which performs the ECM's own password learn (ecm_special.cpp ECMS_PAIR)."""

    def __init__(self, client, *, accepted: bool = False, clock: Callable[[], float] = time.monotonic):
        super().__init__(client, "ECM", accepted, clock)

    def run(self) -> str:
        self._gate()
        try:
            self._ensure_session()
            self._send(b"\x14\xFF\xFF\xFF")                 # clear DTCs (ignored if refused, as in the firmware)
            self.unlock()
            time.sleep(_pair_delay_ms() / 1000)
        except Refused:
            self._end_session()
            raise
        self._end_session()
        return self._say("Pairing sequence sent - attempt a normal start one time")


# ---- VIN / identity writes --------------------------------------------------------------------------------------
VIN_DIDS = (0xF1EF, 0xF190)        # EcuInfo::vinDid(): F1EF, then F190 (ECM: F1EF only)
VIN_LENGTH = 17


class Identity(_SecureBase):
    """VIN (identity) read / write for a module (ABS, SPEEDO or RADIO). The DID is the one that returns a VIN
    (F1EF, else F190 - the ECM only uses F1EF), as EcuInfo::vinDid() resolves it."""

    def __init__(self, client, module: str, *, accepted: bool = False, clock: Callable[[], float] = time.monotonic):
        super().__init__(client, module, accepted, clock)
        self._did: int | None = None

    def _vin_did(self) -> int:
        if self._did is not None:
            return self._did
        dids = VIN_DIDS[:1] if self.name == "ECM" else VIN_DIDS
        for did in dids:
            try:
                data = self.client.read_did(self.module, did)
            except UdsError:
                continue
            if len(data) >= VIN_LENGTH:
                self._did = did
                return did
        self._did = dids[0]
        return self._did

    @staticmethod
    def _text(data: bytes) -> str:
        return "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in data[:VIN_LENGTH])

    def read_vin(self) -> str:
        self._gate()
        did = self._vin_did()
        try:
            self._ensure_session()
            data = self._read_retry(did, "VIN read", VIN_LENGTH)
        finally:
            self._end_session()
        vin = self._text(data)
        self._say(f"Current VIN: {vin}")
        return vin

    def write_vin(self, vin: str) -> str:
        self._gate()
        if len(vin) != VIN_LENGTH:
            raise self._refuse(f"VIN must be exactly {VIN_LENGTH} characters (got {len(vin)})")
        if not all(0x20 <= ord(c) < 0x7F for c in vin):
            raise self._refuse("VIN must be printable ASCII")
        did = self._vin_did()
        try:
            self._secured()
            self._write(did, vin.encode("ascii"), "VIN write")
            try:
                verified = self._text(self._read_retry(did, "VIN read", VIN_LENGTH)) == vin
            except SecurityRefused:
                verified = False
        finally:
            self._end_session()
        if verified:
            return self._say(f"VIN written and verified: {vin}")
        return self._say(f"VIN write sent, but could not be verified on read-back - check the {self.name}: {vin}")


# ---- speedometer identity blocks (DID 0x0157 / 0x0158) -----------------------------------------------------------
ID_BLOCK_DIDS = (0x0157, 0x0158)
ID_BLOCK_MIN = 12                  # SpdoSpecial::readIdBlocks(): readHexBlock(did, 12, ...)
ID_BLOCK_MAX = 64                  # CFG_MAX_BLOCK


class SpeedoIdBlocks(_SecureBase):
    """The speedometer's identity / configuration blocks 0157 and 0158 (spdo_special.cpp readIdBlocks /
    writeIdBlocks): read both so they can be saved, and typed back in after a speedometer pairing."""

    def __init__(self, client, *, accepted: bool = False, clock: Callable[[], float] = time.monotonic):
        super().__init__(client, "SPEEDO", accepted, clock)

    def read(self) -> tuple[str, str]:
        self._gate()
        try:
            self._ensure_session()
            blocks = tuple(self._read_retry(did, f"DID 0x{did:04X}", ID_BLOCK_MIN).hex().upper()
                           for did in ID_BLOCK_DIDS)
        finally:
            self._end_session()
        self._say("Identity blocks read OK")
        return blocks

    def write(self, blk157: str, blk158: str) -> str:
        self._gate()
        data = []
        for did, text in zip(ID_BLOCK_DIDS, (blk157, blk158)):
            text = text.strip()
            block = _hex_bytes(text, len(text) // 2) if text and len(text) % 2 == 0 else None
            if block is None or len(block) > ID_BLOCK_MAX:
                raise self._refuse(f"DID 0x{did:04X}: invalid hex data (expected an even number of hex digits)")
            data.append((did, block))
        try:
            self._secured()
            for did, block in data:
                self._write(did, block, f"DID 0x{did:04X} write")
                if self._read_retry(did, f"DID 0x{did:04X}")[:len(block)] != block:
                    raise self._refuse(f"DID 0x{did:04X}: written, but the read-back does not match")
        finally:
            self._end_session()
        return self._say("DID 0x0157 written and verified / DID 0x0158 written and verified")
