# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Special functions, guided procedures and the security tools for the web UI (routes_special.cpp,
routes_tools.cpp), answered by EcmSpecial, ModuleConfig, HandControls, Procedure and the secure.py classes.

Everything secure.py gates (anti-theft PIN, key fobs, TPMS sensor IDs, ECM pairing, VIN writes, the speedometer's
identity blocks) answers 403 {"error": "disclaimer_required"} until the operator has accepted the disclaimer in
this login session - the page served by hd-diag then shows it and retries."""
from __future__ import annotations

from .. import live, procedure, special
from ..config import HC_OPTIONS, ConfigRefused, HandControls, ModuleConfig, profiles
from ..ecu_session import Refused
from ..secure import (DISCLAIMER, PIN_LABEL, BcmSecurity, DisclaimerNotAccepted, EcmPairing, Identity,
                      SpeedoIdBlocks)
from ..uds import UdsError
from .api import route

ECM_TYPES = {"idle": 1, "cfgbit": 6, "reset": 3, "pair": 4, "speedo": 5, "unsupported": 9}   # ecm_special_data.h
CFG_KINDS = {"bcm": "BCM", "spdo": "SPEEDO", "rad": "RADIO"}
DISCLAIMER_REPLY = {"ok": False, "error": "disclaimer_required", "msg": DISCLAIMER}
ABS_CATALOG = {
    "type": "abs_spc", "event": "catalog", "ok": True, "cal": "", "profile": 0, "profile_name": "ABS", "auto": True,
    "profiles": [], "functions": [
        {"key": "abs_bleed_front", "proc": "abs_bleed_front", "name": "ABS bleed - Front circuit", "type": 9,
         "delay": 0, "quiet": True,
         "desc": "Guided front brake bleed and ABS air-purge. Follow the on-screen steps - the tool cycles the ABS "
                 "pump and valves while you work the front brake lever. Bike on a stand, wheels off the ground, "
                 "engine off, ignition on."},
        {"key": "abs_bleed_rear", "proc": "abs_bleed_rear", "name": "ABS bleed - Rear circuit", "type": 9,
         "delay": 0, "quiet": True,
         "desc": "Guided rear brake bleed and ABS air-purge. Follow the on-screen steps - the tool cycles the ABS "
                 "pump and valves while you work the rear brake pedal. Bike on a stand, wheels off the ground, "
                 "engine off, ignition on."}]}
LHC_CATALOG = {
    "ok": True, "cal": "LHC", "profile_name": "Hand controls", "profile": 0, "auto": True, "profiles": [],
    "functions": [{"key": "hc_cruise", "type": 6, "name": "Cruise / Push-to-Talk side",
                   "desc": "Which grip has cruise control and which has push-to-talk. Writes both hand-control "
                           "modules (LHC + RHC).", "opts": list(HC_OPTIONS), "warn": ""}]}
TPMS_FUNCTIONS = [
    {"key": "tpms11", "name": "TPMS replacement (status)", "type": 8, "warn": "",
     "desc": "Tire Pressure Monitoring Sensors status, Front and Rear. Read-only here: the write encoding for this "
             "field talks to two other module addresses with an unverified bit layout, so changing it is not offered "
             "to avoid mis-configuring the tire monitoring."},
    {"key": "tpms12", "name": "TPMS sensor ID assignment", "type": 7,
     "warn": "Do you really want to assign Front and Rear Sensor ID?",
     "desc": "Manually assign the Tire Pressure Sensor identification in the BCM. Use the sensor ID printed on the "
             "sensor body."}]


def reply(ok: bool, msg: str, **extra) -> dict:
    return {"ok": ok, "msg": msg, **extra}


def _int(text: str | None, default: int = 0) -> int:
    try:
        return int(text or "")
    except ValueError:
        return default


class SpecialApi:
    def __init__(self, api):
        self.api = api
        self.ecm: special.EcmSpecial | None = None
        self.cfg: dict[str, ModuleConfig] = {}
        self.hand: HandControls | None = None
        self.bcm_secure = BcmSecurity(api.client)
        self.proc: procedure.Procedure | None = None
        self._layout: live.Layout | None = None

    # ---- helpers ----------------------------------------------------------------------------------------------
    @property
    def accepted(self) -> bool:
        return bool(getattr(self.api, "accepted", False))

    def _guard(self, work):
        """Run one operation: a refusal becomes {"ok": false, "msg": ...}; a missing disclaimer a 403."""
        try:
            return work()
        except DisclaimerNotAccepted:
            return 403, dict(DISCLAIMER_REPLY)
        except Refused as exc:
            return reply(False, str(exc))
        except UdsError as exc:
            return reply(False, f"No valid answer from the module ({exc})")

    def _gate(self):
        if not self.accepted:
            raise DisclaimerNotAccepted(DISCLAIMER)

    # ---- ECM --------------------------------------------------------------------------------------------------
    def _ecm(self) -> special.EcmSpecial:
        if self.ecm is None:
            self.ecm = special.EcmSpecial(self.api.client, clock=self.api.clock)
        return self.ecm

    def ecm_catalog(self) -> dict:
        sp = self._ecm()
        functions = []
        for k in sp.profile.kinds:
            fn = {"key": k.key, "name": k.name, "type": ECM_TYPES.get(k.type, 9), "desc": k.desc, "note": k.note,
                  "min": k.vmin, "max": k.vmax, "step": k.step, "delay": k.delay_ms // 1000}
            if k.type == "cfgbit":
                fn["opts"] = ["Disabled", "Enabled"]
            functions.append(fn)
        return {"type": "ecm_spc", "event": "catalog", "ok": True, "cal": sp.ident or "", "profile": sp.profile.index,
                "profile_name": sp.profile.name, "auto": not sp.manual_profile,
                "profiles": [{"id": p.index, "name": p.name, "count": len(p.kinds)} for p in special.profiles()],
                "functions": functions}

    def _ecm_kind(self, key: str) -> special.SpecialKind:
        kind = next((k for k in self._ecm().profile.kinds if k.key == key), None)
        if kind is None:
            raise special.SpecialRefused("Function not available for this calibration")
        return kind

    def _engine(self) -> tuple[int | None, int]:
        """(rpm or None, engine temperature) from the ECM's live block."""
        try:
            if self._layout is None:
                self._layout = live.identify_layout(self.api.client, self._ecm().module)
            frame = live.decode(self._layout, self.api.client.read_did(self._ecm().module, live.LIVE_DID))
        except UdsError:
            return None, 0
        rpm = frame.get("engine_speed") if frame else None
        temp = frame.get("engine_temperature") if frame else None
        rpm_value = round(rpm.value) if rpm is not None and rpm.value is not None else None
        self._ecm().rpm = rpm_value
        return rpm_value, round(temp.value) if temp is not None and temp.value is not None else 0

    @route("GET", "/api/ecm/special")
    def ecm_enter(self, args):
        self.api.set_stream(False)
        self._ecm().identify()
        return self.ecm_catalog()

    @route("POST", "/api/ecm/special/read")
    def ecm_read(self, args):
        def work():
            sp, kind = self._ecm(), self._ecm_kind(args.get("key", ""))
            rpm, temp = self._engine()
            engine_on = rpm is not None and rpm >= special.ENGINE_RUNNING
            if kind.type == "idle":
                value = sp.read_idle()
                return reply(True, sp.message, idle=value, rpm=rpm or 0, temp=temp, engine_on=engine_on)
            if kind.type == "cfgbit":
                state = sp.read_cfgbit(kind.key)
                return reply(True, sp.message, option=int(state.enabled), text="Enabled" if state.enabled else "Disabled",
                             enabled=state.enabled, len=len(state.block), block=state.block.hex().upper(),
                             changed=state.changed)
            if kind.type == "speedo":
                value = sp.read_speedo_cal()
                return reply(True, sp.message, value=value, engine_on=engine_on)
            if kind.type in ("reset", "pair"):
                return reply(rpm is not None, "ECM reachable" if rpm is not None else "No engine data from ECM",
                             rpm=-1 if rpm is None else rpm, engine_on=engine_on)
            return reply(False, kind.note or "Not supported")
        return self._guard(work)

    @route("POST", "/api/ecm/special/run")
    def ecm_run(self, args):
        value = _int(args.get("value"))
        if args.get("confirm") == "1" and "value" not in args:
            value = 1

        def work():
            sp, kind = self._ecm(), self._ecm_kind(args.get("key", ""))
            if sp.busy:
                return reply(False, f"{sp.busy_name} is still in progress")
            if kind.type == "idle":
                sp.write_idle(value)
                return reply(True, sp.message)
            if kind.type == "cfgbit":
                text = sp.write_cfgbit(kind.key, bool(value))
                return reply(True, text, option=1 if value else 0, text="Enabled" if value else "Disabled",
                             changed="already" not in text)
            if kind.type == "reset":
                return reply(True, sp.afv_reset())
            if kind.type == "pair":
                self._gate()
                if value != 1:
                    return reply(False, "Pairing needs explicit confirmation")
                rpm, _ = self._engine()
                if rpm is not None and rpm >= special.ENGINE_RUNNING:
                    return reply(False, "Switch the engine off (ignition on) before pairing")
                sp.close()
                return reply(True, EcmPairing(self.api.client, accepted=True, clock=self.api.clock).run())
            if kind.type == "speedo":
                sp.write_speedo_cal(value)
                return reply(True, sp.message)
            return reply(False, kind.note or "Not supported")
        return self._guard(work)

    @route("POST", "/api/ecm/special/restore")
    def ecm_restore(self, args):
        def work():
            kind = self._ecm_kind(args.get("key", ""))
            if kind.type != "cfgbit":
                return reply(False, "Nothing to restore for this function")
            return reply(True, self._ecm().restore_cfg())
        return self._guard(work)

    @route("GET", "/api/ecm/special/status")
    def ecm_status(self, args):
        sp = self.ecm
        return {"type": "ecm_spc", "event": "status", "active": sp is not None,
                "session": bool(sp and sp.session_active), "unlocked": bool(sp and sp.unlocked),
                "busy": bool(sp and sp.busy), "busy_left": int(sp.remaining()) if sp else 0,
                "backup": bool(sp and sp.cfg_backup is not None), "msg": sp.message if sp else ""}

    @route("POST", "/api/ecm/special/exit")
    def ecm_exit(self, args):
        if self.ecm is not None:
            self.ecm.close()
            self.ecm = None
        return {"ok": True}

    @route("POST", "/api/ecm/special/profile")
    def ecm_profile(self, args):
        value = args.get("set", "")
        index = None if value == "auto" else _int(value, -1)
        if index is not None and not 0 <= index < len(special.profiles()):
            return 400, {"ok": False}
        self._ecm().set_profile(index)
        return self.ecm_catalog()

    @route("POST", "/api/ecm/special/tps_reset")
    def ecm_tps_reset(self, args):
        return self._guard(lambda: reply(True, self._ecm().tps_reset()))

    @route("POST", "/api/ecm/special/relearn")
    def ecm_relearn(self, args):
        return self._guard(lambda: reply(True, self._ecm().clear_adaptations()))

    # ---- VIN (ECM, ABS, SPDO, RAD) ----------------------------------------------------------------------------
    def _vin_read(self, module: str):
        def work():
            ident = Identity(self.api.client, module, accepted=True, clock=self.api.clock)
            vin = ident.read_vin()
            return reply(True, ident.message, vin=vin)
        return self._guard(work)

    def _vin_write(self, module: str, args):
        def work():
            self._gate()
            vin = args.get("vin", "").strip().upper()
            text = Identity(self.api.client, module, accepted=True, clock=self.api.clock).write_vin(vin)
            return reply("could not be verified" not in text, text, vin=vin)
        return self._guard(work)

    @route("POST", "/api/ecm/special/vin/read")
    def ecm_vin_read(self, args): return self._vin_read("ECM")
    @route("POST", "/api/ecm/special/vin/write")
    def ecm_vin_write(self, args): return self._vin_write("ECM", args)
    @route("POST", "/api/abs/special/vin/read")
    def abs_vin_read(self, args): return self._vin_read("ABS")
    @route("POST", "/api/abs/special/vin/write")
    def abs_vin_write(self, args): return self._vin_write("ABS", args)
    @route("POST", "/api/spdo/special/vin/read")
    def spdo_vin_read(self, args): return self._vin_read("SPEEDO")
    @route("POST", "/api/spdo/special/vin/write")
    def spdo_vin_write(self, args): return self._vin_write("SPEEDO", args)
    @route("POST", "/api/rad/special/vin/read")
    def rad_vin_read(self, args): return self._vin_read("RADIO")
    @route("POST", "/api/rad/special/vin/write")
    def rad_vin_write(self, args): return self._vin_write("RADIO", args)

    # ---- configuration options (BCM, SPDO, RAD) ---------------------------------------------------------------
    def _config(self, kind: str) -> ModuleConfig:
        cfg = self.cfg.get(kind)
        if cfg is None:
            cfg = ModuleConfig(self.api.client, CFG_KINDS[kind], clock=self.api.clock)
            self.cfg[kind] = cfg
        return cfg

    def cfg_catalog(self, kind: str) -> dict:
        cfg = self._config(kind)
        functions = []
        for fn in cfg.profile.functions:
            functions.append({"key": fn.key, "name": fn.name, "desc": fn.desc, "type": 6, "warn": fn.warn,
                              "opts": [o.text for o in fn.options]})
            if kind == "bcm" and fn.key == "fork_lock_switch":
                functions.extend(dict(f) for f in TPMS_FUNCTIONS)
        if kind == "bcm":
            return {"type": "bcm_spc", "ok": True, "cal": cfg.ident or "", "boost_label": PIN_LABEL, "auto": True,
                    "profile": 0, "profile_name": "BCM", "profiles": [], "functions": functions}
        return {"type": f"{kind}_spc", "ok": True, "cal": cfg.ident or "", "auto": not cfg.manual_profile,
                "profile": cfg.profile.index, "profile_name": cfg.profile.name,
                "profiles": [{"id": p.index, "name": p.name, "count": len(p.functions)}
                             for p in profiles(CFG_KINDS[kind])], "functions": functions}

    def _cfg_enter(self, kind: str):
        self.api.set_stream(False)
        self._config(kind).identify()
        return self.cfg_catalog(kind)

    def _cfg_read(self, kind: str, args):
        def work():
            cfg = self._config(kind)
            state = cfg.read(args.get("key", ""))
            return reply(True, cfg.message, option=state.option, text=state.text, byte=state.byte,
                         changed=state.changed)
        return self._guard(work)

    def _cfg_run(self, kind: str, args):
        def work():
            cfg = self._config(kind)
            state = cfg.set(args.get("key", ""), _int(args.get("value")), confirmed=args.get("confirm") == "1")
            return reply(True, cfg.message, option=state.option, text=state.text, byte=state.byte, changed=True)
        return self._guard(work)

    def _cfg_restore(self, kind: str, args):
        return self._guard(lambda: reply(True, self._config(kind).restore(args.get("key", ""))))

    def _cfg_exit(self, kind: str):
        cfg = self.cfg.pop(kind, None)
        if cfg is not None:
            cfg.close()
        if kind == "bcm":
            self.bcm_secure._end_session()
        return {"ok": True}

    def _cfg_profile(self, kind: str, args):
        value = args.get("set", "")
        index = None if value == "auto" else _int(value, -1)
        if index is not None and not 0 <= index < len(profiles(CFG_KINDS[kind])):
            return 400, {"ok": False}
        self._config(kind).set_profile(index)
        return self.cfg_catalog(kind)

    @route("GET", "/api/bcm/special")
    def bcm_enter(self, args): return self._cfg_enter("bcm")
    @route("POST", "/api/bcm/special/read")
    def bcm_read(self, args): return self._cfg_read("bcm", args)
    @route("POST", "/api/bcm/special/run")
    def bcm_run(self, args): return self._cfg_run("bcm", args)
    @route("POST", "/api/bcm/special/restore")
    def bcm_restore(self, args): return self._cfg_restore("bcm", args)
    @route("POST", "/api/bcm/special/exit")
    def bcm_exit(self, args): return self._cfg_exit("bcm")

    @route("GET", "/api/spdo/special")
    def spdo_enter(self, args): return self._cfg_enter("spdo")
    @route("POST", "/api/spdo/special/read")
    def spdo_read(self, args): return self._cfg_read("spdo", args)
    @route("POST", "/api/spdo/special/run")
    def spdo_run(self, args): return self._cfg_run("spdo", args)
    @route("POST", "/api/spdo/special/restore")
    def spdo_restore(self, args): return self._cfg_restore("spdo", args)
    @route("POST", "/api/spdo/special/exit")
    def spdo_exit(self, args): return self._cfg_exit("spdo")
    @route("POST", "/api/spdo/special/profile")
    def spdo_profile(self, args): return self._cfg_profile("spdo", args)

    @route("GET", "/api/rad/special")
    def rad_enter(self, args): return self._cfg_enter("rad")
    @route("POST", "/api/rad/special/read")
    def rad_read(self, args): return self._cfg_read("rad", args)
    @route("POST", "/api/rad/special/run")
    def rad_run(self, args): return self._cfg_run("rad", args)
    @route("POST", "/api/rad/special/restore")
    def rad_restore(self, args): return self._cfg_restore("rad", args)
    @route("POST", "/api/rad/special/exit")
    def rad_exit(self, args): return self._cfg_exit("rad")
    @route("POST", "/api/rad/special/profile")
    def rad_profile(self, args): return self._cfg_profile("rad", args)

    # ---- BCM security: anti-theft PIN ("boost" in the firmware's API), TPMS ----------------------------------
    def _bcm(self) -> BcmSecurity:
        self.bcm_secure.accepted = self.accepted
        self.bcm_secure.clock = self.api.clock
        return self.bcm_secure

    @route("POST", "/api/bcm/special/boost")
    def bcm_pin(self, args):
        def work():
            sec = self._bcm()
            pin = sec.pin_read()
            return reply(True, sec.message, value=pin, current=pin.encode().hex().upper())
        return self._guard(work)

    @route("POST", "/api/bcm/special/boost/apply")
    def bcm_pin_apply(self, args):
        def work():
            sec = self._bcm()
            old = sec._decode_pin(sec._pin_backup) if sec._pin_backup else ""
            digits = sec.pin_write(args.get("value", "").strip())
            return reply(True, sec.message, value=digits, old=old)
        return self._guard(work)

    @route("POST", "/api/bcm/special/boost/restore")
    def bcm_pin_restore(self, args):
        return self._guard(lambda: reply(True, self._bcm().pin_restore()))

    @route("POST", "/api/bcm/special/tpms11")
    def bcm_tpms11(self, args):
        def work():
            sec = self._bcm()
            byte = sec.tpms_status_read()
            return reply(True, sec.message, byte=byte)
        return self._guard(work)

    @route("POST", "/api/bcm/special/tpms12/read")
    def bcm_tpms12_read(self, args):
        def work():
            sec = self._bcm()
            sensors = sec.tpms_sensor_read()
            return reply(True, sec.message, front=sensors.front, rear=sensors.rear)
        return self._guard(work)

    @route("POST", "/api/bcm/special/tpms12/write")
    def bcm_tpms12_write(self, args):
        def work():
            sec = self._bcm()
            sensors = sec.tpms_sensor_write(args.get("front", ""), args.get("rear", ""), args.get("confirm") == "1")
            return reply(True, sec.message, front=sensors.front, rear=sensors.rear)
        return self._guard(work)

    @route("GET", "/api/bcm/pin_read")
    def tool_pin_read(self, args):
        def work():
            pin = self._bcm().pin_read()
            return {"ok": True, "unlocked": True, "conf": True, "pin": pin}
        return self._guard(work)

    @route("GET", "/api/bcm/fob_status")
    def tool_fob_status(self, args):
        def work():
            st = self._bcm().fob_status()
            return {"ok": True, "unlocked": True, "status": st.status, "fob1": st.fob1, "fob2": st.fob2,
                    "conf1": bool(st.fob1), "conf2": bool(st.fob2)}
        return self._guard(work)

    @route("POST", "/api/bcm/fob_write")
    def tool_fob_write(self, args):
        def work():
            sec = self._bcm()
            sec._gate()
            serials = {1: args.get("s1", "").strip(), 2: args.get("s2", "").strip()}
            if not any(serials.values()):
                return reply(False, "serial must be an even number of hex digits (up to 12 bytes)")
            failure = ""
            for slot, serial in serials.items():
                if serial and not failure:
                    try:
                        sec.fob_assign(slot, serial)
                    except DisclaimerNotAccepted:
                        raise
                    except Refused as exc:
                        failure = str(exc)
            fob1, fob2 = sec._slot_serial(1), sec._slot_serial(2)
            msg = f"Programming FOB failed - {failure}" if failure else "New Key FOB was assigned"
            return {"ok": not failure, "fob1": fob1, "fob2": fob2, "conf1": bool(fob1), "conf2": bool(fob2),
                    "msg": msg}
        return self._guard(work)

    # ---- speedometer identity blocks --------------------------------------------------------------------------
    @route("POST", "/api/spdo/special/idblocks")
    def spdo_idblocks(self, args):
        def work():
            blocks = SpeedoIdBlocks(self.api.client, accepted=self.accepted, clock=self.api.clock)
            blk157, blk158 = blocks.read()
            return reply(True, blocks.message, blk157=blk157, blk158=blk158)
        return self._guard(work)

    @route("POST", "/api/spdo/special/idblocks/write")
    def spdo_idblocks_write(self, args):
        def work():
            blocks = SpeedoIdBlocks(self.api.client, accepted=self.accepted, clock=self.api.clock)
            return reply(True, blocks.write(args.get("blk157", ""), args.get("blk158", "")))
        return self._guard(work)

    # ---- ABS (guided procedures only) and the hand controls ---------------------------------------------------
    @route("GET", "/api/abs/special")
    def abs_enter(self, args):
        self.api.set_stream(False)
        return ABS_CATALOG

    @route("POST", "/api/abs/special/run")
    def abs_run(self, args):
        return {"ok": False, "note": "Unknown function"}

    @route("POST", "/api/abs/special/exit")
    def abs_exit(self, args):
        return {"ok": True}

    def _hand(self) -> HandControls:
        if self.hand is None:
            self.hand = HandControls(self.api.client, clock=self.api.clock)
        return self.hand

    @route("GET", "/api/lhc/special")
    def lhc_enter(self, args):
        self.api.set_stream(False)
        self._hand()
        return LHC_CATALOG

    @route("POST", "/api/lhc/special/read")
    def lhc_read(self, args):
        try:
            state = self._hand().read()
        except ConfigRefused as exc:
            return {"ok": False, "option": 0, "text": "", "byte": 0, "changed": False, "msg": str(exc)}
        return {"ok": True, "option": state.option, "text": state.text, "byte": state.lhc_block[state.selector],
                "changed": state.changed, "msg": self._hand().message}

    @route("POST", "/api/lhc/special/run")
    def lhc_run(self, args):
        option = _int(args.get("value"))
        try:
            msg = self._hand().set(option)
        except ConfigRefused as exc:
            return reply(False, str(exc))
        hand = self._hand()
        return {"ok": True, "option": option, "text": HC_OPTIONS[option], "byte": option,
                "changed": hand.original is not None and option != hand.original, "msg": msg}

    @route("POST", "/api/lhc/special/restore")
    def lhc_restore(self, args):
        try:
            return reply(True, self._hand().restore())
        except ConfigRefused as exc:
            return reply(False, str(exc))

    @route("POST", "/api/lhc/special/exit")
    def lhc_exit(self, args):
        self.hand = None
        return {"ok": True}

    # ---- guided procedures (/api/proc/*, proc_runner.cpp) -----------------------------------------------------
    def proc_json(self) -> dict:
        proc = self.proc
        if proc is None:
            return {"ok": False, "note": "no procedure"}
        p = proc.prompt()
        prompt_text = p.text if p.kind not in ("done", "abort") else proc.note
        return {"ok": True, "proc": proc.proc.id, "active": proc.active, "done": proc.done, "aborted": proc.aborted,
                "kind": p.kind, "question": p.kind == "confirm", "input": p.kind == "input", "field": p.field,
                "gate": p.gate, "stage": p.stage, "total": p.total, "prompt": prompt_text, "note": proc.note,
                "telem": proc.telem}

    @route("POST", "/api/proc/start")
    def proc_start(self, args):
        self.api.set_stream(False)
        if self.proc is not None and self.proc.active:
            self.proc.abort("replaced by a new procedure")
        try:
            self.proc = procedure.Procedure(self.api.client, args.get("id", ""), clock=self.api.clock)
        except KeyError:
            self.proc = None
            return {"ok": False, "note": "unknown procedure"}
        self.proc.start()
        return self.proc_json()

    @route("POST", "/api/proc/step")
    def proc_step(self, args):
        if self.proc is None:
            return {"ok": False, "note": "no procedure"}
        answer = _int(args.get("answer"), 1) if "answer" in args else 1
        self.proc.answer(answer != 0, args.get("input") or None)
        return self.proc_json()

    @route("POST", "/api/proc/abort")
    def proc_abort(self, args):
        if self.proc is None:
            return {"ok": False, "note": "no procedure"}
        self.proc.abort("operator stop")
        return self.proc_json()

    @route("GET", "/api/proc/live")
    def proc_live(self, args):
        proc = self.proc
        if proc is None or not proc.active:
            return {"ok": False, "mc_kpa": -1}
        data = proc.live()
        return {"ok": True, "mc_kpa": round(data.mc_kpa) if data.mc_kpa is not None else -1,
                "pump": int(data.pump), "pumpreply": proc.pump_reply}

    # ---- timers / cleanup -------------------------------------------------------------------------------------
    def tick(self) -> None:
        if self.ecm is not None:
            self.ecm.tick()
        if self.proc is not None and self.proc.active:
            self.proc.tick()

    def exit_all(self, reason: str) -> None:
        if self.ecm is not None:
            self.ecm.close()
            self.ecm = None
        for kind in list(self.cfg):
            self._cfg_exit(kind)
        self.hand = None
        if self.proc is not None and self.proc.active:
            self.proc.abort(reason)

    def failsafe(self, reason: str) -> None:
        if self.proc is not None and self.proc.active:
            self.proc.abort(reason)
