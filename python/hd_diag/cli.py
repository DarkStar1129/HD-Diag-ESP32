# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Command-line tool: diagnostics, live data, clearing DTCs and output tests.

    hd-diag --adapter sim scan --dtc                  # simulated bike, no hardware
    hd-diag --adapter canable scan                    # CANable PRO, candleLight firmware
    hd-diag --adapter slcan --port COM5 info ECM      # CANable with slcan firmware
    hd-diag --adapter obdlink --port COM4 vin         # OBDLink EX
    hd-diag dtc lookup P0107                          # offline, no adapter needed
    hd-diag live ECM ABS --csv ride.csv               # live data, shown in the terminal and recorded
    hd-diag outputs BCM                               # the output tests this module offers
    hd-diag output BCM brake_light --seconds 5        # run one (Ctrl+C returns control at once)
    hd-diag special speedo-cal --speedometer 105 --gps 100   # ECM speedometer calibration: read + suggestion
    hd-diag special afv-reset                         # ECM air-fuel value reset (also tps-reset, clear-adaptations)
    hd-diag special idle --write 1000                 # ECM idle speed (engine running)
    hd-diag special cfgbit exhaust_actuator --disable # ECM configuration bit (F1E8, verified)
    hd-diag config speedo                             # configuration options with their current values
    hd-diag config speedo odometer_unit Km            # change one (read back and verified)
    hd-diag config hc right                           # cruise switch on the right grip (both hand controls)
    hd-diag security pin --accept                      # read the anti-theft PIN (disclaimer accepted up front)
    hd-diag security fob 1 01-02-03-04-05-06-07-08-09-0A-0B-0C   # assign and activate a key fob to slot 1
    hd-diag security vin abs 1HD1KEL10FB600000         # write the VIN to the ABS module
    hd-diag monitor                                   # broadcast frames on the bus (listen only, Ctrl+C stops)
    hd-diag monitor --csv bus.csv --realdash          # ...record them, and feed the RealDash app over Wi-Fi
    hd-diag monitor --replay bus.csv                  # play a recording back (no adapter needed)
    hd-diag realdash-xml hd.xml                       # RealDash channel description for the decoded signals
    hd-diag procedure abs_bleed_front                 # guided ABS bleed (step by step, Ctrl+C stops)
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
import uuid
from dataclasses import asdict

from . import __version__, tables
from .dtc import DtcRecord, lookup_description
from .ecu_info import read_ecu_info, read_vehicle
from .live import supported_modules, to_display_units
from .live_session import CsvRecorder, LiveSample, LiveSession
from . import procedure as procedures
from .output_session import OutputRefused, OutputSession, SpeedUnknown
from .outputs import output_modules, profiles
from .scan import scan
from .special import EcmSpecial, SpecialRefused, suggest_speedo_cal
from . import config as cfg_options
from .config import ConfigRefused, HandControls, ModuleConfig
from . import secure
from .secure import BcmSecurity, EcmPairing, Identity, SecurityRefused
from .broadcast import (PRIVACY_NOTE, REALDASH_PORT, UNCONFIRMED, BusMonitor, FrameRecorder, RealDashServer,
                        Replayer, read_frames, realdash_xml)
from .connection import ADAPTER_KEYS, open_connection
from .transport import PyCanTransport, TransportError
from .uds import SESSION_EXTENDED, UdsClient, UdsError


# ---- adapter handling -----------------------------------------------------------------------------------------
@contextlib.contextmanager
def open_conn(args):
    """Yield the Connection for the chosen adapter (the simulated bike runs while it is open)."""
    try:
        conn = open_connection(args.adapter, port=args.port, channel=args.channel, bitrate=args.bitrate,
                               baud=args.baud, serial_log=args.serial_log, sim_mode=args.sim_mode)
    except ValueError as exc:
        raise SystemExit(f"--adapter {args.adapter}: {exc} - pass it with --port")
    with conn:
        yield conn


@contextlib.contextmanager
def open_client(args):
    """Yield a UdsClient for the chosen adapter."""
    with open_conn(args) as conn:
        yield conn.client


def _module(name: str) -> tables.Module:
    try:
        return tables.module(name)
    except KeyError:
        names = ", ".join(m.name for m in tables.modules())
        raise SystemExit(f"unknown module {name!r} - choose one of: {names}")


def _emit_json(data) -> None:
    print(json.dumps(data, indent=2, default=lambda o: asdict(o) if hasattr(o, "__dataclass_fields__") else str(o)))


def _print_dtcs(dtcs: list[DtcRecord], indent: str = "  ") -> None:
    if not dtcs:
        print(f"{indent}No trouble codes stored.")
    for d in dtcs:
        print(f"{indent}{d.code:9}  {d.status_text:26}  {d.description}")


# ---- commands -------------------------------------------------------------------------------------------------
def cmd_adapter(args) -> int:
    with open_client(args) as client:
        transport = client.transport
        info = getattr(transport, "info", None)
        if args.json:
            _emit_json({"adapter": args.adapter, "info": info})
            return 0
        print(f"Adapter '{args.adapter}' opened.")
        if info:
            print(f"  ELM ID      : {info.elm_id or '-'}")
            print(f"  STN chip    : {info.stn_id or 'not an STN chip'}")
            print(f"  Device      : {info.device or '-'}")
            print(f"  Bike voltage: {info.voltage or '-'}")
        print("Run 'scan' with the ignition on to see which modules answer.")
    return 0


def cmd_scan(args) -> int:
    with open_client(args) as client:
        results = scan(client, with_dtcs=args.dtc)
    if args.json:
        _emit_json([{"module": r.module.name, "present": r.present, "dtcs": r.dtcs, "error": r.error}
                    for r in results])
        return 0
    found = [r for r in results if r.present]
    print(f"Found {len(found)} of {len(results)} known modules:")
    for r in results:
        mark = "answers" if r.present else "-"
        line = f"  {r.module.name:7} 0x{r.module.request_id:03X}  {mark:8} {r.module.description}"
        if r.present and args.dtc:
            line += f"  ({'error: ' + r.error if r.error else f'{len(r.dtcs)} DTC(s)'})"
        print(line)
    if args.dtc:
        for r in found:
            if r.dtcs:
                print(f"\n{r.module.name}:")
                _print_dtcs(r.dtcs)
    return 0 if found else 1


