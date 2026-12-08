# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Runs output tests on one module, with the firmware's safety rules (ported from src/modules/*/*_outputs.cpp).

    with OutputSession(client, "BCM") as session:      # leaving the block returns control of everything
        session.identify()                              # reads the part number, picks the test set
        session.start("brake_light")                    # raises OutputRefused if an interlock says no
        while ...:
            session.heartbeat()                         # the operator is still there
            for event in session.tick():                # time limits, keep-alive, engine / wheel checks
                print(event)
        session.stop("brake_light")

Safety rules (as in the firmware):
* Before a test starts: tests marked "engine off" refuse while the engine runs (>= 150 rpm) and tests marked
  "engine running" refuse while it doesn't; if the engine speed can't be read those tests don't start. ECM tests
  refuse below 11.8 V. ABS tests refuse while a wheel turns (ABS, then ECM speed); if neither answers, the test
  only starts with `allow_unknown_speed`.
* While running: a pulse returns control after its time; on/off tests stop after 60 s, stepped tests after 120 s;
  engine-off tests stop if the engine starts; ABS tests stop if a wheel turns; everything stops if heartbeat()
  hasn't been called for 4 s (the operator's screen froze or went away); 3E 80 every 2 s keeps the session open.
* Ending: stop() sends the test's release sequence; close() releases everything and returns the module to the
  default session (which also drops security access). If the laptop disappears, the module's own session
  timeout returns control a few seconds later.

There is deliberately no "are you sure?" step - the caller decides how to confirm with the user.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from . import live, outputs, tables
from .ecu_session import EcuSession, Refused, nrc_text
from .outputs import OutputKind, Profile
from .text import clean_ascii
from .uds import NegativeResponse, UdsError

HEARTBEAT_TIMEOUT = 4.0        # web_server.cpp OPERATOR_HEARTBEAT_TIMEOUT_MS
POLL_INTERVAL = 1.5            # engine / wheel-speed re-check while tests run (ECMO_POLL_MS)

class OutputRefused(Refused):
    """A test did not start (or a request failed): an interlock said no, or the module refused."""


class SpeedUnknown(OutputRefused):
    """ABS test: neither the ABS nor the ECM reported wheel speed. Retry with allow_unknown_speed=True if the
    operator confirms the bike is stationary."""


@dataclass
class Running:
    kind: OutputKind
    started: float
    step: int = 0                # adjust tests: index into kind.steps


