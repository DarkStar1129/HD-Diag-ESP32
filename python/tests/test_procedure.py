# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Guided ABS procedures against the simulated bike: the whole front bleed with the brake-pressure gates and the
pump-pulse watch, the wheel-speed safety stop, the unknown-speed question, and ABS complete installation."""
import pytest

from hd_diag import procedure
from hd_diag.procedure import PressureGate, Procedure, PumpWatch


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def wait_gate(proc, gate_name):
    gate = PressureGate(gate_name)
    for _ in range(10):
        if gate.update(proc.live().mc_kpa):
            return gate
    raise AssertionError(f"{gate_name} gate never passed (last {proc.live()})")


def test_offered_procedures():
    assert [p.id for p in procedure.procedures()] == ["abs_bleed_front", "abs_bleed_rear", "abs_complete"]
    with pytest.raises(KeyError):
        procedure.find("fob_assign_1")                    # security functions come later


def test_front_bleed_end_to_end(bike_client, bike, ride):
    abs_ = bike["ABS"]
    clock = FakeClock()
    abs_.clock = ride.clock = clock
    ride.mode = "engine_off"
    proc = Procedure(bike_client, "abs_bleed_front")
    p = proc.start()
    assert p.gate == "press" and "Apply and hold the front brake lever" in p.text
    assert abs_.session == 0x03 and not abs_.unlocked     # seed read only (informational)
    assert PressureGate("press").update(proc.live().mc_kpa) is False

    ride.front_brake = 1.0
    wait_gate(proc, "press")
    p = proc.answer(True)                                  # valve cycling, then "release"
    assert p.gate == "release"
    assert bytes.fromhex("2FFB06808014") in abs_.requests_seen
    assert any("SENT 7E2 2F 2F30060030 -> service not supported" in line for line in proc.log)   # logged, carries on
    ride.front_brake = 0.0
    wait_gate(proc, "release")
    p = proc.answer(True)
    assert p.question and "collapse" in p.text
    p = proc.answer(True)
    assert p.kind == "info" and "pump the front brake lever" in p.text
    p = proc.answer(True)                                  # unlock (ABS key), pump run
    assert p.gate == "pumpwait" and abs_.unlocked and 0xFB02 in abs_.io_active
    assert proc.pump_reply.startswith("OK")

    ride.brake_pumping = True
    watch = PumpWatch(clock)
    while not watch.complete:
        assert not watch.timed_out
        clock.t += 0.5
        live = proc.live()
        watch.update(live.mc_kpa, live.pump)
    assert watch.pulses == 3 and watch.seen_on and 17 < watch.elapsed < 20
    assert watch.pumping and watch.pump_text() == "idle - 3 of 3 pulses"
    ride.brake_pumping = False

    p = proc.answer(True)
    assert p.question and "pulsations" in p.text and 0xFB06 not in abs_.io_active
    p = proc.answer(True)
    p = proc.answer(True)
    assert p.gate == "press" and "firmness" in p.text
    ride.front_brake = 0.8
    wait_gate(proc, "press")
    p = proc.answer(True)
    assert p.question and "firm" in p.text
    p = proc.answer(True)
    assert "reservoir" in p.text
    p = proc.answer(True)
    assert p.kind == "done" and p.finished and "complete" in p.text
    assert abs_.session == 0x01 and not abs_.energized and not proc.active


def test_wheels_turning_stops_before_any_actuation(bike_client, bike, ride):
    ride.clock = lambda: ride.start + 30                   # mid-ride: wheels turning
    proc = Procedure(bike_client, "abs_bleed_front")
    p = proc.start()
    assert p.kind == "abort" and "SAFETY STOP: wheels turning" in p.text
    assert not any(r.startswith(b"\x2F") for r in bike["ABS"].requests_seen)
    assert bike["ABS"].session == 0x01


def test_unknown_speed_asks_once(bike_client, bike, ride):
    ride.mode = "engine_off"
    abs_ = bike["ABS"]
    live_data = abs_.dynamic_dids.pop(0x0200)              # the ABS stops reporting live data
    proc = Procedure(bike_client, "abs_bleed_front")
    p = proc.start()
    assert p.question and p.text == procedure.SPEED_UNKNOWN_TEXT
    p = proc.answer(False)
    assert p.kind == "abort" and "operator declined" in p.text and abs_.session == 0x01

    proc = Procedure(bike_client, "abs_bleed_front")
    p = proc.start()
    p = proc.answer(True)                                  # bike is stationary: carry on, not asked again
    assert p.gate == "press" and bytes.fromhex("2FFB06000001") in abs_.requests_seen
    abs_.dynamic_dids[0x0200] = live_data
    p = proc.abort("operator stop")
    assert p.kind == "abort" and abs_.session == 0x01


def test_cancel_at_a_prompt_returns_the_module(bike_client, bike, ride):
    ride.mode = "engine_off"
    proc = Procedure(bike_client, "abs_bleed_rear")
    assert proc.start().gate == "press"
    p = proc.answer(False)
    assert p.kind == "abort" and "operator stop" in p.text and bike["ABS"].session == 0x01


def test_abs_complete_installation(bike_client, bike):
    abs_ = bike["ABS"]
    proc = Procedure(bike_client, "abs_complete")
    p = proc.start()
    assert p.kind == "info" and "C1158" in p.text
    p = proc.answer(True)
    assert p.kind == "done" and abs_.dids[0x0151] == b"\x00" and abs_.session == 0x01
    assert any("2E 2E015100 -> OK" in line for line in proc.log)


def test_gates():
    gate = PressureGate("release")
    assert [gate.update(k) for k in (500, 500, 1500, 500, 500, 500, 500)] == [False] * 6 + [True]
    assert gate.progress == 1.0 and "released" in gate.hint(500)
    assert "needs over 2000 kPa" in PressureGate("press").hint(100)
    clock = FakeClock()
    watch = PumpWatch(clock)
    watch.update(None, True)
    clock.t += 4
    watch.update(None, False)
    assert watch.pulses == 1 and not watch.complete
    clock.t += 26
    assert watch.complete                                  # pump idle > 25 s after it was seen running
    clock.t += 200
    assert watch.timed_out


def test_cli(monkeypatch, capsys):
    from hd_diag import cli
    from hd_diag.sim import presets
    assert cli.main(["procedure"]) == 0
    assert "abs_bleed_rear" in capsys.readouterr().out
    monkeypatch.setattr(cli, "GATE_POLL_S", 0.02)
    monkeypatch.setattr(presets, "ABS_PUMP_PULSES", ((0.0, 0.2), (0.3, 0.5), (0.6, 0.8)))
    answers = iter(["", "y", "", "", "y", "", "y", ""])     # Enter / yes through the whole rear bleed
    monkeypatch.setattr("builtins.input", lambda _text="": next(answers))
    assert cli.main(["--sim-mode", "engine_off", "procedure", "abs_bleed_rear"]) == 0
    captured = capsys.readouterr()
    assert "Rear bleed complete" in captured.out and "Pump cycle complete." in captured.out
    assert "ABS bleed - Rear circuit complete" in captured.out
    assert "[simulated bike] applying the brake" in captured.err

    monkeypatch.setattr("builtins.input", lambda _text="": "q")
    assert cli.main(["procedure", "abs_complete"]) == 2
    assert "stopped (operator stop)" in capsys.readouterr().out
