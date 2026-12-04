# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Transport for ELM327-compatible adapters with an STN chip, e.g. the OBDLink EX, over a USB serial port.

The adapter is driven with text commands (AT... / ST...). It is configured to print every received CAN frame
with its ID (headers on, spaces off), and this module reassembles ISO-TP messages itself - the same framing the
ESP32 firmware handles - so multi-frame replies and "response pending" work the same as on a raw-CAN adapter.

Written from the ELM327 / STN command references; NOT yet verified on a real OBDLink EX. Points to confirm on
hardware are marked "VERIFY". Use `log_path` (CLI: --serial-log) to record the full adapter conversation.

Limitations (Phase 1): requests are limited to 7 bytes (single CAN frame). Longer requests - needed later for
key-fob programming - will use the STN's STPX command (Phase 5).
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

from .base import Transport, TransportError

PROMPT = b">"
# ATST value in 4 ms units: 0x96 = 600 ms of silence before the adapter gives up waiting for a reply.
ADAPTER_TIMEOUT = 0x96

_ERROR_REPLIES = ("CAN ERROR", "BUS ERROR", "BUFFER FULL", "FB ERROR", "DATA ERROR", "LV RESET", "UNABLE TO CONNECT",
                  "ERR")


@dataclass
class AdapterInfo:
    elm_id: str              # ATI, e.g. "ELM327 v1.4b"
    stn_id: str              # STI, e.g. "STN2255 v5.6.19" ("" on plain ELM327s)
    device: str              # STDI, e.g. "OBDLink EX r1.2" ("" on plain ELM327s)
    voltage: str             # ATRV, e.g. "12.6V" - the bike's battery voltage at the OBD2 socket (pin 16)

    @property
    def is_stn(self) -> bool:
        return bool(self.stn_id)


