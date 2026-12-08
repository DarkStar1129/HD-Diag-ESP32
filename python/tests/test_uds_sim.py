# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""End to end: UdsClient -> PyCanTransport -> virtual CAN bus (real ISO-TP framing) -> simulated ECM."""
import pytest

from hd_diag import tables
from hd_diag.sim.presets import SIM_ECM_PART_NUMBER, SIM_VIN
from hd_diag.uds import NegativeResponse, NoResponse, SESSION_EXTENDED

ECM = tables.module("ECM")


def test_session_and_tester_present(client, sim_ecm):
    reply = client.session(ECM, SESSION_EXTENDED)
    assert reply[:2] == b"\x50\x03" and sim_ecm.session == 0x03
    client.tester_present(ECM)                                  # 3E 80: no reply expected, must not raise
    client.tester_present(ECM, suppress_response=False)        # 3E 00: answered with 7E 00


def test_read_did_multi_frame_after_response_pending(client):
    # 17-byte VIN -> 20-byte reply -> ISO-TP First Frame + Consecutive Frames; the sim says "pending" first.
    assert client.read_did(ECM, 0xF1EF) == SIM_VIN
    assert client.read_did(ECM, 0xF1F5) == b"\x00\x2A"          # 5-byte reply -> single frame
    assert client.read_did(ECM, 0xF1EA) == SIM_ECM_PART_NUMBER


def test_unknown_did_is_a_negative_response(client):
    with pytest.raises(NegativeResponse) as err:
        client.read_did(ECM, 0x1234)
    assert err.value.nrc == 0x31


def test_unsupported_service(client):
    with pytest.raises(NegativeResponse) as err:
        client.request(ECM, b"\x85\x02")                    # ControlDTCSetting: not simulated
    assert err.value.nrc == 0x11
    with pytest.raises(NegativeResponse) as err:              # output control outside the extended session
        client.request(ECM, b"\x2F\x05\x01\x03\x20\x20")
    assert err.value.nrc == 0x7F


def test_read_and_clear_dtcs(client, sim_ecm):
    dtcs = client.read_dtcs(ECM)                               # mask 0x09 filters out the pending-only B2206
    assert [d.code for d in dtcs] == ["P0107-00", "U0100-01"]
    assert dtcs[0].description == tables.dtc_descriptions()["P0107"]
    assert len(client.read_dtcs(ECM, 0xFF)) == 3
    client.clear_dtcs(ECM)
    assert client.read_dtcs(ECM, 0xFF) == []
    assert sim_ecm.requests_seen[-2] == b"\x14\xFF\xFF\xFF"     # same request bytes as the firmware


def test_missing_module_times_out(client):
    with pytest.raises(NoResponse):
        client.read_did(tables.module("ABS"), 0xF1EF)          # nothing simulates the ABS


def test_module_that_stops_answering(client, sim_ecm):
    sim_ecm.present = False
    with pytest.raises(NoResponse):
        client.session(ECM, SESSION_EXTENDED)
