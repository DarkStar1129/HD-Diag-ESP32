# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Command-line tool (Phase 1: read-only diagnostics, plus clearing DTCs).

    hd-diag --adapter sim scan --dtc                  # simulated bike, no hardware
    hd-diag --adapter canable scan                    # CANable PRO, candleLight firmware
    hd-diag --adapter slcan --port COM5 info ECM      # CANable with slcan firmware
    hd-diag --adapter obdlink --port COM4 vin         # OBDLink EX
    hd-diag dtc lookup P0107                          # offline, no adapter needed
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sys
import uuid
from dataclasses import asdict

from . import __version__, tables
from .dtc import DtcRecord, lookup_description
from .ecu_info import read_ecu_info, read_vehicle
from .scan import scan
from .transport import PyCanTransport, StnTransport, TransportError
from .uds import SESSION_EXTENDED, UdsClient, UdsError

ADAPTERS = ("sim", "canable", "slcan", "socketcan", "obdlink")


# ---- adapter handling -----------------------------------------------------------------------------------------
@contextlib.contextmanager
def open_client(args):
    """Yield a UdsClient for the chosen adapter (and keep a simulated bike running for --adapter sim)."""
    with contextlib.ExitStack() as stack:
        if args.adapter == "sim":
            from .sim import SimBus, default_bike
            channel = f"hd-cli-{uuid.uuid4().hex[:8]}"
            sim = stack.enter_context(SimBus(interface="virtual", channel=channel))
            for module in default_bike():
                sim.add(module)
            transport = stack.enter_context(PyCanTransport(interface="virtual", channel=channel))
        elif args.adapter == "canable":
            transport = stack.enter_context(PyCanTransport(interface="gs_usb", channel=args.channel or 0,
                                                           bitrate=args.bitrate))
        elif args.adapter == "slcan":
            transport = stack.enter_context(PyCanTransport(interface="slcan", channel=_need_port(args),
                                                           bitrate=args.bitrate))
        elif args.adapter == "socketcan":
            transport = stack.enter_context(PyCanTransport(interface="socketcan", channel=args.channel or "can0",
                                                           bitrate=None))
        elif args.adapter == "obdlink":
            transport = stack.enter_context(StnTransport(port=_need_port(args), baudrate=args.baud,
                                                         log_path=args.serial_log))
        else:
            raise SystemExit(f"unknown adapter {args.adapter!r}")
        yield UdsClient(transport)


def _need_port(args) -> str:
    if not args.port:
        raise SystemExit(f"--adapter {args.adapter} needs --port (e.g. COM5 on Windows, /dev/ttyACM0 on Linux)")
    return args.port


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
    p = argparse.ArgumentParser(prog="hd-diag", description="HD-Diag-ESP32 for a laptop - read-only diagnostics "
                                "for 2014+ Harley-Davidson CAN bikes (bike on a stand, ignition on).")
    p.add_argument("--version", action="version", version=f"hd-diag {__version__}")
    p.add_argument("--adapter", choices=ADAPTERS, default="sim",
                   help="sim = simulated bike (default); canable = CANable PRO, candleLight firmware (gs_usb); "
                        "slcan = CANable with slcan firmware; socketcan = Linux can0; obdlink = OBDLink EX")
    p.add_argument("--port", help="serial port for slcan / obdlink, e.g. COM5 or /dev/ttyACM0")
    p.add_argument("--channel", help="python-can channel (canable: device index, default 0; socketcan: can0)")
    p.add_argument("--bitrate", type=int, default=500_000, help="CAN bitrate (default 500000, what HD bikes use)")
    p.add_argument("--baud", type=int, default=115200, help="serial speed for obdlink (default 115200)")
    p.add_argument("--serial-log", help="obdlink: append the whole adapter conversation to this file")
    p.add_argument("--json", action="store_true", help="machine-readable output")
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
