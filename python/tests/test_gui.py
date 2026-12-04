# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The desktop GUI, driven headlessly (Qt "offscreen") against the simulated bike. Skipped without PySide6."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QLabel, QMessageBox  # noqa: E402

from hd_diag.gui import create_app  # noqa: E402
from hd_diag.gui.main_window import MainWindow  # noqa: E402


@pytest.fixture
def win(tmp_path):
    app = create_app([])
    window = MainWindow(settings=QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    window.show()
    window.app = app
    yield window
    window.disconnect()
    window.close()


def settle(win, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        win.app.processEvents()
        if not win.busy:
            break
        time.sleep(0.01)
    for _ in range(5):
        win.app.processEvents()
    assert not win.busy, "task did not finish"


def table_text(table):
    return [[table.item(r, c).text() if table.item(r, c) else "" for c in range(table.columnCount())]
            for r in range(table.rowCount())]


def test_starts_disconnected_with_bike_actions_disabled(win):
    assert win.conn is None
    assert win.status_pill.text() == "Not connected"
    assert not win.page_widgets["Modules"].scan_btn.isEnabled()
    assert win.page_widgets["Connection"].connect_btn.isEnabled()


def test_connect_scan_info_and_codes(win, monkeypatch):
    win.connect_adapter("sim")
    settle(win)
    assert win.conn is not None and "Simulated bike" in win.status_pill.text()

    modules = win.page_widgets["Modules"]
    assert modules.scan_btn.isEnabled()
    modules.run_scan()
    settle(win)
    rows = table_text(modules.table)
    assert [r[0] for r in rows if r[3] == "Answers"] == ["ECM", "ABS", "BCM", "SCM", "SPEEDO"]
    assert rows[0][4] == "2: P0107-00, U0100-01"

    win.show_ecu_info("SPEEDO")                     # what a double-click in the module table does
    settle(win)
    info = win.page_widgets["ECU Info"]
    values = {r[0]: r[1] for r in table_text(info.table)}
    assert values["Odometer(km)"] == "12345.7"
    info.read_vin()
    settle(win)
    assert "1HD1KEL10FB600000" in info.vin_value.text() and "Touring" in info.vin_value.text()

    dtc = win.page_widgets["Trouble Codes"]
    dtc.read_codes()
    settle(win)
    codes = [r[1] for r in table_text(dtc.table) if r[1]]
    assert codes == ["P0107-00", "U0100-01", "C1021-00"]

    assert not dtc.clear_btn.isEnabled()            # clearing needs one module, not "all"
    dtc.module.setCurrentIndex(dtc.module.findData("ECM"))
    assert dtc.clear_btn.isEnabled()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Yes)
    dtc.clear_codes()
    settle(win)
    assert table_text(dtc.table)[0][3] == "No trouble codes stored"

    win.disconnect()
    assert win.conn is None and not modules.scan_btn.isEnabled()


def test_clear_cancelled_changes_nothing(win, monkeypatch):
    win.connect_adapter("sim")
    settle(win)
    dtc = win.page_widgets["Trouble Codes"]
    dtc.module.setCurrentIndex(dtc.module.findData("ECM"))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Cancel)
    dtc.clear_codes()
    assert not win.busy                              # nothing was started
    dtc.read_codes()
    settle(win)
    assert len([r for r in table_text(dtc.table) if r[1]]) == 2


def test_connection_error_is_reported(win):
    win.connect_adapter("obdlink", port=None)        # OBDLink needs a port
    settle(win)
    assert win.conn is None
    assert "needs a serial port" in win.log_view.toPlainText()


def test_one_task_at_a_time(win):
    assert win.run_task("slow", lambda: time.sleep(0.3), lambda _r: None)
    assert not win.run_task("second", lambda: None, lambda _r: None)
    settle(win)


def test_offline_lookup_and_placeholders(win):
    dtc = win.page_widgets["Trouble Codes"]
    dtc.lookup_input.setText("p0608")
    dtc.lookup()
    assert "VSS Control Module Fail" in dtc.lookup_result.text()
    for name in ("Live Data", "Output Tests", "Special Functions", "Security & Key Fobs"):
        assert win.page_widgets[name].badge == "PLACEHOLDER"
    security_labels = win.page_widgets["Security & Key Fobs"].findChildren(QLabel)
    assert any("legally own" in lab.text() for lab in security_labels)   # the Phase 5 disclaimer is shown
