# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""An emulated ELM327/STN adapter (like the OBDLink EX) on a fake serial port, backed by simulated modules.

It answers the subset of commands StnTransport uses, with the output format of a real adapter set to echo off,
spaces off and headers on. It lets the STN transport be tested without hardware - but it is only as faithful as
our reading of the ELM327/STN documentation, so real-adapter behaviour still has to be confirmed.

`pending_style` models two possible adapter behaviours when a module answers "response pending" (7F xx 78):
    "inline" - the adapter keeps listening and prints the pending reply and the final reply together;
    "split"  - the adapter returns after the pending reply; the final reply only shows up when monitoring (ATMA).
"""
from __future__ import annotations

import threading

from .module import SimModule


class FakeStnSerial:
    def __init__(self, modules: list[SimModule], pending_style: str = "inline", device: str = "OBDLink EX r1.2"):
        self._modules = {m.module.request_id: m for m in modules}
        self.pending_style = pending_style
        self.device = device
        self._out = bytearray()
        self._inbuf = bytearray()
        self._late: list[str] = []              # frames the "split" adapter has not printed yet
        self._monitoring = False
        self._lock = threading.Lock()
        self.commands: list[str] = []           # every command received, for assertions
        self._reset()

    def _reset(self) -> None:
        self.echo, self.headers, self.spaces = True, False, True
        self.header = 0x7DF
        self.filter: int | None = None

    # ---- pyserial-like interface ---------------------------------------------------------------------------
    def write(self, data: bytes) -> int:
        with self._lock:
            if self._monitoring:                     # any character stops ATMA
                self._monitoring = False
                self._emit(["STOPPED"])
                return len(data)
            self._inbuf += data
            while b"\r" in self._inbuf:
                line, _, rest = bytes(self._inbuf).partition(b"\r")
                self._inbuf = bytearray(rest)
                self._handle(line.decode("ascii").strip())
        return len(data)

    def read(self, size: int = 1) -> bytes:
        with self._lock:
            chunk, self._out = bytes(self._out[:size]), self._out[size:]
            return chunk

    def reset_input_buffer(self) -> None:
        with self._lock:
            self._out.clear()

    def close(self) -> None:
        pass

    # ---- adapter behaviour -------------------------------------------------------------------------------
    def _emit(self, lines: list[str], prompt: bool = True) -> None:
        self._out += ("\r".join(lines) + ("\r\r>" if prompt else "\r")).encode("ascii")

    def _handle(self, cmd: str) -> None:
        self.commands.append(cmd)
        up = cmd.replace(" ", "").upper()
        echo = [cmd] if self.echo else []
        simple = {"ATI": "ELM327 v1.4b", "STI": "STN2255 v5.6.19", "STDI": self.device, "ATRV": "12.6V"}
        if up == "ATZ":
            self._reset()
            self._emit(echo + ["", "ELM327 v1.4b"])
        elif up in simple:
            self._emit(echo + [simple[up]])
        elif up == "ATE0":
            self.echo = False
            self._emit(["OK"])
        elif up == "ATS0":
            self.spaces = False
            self._emit(echo + ["OK"])
        elif up == "ATH1":
            self.headers = True
            self._emit(echo + ["OK"])
        elif up.startswith("ATSH"):
            self.header = int(up[4:], 16)
            self._emit(echo + ["OK"])
        elif up.startswith("ATCRA"):
            self.filter = int(up[5:], 16)
            self._emit(echo + ["OK"])
        elif up == "ATMA":
            if self._late:
                self._emit(echo + self._late, prompt=False)
                self._late = []
            self._monitoring = True
        elif up.startswith(("AT", "ST")):
            self._emit(echo + ["OK"])                 # ATL0, ATSP6, ATCAF1, ATCFC1, ATST.., ATFCSH.., ...
        else:
            self._data_request(up, echo)

    def _frames(self, reply_id: int, payload: bytes) -> list[str]:
        def line(data: bytes) -> str:
            data = data.ljust(8, b"\x00")          # HD modules pad every frame to 8 bytes
            sep = " " if self.spaces else ""
            return f"{reply_id:03X}{sep}" + sep.join(f"{b:02X}" for b in data)
        if len(payload) <= 7:
            return [line(bytes([len(payload)]) + payload)]
        frames = [line(bytes([0x10 | (len(payload) >> 8), len(payload) & 0xFF]) + payload[:6])]
        sn, rest = 1, payload[6:]
        while rest:
            frames.append(line(bytes([0x20 | sn]) + rest[:7]))
            sn, rest = (sn + 1) & 0x0F, rest[7:]
        return frames

    def _data_request(self, hex_text: str, echo: list[str]) -> None:
        try:
            payload = bytes.fromhex(hex_text)
        except ValueError:
            self._emit(echo + ["?"])
            return
        module = self._modules.get(self.header)
        replies = module.handle(payload) if module else []
        if not replies:
            self._emit(echo + ["NO DATA"])
            return
        lines: list[str] = []
        for i, reply in enumerate(replies):
            frames = self._frames(module.module.response_id, reply)
            if self.filter is not None and self.filter != module.module.response_id:
                frames = []
            is_pending = len(reply) == 3 and reply[0] == 0x7F and reply[2] == 0x78
            lines += frames
            if is_pending and self.pending_style == "split":
                for later in replies[i + 1:]:
                    self._late += self._frames(module.module.response_id, later)
                break
        self._emit(echo + (lines or ["NO DATA"]))