def cmd_info(args) -> int:
    module = _module(args.module)
    with open_client(args) as client:
        info = read_ecu_info(client, module)
    if args.json:
        _emit_json(info)
        return 0
    print(f"{module.name} - {module.description}")
    print(f"  identified by: {info.identification or '(no answer)'}")
    width = max(len(v.label) for v in info.items)
    for v in info.items:
        note = f"   (module refused: NRC 0x{v.nrc:02X})" if v.nrc else ""
        print(f"  {v.label:{width}}  {v.value}{note}")
    return 0 if any(v.got for v in info.items) else 1


def cmd_vin(args) -> int:
    module = _module(args.module)
    with open_client(args) as client:
        vin, vehicle = read_vehicle(client, module)
    if args.json:
        _emit_json({"vin": vin, "vehicle": vehicle})
        return 0 if vin else 1
    if not vin:
        print("VIN not available (no answer from the module or the ECM).")
        return 1
    print(f"VIN: {vin}")
    if vehicle:
        print(f"  {vehicle.manufacturer} {vehicle.model}, model year {vehicle.year or 'unknown'}"
              f" ({vehicle.range}), {vehicle.engine}, {vehicle.type}, built in {vehicle.country or 'unknown'}")
    else:
        print("  Not in the VIN database.")
    return 0


def cmd_dtc_read(args) -> int:
    with open_client(args) as client:
        if args.module.lower() == "all":
            targets = [r.module for r in scan(client) if r.present]
        else:
            targets = [_module(args.module)]
        results, failed = {}, False
        for module in targets:
            try:
                results[module.name] = client.read_dtcs(module, args.mask)
            except UdsError as exc:
                results[module.name] = str(exc)
                failed = True
    if args.json:
        _emit_json(results)
        return 1 if failed else 0
    for name, dtcs in results.items():
        print(f"{name}:")
        if isinstance(dtcs, str):
            print(f"  could not read: {dtcs}")
        else:
            _print_dtcs(dtcs)
    return 1 if failed else 0


def cmd_dtc_clear(args) -> int:
    module = _module(args.module)
    if not args.yes:
        print(f"This clears ALL stored trouble codes in the {module.name} ({module.description}).")
        print("Write them down first ('dtc read') - they help find the cause. The fault itself is not fixed,")
        print("and codes come back if it still exists.")
        if input("Clear them? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Cancelled.")
            return 1
    with open_client(args) as client:
        client.clear_dtcs(module)
        remaining = client.read_dtcs(module, 0xFF)
    print(f"Cleared. {len(remaining)} code(s) still stored in the {module.name}"
          f"{' - they came back immediately, so the fault is still present' if remaining else ''}.")
    return 0


def cmd_dtc_lookup(args) -> int:
    for code in args.codes:
        description = lookup_description(code)
        if args.json:
            _emit_json({"code": code.upper(), "description": description})
        else:
            print(f"{code.upper():9}  {description}")
    return 0


def _live_lines(sample: LiveSample, session: LiveSession, imperial: bool, keys: list[str] | None) -> list[str]:
    lines = []
    for m in session.modules:
        layout = session.layouts.get(m.name)
        frame = sample.frames.get(m.name)
        head = f"{m.name} - layout {frame.layout if frame else (layout.family if layout else '?')}"
        if frame is None:
            lines.append(f"{head}: {sample.errors.get(m.name, 'no data')}")
            continue
        lines.append(head)
        items = [v for v in frame.values if not keys or v.key in keys]
        width = max((len(v.label) for v in items), default=0)
        for v in items:
            _value, unit, text = to_display_units(v, imperial)
            lines.append(f"  {v.label:{width}}  {text} {unit}".rstrip())
    return lines


def cmd_live(args) -> int:
    modules = [_module(name) for name in (args.modules or ["ECM"])]
    keys = [k.strip() for k in args.keys.split(",")] if args.keys else None
    imperial = args.units == "imperial"
    recorder = CsvRecorder(args.csv, imperial=imperial, keys=keys) if args.csv else None
    redraw = sys.stdout.isatty() and not args.json and not args.no_redraw
    count = 0
    try:
        with open_client(args) as client:
            try:
                session = LiveSession(client, modules)
            except ValueError as exc:
                raise SystemExit(str(exc))
            for layout in session.identify().values():
                if not args.json:
                    print(f"{layout.description}", file=sys.stderr)
            while args.count == 0 or count < args.count:
                started = time.monotonic()
                sample = session.poll()
                count += 1
                if recorder:
                    recorder.write(sample)
                if args.json:
                    print(json.dumps({"time": sample.timestamp, "errors": sample.errors, "modules": {
                        name: {v.key: v.value for v in f.values if not keys or v.key in keys}
                        for name, f in sample.frames.items()}}), flush=True)
                else:
                    lines = _live_lines(sample, session, imperial, keys)
                    if redraw:
                        print("\x1b[H\x1b[J" + "\n".join(lines) +
                              (f"\n\nRecording to {args.csv} ({recorder.rows} rows)" if recorder else "") +
                              "\nCtrl+C to stop.", flush=True)
                    else:
                        print(time.strftime("%H:%M:%S") + "\n" + "\n".join(lines) + "\n", flush=True)
                if args.count == 0 or count < args.count:
                    time.sleep(max(0.0, args.interval - (time.monotonic() - started)))
    except KeyboardInterrupt:
        pass
    finally:
        if recorder:
            recorder.close()
            print(f"Wrote {recorder.rows} rows to {args.csv}", file=sys.stderr)
    return 0


# ---- output tests ---------------------------------------------------------------------------------------------
def _output_module(name: str) -> str:
    name = _module(name).name
    if name not in output_modules():
        raise SystemExit(f"{name} has no output tests - modules with tests: {', '.join(output_modules())}")
    return name


def _describe_kind(kind) -> str:
    if kind.mode == "pulse":
        how = f"pulse, {kind.delay_s} s"
    elif kind.mode == "onoff":
        how = "on/off"
    else:
        how = "steps " + " ".join(f"[{i}]{s.value}" for i, s in enumerate(kind.steps))
    rule = {"running": ", engine running", "off": ", engine off"}.get(kind.engine, "")
    return f"{how}{rule}"


