# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Output tests against the simulated bike: test-set choice, security access, every interlock, time limits,
the operator deadman, keep-alive and clean release."""
import json

import pytest

from hd_diag.cli import main
from hd_diag.output_session import OutputRefused, OutputSession, SpeedUnknown


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return FakeClock()


def session(client, module, clock):
    s = OutputSession(client, module, clock=clock)
    s.identify()
    return s


def test_test_sets_follow_the_firmware(bike_client, clock):
    assert session(bike_client, "ECM", clock).profile.name == "64B6A0"           # F193 calibration 41000706
    assert session(bike_client, "ABS", clock).profile.index == 5
    assert session(bike_client, "SPEEDO", clock).profile.name == "Standard (CAN)"
    bcm = session(bike_client, "BCM", clock)
    assert bcm.profile is None and "choose a test set manually" in bcm.message  # 41000674: not in the BCM rules
    assert bcm.set_profile(0).name == "Lamps + Fuel pump & Alarm"
    assert bcm.set_profile(None) is None


def test_ecm_secure_output_unlocks_and_releases(bike_client, bike, ride, clock):
    ecm = bike["ECM"]
    s = session(bike_client, "ECM", clock)
    with pytest.raises(OutputRefused, match="engine running"):                  # riding: engine-off test refused
        s.start("chassis_fan")
    ride.mode = "engine_off"
    assert s.start("chassis_fan") == "Chassis Fan ON"
    assert ecm.unlocked and ecm.io_active[0x0509] == bytes.fromhex("2F0509030202")   # NRC 0x33 -> seed/key -> retry
    assert b"\x27\x01" in ecm.requests_seen
    s.stop("chassis_fan")
    assert not ecm.energized and "chassis_fan" not in s.running
    s.close()
    assert ecm.session == 0x01 and not ecm.unlocked


def test_ecm_stepped_test_needs_the_engine(bike_client, bike, ride, clock):
    ecm = bike["ECM"]
    ride.mode = "engine_off"
    s = session(bike_client, "ECM", clock)
    with pytest.raises(OutputRefused, match="needs the engine running"):
        s.start("idle_speed_control")
    ride.mode = "idle"
    assert s.start("idle_speed_control") == "Idle speed control set to 800"      # "activate": the base value
    assert s.start("idle_speed_control", step=1) == "Idle speed control set to 1100"
    assert ecm.io_active[0x0504] == bytes.fromhex("2F050403028A") and not ecm.unlocked   # not a secure test
    s.close("done")
    assert not ecm.energized and ecm.session == 0x01 and s.message.startswith("Outputs closed (done)")


def test_low_battery_blocks_ecm_tests(bike_client, ride, clock):
    ride.mode, ride.battery_offset = "engine_off", -1.5                     # 11.1 V
    with pytest.raises(OutputRefused, match="Battery voltage too low"):
        session(bike_client, "ECM", clock).start("fan_a")


def test_pulse_and_time_limits(bike_client, bike, ride, clock):
    ecm = bike["ECM"]
    ride.mode = "engine_off"
    s = session(bike_client, "ECM", clock)
    s.start("throttle_actuator_sweep")
    with pytest.raises(OutputRefused, match="already running"):
        s.start("throttle_actuator_sweep")
    s.start("fan_b")
    clock.t += 7.9
    s.heartbeat()
    assert s.tick() == [] and 0x0507 in ecm.io_active
    clock.t += 0.1
    assert s.tick() == ["Throttle Actuator Sweep finished - control returned to ECM"]
    assert 0x0507 not in ecm.io_active and "fan_b" in s.running
    for _ in range(52):                                                     # fan_b: 60 s limit
        clock.t += 1
        s.heartbeat()
        events = s.tick()
    assert events == ["Fan B switched off automatically after 60 s"] and not ecm.energized


def test_deadman_releases_everything(bike_client, bike, ride, clock):
    ride.mode = "engine_off"
    s = session(bike_client, "ECM", clock)
    s.start("fan_a")
    clock.t += 3.9
    s.tick()                                                                # keep-alive only
    clock.t += 0.1
    assert any("Lost contact with the operator" in e for e in s.tick())
    assert not s.running and not bike["ECM"].energized


def test_keep_alive(bike_client, bike, ride, clock):
    ride.mode = "engine_off"
    s = session(bike_client, "ECM", clock)
    s.start("fan_a")
    bike["ECM"].requests_seen.clear()
    clock.t += 2.0
    s.heartbeat()
    s.tick()
    assert bike["ECM"].requests_seen[0] == b"\x3E\x80"                      # then the 1.5 s engine check


def test_engine_start_stops_engine_off_tests(bike_client, bike, ride, clock):
    ride.mode = "engine_off"
    s = session(bike_client, "ECM", clock)
    s.start("fan_a")
    ride.mode = "idle"
    clock.t += 1.5
    s.heartbeat()
    assert s.tick() == ["Engine started - engine-off tests stopped, control returned to ECM"]
    assert not bike["ECM"].energized


def test_abs_wheel_speed_interlock(bike_client, bike, ride, clock, monkeypatch):
    abs_ = bike["ABS"]
    ride.mode = "engine_off"
    s = session(bike_client, "ABS", clock)
    with monkeypatch.context() as m:                                        # bike pushed along, engine off
        m.setattr(s, "read_speed", lambda: 4.0)
        with pytest.raises(OutputRefused, match=r"vehicle is moving \(4.0 km/h\)"):
            s.start("pump_motor_voltage")
    assert s.read_speed() == 0.0
    s.start("front_apply_solenoid_646620")
    assert 0xFB06 in abs_.io_active
    ride.mode = "ride"                                                      # the wheels start turning
    ride.clock = lambda: ride.start + 30
    clock.t += 1.5
    s.heartbeat()
    assert any("Wheel movement detected" in e for e in s.tick())
    assert not abs_.energized


def test_engine_rule_needs_the_ecm(bike_client, bike, ride, clock):
    ride.mode = "engine_off"
    s = session(bike_client, "ABS", clock)
    bike["ECM"].present = False
    with pytest.raises(OutputRefused, match="Cannot read engine speed"):   # engine-off test: the ECM must answer
        s.start("pump_motor_voltage")
    assert not bike["ABS"].energized


def test_abs_unknown_speed(bike_client, bike, ride, clock, monkeypatch):
    ride.mode = "engine_off"
    s = session(bike_client, "ABS", clock)
    monkeypatch.setattr(s, "read_speed", lambda: None)                     # neither ABS nor ECM reports speed
    with pytest.raises(SpeedUnknown):
        s.start("pump_motor_voltage")
    assert s.start("pump_motor_voltage", allow_unknown_speed=True).startswith("Pump Motor Voltage running")
    s.close()
    assert not bike["ABS"].energized


def test_speedometer_tachometer_unlocks_with_its_own_algorithm(bike_client, bike, clock):
    spd = bike["SPEEDO"]
    s = session(bike_client, "SPEEDO", clock)
    s.start("speedometer", step=2)                                          # works without security access
    assert not spd.unlocked
    s.start("tachometer", step=3)
    assert spd.unlocked and len(spd.io_active[0x0500]) == 9
    s.close()
    assert not spd.energized and spd.session == 0x01


def test_module_session_timeout_returns_control(bike_client, bike, ride, clock):
    """If the laptop vanishes, the module's own S3 timeout gives control back."""
    ride.mode = "engine_off"
    ecm = bike["ECM"]
    s = session(bike_client, "ECM", clock)
    s.start("fan_a")
    t = [0.0]
    ecm.clock = lambda: t[0]
    ecm._last_request = 0.0
    t[0] = 5.1
    ecm.check_timeout()
    assert not ecm.energized and ecm.session == 0x01


