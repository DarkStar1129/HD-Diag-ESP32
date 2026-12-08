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

from .. import security
from ..live import LIVE_DID, choose_layout
from ..tables import module
from .module import SimModule, StoredDtc
from .ride import RideModel, encode_abs, encode_bcm, encode_ecm, encode_gen

# A made-up VIN that decodes as a 2015 Touring (also the VIN-decoder unit test's example).
SIM_VIN = b"1HD1KEL10FB600000"
SIM_ECM_CALIBRATION = b"41000706"        # ECM rule "41000706" -> item set 1
SIM_ECM_PART_NUMBER = b"SIM-ECM-PN-01"
SIM_ABS_CALIBRATION = b"41100106"        # ABS rules "41100106": item set 0, live layout C (brake pressures),
                                         # output test set 9
SIM_BCM_PART_NUMBER = b"41000674"        # BCM rule "41000674" -> item set 1
SIM_SPEEDO_CALIBRATION = b"70901105"     # SPEEDO rule "70901105" -> item set 1 (odometer items)
SIM_ODOMETER_M = 12_345_678              # 12,345.678 km
SIM_SPEEDO_CAL = 1840                    # ECM speedometer calibration value (DID 0x0100), made up
SIM_IDLE_BYTE = 0x06                     # ECM idle speed (DID 0x0101): 6 * 8 + 1000 = 1048 rpm
SIM_RADIO_PART_NUMBER = b"76000780"      # radio rule "76000780" -> Boom!Box GTS option set
SIM_LHC_PART_NUMBER = b"71500427"        # hand control schemes: LHC selector in byte 0 (0 / 1),
SIM_RHC_PART_NUMBER = b"71500129"        # RHC selector in byte 5 (0x4A left / 0x49 right)
SIM_RADIO_FDBD = bytes.fromhex("5A3C9E210000")   # made up: seed 5A3C -> key 9E21


def _writes_need_security(request: bytes) -> bool:
    return request[:1] == b"\x2E"

# Output tests: the simulated ECM wants security access for these requests (NRC 0x33 until unlocked), so the
# app's unlock-and-retry path is exercised; the purge / idle-speed tests work without it, as their database entry
# says. The speedometer wants it for the tachometer sweep only.
_ECM_SECURE_PREFIXES = tuple(bytes.fromhex(h) for h in ("2F0505", "2F0506", "2F0501", "2F0509", "2F0507", "2F0508", "31", "2E"))


def _ecm_needs_security(request: bytes) -> bool:
    return request.startswith(_ECM_SECURE_PREFIXES)


def _speedo_needs_security(request: bytes) -> bool:
    return len(request) == 9 and request[:4] == b"\x2F\x05\x00\x03" and request[4:6] == b"\0\0" and any(request[6:])


def _ecm_key_for(dids: dict[int, bytes]):
    """The ECM's seed -> key, with the table and flag its own identification selects (as the firmware computes it)."""
    def reply(did: int) -> bytes | None:
        return bytes((0x62, did >> 8, did & 0xFF)) + dids[did] if did in dids else None

    def key(seed: bytes) -> bytes:
        f1f4 = reply(0xF1F4)
        table = security.ecm_select_table(reply(0xF1EA), f1f4, reply(0xF1EC))
        return security.ecm_key(seed, security.ecm_flag(f1f4), table)
    return key


def _live(ride: RideModel | None, name: str, ident: bytes, encoder) -> dict:
    """{0x0200: callable} producing live data in the layout that `ident` selects for module `name`."""
    ride = ride or RideModel()
    family = choose_layout(name, ident.decode()).family
    return {LIVE_DID: lambda: encoder(ride.values(), family)}


