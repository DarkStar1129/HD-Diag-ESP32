# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Configuration options against the simulated bike: BCM (one byte per option), speedometer (option bits inside a
block, a linked second field), radio (option set by part number, key from DID 0xFDBD), hand controls (two modules,
two selector schemes), and the ECM's idle speed and configuration bits."""
import pytest

from hd_diag import config
from hd_diag.config import ConfigRefused, HandControls, ModuleConfig
from hd_diag.sim.presets import SIM_RADIO_FDBD
from hd_diag.special import EcmSpecial, SpecialRefused, idle_from_byte, profiles, snap_idle


def opened(client, name):
    cfg = ModuleConfig(client, name)
    cfg.identify()
    return cfg


def test_profiles():
    assert [p.name for p in config.profiles("RADIO")] == ["Boom!Box (classic)", "Boom!Box GTS"]
    assert config.profile_index("RADIO", "76000780XYZ") == 1
    assert config.profile_index("RADIO", "76000075C") == 0 and config.profile_index("RADIO", None) == 0
    bcm = [f.key for f in config.profiles("BCM")[0].functions]
    assert "auto_arm" not in bcm and "remote_immobilization" in bcm and len(bcm) == 19


def test_bcm_option_round_trip(bike_client, bike):
    bcm = bike["BCM"]
    cfg = opened(bike_client, "BCM")
    state = cfg.read("sidecar")
    assert (state.option, state.text, state.changed) == (0, "Not Installed", False)
    assert bcm.session == 0x01                                   # every operation ends in the default session
    state = cfg.set("sidecar", 1)
    assert state.text == "Installed" and state.changed and bcm.dids[0x0131] == b"\x01"
    assert bytes.fromhex("2E013101") in bcm.requests_seen and b"\x27\x01" in bcm.requests_seen   # NRC 33 -> unlock
    assert bcm.session == 0x01 and not bcm.unlocked
    assert cfg.set("sidecar", 1).text == "Installed" and "nothing written" in cfg.message
    assert "restored" in cfg.restore("sidecar") and bcm.dids[0x0131] == b"\x00"


def test_bcm_unmatched_value_shows_the_first_option(bike_client, bike):
    bike["BCM"].dids[0x0133] = b"\x07"
    cfg = opened(bike_client, "BCM")
    assert cfg.read("run_lighting_accessory").option == 0


def test_warning_needs_confirmation(bike_client, bike):
    cfg = opened(bike_client, "BCM")
    with pytest.raises(ConfigRefused, match="Confirmation required"):
        cfg.set("remote_immobilization", 1)
    assert bike["BCM"].dids[0x013A] == b"\x00"
    cfg.set("remote_immobilization", 0, confirmed=True)


def test_speedo_block_and_linked_field(bike_client, bike):
    speedo = bike["SPEEDO"]
    cfg = opened(bike_client, "SPEEDO")
    assert cfg.profile.name == "SPDO"
    assert cfg.read("odometer_unit").text == "mile"
    cfg.set("odometer_unit", 1)
    assert speedo.dids[0x0158][5] == 0x01 and len(speedo.dids[0x0158]) == 14        # whole block written back
    assert cfg.read("abs_telltale").text == "On"
    cfg.set("abs_telltale", 0)
    assert speedo.dids[0x0157][2] == 0x00 and speedo.dids[0x0158][0] == 0x00        # linked field follows
    cfg.restore("abs_telltale")
    assert speedo.dids[0x0157][2] == 0x02 and speedo.dids[0x0158][0] == 0x01
    assert speedo.dids[0x0158][5] == 0x01                                            # other options untouched
    assert speedo.session == 0x01


def test_verification_failure_writes_the_old_value_back(bike_client, bike):
    speedo = bike["SPEEDO"]
    original = speedo._write_did

    def stubborn(req):                         # the module acknowledges but keeps the bit cleared
        reply = original(req)
        if req[1:3] == b"\x01\x65":
            speedo.dids[0x0165] = bytes((speedo.dids[0x0165][0] & 0xFE,)) + speedo.dids[0x0165][1:]
        return reply
    speedo._write_did = stubborn
    speedo.dids[0x0165] = b"\x00\x00"
    cfg = opened(bike_client, "SPEEDO")
    with pytest.raises(ConfigRefused, match="verification failed - previous value written back"):
        cfg.set("tpms_option", 1)
    assert speedo.dids[0x0165] == b"\x00\x00" and speedo.session == 0x01


def test_radio_gts_unlocks_with_fdbd(bike_client, bike):
    radio = bike["RADIO"]
    cfg = opened(bike_client, "RADIO")
    assert cfg.profile.name == "Boom!Box GTS" and cfg.ident == "76000780"
    assert cfg.read("navigation").text == "Enabled"
    cfg.set("navigation", 1)
    assert radio.dids[0xF1E8][1] & 0x08 == 0
    seen = radio.requests_seen
    assert seen.index(b"\x22\xFD\xBD") < seen.index(b"\x27\x01")                     # unlocked up front
    assert b"\x27\x02" + SIM_RADIO_FDBD[2:4] in seen
    assert cfg.read("carplay_mic").text == "Wired"


def test_radio_key_mismatch_is_explained(bike_client, bike):
    bike["RADIO"].dids[0xFDBD] = bytes.fromhex("11119E21")
    cfg = opened(bike_client, "RADIO")
    with pytest.raises(ConfigRefused, match="seed 5A3C from 27 01 does not match DID 0xFDBD bytes 1-2 \\(1111\\)"):
        cfg.set("navigation", 1)
    assert bike["RADIO"].session == 0x01