def _open_outputs(args, client) -> OutputSession:
    session = OutputSession(client, _output_module(args.module))
    session.identify()
    if args.set is not None:
        sets = profiles(session.name)
        if not 0 <= args.set < len(sets):
            raise SystemExit(f"--set must be 0..{len(sets) - 1} for {session.name}")
        session.set_profile(args.set)
    return session


def cmd_outputs(args) -> int:
    with open_client(args) as client:
        session = _open_outputs(args, client)
        sets = profiles(session.name)
        if args.json:
            _emit_json({"module": session.name, "id": session.ident,
                        "test_set": session.profile.name if session.profile else None,
                        "test_sets": [p.name for p in sets],
                        "tests": [asdict(k) for k in session.kinds]})
            return 0
        print(f"{session.name} {session.ident or '(no ID read)'}: "
              f"test set {session.profile.name if session.profile else 'none'}")
        if session.profile is None:
            print("The database has no tests for this module - choose a set with --set:")
            for p in sets:
                print(f"  --set {p.index}  {p.name} ({len(p.kinds)} tests)")
            return 1
        width = max(len(k.key) for k in session.kinds)
        for kind in session.kinds:
            print(f"  {kind.key:<{width}}  {kind.name} ({_describe_kind(kind)})")
            if kind.warn:
                print(f"  {'':<{width}}  ! {kind.warn}")
        session.close()
    return 0


def cmd_output(args) -> int:
    with open_client(args) as client:
        session = _open_outputs(args, client)
        try:
            kind = session.kind(args.key)
        except OutputRefused as exc:
            raise SystemExit(f"{exc} - list them with: hd-diag outputs {session.name}")
        if kind.warn:
            print(f"Note: {kind.warn}", file=sys.stderr)
        try:
            print(session.start(kind.key, step=args.step, allow_unknown_speed=args.speed_unknown_ok), flush=True)
        except SpeedUnknown as exc:
            print(f"{exc}. If it is, run again with --speed-unknown-ok.", file=sys.stderr)
            return 2
        except OutputRefused as exc:
            print(f"Not started: {exc}", file=sys.stderr)
            session.close()
            return 2
        deadline = time.monotonic() + args.seconds if args.seconds else None
        if kind.mode != "pulse":
            print("Ctrl+C returns control to the module." + (f" Stopping after {args.seconds:g} s." if deadline
                  else " The firmware time limit applies."), file=sys.stderr, flush=True)
        try:
            while kind.key in session.running and (deadline is None or time.monotonic() < deadline):
                session.heartbeat()
                for event in session.tick():
                    print(event, flush=True)
                time.sleep(0.1)
        except KeyboardInterrupt:
            print("", file=sys.stderr)
        finally:
            if kind.key in session.running:
                print(session.stop(kind.key), flush=True)
            session.close()
    return 0


# ---- special functions ------------------------------------------------------------------------------------------
def cmd_special(args) -> int:
    with open_client(args) as client, EcmSpecial(client) as ecm:
        ecm.identify()
        print(f"ECM {ecm.ident or '(no calibration ID read)'}: function set {ecm.profile.name}", file=sys.stderr)
        try:
            if args.special_command == "speedo-cal":
                current = ecm.read_speedo_cal()
                result = {"value": current}
                if args.speedometer is not None or args.gps is not None:
                    if args.speedometer is None or args.gps is None:
                        raise SystemExit("give both --speedometer and --gps")
                    result["suggested"] = suggest_speedo_cal(current, args.speedometer, args.gps)
                if args.write is not None:
                    result["reported"] = ecm.write_speedo_cal(args.write)
                if args.json:
                    _emit_json(result)
                    return 0
                print(f"Speedometer calibration value: {current}")
                if "suggested" in result:
                    print(f"Suggested value: {result['suggested']} (current x GPS / speedometer - an estimate; check "
                          f"against GPS afterwards). Write it with: hd-diag special speedo-cal --write "
                          f"{result['suggested']}")
                if args.write is not None:
                    print(ecm.message)
            elif args.special_command == "idle":
                if args.profile is not None:
                    print(f"using function set {ecm.set_profile(args.profile).name}", file=sys.stderr)
                current = ecm.read_idle()
                if args.write is None:
                    if args.json:
                        _emit_json({"idle": current})
                    else:
                        print(f"Idle speed: {current} rpm")
                else:
                    ecm.write_idle(args.write)
                    print(f"{ecm.message} (was {current} rpm)")
            elif args.special_command == "cfgbit":
                if args.profile is not None:
                    print(f"using function set {ecm.set_profile(args.profile).name}", file=sys.stderr)
                kinds = ecm.cfg_kinds() if args.key is None else [ecm.cfg_kind(args.key)]
                rows = []
                for kind in kinds:
                    try:
                        rows.append((kind, ecm.read_cfgbit(kind.key).enabled, ""))
                    except SpecialRefused as exc:
                        rows.append((kind, None, str(exc)))
                if args.enable or args.disable:
                    if args.key is None:
                        raise SystemExit("name the configuration bit to change")
                    print(ecm.write_cfgbit(args.key, args.enable))
                    if ecm.cfg_backup is not None:
                        print(f"Previous F1E8 block: {ecm.cfg_backup.hex(' ').upper()}", file=sys.stderr)
                elif args.json:
                    _emit_json([{"key": k.key, "name": k.name, "enabled": on, "error": err or None}
                                for k, on, err in rows])
                else:
                    for kind, on, err in rows:
                        value = err if on is None else "enabled" if on else "disabled"
                        print(f"  {kind.key:<40} {kind.name:<46} {value}")
                    if not rows:
                        print(f"No configuration bits for this calibration (profile {ecm.profile.name})")
            elif args.special_command == "tps-reset":
                print(ecm.tps_reset())
            elif args.special_command == "clear-adaptations":
                print(ecm.clear_adaptations())
            elif args.special_command == "afv-reset":
                print(ecm.afv_reset(), flush=True)
                try:
                    while ecm.busy:
                        for event in ecm.tick():
                            print(event)
                        time.sleep(0.2)
                except KeyboardInterrupt:
                    print("", file=sys.stderr)
                    print(ecm.close())
                    return 130
        except SpecialRefused as exc:
            print(f"Not done: {exc}", file=sys.stderr)
            return 2
    return 0