def SimEcm(ride: RideModel | None = None) -> SimModule:  # noqa: N802 - reads like a class at the call site
    """Engine Control Module (0x7E0). F1EF answers "response pending" first. Three stored DTCs (one pending-only).
    Output tests and writes need the extended session; most need security access (seed/key from the firmware)."""
    ecm = SimModule(
        module=module("ECM"),
        dids={
            0xF1EF: SIM_VIN, 0xF190: SIM_VIN,
            0xF1EA: SIM_ECM_PART_NUMBER,
            0xF1ED: SIM_ECM_CALIBRATION,
            0xF1EE: b"SIM-HOMOLOGATION",
            0xF193: SIM_ECM_CALIBRATION,                                # calibration ID (picks the output tests)
            0xF1EC: b"SIM-ECM-ASSY-01",
            0xF1F4: bytes([0x01, 0x45, 0x00, 0x00]),                     # security key flag (byte 1)
            0x0100: SIM_SPEEDO_CAL.to_bytes(2, "big"),                   # speedometer calibration
            0x0101: bytes([SIM_IDLE_BYTE]),                              # idle speed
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
        needs_security=_ecm_needs_security,
        writable_dids={0x0100, 0x0101, 0xF1E8},
    )
    ecm.key_for_seed = _ecm_key_for(ecm.dids)
    return ecm


# Guided ABS bleed: the pump run (2F FB 02 ..) needs security access (the procedure unlocks first) and runs three
# pulses by itself; DID 0x0151 is the "installation complete" flag the ABS complete-installation step clears.
ABS_PUMP_PULSES = ((0.0, 4.0), (7.0, 11.0), (14.0, 18.0))     # seconds after the pump-run request: on .. off
ABS_PUMP_DID = 0xFB02


def _abs_needs_security(request: bytes) -> bool:
    if request[:3] == b"\x2E\xF1\xEF":                                   # VIN (identity) write
        return True
    return request[:3] == b"\x2F\xFB\x02" and len(request) > 3 and request[3] != 0x00


def _abs_pump(abs_: SimModule):
    def running() -> bool:
        since = abs_.io_since.get(ABS_PUMP_DID)
        if since is None or ABS_PUMP_DID not in abs_.io_active:
            return False
        t = abs_.clock() - since
        return any(on <= t < off for on, off in ABS_PUMP_PULSES)
    return running


def SimAbs(ride: RideModel | None = None) -> SimModule:  # noqa: N802
    """Anti-lock Braking System (0x7E1). One confirmed wheel-speed code. Brake pressures follow the ride model's
    lever / pedal; the pump runs its three pulses after the (secured) pump-run request."""
    ride = ride or RideModel()
    abs_ = SimModule(
        module=module("ABS"),
        dids={
            0xF1EF: SIM_VIN,
            0xF1EA: b"SIM-ABS-HW-01",
            0xF1ED: SIM_ABS_CALIBRATION,
            0xF1E9: bytes.fromhex("20250315"),
            0xF1EE: b"SIM-ABS-HOMOL",
            0xF1EB: b"SIM-ABS-APP-01",
            0xF1EC: b"SIM-ABS-ASSY-01",
            0x0151: b"\x01",                                             # ABS installation not complete
        },
        dynamic_dids=_live(ride, "ABS", SIM_ABS_CALIBRATION, encode_abs),
        dtcs=[StoredDtc(0x50, 0x21, 0x00, 0x08)],     # C1021-00 confirmed
        key_for_seed=security.abs_key,
        needs_security=_abs_needs_security,
        writable_dids={0x0151, 0xF1EF},
    )
    ride.abs_pump = _abs_pump(abs_)
    return abs_


# Configuration options (made-up values): one byte per BCM option DID, the speedometer's blocks, the radio's.
_BCM_CONFIG = {
    0x0131: b"\x00", 0x0133: b"\x01", 0x0135: b"\x00", 0x0137: b"\x00", 0x0138: b"\x00", 0x0139: b"\x30",
    0x013A: b"\x00", 0x013B: b"\x02", 0x013D: b"\x00", 0x0180: b"\x11", 0x0181: b"\x01", 0x0182: b"\x00",
    0x0185: b"\x01", 0x0188: b"\x01",
}
_SPEEDO_CONFIG = {
    0x0157: bytes([0x00, 0x00, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00]),   # ABS telltale on, no parking brake
    0x0158: bytes([0x01, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00]),   # mile
    0x0165: bytes([0x01, 0x00]),                                         # TPMS display on
}
# Theft-protection data (made up): anti-theft PIN, two key-fob serials, programming flag, status, TPMS.
_BCM_SECURITY = {
    0x0141: bytes([0x01, 0x02, 0x03, 0x04, 0x05, 0x00]),                 # PIN "12345"
    0x0170: bytes.fromhex("0102030405060708090A0B0C"),                   # key fob 1 serial
    0x0173: bytes(12),                                                   # key fob 2 serial (empty slot)
    0x0178: bytes([0x00]),                                               # fob programming flag
    0x0203: bytes([0x00, 0x00]),                                         # keyless / fob status
    0x013C: bytes([0x03]),                                               # TPMS status byte
    0x0189: bytes.fromhex("11223344"),                                   # front TPMS sensor ID
    0x018A: bytes.fromhex("55667788"),                                   # rear TPMS sensor ID
}
_RADIO_CONFIG = {
    0xF1E8: bytes([0x00, 0x8A, 0x00, 0x01, 0x01, 0x00]),                 # 4 speakers; nav, CB, TPMS; DAB; wired mic
    0x0100: b"\x01", 0x0101: b"\x01", 0x0102: b"\x01", 0x0103: b"\x00", 0x0104: b"\x00", 0x0105: b"\x00",
    0x0109: b"\x01", 0x010A: b"\x00", 0x010B: b"\x02", 0x010C: b"\x01",
}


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
            **_BCM_CONFIG, **_BCM_SECURITY,
        },
        dynamic_dids=_live(ride, "BCM", SIM_BCM_PART_NUMBER, encode_bcm),
        key_for_seed=security.bcm_key,
        needs_security=_writes_need_security,
        writable_dids=set(_BCM_CONFIG) | set(_BCM_SECURITY),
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
            **_SPEEDO_CONFIG,
        },
        dynamic_dids=_live(ride, "SPEEDO", SIM_SPEEDO_CALIBRATION,
                           lambda values, layout: encode_gen(values, "SPEEDO", layout)),
        key_for_seed=security.spdo_key,
        needs_security=lambda request: _speedo_needs_security(request) or _writes_need_security(request),
        writable_dids=set(_SPEEDO_CONFIG) | {0xF190},
    )


