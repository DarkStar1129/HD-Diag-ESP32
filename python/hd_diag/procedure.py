# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Guided procedures (ported from src/core/proc_runner.cpp and the web UI's pressure gates in
web_src/js/07-special-functions.js): ABS bleed (front / rear) and ABS complete installation.

A procedure is a list of steps (procedures.json, generated from proc_tables.h). Command steps run by themselves;
the run stops at each operator prompt:

    proc = Procedure(client, "abs_bleed_front")
    prompt = proc.start()
    while not prompt.finished:
        ...show prompt.text; for prompt.gate "press" / "release" / "pumpwait" watch proc.live() with
        PressureGate / PumpWatch until they say done...
        prompt = proc.answer(True)          # Continue / Yes  (False: No, or stop at an info step)
    proc.abort("operator stop")             # at any time: back to the default session

Safety (as in the firmware): procedures flagged with the wheel interlock read the ABS wheel speeds before every
actuation - a turning wheel (> 0.5 km/h) stops the procedure; if the speed cannot be read the operator is asked
once whether the bike is stationary. Every way out (end, abort, safety stop) sends 10 01 to the module.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources

from . import live, security, tables
from .ecu_session import nrc_text
from .uds import NegativeResponse, UdsError

# What this app offers. The others in procedures.json (key fob / anti-theft / EITMS / ACR) come later.
OFFERED = ("abs_bleed_front", "abs_bleed_rear", "abs_complete")

PRESS_KPA = 2000.0             # master-cylinder pressure above this = brake applied
RELEASE_KPA = 1000.0           # below this = brake released
CONFIRM_READS = 4              # consecutive reads (every 0.5 s) before a press / release gate passes
PUMP_MAX_S = 180.0             # pump-wait safety cap
PUMP_OSC_KPA = 700.0           # pressure swing over the recent reads that counts as "pumping"
PUMP_PULSES = 3                # the ABS runs three pump pulses
PUMP_IDLE_S = 25.0             # or: pump idle this long after it was seen running
KEEPALIVE_S = 2.0
WHEEL_MOVING_KMH = 0.5

SPEED_UNKNOWN_TEXT = ("WARNING: the wheel speed could not be read from the ABS. Only continue if the motorcycle is "
                      "stationary on a stand with both wheels still. Continue with the actuation?")


@dataclass(frozen=True)
class ProcDef:
    id: str
    name: str
    desc: str
    live_module: int
    wheel_interlock: bool
    steps: tuple[tuple[str, int, str, str, str], ...]     # kind, target CAN id, tag, text, note


@lru_cache(maxsize=None)
def _all() -> dict[str, ProcDef]:
    data = json.loads(resources.files("hd_diag.data").joinpath("procedures.json").read_text())
    return {p["id"]: ProcDef(p["id"], p["name"], p["desc"], p["live_module"], p["wheel_interlock"],
                             tuple(tuple(s) for s in p["steps"])) for p in data["procedures"]}


def procedures() -> list[ProcDef]:
    """The procedures this app offers."""
    return [_all()[i] for i in OFFERED]


def find(proc_id: str) -> ProcDef:
    if proc_id not in OFFERED:
        raise KeyError(f"unknown procedure '{proc_id}' (available: {', '.join(OFFERED)})")
    return _all()[proc_id]


@dataclass
class Prompt:
    kind: str                  # "info" (Continue / Cancel), "confirm" (Yes / No), "input", "done", "abort"
    text: str
    gate: str = ""             # "press" / "release" / "pumpwait": wait for the brake (see PressureGate / PumpWatch)
    field: str = ""            # input spec ("hex:N", "num:MIN:MAX", "text:N", "ascii:N")
    stage: int = 0
    total: int = 0
    note: str = ""
    telem: str = ""

    @property
    def finished(self) -> bool:
        return self.kind in ("done", "abort")

    @property
    def question(self) -> bool:
        return self.kind == "confirm"


@dataclass
class Live:
    mc_kpa: float | None       # master-cylinder pressure of the procedure's circuit
    pump: bool                 # ABS pump motor running