_CONFIG_MODULES = {"bcm": "BCM", "speedo": "SPEEDO", "spdo": "SPEEDO", "radio": "RADIO", "rad": "RADIO"}


def _pick_option(options: list[str], choice: str) -> int:
    """An option by index or by (unambiguous, case-insensitive) text."""
    if choice.isdigit() and int(choice) < len(options):
        return int(choice)
    lowered = choice.lower()
    exact = [i for i, text in enumerate(options) if text.lower() == lowered]
    found = exact or [i for i, text in enumerate(options) if lowered in text.lower()]
    if len(found) != 1:
        raise SystemExit(f"option '{choice}' {'is ambiguous' if found else 'not found'} - choose one of: "
                         + "; ".join(f"{i} = {t}" for i, t in enumerate(options)))
    return found[0]


def cmd_config(args) -> int:
    name = args.module.lower()
    if name in ("hc", "lhc", "rhc", "handcontrols"):
        return _config_hand_controls(args)
    if name not in _CONFIG_MODULES:
        raise SystemExit(f"no configuration options for {args.module} (bcm, speedo, radio or hc)")
    with open_client(args) as client, ModuleConfig(client, _CONFIG_MODULES[name]) as cfg:
        cfg.identify()
        if args.profile is not None:
            cfg.set_profile(args.profile)
        print(f"{cfg.name} {cfg.ident or '(not identified)'}: option set {cfg.profile.name}", file=sys.stderr)
        try:
            if args.key is None:
                rows = []
                for fn in cfg.profile.functions:
                    try:
                        state = cfg.read(fn.key)
                        rows.append({"key": fn.key, "name": fn.name, "option": state.option, "value": state.text,
                                     "options": [o.text for o in fn.options]})
                    except ConfigRefused as exc:
                        rows.append({"key": fn.key, "name": fn.name, "option": None, "value": None,
                                     "error": str(exc), "options": [o.text for o in fn.options]})
                if args.json:
                    _emit_json(rows)
                    return 0
                for row in rows:
                    print(f"  {row['key']:<26} {row['name']:<40} {row['value'] or row['error']}")
                print(f"\nChange one with: hd-diag config {args.module} <key> <option>", file=sys.stderr)
                return 0
            fn = cfg.function(args.key)
            before = cfg.read(fn.key)
            options = [o.text for o in fn.options]
            if args.option is None:
                if args.json:
                    _emit_json({"key": fn.key, "option": before.option, "value": before.text, "byte": before.byte,
                                "options": options})
                    return 0
                print(f"{fn.name}: {before.text}  (byte 0x{before.byte:02X})")
                print(f"  {fn.desc}")
                for i, text in enumerate(options):
                    print(f"  {'*' if i == before.option else ' '} {i} = {text}")
                if fn.warn:
                    print(f"  Warning: {fn.warn}")
                return 0
            option = _pick_option(options, args.option)
            confirmed = args.yes
            if fn.warn and not confirmed:
                print(f"Warning: {fn.warn}", file=sys.stderr)
                confirmed = input(f"Set {fn.name} to {options[option]}? [y/N] ").strip().lower() in ("y", "yes")
                if not confirmed:
                    print("Nothing written.")
                    return 2
            cfg.set(fn.key, option, confirmed=confirmed)
            print(f"{cfg.message} (was {before.text})")
        except ConfigRefused as exc:
            print(f"Not done: {exc}", file=sys.stderr)
            return 2
    return 0


def _config_hand_controls(args) -> int:
    with open_client(args) as client:
        hc = HandControls(client)
        try:
            before = hc.read()
            choice = args.key or args.option
            if choice is None:
                if args.json:
                    _emit_json({"option": before.option, "value": before.text, "lhc": before.lhc_block.hex(),
                                "rhc": before.rhc_block.hex() if before.rhc_block is not None else None})
                    return 0
                print(f"Cruise / push-to-talk: {before.text}")
                print(f"  LHC F1E8: {before.lhc_block.hex(' ').upper()} (selector byte {before.selector})")
                print(f"  RHC F1E8: {before.rhc_block.hex(' ').upper() if before.rhc_block else 'read failed'}")
                print("Change with: hd-diag config hc left | right", file=sys.stderr)
                return 0
            option = {"left": 0, "right": 1}.get(choice.lower())
            if option is None:
                option = _pick_option(list(cfg_options.HC_OPTIONS), choice)
            print(f"{hc.set(option)} (was {before.text})")
        except ConfigRefused as exc:
            print(f"Not done: {exc}", file=sys.stderr)
            return 2
    return 0


_VIN_MODULES = {"abs": "ABS", "speedo": "SPEEDO", "spdo": "SPEEDO", "radio": "RADIO", "rad": "RADIO", "ecm": "ECM"}


def _accept_disclaimer(args) -> bool:
    """Every security function needs the operator to accept responsibility first (--accept, else a prompt)."""
    if getattr(args, "accept", False):
        return True
    print(secure.DISCLAIMER, file=sys.stderr)
    return _ask("Type 'accept' to agree and continue: ") == "accept"


