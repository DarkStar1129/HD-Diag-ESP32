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
from .output_session import OutputRefused, OutputSession, SpeedUnknown
from .outputs import output_modules, profiles
from .scan import scan
from .connection import ADAPTER_KEYS, open_connection
from .transport import PyCanTransport, TransportError
from .uds import SESSION_EXTENDED, UdsClient, UdsError


# ---- adapter handling -----------------------------------------------------------------------------------------
@contextlib.contextmanager
def open_client(args):
    """Yield a UdsClient for the chosen adapter (the simulated bike runs while the client is open)."""
    try:
        conn = open_connection(args.adapter, port=args.port, channel=args.channel, bitrate=args.bitrate,
                               baud=args.baud, serial_log=args.serial_log, sim_mode=args.sim_mode)
    except ValueError as exc:
        raise SystemExit(f"--adapter {args.adapter}: {exc} - pass it with --port")
    with conn:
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
    p = argparse.ArgumentParser(prog="hd-diag", description="HD-Diag-ESP32 for a laptop - diagnostics and output tests "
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
