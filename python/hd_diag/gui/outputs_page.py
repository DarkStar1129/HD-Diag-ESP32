# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Output Tests page: switch a module's outputs for testing, with the ESP32 tool's safety rules.

Outputs switch on as soon as their button is pressed (no "are you sure?" step). The rules that stay are the
firmware's interlocks, run by OutputSession: engine running / stopped, battery voltage, ABS wheel speed, time
limits, and the 4-second operator deadman - fed by this page's timer, so if the window stops responding every
output is returned to the module. Leaving the page, disconnecting or closing the app returns control too.
"""
from __future__ import annotations

import time
from collections import deque

from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QMessageBox, QWidget

from .. import tables
from ..output_session import OutputRefused, OutputSession, SpeedUnknown
from ..outputs import OutputKind, output_modules, profiles
from ..sim.ride import MODES
from . import theme
from .pages import Page
from .widgets import Card, button, label, run_in_background

TICK_MS = 250
_ENGINE_RULE = {"running": "engine running", "off": "engine off", "any": ""}


def _kind_type(kind: OutputKind) -> str:
    text = {"pulse": f"Pulse {kind.delay_s} s", "onoff": "On / off", "adjust": "Steps"}[kind.mode]
    rule = _ENGINE_RULE[kind.engine]
    return f"{text}  ·  {rule}" if rule else text


class OutputsPage(Page):
    title = "Output Tests"
    subtitle = ("Switch outputs on the bike for testing - fans, relays, lamps, gauges, ABS solenoids and pump. "
                "Each module offers the tests its software supports, chosen from its calibration ID or part number.")
    needs_connection = True

    def __init__(self, win):
        super().__init__(win)
        self.session: OutputSession | None = None
        self.in_flight = None
        self.queue: deque = deque()
        self.rows: dict[str, dict] = {}
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._tick)

        controls = Card("Module")
        row = QHBoxLayout()
        self.module = QComboBox()
        for name in output_modules():
            self.module.addItem(f"{name} - {tables.module(name).description}", name)
        self.open_btn = button("Open", "primary", "Read the module's ID and show its tests")
        self.open_btn.clicked.connect(self.open)
        self.close_btn = button("Close", tooltip="Return control of everything and leave the test session")
        self.close_btn.clicked.connect(lambda: self.close_session("closed"))
        self.stop_all_btn = button("Stop all", "danger", "Return control of every output now")
        self.stop_all_btn.clicked.connect(self.stop_all)
        row.addWidget(self.module, 1)
        row.addWidget(self.open_btn)
        row.addWidget(self.close_btn)
        row.addSpacing(12)
        row.addWidget(self.stop_all_btn)
        controls.body.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(label("Test set", "muted"))
        self.test_set = QComboBox()
        self.test_set.activated.connect(self._set_chosen)
        row.addWidget(self.test_set, 1)
        self.sim_label = label("Simulated bike", "muted")
        self.sim_mode = QComboBox()
        for key, text in MODES.items():
            self.sim_mode.addItem(text, key)
        self.sim_mode.currentIndexChanged.connect(self._sim_mode_changed)
        row.addSpacing(12)
        row.addWidget(self.sim_label)
        row.addWidget(self.sim_mode)
        controls.body.addLayout(row)
        self.status = label("Connect, choose a module, then Open.", "muted", wrap=True)
        self.engine = label("", "muted")
        controls.body.addWidget(self.status)
        controls.body.addWidget(self.engine)
        self.content.addWidget(controls)

        rules = Card(role="notice")
        rules.body.addWidget(label(
            "Outputs switch on as soon as you press their button. The ESP32 tool's safety rules still apply: "
            "engine-off tests refuse while the engine runs (and stop if it starts), ECM tests need 11.8 V, ABS "
            "tests refuse while a wheel turns, on/off tests stop after 60 s and stepped tests after 120 s, and "
            "everything is returned to the module if this window stops responding for 4 s, when you leave this "
            "page, disconnect or close the app.", wrap=True))
        self.content.addWidget(rules)

        self.tests_card = Card("Tests")
        self.grid_holder = QWidget()
        self.grid = QGridLayout(self.grid_holder)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(10)
        self.tests_card.body.addWidget(self.grid_holder)
        self.content.addWidget(self.tests_card)
        self.finish()
        self._show_tests()
        self._refresh_controls()

    # ---- state -----------------------------------------------------------------------------------------------
    def update_state(self, connected: bool, busy: bool) -> None:
        if not connected and self.session is not None:
            self.close_session("disconnected", wait=True)
        self._refresh_controls()

    def _refresh_controls(self) -> None:
        conn = self.win.conn
        is_open = self.session is not None
        self.open_btn.setEnabled(conn is not None and not is_open and not self.win.busy and not self.win.streaming)
        self.module.setEnabled(not is_open)
        self.close_btn.setEnabled(is_open)
        self.stop_all_btn.setEnabled(is_open)
        self.test_set.setEnabled(is_open)
        sim = conn is not None and conn.ride is not None
        self.sim_label.setVisible(sim)
        self.sim_mode.setVisible(sim)
        if sim:
            self.sim_mode.blockSignals(True)
            self.sim_mode.setCurrentIndex(max(0, self.sim_mode.findData(conn.ride.mode)))
            self.sim_mode.blockSignals(False)

    def on_hidden(self) -> None:
        if self.session is not None:
            self.close_session("left the page")

    # ---- open / close ----------------------------------------------------------------------------------------
    def open(self) -> None:
        conn = self.win.conn
        if conn is None or self.session is not None:
            return
        name = self.module.currentData()
        session = OutputSession(conn.client, name)

        def opened(_profile):
            self.session = session
            self.win.set_streaming(f"Output tests  ·  {name}")
            self.win.log(f"{name} {session.ident or '(no ID read)'}: {session.message}",
                         "ok" if session.profile else "warn")
            self._fill_sets()
            self._show_tests()
            self._refresh_controls()
            self.timer.start()

        self.win.run_task(f"Opening {name} output tests", session.identify, opened)

    def close_session(self, reason: str, wait: bool = False) -> None:
        """Return control of everything and leave the session. `wait`: finish synchronously (disconnect / exit)."""
        session = self.session
        if session is None:
            return
        self.session = None
        self.timer.stop()
        self.queue.clear()
        if wait or self.in_flight is None:
            if self.in_flight is not None:
                QThreadPool.globalInstance().waitForDone(3000)
                self.in_flight = None
            self._closed(session.close(reason))
        else:                                       # let the request in progress finish, then close
            self.queue.append((lambda: session.close(reason), self._closed))
            self._pump()
        self._show_tests()
        self._refresh_controls()

    def _closed(self, message: str) -> None:
        self.win.log(message, "ok")
        self.status.setText(message)
        if self.session is None:
            self.win.set_streaming(None)            # the bus is free for other pages again

    def _fill_sets(self) -> None:
        self.test_set.clear()
        self.test_set.addItem("Automatic (from the module's ID)", None)
        for p in profiles(self.session.name):
            self.test_set.addItem(f"{p.name}  ({len(p.kinds)} tests)", p.index)
        if self.session.manual_profile and self.session.profile:
            self.test_set.setCurrentIndex(self.test_set.findData(self.session.profile.index))

    def _set_chosen(self) -> None:
        session, index = self.session, self.test_set.currentData()
        if session is None:
            return

        def chosen(profile):
            self.win.log(f"{session.name}: {session.message}")
            self._show_tests()

        self._submit(lambda: session.set_profile(index), chosen)

    # ---- commands (one at a time, in the background) ---------------------------------------------------------
    def _submit(self, fn, on_done=None, front: bool = False) -> None:
        (self.queue.appendleft if front else self.queue.append)((fn, on_done))
        self._pump()

    def _pump(self) -> None:
        if self.in_flight is not None or not self.queue:
            return
        fn, on_done = self.queue.popleft()

        def done(result):
            self.in_flight = None
            if on_done:
                on_done(result)
            self._update_rows()
            self._pump()

        def failed(exc: BaseException):
            self.in_flight = None
            self._failed(exc)
            self._update_rows()
            self._pump()

        self.in_flight = run_in_background(fn, done, failed)

    def _failed(self, exc: BaseException) -> None:
        if isinstance(exc, OutputRefused):
            self.status.setText(str(exc))
            self.win.log(str(exc), "warn")
        else:
            self.win.log(f"Output tests: {exc}", "error")

    def _tick(self) -> None:
        session = self.session
        if session is None:
            return
        session.heartbeat()                     # this window is alive
        if self.in_flight is None and not self.queue:
            self._submit(session.tick, self._events)
        self._update_rows()

    def _events(self, events: list[str]) -> None:
        for event in events:
            self.win.log(event, "warn")
            self.status.setText(event)

    def start(self, key: str, step: int | None = None, allow_unknown_speed: bool = False) -> None:
        session = self.session
        if session is None:
            return

        def started(message: str):
            self.win.log(message, "ok")
            self.status.setText(message)

        def run():
            try:
                return session.start(key, step, allow_unknown_speed)
            except SpeedUnknown as exc:
                return exc

        def handle(result):
            if isinstance(result, SpeedUnknown):
                self.status.setText(str(result))
                answer = QMessageBox.question(self, "Wheel speed unknown",
                                              "Neither the ABS nor the ECM reported wheel speed.\n\n"
                                              "Is the bike stationary, with both wheels still?")
                if answer == QMessageBox.Yes:
                    self.start(key, step, allow_unknown_speed=True)
                return
            started(result)

        self._submit(run, handle)

    def stop(self, key: str) -> None:
        session = self.session
        if session is not None:
            self._submit(lambda: session.stop(key), lambda m: self.win.log(m, "ok"), front=True)

    def stop_all(self) -> None:
        session = self.session
        if session is not None:
            self._submit(lambda: session.release_all("Stop all"), lambda m: self.win.log(m, "ok"), front=True)

    def _sim_mode_changed(self) -> None:
        conn = self.win.conn
        if conn is not None and conn.ride is not None:
            conn.ride.mode = self.sim_mode.currentData()
            self.win.log(f"Simulated bike: {self.sim_mode.currentText()}")

    # ---- the test list ---------------------------------------------------------------------------------------
    def _show_tests(self) -> None:
        while self.grid.count():
            widget = self.grid.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
        self.rows = {}
        session = self.session
        if session is None or session.profile is None:
            text = ("Open a module to see its tests." if session is None else
                    "The database defines no tests for this module's ID - choose a test set above.")
            self.grid.addWidget(label(text, "muted"), 0, 0)
            return
        for col, head in enumerate(("Test", "State", "")):
            self.grid.addWidget(label(head, "muted"), 0, col)
        for r, kind in enumerate(session.kinds, start=1):
            name = label(f"<b>{kind.name}</b><br><span style='color:{theme.MUTED}'>{_kind_type(kind)}</span>" +
                         (f"<br><span style='color:{theme.WARN}'>{kind.warn}</span>" if kind.warn else ""), wrap=True)
            name.setMinimumWidth(220)
            state = label("Off", "muted")
            state.setMinimumWidth(130)
            controls = QHBoxLayout()
            controls.setSpacing(6)
            buttons = {}
            if kind.mode == "pulse":
                buttons["run"] = button(f"Run {kind.delay_s} s", "primary")
                buttons["run"].clicked.connect(lambda _=False, k=kind.key: self.start(k))
            elif kind.mode == "onoff":
                buttons["toggle"] = button("On", "primary")
                buttons["toggle"].clicked.connect(lambda _=False, k=kind.key: self._toggle(k))
            else:
                if kind.start:
                    buttons["activate"] = button("Activate", "primary")
                    buttons["activate"].clicked.connect(lambda _=False, k=kind.key: self.start(k))
                for i, s in enumerate(kind.steps):
                    buttons[f"step{i}"] = button(str(s.value))
                    buttons[f"step{i}"].setStyleSheet("padding: 7px 10px;")
                    buttons[f"step{i}"].clicked.connect(lambda _=False, k=kind.key, i=i: self.start(k, i))
            if kind.mode != "onoff":
                buttons["off"] = button("Off")
                buttons["off"].clicked.connect(lambda _=False, k=kind.key: self.stop(k))
            for b in buttons.values():
                controls.addWidget(b)
            controls.addStretch(1)
            holder = QWidget()
            holder.setLayout(controls)
            self.grid.addWidget(name, r, 0)
            self.grid.addWidget(state, r, 1)
            self.grid.addWidget(holder, r, 2)
            self.rows[kind.key] = {"kind": kind, "state": state, "buttons": buttons}
        self.grid.setColumnStretch(0, 3)
        self.grid.setColumnStretch(2, 4)
        self._update_rows()

    def _toggle(self, key: str) -> None:
        if self.session is not None and key in self.session.running:
            self.stop(key)
        else:
            self.start(key)

    def _update_rows(self) -> None:
        session = self.session
        if session is None:
            return
        now = session.clock()
        for key, row in self.rows.items():
            kind, state = row["kind"], session.running.get(key)
            if state is None:
                text, color = "Off", theme.MUTED
            elif kind.mode == "pulse":
                text, color = f"Running  ·  {max(0.0, kind.delay_s - (now - state.started)):.0f} s left", theme.ORANGE
            else:
                limit = session.limits["adjust_max_s" if kind.mode == "adjust" else "onoff_max_s"]
                what = f"Step {kind.steps[state.step].value}" if kind.mode == "adjust" else "ON"
                text, color = f"{what}  ·  {now - state.started:.0f} / {limit:.0f} s", theme.ORANGE
            row["state"].setText(text)
            row["state"].setStyleSheet(f"color: {color}; font-weight: {700 if state else 400};")
            if "toggle" in row["buttons"]:
                row["buttons"]["toggle"].setText("Off" if state else "On")
        rpm = f"{session.rpm:.0f} rpm" if session.rpm is not None else "rpm unknown"
        battery = f"{session.battery:.1f} V" if session.battery is not None else "battery unknown"
        security = "  ·  security access granted" if session.unlocked else ""
        self.engine.setText(f"{session.name} {session.ident or ''}  ·  test set "
                            f"{session.profile.name if session.profile else 'none'}  ·  engine {rpm}  ·  "
                            f"{battery}{security}  ·  {time.strftime('%H:%M:%S')}")