def cmd_security(args) -> int:
    if not _accept_disclaimer(args):
        print("Disclaimer not accepted - nothing was done.", file=sys.stderr)
        return 2
    cmd = args.security_command
    try:
        with open_client(args) as client:
            if cmd == "pair":
                print(EcmPairing(client, accepted=True).run())
                return 0
            if cmd == "vin":
                name = args.module.lower()
                if name not in _VIN_MODULES:
                    raise SystemExit(f"no VIN on {args.module} - choose abs, speedo, radio or ecm")
                ident = Identity(client, _VIN_MODULES[name], accepted=True)
                if args.vin is None:
                    vin = ident.read_vin()
                    _emit_json({"module": ident.name, "vin": vin}) if args.json else print(f"VIN: {vin}")
                else:
                    print(ident.write_vin(args.vin))
                return 0
            bcm = BcmSecurity(client, accepted=True)
            if cmd == "pin":
                if args.restore:
                    print(bcm.pin_restore())
                elif args.digits is not None:
                    print(bcm.pin_write(args.digits))
                else:
                    pin = bcm.pin_read()
                    _emit_json({"pin": pin}) if args.json else print(f"{secure.PIN_LABEL}: {pin}")
            elif cmd == "fob":
                if args.slot is not None and args.serial is not None:
                    written = bcm.fob_assign(args.slot, args.serial)
                    print(f"{bcm.message} (serial now {written or 'empty'})")
                else:
                    st = bcm.fob_status()
                    if args.json:
                        _emit_json({"status": st.status, "fob1": st.fob1, "fob2": st.fob2})
                    else:
                        empty = lambda serial: "(empty)" if not serial or set(serial) <= {"0"} else serial
                        print(f"Key fob 1: {empty(st.fob1)}")
                        print(f"Key fob 2: {empty(st.fob2)}")
                        print(f"Status (DID 0203): {st.status}")
            elif cmd == "auto-arm":
                if args.restore:
                    print(bcm.auto_arm_restore())
                elif args.enable or args.disable:
                    print(bcm.auto_arm_set(args.enable))
                else:
                    on = bcm.auto_arm_read()
                    _emit_json({"auto_arm": on}) if args.json else print(f"Auto-arm: {'on' if on else 'off'}")
            elif cmd == "tpms":
                if args.front is not None or args.rear is not None:
                    if args.front is None or args.rear is None:
                        raise SystemExit("pass both --front and --rear to write the sensor IDs")
                    confirmed = args.yes
                    if not confirmed:
                        print("This changes the vehicle's assigned TPMS sensor IDs.", file=sys.stderr)
                        confirmed = _ask(f"Write front {args.front} / rear {args.rear}? [y/N] ") in ("y", "yes")
                    if not confirmed:
                        print("Nothing written.")
                        return 2
                    sensors = bcm.tpms_sensor_write(args.front, args.rear, confirmed=True)
                    print(f"{bcm.message}")
                else:
                    status = bcm.tpms_status_read()
                    sensors = bcm.tpms_sensor_read()
                    if args.json:
                        _emit_json({"status": status, "front": sensors.front, "rear": sensors.rear})
                    else:
                        print(f"TPMS status byte: 0x{status:02X}")
                        print(f"  Front sensor ID: {sensors.front}")
                        print(f"  Rear sensor ID : {sensors.rear}")
    except SecurityRefused as exc:
        print(f"Not done: {exc}", file=sys.stderr)
        return 2
    return 0


# ---- broadcast data (listen only) ----------------------------------------------------------------------------
def _monitor_lines(monitor: BusMonitor) -> list[str]:
    rows = monitor.snapshot()
    lines = [f"{'ID':<6} {'Hz':>6} {'count':>7}  data (* = changed in the last second)"]
    for r in rows:
        data = " ".join(f"{b:02X}{'*' if r.changed[i] else ' '}" for i, b in enumerate(r.data))
        lines.append(f"0x{r.can_id:03X} {r.rate_hz:6.1f} {r.count:7}  {data.rstrip()}")
    if not rows:
        lines.append("  (no broadcast frames yet)")
    signals = monitor.signals()
    if signals:
        lines += ["", f"Decoded ({UNCONFIRMED}):"] + [f"  {s.name:<24} {s.text}" for s in signals]
    if monitor.masked_frames:
        lines += ["", f"0x532 (anti-theft PIN frame): {monitor.masked_frames} frames masked - never shown or recorded"]
    return lines


def cmd_monitor(args) -> int:
    monitor = BusMonitor(include_diagnostic=args.include_diagnostic)
    redraw = sys.stdout.isatty() and not args.json and not args.no_redraw
    recorder = replay = None
    with contextlib.ExitStack() as stack:
        try:
            if args.csv:
                print(PRIVACY_NOTE, file=sys.stderr)
                try:
                    recorder = FrameRecorder(args.csv)
                except OSError as exc:
                    raise SystemExit(f"cannot write {args.csv}: {exc}")
                stack.callback(recorder.close)
                monitor.subscribe(recorder)
            if args.realdash is not None:
                try:
                    server = RealDashServer(host=args.realdash_host, port=args.realdash).start()
                except OSError as exc:
                    raise SystemExit(f"RealDash bridge: cannot listen on port {args.realdash}: {exc}")
                stack.callback(server.stop)
                monitor.subscribe(server)
                print(f"RealDash bridge on TCP port {server.port} - in RealDash add a CAN connection, protocol "
                      f"'RealDash CAN', to this computer's address and port {server.port}.", file=sys.stderr)
            if args.replay:
                try:
                    frames = read_frames(args.replay)
                except OSError as exc:
                    raise SystemExit(f"cannot read {args.replay}: {exc}")
                replay = Replayer(frames, monitor.feed, speed=args.speed, loop=args.loop).start()
                stack.callback(replay.stop)
                print(f"Replaying {len(frames)} frames from {args.replay}", file=sys.stderr)
            else:
                conn = stack.enter_context(open_conn(args))
                try:
                    monitor.attach(conn.client.transport)
                except TransportError as exc:
                    raise SystemExit(str(exc))
                stack.callback(monitor.detach)
                print(f"Listening on {conn.description} (nothing is transmitted)", file=sys.stderr)
            deadline = time.monotonic() + args.seconds if args.seconds else None
            while True:
                if deadline is not None and time.monotonic() >= deadline:
                    break
                if replay is not None and not replay.running:
                    break
                if redraw:
                    print("\x1b[H\x1b[J" + "\n".join(_monitor_lines(monitor)) +
                          (f"\n\nRecording to {args.csv} ({recorder.frames} frames)" if recorder else "") +
                          "\nCtrl+C to stop.", flush=True)
                time.sleep(args.interval)
        except KeyboardInterrupt:
            pass
    if args.json:
        _emit_json({"frames": [{"id": f"0x{r.can_id:03X}", "count": r.count, "rate_hz": round(r.rate_hz, 2),
                                "data": r.data.hex(" ").upper()} for r in monitor.snapshot()],
                    "signals": {s.key: s.text for s in monitor.signals()},
                    "masked_frames": monitor.masked_frames})
    elif not redraw:
        print("\n".join(_monitor_lines(monitor)))
    if recorder:
        print(f"Wrote {recorder.frames} frames to {args.csv}", file=sys.stderr)
    return 0


