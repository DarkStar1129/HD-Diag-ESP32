# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Configuration options: the BCM, speedometer and radio option lists and the hand controls' cruise / push-to-talk
side, ported from the firmware (bcm_special.cpp, cfg_special.cpp, lhc_special.cpp / rhc_special.cpp).

    cfg = ModuleConfig(client, "SPEEDO")
    cfg.identify()                              # picks the option set (the radio has two generations)
    state = cfg.read("odometer_unit")           # -> ConfigState(option=0, text="mile", ...)
    cfg.set("odometer_unit", 1)                 # read, change the bits, write, read back (old value put back
                                                # if the check fails)
    cfg.restore("odometer_unit")                # the value first read in this session

Every operation is a session of its own: extended session, the write (security access when the module asks for
it), then back to the default session. Options carrying a warning need confirmed=True.

The option tables come from config.json, generated from the firmware headers by tools/gen_tables.py. The BCM's
auto-arm option belongs with the anti-theft functions and is not offered here.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from .ecu_session import EcuSession, Refused, nrc_text
from .text import clean_ascii
from .uds import NegativeResponse, UdsError

READ_TRIES = 3                       # CFG_READ_TRIES / BCM_READ_TRIES (on no answer only)
MAX_BLOCK = 56                       # CFG_MAX_BLOCK
ANTI_THEFT = frozenset({"auto_arm"})  # BCM options that belong with the anti-theft functions
FAMILY_DIDS = (0xF1EA, 0xF1EE, 0xF1ED, 0xF193)   # readFamilyId() order for part-number modules


class ConfigRefused(Refused):
    """A configuration read or change did not happen (the message says why)."""


@dataclass(frozen=True)
class ConfigOption:
    text: str
    value: int
    value2: int


@dataclass(frozen=True)
class ConfigFunction:
    key: str
    name: str
    desc: str
    did: int
    pos: int
    mask: int
    rmask: int
    did2: int
    pos2: int
    mask2: int
    options: tuple[ConfigOption, ...]
    warn: str


@dataclass(frozen=True)
class ConfigProfile:
    index: int
    name: str
    functions: tuple[ConfigFunction, ...]


@dataclass(frozen=True)
class ModuleSpec:
    """CfgModuleSpec: how the module is identified and unlocked. byte_mode = the BCM's engine (first data byte
    only, 4-byte write, unmatched value shows option 0, restore writes the whole original byte)."""
    title: str
    tag: str
    id_did: int = 0xF1EA
    unlock_up_front: bool = False
    byte_mode: bool = False


SPECS = {
    "BCM": ModuleSpec("Body Control Module", "BCM", byte_mode=True),
    "SPEEDO": ModuleSpec("Speedometer / instrument cluster", "SPDO"),
    "RADIO": ModuleSpec("Radio (Boom!Box)", "RAD", unlock_up_front=True),
}


@dataclass(frozen=True)
class ConfigState:
    option: int                      # -1: the value matches none of the options
    text: str
    byte: int
    changed: bool                    # differs from the value first read in this session


@lru_cache(maxsize=None)
def _data() -> dict:
    return json.loads(resources.files("hd_diag.data").joinpath("config.json").read_text())


@lru_cache(maxsize=None)
def profiles(module: str) -> tuple[ConfigProfile, ...]:
    result = []
    for index, p in enumerate(_data()[module]["profiles"]):
        fns = tuple(ConfigFunction(**{**f, "options": tuple(ConfigOption(*o) for o in f["options"])})
                    for f in p["functions"] if f["key"] not in ANTI_THEFT)
        result.append(ConfigProfile(index, p["name"], fns))
    return tuple(result)


def profile_index(module: str, ident: str | None) -> int:
    """classify(): the longest matching identification prefix wins; no match -> the module's default."""
    data = _data()[module]
    best, choice = 0, data["default_profile"]
    for prefix, index in data["rules"]:
        if len(prefix) > best and (ident or "").startswith(prefix):
            best, choice = len(prefix), index
    return choice


def read_family_id(client, module) -> str | None:
    """UdsHandler::readFamilyId() for a part-number module: the first readable of F1EA, F1EE, F1ED, F193."""
    for did in FAMILY_DIDS:
        try:
            text = clean_ascii(client.read_did(module, did))
        except UdsError:
            continue
        if text:
            return text
    return None