class Procedure:
    def __init__(self, client, proc_id: str, *, clock: Callable[[], float] = time.monotonic,
                 log: Callable[[str], None] | None = None):
        self.client = client
        self.proc = find(proc_id)
        self.clock = clock
        self.log: list[str] = []
        self._log_cb = log
        self.live_module = tables.module(self.proc.live_module or tables.module("ABS").request_id)
        self.rear = "rear" in self.proc.id
        self.pos = 0
        self.active = self.done = self.aborted = False
        self.note = ""
        self.telem = ""
        self.input = ""
        self.pump_reply = ""
        self._speed_pending = False
        self._speed_confirmed = False
        self._layouts: dict[int, live.Layout] = {}
        self._reply = b""
        self._last_tx = clock()

    # ---- public -----------------------------------------------------------------------------------------------
    def start(self) -> Prompt:
        self.pos, self.active, self.done, self.aborted = 0, True, False, False
        self._speed_pending = self._speed_confirmed = False
        self.note = self.telem = self.input = self.pump_reply = ""
        self._say(f"START: {self.proc.name}")
        self._send(self.live_module, b"\x3E\x80", reply=False)       # prime (first frame after idle often lost)
        self._present()
        return self.prompt()

    def answer(self, yes: bool = True, value: str | None = None) -> Prompt:
        """Continue / Yes (True) or Cancel / No (False); `value` for an input step."""
        if not self.active or self.done or self.aborted:
            return self.prompt()
        if self._speed_pending:
            self._speed_pending = False
            if not yes:
                return self.abort("wheel speed unknown - operator declined")
            self._speed_confirmed = True
            self._say("operator confirmed actuation with wheel speed UNKNOWN")
            self._present()                                            # re-runs the same actuation
            return self.prompt()
        kind, _target, tag, _text, note = self.proc.steps[self.pos]
        if kind == "input":
            if not value:
                return self.prompt()
            self.input = value.encode().hex().upper() if note.startswith("ascii") else value
            self.pos += 1
        elif kind == "confirm":
            if tag == "gate_a" and not yes:
                self.pos = self._find_tag("gate_b")
            elif tag == "gate_b" and not yes:
                self.pos = self._find_tag("finalize")
            elif tag == "complete_q" and not yes:
                self.pos = len(self.proc.steps) - 1
            else:
                self.pos += 1
        else:
            if not yes:
                return self.abort("operator stop")
            self.pos += 1
        self._present()
        return self.prompt()

    def abort(self, reason: str = "abort") -> Prompt:
        self._say(f"ABORT: {reason}")
        if self.active:
            self._teardown()
        self.aborted, self.active = True, False
        self.note = f"{self.proc.name} stopped ({reason}). Module returned to default session."
        return self.prompt()

    def prompt(self) -> Prompt:
        steps = self.proc.steps
        step = steps[self.pos] if 0 <= self.pos < len(steps) else None
        common = dict(stage=self.pos, total=len(steps), note=self.note, telem=self.telem)
        if self.aborted:
            return Prompt("abort", self.note, **common)
        if self.done or step is None:
            return Prompt("done", self.note, **common)
        if self._speed_pending:
            return Prompt("confirm", SPEED_UNKNOWN_TEXT, **common)
        kind, _target, _tag, text, note = step
        gate = note if kind in ("info", "confirm") and note in ("press", "release", "pumpwait") else ""
        return Prompt(kind if kind in ("confirm", "input") else "info", text, gate=gate,
                      field=note if kind == "input" else "", **common)

    def live(self) -> Live:
        """Master-cylinder pressure of this procedure's circuit and the pump state (for the gates)."""
        frame = self._frame()
        if frame is None:
            return Live(None, False)
        mc = frame.get("rear_master_cylinder_pressure" if self.rear else "front_master_cylinder_pressure")
        pump = frame.get("pump_motor_status")
        return Live(mc.value if mc is not None else None, bool(pump is not None and pump.value))

    def tick(self) -> None:
        """Keep the module's session open while the operator reads a prompt (3E 80 every 2 s)."""
        if self.active and self.clock() - self._last_tx >= KEEPALIVE_S:
            self._send(self.live_module, b"\x3E\x80", reply=False)

    # ---- engine -----------------------------------------------------------------------------------------------
    def _say(self, text: str) -> None:
        line = f"[{self.proc.id}] {text}"
        self.log.append(line)
        if self._log_cb:
            self._log_cb(line)

    def _send(self, target: int | tables.Module, request: bytes, reply: bool = True) -> tuple[bool, str]:
        """Send; returns (positive, "OK" / NRC text / "no reply"). Never raises."""
        module = target if isinstance(target, tables.Module) else tables.module(target)
        self._last_tx = self.clock()
        try:
            if not reply:
                self.client.request(module, request, expect_response=False)
                return True, "sent"
            self._reply = self.client.request(module, request)
            return True, "OK"
        except NegativeResponse as exc:
            return False, f"{nrc_text(exc.nrc)} (NRC 0x{exc.nrc:02X})"
        except UdsError:
            return False, "no reply"

    def _payload(self, text: str) -> bytes | None:
        try:
            return bytes.fromhex(text.replace("{V}", self.input))
        except ValueError:
            return None

    def _find_tag(self, tag: str) -> int:
        return next((i for i, s in enumerate(self.proc.steps) if s[2] == tag), len(self.proc.steps) - 1)

    def _teardown(self) -> None:
        ok, what = self._send(self.live_module, b"\x10\x01")
        self._say(f"SENT 10 01 -> default session (teardown): {what}")
        self.active = False

    def _frame(self) -> live.LiveFrame | None:
        module = self.live_module
        try:
            if module.request_id not in self._layouts:
                self._layouts[module.request_id] = live.identify_layout(self.client, module)
            self._last_tx = self.clock()
            return live.decode(self._layouts[module.request_id], self.client.read_did(module, live.LIVE_DID))
        except UdsError:
            return None

    def _snapshot(self) -> tuple[bool, float | None, float | None]:
        """Refresh the telemetry line; (have live data, front speed, rear speed)."""
        if not self.proc.live_module:
            return False, None, None
        frame = self._frame()
        if frame is None:
            self.telem = "no live data"
            return False, None, None

        def value(key):
            v = frame.get(key)
            return v.value if v is not None else None
        parts = []
        for key, label in (("front_caliper_circuit_pressure", "F-cal"), ("front_master_cylinder_pressure", "F-mc"),
                           ("rear_caliper_circuit_pressure", "R-cal"), ("rear_master_cylinder_pressure", "R-mc")):
            if (v := value(key)) is not None:
                parts.append(f"{label} {v:.1f}")
        if (pump := value("pump_motor_status")) is not None:
            parts.append(f"pump {'ON' if pump else 'off'}")
        front, rear = value("front_wheel_speed"), value("rear_wheel_speed")
        battery = value("abs_ecu_module_voltage")
        parts.append(f"spd F{front or 0:.0f}/R{rear or 0:.0f} km/h" + (f" batt {battery:.1f}V" if battery else ""))
        self.telem = " ".join(parts)
        return True, front, rear

    def _present(self) -> None:
        """Run command steps from pos until a prompt, the end or a safety stop."""
        steps = self.proc.steps
        while self.active and self.pos < len(steps):
            kind, target, _tag, text, note = steps[self.pos]
            if kind in ("info", "confirm", "input"):
                self._snapshot()
                self.note = note
                self._say(f"{kind}: {text}")
                return
            if kind in ("session", "send"):
                ok, what = self._send(target, self._payload(text) or b"")
                self._say(f"SENT {target:03X} {text} ({note}) -> {what}")
            elif kind == "seed":
                ok, what = self._send(target or self.live_module.request_id, self._payload(text) or b"")
                self._say(f"27 01 -> {'seed ' + self._reply[2:].hex().upper() if ok else what} (informational)")
            elif kind == "unlock":
                self._unlock(target, text)
            elif kind == "liveread":
                self._snapshot()
                self._say(f"read {target:03X} {text} -> {self.telem}")
            elif kind == "actuate":
                if self.proc.wheel_interlock and not self._wheels_ok():
                    return
                request = self._payload(text)
                if request:
                    started = self.clock()
                    ok, what = self._send(target, request)
                    self._say(f"SENT {target:03X} 2F {text} -> {what}")
                    if text.startswith("2FFB02"):
                        self.pump_reply = f"{what} after {(self.clock() - started) * 1000:.0f} ms"
                    self.note = f"actuated {target:03X} {text}"
                self._snapshot()
            elif kind == "write":
                request = self._payload(text)
                if request:
                    ok, what = self._send(target, request)
                    self._say(f"SENT {target:03X} 2E {text} -> {what}")
                    self.note = f"wrote {target:03X} ({note}) -> {'OK' if ok else 'rejected'}"
                else:
                    self.note = "write skipped (no/invalid value)"
            elif kind == "dwell":
                end = self.clock() + min(max(int(text or 0), 0), 5000) / 1000
                while True:
                    self._snapshot()
                    if self.clock() >= end:
                        break
                    time.sleep(0.05)
            elif kind == "bitwrite":
                self._say("configuration bit writes are not supported in this version - step skipped")
            elif kind == "end":
                self._teardown()
                self.done = True
                self.note = f"{self.proc.name} complete. Module returned to default session."
                return
            self.pos += 1
        if self.pos >= len(steps):
            self.done = True

    def _wheels_ok(self) -> bool:
        have, front, rear = self._snapshot()
        if (not have or (front is None and rear is None)) and not self._speed_confirmed:
            self._say("wheel speed unknown - waiting for operator confirmation before actuation")
            self._speed_pending = True
            self.note = "wheel speed unknown"
            return False
        if (front or 0) > WHEEL_MOVING_KMH or (rear or 0) > WHEEL_MOVING_KMH:
            self.note = (f"SAFETY STOP: wheels turning (F{front or 0:.0f}/R{rear or 0:.0f} km/h). "
                         f"Actuation blocked.")
            self._say(self.note)
            self.aborted = True
            self._teardown()
            return False
        return True

    def _unlock(self, target: int, mode: str) -> None:
        ok, what = self._send(target, b"\x27\x01")
        if not ok or len(self._reply) < 3:
            self.note = "security seed request failed"
            self._say(f"27 01 unlock: {what} - continuing (writes may be denied)")
            return
        seed = self._reply[2:]
        if not any(seed):
            self.note = "no unlock required"
            self._say("27 01 seed=0 -> no unlock required (key not sent)")
            return
        key = None
        if mode == "1":
            key = security.bcm_key(seed)
        elif mode == "2":
            key = security.spdo_key(seed)
        elif mode == "3":
            key = security.abs_key(seed)
        elif mode.upper() == "B":
            ids = {}
            for did in (0xF1EA, 0xF1F4, 0xF1EC):
                ok, _ = self._send(target, bytes((0x22, did >> 8, did & 0xFF)))
                ids[did] = self._reply if ok else None
            key = security.ecm_key(seed, security.ecm_flag(ids[0xF1F4]),
                                   security.ecm_select_table(ids[0xF1EA], ids[0xF1F4], ids[0xF1EC]))
        if key is None:
            self.note = "no key computed for this module"
            self._say(f"27 01 seed={seed.hex().upper()} but no key computed (mode {mode})")
            return
        ok, what = self._send(target, b"\x27\x02" + key)
        self.note = "module unlocked" if ok else "unlock rejected"
        self._say(f"27 01 seed={seed.hex().upper()} -> 27 02 -> {'UNLOCKED' if ok else what}")


