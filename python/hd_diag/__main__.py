# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Command line. Phase 0 only has `selftest`; the real diagnostic commands arrive in Phase 1.

    python -m hd_diag selftest     # simulated ECM on a virtual CAN bus, queried end to end - no hardware needed
"""
from __future__ import annotations

import argparse
import sys
import uuid

from . import __version__, tables
from .sim import SimBus, SimEcm
from .transport import PyCanTransport
from .uds import SESSION_EXTENDED, UdsClient


def selftest() -> int:
    channel = f"hd-selftest-{uuid.uuid4().hex[:8]}"
    ecm = tables.module("ECM")
    print(f"hd_diag {__version__} self-test: simulated ECM on virtual CAN channel {channel!r}")
    with SimBus(interface="virtual", channel=channel) as sim, \
            PyCanTransport(interface="virtual", channel=channel) as transport:
        sim.add(SimEcm())
        client = UdsClient(transport)
        client.session(ecm, SESSION_EXTENDED)
        print(f"  Extended session     OK")
        print(f"  VIN (F1EF)           {client.read_did(ecm, 0xF1EF).decode()}   (answered 'response pending' first)")
        print(f"  Part number (F1EA)   {client.read_did(ecm, 0xF1EA).decode()}")
        dtcs = client.read_dtcs(ecm)
        print(f"  DTCs (mask 0x09)     {len(dtcs)} found (multi-frame reply)")
        for d in dtcs:
            print(f"    {d.code:9} {d.status_text:28} {d.description}")
        client.clear_dtcs(ecm)
        print(f"  Clear DTCs           OK - {len(client.read_dtcs(ecm, 0xFF))} left")
        client.tester_present(ecm)
    print("Self-test passed.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hd_diag", description="HD-Diag-ESP32 for a laptop (Phase 0).")
    parser.add_argument("--version", action="version", version=f"hd_diag {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("selftest", help="run a simulated ECM on a virtual CAN bus and query it end to end")
    args = parser.parse_args(argv)
    if args.command == "selftest":
        return selftest()
    return 2


if __name__ == "__main__":
    sys.exit(main())
