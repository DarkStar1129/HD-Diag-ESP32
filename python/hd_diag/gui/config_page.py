# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Configuration page: the BCM, instrument cluster and radio option lists, and the hand controls' cruise /
push-to-talk side. Read all shows each option's current value; Apply changes one (read back and verified, the
old value written back if the check fails); Restore puts back the value first read in this session. Options the
firmware marks with a warning ask once before writing."""
from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QMessageBox, QWidget

from ..config import HC_OPTIONS, SPECS, ConfigFunction, ConfigRefused, HandControls, ModuleConfig, profiles
from . import theme
from .pages import Page
from .widgets import Card, button, label

HAND_CONTROLS = "HC"
MODULE_CHOICES = [("BCM", "Body Control Module (BCM)"), ("SPEEDO", "Instrument cluster (speedometer)"),
                  ("RADIO", "Radio (Boom!Box)"), (HAND_CONTROLS, "Hand controls - cruise / push-to-talk side")]


class OptionRow:
    """One option: name, current value, choice, Apply, Restore."""

    def __init__(self, key: str, name: str, desc: str, options: list[str], warn: str):
        self.key, self.name, self.warn = key, name, warn
        self.title = label(f"<b>{name}</b>" + (f" <span style='color:{theme.WARN}'>⚠</span>" if warn else ""))
        self.title.setToolTip(desc + (f"\n\nWarning: {warn}" if warn else ""))
        self.value = label("not read", "muted")
        self.combo = QComboBox()
        self.combo.addItems(options)
        self.combo.setMinimumWidth(220)
        self.combo.setMaximumWidth(420)
        self.apply_btn = button("Apply", "primary", "Write this value, read it back and verify")
        self.restore_btn = button("Restore", tooltip="Put back the value first read in this session")
        self.read = False

    def widgets(self) -> list[QWidget]:
        return [self.title, self.value, self.combo, self.apply_btn, self.restore_btn]


class ConfigurationPage(Page):
    title = "Configuration"
    subtitle = ("Module options: lighting, fitted accessories, cluster units, radio set-up, and which grip has the "
                "cruise switch. Read first; every change is read back and verified.")
    needs_connection = True

    def __init__(self, win):
        super().__init__(win)
        self.cfg: ModuleConfig | None = None
        self.hc: HandControls | None = None
        self.rows: dict[str, OptionRow] = {}

        top = Card("Module")
        row = QHBoxLayout()
        self.module_combo = QComboBox()
        for key, text in MODULE_CHOICES:
            self.module_combo.addItem(text, key)
        self.module_combo.currentIndexChanged.connect(self._module_changed)
        row.addWidget(self.module_combo, 1)
        self.profile_combo = QComboBox()
        self.profile_combo.setToolTip("Option set: chosen automatically from the module's part number")
        self.profile_combo.currentIndexChanged.connect(self._profile_changed)
        row.addWidget(self.profile_combo)
        self.read_btn = button("Read all", "primary", "Identify the module and read every option's current value")
        self.read_btn.clicked.connect(self.read_all)
        row.addWidget(self.read_btn)
        top.body.addLayout(row)
        self.status = label("Connect, choose a module, then Read all.", "muted", wrap=True)
        top.body.addWidget(self.status)
        self.content.addWidget(top)

        self.options_card = Card("Options")
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(8)
        self.grid.setColumnStretch(0, 1)
        self.options_card.body.addLayout(self.grid)
        self.content.addWidget(self.options_card)
        self.finish()
        self._module_changed()

    # ---- building ---------------------------------------------------------------------------------------------
    @property
    def module(self) -> str:
        return self.module_combo.currentData()

    def _module_changed(self) -> None:
        self.cfg = None
        self.hc = None
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        if self.module != HAND_CONTROLS:
            self.profile_combo.addItem("Automatic", None)
            for p in profiles(self.module):
                self.profile_combo.addItem(p.name, p.index)
        self.profile_combo.setVisible(self.module != HAND_CONTROLS and len(profiles(self.module)) > 1)
        self.profile_combo.blockSignals(False)
        self._build_rows()
        self.status.setText("Read all to identify the module and show the current values.")
        self._refresh()

    def _profile_changed(self) -> None:
        if self.cfg is not None:
            self.cfg.set_profile(self.profile_combo.currentData())
            self.status.setText(self.cfg.message + " - read the values again")
        self._build_rows()
        self._refresh()

    def _functions(self) -> list[ConfigFunction]:
        if self.cfg is not None:
            return list(self.cfg.profile.functions)
        index = self.profile_combo.currentData()
        sets = profiles(self.module)
        return list(sets[index if index is not None else 0].functions)

    def _build_rows(self) -> None:
        while self.grid.count():
            widget = self.grid.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self.rows = {}
        if self.module == HAND_CONTROLS:
            self.options_card.title_label.setText("Cruise / push-to-talk side")
            rows = [OptionRow("hc_cruise", "Cruise switch side",
                              "Which grip has the cruise control switch; push-to-talk moves to the other grip. "
                              "Written to both hand controls (LHC and RHC).", list(HC_OPTIONS), "")]
        else:
            self.options_card.title_label.setText(f"{SPECS[self.module].title} options")
            rows = [OptionRow(f.key, f.name, f.desc, [o.text for o in f.options], f.warn) for f in self._functions()]
        for header, col in (("Option", 0), ("Current", 1), ("New value", 2)):
            self.grid.addWidget(label(header, "muted"), 0, col)
        for r, option in enumerate(rows, start=1):
            for col, widget in enumerate(option.widgets()):
                self.grid.addWidget(widget, r, col)
            option.apply_btn.clicked.connect(lambda _=False, k=option.key: self.apply(k))
            option.restore_btn.clicked.connect(lambda _=False, k=option.key: self.restore(k))
            self.rows[option.key] = option

    # ---- state ------------------------------------------------------------------------------------------------
    def update_state(self, connected: bool, busy: bool) -> None:
        if not connected:
            self.cfg = None
            self.hc = None
            for row in self.rows.values():
                row.read = False
        free = connected and not busy
        self.read_btn.setEnabled(free)
        self.module_combo.setEnabled(not busy)
        self.profile_combo.setEnabled(not busy)
        for row in self.rows.values():
            row.apply_btn.setEnabled(free and row.read)
            row.restore_btn.setEnabled(free and row.read)

    def _refresh(self) -> None:
        self.update_state(self.win.conn is not None, self.win.busy or self.win.streaming is not None)

    def _task(self, title: str, fn, done) -> None:
        def run():
            try:
                return fn()
            except ConfigRefused as exc:
                return exc

        def finished(result):
            if isinstance(result, ConfigRefused):
                self.status.setText(str(result))
                self.win.log(str(result), "warn")
            else:
                done(result)
            self._refresh()

        self.win.run_task(title, run, finished)

    def _show(self, key: str, text: str, option: int, changed: bool) -> None:
        row = self.rows.get(key)
        if row is None:
            return
        row.read = True
        color = theme.WARN if changed else theme.TEXT
        row.value.setText(f"<span style='color:{color}'>{text}</span>" + (" (changed)" if changed else ""))
        if option >= 0:
            row.combo.setCurrentIndex(option)

    # ---- actions ----------------------------------------------------------------------------------------------
    def read_all(self) -> None:
        conn = self.win.conn
        if conn is None:
            return
        if self.module == HAND_CONTROLS:
            hc = self.hc or HandControls(conn.client)

            def done(state):
                self.hc = hc
                self._show("hc_cruise", state.text, state.option, state.changed)
                rhc = state.rhc_block.hex(" ").upper() if state.rhc_block is not None else "read failed"
                self.status.setText(f"LHC F1E8 {state.lhc_block.hex(' ').upper()} (selector byte {state.selector})"
                                    f"  ·  RHC F1E8 {rhc}")
                self.win.log(hc.message, "ok")
            self._task("Reading the hand controls", hc.read, done)
            return
        cfg = self.cfg or ModuleConfig(conn.client, self.module)
        manual = self.profile_combo.currentData()

        def run():
            if cfg.ident is None:
                cfg.identify()
            if manual is not None and (not cfg.manual_profile or cfg.profile.index != manual):
                cfg.set_profile(manual)
            states = {}
            for fn in cfg.profile.functions:
                try:
                    states[fn.key] = cfg.read(fn.key)
                except ConfigRefused as exc:
                    states[fn.key] = exc
            return states

        def done(states):
            rebuild = self.cfg is None or [r for r in self.rows] != [f.key for f in cfg.profile.functions]
            self.cfg = cfg
            if rebuild:
                self._build_rows()
            failed = 0
            for key, state in states.items():
                if isinstance(state, ConfigRefused):
                    failed += 1
                    row = self.rows[key]
                    row.value.setText(f"<span style='color:{theme.MUTED}'>not available</span>")
                    row.value.setToolTip(str(state))
                else:
                    self._show(key, state.text, state.option, state.changed)
            text = (f"{cfg.spec.tag} {cfg.ident or '(not identified)'}  ·  option set {cfg.profile.name}  ·  "
                    f"{len(states) - failed} of {len(states)} options read")
            self.status.setText(text)
            self.win.log(text, "ok" if not failed else "warn")
        self._task(f"Reading the {self.module} options", run, done)

    def confirm_warning(self, name: str, choice: str, warn: str) -> bool:
        answer = QMessageBox.warning(self, name, f"{warn}\n\nSet {name} to {choice}?",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return answer == QMessageBox.Yes

    def apply(self, key: str) -> None:
        row = self.rows[key]
        option = row.combo.currentIndex()
        if self.module == HAND_CONTROLS:
            hc = self.hc
            if hc is None:
                return

            def run():
                message = hc.set(option)
                return message, hc.read()

            def done(result):
                message, state = result
                self._show(key, state.text, state.option, state.changed)
                self.status.setText(message)
                self.win.log(message, "ok")
            self._task("Writing the hand controls", run, done)
            return
        cfg = self.cfg
        if cfg is None:
            return
        confirmed = not row.warn or self.confirm_warning(row.name, row.combo.currentText(), row.warn)
        if not confirmed:
            self.status.setText(f"{row.name}: nothing written")
            return

        def done(state):
            self._show(key, state.text, state.option, state.changed)
            self.status.setText(cfg.message)
            self.win.log(cfg.message, "ok")
        self._task(f"Writing {row.name}", lambda: cfg.set(key, option, confirmed=True), done)

    def restore(self, key: str) -> None:
        row = self.rows[key]
        if self.module == HAND_CONTROLS:
            hc = self.hc
            if hc is None:
                return

            def run_hc():
                message = hc.restore()
                return message, hc.read()

            def done_hc(result):
                message, state = result
                self._show(key, state.text, state.option, state.changed)
                self.status.setText(message)
                self.win.log(message, "ok")
            self._task("Restoring the hand controls", run_hc, done_hc)
            return
        cfg = self.cfg
        if cfg is None:
            return

        def run():
            message = cfg.restore(key)
            return message, cfg.read(key)

        def done(result):
            message, state = result
            self._show(key, state.text, state.option, state.changed)
            self.status.setText(message)
            self.win.log(message, "ok")
        self._task(f"Restoring {row.name}", run, done)