# ---- the operator gates (the web UI's procLiveTick) ---------------------------------------------------------------
@dataclass
class PressureGate:
    """press / release: passes after CONFIRM_READS consecutive reads above PRESS_KPA / below RELEASE_KPA."""
    gate: str
    count: int = 0

    def update(self, kpa: float | None) -> bool:
        ok = kpa is not None and (kpa > PRESS_KPA if self.gate == "press" else kpa < RELEASE_KPA)
        self.count = self.count + 1 if ok else 0
        return self.done

    @property
    def done(self) -> bool:
        return self.count >= CONFIRM_READS

    @property
    def progress(self) -> float:
        return min(1.0, self.count / CONFIRM_READS)

    def hint(self, kpa: float | None) -> str:
        if kpa is None:
            return "Brake pressure: reading..."
        if self.gate == "press":
            text = "holding..." if kpa > PRESS_KPA else f"press the brake - needs over {PRESS_KPA:.0f} kPa"
        else:
            text = "released..." if kpa < RELEASE_KPA else f"release the brake - needs under {RELEASE_KPA:.0f} kPa"
        return f"Brake pressure: {kpa:.0f} kPa - {text}"


@dataclass
class PumpWatch:
    """pumpwait: counts the ABS pump pulses (running -> idle) and checks the operator keeps pumping the lever."""
    clock: Callable[[], float] = time.monotonic
    started: float = 0.0
    pulses: int = 0
    seen_on: bool = False
    last_on: float = 0.0
    prev_on: bool = False
    ring: list[float] = field(default_factory=list)

    def __post_init__(self):
        self.started = self.last_on = self.clock()

    def update(self, kpa: float | None, pump_on: bool) -> None:
        now = self.clock()
        if self.prev_on and not pump_on:
            self.pulses += 1
        self.prev_on = pump_on
        if pump_on:
            self.seen_on, self.last_on = True, now
        self.ring.append(kpa if kpa is not None else (self.ring[-1] if self.ring else 0.0))
        del self.ring[:-8]

    @property
    def elapsed(self) -> float:
        return self.clock() - self.started

    @property
    def pumping(self) -> bool:
        return len(self.ring) >= 2 and max(self.ring) - min(self.ring) > PUMP_OSC_KPA

    @property
    def complete(self) -> bool:
        return self.pulses >= PUMP_PULSES or (self.seen_on and self.clock() - self.last_on > PUMP_IDLE_S)

    @property
    def timed_out(self) -> bool:
        return self.elapsed > PUMP_MAX_S

    def pump_text(self) -> str:
        if self.prev_on:
            return f"RUNNING (pulse {min(self.pulses + 1, PUMP_PULSES)} of {PUMP_PULSES})"
        if self.seen_on:
            return f"idle - {self.pulses} of {PUMP_PULSES} pulses"
        return "not reported"
