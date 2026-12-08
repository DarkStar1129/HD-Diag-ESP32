# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""A generic simulated UDS module: sessions (with the S3 timeout), tester present, DIDs, DTCs, security access,
output control (0x2F), routines (0x31) and writes (0x2E)."""
from __future__ import annotations

import random
import threading
import time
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

    Services 0x27 / 0x2E / 0x2F / 0x31 need the extended session (NRC 0x7F otherwise). After `s3_timeout` seconds
    without a request the module falls back to the default session, drops security access and returns every
    output to normal - as a real module does when the tester disappears.
    `key_for_seed`: the module's seed -> key algorithm (None: security access not supported).
    `seed_source`: where seeds come from (default: random two-byte seeds).
    `needs_security(request)`: True if the request is refused with NRC 0x33 until security access is granted.
    `writable_dids`: DIDs that 0x2E may change (each write needs security access if `needs_security` says so).
    `io_active` maps an output DID to the last 0x2F request that took control of it (control parameter != 0);
    `io_since` maps an output DID to the module-clock time it was taken under control.
    `routines_active` maps a routine ID to the start request that switched it on.
    """
    module: Module
    dids: dict[int, bytes] = field(default_factory=dict)
    dtcs: list[StoredDtc] = field(default_factory=list)
    slow_dids: set[int] = field(default_factory=set)
    dynamic_dids: dict[int, Callable[[], bytes]] = field(default_factory=dict)
    present: bool = True
    session: int = 0x01
    requests_seen: list[bytes] = field(default_factory=list)
    key_for_seed: Callable[[bytes], bytes] | None = None
    seed_source: Callable[[], bytes] | None = None      # fixed seeds (the radio's comes from DID 0xFDBD)
    needs_security: Callable[[bytes], bool] = lambda request: False
    writable_dids: set[int] = field(default_factory=set)
    io_active: dict[int, bytes] = field(default_factory=dict)
    io_since: dict[int, float] = field(default_factory=dict)
    routines_active: dict[int, bytes] = field(default_factory=dict)
    unlocked: bool = False
    s3_timeout: float = 5.0
    clock: Callable[[], float] = time.monotonic
    _pending_seed: bytes | None = None
    _last_request: float | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _rng: random.Random = field(default_factory=lambda: random.Random(1129), repr=False)

    _EXTENDED_ONLY = (0x27, 0x2E, 0x2F, 0x31)

    def check_timeout(self) -> None:
        """Apply the S3 session timeout now (it is also applied before every request)."""
        with self._lock:
            self._check_timeout()

    def _check_timeout(self) -> None:
        if self.session != 0x01 and self._last_request is not None and \
                self.clock() - self._last_request > self.s3_timeout:
            self._drop_session()

    def _drop_session(self) -> None:
        self.session = 0x01
        self.unlocked = False
        self._pending_seed = None
        self.io_active.clear()
        self.io_since.clear()
        self.routines_active.clear()

    def handle(self, request: bytes) -> list[bytes]:
        """Return the replies to send (in order); an empty list means "no reply"."""
        with self._lock:
            self.requests_seen.append(bytes(request))
            if not self.present or not request:
                return []
            self._check_timeout()
            self._last_request = self.clock()
            service = request[0]
            handler = {0x10: self._session, 0x3E: self._tester_present, 0x22: self._read_did,
                       0x19: self._read_dtc, 0x14: self._clear_dtc, 0x27: self._security,
                       0x2E: self._write_did, 0x2F: self._io_control, 0x31: self._routine}.get(service)
            if handler is None:
                return [nrc(service, 0x11)]                     # Service Not Supported
            if service in self._EXTENDED_ONLY and self.session != 0x03:
                return [nrc(service, 0x7F)]                     # Service Not Supported In Active Session
            if service in (0x2E, 0x2F, 0x31) and not self.unlocked and self.needs_security(bytes(request)):
                return [nrc(service, 0x33)]                     # Security Access Denied
            return handler(request)

    def _session(self, req: bytes) -> list[bytes]:
        if len(req) != 2:
            return [nrc(0x10, 0x13)]
        sub = req[1] & 0x7F
        if sub not in (0x01, 0x03):
            return [nrc(0x10, 0x12)]
        if sub == 0x01:
            self._drop_session()                            # back to default: outputs return, security dropped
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

    def _security(self, req: bytes) -> list[bytes]:
        if len(req) < 2 or self.key_for_seed is None:
            return [nrc(0x27, 0x12)]
        if req[1] == 0x01:
            if len(req) != 2:
                return [nrc(0x27, 0x13)]
            if self.unlocked:
                return [b"\x67\x01\x00\x00"]               # already unlocked: zero seed
            self._pending_seed = (self.seed_source() if self.seed_source is not None
                                  else bytes(self._rng.randrange(1, 256) for _ in range(2)))
            return [b"\x67\x01" + self._pending_seed]
        if req[1] == 0x02:
            if self._pending_seed is None:
                return [nrc(0x27, 0x24)]                    # Request Sequence Error
            seed, self._pending_seed = self._pending_seed, None
            if req[2:] != self.key_for_seed(seed):
                return [nrc(0x27, 0x35)]                    # Invalid Key
            self.unlocked = True
            return [b"\x67\x02"]
        return [nrc(0x27, 0x12)]

    def _write_did(self, req: bytes) -> list[bytes]:
        if len(req) < 4:
            return [nrc(0x2E, 0x13)]
        did = (req[1] << 8) | req[2]
        if did not in self.writable_dids:
            return [nrc(0x2E, 0x31)]
        if did in self.dids and len(self.dids[did]) != len(req) - 3:
            return [nrc(0x2E, 0x13)]
        self.dids[did] = bytes(req[3:])
        return [bytes([0x6E, req[1], req[2]])]

    def _io_control(self, req: bytes) -> list[bytes]:
        if len(req) < 4:
            return [nrc(0x2F, 0x13)]
        did = (req[1] << 8) | req[2]
        if req[3] == 0x00:                                  # returnControlToECU
            self.io_active.pop(did, None)
            self.io_since.pop(did, None)
        else:
            self.io_active[did] = bytes(req)
            self.io_since[did] = self.clock()
        return [bytes([0x6F]) + bytes(req[1:])]

    def _routine(self, req: bytes) -> list[bytes]:
        if len(req) < 4:
            return [nrc(0x31, 0x13)]
        rid = (req[2] << 8) | req[3]
        if req[1] == 0x01:                                  # start (an all-zero option switches it off)
            if any(req[4:]):
                self.routines_active[rid] = bytes(req)
            else:
                self.routines_active.pop(rid, None)
        elif req[1] == 0x02:                                # stop
            self.routines_active.pop(rid, None)
        elif req[1] != 0x03:
            return [nrc(0x31, 0x12)]
        return [bytes([0x71]) + bytes(req[1:4])]

    @property
    def energized(self) -> bool:
        """True while any output or routine is under tester control."""
        return bool(self.io_active or self.routines_active)
