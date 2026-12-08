# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The command-line tool against the simulated bike (--adapter sim)."""
import json

import pytest

from hd_diag.cli import main


def run(capsys, *argv):
    code = main(list(argv))
    return code, capsys.readouterr().out


def test_scan_with_dtcs(capsys):
    code, out = run(capsys, "--adapter", "sim", "scan", "--dtc")
    assert code == 0
    assert "Found 8 of 9 known modules" in out
    assert "P0107-00" in out and "C1021-00" in out


def test_info_and_vin(capsys):
    code, out = run(capsys, "info", "ecm")
    assert code == 0 and "identified by: 41000706" in out and "EITMS" in out
    code, out = run(capsys, "vin")
    assert code == 0 and "1HD1KEL10FB600000" in out and "Touring, model year 2015" in out


def test_json_output(capsys):
    code, out = run(capsys, "--json", "dtc", "read", "ECM")
    assert code == 0
    data = json.loads(out)
    assert [d["code"] for d in data["ECM"]] == ["P0107-00", "U0100-01"]


def test_dtc_clear_asks_first(capsys, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    code, out = run(capsys, "dtc", "clear", "ECM")
    assert code == 1 and "Cancelled" in out


def test_dtc_clear_with_yes(capsys):
    code, out = run(capsys, "dtc", "clear", "ECM", "--yes")
    assert code == 0 and "Cleared. 0 code(s)" in out


def test_dtc_lookup_needs_no_adapter(capsys):
    code, out = run(capsys, "dtc", "lookup", "p0608")
    assert code == 0 and "VSS Control Module Fail" in out


def test_helpful_errors(capsys):
    with pytest.raises(SystemExit, match="unknown module"):
        main(["info", "XYZ"])
    with pytest.raises(SystemExit, match="needs a serial port"):
        main(["--adapter", "obdlink", "scan"])
