# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The `security` command-line sub-commands against the simulated bike, and the disclaimer gate in front of them."""
import json

import pytest

from hd_diag.cli import main


def run(capsys, *argv):
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_disclaimer_is_required(capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _prompt="": "no")   # operator declines at the prompt
    code, out, err = run(capsys, "security", "pin")
    assert code == 2 and "Disclaimer not accepted" in err and "12345" not in out


def test_disclaimer_prompt_accepts(capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _prompt="": "accept")
    code, out, err = run(capsys, "security", "pin")
    assert code == 0 and "Anti-theft PIN: 12345" in out


def test_pin_read_and_json(capsys):
    code, out, _ = run(capsys, "security", "pin", "--accept")
    assert code == 0 and "Anti-theft PIN: 12345" in out
    code, out, _ = run(capsys, "--json", "security", "pin", "--accept")
    assert json.loads(out)["pin"] == "12345"


def test_pin_write(capsys):
    code, out, _ = run(capsys, "security", "pin", "97531", "--accept")
    assert code == 0 and "97531" in out


def test_pin_write_bad_digit(capsys):
    code, out, err = run(capsys, "security", "pin", "12340", "--accept")
    assert code == 2 and "out of range" in err


def test_fob_status_and_assign(capsys):
    code, out, _ = run(capsys, "security", "fob", "--accept")
    assert code == 0 and "Key fob 1: 0102030405060708090A0B0C" in out and "Key fob 2: (empty)" in out
    assert "000000000000" not in out
    code, out, _ = run(capsys, "security", "fob", "1", "AA-BB-CC-DD-EE-FF-00-11-22-33-44-55", "--accept")
    assert code == 0 and "assigned to slot 1" in out and "AABBCCDDEEFF001122334455" in out


def test_auto_arm(capsys):
    code, out, _ = run(capsys, "security", "auto-arm", "--accept")
    assert code == 0 and "Auto-arm: off" in out
    code, out, _ = run(capsys, "security", "auto-arm", "--enable", "--accept")
    assert code == 0 and "enabled" in out


def test_tpms_read(capsys):
    code, out, _ = run(capsys, "security", "tpms", "--accept")
    assert code == 0 and "0x03" in out and "11-22-33-44" in out and "55-66-77-88" in out


def test_tpms_write_asks_then_writes(capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _prompt="": "n")
    code, out, _ = run(capsys, "security", "tpms", "--front", "01020304", "--rear", "05060708", "--accept")
    assert code == 2 and "Nothing written" in out
    code, out, _ = run(capsys, "security", "tpms", "--front", "01-02-03-04", "--rear", "05-06-07-08",
                       "--yes", "--accept")
    assert code == 0 and "written" in out


def test_tpms_write_needs_both(capsys):
    with pytest.raises(SystemExit, match="both --front and --rear"):
        main(["security", "tpms", "--front", "01020304", "--yes", "--accept"])


def test_pair(capsys, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    code, out, _ = run(capsys, "security", "pair", "--accept")
    assert code == 0 and "attempt a normal start" in out


def test_vin_read_and_write(capsys):
    code, out, _ = run(capsys, "security", "vin", "abs", "--accept")
    assert code == 0 and "1HD1KEL10FB600000" in out
    code, out, _ = run(capsys, "security", "vin", "abs", "1HD1KEL10FB600001", "--accept")
    assert code == 0 and "verified" in out and "1HD1KEL10FB600001" in out


def test_vin_unknown_module(capsys):
    with pytest.raises(SystemExit, match="no VIN on"):
        main(["security", "vin", "bcm", "--accept"])
