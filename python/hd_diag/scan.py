# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Find which modules are on the bus.

The firmware broadcasts TesterPresent to 0x7DF; here each known module is asked directly (3E 00), which works the
same on every adapter, including command-based ones like the OBDLink EX. Any answer - even a negative response -
means the module is there.
"""
from __future__ import annotations

from dataclasses import dataclass

from .dtc import DtcRecord
from .tables import Module, modules
from .uds import NegativeResponse, NoResponse, UdsClient, UdsError

SCAN_TIMEOUT = 0.3     # seconds per module; present modules answer in milliseconds


@dataclass
class ScanResult:
    module: Module
    present: bool
    dtcs: list[DtcRecord] | None = None    # filled when scanning with DTCs; None if not read / not readable
    error: str = ""


def scan(client: UdsClient, with_dtcs: bool = False, timeout: float = SCAN_TIMEOUT) -> list[ScanResult]:
    """Ask every known module for a TesterPresent reply; optionally read each present module's DTCs."""
    results = []
    saved_timeout, client.timeout = client.timeout, timeout
    try:
        for module in modules():
            try:
                client.tester_present(module, suppress_response=False)
                present = True
            except NegativeResponse:
                present = True
            except NoResponse:
                present = False
            results.append(ScanResult(module=module, present=present))
    finally:
        client.timeout = saved_timeout
    if with_dtcs:
        for result in results:
            if result.present:
                try:
                    result.dtcs = client.read_dtcs(result.module)
                except UdsError as exc:
                    result.error = str(exc)
    return results