def cmd_realdash_xml(args) -> int:
    xml = realdash_xml()
    if args.file:
        with open(args.file, "w", encoding="utf-8") as fh:
            fh.write(xml)
        print(f"Wrote {args.file} - in RealDash: Connections -> RealDash CAN -> choose this file", file=sys.stderr)
    else:
        print(xml, end="")
    return 0


GATE_POLL_S = 0.5              # the web UI's live-pressure poll


def _sim_brake(conn, proc, gate: str, on: bool) -> None:
    """Simulated bike only: work the brake lever / pedal so the gates can pass."""
    ride = conn.ride
    if ride is None:
        return
    lever = "rear_brake" if proc.rear else "front_brake"
    if gate == "pumpwait":
        ride.brake_pumping = on
        if on:
            print("[simulated bike] pumping the brake", file=sys.stderr)
    elif on:
        setattr(ride, lever, 1.0 if gate == "press" else 0.0)
        print(f"[simulated bike] {'applying' if gate == 'press' else 'releasing'} the brake", file=sys.stderr)


def _wait_gate(conn, proc, gate: str) -> bool:
    """Poll the brake pressure until the gate passes; True = continue."""
    _sim_brake(conn, proc, gate, True)
    try:
        if gate == "pumpwait":
            watch = procedures.PumpWatch()
            while not watch.complete and not watch.timed_out:
                live = proc.live()
                watch.update(live.mc_kpa, live.pump)
                kpa = f"{live.mc_kpa:.0f} kPa" if live.mc_kpa is not None else "reading..."
                print(f"\r  {watch.elapsed:5.0f} s  pressure {kpa:<10}  pump {watch.pump_text():<26}  "
                      f"{'pumping OK' if watch.pumping else 'keep pumping'}   ", end="", file=sys.stderr, flush=True)
                time.sleep(GATE_POLL_S)
            print("", file=sys.stderr)
            print("Pump cycle complete." if watch.complete else "Safety cap reached - stopping the pump.")
            return True
        gate_ = procedures.PressureGate(gate)
        while not gate_.update(proc.live().mc_kpa):
            print(f"\r  {gate_.hint(proc.live().mc_kpa):<70}", end="", file=sys.stderr, flush=True)
            time.sleep(GATE_POLL_S)
        print("", file=sys.stderr)
        return True
    finally:
        _sim_brake(conn, proc, gate, False)


def _ask(text: str) -> str:
    try:
        return input(text).strip().lower()
    except EOFError:
        return "q"


def cmd_procedure(args) -> int:
    if not args.id:
        for p in procedures.procedures():
            print(f"  {p.id:<16} {p.name}\n  {'':<16} {p.desc}")
        return 0
    try:
        procedures.find(args.id)
    except KeyError as exc:
        raise SystemExit(str(exc.args[0]))
    with open_conn(args) as conn:
        proc = procedures.Procedure(conn.client, args.id)
        print(f"{proc.proc.name}\n{proc.proc.desc}\nCtrl+C (or 'q') stops at any time and returns the module to "
              f"the default session.\n")
        try:
            prompt = proc.start()
            while not prompt.finished:
                print(f"[{prompt.stage + 1}/{prompt.total}] {prompt.text}")
                if prompt.gate:
                    _wait_gate(conn, proc, prompt.gate)
                    if prompt.gate == "pumpwait":
                        if _ask("Press Enter to continue (q stops): ") == "q":
                            prompt = proc.abort("operator stop")
                            break
                    prompt = proc.answer(True)
                elif prompt.kind == "confirm":
                    reply = _ask("  [y/n/q] ")
                    if reply == "q":
                        prompt = proc.abort("operator stop")
                    else:
                        prompt = proc.answer(reply.startswith("y"))
                elif prompt.kind == "input":
                    value = _ask(f"  value ({prompt.field}, q stops): ")
                    prompt = proc.abort("operator stop") if value == "q" else proc.answer(True, value)
                else:
                    reply = _ask("  Enter continues, q stops: ")
                    prompt = proc.abort("operator stop") if reply == "q" else proc.answer(True)
        except KeyboardInterrupt:
            print("", file=sys.stderr)
            prompt = proc.abort("operator stop")
        finally:
            if proc.active:
                proc.abort("exit")
        print(prompt.text)
        if args.log:
            print("\n".join(proc.log), file=sys.stderr)
        return 0 if prompt.kind == "done" else 2


def cmd_web(args) -> int:
    from .web import WebServer
    with open_conn(args) as conn:
        try:
            server = WebServer(conn, host=args.host, port=args.http_port, password=args.password,
                               quiet=not args.verbose)
        except OSError as exc:
            raise SystemExit(f"cannot listen on {args.host}:{args.http_port}: {exc}")
        shown = "localhost" if args.host in ("127.0.0.1", "::1") else args.host
        print(f"HD-Diag web UI on {conn.description}")
        print(f"  open    http://{shown}:{server.port}/")
        if args.host == "0.0.0.0":
            print("  (listening on every network interface - use this computer's address on your phone or tablet)")
        print(f"  password {server.password}")
        print("Ctrl+C stops the server; every output test is returned to the ECUs first.")
        server.serve_forever()
    return 0


def cmd_selftest(_args) -> int:
    channel = f"hd-selftest-{uuid.uuid4().hex[:8]}"
    ecm = tables.module("ECM")
    from .sim import SimBus, SimEcm
    print(f"hd_diag {__version__} self-test: simulated ECM on virtual CAN channel {channel!r}")
    with SimBus(interface="virtual", channel=channel) as sim, \
            PyCanTransport(interface="virtual", channel=channel) as transport:
        sim.add(SimEcm())
        client = UdsClient(transport)
        client.session(ecm, SESSION_EXTENDED)
        print("  Extended session     OK")
        print(f"  VIN (F1EF)           {client.read_did(ecm, 0xF1EF).decode()}   (answered 'response pending' first)")
        print(f"  Calibration (F1ED)   {client.read_did(ecm, 0xF1ED).decode()}")
        dtcs = client.read_dtcs(ecm)
        print(f"  DTCs (mask 0x09)     {len(dtcs)} found (multi-frame reply)")
        _print_dtcs(dtcs, indent="    ")
        client.clear_dtcs(ecm)
        print(f"  Clear DTCs           OK - {len(client.read_dtcs(ecm, 0xFF))} left")
        client.tester_present(ecm)
    print("Self-test passed.")
    return 0