class StnTransport(Transport):
    def __init__(self, port: str | None = None, baudrate: int = 115200, serial_port=None, log_path: str | None = None,
                 reset: bool = True):
        """Open the adapter (`port`, e.g. "COM5" or "/dev/ttyUSB0") or use an already-open pyserial-like object."""
        self._log = open(log_path, "a", encoding="utf-8") if log_path else None
        if serial_port is not None:
            self._ser = serial_port
        else:
            try:
                import serial  # pyserial
                self._ser = serial.Serial(port, baudrate=baudrate, timeout=0.05)
            except Exception as exc:
                raise TransportError(f"could not open serial port {port!r}: {exc}") from exc
        self._replies: deque[bytes] = deque()
        self._pending_open = False          # last reply was "response pending" - more may follow
        self._selected: tuple[int, int] | None = None
        self.info: AdapterInfo | None = None
        self._initialise(reset)

    # ---- low level -----------------------------------------------------------------------------------------
    def _write_log(self, direction: str, text: str) -> None:
        if self._log:
            self._log.write(f"{time.strftime('%H:%M:%S')} {direction} {text!r}\n")
            self._log.flush()

    def _read_until_prompt(self, timeout: float) -> str:
        buf = bytearray()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            chunk = self._ser.read(256)
            if chunk:
                buf += chunk
                if buf.rstrip().endswith(PROMPT):
                    break
        text = buf.decode("ascii", errors="replace")
        self._write_log("<<", text)
        if not text.rstrip().endswith(">"):
            raise TransportError(f"adapter did not answer within {timeout:.1f} s (got {text!r})")
        return text.rstrip()[:-1]

    def command(self, cmd: str, timeout: float = 2.0) -> list[str]:
        """Send one command line and return the adapter's reply lines (prompt and echo removed)."""
        self._ser.reset_input_buffer()
        self._write_log(">>", cmd)
        self._ser.write(cmd.encode("ascii") + b"\r")
        text = self._read_until_prompt(timeout)
        lines = [ln.strip() for ln in text.replace("\n", "\r").split("\r") if ln.strip()]
        if lines and lines[0].replace(" ", "").upper() == cmd.replace(" ", "").upper():
            lines = lines[1:]                                     # echo (until ATE0 takes effect)
        return lines

    def _ok(self, cmd: str, timeout: float = 2.0) -> None:
        lines = self.command(cmd, timeout)
        if "OK" not in lines:
            raise TransportError(f"adapter rejected {cmd!r}: {lines}")

    # ---- set-up --------------------------------------------------------------------------------------------
    def _initialise(self, reset: bool) -> None:
        if reset:
            self.command("ATZ", timeout=3.0)                      # full reset; replies with its ID string
        for cmd in ("ATE0",        # echo off
                    "ATL0",        # no linefeeds
                    "ATS0",        # no spaces in hex output
                    "ATH1",        # print CAN IDs (we reassemble ISO-TP ourselves)
                    "ATSP6",       # ISO 15765-4 CAN, 11-bit IDs, 500 kbps - what HD bikes use
                    "ATCAF1",      # adapter adds the ISO-TP length byte to what we send
                    "ATCFC1",      # adapter sends Flow Control for multi-frame replies
                    f"ATST{ADAPTER_TIMEOUT:02X}"):
            self._ok(cmd)
        self.info = self.identify()

    def identify(self) -> AdapterInfo:
        def first(cmd: str) -> str:
            try:
                lines = [ln for ln in self.command(cmd) if ln != "?"]
            except TransportError:
                return ""
            return lines[0] if lines else ""
        return AdapterInfo(elm_id=first("ATI"), stn_id=first("STI"), device=first("STDI"), voltage=first("ATRV"))

    def _select(self, request_id: int, response_id: int) -> None:
        if self._selected == (request_id, response_id):
            return
        self._ok(f"ATSH{request_id:03X}")              # send to this module
        self._ok(f"ATCRA{response_id:03X}")            # only show frames from its reply ID
        # Our own Flow Control, like the firmware's: to the module's request ID, "30 00 00" (CTS, no limits).
        # Needed for IDs outside the OBD-II 7E0-7E7 range (e.g. SCM 7D0/7D8). VERIFY on hardware.
        self._ok(f"ATFCSH{request_id:03X}")
        self._ok("ATFCSD300000")
        self._ok("ATFCSM1")
        self._selected = (request_id, response_id)
        self._replies.clear()
        self._pending_open = False

    # ---- Transport interface ---------------------------------------------------------------------------------
    def send(self, request_id: int, response_id: int, payload: bytes) -> None:
        if len(payload) > 7:
            raise TransportError(f"{len(payload)}-byte request: the STN transport sends up to 7 bytes for now "
                                 "(long requests arrive in Phase 5)")
        self._select(request_id, response_id)
        self._replies.clear()
        lines = self.command(payload.hex().upper(), timeout=ADAPTER_TIMEOUT * 0.004 + 6.0)
        self._absorb(lines, response_id)

    def receive(self, request_id: int, response_id: int, timeout: float) -> bytes | None:
        if self._replies:
            return self._replies.popleft()
        if self._pending_open and timeout > 0:
            # The module said "response pending" and the adapter stopped listening: listen again until the final
            # reply arrives. ATMA prints every frame passing the ATCRA filter; any character stops it. VERIFY.
            self._listen(response_id, timeout)
            if self._replies:
                return self._replies.popleft()
        return None

    def flush(self, request_id: int, response_id: int) -> None:
        self._replies.clear()
        self._pending_open = False

    def close(self) -> None:
        try:
            if hasattr(self._ser, "close"):
                self._ser.close()
        finally:
            if self._log:
                self._log.close()

    # ---- parsing ---------------------------------------------------------------------------------------------
    def _listen(self, response_id: int, timeout: float) -> None:
        self._write_log(">>", "ATMA")
        self._ser.write(b"ATMA\r")
        buf = bytearray()
        deadline = time.monotonic() + timeout
        lines: list[str] = []
        while time.monotonic() < deadline:
            chunk = self._ser.read(256)
            if chunk:
                buf += chunk
                lines = [ln.strip() for ln in buf.decode("ascii", "replace").split("\r") if ln.strip()]
                if self._complete_reply_in(lines, response_id):
                    break
        self._ser.write(b"\r")                         # stop monitoring
        try:
            tail = self._read_until_prompt(1.0)
            lines += [ln.strip() for ln in tail.split("\r") if ln.strip()]
        except TransportError:
            pass
        self._write_log("<<", buf.decode("ascii", "replace"))
        self._absorb([ln for ln in lines if ln.upper() not in ("ATMA", "STOPPED")], response_id)

    def _complete_reply_in(self, lines: list[str], response_id: int) -> bool:
        return any(not _is_pending(m) for m in parse_frames(lines, response_id, strict=False))

    def _absorb(self, lines: list[str], response_id: int) -> None:
        for message in parse_frames(lines, response_id):
            self._push(message)

    def _push(self, message: bytes) -> None:
        self._replies.append(message)
        self._pending_open = _is_pending(message)


def _is_pending(message: bytes) -> bool:
    return len(message) == 3 and message[0] == 0x7F and message[2] == 0x78


def parse_frames(lines: list[str], response_id: int, strict: bool = True) -> list[bytes]:
    """Turn the adapter's frame lines ("7E810146...", headers on, spaces off) into complete ISO-TP messages.

    Only frames from `response_id` count. Adapter error words raise TransportError (unless strict=False)."""
    messages: list[bytes] = []
    pending: bytearray | None = None
    expected_len = 0
    for line in lines:
        text = line.replace(" ", "").upper()
        if text in ("NODATA", "OK", "?", "SEARCHING...", "STOPPED", ""):
            continue
        if any(text.startswith(err.replace(" ", "")) for err in _ERROR_REPLIES):
            if strict:
                raise TransportError(f"adapter reported {line!r}")
            continue
        if len(text) < 5 or len(text) % 2 == 0 or not all(c in "0123456789ABCDEF" for c in text):
            continue                                   # not "<3-digit ID><whole bytes>" - e.g. an ID banner
        can_id, data = int(text[:3], 16), bytes.fromhex(text[3:])
        if can_id != response_id or not data:
            continue
        pci = data[0] >> 4
        if pci == 0x0:                                 # single frame
            messages.append(bytes(data[1:1 + (data[0] & 0x0F)]))
        elif pci == 0x1 and len(data) >= 2:            # first frame
            expected_len = ((data[0] & 0x0F) << 8) | data[1]
            pending = bytearray(data[2:])
        elif pci == 0x2 and pending is not None:       # consecutive frame
            pending += data[1:]
            if len(pending) >= expected_len:
                messages.append(bytes(pending[:expected_len]))
                pending = None
    return messages
