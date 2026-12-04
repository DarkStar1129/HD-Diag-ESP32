# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Simulated HD modules with synthetic data.

Identification values use part / calibration number prefixes that appear in the firmware's ECU-info rules, so the
same item set is selected as on a real module of that family. Everything else (VIN, serials, dates, codes) is made
up to exercise the code paths - NOT taken from any real motorcycle. Some DIDs are deliberately missing so the
"module refused this item" (N/A) path is exercised too.

Live data (DID 0x0200) comes from a shared RideModel (sim/ride.py), encoded in the layout each module's
calibration ID selects - so the app has to identify the layout correctly to show sensible values.
"""
from __future__ import annotations

from ..live import LIVE_DID, choose_layout
from ..tables import module
from .module import SimModule, StoredDtc
from .ride import RideModel, encode_abs, encode_bcm, encode_ecm, encode_gen

# A made-up VIN that decodes as a 2015 Touring (also the VIN-decoder unit test's example).
SIM_VIN = b"1HD1KEL10FB600000"
SIM_ECM_CALIBRATION = b"41000706"        # ECM rule "41000706" -> item set 1
SIM_ECM_PART_NUMBER = b"SIM-ECM-PN-01"
SIM_ABS_CALIBRATION = b"41100060"        # ABS rule "41100060" -> item set 0
SIM_BCM_PART_NUMBER = b"41000674"        # BCM rule "41000674" -> item set 1
SIM_SPEEDO_CALIBRATION = b"70901105"     # SPEEDO rule "70901105" -> item set 1 (odometer items)
SIM_ODOMETER_M = 12_345_678              # 12,345.678 km


def _live(ride: RideModel | None, name: str, ident: bytes, encoder) -> dict:
    """{0x0200: callable} producing live data in the layout that `ident` selects for module `name`."""
    ride = ride or RideModel()
    family = choose_layout(name, ident.decode()).family
    return {LIVE_DID: lambda: encoder(ride.values(), family)}


def SimEcm(ride: RideModel | None = None) -> SimModule:  # noqa: N802 - reads like a class at the call site
    """Engine Control Module (0x7E0). F1EF answers "response pending" first. Three stored DTCs (one pending-only)."""
    return SimModule(
        module=module("ECM"),
        dids={
            0xF1EF: SIM_VIN, 0xF190: SIM_VIN,
            0xF1EA: SIM_ECM_PART_NUMBER,
            0xF1ED: SIM_ECM_CALIBRATION,
            0xF1EE: b"SIM-HOMOLOGATION",
            0xF193: b"SIM-ECM-HW-01",
            0xF1EC: b"SIM-ECM-ASSY-01",
            0xF1E7: bytes([0x00]),                                       # not race tuned
            0xF1E8: bytes([0x10, 0x00, 0x04, 0x00, 0x00, 0x00, 0x00, 0x00]),  # EITMS bit set
            0x1001: bytes([0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08]),
            0xF19D: bytes.fromhex("2026010100000000"),                  # installation date
            0xF199: bytes.fromhex("2026060100000000"),                  # reprogrammed
            0xF180: bytes.fromhex("0101020304"),
            0xF181: bytes.fromhex("0102000001"),
            0xF1F5: bytes([0x00, 0x2A]),
            # F19B (date calibrated) and F182 (calibration version) deliberately missing -> NRC 0x31 -> "N/A"
        },
        slow_dids={0xF1EF},
        dynamic_dids=_live(ride, "ECM", SIM_ECM_CALIBRATION, encode_ecm),
        dtcs=[
            StoredDtc(0x01, 0x07, 0x00, 0x08),   # P0107-00 confirmed
            StoredDtc(0xC1, 0x00, 0x01, 0x09),   # U0100-01 test failed + confirmed
            StoredDtc(0xA2, 0x06, 0x00, 0x04),   # B2206-00 pending only (hidden by the default mask 0x09)
        ],
    )


def SimAbs(ride: RideModel | None = None) -> SimModule:  # noqa: N802
    """Anti-lock Braking System (0x7E1). One confirmed wheel-speed code."""
    return SimModule(
        module=module("ABS"),
        dids={
            0xF1EF: SIM_VIN,
            0xF1EA: b"SIM-ABS-HW-01",
            0xF1ED: SIM_ABS_CALIBRATION,
            0xF1E9: bytes.fromhex("20250315"),
            0xF1EE: b"SIM-ABS-HOMOL",
            0xF1EB: b"SIM-ABS-APP-01",
            0xF1EC: b"SIM-ABS-ASSY-01",
        },
        dynamic_dids=_live(ride, "ABS", SIM_ABS_CALIBRATION, encode_abs),
        dtcs=[StoredDtc(0x50, 0x21, 0x00, 0x08)],     # C1021-00 confirmed
    )


def SimBcm(ride: RideModel | None = None) -> SimModule:  # noqa: N802
    """Body Control Module (0x7E2). Identified by part number; no stored DTCs."""
    return SimModule(
        module=module("BCM"),
        dids={
            0xF1EA: SIM_BCM_PART_NUMBER,
            0xF1ED: b"SIM-BCM-CAL-01",
            0xF1F9: b"SIM-BCM-SUPPLIER",
            0x1001: bytes([0x05, 0x00, 0x04, 0x00, 0x10, 0x20, 0x40, 0x00]),
            0xF191: b"SIM-BCM-HW-01",
        },
        dynamic_dids=_live(ride, "BCM", SIM_BCM_PART_NUMBER, encode_bcm),
    )


def SimSpeedo(ride: RideModel | None = None) -> SimModule:  # noqa: N802
    """Speedometer / instrument cluster (0x7F2), with a synthetic odometer reading in DID 0x0206."""
    odometer = SIM_ODOMETER_M.to_bytes(4, "big")
    return SimModule(
        module=module("SPEEDO"),
        dids={
            0xF1ED: SIM_SPEEDO_CALIBRATION,
            0xF193: b"SIM-IM-HW-01",
            0xF18C: b"SIMSERIAL0001",
            0xF190: SIM_VIN,
            0x0206: odometer + odometer,       # accumulated and displayed odometer, metres -> km with scale 0.001
            0x1001: bytes(8),
        },
        dynamic_dids=_live(ride, "SPEEDO", SIM_SPEEDO_CALIBRATION,
                           lambda values, layout: encode_gen(values, "SPEEDO", layout)),
    )


def SimScm(ride: RideModel | None = None) -> SimModule:  # noqa: N802
    """Security module (0x7D0, replies on 0x7D8). Identification + live data (default layout)."""
    return SimModule(
        module=module("SCM"),
        dids={0xF1EA: b"SIM-SCM-HW-01", 0xF1EE: b"SIM-SCM-HOMOL"},
        dynamic_dids=_live(ride, "SCM", b"SIM-SCM-HW-01", lambda values, layout: encode_gen(values, "SCM", layout)),
    )


def default_bike(ride: RideModel | None = None) -> list[SimModule]:
    """A simulated bike: ECM, ABS, BCM, speedometer and security module (no radio, hand controls or EHCU),
    all reporting live data from the same simulated ride."""
    ride = ride or RideModel()
    return [SimEcm(ride), SimAbs(ride), SimBcm(ride), SimSpeedo(ride), SimScm(ride)]
