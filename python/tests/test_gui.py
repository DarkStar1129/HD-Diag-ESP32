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
    assert [r[0] for r in rows if r[3] == "Answers"] == ["ECM", "ABS", "BCM", "SCM", "LHC", "RHC", "RADIO", "SPEEDO"]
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


def test_offline_lookup(win):
    dtc = win.page_widgets["Trouble Codes"]
    dtc.lookup_input.setText("p0608")
    dtc.lookup()
    assert "VSS Control Module Fail" in dtc.lookup_result.text()


def wait_for(win, condition, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not condition():
        win.app.processEvents()
        time.sleep(0.01)
    assert condition(), "condition not reached"


def test_live_data_streams_charts_and_records(win, tmp_path):
    live = win.page_widgets["Live Data"]
    assert not live.start_btn.isEnabled()              # needs a connection
    win.connect_adapter("sim")
    settle(win)
    for name, box in live.module_boxes.items():
        box.setChecked(name in ("ECM", "ABS", "BCM"))
    live.interval.setCurrentIndex(0)                   # 4 per second
    csv_path = tmp_path / "ride.csv"
    live.toggle_recording(str(csv_path))               # starts reading too
    settle(win)
    assert live.running and "Live data" in win.status_pill.text()
    wait_for(win, lambda: live.samples >= 3)

    tiles = {key: value.text() for (_m, key), (_t, value, _u) in live.tiles.items()}
    assert tiles["engine_speed"].isdigit() and 800 < int(tiles["engine_speed"]) < 5000
    assert tiles["battery_voltage"].startswith("14.")
    rows = table_text(live.table)
    assert {r[0] for r in rows} == {"ECM", "ABS", "BCM"}
    assert ["ECM", "Gear Position", "Neutral", ""] in rows          # the simulated ride starts at idle
    assert all(len(strip.points) >= 2 for strip in live.strips.values())
    assert "TC_ETC" in live.status.text() and "ABS layout C" in live.status.text()

    # other bike operations wait while live data runs
    assert not win.page_widgets["Modules"].scan_btn.isEnabled()
    assert not win.run_task("scan", lambda: None, lambda _r: None)

    win.settings.setValue("units", "imperial")
    wait_for(win, lambda: any(r[3] == "°F" for r in table_text(live.table)))
    live.stop()
    assert not live.running and live.recorder is None
    assert win.page_widgets["Modules"].scan_btn.isEnabled()
    lines = csv_path.read_text().splitlines()
    assert lines[0].startswith("time,elapsed_s,ECM battery_voltage [V]") and len(lines) >= 4


def test_live_data_chart_selection_and_disconnect(win):
    live = win.page_widgets["Live Data"]
    win.connect_adapter("sim")
    settle(win)
    live.start()
    settle(win)
    wait_for(win, lambda: live.samples >= 1)
    rows = table_text(live.table)
    row = next(i for i, r in enumerate(rows) if r[1] == "MAP Pressure")
    live._toggle_chart_row(row, 1)
    assert ("ECM", "map_kpa") in live.strips
    live._toggle_chart_row(row, 1)
    assert ("ECM", "map_kpa") not in live.strips
    win.disconnect()                                   # stops the stream before closing the adapter
    assert not live.running and win.conn is None and win.streaming is None


def test_output_tests_page(win, monkeypatch):
    win.connect_adapter("sim")
    settle(win)
    page = win.page_widgets["Output Tests"]
    win.show_page("Output Tests")
    assert page.sim_mode.isVisible()
    page.sim_mode.setCurrentIndex(page.sim_mode.findData("engine_off"))
    assert win.conn.ride.mode == "engine_off"
    page.module.setCurrentIndex(page.module.findData("ECM"))
    page.open()
    settle(win)
    assert page.session is not None and win.streaming == "Output tests  ·  ECM"
    assert list(page.rows)[:3] == ["chassis_fan", "fan_a", "fan_b"]
    ecm = win.conn.sim_modules["ECM"]

    page.rows["fan_a"]["buttons"]["toggle"].click()                        # on at once, no confirmation
    wait_for(win, lambda: "fan_a" in page.session.running)
    wait_for(win, lambda: page.rows["fan_a"]["state"].text().startswith("ON"))
    assert ecm.unlocked and 0x0501 in ecm.io_active
    assert page.rows["fan_a"]["buttons"]["toggle"].text() == "Off"
    assert not win.run_task("other", lambda: None, lambda _r: None)        # the bus is in use
    page.rows["fan_a"]["buttons"]["toggle"].click()
    wait_for(win, lambda: "fan_a" not in page.session.running and not ecm.energized)

    page.rows["idle_speed_control"]["buttons"]["step1"].click()            # needs the engine running: refused
    wait_for(win, lambda: "needs the engine running" in page.status.text())
    page.rows["throttle_actuator_sweep"]["buttons"]["run"].click()
    wait_for(win, lambda: page.rows["throttle_actuator_sweep"]["state"].text().startswith("Running"))
    page.stop_all_btn.click()
    wait_for(win, lambda: not page.session.running and not ecm.energized)

    page.rows["chassis_fan"]["buttons"]["toggle"].click()
    wait_for(win, lambda: 0x0509 in ecm.io_active)
    win.show_page("Live Data")                                              # leaving the page returns control
    wait_for(win, lambda: page.session is None and not ecm.energized and win.streaming is None)
    wait_for(win, lambda: ecm.session == 0x01)
    assert "Outputs closed (left the page)" in win.log_view.toPlainText()

    win.show_page("Output Tests")
    page.module.setCurrentIndex(page.module.findData("ABS"))
    page.open()
    settle(win)
    monkeypatch.setattr(page.session, "read_speed", lambda: None)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    page.rows["pump_motor_voltage"]["buttons"]["run"].click()
    wait_for(win, lambda: "pump_motor_voltage" in page.session.running)
    assert asked and "stationary" in asked[0]
    win.disconnect()                                                        # disconnect returns control first
    assert page.session is None and win.streaming is None


def test_special_functions_page(win, monkeypatch):
    from hd_diag.gui import special_page
    from hd_diag.sim import presets
    from hd_diag.sim.presets import SIM_SPEEDO_CAL
    monkeypatch.setattr(special_page, "LIVE_MS", 20)
    monkeypatch.setattr(presets, "ABS_PUMP_PULSES", ((0.0, 0.3), (0.5, 0.8), (1.0, 1.3)))
    page = win.page_widgets["Special Functions"]
    assert not page.ecm_btn.isEnabled()
    win.connect_adapter("sim")
    settle(win)
    win.show_page("Special Functions")
    page.ecm_btn.click()
    wait_for(win, lambda: page.speedo_value.text() == f"Current value: {SIM_SPEEDO_CAL}" and not win.busy)
    assert "41000706" in page.ecm_status.text() and page.speedo_write_btn.isEnabled()
    page.speedo_shown.setValue(108)
    page.speedo_gps.setValue(100)
    assert page.speedo_new.value() == round(SIM_SPEEDO_CAL * 100 / 108)
    page.speedo_write_btn.click()
    wait_for(win, lambda: "ECU reports" in page.ecm_status.text() and not win.busy)
    ecm = win.conn.sim_modules["ECM"]
    assert ecm.dids[0x0100] == page.speedo_new.value().to_bytes(2, "big") and ecm.session == 0x01
    page.reset_buttons["tps"].click()
    wait_for(win, lambda: "TPS reset sent" in page.ecm_status.text() and not win.busy)

    win.conn.ride.mode = "engine_off"
    abs_ = win.conn.sim_modules["ABS"]
    page.proc_buttons["abs_bleed_front"].click()
    dialog = page.dialog
    assert dialog is not None and win.streaming and dialog.sim_row.isVisibleTo(dialog)
    wait_for(win, lambda: dialog.prompt is not None and dialog.prompt.gate == "press")
    assert list(dialog.button_widgets) == ["cancel"]                    # press steps advance by themselves
    dialog.hold_btn.setChecked(True)
    wait_for(win, lambda: dialog.prompt is not None and dialog.prompt.gate == "release", timeout=20)
    dialog.hold_btn.setChecked(False)
    wait_for(win, lambda: dialog.prompt is not None and dialog.prompt.question and "collapse" in dialog.prompt.text, timeout=20)
    dialog.button_widgets["yes"].click()
    wait_for(win, lambda: dialog.prompt is not None and dialog.prompt.text.startswith("Next"))
    dialog.button_widgets["continue"].click()
    wait_for(win, lambda: dialog.prompt is not None and dialog.prompt.gate == "pumpwait")
    assert not dialog.button_widgets["continue"].isEnabled()
    dialog.pump_btn.setChecked(True)
    wait_for(win, lambda: dialog.button_widgets["continue"].isEnabled() and "Pumping OK" in dialog.telem.text())
    assert "3 of 3" in dialog.telem.text()
    dialog.pump_btn.setChecked(False)
    dialog.button_widgets["continue"].click()
    wait_for(win, lambda: dialog.prompt is not None and dialog.prompt.question and "pulsations" in dialog.prompt.text)
    dialog.reject()                                                     # closing the dialog stops it
    wait_for(win, lambda: page.dialog is None and win.streaming is None)
    assert abs_.session == 0x01 and not abs_.energized
    assert "stopped (dialog closed)" in win.log_view.toPlainText()

    page.proc_buttons["abs_complete"].click()
    dialog = page.dialog
    wait_for(win, lambda: dialog.prompt is not None and "continue" in dialog.button_widgets)
    dialog.button_widgets["continue"].click()
    wait_for(win, lambda: dialog.prompt is not None and dialog.prompt.kind == "done")
    assert abs_.dids[0x0151] == b"\x00"
    dialog.button_widgets["ok"].click()
    wait_for(win, lambda: page.dialog is None and win.streaming is None)


def test_engine_configuration_card(win):
    page = win.page_widgets["Special Functions"]
    win.connect_adapter("sim")
    settle(win)
    win.show_page("Special Functions")
    page.ecm_btn.click()
    wait_for(win, lambda: page.cfg_rows and not win.busy and page.cfg_read_btn.isEnabled())
    assert not page.idle_read_btn.isEnabled()                        # the simulated calibration has no idle function
    page.cfg_read_btn.click()
    wait_for(win, lambda: not win.busy and "Disabled" in page.cfg_rows["side_stand_switch"][1].text())
    ecm = win.conn.sim_modules["ECM"]
    before = ecm.dids[0xF1E8]
    _, state, combo, apply_btn = page.cfg_rows["side_stand_switch"]
    combo.setCurrentIndex(1)
    apply_btn.click()
    wait_for(win, lambda: not win.busy and "(changed)" in state.text())
    assert ecm.dids[0xF1E8][5] & 0x01 and "verified" in page.ecm_status.text()
    assert page.cfg_restore_btn.isEnabled()
    page.cfg_restore_btn.click()
    wait_for(win, lambda: not win.busy and "restored" in page.ecm_status.text())
    assert ecm.dids[0xF1E8] == before and ecm.session == 0x01


def test_configuration_page(win, monkeypatch):
    page = win.page_widgets["Configuration"]
    assert not page.read_btn.isEnabled()
    win.connect_adapter("sim")
    settle(win)
    win.show_page("Configuration")
    assert [page.module_combo.itemData(i) for i in range(page.module_combo.count())] == ["BCM", "SPEEDO", "RADIO", "HC"]
    page.read_btn.click()
    wait_for(win, lambda: not win.busy and "options read" in page.status.text())
    assert "19 of 19 options read" in page.status.text()
    row = page.rows["sidecar"]
    assert "Not Installed" in row.value.text() and row.apply_btn.isEnabled()
    row.combo.setCurrentIndex(1)
    row.apply_btn.click()
    wait_for(win, lambda: not win.busy and "(changed)" in row.value.text())
    bcm = win.conn.sim_modules["BCM"]
    assert bcm.dids[0x0131] == b"\x01" and bcm.session == 0x01
    row.restore_btn.click()
    wait_for(win, lambda: not win.busy and "restored" in page.status.text())
    assert bcm.dids[0x0131] == b"\x00"

    asked = []
    monkeypatch.setattr(page, "confirm_warning", lambda *a: asked.append(a) or False)
    warned = page.rows["remote_immobilization"]
    warned.combo.setCurrentIndex(1)
    warned.apply_btn.click()
    assert asked and "nothing written" in page.status.text() and bcm.dids[0x013A] == b"\x00"

    page.module_combo.setCurrentIndex(2)                                # radio: option set by part number
    assert page.profile_combo.isVisibleTo(page)
    page.read_btn.click()
    wait_for(win, lambda: not win.busy and "options read" in page.status.text())
    assert "Boom!Box GTS" in page.status.text() and "navigation" in page.rows

    page.module_combo.setCurrentIndex(3)                                # hand controls
    page.read_btn.click()
    wait_for(win, lambda: not win.busy and "LHC F1E8" in page.status.text())
    hc = page.rows["hc_cruise"]
    hc.combo.setCurrentIndex(1)
    hc.apply_btn.click()
    wait_for(win, lambda: not win.busy and "both hand controls" in page.status.text())
    assert win.conn.sim_modules["RHC"].dids[0xF1E8][5] == 0x49 and "RIGHT" in hc.value.text()


def test_security_page_locked_until_accepted(win):
    page = win.page_widgets["Security & Key Fobs"]
    win.connect_adapter("sim")
    settle(win)
    win.show_page("Security & Key Fobs")
    assert any("legally own" in lab.text() for lab in page.findChildren(QLabel))   # the disclaimer is shown
    assert not page.accepted and not page.body.isEnabled()
    assert all(not btn.isEnabled() for btn in page.sec_buttons)                     # locked even when connected
    page.accept_btn.click()
    assert page.accepted and page.body.isEnabled() and not page.accept_btn.isEnabled()
    assert all(btn.isEnabled() for btn in page.sec_buttons)


def test_security_page_functions(win, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    page = win.page_widgets["Security & Key Fobs"]
    win.connect_adapter("sim")
    settle(win)
    win.show_page("Security & Key Fobs")
    page.accept_btn.click()
    monkeypatch.setattr(page, "_confirm", lambda *a: True)
    bcm = win.conn.sim_modules["BCM"]

    page.read_pin()
    wait_for(win, lambda: not win.busy and "Current PIN: 12345" in page.pin_value.text())
    page.pin_input.setText("97531")
    page.write_pin()
    wait_for(win, lambda: not win.busy and "Current PIN: 97531" in page.pin_value.text())
    assert bcm.dids[0x0141] == bytes([9, 7, 5, 3, 1, 0])

    page.read_fobs()
    wait_for(win, lambda: not win.busy and "0102030405060708090A0B0C" in page.fob_labels[1].text())
    assert page.fob_labels[2].text() == "slot 2: (empty)"
    page.fob_slot.setCurrentIndex(1)                                    # slot 2
    page.fob_input.setText("AA-BB-CC-DD-EE-FF-00-11-22-33-44-55")
    page.program_fob()
    wait_for(win, lambda: not win.busy and "AABBCCDDEEFF001122334455" in page.fob_labels[2].text())
    assert bcm.dids[0x0173] == bytes.fromhex("AABBCCDDEEFF001122334455")

    page.read_auto_arm()
    wait_for(win, lambda: not win.busy and "disabled" in page.auto_value.text())
    page.set_auto_arm(True)
    wait_for(win, lambda: not win.busy and "enabled" in page.auto_value.text())
    assert bcm.dids[0x0138][0] & 0x02

    page.read_tpms()
    wait_for(win, lambda: not win.busy and "11-22-33-44" in page.tpms_front.text())
    assert "0x03" in page.tpms_status.text() and "55-66-77-88" in page.tpms_rear.text()
    page.tpms_front_input.setText("01-02-03-04")
    page.tpms_rear_input.setText("05-06-07-08")
    page.write_tpms()
    wait_for(win, lambda: not win.busy and "01-02-03-04" in page.tpms_front.text())
    assert bcm.dids[0x0189] == bytes.fromhex("01020304") and bcm.dids[0x018A] == bytes.fromhex("05060708")

    page.run_pairing()
    wait_for(win, lambda: not win.busy and "attempt a normal start" in page.status.text())

    page.vin_module.setCurrentIndex(0)                                  # ABS
    page.read_vin()
    wait_for(win, lambda: not win.busy and "1HD1KEL10FB600000" in page.vin_value.text())
    page.vin_input.setText("1HD1KEL10FB600009")
    page.write_vin()
    wait_for(win, lambda: not win.busy and "verified" in page.status.text())
    assert win.conn.sim_modules["ABS"].dids[0xF1EF] == b"1HD1KEL10FB600009"


def test_security_disclaimer_declined_writes_nothing(win, monkeypatch):
    page = win.page_widgets["Security & Key Fobs"]
    win.connect_adapter("sim")
    settle(win)
    win.show_page("Security & Key Fobs")
    page.accept_btn.click()
    monkeypatch.setattr(page, "_confirm", lambda *a: False)             # operator cancels the write dialog
    bcm = win.conn.sim_modules["BCM"]
    page.tpms_front_input.setText("01-02-03-04")
    page.tpms_rear_input.setText("05-06-07-08")
    page.write_tpms()
    assert "nothing written" in page.status.text() and bcm.dids[0x0189] == bytes.fromhex("11223344")


def test_bus_monitor_listens_records_and_bridges(win, tmp_path):
    import socket

    from hd_diag.broadcast import read_frames
    page = win.page_widgets["Bus Monitor"]
    assert not page.listen_btn.isEnabled() and page.replay_btn.isEnabled()      # replay works offline
    win.connect_adapter("sim")
    settle(win)
    win.show_page("Bus Monitor")
    page.listen_btn.click()
    assert page.listening and page.stop_btn.isEnabled() and "nothing is transmitted" in page.status.text()

    def ids():
        return {page.table.item(r, 0).text() for r in range(page.table.rowCount())}
    wait_for(win, lambda: page.refresh() or {"0x530", "0x542", "0x544", "0x550"} <= ids())
    wait_for(win, lambda: page.refresh() or "masked" in page.masked.text(), timeout=3)
    assert "0x532" not in ids() and "side_stand" in page.signal_labels

    path = tmp_path / "bus.csv"
    page.start_recording(str(path))
    with socket.socket() as probe:                                              # a free port
        probe.bind(("127.0.0.1", 0))
        page.port.setValue(probe.getsockname()[1])
    page.local_only.setChecked(True)
    page.bridge_btn.click()
    assert page.server is not None and page.server.host == "127.0.0.1"
    sock = socket.create_connection(("127.0.0.1", page.server.port), timeout=2)
    sock.settimeout(2)
    head = sock.recv(16)
    sock.close()
    assert head[:4] == bytes.fromhex("44332211")
    wait_for(win, lambda: page.recorder.frames > 20)
    page.stop_recording()
    page.bridge_btn.click()
    assert page.server is None and "Saved" in page.record_state.text()
    assert "0x532" not in path.read_text() and len(read_frames(path)) > 20

    win.page_widgets["Modules"].run_scan()                                      # diagnostics while listening
    settle(win)
    win.disconnect()                                                            # detaches before closing
    assert not page.listening and "disconnect" in page.status.text()

    page.clear()
    page.start_replay(str(path))
    assert page.replaying
    wait_for(win, lambda: page.refresh() or "0x544" in ids())
    page.stop()
    assert not page.replaying
    xml = tmp_path / "rd.xml"
    page.save_xml(str(xml))
    assert "<RealDashCAN" in xml.read_text()