class OutputSession(EcuSession):
    refused = OutputRefused

    def __init__(self, client, module: str, *, clock: Callable[[], float] = time.monotonic,
                 heartbeat_timeout: float = HEARTBEAT_TIMEOUT, poll_interval: float = POLL_INTERVAL):
        super().__init__(client, module, clock)
        self.ecm = tables.module("ECM")
        self.abs = tables.module("ABS")
        self.limits = outputs.limits(module)
        self.heartbeat_timeout = heartbeat_timeout
        self.poll_interval = poll_interval
        self.ident: str | None = None
        self.profile: Profile | None = None
        self.manual_profile = False
        self.running: dict[str, Running] = {}
        self.rpm: float | None = None
        self.battery: float | None = None
        self._layouts: dict[str, live.Layout] = {}
        self._last_poll = clock()
        self._last_heartbeat = clock()
        self._lock = threading.RLock()

    # ---- identification ---------------------------------------------------------------------------------------
    def identify(self) -> Profile | None:
        """Read the calibration ID / part number (DIDs in firmware order) and pick the test set."""
        with self._lock:
            self.ident = None
            for did in outputs.id_dids(self.name):
                try:
                    text = clean_ascii(self.client.read_did(self.module, did))
                except UdsError:
                    continue
                if text:
                    self.ident = text
                    break
            if not self.manual_profile:
                self.profile = outputs.select_profile(self.name, self.ident)
            self._refresh_engine()
            self._last_poll = self.clock()
            if self.profile is None:
                self._say(f"No output tests are defined for {self.name} {self.ident or '?'} in the database - "
                          f"choose a test set manually")
            else:
                self._say(f"Outputs ready (test set {self.profile.name})")
            return self.profile

    def set_profile(self, index: int | None) -> Profile | None:
        """Choose a test set by index, or None to go back to the automatic choice. Stops anything running."""
        with self._lock:
            self._release_all()
            if index is None:
                self.manual_profile = False
                self.profile = outputs.select_profile(self.name, self.ident)
            else:
                self.manual_profile = True
                self.profile = outputs.profiles(self.name)[index]
            self._say(f"Test set {self.profile.name if self.profile else 'none'}")
            return self.profile

    @property
    def kinds(self) -> tuple[OutputKind, ...]:
        return self.profile.kinds if self.profile else ()

    def kind(self, key: str) -> OutputKind:
        for kind in self.kinds:
            if kind.key == key:
                return kind
        raise OutputRefused(f"Unknown output '{key}' for this test set")

    # ---- operator ---------------------------------------------------------------------------------------------
    def heartbeat(self) -> None:
        """Call at least every few seconds while tests run (the GUI's timer, the CLI's loop)."""
        self._last_heartbeat = self.clock()

    def start(self, key: str, step: int | None = None, allow_unknown_speed: bool = False) -> str:
        """Start a test: pulse -> fire, on/off -> on, stepped -> activate (step None) or go to `step`.
        Returns the status message; raises OutputRefused (or SpeedUnknown) if it did not start."""
        with self._lock:
            kind = self.kind(key)
            self.heartbeat()
            self._interlocks(kind, allow_unknown_speed)
            state = self.running.get(key)
            if kind.mode == "pulse":
                if state:
                    raise self._refuse(f"{kind.name} already running")
                self._ensure_session()
                self._execute(kind, kind.start)
                self.running[key] = Running(kind, self.clock())
                return self._say(f"{kind.name} running ({kind.delay_s} s)")
            if kind.mode == "onoff":
                self._ensure_session()
                self._execute(kind, kind.on)
                self.running[key] = Running(kind, self.clock())
                return self._say(f"{kind.name} ON")
            # adjust: no step = "activate" (the base value); otherwise go to that step
            self._ensure_session()
            index = step if step is not None and 0 <= step < len(kind.steps) else 0
            request = kind.steps[index].request if step is not None or not kind.start else kind.start
            self._execute(kind, request)
            self.running[key] = Running(kind, state.started if state else self.clock(), index)
            return self._say(f"{kind.name} set to {kind.steps[index].value}")

    def stop(self, key: str) -> str:
        with self._lock:
            kind = self.kind(key)
            self.heartbeat()
            self._release(kind)
            return self._say(f"{kind.name} stopped - control returned to {self.name}")

    def release_all(self, reason: str = "stopped") -> str:
        """Return control of every running test (the session stays open)."""
        with self._lock:
            had = bool(self.running)
            self._release_all()
            return self._say(f"All outputs stopped ({reason}) - control returned to {self.name}") if had \
                else self.message

    def close(self, reason: str = "exit") -> str:
        """Release everything and return the module to the default session."""
        with self._lock:
            had = bool(self.running)
            self._release_all()
            if had:
                self.session_active = True               # make sure 10 01 goes out
            self._end_session()
            return self._say(f"Outputs closed ({reason}) - control returned to {self.name}")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close("exit")

    # ---- periodic ---------------------------------------------------------------------------------------------
    def tick(self) -> list[str]:
        """Time limits, deadman, keep-alive and the running checks. Call often (every 100-500 ms). Returns what
        happened (empty if nothing)."""
        with self._lock:
            events: list[str] = []
            now = self.clock()
            if self.running and now - self._last_heartbeat >= self.heartbeat_timeout:
                self._release_all()
                events.append(self._say(f"Lost contact with the operator for {self.heartbeat_timeout:.0f} s - "
                                        f"all outputs were returned to {self.name}"))
            for key, state in list(self.running.items()):
                kind, elapsed = state.kind, now - state.started
                if kind.mode == "pulse":
                    if elapsed >= kind.delay_s:
                        self._release(kind)
                        events.append(self._say(f"{kind.name} finished - control returned to {self.name}"))
                    continue
                limit = self.limits["adjust_max_s"] if kind.mode == "adjust" else self.limits["onoff_max_s"]
                if limit and elapsed >= limit:
                    self._release(kind)
                    events.append(self._say(f"{kind.name} switched off automatically after {limit:.0f} s"))
            self._keep_alive(self.limits["keepalive_s"])
            if now - self._last_poll >= self.poll_interval:
                self._last_poll = now
                events += self._running_checks()
            return events

    def _running_checks(self) -> list[str]:
        events = []
        if self.name == "ABS" and self.running:
            speed = self.read_speed()
            if speed is not None and speed > 0:
                self._release_all()
                events.append(self._say(f"Wheel movement detected ({speed:.1f} km/h) - all ABS tests stopped, "
                                        f"control returned to ABS"))
        if self.name != "SPEEDO" and self._refresh_engine() and self.engine_running:
            stopped = [s.kind for s in self.running.values() if s.kind.engine == "off"]
            for kind in stopped:
                self._release(kind)
            if stopped:
                events.append(self._say(f"Engine started - engine-off tests stopped, control returned to "
                                        f"{self.name}"))
        return events

    # ---- interlocks -------------------------------------------------------------------------------------------
    @property
    def engine_running(self) -> bool:
        return self.rpm is not None and self.rpm >= self.limits["engine_running_rpm"]

    def _interlocks(self, kind: OutputKind, allow_unknown_speed: bool) -> None:
        if kind.engine in ("running", "off"):
            if not self._refresh_engine():
                raise self._refuse(f"Cannot read engine speed from the ECM (DID 0x0200) - {kind.name} not started")
            if kind.engine == "running" and not self.engine_running:
                raise self._refuse(f"{kind.name} needs the engine running")
            if kind.engine == "off" and self.engine_running:
                raise self._refuse(f"Cannot execute test with engine running ({self.rpm:.0f} rpm)")
        else:
            self._refresh_engine()                                # informational only
        low = self.limits["low_battery_v"]
        if low and self.battery is not None and 1.0 < self.battery < low:
            raise self._refuse(f"Battery voltage too low ({self.battery:.1f} V < {low:.1f} V)")
        if self.name == "ABS":
            speed = self.read_speed()
            if speed is not None and speed > 0:
                raise self._refuse(f"Blocked: vehicle is moving ({speed:.1f} km/h) - {kind.name} not started")
            if speed is None and not allow_unknown_speed:
                self._say("Wheel speed could not be read (no answer from ABS or ECM) - confirm the bike is stationary")
                raise SpeedUnknown(self.message)

    def _decode(self, module, *keys: str) -> list[float] | None:
        try:
            if module.name not in self._layouts:
                self._layouts[module.name] = live.identify_layout(self.client, module)
            frame = live.decode(self._layouts[module.name], self.client.read_did(module, live.LIVE_DID))
        except UdsError:
            return None
        if frame is None:
            return None
        return [v.value if (v := frame.get(k)) is not None and v.value is not None else None for k in keys]

    def _refresh_engine(self) -> bool:
        values = self._decode(self.ecm, "engine_speed", "battery_voltage")
        if values is None or values[0] is None:
            return False
        self.rpm, self.battery = values
        return True

    def read_speed(self) -> float | None:
        """Highest wheel / vehicle speed reported by the ABS and the ECM (km/h); None if neither answered."""
        speeds = []
        abs_values = self._decode(self.abs, "front_wheel_speed", "rear_wheel_speed", "rear_right_wheel_speed",
                                  "vehicle_speed")
        ecm_values = self._decode(self.ecm, "vehicle_speed")
        for values in (abs_values, ecm_values):
            if values is not None:
                speeds += [v or 0.0 for v in values]
        return max(speeds) if speeds else None

    # ---- requests ---------------------------------------------------------------------------------------------
    def _execute(self, kind: OutputKind, hex_request: str) -> None:
        request = bytes.fromhex(hex_request)
        try:
            self.client.request(self.module, request)
        except NegativeResponse as exc:
            if not (exc.nrc == 0x33 and kind.secure and not self.unlocked):
                raise self._refuse(f"{kind.name}: {self.name} rejected the request - {nrc_text(exc.nrc)} "
                                   f"(NRC 0x{exc.nrc:02X})") from None
            self.unlock()
            return self._execute(kind, hex_request)
        except UdsError:
            raise self._refuse(f"{kind.name}: no response from {self.name}") from None
        self._last_tx = self.clock()

    def _release(self, kind: OutputKind) -> None:
        """The test's release sequence (pulse: its return request; others: its end requests)."""
        for request in ((kind.ret,) if kind.mode == "pulse" else kind.end):
            if request:
                self._send(bytes.fromhex(request))
        self.running.pop(kind.key, None)

    def _release_all(self) -> None:
        for state in list(self.running.values()):
            self._release(state.kind)
