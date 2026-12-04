# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""DTC decoding must give the same text as the firmware's formatDtcCode() / lookupHDDtcDescription()."""
import pytest

from hd_diag.dtc import decode_dtc, decode_read_dtc_response, describe_status, lookup_description


@pytest.mark.parametrize("raw, code", [
    ((0x01, 0x07, 0x00), "P0107-00"),
    ((0xC1, 0x41, 0x01), "U0141-01"),
    ((0xA2, 0x06, 0x00), "B2206-00"),
    ((0x50, 0x21, 0x13), "C1021-13"),
])
def test_code_format(raw, code):
    assert decode_dtc(*raw, status=0x08).code == code


def test_status_text_priority():
    assert describe_status(0x09) == "Confirmed Fault (0x09)"     # confirmed wins over test-failed
    assert describe_status(0x04) == "Pending Fault (0x04)"
    assert describe_status(0x01) == "Test Failed (0x01)"
    assert describe_status(0x00) == "(0x00)"


def test_lookup_and_fallbacks():
    assert lookup_description("p0608-00") == "VSS Control Module Fail"
    assert lookup_description("P9999") == "HD Powertrain / Engine Fault"
    assert lookup_description("X1") == "HD Diagnostic Trouble Code"
    assert lookup_description(None) == "HD Diagnostic Trouble Code"


def test_decode_response():
    payload = bytes([0x59, 0x02, 0xFF, 0x01, 0x07, 0x00, 0x08, 0xC1, 0x00, 0x01, 0x09])
    records = decode_read_dtc_response(payload)
    assert [r.code for r in records] == ["P0107-00", "U0100-01"]
    assert records[0].raw_hex == "010700"
    assert decode_read_dtc_response(bytes([0x59, 0x02, 0xFF])) == []
    with pytest.raises(ValueError):
        decode_read_dtc_response(b"\x62\xF1\xEF")