def SimScm(ride: RideModel | None = None) -> SimModule:  # noqa: N802
    """Security module (0x7D0, replies on 0x7D8). Identification + live data (default layout)."""
    return SimModule(
        module=module("SCM"),
        dids={0xF1EA: b"SIM-SCM-HW-01", 0xF1EE: b"SIM-SCM-HOMOL"},
        dynamic_dids=_live(ride, "SCM", b"SIM-SCM-HW-01", lambda values, layout: encode_gen(values, "SCM", layout)),
    )


def SimRadio() -> SimModule:  # noqa: N802
    """Radio (0x7F1), a Boom!Box GTS by part number. Writes need security access; the seed and key come from
    DID 0xFDBD (the radio has no algorithm)."""
    return SimModule(
        module=module("RADIO"),
        dids={0xF1EA: SIM_RADIO_PART_NUMBER, 0xF1ED: b"SIM-RAD-CAL-01", 0xFDBD: SIM_RADIO_FDBD,
              0xF1EF: SIM_VIN, **_RADIO_CONFIG},
        key_for_seed=lambda seed: security.radio_key(seed, SIM_RADIO_FDBD)[0],
        seed_source=lambda: SIM_RADIO_FDBD[:2],
        needs_security=_writes_need_security,
        writable_dids=set(_RADIO_CONFIG) | {0xF1EF},
    )


def SimHandControl(name: str) -> SimModule:  # noqa: N802
    """Left / right hand control (0x7E3 / 0x7E5). The F1E8 block holds the cruise / push-to-talk side; both
    start as cruise on the left grip. Writes need security access (key = seed XOR FFFF)."""
    part, block = ((SIM_LHC_PART_NUMBER, bytes(8)) if name == "LHC"
                   else (SIM_RHC_PART_NUMBER, bytes([0, 0, 0, 0, 0, 0x4A, 0, 0])))
    return SimModule(
        module=module(name),
        dids={0xF1EA: part, 0xF1E8: block},
        key_for_seed=security.hc_key,
        needs_security=_writes_need_security,
        writable_dids={0xF1E8},
    )


def default_bike(ride: RideModel | None = None) -> list[SimModule]:
    """A simulated bike: ECM, ABS, BCM, speedometer and security module, all reporting live data from the same
    simulated ride, plus the radio and both hand controls (configuration options only; no EHCU)."""
    ride = ride or RideModel()
    return [SimEcm(ride), SimAbs(ride), SimBcm(ride), SimSpeedo(ride), SimScm(ride), SimRadio(),
            SimHandControl("LHC"), SimHandControl("RHC")]
