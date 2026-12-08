# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Special Functions page: ECM speedometer calibration, idle speed, configuration bits, TPS reset, AFV reset, clear
adaptations, and the guided ABS procedures (front / rear bleed, complete installation) in a step-by-step dialog with
live brake-pressure gates.

Every function runs at once when its button is pressed; each one returns the module to its default session when it
finishes. The procedure dialog follows the ESP32 tool's popup: Continue / Yes / No per step, press / release steps
advance by themselves once the brake pressure is confirmed, and the pump step counts the ABS pump pulses. Closing the
dialog, disconnecting or closing the app stops the procedure and returns the ABS to its default session.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QGridLayout, QHBoxLayout, QProgressBar, QPushButton, QSpinBox, QVBoxLayout,
                               QWidget)

from .. import procedure as procedures
from ..procedure import PressureGate, Procedure, Prompt, PumpWatch
from ..special import EcmSpecial, SpecialRefused, suggest_speedo_cal
from . import theme
from .pages import Page
from .widgets import Card, button, label, run_in_background

LIVE_MS = 500                  # the web UI's live-pressure poll

BLEED_CHECKLIST = (
    "Before a bleed: the bike on a stand, wheels off the ground, engine off, ignition on and a fully charged "
    "battery. An ABS bleed is needed any time a hydraulic brake connection was loosened or replaced (master "
    "cylinders, ABS module, calipers, hydraulic brake switch, any brake line). Do a manual hydraulic bleed of the "
    "circuit first, keep the ignition on for the whole procedure and leave 30 s between repeats.")


def _busy_message(prompt: str) -> str:
    p = prompt.lower()
    if "pump" in p:
        return "Starting the ABS pump..."
    if "apply and hold" in p:
        return "Bleeding the circuit - cycling the ABS valves. Keep holding the brake."
    if "firmness" in p:
        return "Reading brake pressure..."
    return "Working..."