class ModuleConfig(EcuSession):
    """Configuration options of one module (BCM, SPEEDO or RADIO)."""

    refused = ConfigRefused

    def __init__(self, client, module: str, *, clock: Callable[[], float] = time.monotonic):
        if module not in SPECS:
            raise ValueError(f"no configuration options for {module}")
        super().__init__(client, module, clock)
        self.spec = SPECS[module]
        self.ident: str | None = None
        self.manual_profile = False
        self.profile = profiles(module)[_data()[module]["default_profile"]]
        self._original: dict[str, int] = {}
        self._original2: dict[str, int] = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- identification ---------------------------------------------------------------------------------------
    def identify(self) -> ConfigProfile:
        self.ident = None
        try:
            self.ident = clean_ascii(self.client.read_did(self.module, self.spec.id_did)) or None
        except UdsError:
            pass
        if self.ident is None:
            self.ident = read_family_id(self.client, self.module)
        if not self.manual_profile:
            self.profile = profiles(self.name)[profile_index(self.name, self.ident)]
        self._say(f"{self.spec.tag} configuration ready ({self.profile.name}). Read a value first, then change it.")
        return self.profile

    def set_profile(self, index: int | None) -> ConfigProfile:
        """None = automatic (by identification). Forgets the remembered original values (they belong to a set)."""
        self.manual_profile = index is not None
        self.profile = profiles(self.name)[profile_index(self.name, self.ident) if index is None else index]
        self._original.clear()
        self._original2.clear()
        self._say(f"Profile {self.profile.name}")
        return self.profile

    def function(self, key: str) -> ConfigFunction:
        fn = next((f for f in self.profile.functions if f.key == key), None)
        if fn is None:
            raise self._refuse("Unknown function")
        return fn

    def option_of(self, fn: ConfigFunction, byte: int) -> int:
        for i, opt in enumerate(fn.options):
            if byte & fn.rmask == opt.value & fn.rmask:
                return i
        return 0 if self.spec.byte_mode else -1      # the BCM's database falls back to its first option

    def _state(self, fn: ConfigFunction, byte: int) -> ConfigState:
        option = self.option_of(fn, byte)
        return ConfigState(option, fn.options[option].text if option >= 0 else "unknown value", byte,
                           self._original.get(fn.key, byte) != byte)

    # ---- UDS --------------------------------------------------------------------------------------------------
    def _read_block(self, fn: ConfigFunction, did: int, pos: int) -> bytearray:
        """22 <DID> -> the data block (byte mode: the first byte). Retried on no answer."""
        reply = None
        for attempt in range(READ_TRIES):
            try:
                reply = self.client.read_did(self.module, did)
                break
            except NegativeResponse as exc:
                raise self._refuse(f"{fn.name}: {self.spec.tag} rejected the read of DID 0x{did:04X} - "
                                   f"{nrc_text(exc.nrc)} (NRC 0x{exc.nrc:02X})") from None
            except UdsError:
                continue
        if reply is None:
            raise self._refuse(f"{fn.name}: no response from the {self.spec.tag} after {READ_TRIES} tries")
        self._last_tx = self.clock()
        if not reply:
            raise self._refuse(f"{fn.name}: {self.spec.tag} answer too short")
        block = bytearray(reply[:1] if self.spec.byte_mode else reply[:MAX_BLOCK])
        if pos >= len(block):
            raise self._refuse(f"{fn.name}: DID 0x{did:04X} returned {len(block)} data byte(s), but this option "
                               f"lives in byte {pos + 1} - not supported by this unit")
        return block

    def _write_block(self, fn: ConfigFunction, did: int, block: bytes) -> None:
        """2E <DID> <block>; security access first (radio) or when the module answers NRC 0x33."""
        request = bytes((0x2E, did >> 8, did & 0xFF)) + bytes(block)
        if self.spec.unlock_up_front:
            self.unlock()
        try:
            self.client.request(self.module, request)
        except NegativeResponse as exc:
            if exc.nrc != 0x33:
                raise self._refuse(self._write_refused(fn, did, exc.nrc)) from None
            self.unlock()
            try:
                self.client.request(self.module, request)
            except NegativeResponse as exc2:
                raise self._refuse(self._write_refused(fn, did, exc2.nrc)) from None
            except UdsError:
                raise self._refuse(f"{fn.name}: no response from the {self.spec.tag} to the write") from None
        except UdsError:
            raise self._refuse(f"{fn.name}: no response from the {self.spec.tag} to the write") from None
        self._last_tx = self.clock()

    def _write_refused(self, fn: ConfigFunction, did: int, nrc: int) -> str:
        where = "the write" if self.spec.byte_mode else f"the write of DID 0x{did:04X}"
        return f"{fn.name}: {self.spec.tag} rejected {where} - {nrc_text(nrc)} (NRC 0x{nrc:02X})"

    def _write_field(self, fn: ConfigFunction, did: int, pos: int, mask: int, value: int) -> None:
        block = self._read_block(fn, did, pos)
        new = (block[pos] & ~mask | value & mask) & 0xFF
        if new != block[pos]:
            block[pos] = new
            self._write_block(fn, did, block)

    def _atomic(self, work):
        """Extended session for one operation, then always back to the default session."""
        try:
            self._ensure_session()
            return work()
        finally:
            self._end_session()

    # ---- operations -------------------------------------------------------------------------------------------
    def read(self, key: str) -> ConfigState:
        fn = self.function(key)

        def work():
            byte = self._read_block(fn, fn.did, fn.pos)[fn.pos]
            self._original.setdefault(fn.key, byte)
            if fn.did2 and fn.key not in self._original2:
                try:
                    self._original2[fn.key] = self._read_block(fn, fn.did2, fn.pos2)[fn.pos2]
                except ConfigRefused:
                    pass
            state = self._state(fn, byte)
            self._say(f"{fn.name}: {state.text}")
            return state
        return self._atomic(work)

    def set(self, key: str, option: int, confirmed: bool = False) -> ConfigState:
        fn = self.function(key)
        if not 0 <= option < len(fn.options):
            raise self._refuse("Invalid option")
        if fn.warn and not confirmed:
            raise self._refuse("Confirmation required")
        opt = fn.options[option]
        return self._atomic(lambda: self._set(fn, option, opt))

    def _set(self, fn: ConfigFunction, option: int, opt: ConfigOption) -> ConfigState:
        block = self._read_block(fn, fn.did, fn.pos)
        current = block[fn.pos]
        self._original.setdefault(fn.key, current)
        value = opt.value if self.spec.byte_mode else opt.value & fn.mask
        new = (current & ~fn.mask | value) & 0xFF
        if new == current:
            self._say(f"{fn.name} is already {opt.text} - nothing written")
            return ConfigState(option, opt.text, current, self._original[fn.key] != current)
        block[fn.pos] = new
        self._write_block(fn, fn.did, block)
        try:
            check = self._read_block(fn, fn.did, fn.pos)[fn.pos]
            reason = None
        except ConfigRefused as exc:
            check, reason = None, str(exc)
        if check is None or self.option_of(fn, check) != option:
            block[fn.pos] = current
            try:
                self._write_block(fn, fn.did, block)                 # put the old value back
            except ConfigRefused:
                pass
            if check is None:
                raise self._refuse(f"{fn.name}: could not verify the write ({reason[:80]}) - previous value written back")
            if self.spec.byte_mode:
                raise self._refuse(f"{fn.name}: verification failed (BCM byte 0x{check:02X}, expected 0x{new:02X}) - "
                                   f"previous value written back")
            raise self._refuse(f"{fn.name}: verification failed - previous value written back")
        if fn.did2:                                                  # the linked second field
            try:
                block2 = self._read_block(fn, fn.did2, fn.pos2)
            except ConfigRefused:
                block2 = None
            if block2 is not None:
                self._original2.setdefault(fn.key, block2[fn.pos2])
                try:
                    self._write_field(fn, fn.did2, fn.pos2, fn.mask2, opt.value2)
                except ConfigRefused as exc:
                    raise self._refuse(f"{fn.name} set to {opt.text}, but the linked DID 0x{fn.did2:04X} write "
                                       f"failed: {str(exc)[:60]}") from None
        self._say(f"{fn.name} set to {opt.text}")
        return ConfigState(option, opt.text, check, True)

    def restore(self, key: str) -> str:
        fn = self.function(key)
        if fn.key not in self._original:
            raise self._refuse("Nothing to restore - read the value first")
        original = self._original[fn.key]

        def work():
            if self.spec.byte_mode:                                  # the whole original byte
                block = self._read_block(fn, fn.did, 0)
                if block[0] != original:
                    self._write_block(fn, fn.did, bytes((original,)))
            else:                                                    # only this option's own bits
                self._write_field(fn, fn.did, fn.pos, fn.rmask, original)
                if fn.did2 and fn.key in self._original2:
                    try:
                        self._write_field(fn, fn.did2, fn.pos2, fn.mask2, self._original2[fn.key])
                    except ConfigRefused:
                        pass
            return self._say(f"{fn.name}: original value restored")
        return self._atomic(work)

    def close(self) -> str:
        self._end_session()
        return self._say("Session closed")


