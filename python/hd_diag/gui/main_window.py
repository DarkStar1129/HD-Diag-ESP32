# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The main window: top bar, sidebar navigation, pages, activity log."""
from __future__ import annotations

import time
from typing import Any, Callable

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPlainTextEdit, QSplitter, QStackedWidget, QVBoxLayout, QWidget)

from .. import __version__
from ..connection import Connection, open_connection
from . import pages, theme
from .bus_page import BusMonitorPage
from .config_page import ConfigurationPage
from .live_page import LiveDataPage
from .outputs_page import OutputsPage
from .security_page import SecurityPage
from .special_page import SpecialFunctionsPage
from .widgets import run_in_background


class MainWindow(QMainWindow):
    PAGES = [
        ("Connection", pages.ConnectionPage),
        ("Modules", pages.ModulesPage),
        ("ECU Info", pages.EcuInfoPage),
        ("Trouble Codes", pages.DtcPage),
        ("Live Data", LiveDataPage),
        ("Bus Monitor", BusMonitorPage),
        ("Output Tests", OutputsPage),
        ("Special Functions", SpecialFunctionsPage),
        ("Configuration", ConfigurationPage),
        ("Security & Key Fobs", SecurityPage),
        ("Settings", pages.SettingsPage),
    ]

    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        self.settings = settings or QSettings("HD-Diag-ESP32", "hd-diag")
        self.conn: Connection | None = None
        self.busy = False
        self.streaming: str | None = None              # set while Live Data is reading continuously
        self._tasks: list = []                         # keep running tasks referenced
        self.setWindowTitle("HD Diag ESP32")
        self.resize(1240, 820)
        self.setMinimumSize(980, 640)

        root = QWidget()
        root.setObjectName("root")
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_topbar())

        body = QHBoxLayout()
        body.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(250)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.stack = QStackedWidget()
        self.page_widgets: dict[str, pages.Page] = {}
        for name, cls in self.PAGES:
            page = cls(self)
            self.page_widgets[name] = page
            self.stack.addWidget(page)
            item = QListWidgetItem(name)
            self.nav.addItem(item)
        self.nav.currentRowChanged.connect(self._show_page)

        right = QSplitter(Qt.Vertical)
        right.addWidget(self.stack)
        log_box = QWidget()
        log_layout = QVBoxLayout(log_box)
        log_layout.setContentsMargins(28, 6, 28, 14)
        log_title = QLabel("Activity")
        log_title.setProperty("role", "muted")
        log_layout.addWidget(log_title)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("log")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(2000)
        log_layout.addWidget(self.log_view)
        right.addWidget(log_box)
        right.setStretchFactor(0, 4)
        right.setStretchFactor(1, 1)
        right.setSizes([620, 150])

        body.addWidget(self.nav)
        body.addWidget(right, 1)
        layout.addLayout(body, 1)
        self.setCentralWidget(root)
        self.statusBar().showMessage(f"v{__version__}  ·  Ready - choose an adapter and connect")

        self.nav.setCurrentRow(0)
        self.log(f"HD Diag ESP32 laptop app v{__version__} started")
        self._refresh_state()

    # ---- layout ----------------------------------------------------------------------------------------------------
    def _build_topbar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("topbar")
        bar.setFixedHeight(58)
        row = QHBoxLayout(bar)
        row.setContentsMargins(20, 6, 20, 6)
        brand = QLabel(f"<span style='color:{theme.ORANGE}'>HD</span> Diag ESP32")
        brand.setObjectName("brand")
        row.addWidget(brand)
        sub = QLabel("Harley-Davidson diagnostics")
        sub.setProperty("role", "muted")
        row.addWidget(sub)
        row.addStretch(1)
        self.voltage = QLabel("")
        self.voltage.setProperty("role", "muted")
        row.addWidget(self.voltage)
        self.status_pill = QLabel("Not connected")
        self.status_pill.setObjectName("status_pill")
        row.addWidget(self.status_pill)
        return bar

    def _show_page(self, index: int) -> None:
        previous = self.stack.currentWidget()
        if previous is not None and self.stack.indexOf(previous) != index:
            previous.on_hidden()
        self.stack.setCurrentIndex(index)
        self.stack.currentWidget().on_shown()

    def show_page(self, name: str) -> None:
        self.nav.setCurrentRow([n for n, _ in self.PAGES].index(name))

    def show_ecu_info(self, module_name: str) -> None:
        page: pages.EcuInfoPage = self.page_widgets["ECU Info"]   # type: ignore[assignment]
        page.select_module(module_name)
        self.show_page("ECU Info")
        page.read_info()

    # ---- state -----------------------------------------------------------------------------------------------------
    def _set_pill(self, text: str, state: str) -> None:
        self.status_pill.setText(text)
        self.status_pill.setProperty("state", state)
        self.status_pill.style().unpolish(self.status_pill)
        self.status_pill.style().polish(self.status_pill)

    def _refresh_state(self) -> None:
        connected = self.conn is not None
        if self.busy:
            pass
        elif self.streaming and connected:
            self._set_pill(self.streaming, "busy")
        elif connected:
            self._set_pill(f"Connected  ·  {self.conn.description}", "on")
        else:
            self._set_pill("Not connected", "off")
        info = self.conn.info if self.conn else None
        self.voltage.setText(f"Battery {info.voltage}" if info and info.voltage else "")
        for page in self.page_widgets.values():
            page.update_state(connected, self.busy or self.streaming is not None)

    def set_streaming(self, description: str | None) -> None:
        """Live Data / Output Tests talk to the bike continuously: other bike operations wait until they are
        stopped (one bus, one client)."""
        self.streaming = description
        self._refresh_state()

    def log(self, message: str, level: str = "info") -> None:
        color = {"info": theme.MUTED, "ok": theme.GOOD, "error": theme.BAD, "warn": theme.WARN}[level]
        stamp = time.strftime("%H:%M:%S")
        self.log_view.appendHtml(f"<span style='color:#5C6068'>{stamp}</span>&nbsp; "
                                 f"<span style='color:{color}'>{message}</span>")

    # ---- tasks -----------------------------------------------------------------------------------------------------
    def run_task(self, title: str, fn: Callable[[], Any], on_done: Callable[[Any], None]) -> bool:
        """Run one bike operation in the background (one at a time). Returns False if another is running."""
        if self.busy:
            self.statusBar().showMessage("Busy - wait for the current operation to finish", 4000)
            return False
        if self.streaming:
            self.statusBar().showMessage("Live data is running - stop it first", 4000)
            return False
        self.busy = True
        self._set_pill(f"{title}...", "busy")
        self.statusBar().showMessage(f"{title}...")
        self._refresh_state()
        started = time.monotonic()

        def done(result):
            self._finish_task(task)
            self.statusBar().showMessage(f"{title} - done in {time.monotonic() - started:.1f} s", 6000)
            try:
                on_done(result)
            except Exception as exc:              # a display bug must not leave the window stuck
                self.log(f"Display error: {exc}", "error")

        def failed(exc: BaseException):
            self._finish_task(task)
            self.statusBar().showMessage(f"{title} - failed", 6000)
            self.log(f"{title} failed: {exc}", "error")

        task = run_in_background(fn, done, failed)
        self._tasks.append(task)
        return True

    def _finish_task(self, task) -> None:
        if task in self._tasks:
            self._tasks.remove(task)
        self.busy = False
        self._refresh_state()

    def connect_adapter(self, adapter: str, port: str | None = None, serial_log: str | None = None) -> None:
        def work():
            return open_connection(adapter, port=port, serial_log=serial_log)

        def done(conn: Connection):
            self.conn = conn
            self.log(f"Connected: {conn.description}", "ok")
            if conn.info and conn.info.voltage:
                self.log(f"Bike battery voltage at the OBD2 socket: {conn.info.voltage}")
            self._refresh_state()

        self.run_task("Connecting", work, done)

    def disconnect(self) -> None:
        if self.conn is None:
            return
        self.page_widgets["Bus Monitor"].stop("disconnect")     # detach before the adapter closes
        live = self.page_widgets["Live Data"]
        live.stop()
        live.wait_idle()
        self.page_widgets["Output Tests"].close_session("disconnect", wait=True)
        self.page_widgets["Special Functions"].close_procedure("disconnect")
        try:
            self.conn.close()
        finally:
            self.conn = None
            self.log("Disconnected")
            self._refresh_state()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.busy:
            answer = QMessageBox.question(self, "Operation running",
                                          "An operation is still talking to the bike. Close anyway?")
            if answer != QMessageBox.Yes:
                event.ignore()
                return
        self.disconnect()
        self.page_widgets["Bus Monitor"].shutdown()
        event.accept()
