# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The OBDLink EX / STN transport against an emulated adapter backed by the simulated bike."""
import pytest

from hd_diag import tables
from hd_diag.ecu_info import read_ecu_info
from hd_diag.scan import scan
from hd_diag.sim import default_bike
from hd_diag.sim.fake_stn import FakeStnSerial
from hd_diag.sim.presets import SIM_VIN
from hd_diag.transport import TransportError
from hd_diag.transport.stn import StnTransport, parse_frames
from hd_diag.uds import NegativeResponse, NoResponse, UdsClient

ECM = tables.module("ECM")


@pytest.fixture(params=["inline", "split"])
def stn(request):
    fake = FakeStnSerial(default_bike(), pending_style=request.param)
    transport = StnTransport(serial_port=fake)
    yield fake, transport, UdsClient(transport, timeout=0.5, pending_timeout=2.0)
    transport.close()


def test_initialisation_and_identification(stn):
    fake, transport, _ = stn
    for cmd in ("ATZ", "ATE0", "ATS0", "ATH1", "ATSP6", "ATCAF1"):
        assert cmd in fake.commands
    assert transport.info.device == "OBDLink EX r1.2"
    assert transport.info.is_stn and transport.info.voltage == "12.6V"


def test_vin_multi_frame_after_response_pending(stn):
    _, _, client = stn
    assert client.read_did(ECM, 0xF1EF) == SIM_VIN       # pending first; final reply inline or via ATMA


def test_dtcs_and_negative_response(stn):
    _, _, client = stn
    assert [d.code for d in client.read_dtcs(ECM)] == ["P0107-00", "U0100-01"]
    with pytest.raises(NegativeResponse):
        client.read_did(ECM, 0x1234)


def test_header_and_filter_set_once_per_module(stn):
    fake, _, client = stn
    client.read_did(ECM, 0xF1EA)
    client.read_did(ECM, 0xF1ED)
    assert fake.commands.count("ATSH7E0") == 1 and fake.commands.count("ATCRA7E8") == 1
    client.read_did(tables.module("SCM"), 0xF1EA)                  # SCM: 7D0 -> 7D8, own Flow Control header
    assert "ATSH7D0" in fake.commands and "ATCRA7D8" in fake.commands and "ATFCSH7D0" in fake.commands


def test_missing_module(stn):
    _, _, client = stn
    with pytest.raises(NoResponse):
        client.read_did(tables.module("EHCU"), 0xF1EA)


def test_scan_and_ecu_info_over_stn(stn):
    _, _, client = stn
    assert [r.module.name for r in scan(client) if r.present] == ["ECM", "ABS", "BCM", "SCM", "LHC", "RHC", "RADIO", "SPEEDO"]
    info = read_ecu_info(client, tables.module("SPEEDO"))
    assert {v.label: v.value for v in info.items}["Odometer(km)"] == "12345.7"


def test_long_requests_are_refused_for_now(stn):
    _, transport, _ = stn
    with pytest.raises(TransportError):
        transport.send(0x7E2, 0x7EA, bytes(12))


def test_parse_frames():
    lines = ["7E81014620F1EF3148", "7E8214431", "7E9037F2278", "NO DATA", "OK"]
    assert parse_frames(lines, 0x7E8) == []                          # incomplete multi-frame: nothing yet
    assert parse_frames(["7E8037F227800000000"], 0x7E8) == [b"\x7F\x22\x78"]
    with pytest.raises(TransportError):
        parse_frames(["CAN ERROR"], 0x7E8)