# ---- hand controls: cruise / push-to-talk side ------------------------------------------------------------------
HC_DID = 0xF1E8
HC_OPTIONS = ("Cruise LEFT grip / PTT RIGHT", "Cruise RIGHT grip / PTT LEFT")
# Part number (first 8 digits) -> selector byte index; index 5 uses 0x4A (left) / 0x49 (right), index 0 uses 0 / 1.
HC_SELECTOR = {"LHC": {"71500128": 5, "71500427": 0}, "RHC": {"71500129": 5, "71500426": 0}}


def hc_selector_value(index: int, option: int) -> int:
    if index == 5:
        return 0x49 if option else 0x4A
    return 0x01 if option else 0x00


@dataclass(frozen=True)
class HandControlState:
    option: int                      # 0 = cruise on the left grip, 1 = right
    text: str
    lhc_block: bytes
    rhc_block: bytes | None          # None: the right hand control did not answer
    selector: int                    # LHC selector byte index (from its part number)
    changed: bool


class HandControls:
    """Which grip has the cruise switch and which the push-to-talk: written to BOTH hand controls (LHC 0x7E3 and
    RHC 0x7E5), each in its own session with its own part-number scheme (lhc_special.cpp / rhc_special.cpp)."""

    def __init__(self, client, *, clock: Callable[[], float] = time.monotonic):
        self.client = client
        self.sessions = {name: EcuSession(client, name, clock) for name in ("LHC", "RHC")}
        for s in self.sessions.values():
            s.refused = ConfigRefused
        self.original: int | None = None
        self.message = ""

    def _say(self, text: str) -> str:
        self.message = text
        return text

    def _selector(self, name: str) -> int:
        part = read_family_id(self.client, self.sessions[name].module) or ""
        return HC_SELECTOR[name].get(part[:8], 0)

    def _read_block(self, name: str) -> bytes | None:
        try:
            data = self.client.read_did(self.sessions[name].module, HC_DID)
        except UdsError:
            return None
        return data[:8] if data else None

    def read(self) -> HandControlState:
        lhc = self.sessions["LHC"]
        try:
            lhc._ensure_session()
            index = self._selector("LHC")
            block = self._read_block("LHC")
        finally:
            lhc._end_session()
        rhc = self.sessions["RHC"]
        try:
            rhc._ensure_session()
            rhc_block = self._read_block("RHC")
        except ConfigRefused:
            rhc_block = None
        finally:
            rhc._end_session()
        if block is None or len(block) <= index:
            raise ConfigRefused(self._say("LHC read failed" if block is None else
                                          f"LHC F1E8 is only {len(block)} byte(s), need index {index}"))
        option = block[index] & 0x01
        if self.original is None:
            self.original = option
        self._say(f"Cruise / PTT side: {HC_OPTIONS[option]}")
        return HandControlState(option, HC_OPTIONS[option], block, rhc_block, index, option != self.original)

    def _write(self, name: str, option: int) -> None:
        session = self.sessions[name]
        try:
            session._ensure_session()
            session.unlock()
            index = self._selector(name)
            block = self._read_block(name)
            if block is None:
                raise ConfigRefused(f"{name}: 22 F1E8 (read before write) -> no response")
            if len(block) <= index:
                raise ConfigRefused(f"{name}: F1E8 is only {len(block)} byte(s), need index {index}")
            if name == "LHC" and self.original is None:
                self.original = block[index] & 0x01
            new = bytearray(block)
            new[index] = hc_selector_value(index, option)
            try:
                self.client.request(session.module, bytes((0x2E, HC_DID >> 8, HC_DID & 0xFF)) + bytes(new))
            except NegativeResponse as exc:
                raise ConfigRefused(f"{name}: write refused - {nrc_text(exc.nrc)} (NRC 0x{exc.nrc:02X})") from None
            except UdsError:
                raise ConfigRefused(f"{name}: no response to the write") from None
        finally:
            session._end_session()

    def _write_both(self, option: int) -> list[str]:
        """Both are attempted even if the first fails, so one bad module does not hide the other."""
        failures = []
        for name in ("LHC", "RHC"):
            try:
                self._write(name, option)
            except ConfigRefused as exc:
                failures.append(str(exc))
        return failures

    def set(self, option: int) -> str:
        if option not in (0, 1):
            raise ConfigRefused(self._say("Invalid option"))
        failures = self._write_both(option)
        if failures:
            raise ConfigRefused(self._say("Write failed: " + "; ".join(failures)))
        return self._say(f"{HC_OPTIONS[option]} written to both hand controls")

    def restore(self) -> str:
        if self.original is None:
            raise ConfigRefused(self._say("Nothing to restore - read the value first"))
        failures = self._write_both(self.original)
        if failures:
            raise ConfigRefused(self._say("Restore failed: " + "; ".join(failures)))
        return self._say("Original value restored to both hand controls")
