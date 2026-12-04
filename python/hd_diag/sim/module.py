# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""A generic simulated UDS module: sessions, tester present, DIDs, DTCs."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ..tables import Module


def nrc(service: int, code: int) -> bytes:
    return bytes([0x7F, service, code])


@dataclass
class StoredDtc:
    """One stored trouble code: 3 DTC bytes (SAE code + failure type) and its status byte."""
    b0: int
    b1: int
    b2: int
    status: int

    def to_bytes(self) -> bytes:
        return bytes([self.b0, self.b1, self.b2, self.status])


@dataclass
class SimModule:
    """Answers UDS requests the way an HD module does. Subclasses / presets fill in `dids` and `dtcs`.

    `slow_dids`: DIDs that first answer 7F 22 78 (response pending) before the real reply - exercises P2* handling.
    `present`: set False to make the module stop answering (simulates a module that is off or missing).
    `dynamic_dids`: DIDs whose value is produced on every read (live data that changes over time).
    """
    module: Module
    dids: dict[int, bytes] = field(default_factory=dict)
    dtcs: list[StoredDtc] = field(default_factory=list)
    slow_dids: set[int] = field(default_factory=set)
    dynamic_dids: dict[int, Callable[[], bytes]] = field(default_factory=dict)
    present: bool = True
    session: int = 0x01
    requests_seen: list[bytes] = field(default_factory=list)

    def handle(self, request: bytes) -> list[bytes]:
        """Return the replies to send (in order); an empty list means "no reply"."""
        self.requests_seen.append(bytes(request))
        if not self.present or not request:
            return []
        service = request[0]
        handler = {0x10: self._session, 0x3E: self._tester_present, 0x22: self._read_did,
                   0x19: self._read_dtc, 0x14: self._clear_dtc}.get(service)
        if handler is None:
            return [nrc(service, 0x11)]                     # Service Not Supported
        return handler(request)

    def _session(self, req: bytes) -> list[bytes]:
        if len(req) != 2:
            return [nrc(0x10, 0x13)]
        sub = req[1] & 0x7F
        if sub not in (0x01, 0x03):
            return [nrc(0x10, 0x12)]
        self.session = sub
        reply = bytes([0x50, sub, 0x00, 0x32, 0x01, 0xF4])  # P2 = 50 ms, P2* = 5000 ms
        return [] if req[1] & 0x80 else [reply]

    def _tester_present(self, req: bytes) -> list[bytes]:
        if len(req) < 2:
            return [nrc(0x3E, 0x13)]
        return [] if req[1] & 0x80 else [b"\x7E\x00"]

    def _read_did(self, req: bytes) -> list[bytes]:
        if len(req) != 3:
            return [nrc(0x22, 0x13)]
        did = (req[1] << 8) | req[2]
        if did in self.dynamic_dids:
            value = self.dynamic_dids[did]()
        elif did in self.dids:
            value = self.dids[did]
        else:
            return [nrc(0x22, 0x31)]                     # Request Out Of Range
        reply = bytes([0x62, req[1], req[2]]) + value
        return [nrc(0x22, 0x78), reply] if did in self.slow_dids else [reply]

    def _read_dtc(self, req: bytes) -> list[bytes]:
        if len(req) != 3 or req[1] != 0x02:
            return [nrc(0x19, 0x12)]
        mask = req[2]
        body = b"".join(d.to_bytes() for d in self.dtcs if d.status & mask)
        return [bytes([0x59, 0x02, 0xFF]) + body]

    def _clear_dtc(self, req: bytes) -> list[bytes]:
        if len(req) != 4:
            return [nrc(0x14, 0x13)]
        self.dtcs.clear()
        return [b"\x54"]
