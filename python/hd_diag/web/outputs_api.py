# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Output tests for the web UI: /api/{ecm,bcm,abs,spdo}/outputs/* (routes_outputs.cpp), run by OutputSession
with every firmware safety rule - interlocks, time limits, keep-alive and the 4 s operator deadman."""
from __future__ import annotations

from .. import outputs
from ..output_session import OutputRefused, OutputSession, SpeedUnknown
from .api import route

BASES = {"ecm": "ECM", "bcm": "BCM", "abs": "ABS", "spdo": "SPEEDO"}
MODES = {"pulse": 1, "onoff": 2, "adjust": 3}
START_OPS = {"pulse": ("fire",), "onoff": ("on",), "adjust": ("arm", "set")}
STATUS_INTERVAL = 1.0          # ECMO_STATUS_MS: status pushed over the WebSocket at least this often
ABS_CLEANUP = {"type": "actuator_cleanup", "module": "abs", "ok": True, "reset_frame": "04 2F 05 40 00 00 00 00",
               "session_reset": "02 10 01 00 00 00 00 00",
               "message": "ABS output tests closed - control returned to the ABS and its default session restored."}
ECM_CLEANUP = {"type": "actuator_cleanup", "module": "ecm", "ok": True, "session_reset": "02 10 01 00 00 00 00 00",
               "message": "All output tests returned to ECU control and default session restored."}


class OutputsApi:
    def __init__(self, api):
        self.api = api
        self.sessions: dict[str, OutputSession] = {}       # "ecm" -> session (open while its page is)
        self._dirty: set[str] = set()
        self._last_status: dict[str, float] = {}

    # ---- helpers ----------------------------------------------------------------------------------------------
    def _session(self, kind: str) -> OutputSession:
        session = self.sessions.get(kind)
        if session is None:
            session = OutputSession(self.api.client, BASES[kind], clock=self.api.clock)
            self.sessions[kind] = session
        return session

    def catalog(self, kind: str, session: OutputSession) -> dict:
        module = BASES[kind]
        out = []
        for k in session.kinds:
            item = {"key": k.key, "name": k.name, "mode": MODES[k.mode], "secure": k.secure,
                    "engine_on": k.engine == "running", "engine_off": k.engine == "off", "delay": k.delay_s,
                    "steps": [s.value for s in k.steps], "warn": k.warn}
            out.append(item)
        profile = session.profile
        return {"type": f"{kind}_out", "event": "catalog", "ok": True, "cal": session.ident or "",
                "profile": profile.index if profile else -1, "profile_name": profile.name if profile else "none",
                "auto": not session.manual_profile,
                "profiles": [{"id": p.index, "name": p.name, "count": len(p.kinds)} for p in outputs.profiles(module)],
                "outputs": out}

    def status(self, kind: str) -> dict:
        session = self.sessions.get(kind)
        states = {}
        if session is not None:
            for k in session.kinds:
                running = session.running.get(k.key)
                states[k.key] = {"s": (2 if k.mode == "pulse" else 1) if running else 0,
                                 "v": running.step if running else 0}
        return {"type": f"{kind}_out", "event": "status", "page": session is not None,
                "session": bool(session and session.session_active), "unlocked": bool(session and session.unlocked),
                "rpm": round(session.rpm or 0.0) if session else 0, "batt": round(session.battery or 0.0, 1)
                if session else 0.0, "running": bool(session and session.engine_running),
                "msg": session.message if session else "", "outputs": states}

    def _close(self, kind: str, reason: str) -> None:
        session = self.sessions.pop(kind, None)
        if session is not None:
            session.close(reason)

    # ---- routes -----------------------------------------------------------------------------------------------
    def _enter(self, kind: str):
        self.api.set_stream(False)
        session = self._session(kind)
        session.identify()
        self._dirty.add(kind)
        return self.catalog(kind, session)

    def _cmd(self, kind: str, args: dict):
        key, op = args.get("key", ""), args.get("op", "")
        session = self.sessions.get(kind)
        result = {"ok": False, "msg": ""}
        if kind == "abs":
            result["speed_unknown"] = False
        if session is None:
            result["msg"] = "Open the output tests page first"
            return result
        self._dirty.add(kind)
        try:
            output = session.kind(key)
        except OutputRefused as exc:
            result["msg"] = str(exc)
            return result
        if op in ("off", "stop"):
            result.update(ok=True, msg=session.stop(key))
            return result
        if op not in START_OPS[output.mode]:
            result["msg"] = session._say(f"Operation '{op}' is not valid for {output.name}")
            return result
        if kind == "ecm" and args.get("neutral") != "1":
            result["msg"] = session._say("Confirm that the gearbox is in neutral first")
            return result
        step = None
        if op == "set":
            try:
                step = int(args.get("value", "0"))
            except ValueError:
                step = 0
            if not 0 <= step < len(output.steps):
                step = 0
        try:
            result.update(ok=True, msg=session.start(key, step=step,
                                                     allow_unknown_speed=args.get("confirm_speed") == "1"))
        except SpeedUnknown as exc:
            result.update(msg=str(exc), speed_unknown=True)
        except OutputRefused as exc:
            result["msg"] = str(exc)
        return result

    def _status(self, kind: str):
        return self.status(kind)

    def _exit(self, kind: str, args: dict):
        session = self.sessions.get(kind)
        if session is not None:
            if "keep" in args:
                session.release_all("manual return")
                self._dirty.add(kind)
            else:
                self._close(kind, "page closed")
        return {"ok": True}

    def _profile(self, kind: str, args: dict):
        session = self.sessions.get(kind)
        if session is None:
            return 400, {"ok": False}
        value = args.get("set", "")
        try:
            index = None if value == "auto" else int(value)
            if index is not None and not 0 <= index < len(outputs.profiles(BASES[kind])):
                raise ValueError
        except ValueError:
            return 400, {"ok": False}
        session.set_profile(index)
        self._dirty.add(kind)
        return self.catalog(kind, session)

    # One set of routes per module (the firmware registers the same five per module).
    @route("GET", "/api/ecm/outputs")
    def ecm_enter(self, args): return self._enter("ecm")
    @route("POST", "/api/ecm/outputs/cmd")
    def ecm_cmd(self, args): return self._cmd("ecm", args)
    @route("GET", "/api/ecm/outputs/status")
    def ecm_status(self, args): return self._status("ecm")
    @route("POST", "/api/ecm/outputs/exit")
    def ecm_exit(self, args): return self._exit("ecm", args)
    @route("POST", "/api/ecm/outputs/profile")
    def ecm_profile(self, args): return self._profile("ecm", args)

    @route("GET", "/api/bcm/outputs")
    def bcm_enter(self, args): return self._enter("bcm")
    @route("POST", "/api/bcm/outputs/cmd")
    def bcm_cmd(self, args): return self._cmd("bcm", args)
    @route("GET", "/api/bcm/outputs/status")
    def bcm_status(self, args): return self._status("bcm")
    @route("POST", "/api/bcm/outputs/exit")
    def bcm_exit(self, args): return self._exit("bcm", args)
    @route("POST", "/api/bcm/outputs/profile")
    def bcm_profile(self, args): return self._profile("bcm", args)

    @route("GET", "/api/abs/outputs")
    def abs_enter(self, args): return self._enter("abs")
    @route("POST", "/api/abs/outputs/cmd")
    def abs_cmd(self, args): return self._cmd("abs", args)
    @route("GET", "/api/abs/outputs/status")
    def abs_status(self, args): return self._status("abs")
    @route("POST", "/api/abs/outputs/exit")
    def abs_exit(self, args): return self._exit("abs", args)
    @route("POST", "/api/abs/outputs/profile")
    def abs_profile(self, args): return self._profile("abs", args)

    @route("GET", "/api/spdo/outputs")
    def spdo_enter(self, args): return self._enter("spdo")
    @route("POST", "/api/spdo/outputs/cmd")
    def spdo_cmd(self, args): return self._cmd("spdo", args)
    @route("GET", "/api/spdo/outputs/status")
    def spdo_status(self, args): return self._status("spdo")
    @route("POST", "/api/spdo/outputs/exit")
    def spdo_exit(self, args): return self._exit("spdo", args)
    @route("POST", "/api/spdo/outputs/profile")
    def spdo_profile(self, args): return self._profile("spdo", args)

    @route("POST", "/api/uds/outputs")
    def legacy_output(self, args):
        """The pre-database ABS pump test. The web UI now uses /api/abs/outputs for every ABS test."""
        return 404, {"ok": False, "error": "Output tests moved to /api/<module>/outputs - use the Output Tests page"}

    @route("POST", "/api/uds/outputs/cleanup")
    def legacy_cleanup(self, args):
        is_abs = (args.get("module") or "").lower() == "abs" or "abs" in self.sessions
        self.exit_all("failsafe")
        reply = ABS_CLEANUP if is_abs else ECM_CLEANUP
        self.api.broadcast(reply)
        return reply

    # ---- WebSocket actions, timers, failsafe ------------------------------------------------------------------
    def ws_action(self, action: str, msg: dict) -> bool:
        if action == "heartbeat":
            return True
        if action in ("cleanup_outputs", "cleanup_abs_outputs"):
            is_abs = action == "cleanup_abs_outputs" or "abs" in self.sessions
            self.exit_all("cleanup")
            self.api.broadcast(ABS_CLEANUP if is_abs else ECM_CLEANUP)
            return True
        if action in ("enter_outputs", "enter_abs_outputs"):
            return True
        if action in ("control_output", "control_abs_output"):
            self.api.broadcast({"type": "ecm_out", "event": "status",
                                "msg": "Legacy control_output is no longer used - use the Output Tests page"})
            return True
        return False

    def operator_alive(self) -> None:
        for session in self.sessions.values():
            session.heartbeat()

    def tick(self) -> None:
        now = self.api.clock()
        for kind, session in list(self.sessions.items()):
            lost = bool(session.running) and now - session._last_heartbeat >= session.heartbeat_timeout
            if session.tick():
                self._dirty.add(kind)
            if lost:
                self.api.broadcast({"type": "failsafe", "reason": "heartbeat",
                                    "message": "Lost contact with the web UI for 4 s - all outputs were returned "
                                               "to the ECUs."})
            if kind in self._dirty or now - self._last_status.get(kind, 0.0) >= STATUS_INTERVAL:
                self._dirty.discard(kind)
                self._last_status[kind] = now
                self.api.broadcast(self.status(kind))

    def exit_all(self, reason: str) -> None:
        for kind in list(self.sessions):
            self._close(kind, reason)

    def failsafe(self, reason: str) -> None:
        self.exit_all(reason)
