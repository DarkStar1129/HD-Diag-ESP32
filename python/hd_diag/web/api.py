# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The ESP32 firmware's HTTP / WebSocket API (src/core/web_server.cpp, routes_*.cpp), answered by the Python
engines instead of the ESP32, so the firmware's own web UI runs unchanged against a laptop + CAN adapter.

Each handler returns what the firmware would send: (HTTP status, JSON-able object). The firmware handles one
request at a time; so does this (one lock around the bus). Anything the laptop has no equivalent for (Wi-Fi
settings, firmware update, safe boot, reboot) answers with a plain "not on the laptop" message.

    api = FirmwareApi(conn, broadcast=print)
    status, body = api.handle("POST", "/api/uds/read_dtc", {"id": "0x7E0"})
    api.tick()                                  # timers, keep-alive, live stream, deadman (call every ~50 ms)
"""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable

from .. import __version__, dtc, ecu_info, live, tables
from ..scan import scan
from ..tables import Module
from ..text import clean_ascii
from ..uds import NegativeResponse, UdsError
from ..vin import decode_vin

# Firmware module acronyms (lookupModuleName) <-> this package's names.
FW_NAMES = {"ECM": "ECM", "ABS": "ABS", "BCM": "BCM", "SCM": "SCM", "LHC": "LHC", "RHC": "RHC", "EHCU": "EHCU",
            "RADIO": "RAD", "SPEEDO": "SPDO"}
DESCRIPTIONS = {"ECM": "ECM (Engine Control Module)", "ABS": "ABS (Anti-lock Braking System)",
                "BCM": "BCM (Body Control Module)", "LHC": "LHC (Left Hand Controls)",
                "RHC": "RHC (Right Hand Controls)", "RADIO": "RAD (Radio / Infotainment Module)",
                "SPEEDO": "SPDO (Speedometer Module)", "SCM": "SCM (Security Control Module)",
                "EHCU": "EHCU (Electro-Hydraulic Control Unit)"}
# /api/uds/inputs?module=... spellings (routes_diagnostics.cpp handleReadModuleInputs)
_MODULE_ARGS = {"abs": "ABS", "bcm": "BCM", "lhc": "LHC", "rhc": "RHC", "rad": "RADIO", "radio": "RADIO",
                "spdo": "SPEEDO", "speedo": "SPEEDO", "scm": "SCM", "ehcu": "EHCU", "ecm": "ECM"}
_ECM_FAMILY_INDEX = {"M8": 1, "TC_ETC": 2, "TC_CABLE": 3, "XL": 4}      # config.h enum EcuFamily
STREAM_INTERVAL = 0.5          # liveStreamPollTask: 500 ms / 2 Hz
NOT_ON_LAPTOP = "Not available when the web UI is served by hd-diag on a computer - this belongs to the ESP32."

# ECM alias keys appended after the 41 parameters (serializeEcmInputs0200Json), with their decimals
_ECM_ALIASES = (("idle_speed_required", "idle_set_speed", 1), ("cylinder_head_temp", "engine_temperature", 1),
                ("cylinder_head_temp_voltage", "engine_temperature_sensor", 2), ("map", "map_kpa", 2),
                ("tps_voltage", "throttle_position_sensor_1", 3), ("intake_air_temp", "intake_air_temperature", 1),
                ("iat_voltage", "intake_air_temperature_sensor", 2),
                ("idle_air_control", "idle_air_control_steps", 1), ("injector_pw_front", "injector_time_front", 2),
                ("injector_pw_rear", "injector_time_rear", 2), ("knock_front_retard", "front_spark_knock_retard", 2),
                ("knock_rear_retard", "rear_spark_knock_retard", 2), ("o2_sensor_front", "front_oxygen_sensor", 1),
                ("o2_sensor_rear", "rear_oxygen_sensor", 1),
                ("afr_front_integrator", "front_closed_loop_integrator", 2),
                ("afr_rear_integrator", "rear_closed_loop_integrator", 2))
_ECM_STATE_ALIASES = (("engine_run_stop_switch", "run_mode_flag", "Off"),
                      ("vehicle_theft_deterrent", "tssm_security_state", "Disarmed"),
                      ("vehicle_tipped", "bank_angle_sensor_mode", "Run Mode"),
                      ("neutral_switch", "neutral_switch_input", "In Gear"),
                      ("clutch_switch", "clutch_lever_switch_state", "Released"))


def parse_id(text: str | None, default: int) -> int:
    """'0x7E0' or '2016' -> 2016 (the firmware's id argument parsing)."""
    text = (text or "").strip()
    if not text:
        return default
    try:
        return int(text, 16) if text.lower().startswith("0x") else int(text)
    except ValueError:
        return default


def module_by_id(request_id: int) -> Module | None:
    try:
        return tables.module(request_id)
    except KeyError:
        return None


def fw_name(module: Module | None) -> str:
    return FW_NAMES.get(module.name, "") if module else ""


def hex_id(request_id: int) -> str:
    return f"0x{request_id:03X}"


def route(method: str, *paths: str):
    """Register a handler: @route("POST", "/api/a", "/api/b"). A path written "GET /api/c" uses that method."""
    def mark(fn):
        fn._routes = getattr(fn, "_routes", []) + [tuple(p.split(" ", 1)) if " " in p else (method, p)
                                                   for p in paths]
        return fn
    return mark


class FirmwareApi:
    def __init__(self, conn, broadcast: Callable[[str], None] = lambda text: None,
                 clock: Callable[[], float] = time.monotonic, settings: dict | None = None):
        self.conn = conn
        self.client = conn.client
        self.broadcast_text = broadcast
        self.clock = clock
        self.lock = threading.RLock()
        self.settings = settings if settings is not None else {}
        self.flags = {"canlog_enabled": False, "devtest_enabled": False,
                      "units_mph": bool(self.settings.get("units_mph", False))}
        self.active: Module | None = None
        self.layouts: dict[str, live.Layout] = {}
        self.stream_enabled = False
        self.stream_module: Module = tables.module("ECM")
        self.last_stream = 0.0
        self.ws_clients = 0
        self.started = clock()
        self.counters = {"uds_queries": 0, "uds_replies": 0}
        self._plans: dict[int, tuple[dict, dict]] = {}       # module id -> (info set, DID cache)
        self.accepted = False                               # set per request by handle()
        self.extensions: list = []                          # objects with routes / tick() / failsafe()
        self.routes: dict[tuple[str, str], Callable] = {}
        self._collect_routes(self)

    # ---- plumbing ---------------------------------------------------------------------------------------------
    def _collect_routes(self, owner) -> None:
        for name in dir(type(owner)):
            fn = getattr(owner, name, None)
            for method, path in getattr(fn, "_routes", ()):
                self.routes[(method, path)] = fn

    def add_extension(self, ext) -> None:
        self.extensions.append(ext)
        self._collect_routes(ext)

    def broadcast(self, obj) -> None:
        self.broadcast_text(obj if isinstance(obj, str) else json.dumps(obj, separators=(",", ":")))

    def known(self, method: str, path: str) -> bool:
        return (method, path) in self.routes or (method == "HEAD" and ("GET", path) in self.routes)

    def handle(self, method: str, path: str, args: dict[str, str], accepted: bool = False) -> tuple[int, object]:
        """`accepted`: this login session has accepted the security-function disclaimer."""
        fn = self.routes.get((method, path))
        if fn is None and method == "HEAD":
            fn = self.routes.get(("GET", path))
        if fn is None:
            return 404, {"ok": False, "error": "not found"}
        with self.lock:
            self.accepted = accepted
            self.operator_alive()
            try:
                result = fn(args)
            finally:
                self.accepted = False
        return result if isinstance(result, tuple) else (200, result)

    def operator_alive(self) -> None:
        """Any API call or WebSocket message proves the operator is still there (noteOperatorAlive)."""
        for ext in self.extensions:
            alive = getattr(ext, "operator_alive", None)
            if alive:
                alive()

    def tick(self) -> None:
        """Timers: output tests, keep-alive, deadman, live stream. Call every ~50 ms from one thread."""
        with self.lock:
            for ext in self.extensions:
                tick = getattr(ext, "tick", None)
                if tick:
                    tick()
            now = self.clock()
            if self.stream_enabled and self.ws_clients and now - self.last_stream >= STREAM_INTERVAL:
                self.last_stream = now
                payload = self.read_inputs(self.stream_module, ok_flag=False)
                if payload is not None and self.stream_enabled:
                    self.broadcast(payload)

    def failsafe(self, reason: str) -> None:
        """failsafeReleaseAll(): the operator's WebSocket dropped - return every output to the ECUs."""
        with self.lock:
            for ext in self.extensions:
                fs = getattr(ext, "failsafe", None)
                if fs:
                    fs(reason)

    def module_arg(self, args: dict, default: int | None = None) -> Module:
        fallback = default if default is not None else (self.active.request_id if self.active else 0x7E0)
        return module_by_id(parse_id(args.get("id"), fallback)) or tables.module("ECM")

    def _request(self, module: Module, payload: bytes) -> bytes:
        self.counters["uds_queries"] += 1
        reply = self.client.request(module, payload)
        self.counters["uds_replies"] += 1
        return reply

    def read_did(self, module: Module, did: int) -> bytes:
        self.counters["uds_queries"] += 1
        data = self.client.read_did(module, did)
        self.counters["uds_replies"] += 1
        return data

    # ---- WebSocket actions (processWsActionJson) --------------------------------------------------------------
    def ws_message(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if not isinstance(msg, dict):
            return
        action = msg.get("action") or msg.get("cmd")
        with self.lock:
            self.operator_alive()
            if action in ("start_stream", "stop_stream"):
                key = str(msg.get("module", "")).lower()
                module = None
                if key in ("abs", "bcm", "ecm"):
                    module = tables.module(key.upper())
                elif msg.get("id"):
                    module = module_by_id(parse_id(str(msg["id"]), 0))
                self.stream_module = module or self.active or self.stream_module
                self.set_stream(action == "start_stream")
                return
            for ext in self.extensions:
                handler = getattr(ext, "ws_action", None)
                if handler and handler(action, msg):
                    return

    def set_stream(self, enable: bool) -> None:
        self.stream_enabled = enable
        if enable:
            self.last_stream = self.clock()

    # ---- session / module selection ---------------------------------------------------------------------------
    def reset_module_state(self) -> None:
        """Leaving a module (or loading the page): close everything, stop the stream, forget the family latch."""
        for ext in self.extensions:
            reset = getattr(ext, "exit_all", None)
            if reset:
                reset("failsafe")
        self.set_stream(False)
        self.layouts.clear()
        self._plans.clear()
        self.active = None

    @route("POST", "/api/module/select", "/api/uds/module/select")
    def module_select(self, args):
        request_id = parse_id(args.get("id"), 0x7E0)
        module = module_by_id(request_id)
        if module is not self.active:
            self.layouts.clear()
        self.active = module
        return {"ok": True, "id": hex_id(request_id), "name": fw_name(module), "response_id": hex_id(request_id + 8),
                "tester_present": True}

    @route("POST", "/api/module/exit", "/api/uds/module/exit")
    def module_exit(self, args):
        self.reset_module_state()
        return {"ok": True, "tester_present": False}

    @route("POST", "/api/heartbeat")
    def heartbeat(self, args):
        return {"ok": True}

    # ---- status / settings (routes_system.cpp, routes_tools.cpp) ----------------------------------------------
    @route("GET", "/api/status")
    def status(self, args):
        uptime = int(self.clock() - self.started)
        active = self.active
        return {"app_name": "HD-Diag (laptop)", "node_name": "hd-diag web", "copyright": "GPL-3.0-or-later",
                "fw_version": __version__, "fw_build": "laptop", "chip": "Computer (Python)", "rev": 0, "cpu_mhz": 0,
                "uptime": uptime, "free_heap": 0, "heap": 0, "flash": 0, "sketch_size": 0, "ota_slot_size": 0,
                "mac": "", "wifi_mode": "STA", "wifi_ssid": "", "nvs_ssid": "", "ip": "", "rssi": 0,
                "can_bitrate": 500, "bus_state": "RUNNING", "adapter": self.conn.description,
                "active_module_id": hex_id(active.request_id) if active else "NONE",
                "active_module_name": fw_name(active), "tester_present": active is not None,
                "can_rx": self.counters["uds_replies"], "can_tx": self.counters["uds_queries"], "can_err": 0,
                "uds_queries": self.counters["uds_queries"], "uds_replies": self.counters["uds_replies"],
                "safeboot_gpio": 0, "can_chip": "plain", "can_tx_pin": 0, "can_rx_pin": 0, "tja_stb_pin": 0,
                "tja_en_pin": 0, "tja_err_pin": 0, "tja_led_pin": 0, "laptop": True}

    @route("GET", "/api/config")
    def config_get(self, args):
        return {"node_name": "hd-diag web", "wifi_mode": "STA", "wifi_ssid": "", "wifi_pass": "", "ap_ssid": "",
                "ap_pass": "", "ap_secured": True, "can_bitrate": 500000,
                "active_module_id": self.active.request_id if self.active else 0, "mac_addr": "",
                "can_chip": "plain", "can_tx_pin": 0, "can_rx_pin": 0, "tja_stb_pin": 0, "tja_en_pin": 0,
                "tja_err_pin": 0, "tja_led_pin": 0, "laptop": True}

    @route("POST", "/api/config", "/api/reboot", "/api/system/reboot", "/api/safeboot", "/api/system/safeboot",
           "/api/factory_reset", "/api/system/factory_reset")
    def not_on_laptop(self, args):
        return 400, {"ok": False, "error": NOT_ON_LAPTOP, "msg": NOT_ON_LAPTOP}

    @route("GET", "/api/safeboot/info")
    def safeboot_info(self, args):
        return 404, {"ok": False, "error": NOT_ON_LAPTOP}

    @route("GET", "/api/flags")
    def flags_get(self, args):
        return dict(self.flags)

    def _flag(self, args, arg: str, key: str):
        value = args.get(arg, "") in ("1", "true")
        self.flags[key] = value
        if key == "units_mph":
            self.settings["units_mph"] = value
        return {"ok": True, key: value}

    @route("POST", "/api/settings/units")
    def settings_units(self, args):
        return self._flag(args, "mph", "units_mph")

    @route("POST", "/api/settings/canlog")
    def settings_canlog(self, args):
        return self._flag(args, "enabled", "canlog_enabled")

    @route("POST", "/api/settings/devtest")
    def settings_devtest(self, args):
        return self._flag(args, "enabled", "devtest_enabled")

    @route("GET", "/api/dtc/lookup")
    def dtc_lookup(self, args):
        code = (args.get("code") or "").strip().upper()
        return {"ok": True, "code": code, "desc": dtc.lookup_description(code)}

    # ---- module search, DTCs (routes_diagnostics.cpp) ---------------------------------------------------------
    def _module_entry(self, module: Module) -> dict:
        return {"id": module.request_id, "id_hex": hex_id(module.request_id), "acronym": fw_name(module),
                "description": DESCRIPTIONS.get(module.name, hex_id(module.request_id)),
                "name": DESCRIPTIONS.get(module.name, hex_id(module.request_id)), "is_primary": True,
                "response_id": hex_id(module.response_id)}

    @route("POST", "/api/uds/search_modules")
    def search_modules(self, args):
        found = sorted((r.module for r in scan(self.client) if r.present), key=lambda m: m.request_id)
        return {"ok": True, "count": len(found), "modules": [self._module_entry(m) for m in found]}

    @route("POST", "/api/uds/scan_all_dtc")
    def scan_all_dtc(self, args):
        results = sorted((r for r in scan(self.client, with_dtcs=True) if r.present),
                         key=lambda r: r.module.request_id)
        modules, total = [], 0
        for r in results:
            count = len(r.dtcs or [])
            total += count
            modules.append({**self._module_entry(r.module), "dtc_count": count})
        return {"ok": True, "count": len(modules), "modules": modules, "total_dtcs": total}

    @route("POST", "/api/uds/read_dtc")
    def read_dtc(self, args):
        module = self.module_arg(args)
        base = {"module_id": hex_id(module.request_id), "module_name": fw_name(module)}
        try:
            self.counters["uds_queries"] += 1
            records = self.client.read_dtcs(module)
            self.counters["uds_replies"] += 1
        except UdsError:
            return {"ok": False, "no_reply": True, **base, "error": "No ECU Response",
                    "message": "No reply received from module on CAN bus."}
        return {"ok": True, **base, "count": len(records), "list_full": len(records) >= 48,
                "dtcs": [{"code": r.code, "raw_hex": r.raw_hex, "status_byte": r.status, "status_desc": r.status_text,
                          "description": r.description} for r in records],
                "message": "Fault codes detected in ECU memory." if records else "No fault codes stored in module memory."}

    @route("POST", "/api/uds/clear_dtc")
    def clear_dtc(self, args):
        module = self.module_arg(args)
        base = {"module_id": hex_id(module.request_id), "module_name": fw_name(module)}
        try:
            self.client.clear_dtcs(module)
        except UdsError:
            return {"ok": False, "no_reply": True, **base, "error": "No ECU Response",
                    "message": "No reply received or negative response from module on CAN bus."}
        return {"ok": True, **base, "cleared": True, "message": "Clear DTC command (Service 0x14) acknowledged by ECU."}

    # ---- single DIDs and ECU information ----------------------------------------------------------------------
    @route("POST", "/api/uds/read_did", "GET /api/uds/read_did")
    def read_single_did(self, args):
        module = self.module_arg(args)
        did = parse_id(args.get("did"), 0xF190)
        if did == live.LIVE_DID:
            payload = self.read_inputs(module, ok_flag=True)
            if payload is None:
                return {"ok": False, "no_reply": True, "module": fw_name(module).lower(), "did": "0200",
                        "error": "No ECU Response"}
            return payload
        try:
            value, got = clean_ascii(self.read_did(module, did)), True
        except UdsError:
            value, got = "", False
        return {"ok": True, "module_id": hex_id(module.request_id), "module_name": fw_name(module),
                "did": f"0x{did:04X}", "got": got, "value": value if got else "N/A (No ECU Response)"}

    @route("POST", "/api/uds/ecu_info")
    def uds_ecu_info(self, args):
        module = self.module_arg(args)
        out = {}
        for key, dids in (("vin", (0xF190,)), ("parts_number", (0xF1EA,)), ("calibration_id", (0xF193, 0xF1ED)),
                          ("homologation_id", (0xF1EE,))):
            out[key] = None
            for did in dids:
                try:
                    out[key] = clean_ascii(self.read_did(module, did))
                    break
                except UdsError:
                    continue
        status = {"vin": out["vin"] is not None, "parts": out["parts_number"] is not None,
                  "calibration": out["calibration_id"] is not None, "homologation": out["homologation_id"] is not None}
        return {"ok": True, "module_id": hex_id(module.request_id), "module_name": fw_name(module),
                **{k: (v if v is not None else "N/A (No ECU Response)") for k, v in out.items()}, "status": status}

    @route("POST", "/api/ecu/info/plan")
    def ecu_info_plan(self, args):
        self.set_stream(False)
        module = self.module_arg(args)
        info_module = ecu_info._info_module(module)
        if info_module is None:
            return {"ok": False, "error": "no information list for this module"}
        identification = ecu_info.read_identification(self.client, module)
        item_set = info_module["sets"][ecu_info.select_set(info_module, identification)]
        self._plans[module.request_id] = (item_set, {})
        return {"ok": True, "module": fw_name(module), "set": item_set["name"], "src": identification,
                "items": [item["label"] for item in item_set["items"]]}

    @route("POST", "/api/ecu/info/item")
    def ecu_info_item(self, args):
        module = self.module_arg(args)
        plan = self._plans.get(module.request_id)
        if plan is None:
            return {"ok": False, "error": "no plan"}
        item_set, cache = plan
        try:
            index = max(0, int(args.get("i", "0")))
        except ValueError:
            index = 0
        if index >= len(item_set["items"]):
            return {"ok": False, "error": "no such item"}
        item = item_set["items"][index]
        did = item["did"]
        if did not in cache or cache[did][0] is None and cache[did][1] == 0:
            data, nrc = None, 0
            try:
                data = self.read_did(module, did)
            except NegativeResponse as exc:
                nrc = exc.nrc
            except UdsError:
                pass
            cache[did] = (data, nrc)
        data, nrc = cache[did]
        value = ecu_info.decode_item(item, data) if data is not None else "N/A"
        return {"ok": True, "i": index, "got": value != "N/A", "value": value, "nrc": nrc}

    def vin_json(self, module: Module) -> dict:
        vin = ecu_info.read_vin(self.client, module)
        if not vin:
            return {"ok": False, "error": "VIN not available"}
        info = decode_vin(vin)
        if info is None:
            return {"ok": True, "vin": vin, "found": False}
        return {"ok": True, "found": True, "vin": info.vin, "manufacturer": info.manufacturer, "model": info.model,
                "engine": info.engine, "type": info.type, "range": info.range, "year": info.year,
                "country": info.country}

    @route("POST", "/api/ecu/vin")
    def ecu_vin(self, args):
        return self.vin_json(self.module_arg(args))

    @route("GET", "/api/vehicle/info")
    def vehicle_info(self, args):
        km = None
        frame = self._frame(tables.module("SPEEDO"))
        if frame is not None:
            odo = frame.get("odometer_km")
            km = odo.value if odo is not None else None
        vin = self.vin_json(tables.module("ECM")).get("vin", "")
        return {"ok": True, "km": round(km, 1) if km is not None else None,
                "mi": round(km * 0.621371, 1) if km is not None else None, "vin": vin}

    # ---- live data (DID 0x0200) -------------------------------------------------------------------------------
    def _frame(self, module: Module) -> live.LiveFrame | None:
        try:
            if module.name not in self.layouts:
                self.layouts[module.name] = live.identify_layout(self.client, module)
            return live.decode(self.layouts[module.name], self.read_did(module, live.LIVE_DID))
        except (UdsError, KeyError, ValueError):
            return None

    def read_inputs(self, module: Module, ok_flag: bool) -> dict | None:
        """One DID 0x0200 read as the firmware's live_data JSON (None: no reply / not supported)."""
        frame = self._frame(module)
        if frame is None:
            return None
        head = {"ok": True} if ok_flag else {}
        if module.name == "ECM":
            data = {}
            for v in frame.values:
                if v.value is None:
                    data[v.key] = "N/A"
                elif v.discrete:
                    data[v.key] = v.text
                else:
                    data[v.key] = round(v.value, 2)
            for alias, key, decimals in _ECM_ALIASES:
                item = frame.get(key)
                data[alias] = round(item.value, decimals) if item is not None and item.value is not None else 0.0
            for alias, key, default in _ECM_STATE_ALIASES:
                item = frame.get(key)
                data[alias] = item.text if item is not None and item.value is not None else default
            return {**head, "type": "live_data", "module": "ecm", "did": "0200",
                    "ecu_family": _ECM_FAMILY_INDEX.get(frame.layout, 0), "data": data}
        if module.name in ("ABS", "BCM"):
            data = {v.key: (v.text if v.discrete else round(v.value, 3)) for v in frame.values}
            key = "abs_family" if module.name == "ABS" else "bcm_family"
            return {**head, "type": "live_data", "module": module.name.lower(), "did": "0200", key: frame.layout,
                    "data": data}
        data = {v.key: (int(v.value > 0.5) if v.discrete else round(v.value, 3)) for v in frame.values}
        return {**head, "type": "live_data", "module": fw_name(module).lower(), "did": "0200",
                "gen_layout": frame.layout, "data": data}

    @route("POST", "/api/uds/inputs", "GET /api/uds/inputs")
    def uds_inputs(self, args):
        default = self.active.request_id if self.active else 0x7E0
        request_id = parse_id(args.get("id"), default)
        explicit = 0x7C0 <= request_id <= 0x7FF and bool((args.get("id") or "").strip())
        module = module_by_id(request_id) if explicit else None
        if module is None:
            name = _MODULE_ARGS.get((args.get("module") or "").strip().lower())
            module = tables.module(name) if name else (module_by_id(default) or tables.module("ECM"))
        if "stream" in args:
            self.stream_module = module
            self.set_stream(args["stream"] in ("1", "true", "start"))
        self.last_stream = self.clock()
        payload = self.read_inputs(module, ok_flag=True)
        if payload is not None:
            self.broadcast({k: v for k, v in payload.items() if k != "ok"})
            return payload
        supported = module.name in ("ECM", "ABS", "BCM", "SCM", "LHC", "RHC", "EHCU", "SPEEDO")
        return {"ok": False, "no_reply": True, "type": "live_data", "module": fw_name(module).lower(),
                "module_id": hex_id(module.request_id), "did": "0200",
                "error": "No ECU Response" if supported else "DID 0x0200 not supported on this module"}

    @route("POST", "/api/uds/inputs/stream")
    def uds_inputs_stream(self, args):
        enable = args.get("enable", "1") in ("1", "true", "start")
        self.set_stream(enable)
        return {"ok": True, "streaming": enable}