class SpecialFunctionsPage(Page):
    title = "Special Functions"
    subtitle = ("Service routines: ECM speedometer calibration, idle speed, engine configuration, TPS / air-fuel "
                "value resets, and the guided ABS bleed with live brake-pressure feedback.")
    needs_connection = True

    def __init__(self, win):
        super().__init__(win)
        self.ecm: EcmSpecial | None = None
        self.dialog: ProcedureDialog | None = None

        # ---- ECM ----------------------------------------------------------------------------------------------
        card = Card("Engine (ECM)")
        row = QHBoxLayout()
        self.ecm_btn = button("Read ECM", "primary", "Read the calibration ID and show the functions it has")
        self.ecm_btn.clicked.connect(self.identify)
        row.addWidget(self.ecm_btn)
        self.ecm_status = label("Connect, then Read ECM.", "muted", wrap=True)
        row.addWidget(self.ecm_status, 1)
        card.body.addLayout(row)
        self.content.addWidget(card)

        speedo = Card("Speedometer calibration")
        speedo.body.addWidget(label(
            "For a changed primary / secondary ratio, gearbox or wheel size. Ride at a steady speed, note what the "
            "speedometer shows and the real (GPS) speed, and the suggested value is current × GPS ÷ speedometer - "
            "an estimate (the database has no formula). Check against GPS afterwards.", "muted", wrap=True))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        self.speedo_value = label("Current value: not read", "h2")
        self.speedo_read_btn = button("Read")
        self.speedo_read_btn.clicked.connect(self.read_speedo)
        grid.addWidget(self.speedo_value, 0, 0, 1, 3)
        grid.addWidget(self.speedo_read_btn, 0, 3)
        self.speedo_shown = self._spin(0, 400, 0)
        self.speedo_gps = self._spin(0, 400, 0)
        self.speedo_new = self._spin(500, 5000, 500)
        for spin in (self.speedo_shown, self.speedo_gps):
            spin.valueChanged.connect(self._suggest)
        grid.addWidget(label("Speedometer showed", "muted"), 1, 0)
        grid.addWidget(self.speedo_shown, 1, 1)
        grid.addWidget(label("Real speed (GPS)", "muted"), 1, 2)
        grid.addWidget(self.speedo_gps, 1, 3)
        grid.addWidget(label("New value", "muted"), 2, 0)
        grid.addWidget(self.speedo_new, 2, 1)
        self.speedo_write_btn = button("Write", "primary", "Write the new value (500..5000) and read it back")
        self.speedo_write_btn.clicked.connect(self.write_speedo)
        grid.addWidget(self.speedo_write_btn, 2, 3)
        self.speedo_hint = label("", "muted")
        grid.addWidget(self.speedo_hint, 3, 0, 1, 4)
        speedo.body.addLayout(grid)
        self.content.addWidget(speedo)

        idle = Card("Idle speed")
        idle.body.addWidget(label("Changes the engine's target idle speed (592..2000 rpm, in steps of 8). Only with the "
                                  "engine running and warm.", "muted", wrap=True))
        row = QHBoxLayout()
        self.idle_value = label("Current idle: not read", "h2")
        row.addWidget(self.idle_value, 1)
        self.idle_read_btn = button("Read")
        self.idle_read_btn.clicked.connect(self.read_idle)
        row.addWidget(self.idle_read_btn)
        self.idle_new = self._spin(592, 2000, 1000)
        self.idle_new.setSingleStep(8)
        self.idle_new.setSuffix(" rpm")
        row.addWidget(self.idle_new)
        self.idle_write_btn = button("Write", "primary", "Write the new idle speed (engine running) and read it back")
        self.idle_write_btn.clicked.connect(self.write_idle)
        row.addWidget(self.idle_write_btn)
        idle.body.addLayout(row)
        self.content.addWidget(idle)

        self.cfg_card = Card("Engine configuration")
        self.cfg_card.body.addWidget(label(
            "Fitted equipment the ECM is told about (exhaust actuator, compression release, side stand switch...). "
            "The whole configuration block is saved before the first change, every change is read back and "
            "verified, and Restore original puts the saved block back. Cycle the ignition to apply.", "muted",
            wrap=True))
        self.cfg_grid = QGridLayout()
        self.cfg_grid.setHorizontalSpacing(14)
        self.cfg_grid.setColumnStretch(0, 1)
        self.cfg_card.body.addLayout(self.cfg_grid)
        self.cfg_rows: dict[str, tuple] = {}
        row = QHBoxLayout()
        self.cfg_read_btn = button("Read all", tooltip="Read the configuration block")
        self.cfg_read_btn.clicked.connect(self.read_cfg)
        row.addWidget(self.cfg_read_btn)
        self.cfg_restore_btn = button("Restore original", tooltip="Write back the block saved before the first change")
        self.cfg_restore_btn.clicked.connect(self.restore_cfg)
        row.addWidget(self.cfg_restore_btn)
        row.addStretch(1)
        self.cfg_card.body.addLayout(row)
        self.content.addWidget(self.cfg_card)

        resets = Card("Resets")
        self.reset_buttons: dict[str, QPushButton] = {}
        for key, name, text, run in (
                ("tps", "TPS reset / throttle relearn", "Then cycle the ignition and let the ECM relearn idle.",
                 self.tps_reset),
                ("afv", "Air-fuel value (AFV) reset", "Clears the learned fuel trims; they are relearned while riding. "
                 "Takes about 10 s - keep the ignition on.", self.afv_reset),
                ("adapt", "Clear adaptations", "Also clears the ECM's trouble codes. Attempt a normal start once "
                 "afterwards; the engine may start and stall while relearning.", self.clear_adaptations)):
            row = QHBoxLayout()
            row.addWidget(label(f"<b>{name}</b><br><span style='color:{theme.MUTED}'>{text}</span>", wrap=True), 1)
            btn = button("Run", "primary")
            btn.clicked.connect(run)
            row.addWidget(btn)
            self.reset_buttons[key] = btn
            resets.body.addLayout(row)
        self.content.addWidget(resets)

        # ---- ABS ----------------------------------------------------------------------------------------------
        abs_card = Card("ABS guided procedures")
        abs_card.body.addWidget(label(BLEED_CHECKLIST, "muted", wrap=True))
        self.proc_buttons: dict[str, QPushButton] = {}
        for proc in procedures.procedures():
            row = QHBoxLayout()
            row.addWidget(label(f"<b>{proc.name}</b><br><span style='color:{theme.MUTED}'>{proc.desc}</span>",
                                wrap=True), 1)
            btn = button("Start", "primary")
            btn.clicked.connect(lambda _=False, i=proc.id: self.start_procedure(i))
            row.addWidget(btn)
            self.proc_buttons[proc.id] = btn
            abs_card.body.addLayout(row)
        self.content.addWidget(abs_card)
        self.finish()
        self.update_state(False, False)

    @staticmethod
    def _spin(lo: int, hi: int, value: int) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(lo, hi)
        spin.setValue(value)
        spin.setMinimumWidth(110)
        return spin

    # ---- state -----------------------------------------------------------------------------------------------
    def update_state(self, connected: bool, busy: bool) -> None:
        if not connected:
            self.ecm = None
            if self.dialog is not None:
                self.dialog.stop("disconnected", wait=True)
        free = connected and not busy
        self.ecm_btn.setEnabled(free)
        has = (lambda t: self.ecm is not None and self.ecm.profile.first(t) is not None)
        for btn in (self.speedo_read_btn, self.speedo_write_btn):
            btn.setEnabled(free and has("speedo"))
        for btn in (self.idle_read_btn, self.idle_write_btn):
            btn.setEnabled(free and has("idle"))
        self.cfg_read_btn.setEnabled(free and bool(self.cfg_rows))
        self.cfg_restore_btn.setEnabled(free and self.ecm is not None and self.ecm.cfg_backup is not None)
        for _, _, combo, apply_btn in self.cfg_rows.values():
            apply_btn.setEnabled(free and combo.isEnabled())
        self.reset_buttons["tps"].setEnabled(free and self.ecm is not None)
        self.reset_buttons["adapt"].setEnabled(free and self.ecm is not None)
        self.reset_buttons["afv"].setEnabled(free and has("reset"))
        for btn in self.proc_buttons.values():
            btn.setEnabled(free)

    def _ecm_task(self, title: str, fn, done) -> None:
        def run():
            try:
                return fn()
            except SpecialRefused as exc:
                return exc

        def finished(result):
            if isinstance(result, SpecialRefused):
                self.ecm_status.setText(str(result))
                self.win.log(str(result), "warn")
                return
            done(result)

        self.win.run_task(title, run, finished)

    # ---- ECM ---------------------------------------------------------------------------------------------------
    def identify(self) -> None:
        conn = self.win.conn
        if conn is None:
            return
        ecm = EcmSpecial(conn.client)

        def done(profile):
            self.ecm = ecm
            reset = profile.first("reset")
            self.ecm_status.setText(f"Calibration {ecm.ident or '(not read)'}  ·  function set {profile.name}"
                                    + ("" if reset else "  ·  no AFV reset for this calibration"))
            self.win.log(f"ECM {ecm.ident or '(no calibration ID)'}: {ecm.message}", "ok")
            self._build_cfg_rows()
            self.update_state(self.win.conn is not None, self.win.busy or self.win.streaming is not None)
            if profile.first("speedo"):
                self.read_speedo()

        self._ecm_task("Reading the ECM", ecm.identify, done)

    def read_speedo(self) -> None:
        ecm = self.ecm
        if ecm is None:
            return

        def done(value):
            self.speedo_value.setText(f"Current value: {value}")
            self.speedo_new.setValue(value)
            self._suggest()
            self.win.log(ecm.message, "ok")

        self._ecm_task("Reading the speedometer calibration", ecm.read_speedo_cal, done)

    def _current_speedo(self) -> int | None:
        text = self.speedo_value.text().rpartition(" ")[2]
        return int(text) if text.isdigit() else None

    def _suggest(self) -> None:
        current, shown, gps = self._current_speedo(), self.speedo_shown.value(), self.speedo_gps.value()
        if current and shown and gps:
            value = suggest_speedo_cal(current, shown, gps)
            self.speedo_new.setValue(value)
            self.speedo_hint.setText(f"Suggested: {value} ({current} × {gps} ÷ {shown})")
        else:
            self.speedo_hint.setText("Enter both speeds for a suggestion.")

    def write_speedo(self) -> None:
        ecm, value = self.ecm, self.speedo_new.value()
        if ecm is None:
            return

        def done(reported):
            if reported is not None:
                self.speedo_value.setText(f"Current value: {reported}")
            self.ecm_status.setText(ecm.message)
            self.win.log(ecm.message, "ok")

        self._ecm_task("Writing the speedometer calibration", lambda: ecm.write_speedo_cal(value), done)

    # ---- idle speed / configuration bits -----------------------------------------------------------------------
    def _refresh(self) -> None:
        self.update_state(self.win.conn is not None, self.win.busy or self.win.streaming is not None)

    def read_idle(self) -> None:
        ecm = self.ecm
        if ecm is None:
            return

        def done(value):
            self.idle_value.setText(f"Current idle: {value} rpm")
            self.idle_new.setValue(value)
            self.win.log(ecm.message, "ok")
        self._ecm_task("Reading the idle speed", ecm.read_idle, done)

    def write_idle(self) -> None:
        ecm, value = self.ecm, self.idle_new.value()
        if ecm is None:
            return

        def done(reported):
            if reported is not None:
                self.idle_value.setText(f"Current idle: {reported} rpm")
            self._report(ecm.message)
        self._ecm_task("Writing the idle speed", lambda: ecm.write_idle(value), done)

    def _build_cfg_rows(self) -> None:
        while self.cfg_grid.count():
            widget = self.cfg_grid.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self.cfg_rows = {}
        kinds = self.ecm.cfg_kinds() if self.ecm is not None else []
        if not kinds:
            self.cfg_grid.addWidget(label("No configuration bits for this calibration.", "muted"), 0, 0)
            return
        for r, kind in enumerate(kinds):
            title = label(f"<b>{kind.name}</b>")
            title.setToolTip(kind.desc + (f"\n\n{kind.note}" if kind.note else ""))
            state = label("not read", "muted")
            combo = QComboBox()
            combo.addItems(["Disabled", "Enabled"])
            combo.setEnabled(False)
            apply_btn = button("Apply", "primary", "Write, read back and verify (cycle the ignition to apply)")
            apply_btn.clicked.connect(lambda _=False, k=kind.key: self.write_cfgbit(k))
            for col, widget in enumerate((title, state, combo, apply_btn)):
                self.cfg_grid.addWidget(widget, r, col)
            self.cfg_rows[kind.key] = (title, state, combo, apply_btn)

    def _show_cfg(self, states: dict) -> None:
        for key, st in states.items():
            _, state, combo, _ = self.cfg_rows[key]
            if isinstance(st, SpecialRefused):
                state.setText(f"<span style='color:{theme.MUTED}'>not available</span>")
                state.setToolTip(str(st))
                continue
            color = theme.WARN if st.changed else theme.TEXT
            state.setText(f"<span style='color:{color}'>{'Enabled' if st.enabled else 'Disabled'}</span>"
                          + (" (changed)" if st.changed else ""))
            combo.setCurrentIndex(1 if st.enabled else 0)
            combo.setEnabled(True)

    def _read_states(self, ecm: EcmSpecial) -> dict:
        states = {}
        for key in self.cfg_rows:
            try:
                states[key] = ecm.read_cfgbit(key)
            except SpecialRefused as exc:
                states[key] = exc
        return states

    def read_cfg(self) -> None:
        ecm = self.ecm
        if ecm is None:
            return

        def done(states):
            self._show_cfg(states)
            self.win.log(f"ECM configuration read ({len(states)} items)", "ok")
            self._refresh()
        self._ecm_task("Reading the ECM configuration", lambda: self._read_states(ecm), done)

    def write_cfgbit(self, key: str) -> None:
        ecm = self.ecm
        if ecm is None:
            return
        enable = self.cfg_rows[key][2].currentIndex() == 1

        def run():
            message = ecm.write_cfgbit(key, enable)
            return message, self._read_states(ecm)

        def done(result):
            message, states = result
            self._show_cfg(states)
            self._report(message)
            self._refresh()
        self._ecm_task("Writing the ECM configuration", run, done)

    def restore_cfg(self) -> None:
        ecm = self.ecm
        if ecm is None:
            return

        def run():
            message = ecm.restore_cfg()
            return message, self._read_states(ecm)

        def done(result):
            message, states = result
            self._show_cfg(states)
            self._report(message)
        self._ecm_task("Restoring the ECM configuration", run, done)

    def _report(self, message: str) -> None:
        self.ecm_status.setText(message)
        self.win.log(message, "ok")

    def tps_reset(self) -> None:
        if self.ecm is not None:
            self._ecm_task("TPS reset", self.ecm.tps_reset, self._report)

    def clear_adaptations(self) -> None:
        if self.ecm is not None:
            self._ecm_task("Clearing adaptations", self.ecm.clear_adaptations, self._report)

    def afv_reset(self) -> None:
        ecm = self.ecm
        if ecm is None:
            return

        def run():
            ecm.afv_reset()
            messages = [ecm.message]
            while ecm.busy:                       # keep-alive until the reset time is over, then default session
                messages += ecm.tick()
                time.sleep(0.2)
            return messages[-1]

        self._ecm_task("Air-fuel value reset (keep the ignition on)", run, self._report)

    # ---- ABS procedures ---------------------------------------------------------------------------------------
    def start_procedure(self, proc_id: str) -> None:
        conn = self.win.conn
        if conn is None or self.dialog is not None or self.win.busy or self.win.streaming:
            return
        self.dialog = ProcedureDialog(self, Procedure(conn.client, proc_id), conn.ride)
        self.win.set_streaming(f"ABS procedure  ·  {self.dialog.proc.proc.name}")
        self.dialog.finished.connect(self._procedure_closed)
        self.dialog.open()
        self.dialog.begin()

    def close_procedure(self, reason: str) -> None:
        """Stop a running procedure now (disconnect / exit)."""
        if self.dialog is not None:
            self.dialog.stop(reason, wait=True)

    def _procedure_closed(self) -> None:
        if self.dialog is not None:
            self.dialog.stop("dialog closed", wait=True)
            self.dialog = None
        self.win.set_streaming(None)


