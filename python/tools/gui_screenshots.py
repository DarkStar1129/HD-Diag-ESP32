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
    shot("Security & Key Fobs", "08-security-placeholder")
    shot("Settings", "09-settings")
    win.disconnect()
    win.close()
    (out / "screenshot-settings.ini").unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