# ---- argument parsing -----------------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hd-diag", description="HD-Diag-ESP32 for a laptop - diagnostics, output tests and special functions "
                                "for 2014+ Harley-Davidson CAN bikes (bike on a stand, ignition on).")
    p.add_argument("--version", action="version", version=f"hd-diag {__version__}")
    p.add_argument("--adapter", choices=ADAPTER_KEYS, default="sim",
                   help="sim = simulated bike (default); canable = CANable PRO, candleLight firmware (gs_usb); "
                        "slcan = CANable with slcan firmware; socketcan = Linux can0; obdlink = OBDLink EX")
    p.add_argument("--port", help="serial port for slcan / obdlink, e.g. COM5 or /dev/ttyACM0")
    p.add_argument("--channel", help="python-can channel (canable: device index, default 0; socketcan: can0)")
    p.add_argument("--bitrate", type=int, default=500_000, help="CAN bitrate (default 500000, what HD bikes use)")
    p.add_argument("--baud", type=int, default=115200, help="serial speed for obdlink (default 115200)")
    p.add_argument("--serial-log", help="obdlink: append the whole adapter conversation to this file")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--sim-mode", choices=["ride", "idle", "engine_off"], default="ride",
                   help="simulated bike only: riding (default), parked with the engine idling, or engine off")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("adapter", help="open the adapter and show what it is").set_defaults(func=cmd_adapter)
    s = sub.add_parser("scan", help="find which modules answer")
    s.add_argument("--dtc", action="store_true", help="also read each module's trouble codes")
    s.set_defaults(func=cmd_scan)
    s = sub.add_parser("info", help="read a module's identification (part numbers, versions, configuration)")
    s.add_argument("module", help="ECM, ABS, BCM, SCM, LHC, RHC, EHCU, RADIO or SPEEDO")
    s.set_defaults(func=cmd_info)
    s = sub.add_parser("vin", help="read the VIN and decode it (model, year, engine)")
    s.add_argument("--module", default="ECM", help="module to ask first (default ECM)")
    s.set_defaults(func=cmd_vin)

    dtc = sub.add_parser("dtc", help="trouble codes").add_subparsers(dest="dtc_command", required=True)
    s = dtc.add_parser("read", help="read stored trouble codes")
    s.add_argument("module", nargs="?", default="all", help="module name, or 'all' (default)")
    s.add_argument("--mask", type=lambda v: int(v, 0), default=0x09,
                   help="DTC status mask (default 0x09 = failed or confirmed, like the ESP32; 0xFF = all)")
    s.set_defaults(func=cmd_dtc_read)
    s = dtc.add_parser("clear", help="clear a module's stored trouble codes (asks first)")
    s.add_argument("module")
    s.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    s.set_defaults(func=cmd_dtc_clear)
    s = dtc.add_parser("lookup", help="describe trouble codes from the offline database (no adapter needed)")
    s.add_argument("codes", nargs="+")
    s.set_defaults(func=cmd_dtc_lookup)

    s = sub.add_parser("live", help="live data (engine speed, temperatures, switches...) - read-only, Ctrl+C stops")
    s.add_argument("modules", nargs="*", metavar="module",
                   help=f"modules to read (default ECM): {', '.join(supported_modules())}")
    s.add_argument("--interval", type=float, default=0.5, help="seconds between readings (default 0.5)")
    s.add_argument("--count", type=int, default=0, help="stop after this many readings (default: until Ctrl+C)")
    s.add_argument("--csv", help="also record every reading to this CSV file")
    s.add_argument("--keys", help="only these values, comma separated (e.g. engine_speed,vehicle_speed)")
    s.add_argument("--units", choices=["metric", "imperial"], default="metric",
                   help="imperial shows mph, miles and degrees F (default metric)")
    s.add_argument("--no-redraw", action="store_true", help="print each reading below the last instead of "
                   "redrawing the screen")
    s.set_defaults(func=cmd_live)

    s = sub.add_parser("outputs", help="list a module's output tests (the set its software supports)")
    s.add_argument("module", help=", ".join(output_modules()))
    s.add_argument("--set", type=int, help="use this test set instead of the automatic choice (see the list)")
    s.set_defaults(func=cmd_outputs)
    s = sub.add_parser("output", help="run one output test - it starts at once; Ctrl+C returns control")
    s.add_argument("module", help=", ".join(output_modules()))
    s.add_argument("key", help="test key from 'hd-diag outputs MODULE'")
    s.add_argument("--seconds", type=float, help="on/off and stepped tests: stop after this long "
                   "(default: until Ctrl+C; the firmware limits of 60 s / 120 s always apply)")
    s.add_argument("--step", type=int, help="stepped tests: go to this step (index from the list)")
    s.add_argument("--set", type=int, help="use this test set instead of the automatic choice")
    s.add_argument("--speed-unknown-ok", action="store_true",
                   help="ABS: start even if no module reports wheel speed (you confirm the bike is stationary)")
    s.set_defaults(func=cmd_output)

    sp = sub.add_parser("special", help="ECM special functions: speedometer calibration, idle speed, "
                                        "configuration bits, TPS / AFV reset")
    spc = sp.add_subparsers(dest="special_command", required=True)
    s = spc.add_parser("speedo-cal", help="read the speedometer calibration (and suggest / write a new value)")
    s.add_argument("--speedometer", type=float, help="speed the speedometer showed")
    s.add_argument("--gps", type=float, help="real speed (GPS) at the same time")
    s.add_argument("--write", type=int, help="write this calibration value (500..5000)")
    s = spc.add_parser("idle", help="read the idle speed (and write a new one - engine running)")
    s.add_argument("--write", type=int, help="new idle speed in rpm (rounded to 8 rpm)")
    s.add_argument("--profile", type=int, help="use this function set instead of the automatic choice")
    s = spc.add_parser("cfgbit", help="ECM configuration bits (F1E8): list them, or enable / disable one")
    s.add_argument("key", nargs="?", help="configuration bit (lists all when left out)")
    onoff = s.add_mutually_exclusive_group()
    onoff.add_argument("--enable", action="store_true")
    onoff.add_argument("--disable", action="store_true")
    s.add_argument("--profile", type=int, help="use this function set instead of the automatic choice")
    spc.add_parser("tps-reset", help="TPS reset / throttle relearn (then cycle the ignition)")
    spc.add_parser("afv-reset", help="reset the adaptive air-fuel values (takes ~10 s, keep the ignition on)")
    spc.add_parser("clear-adaptations", help="clear the ECM's adaptations (also clears its trouble codes)")
    sp.set_defaults(func=cmd_special)

    s = sub.add_parser("config", help="configuration options (bcm, speedo, radio, hc): list with current values, "
                                      "show one, or change one")
    s.add_argument("module", help="bcm, speedo, radio, or hc (hand controls: cruise / push-to-talk side)")
    s.add_argument("key", nargs="?", help="option to show or change (hc: left / right)")
    s.add_argument("option", nargs="?", help="new value: its number or (part of) its text")
    s.add_argument("--profile", type=int, help="radio: use this option set instead of the automatic choice")
    s.add_argument("--yes", action="store_true", help="options with a warning: don't ask")
    s.set_defaults(func=cmd_config)

    sec = sub.add_parser("security", help="theft-protection: anti-theft PIN, key fobs, auto-arm, TPMS sensor IDs, "
                                          "ECM pairing, VIN writes (own the bike or have consent - asks you first)")
    accept = argparse.ArgumentParser(add_help=False)
    accept.add_argument("--accept", action="store_true", help="accept the responsibility disclaimer without the prompt")
    secc = sec.add_subparsers(dest="security_command", required=True)
    s = secc.add_parser("pin", parents=[accept], help="read the anti-theft PIN, or write 5 digits (1-9), or --restore")
    s.add_argument("digits", nargs="?", help="new 5-digit PIN (each digit 1-9); left out = read")
    s.add_argument("--restore", action="store_true", help="put back the PIN first read this session")
    s = secc.add_parser("fob", parents=[accept],
                        help="show key-fob slots, or assign and activate one: fob <slot> <serial>")
    s.add_argument("slot", nargs="?", type=int, help="1 or 2 (left out = show both)")
    s.add_argument("serial", nargs="?", help="12-byte fob serial in hex (e.g. 01-02-...-0C)")
    s = secc.add_parser("auto-arm", parents=[accept], help="read auto-arm, or --enable / --disable, or --restore")
    onoff = s.add_mutually_exclusive_group()
    onoff.add_argument("--enable", action="store_true")
    onoff.add_argument("--disable", action="store_true")
    s.add_argument("--restore", action="store_true", help="put back the value first read this session")
    s = secc.add_parser("tpms", parents=[accept],
                        help="read the TPMS status and sensor IDs, or write them with --front/--rear")
    s.add_argument("--front", help="front sensor ID, 4 hex bytes (e.g. AA-BB-CC-DD)")
    s.add_argument("--rear", help="rear sensor ID, 4 hex bytes")
    s.add_argument("--yes", action="store_true", help="writing sensor IDs: don't ask")
    secc.add_parser("pair", parents=[accept],
                    help="ECM / security-module pairing after a swap (then try a normal start)")
    s = secc.add_parser("vin", parents=[accept], help="read a module's VIN, or write 17 characters")
    s.add_argument("module", help="abs, speedo, radio or ecm")
    s.add_argument("vin", nargs="?", help="new 17-character VIN (left out = read)")
    sec.set_defaults(func=cmd_security)

    s = sub.add_parser("monitor", help="broadcast frames on the bus - listen only: IDs, rates, bytes, decoded "
                                       "signals; record, replay, RealDash bridge (Ctrl+C stops)")
    s.add_argument("--seconds", type=float, default=0, help="stop after this long (default: until Ctrl+C)")
    s.add_argument("--interval", type=float, default=0.5, help="screen refresh in seconds (default 0.5)")
    s.add_argument("--csv", help="record every frame to this CSV file (0x532 is never recorded)")
    s.add_argument("--include-diagnostic", action="store_true",
                   help="also show the 0x7C0-0x7FF diagnostic range (requests and replies)")
    s.add_argument("--realdash", type=int, nargs="?", const=REALDASH_PORT, metavar="PORT",
                   help=f"run the RealDash bridge on this TCP port (default {REALDASH_PORT})")
    s.add_argument("--realdash-host", default="0.0.0.0",
                   help="address the bridge listens on (default all; 127.0.0.1 = this computer only)")
    s.add_argument("--replay", metavar="CSV", help="play a recording back instead of listening (no adapter needed)")
    s.add_argument("--speed", type=float, default=1.0, help="replay speed (default 1.0 = real time)")
    s.add_argument("--loop", action="store_true", help="replay: start again at the end")
    s.add_argument("--no-redraw", action="store_true", help="print the table once at the end instead of redrawing")
    s.set_defaults(func=cmd_monitor)
    s = sub.add_parser("realdash-xml", help="write the RealDash channel description for the decoded signals")
    s.add_argument("file", nargs="?", help="output file (default: print it)")
    s.set_defaults(func=cmd_realdash_xml)

    s = sub.add_parser("procedure", help="guided ABS procedures (bleed, complete installation) - lists them "
                                         "without an id")
    s.add_argument("id", nargs="?", help=", ".join(procedures.OFFERED))
    s.add_argument("--log", action="store_true", help="print every request and reply at the end")
    s.set_defaults(func=cmd_procedure)

    s = sub.add_parser("web", help="serve the ESP32's web UI from this computer (phone / tablet in the browser)")
    s.add_argument("--host", default="127.0.0.1",
                   help="address to listen on (default 127.0.0.1 = this computer only; 0.0.0.0 = the whole network)")
    s.add_argument("--http-port", type=int, default=8080, help="TCP port (default 8080; 0 = any free port)")
    s.add_argument("--password", help="login password (default: a new random one, printed at start)")
    s.add_argument("--verbose", action="store_true", help="log every HTTP request")
    s.set_defaults(func=cmd_web)

    sub.add_parser("selftest", help="end-to-end test against a simulated ECM (no hardware)").set_defaults(
        func=cmd_selftest)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except TransportError as exc:
        print(f"Adapter problem: {exc}", file=sys.stderr)
        return 3
    except UdsError as exc:
        print(f"Diagnostic error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