class ProcedureDialog(QDialog):
    """The step-by-step popup. Every bike request runs on a worker thread, one at a time."""

    def __init__(self, page: SpecialFunctionsPage, proc: Procedure, ride=None):
        super().__init__(page)
        self.page, self.win, self.proc, self.ride = page, page.win, proc, ride
        self.prompt: Prompt | None = None
        self.in_flight = None
        self._generation = 0                         # bumped by a forced stop: late results are ignored
        self.gate: PressureGate | None = None
        self.watch: PumpWatch | None = None
        self._logged = 0
        self.setWindowTitle(proc.proc.name)
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        self.title = label(proc.proc.name, "h2")
        self.stage = label("", "muted")
        self.message = label("", wrap=True)
        self.message.setStyleSheet("font-size: 11.5pt;")
        self.telem = label("", "muted", wrap=True)
        self.telem.setMinimumHeight(118)               # room for the pump monitor's five lines
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 100)
        self.bar.hide()
        for w in (self.title, self.stage, self.message, self.telem, self.bar):
            layout.addWidget(w)

        self.sim_row = QWidget()                     # simulated bike: work the brake by hand
        sim = QHBoxLayout(self.sim_row)
        sim.setContentsMargins(0, 0, 0, 0)
        sim.addWidget(label(f"Simulated bike - {'rear brake pedal' if proc.rear else 'front brake lever'}:",
                            "muted"))
        self.hold_btn = button("Hold brake")
        self.hold_btn.setCheckable(True)
        self.hold_btn.toggled.connect(self._sim_hold)
        self.pump_btn = button("Pump brake")
        self.pump_btn.setCheckable(True)
        self.pump_btn.toggled.connect(self._sim_pump)
        sim.addWidget(self.hold_btn)
        sim.addWidget(self.pump_btn)
        sim.addStretch(1)
        self.sim_row.setVisible(ride is not None)
        layout.addWidget(self.sim_row)

        self.buttons = QHBoxLayout()
        layout.addLayout(self.buttons)
        self.button_widgets: dict[str, QPushButton] = {}
        self.timer = QTimer(self)
        self.timer.setInterval(LIVE_MS)
        self.timer.timeout.connect(self._tick)

    # ---- simulated brake --------------------------------------------------------------------------------------
    def _sim_hold(self, on: bool) -> None:
        if self.ride is not None:
            setattr(self.ride, "rear_brake" if self.proc.rear else "front_brake", 1.0 if on else 0.0)

    def _sim_pump(self, on: bool) -> None:
        if self.ride is not None:
            self.ride.brake_pumping = on

    # ---- running ----------------------------------------------------------------------------------------------
    def begin(self) -> None:
        self._busy("Starting...")
        self._run(self.proc.start, self.show_prompt)

    def _run(self, fn, done) -> None:
        generation = self._generation

        def finished(result):
            if generation != self._generation:
                return
            self.in_flight = None
            self._flush_log()
            done(result)

        def failed(exc):
            if generation != self._generation:
                return
            self.in_flight = None
            self._flush_log()
            self.win.log(f"Procedure: {exc}", "error")
            self.show_prompt(Prompt("abort", f"Stopped: {exc}"))

        self.in_flight = run_in_background(fn, finished, failed)

    def _flush_log(self) -> None:
        for line in self.proc.log[self._logged:]:
            self.win.log(line)
        self._logged = len(self.proc.log)

    def _busy(self, text: str) -> None:
        self.message.setText(text)
        for btn in self.button_widgets.values():
            btn.setEnabled(False)

    def _set_buttons(self, specs) -> None:
        while self.buttons.count():
            item = self.buttons.takeAt(0)
            if item.widget() is not None:
                item.widget().setParent(None)
        self.button_widgets = {}
        self.buttons.addStretch(1)
        for key, text, kind, fn in specs:
            btn = button(text, kind)
            btn.clicked.connect(fn)
            self.buttons.addWidget(btn)
            self.button_widgets[key] = btn

    def show_prompt(self, prompt: Prompt) -> None:
        self.prompt = prompt
        self.gate = PressureGate(prompt.gate) if prompt.gate in ("press", "release") else None
        self.watch = PumpWatch() if prompt.gate == "pumpwait" else None
        self.message.setText(prompt.text)
        self.telem.setText("")
        self.bar.setVisible(self.gate is not None)
        self.bar.setValue(0)
        if prompt.finished:
            self.timer.stop()
            self.title.setStyleSheet(f"color: {theme.BAD if prompt.kind == 'abort' else theme.GOOD};")
            self.stage.setText("Stopped" if prompt.kind == "abort" else "Complete")
            self.win.log(prompt.text, "warn" if prompt.kind == "abort" else "ok")
            self.hold_btn.setChecked(False)
            self.pump_btn.setChecked(False)
            self._set_buttons([("ok", "OK", "primary", self.accept)])
            return
        self.stage.setText(f"Step {prompt.stage + 1} of {prompt.total}")
        if prompt.gate == "pumpwait":
            self._set_buttons([("cancel", "Cancel", "danger", self.cancel),
                               ("continue", "Continue", "primary", lambda: self.advance(True))])
            self.button_widgets["continue"].setEnabled(False)
        elif prompt.gate:
            self._set_buttons([("cancel", "Cancel", "danger", self.cancel)])     # advances by itself
        elif prompt.question:
            self._set_buttons([("no", "No", None, lambda: self.advance(False)),
                               ("yes", "Yes", "primary", lambda: self.advance(True))])
        else:
            self._set_buttons([("cancel", "Cancel", "danger", self.cancel),
                               ("continue", "Continue", "primary", lambda: self.advance(True))])
        self.timer.start()
        self._tick()

    def advance(self, yes: bool) -> None:
        prompt = self.prompt
        if prompt is None or prompt.finished:
            return
        self.timer.stop()
        self.prompt = None                                   # answered: no second answer, no more live reads
        self._busy("Stopping the ABS pump..." if prompt.gate == "pumpwait" else _busy_message(prompt.text))
        self._when_idle(lambda: self._run(lambda: self.proc.answer(yes), self.show_prompt))

    def _when_idle(self, fn) -> None:
        """Run `fn` once the request in flight (a live read / keep-alive) has finished."""
        if self.in_flight is not None:
            QTimer.singleShot(30, lambda: self._when_idle(fn))
        else:
            fn()

    def cancel(self) -> None:
        if self.prompt is not None and not self.prompt.finished:
            self.stop("operator stop")

    def stop(self, reason: str, wait: bool = False) -> None:
        """Abort (back to the default session). `wait`: finish synchronously (dialog closed / disconnect)."""
        self.timer.stop()
        if not self.proc.active:
            return
        if wait:
            if self.in_flight is not None:
                QThreadPool.globalInstance().waitForDone(5000)
                self.in_flight = None
            self._generation += 1
            self.show_prompt(self.proc.abort(reason))
            self._flush_log()
            return
        self.prompt = None
        self._busy("Stopping...")
        self._when_idle(lambda: self._run(lambda: self.proc.abort(reason), self.show_prompt))

    def _tick(self) -> None:
        prompt = self.prompt
        if self.in_flight is not None or prompt is None or prompt.finished:
            return
        if not prompt.gate:
            self._run(self.proc.tick, lambda _r: None)                  # keep the session open meanwhile
            return
        self._run(self.proc.live, self._show_live)

    def _show_live(self, live: procedures.Live) -> None:
        prompt = self.prompt
        if prompt is None or prompt.finished or not prompt.gate:
            return
        kpa = live.mc_kpa
        if self.watch is not None:
            self.watch.update(kpa, live.pump)
            w = self.watch
            state = ("<span style='color:%s;font-weight:700'>%s</span>" %
                     ((theme.GOOD, "✓ Pumping OK") if w.pumping else (theme.WARN, "⚠ Please keep pumping")))
            done = (f"<span style='color:{theme.GOOD};font-weight:700'>✓ Pump cycle complete - press Continue."
                    f"</span>" if w.complete else f"Waiting for the ABS pump to finish its {procedures.PUMP_PULSES} "
                    f"pulses...")
            elapsed = int(w.elapsed)
            self.telem.setText(f"{state}<br>{done}<br><br>Elapsed {elapsed // 60:02d}:{elapsed % 60:02d}<br>"
                               f"Brake pressure: {f'{kpa:.0f} kPa' if kpa is not None else 'reading...'}<br>"
                               f"ABS pump: {w.pump_text()}")
            if "continue" in self.button_widgets:
                self.button_widgets["continue"].setEnabled(w.complete)
            if w.timed_out:
                self.advance(True)                                       # safety cap
            return
        gate = self.gate
        gate.update(kpa)
        self.telem.setText(gate.hint(kpa))
        self.bar.setValue(int(gate.progress * 100))
        if gate.done:
            self.advance(True)

    def reject(self) -> None:                                            # Esc / window close
        self.stop("dialog closed", wait=True)
        super().reject()
