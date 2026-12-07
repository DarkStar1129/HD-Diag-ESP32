# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""ECM special functions against the simulated bike: speedometer calibration, TPS reset, AFV reset."""
import json

import pytest

from hd_diag import special
from hd_diag.sim.presets import SIM_SPEEDO_CAL
from hd_diag.special import EcmSpecial, SpecialRefused, suggest_speedo_cal


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def ecm_special(client, clock=None):
    s = EcmSpecial(client, clock=clock or FakeClock())
    s.identify()
    return s


def test_profile_choice():
    assert special.ecm_profile_index("") == special._ecm()["default_profile"]
    rule, index = special._ecm()["rules"][0]
    assert special.ecm_profile_index(rule + "XYZ") == index
    assert all(p.first("speedo") for p in special.profiles())


def test_identify_reads_the_calibration(bike_client):
    s = ecm_special(bike_client)
    assert s.ident == "41000706" and "profile" in s.message
    assert s.profile.first("reset").cmd in ("2F05080301", "2F0508038000")


def test_speedo_calibration_round_trip(bike_client, bike):
    ecm = bike["ECM"]
    s = ecm_special(bike_client)
    assert s.read_speedo_cal() == SIM_SPEEDO_CAL
    new = suggest_speedo_cal(SIM_SPEEDO_CAL, speedometer=105, gps=100)
    assert new == round(SIM_SPEEDO_CAL * 100 / 105)
    assert s.write_speedo_cal(new) == new
    assert ecm.dids[0x0100] == new.to_bytes(2, "big") and b"\x27\x01" in ecm.requests_seen
    assert ecm.session == 0x01 and not ecm.unlocked and "set to" in s.message
    assert s.read_speedo_cal() == new


def test_speedo_calibration_range(bike_client, bike):
    s = ecm_special(bike_client)
    with pytest.raises(SpecialRefused, match="out of range"):
        s.write_speedo_cal(9000)
    assert bike["ECM"].session == 0x01
    with pytest.raises(ValueError):
        suggest_speedo_cal(1840, 0, 100)


def test_tps_reset(bike_client, bike):
    ecm = bike["ECM"]
    s = ecm_special(bike_client)
    assert "TPS reset sent" in s.tps_reset()
    assert bytes.fromhex("2F05080301") in ecm.requests_seen and ecm.session == 0x01


def test_afv_reset_is_timed(bike_client, bike):
    ecm = bike["ECM"]
    clock = FakeClock()
    s = ecm_special(bike_client, clock)
    kind = s.profile.first("reset")
    assert "in progress" in s.afv_reset()
    assert s.busy and ecm.session == 0x03 and ecm.unlocked
    with pytest.raises(SpecialRefused, match="still in progress"):
        s.tps_reset()
    clock.t += 3
    assert s.tick() == [] and s.busy                                   # keep-alive only
    assert s._last_tx == clock.t                                       # 3E 80 sent (no reply to wait for)
    clock.t += kind.delay_ms / 1000
    assert s.tick() == [f"{kind.name} finished"]
    assert not s.busy and ecm.session == 0x01


def test_clear_adaptations(bike_client, bike):
    ecm = bike["ECM"]
    s = ecm_special(bike_client)
    assert "Adaptations cleared" in s.clear_adaptations()
    assert not ecm.dtcs and ecm.session == 0x01


def test_refusal_closes_the_session(bike_client, bike):
    ecm = bike["ECM"]
    ecm.writable_dids.discard(0x0100)
    s = ecm_special(bike_client)
    with pytest.raises(SpecialRefused, match="request out of range"):
        s.write_speedo_cal(1900)
    assert ecm.session == 0x01 and not s.session_active


def test_cli(capsys):
    from hd_diag.cli import main
    assert main(["--json", "special", "speedo-cal", "--speedometer", "110", "--gps", "100"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"value": SIM_SPEEDO_CAL, "suggested": round(SIM_SPEEDO_CAL * 100 / 110)}
    assert main(["special", "speedo-cal", "--write", "1900"]) == 0
    assert "Speedometer calibration set to 1900 (ECU reports 1900)" in capsys.readouterr().out
    assert main(["special", "speedo-cal", "--write", "99"]) == 2
    assert "out of range" in capsys.readouterr().err
    assert main(["special", "tps-reset"]) == 0
    assert "TPS reset sent" in capsys.readouterr().out
