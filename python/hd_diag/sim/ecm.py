# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""A simulated Engine Control Module (0x7E0 / 0x7E8) with synthetic data."""
from __future__ import annotations

from ..tables import module
from .module import SimModule, StoredDtc

# Synthetic values - NOT from any real motorcycle. The VIN decodes as a 2015 Touring (it is the VIN-decoder unit
# test's example); the part number "41000706" selects the ECM's second ECU-info set, like a real 2017+ ECM would.
SIM_VIN = b"1HD1KEL10FB600000"
SIM_PART_NUMBER = b"41000706"
SIM_CALIBRATION_ID = b"HDSIM-CAL-0001"
SIM_HOMOLOGATION_ID = b"SIM-HOMOLOGATION"


def SimEcm() -> SimModule:  # noqa: N802 - reads like a class at the call site
    """An ECM that answers sessions, tester present, identification DIDs and DTC services.

    - DIDs: VIN (F1EF and F190), part number (F1EA), calibration ID (F1ED), homologation ID (F1EE),
      software version (F1F5, 2 bytes).
    - F1EF answers "response pending" first, to exercise the P2* path.
    - Three stored DTCs, so a DTC read is a multi-frame (ISO-TP) reply:
        P0107-00 confirmed, U0100-01 test failed + confirmed, B2206-00 pending only (filtered out by mask 0x09).
    """
    return SimModule(
        module=module("ECM"),
        dids={
            0xF1EF: SIM_VIN,
            0xF190: SIM_VIN,
            0xF1EA: SIM_PART_NUMBER,
            0xF1ED: SIM_CALIBRATION_ID,
            0xF1EE: SIM_HOMOLOGATION_ID,
            0xF1F5: bytes([0x00, 0x2A]),
        },
        slow_dids={0xF1EF},
        dtcs=[
            StoredDtc(0x01, 0x07, 0x00, 0x08),   # P0107-00, confirmed
            StoredDtc(0xC1, 0x00, 0x01, 0x09),   # U0100-01, test failed + confirmed
            StoredDtc(0xA2, 0x06, 0x00, 0x04),   # B2206-00, pending only
        ],
    )