def test_close_without_activity_sends_nothing(bike_client, bike, clock):
    s = session(bike_client, "SPEEDO", clock)
    bike["SPEEDO"].requests_seen.clear()
    s.close()
    assert bike["SPEEDO"].requests_seen == []
    with pytest.raises(OutputRefused, match="Unknown output"):
        s.start("nope")


def test_cli_outputs_and_output(capsys):
    assert main(["outputs", "ECM"]) == 0
    out = capsys.readouterr().out
    assert "test set 64B6A0" in out and "idle_speed_control" in out and "[1]1100" in out
    assert main(["outputs", "BCM"]) == 1                                    # no automatic set: list them
    assert "--set 0  Lamps + Fuel pump & Alarm" in capsys.readouterr().out
    assert main(["--json", "outputs", "BCM", "--set", "2"]) == 0
    assert json.loads(capsys.readouterr().out)["test_set"] == "Lamps + Coolant Pump"

    assert main(["output", "ECM", "fan_a", "--seconds", "0.2"]) == 2        # riding: engine-off test refused
    assert "engine running" in capsys.readouterr().err
    assert main(["--sim-mode", "engine_off", "output", "ECM", "fan_a", "--seconds", "0.2"]) == 0
    assert capsys.readouterr().out.splitlines() == ["Fan A ON", "Fan A stopped - control returned to ECM"]
    assert main(["--sim-mode", "idle", "output", "ECM", "idle_speed_control", "--step", "1", "--seconds", "0.1"]) == 0
    assert "set to 1100" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="RADIO has no output tests"):
        main(["outputs", "RADIO"])
    with pytest.raises(SystemExit, match="Unknown output"):
        main(["output", "ECM", "nope"])
