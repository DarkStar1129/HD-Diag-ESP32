# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Live data without a compiler: layout rules, decoders, the simulated ride, polling, CSV and the CLI command.
(test_live_parity.py checks the same decoders bit-for-bit against the firmware's C++.)"""
import csv
import io
import json
import time

import pytest

from hd_diag import live, tables
from hd_diag.cli import main
from hd_diag.live_session import CsvRecorder, LiveSession
from hd_diag.sim.ride import CYCLE, RideModel, encode_abs, encode_bcm, encode_ecm, encode_gen


class FakeClock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.mark.parametrize("cal, family, rule", [
    ("41000706", "TC_ETC", "410"), ("32107-11", "M8", "32107"), ("67015-99", "M8", "67"),
    ("329xx", "XL", "329"), ("A-xl-1", "XL", "contains XL"), ("  32109-02", "TC_ETC", "32109"),
    ("12345", "TC_CABLE", "numeric < 300"), ("300", "TC_ETC", "default"), ("", "TC_ETC", "default"),
])
def test_ecm_layout_rules(cal, family, rule):
    assert live.classify_ecm(cal) == (family, rule)


def test_other_layout_rules():
    assert live.classify_abs("41100089-X") == ("D", "41100089")
    assert live.classify_abs("nothing") == ("C", "default")
    assert live.classify_bcm("69992-12A") == ("B", "69992-12A")       # the longest prefix wins over 69992-12
    assert live.classify_bcm("69992-12") == ("A", "69992-12")
    assert live.choose_layout("BCM", "unknown").by_rule is False      # unknown BCM: the reply length decides
    assert live.choose_layout("SPEEDO", "70901105").family == "SPDO-E"
    assert live.choose_layout("EHCU", None).family == "EHCU-C"        # default layout
    assert live.family_id_dids("BCM")[0] == 0xF1EA and live.family_id_dids("ECM") == (0xF1ED, 0xF193)
    with pytest.raises(KeyError):
        live.choose_layout("RADIO", "x")


def test_ecm_decode_round_trip_and_na():
    values = {"engine_speed": 2400, "vehicle_speed": 88, "battery_voltage": 14.1, "engine_temperature": 150,
              "gear_position": 4, "neutral_switch_input": 0, "cruise_mode": 1, "tssm_security_state": 1}
    frame = live.decode_ecm(encode_ecm(values, "M8", 77), "M8")
    assert frame.get("engine_speed").value == 2400 and frame.get("vehicle_speed").text == "88"
    assert frame.get("battery_voltage").text == "14.10" and frame.get("engine_temperature").text == "150.0"
    assert frame.get("neutral_switch_input").text == "In Gear" and frame.get("cruise_mode").text == "N/A"
    assert frame.get("tssm_security_state").text == "N/A"       # M8 reports no TSSM state in DID 0x0200
    assert frame.get("gear_position").value is None            # M8 layout has no gear byte -> N/A
    tc = live.decode_ecm(encode_ecm(values, "TC_ETC", 77), "TC_ETC")
    assert tc.get("gear_position").text == "Gear 4" and tc.get("cruise_mode").text == "on"
    assert tc.get("tssm_security_state").text == "Armed"
    assert live.decode_ecm(bytes(64), "M8") is None              # firmware needs at least 65 bytes


def test_abs_bcm_gen_round_trip():
    a = live.decode_abs(encode_abs({"front_wheel_speed": 42, "rear_wheel_speed": 41, "abs_ecu_module_voltage": 13.6,
                                    "front_brake_switch": 1}, "B", 5), "B")
    assert a.get("front_wheel_speed").value == 42 and a.get("front_brake_switch").text == "On"
    assert a.get("abs_active").text == "No"
    short = live.decode_abs(bytes(2), "C")                       # only the bytes that arrived are decoded
    assert [v.key for v in short.values] == ["front_wheel_speed", "rear_wheel_speed"]

    payload = encode_bcm({"system_voltage": 14.0, "low_beam": 1, "tip_over_state": 0}, "E")
    b = live.decode(live.choose_layout("BCM", "41000674"), payload)
    assert b.layout == "E" and b.get("system_voltage").text == "14.00" and b.get("low_beam").text == "on"
    assert b.get("tip_over_state").text == "Upright"
    unknown = live.choose_layout("BCM", "SIM-UNKNOWN")
    assert live.decode(unknown, bytes(30)).layout == "B" and live.decode(unknown, bytes(48)).layout == "E"

    s = live.decode_gen("SPEEDO", encode_gen({"odometer_km": 1234.5, "left_turn_telltale": 1}, "SPEEDO", "SPDO-E"),
                        "SPDO-E")
    assert s.get("odometer_km").text == "1234.500" and s.get("odometer_km").unit == "km"
    assert s.get("left_turn_telltale").text == "on"


def test_display_units():
    speed = live.LiveValue("vehicle_speed", "Vehicle Speed", "km/h", 100.0, "100", decimals=0)
    assert live.to_display_units(speed, False) == (100.0, "km/h", "100")
    value, unit, text = live.to_display_units(speed, True)
    assert unit == "mph" and text == "62" and abs(value - 62.137) < 0.001
    temp = live.LiveValue("engine_temperature", "Engine Temperature", "°C", 100.0, "100.0", decimals=1)
    assert live.to_display_units(temp, True)[1:] == ("°F", "212.0")
    flag = live.LiveValue("cruise_set", "Cruise Set", "", 1.0, "on", discrete=True)
    assert live.to_display_units(flag, True) == (1.0, "", "on")


def test_ride_model_goes_through_a_ride():
    clock = FakeClock()
    ride = RideModel(clock=clock)
    seen = []
    for t in range(0, int(CYCLE), 2):
        clock.t = t
        v = ride.values()
        seen.append((v["vehicle_speed"], v["gear_position"], v["engine_speed"]))
        assert 0 <= v["vehicle_speed"] <= 105 and 800 < v["engine_speed"] < 5000
    assert seen[0][1] == 0 and max(g for _, g, _ in seen) == 6     # idle in neutral, then up to 6th gear
    assert ride.odometer_km > 12_345.678 + 1                       # roughly 1.4 km covered in one loop


def test_session_polls_the_simulated_bike(bike_client, bike):
    modules = [tables.module(n) for n in ("ECM", "ABS", "BCM", "SPEEDO", "SCM")]
    clock = FakeClock()
    session = LiveSession(bike_client, modules, clock=clock)
    layouts = session.identify()
    assert {n: lay.family for n, lay in layouts.items()} == {
        "ECM": "TC_ETC", "ABS": "C", "BCM": "E", "SPEEDO": "SPDO-E", "SCM": "SCM-A"}
    sample = session.poll()
    assert not sample.errors and set(sample.frames) == {"ECM", "ABS", "BCM", "SPEEDO", "SCM"}
    assert 14.0 < sample.frames["ECM"].get("battery_voltage").value < 14.4
    assert sample.frames["SPEEDO"].get("odometer_km").value > 12_345

    clock.t = 3.0                                                 # keep-alive due: 3E 80 to every module
    bike["BCM"].present = False
    sample = session.poll()
    assert sample.errors == {"BCM": "no answer"} and "ECM" in sample.frames
    # 3E 80 is sent fire-and-forget (no reply), so the sim's RX thread records it just after poll() returns.
    deadline = time.monotonic() + 2.0
    while bike["ECM"].requests_seen[-1] != b"\x3E\x80" and time.monotonic() < deadline:
        time.sleep(0.005)
    assert bike["ECM"].requests_seen[-1] == b"\x3E\x80"           # keep-alive reached every module


def test_session_rejects_modules_without_live_data(bike_client):
    with pytest.raises(ValueError, match="RADIO"):
        LiveSession(bike_client, [tables.module("RADIO")])


def test_csv_recorder(bike_client):
    session = LiveSession(bike_client, [tables.module("ECM"), tables.module("ABS")])
    out = io.StringIO()
    rec = CsvRecorder(out, imperial=True, keys=["vehicle_speed", "gear_position", "front_wheel_speed"])
    for _ in range(3):
        rec.write(session.poll())
    rows = list(csv.reader(io.StringIO(out.getvalue())))
    assert rows[0] == ["time", "elapsed_s", "ECM vehicle_speed [mph]", "ECM gear_position", "ABS front_wheel_speed [mph]"]
    assert len(rows) == 4 and rows[1][3] == "0" and rows[1][1] == "0.000"


def test_cli_live(capsys, tmp_path):
    out_csv = tmp_path / "live.csv"
    assert main(["live", "ECM", "SPEEDO", "--count", "2", "--interval", "0", "--csv", str(out_csv),
                 "--keys", "engine_speed,odometer_km", "--no-redraw"]) == 0
    captured = capsys.readouterr()
    assert "Engine Speed" in captured.out and "Odometer" in captured.out
    assert "ECM layout TC_ETC (rule '410' from 41000706)" in captured.err
    assert out_csv.read_text().splitlines()[0] == "time,elapsed_s,ECM engine_speed [RPM],SPEEDO odometer_km [km]"

    assert main(["--json", "live", "ABS", "--count", "1"]) == 0
    reading = json.loads(capsys.readouterr().out)
    assert reading["modules"]["ABS"]["abs_ecu_module_voltage"] > 13
    with pytest.raises(SystemExit, match="RADIO"):
        main(["live", "RADIO", "--count", "1"])
