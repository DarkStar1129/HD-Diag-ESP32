# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The generated data must match the firmware headers (CI also runs gen_tables.py --check)."""
from hd_diag import tables


def test_modules_match_firmware():
    names = [m.name for m in tables.modules()]
    assert names == ["ECM", "ABS", "BCM", "SCM", "LHC", "RHC", "EHCU", "RADIO", "SPEEDO"]
    ecm = tables.module("ecm")
    assert (ecm.request_id, ecm.response_id) == (0x7E0, 0x7E8)
    assert tables.module(0x7D0).response_id == 0x7D8          # SCM replies on 0x7D8
    for m in tables.modules():
        assert m.response_id == m.request_id + 8


def test_services_and_dids():
    assert tables.service_ids()["READ_DID"] == 0x22
    assert tables.did_ids()["VIN"] == 0xF1EF


def test_dtc_database_size_and_content():
    codes = tables.dtc_descriptions()
    assert len(codes) == 1695                                  # keep in step with hd_dtc_db.h
    assert codes["P0608"] == "VSS Control Module Fail"
    assert all(len(c) == 5 and c[0] in "PCBU" for c in codes)


def test_ecu_info_structure():
    info = tables.ecu_info()
    by_name = {m["name"]: m for m in info["modules"]}
    assert set(by_name) == {"ECM", "ABS", "BCM", "SCM", "SPEEDO", "RADIO", "LHC", "RHC", "EHCU"}
    total_items = sum(len(s["items"]) for m in info["modules"] for s in m["sets"])
    assert total_items == 173                                  # same count as ecu_info_data.h
    ecm = by_name["ECM"]
    assert ecm["request_id"] == 0x7E0 and len(ecm["sets"]) == 4
    assert {"prefix": "41000706", "set": 1} in ecm["rules"]
    item = next(i for i in ecm["sets"][0]["items"] if i["did"] == 0x0101)
    assert (item["kind"], item["scale"], item["offset"]) == ("num", 8.0, 1000.0)
