# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Phase 1 features end to end against the whole simulated bike."""
from hd_diag import tables
from hd_diag.ecu_info import read_ecu_info, read_identification, read_vehicle, read_vin
from hd_diag.scan import scan
from hd_diag.sim.presets import SIM_VIN


def test_scan_finds_the_simulated_modules(bike_client):
    results = scan(bike_client, timeout=0.2)
    present = [r.module.name for r in results if r.present]
    assert present == ["ECM", "ABS", "BCM", "SCM", "LHC", "RHC", "RADIO", "SPEEDO"]   # firmware order; EHCU absent


def test_scan_with_dtcs(bike_client):
    results = {r.module.name: r for r in scan(bike_client, with_dtcs=True, timeout=0.2)}
    assert [d.code for d in results["ECM"].dtcs] == ["P0107-00", "U0100-01"]
    assert [d.code for d in results["ABS"].dtcs] == ["C1021-00"]
    assert results["BCM"].dtcs == []
    assert results["EHCU"].dtcs is None                                  # absent: not read


def test_identification_uses_the_firmwares_did_order(bike_client, bike):
    assert read_identification(bike_client, tables.module("ECM")) == "41000706"    # calibration ID first
    assert read_identification(bike_client, tables.module("BCM")) == "41000674"    # part number first
    assert bike["ECM"].requests_seen[0] == b"\x22\xF1\xED"
    assert bike["BCM"].requests_seen[0] == b"\x22\xF1\xEA"


def test_ecu_info_ecm_selects_set_by_calibration(bike_client):
    info = read_ecu_info(bike_client, tables.module("ECM"))
    assert info.set_name == "8FBB6C"                                     # rule "41000706" -> set 1
    values = {v.label: v for v in info.items}
    assert values["VIN"].value == SIM_VIN.decode()
    assert values["EFI / Ignition Race Tuned"].value == "Not Tuned"
    assert values["EITMS"].value == "Enabled"
    assert values["Module Configuration"].value == "10 00 04 00 00 00 00 00"
    assert values["Installation Date"].value == "2026010100000000"
    assert values["Boot Software Version"].value == "01 02 03 04"        # hex from byte 1, 4 bytes
    assert values["Date ECU Calibrated"].value == "N/A" and values["Date ECU Calibrated"].nrc == 0x31


def test_ecu_info_speedometer_odometer(bike_client):
    info = read_ecu_info(bike_client, tables.module("SPEEDO"))
    values = {v.label: v.value for v in info.items}
    assert values["Odometer(km)"] == "12345.7"                           # 12,345,678 m * 0.001 (1 decimal)


def test_ecu_info_reads_each_did_once(bike_client, bike):
    read_ecu_info(bike_client, tables.module("BCM"))                     # set 1 has many items in DID 0x1001
    assert bike["BCM"].requests_seen.count(b"\x22\x10\x01") == 1


def test_vin_from_module_then_ecm(bike_client, bike):
    assert read_vin(bike_client, tables.module("BCM")) == SIM_VIN.decode()   # BCM has no VIN -> asks the ECM
    vin, vehicle = read_vehicle(bike_client)
    assert vin == SIM_VIN.decode()
    assert (vehicle.model, vehicle.year, vehicle.country) == ("Touring", 2015, "USA")


def test_vin_missing_everywhere(bike_client, bike):
    for name in ("ECM", "SPEEDO"):
        bike[name].dids.pop(0xF1EF, None)
        bike[name].dids.pop(0xF190, None)
    assert read_vin(bike_client, tables.module("SPEEDO")) is None