def test_short_block_is_reported(bike_client, bike):
    bike["SPEEDO"].dids[0x0158] = b"\x00\x00"
    cfg = opened(bike_client, "SPEEDO")
    with pytest.raises(ConfigRefused, match="lives in byte 6 - not supported by this unit"):
        cfg.read("odometer_unit")
    with pytest.raises(ConfigRefused, match="read the value first"):
        cfg.restore("odometer_unit")


def test_hand_controls(bike_client, bike):
    lhc, rhc = bike["LHC"], bike["RHC"]
    hc = HandControls(bike_client)
    state = hc.read()
    assert state.option == 0 and state.selector == 0 and state.rhc_block[5] == 0x4A
    assert "set" not in hc.message and lhc.session == rhc.session == 0x01
    assert "both hand controls" in hc.set(1)
    assert lhc.dids[0xF1E8][0] == 0x01 and rhc.dids[0xF1E8][5] == 0x49              # each its own scheme
    assert b"\x27\x01" in lhc.requests_seen and b"\x27\x01" in rhc.requests_seen
    assert hc.read().changed
    hc.restore()
    assert lhc.dids[0xF1E8][0] == 0x00 and rhc.dids[0xF1E8][5] == 0x4A
    assert lhc.session == rhc.session == 0x01


def test_hand_controls_report_each_failure(bike_client, bike):
    bike["RHC"].writable_dids.clear()
    hc = HandControls(bike_client)
    with pytest.raises(ConfigRefused, match="RHC: write refused"):
        hc.set(1)
    assert bike["LHC"].dids[0xF1E8][0] == 0x01                                        # LHC was still written


# ---- ECM idle speed and configuration bits ----------------------------------------------------------------------
def ecm(client):
    s = EcmSpecial(client)
    s.identify()
    return s


def test_idle_conversions():
    assert idle_from_byte(0x06) == 1048 and idle_from_byte(0xCD) == 592 and idle_from_byte(0x82) == 2040
    idle = next(k for p in profiles() for k in p.kinds if k.type == "idle")
    assert snap_idle(1003, idle) == 1000 and snap_idle(1005, idle) == 1008 and snap_idle(2000, idle) == 2000


def test_idle_speed_needs_the_engine_running(bike_client, bike, ride):
    s = ecm(bike_client)
    with pytest.raises(SpecialRefused, match="Not available"):           # the simulated calibration has none
        s.read_idle()
    s.set_profile(0)                                                     # chosen by hand
    assert s.read_idle() == 1048
    ride.mode = "engine_off"
    with pytest.raises(SpecialRefused, match="only with engine running"):
        s.write_idle(1100)
    ride.mode = "idle"
    assert s.write_idle(1101) == 1104
    assert bike["ECM"].dids[0x0101] == bytes([(1104 - 1000) // 8]) and bike["ECM"].session == 0x01
    with pytest.raises(SpecialRefused, match="out of range"):
        s.write_idle(3000)


def test_cfgbit_backup_verify_restore(bike_client, bike):
    ecm_mod = bike["ECM"]
    s = ecm(bike_client)
    keys = [k.key for k in s.cfg_kinds()]
    assert keys and len(keys) == len(set(keys))
    kind = s.cfg_kinds()[0]
    before = ecm_mod.dids[0xF1E8]
    state = s.read_cfgbit(kind.key)
    assert not state.changed and state.block == before
    msg = s.write_cfgbit(kind.key, not state.enabled)
    assert "verified (cycle ignition to apply)" in msg and ecm_mod.session == 0x01
    assert s.read_cfgbit(kind.key).changed and s.cfg_backup == before
    assert "already" in s.write_cfgbit(kind.key, not state.enabled)
    assert "restored and verified" in s.restore_cfg() and ecm_mod.dids[0xF1E8] == before
    with pytest.raises(SpecialRefused, match="Not available"):
        s.write_cfgbit("cruise_control_speedo", True)


def test_cli(monkeypatch, capsys):
    import json

    from hd_diag.cli import main
    assert main(["--json", "config", "speedo"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {r["key"]: r["value"] for r in rows}["odometer_unit"] == "mile"
    assert main(["config", "speedo", "odometer_unit", "Km"]) == 0
    assert "Odometer unit set to Km (was mile)" in capsys.readouterr().out
    assert main(["config", "radio", "navigation"]) == 0
    assert "* 0 = Enabled" in capsys.readouterr().out
    monkeypatch.setattr("builtins.input", lambda _text="": "n")
    assert main(["config", "bcm", "remote_immobilization", "installed"]) == 2      # warned: asked, declined
    captured = capsys.readouterr()
    assert "Nothing written" in captured.out and "DO NOT SELECT INSTALLED" in captured.err
    with pytest.raises(SystemExit, match="ambiguous"):
        main(["config", "bcm", "headlamp", "a"])
    assert main(["config", "hc", "right"]) == 0
    assert "written to both hand controls" in capsys.readouterr().out
    assert main(["special", "cfgbit"]) == 0
    assert "side_stand_switch" in capsys.readouterr().out
    assert main(["--sim-mode", "idle", "special", "idle", "--profile", "0", "--write", "1100"]) == 0
    assert "Idle speed set to 1104 rpm" in capsys.readouterr().out
    assert main(["--sim-mode", "engine_off", "special", "idle", "--profile", "0", "--write", "1100"]) == 2
    assert "only with engine running" in capsys.readouterr().err
