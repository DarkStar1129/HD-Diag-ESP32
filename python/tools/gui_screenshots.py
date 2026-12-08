#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Drive the GUI against the simulated bike and save a screenshot of every page (no display needed).

    QT_QPA_PLATFORM=offscreen python python/tools/gui_screenshots.py OUT_DIR [--scale 2]
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("out_dir")
    parser.add_argument("--scale", default="1", help="device pixel ratio for the images (2 = sharp on HiDPI)")
    args = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["QT_SCALE_FACTOR"] = args.scale

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from hd_diag.gui import create_app
    from hd_diag.gui.main_window import MainWindow

    # Start the simulated ride 36 s in (pulling away through the gears) so the live-data shot shows motion.
    from hd_diag.sim import ride
    original_init = ride.RideModel.__init__

    def init_mid_ride(self, *a, **k):
        original_init(self, *a, **k)
        self.start -= 36

    ride.RideModel.__init__ = init_mid_ride

    app = create_app([])
    settings = QSettings(str(Path(args.out_dir) / "screenshot-settings.ini"), QSettings.IniFormat)
    win = MainWindow(settings=settings)
    win.show()
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    def settle(timeout: float = 15.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if not win.busy:
                break
            time.sleep(0.01)
        for _ in range(20):
            app.processEvents()

    def shot(page: str, name: str) -> None:
        win.show_page(page)
        settle()
        path = out / f"{name}.png"
        win.grab().save(str(path))
        print(path)

    shot("Connection", "01-connection-disconnected")
    win.connect_adapter("sim")
    settle()
    shot("Connection", "02-connection-connected")
    win.page_widgets["Modules"].run_scan()
    settle()
    shot("Modules", "03-modules-scan")
    info_page = win.page_widgets["ECU Info"]
    info_page.select_module("ECM")
    info_page.read_info()
    settle()
    info_page.read_vin()
    settle()
    shot("ECU Info", "04-ecu-info")
    dtc_page = win.page_widgets["Trouble Codes"]
    dtc_page.read_codes()
    settle()
    dtc_page.lookup_input.setText("P0608")
    dtc_page.lookup()
    shot("Trouble Codes", "05-trouble-codes")
    live = win.page_widgets["Live Data"]
    win.show_page("Live Data")
    for name, box in live.module_boxes.items():
        box.setChecked(name in ("ECM", "ABS", "BCM", "SPEEDO"))
    live.interval.setCurrentIndex(0)
    live.start()
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    shot("Live Data", "06-live-data")
    live.scroll.verticalScrollBar().setValue(live.scroll.verticalScrollBar().maximum())
    shot("Live Data", "06b-live-data-values")
    live.stop()
    live.wait_idle()
    bus = win.page_widgets["Bus Monitor"]
    win.show_page("Bus Monitor")
    bus.listen()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    shot("Bus Monitor", "06c-bus-monitor")
    bus.scroll.ensureWidgetVisible(bus.signals_card, 0, 0)
    shot("Bus Monitor", "06d-bus-signals")
    bus.stop()
    outputs = win.page_widgets["Output Tests"]
    win.show_page("Output Tests")
    outputs.sim_mode.setCurrentIndex(outputs.sim_mode.findData("engine_off"))
    outputs.module.setCurrentIndex(outputs.module.findData("ECM"))
    outputs.open()
    settle()
    outputs.rows["fan_a"]["buttons"]["toggle"].click()
    outputs.rows["throttle_actuator_sweep"]["buttons"]["run"].click()
    outputs.rows["idle_speed_control"]["buttons"]["step1"].click()      # refused: needs the engine running
    deadline = time.monotonic() + 3.2
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    outputs.scroll.verticalScrollBar().setValue(outputs.tests_card.y() - 150)
    shot("Output Tests", "07-output-tests")
    outputs.close_session("screenshots done", wait=True)

    def wait(seconds: float, until=lambda: False) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not until():
            app.processEvents()
            time.sleep(0.01)

    special = win.page_widgets["Special Functions"]
    win.show_page("Special Functions")
    special.ecm_btn.click()
    wait(10, lambda: special.speedo_value.text().endswith("1840") and not win.busy)
    special.speedo_shown.setValue(105)
    special.speedo_gps.setValue(100)
    shot("Special Functions", "08-special-functions")
    special.cfg_read_btn.click()
    wait(10, lambda: not win.busy and "abled" in special.cfg_rows["side_stand_switch"][1].text())
    special.cfg_rows["side_stand_switch"][2].setCurrentIndex(1)
    special.cfg_rows["side_stand_switch"][3].click()
    wait(10, lambda: not win.busy and "verified" in special.ecm_status.text())
    special.scroll.verticalScrollBar().setValue(special.cfg_card.y() - 330)
    shot("Special Functions", "08b-engine-configuration")
    special.scroll.verticalScrollBar().setValue(0)

    # The guided front bleed, stopped at the pump step with the ABS pump mid-cycle (dialog drawn over the window).
    from PySide6.QtGui import QColor, QPainter
    win.conn.ride.mode = "engine_off"
    special.proc_buttons["abs_bleed_front"].click()
    dialog = special.dialog
    dialog.hold_btn.setChecked(True)
    wait(30, lambda: dialog.prompt is not None and dialog.prompt.gate == "release")
    dialog.hold_btn.setChecked(False)
    wait(30, lambda: dialog.prompt is not None and dialog.prompt.question)
    dialog.button_widgets["yes"].click()
    wait(10, lambda: dialog.prompt is not None and dialog.prompt.text.startswith("Next"))
    dialog.button_widgets["continue"].click()
    wait(10, lambda: dialog.prompt is not None and dialog.prompt.gate == "pumpwait")
    dialog.pump_btn.setChecked(True)
    wait(9.5)
    image = win.grab()
    painter = QPainter(image)
    painter.fillRect(image.rect(), QColor(0, 0, 0, 150))
    pane = dialog.grab()
    painter.drawPixmap((image.width() - pane.width()) // 2, (image.height() - pane.height()) // 2, pane)
    painter.end()
    image.save(str(out / "09-abs-bleed.png"))
    print(out / "09-abs-bleed.png")
    dialog.reject()
    settle()

    config = win.page_widgets["Configuration"]
    win.show_page("Configuration")
    config.module_combo.setCurrentIndex(config.module_combo.findData("SPEEDO"))
    config.read_btn.click()
    wait(10, lambda: not win.busy and "options read" in config.status.text())
    config.rows["odometer_unit"].combo.setCurrentIndex(1)
    config.rows["odometer_unit"].apply_btn.click()
    wait(10, lambda: not win.busy and "set to" in config.status.text())
    shot("Configuration", "09b-configuration")

    security = win.page_widgets["Security & Key Fobs"]
    win.show_page("Security & Key Fobs")
    security.accept_btn.click()
    security.read_pin()
    wait(10, lambda: not win.busy and "Current PIN" in security.pin_value.text())
    security.read_fobs()
    wait(10, lambda: not win.busy and "slot 1:" in security.fob_labels[1].text())
    security.read_auto_arm()
    wait(10, lambda: not win.busy and "Auto-arm" in security.auto_value.text())
    shot("Security & Key Fobs", "10-security")
    shot("Settings", "11-settings")
    win.disconnect()
    win.close()
    (out / "screenshot-settings.ini").unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
