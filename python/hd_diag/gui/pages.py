# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The GUI's pages. Working: Connection, Modules, ECU Info, Trouble Codes, Settings. Placeholders (clearly marked):
Live Data, Output Tests, Special Functions, Security & Key Fobs - their features arrive in later phases."""
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QMessageBox, QScrollArea,
                               QVBoxLayout, QWidget)

from .. import __version__, tables
from ..connection import ADAPTERS, adapter_choice, serial_ports
from ..dtc import lookup_description
from ..ecu_info import read_ecu_info, read_vehicle
from ..scan import scan
from . import theme
from .widgets import Card, button, label, make_table, page_header, set_rows

if TYPE_CHECKING:
    from .main_window import MainWindow

# Shown before any PIN / key-fob function (Phase 5) - must be accepted every time.
SECURITY_DISCLAIMER = ("Only use this on a motorcycle you legally own or have the owner's direct consent to work on. "
                       "By clicking Accept you take full legal responsibility for its use.")


class Page(QWidget):
    """Base page: a scrollable column with a header. Subclasses fill `self.content`."""

    title = ""
    subtitle = ""
    badge = ""
    needs_connection = False

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self.action_buttons: list = []          # disabled while busy / disconnected
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        holder = QWidget()
        holder.setObjectName("root")
        self.content = QVBoxLayout(holder)
        self.content.setContentsMargins(28, 22, 28, 22)
        self.content.setSpacing(16)
        self.content.addWidget(page_header(self.title, self.subtitle, self.badge))
        scroll.setWidget(holder)
        outer.addWidget(scroll)

    def finish(self) -> None:
        self.content.addStretch(1)

    def update_state(self, connected: bool, busy: bool) -> None:
        for btn in self.action_buttons:
            btn.setEnabled((connected or not self.needs_connection) and not busy)

    def on_shown(self) -> None:
        """Called when the page becomes visible."""


def module_combo(include_all: bool = False) -> QComboBox:
    combo = QComboBox()
    if include_all:
        combo.addItem("All modules that answer", "all")
    for m in tables.modules():
        combo.addItem(f"{m.name} - {m.description}", m.name)
    return combo


# ---- Connection ------------------------------------------------------------------------------------------------
class ConnectionPage(Page):
    title = "Connection"
    subtitle = "Choose your adapter and connect. Bike on a stand, ignition ON, engine off."

    def __init__(self, win):
        super().__init__(win)
        card = Card("Adapter")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        self.adapter = QComboBox()
        for a in ADAPTERS:
            self.adapter.addItem(a.label, a.key)
        self.port = QComboBox()
        self.port.setEditable(True)
        self.port.setMinimumWidth(260)
        self.refresh = button("Refresh ports")
        self.hint = label("", "muted", wrap=True)
        self.log_to_file = QCheckBox("Record the adapter conversation to obdlink.log (helps with first real runs)")
        grid.addWidget(label("Adapter"), 0, 0)
        grid.addWidget(self.adapter, 0, 1, 1, 2)
        self.port_label = label("Port")
        grid.addWidget(self.port_label, 1, 0)
        grid.addWidget(self.port, 1, 1)
        grid.addWidget(self.refresh, 1, 2)
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        card.body.addWidget(self.hint)
        card.body.addWidget(self.log_to_file)
        row = QHBoxLayout()
        self.connect_btn = button("Connect", "primary")
        self.disconnect_btn = button("Disconnect")
        row.addWidget(self.connect_btn)
        row.addWidget(self.disconnect_btn)
        row.addStretch(1)
        card.body.addLayout(row)
        self.content.addWidget(card)

        self.info_card = Card("Connected adapter")
        self.info_text = label("Not connected.", "muted", wrap=True)
        self.info_card.body.addWidget(self.info_text)
        self.content.addWidget(self.info_card)

        notice = Card(role="notice")
        notice.body.addWidget(label("Wiring", "h2"))
        notice.body.addWidget(label(
            "Laptop -> adapter -> OBD2-to-Harley cable -> the bike's 6-pin diagnostic connector (2014+ CAN bikes). "
            "USB-CAN adapters: CAN-H to OBD2 pin 6, CAN-L to pin 14, GND to pin 5, termination resistor off. "
            "This version only reads from the bike - clearing trouble codes is the only change it can make.",
            wrap=True))
        self.content.addWidget(notice)
        self.finish()

        self.adapter.currentIndexChanged.connect(self._adapter_changed)
        self.refresh.clicked.connect(self.refresh_ports)
        self.connect_btn.clicked.connect(self._connect)
        self.disconnect_btn.clicked.connect(self.win.disconnect)
        self.refresh_ports()
        self._adapter_changed()

    def refresh_ports(self) -> None:
        current = self.port.currentText()
        self.port.clear()
        for device, description in serial_ports():
            self.port.addItem(f"{device}  ({description})", device)
        if current:
            self.port.setEditText(current)

    def _adapter_changed(self) -> None:
        choice = adapter_choice(self.adapter.currentData())
        self.hint.setText(choice.hint)
        for widget in (self.port_label, self.port, self.refresh):
            widget.setVisible(choice.needs_port)
        self.log_to_file.setVisible(choice.key == "obdlink")

    def selected_port(self) -> str | None:
        data = self.port.currentData()
        text = self.port.currentText().split("  (")[0].strip()
        return data if data and self.port.currentText().startswith(str(data)) else (text or None)

    def _connect(self) -> None:
        key = self.adapter.currentData()
        self.win.connect_adapter(key, port=self.selected_port(),
                                 serial_log="obdlink.log" if key == "obdlink" and self.log_to_file.isChecked() else None)

    def update_state(self, connected, busy):
        self.connect_btn.setEnabled(not connected and not busy)
        self.disconnect_btn.setEnabled(connected and not busy)
        self.adapter.setEnabled(not connected and not busy)
        conn = self.win.conn
        if conn is None:
            self.info_text.setText("Not connected.")
            return
        lines = [f"<b>{conn.description}</b>"]
        if conn.info:
            info = conn.info
            lines += [f"Device: {info.device or '-'}", f"STN chip: {info.stn_id or 'not an STN chip'}",
                      f"ELM ID: {info.elm_id or '-'}", f"Bike battery voltage: {info.voltage or '-'}"]
        lines.append("Next: open <b>Modules</b> and press Scan.")
        self.info_text.setText("<br>".join(lines))


# ---- Modules (scan) ----------------------------------------------------------------------------------------------
class ModulesPage(Page):
    title = "Modules"
    subtitle = "Find which modules answer on the bike's CAN bus. Double-click a module to read its ECU information."
    needs_connection = True

    def __init__(self, win):
        super().__init__(win)
        row = QHBoxLayout()
        self.scan_btn = button("Scan", "primary")
        self.with_dtcs = QCheckBox("Also read trouble codes")
        self.with_dtcs.setChecked(True)
        row.addWidget(self.scan_btn)
        row.addWidget(self.with_dtcs)
        row.addStretch(1)
        self.summary = label("", "muted")
        row.addWidget(self.summary)
        self.content.addLayout(row)
        self.table = make_table(["Module", "CAN ID", "Description", "Status", "Trouble codes"], stretch_column=2)
        self.table.setMinimumHeight(340)
        self.content.addWidget(self.table)
        self.finish()
        self.action_buttons = [self.scan_btn]
        self.scan_btn.clicked.connect(self.run_scan)
        self.table.cellDoubleClicked.connect(self._open_info)
        self._results = []

    def run_scan(self) -> None:
        with_dtcs = self.with_dtcs.isChecked()
        self.win.run_task("Scanning modules", lambda: scan(self.win.conn.client, with_dtcs=with_dtcs), self._show)

    def _show(self, results) -> None:
        self._results = results
        rows, colors = [], {}
        for r_index, r in enumerate(results):
            status = "Answers" if r.present else "No answer"
            if not r.present:
                codes = ""
            elif r.error:
                codes = "could not read"
            elif r.dtcs is None:
                codes = "-"
            else:
                codes = "none" if not r.dtcs else f"{len(r.dtcs)}: " + ", ".join(d.code for d in r.dtcs)
            rows.append([r.module.name, f"0x{r.module.request_id:03X}", r.module.description, status, codes])
            colors[(r_index, 3)] = theme.GOOD if r.present else theme.MUTED
            if r.dtcs:
                colors[(r_index, 4)] = theme.ORANGE
        set_rows(self.table, rows, colors)
        found = sum(r.present for r in results)
        self.summary.setText(f"{found} of {len(results)} known modules answered")
        self.win.log(f"Scan: {found} module(s) answered: " + ", ".join(r.module.name for r in results if r.present))

    def _open_info(self, row: int, _col: int) -> None:
        if row < len(self._results) and self._results[row].present:
            self.win.show_ecu_info(self._results[row].module.name)


# ---- ECU information ------------------------------------------------------------------------------------------
class EcuInfoPage(Page):
    title = "ECU Info"
    subtitle = "Identification read from a module: part numbers, software versions, configuration - and the VIN."
    needs_connection = True

    def __init__(self, win):
        super().__init__(win)
        vin_card = Card("Vehicle")
        vin_row = QHBoxLayout()
        self.vin_value = label("VIN not read yet.", "muted", wrap=True)
        self.vin_btn = button("Read VIN")
        vin_row.addWidget(self.vin_value, 1)
        vin_row.addWidget(self.vin_btn)
        vin_card.body.addLayout(vin_row)
        self.content.addWidget(vin_card)

        row = QHBoxLayout()
        self.module = module_combo()
        self.read_btn = button("Read ECU information", "primary")
        row.addWidget(self.module, 1)
        row.addWidget(self.read_btn)
        self.content.addLayout(row)
        self.ident = label("", "muted")
        self.content.addWidget(self.ident)
        self.table = make_table(["Item", "Value", "DID"], stretch_column=1)
        self.table.setMinimumHeight(360)
        self.content.addWidget(self.table)
        self.finish()
        self.action_buttons = [self.read_btn, self.vin_btn]
        self.read_btn.clicked.connect(self.read_info)
        self.vin_btn.clicked.connect(self.read_vin)

    def select_module(self, name: str) -> None:
        index = self.module.findData(name)
        if index >= 0:
            self.module.setCurrentIndex(index)

    def read_info(self) -> None:
        module = tables.module(self.module.currentData())
        self.win.run_task(f"Reading {module.name} information",
                          lambda: read_ecu_info(self.win.conn.client, module), self._show_info)

    def _show_info(self, info) -> None:
        rows, colors = [], {}
        for i, v in enumerate(info.items):
            value = v.value + (f"   (refused: NRC 0x{v.nrc:02X})" if v.nrc else "")
            rows.append([v.label, value, f"0x{v.did:04X}"])
            if not v.got:
                colors[(i, 1)] = theme.MUTED
        set_rows(self.table, rows, colors)
        self.ident.setText(f"{info.module} identified by: {info.identification or '(no answer)'}")
        got = sum(v.got for v in info.items)
        self.win.log(f"{info.module}: {got} of {len(info.items)} information items read")

    def read_vin(self) -> None:
        module = tables.module(self.module.currentData())
        self.win.run_task("Reading the VIN", lambda: read_vehicle(self.win.conn.client, module), self._show_vin)

    def _show_vin(self, result) -> None:
        vin, vehicle = result
        if not vin:
            self.vin_value.setText("VIN not available (no answer from the module or the ECM).")
            return
        text = f"<span style='font-size:13pt; font-weight:700; color:{theme.ORANGE}'>{vin}</span>"
        if vehicle:
            text += (f"<br>{vehicle.manufacturer} {vehicle.model} - model year {vehicle.year or 'unknown'}"
                     f" ({vehicle.range})<br>{vehicle.engine} - {vehicle.type} - built in {vehicle.country or '?'}")
        else:
            text += "<br>Not in the VIN database."
        self.vin_value.setText(text)
        self.vin_value.setProperty("role", None)
        self.vin_value.style().polish(self.vin_value)
        self.win.log(f"VIN {vin}" + (f" - {vehicle.model} {vehicle.year}" if vehicle else ""))


# ---- Trouble codes -----------------------------------------------------------------------------------------------
class DtcPage(Page):
    title = "Trouble Codes"
    subtitle = "Read and clear stored diagnostic trouble codes (DTCs). Look up any code offline below."
    needs_connection = True

    def __init__(self, win):
        super().__init__(win)
        row = QHBoxLayout()
        self.module = module_combo(include_all=True)
        self.mask = QComboBox()
        self.mask.addItem("Failed or confirmed (like the ESP32)", 0x09)
        self.mask.addItem("Everything stored, incl. pending", 0xFF)
        self.read_btn = button("Read codes", "primary")
        self.clear_btn = button("Clear codes...", "danger")
        row.addWidget(self.module, 2)
        row.addWidget(self.mask, 1)
        row.addWidget(self.read_btn)
        row.addWidget(self.clear_btn)
        self.content.addLayout(row)
        self.summary = label("", "muted")
        self.content.addWidget(self.summary)
        self.table = make_table(["Module", "Code", "Status", "Description"], stretch_column=3)
        self.table.setMinimumHeight(300)
        self.content.addWidget(self.table)

        lookup = Card("Look up a code (offline)")
        lrow = QHBoxLayout()
        self.lookup_input = QLineEdit()
        self.lookup_input.setPlaceholderText("e.g. P0107, C1021-00, U0100")
        self.lookup_btn = button("Look up")
        lrow.addWidget(self.lookup_input, 1)
        lrow.addWidget(self.lookup_btn)
        lookup.body.addLayout(lrow)
        self.lookup_result = label(f"{len(tables.dtc_descriptions()):,} codes in the offline database.", "muted",
                                   wrap=True)
        lookup.body.addWidget(self.lookup_result)
        self.content.addWidget(lookup)
        self.finish()
        self.action_buttons = [self.read_btn, self.clear_btn]
        self.read_btn.clicked.connect(self.read_codes)
        self.clear_btn.clicked.connect(self.clear_codes)
        self.lookup_btn.clicked.connect(self.lookup)
        self.lookup_input.returnPressed.connect(self.lookup)
        self.module.currentIndexChanged.connect(lambda: self.update_state(self.win.conn is not None, self.win.busy))

    def update_state(self, connected, busy):
        super().update_state(connected, busy)
        self.clear_btn.setEnabled(connected and not busy and self.module.currentData() != "all")
        self.clear_btn.setToolTip("Clearing works on one module at a time - pick a module." if
                                  self.module.currentData() == "all" else "")

    def read_codes(self) -> None:
        target, mask = self.module.currentData(), self.mask.currentData()

        def work():
            client = self.win.conn.client
            modules = ([r.module for r in scan(client) if r.present] if target == "all" else [tables.module(target)])
            out = []
            for m in modules:
                try:
                    out.append((m.name, client.read_dtcs(m, mask), ""))
                except Exception as exc:
                    out.append((m.name, [], str(exc)))
            return out
        self.win.run_task("Reading trouble codes", work, self._show)

    def _show(self, results) -> None:
        rows, colors = [], {}
        total = 0
        for name, dtcs, error in results:
            if error:
                colors[(len(rows), 3)] = theme.BAD
                rows.append([name, "", "", f"could not read: {error}"])
            elif not dtcs:
                colors[(len(rows), 3)] = theme.MUTED
                rows.append([name, "", "", "No trouble codes stored"])
            for d in dtcs:
                colors[(len(rows), 1)] = theme.ORANGE
                rows.append([name, d.code, d.status_text, d.description])
                total += 1
        set_rows(self.table, rows, colors)
        self.summary.setText(f"{total} trouble code(s) in {len(results)} module(s)")
        self.win.log(f"Trouble codes: {total} found in {len(results)} module(s)")

    def clear_codes(self) -> None:
        module = tables.module(self.module.currentData())
        answer = QMessageBox.warning(
            self, "Clear trouble codes",
            f"Clear ALL stored trouble codes in the {module.name} ({module.description})?\n\n"
            "Write them down first - they help find the cause. Clearing does not fix the fault, "
            "and codes come back if it is still there.",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if answer != QMessageBox.Yes:
            return

        def work():
            client = self.win.conn.client
            client.clear_dtcs(module)
            return [(module.name, client.read_dtcs(module, 0xFF), "")]
        self.win.run_task(f"Clearing {module.name} trouble codes", work, self._after_clear)

    def _after_clear(self, results) -> None:
        self._show(results)
        remaining = len(results[0][1])
        self.win.log(f"{results[0][0]}: codes cleared; {remaining} came back" if remaining
                     else f"{results[0][0]}: codes cleared")

    def lookup(self) -> None:
        code = self.lookup_input.text().strip()
        if code:
            self.lookup_result.setText(f"<b>{code.upper()}</b> - {lookup_description(code)}")


# ---- Placeholders (later phases) -------------------------------------------------------------------------------------
class PlaceholderPage(Page):
    phase = ""
    blurb = ""

    def __init__(self, win):
        super().__init__(win)
        notice = Card(role="notice")
        notice.body.addWidget(label(f"Coming in {self.phase}", "h2"))
        notice.body.addWidget(label(self.blurb, wrap=True))
        self.content.addWidget(notice)
        self.build_preview()
        self.finish()

    def build_preview(self) -> None:
        """Greyed-out preview of the planned layout."""


class LiveDataPage(PlaceholderPage):
    title = "Live Data"
    subtitle = "Real-time values from the engine, ABS and body modules."
    badge = "PLACEHOLDER"
    phase = "Phase 2"
    blurb = ("Live sensor values (the ESP32 tool reads up to 41 from the ECM), with charts, CSV logging and "
             "km/h or mph. The tiles below show the planned layout.")

    def build_preview(self):
        grid = QGridLayout()
        grid.setSpacing(14)
        tiles = [("Engine speed", "rpm"), ("Vehicle speed", "km/h"), ("Battery", "V"), ("Engine temp", "°C"),
                 ("Throttle", "%"), ("MAP", "kPa"), ("Front wheel", "km/h"), ("Rear wheel", "km/h")]
        for i, (name, unit) in enumerate(tiles):
            tile = Card()
            tile.body.addWidget(label(name, "muted"))
            value = label("--")
            value.setStyleSheet(f"font-size: 22pt; font-weight: 800; color: {theme.BORDER};")
            tile.body.addWidget(value)
            tile.body.addWidget(label(unit, "muted"))
            grid.addWidget(tile, i // 4, i % 4)
        self.content.addLayout(grid)
        row = QHBoxLayout()
        for text in ("Start live data", "Record CSV", "Choose values..."):
            btn = button(text)
            btn.setEnabled(False)
            row.addWidget(btn)
        row.addStretch(1)
        self.content.addLayout(row)


class OutputsPage(PlaceholderPage):
    title = "Output Tests"
    subtitle = "Switch outputs on the bike for testing - fans, relays, fuel pump, lamps, ABS pump."
    badge = "PLACEHOLDER"
    phase = "Phase 4"
    blurb = ("Output tests will use every safety rule from the ESP32 tool: a fresh wheel-speed check before anything "
             "switches on (with a warning if speed can't be read), automatic switch-off if this window stops "
             "responding for 4 seconds, a 60-second limit per output, and everything returned to the modules "
             "if the app is closed or crashes.")

    def build_preview(self):
        table = make_table(["Output", "Module", "Type", "State"], stretch_column=0)
        set_rows(table, [["Cooling fan", "ECM", "On / off", "-"], ["Fuel pump", "ECM", "Pulse", "-"],
                         ["Check-engine lamp", "ECM", "On / off", "-"], ["ABS pump motor", "ABS", "Pulse", "-"]])
        table.setEnabled(False)
        table.setMinimumHeight(190)
        self.content.addWidget(table)


class SpecialFunctionsPage(PlaceholderPage):
    title = "Special Functions"
    subtitle = "Service routines per module."
    badge = "PLACEHOLDER"
    phase = "Phases 4 and 5"
    blurb = ("Idle relearn, TPS reset, speedometer calibration, TPMS sensor IDs, configuration options, and the "
             "guided ABS brake bleed with live brake-pressure feedback - as in the ESP32 tool.")


class SecurityPage(PlaceholderPage):
    title = "Security & Key Fobs"
    subtitle = "Read the anti-theft PIN and program key fobs - e.g. a spare fob, or replacing a lost one on a used bike."
    badge = "PLACEHOLDER"
    phase = "Phase 5"
    blurb = "Before any PIN or key-fob function, this disclaimer will have to be accepted:"

    def build_preview(self):
        card = Card()
        card.body.addWidget(label(SECURITY_DISCLAIMER, wrap=True))
        row = QHBoxLayout()
        row.addStretch(1)
        for text, kind in (("Cancel", None), ("Accept", "primary")):
            btn = button(text, kind)
            btn.setEnabled(False)
            row.addWidget(btn)
        card.body.addLayout(row)
        self.content.addWidget(card)
        row = QHBoxLayout()
        for text in ("Read PIN", "Program key fob 1", "Program key fob 2"):
            btn = button(text)
            btn.setEnabled(False)
            row.addWidget(btn)
        row.addStretch(1)
        self.content.addLayout(row)


# ---- Settings / about ------------------------------------------------------------------------------------------------
class SettingsPage(Page):
    title = "Settings"
    subtitle = "Preferences are saved on this computer."

    def __init__(self, win):
        super().__init__(win)
        card = Card("Units")
        self.units = QComboBox()
        self.units.addItem("km/h and km", "metric")
        self.units.addItem("mph and miles", "imperial")
        self.units.setCurrentIndex(max(0, self.units.findData(win.settings.value("units", "metric"))))
        self.units.currentIndexChanged.connect(lambda: win.settings.setValue("units", self.units.currentData()))
        card.body.addWidget(self.units)
        card.body.addWidget(label("Used by Live Data (Phase 2). The modules always report metric.", "muted"))
        self.content.addWidget(card)

        about = Card("About")
        about.body.addWidget(label(
            f"<b>HD Diag ESP32 - laptop app</b> v{__version__}<br>"
            "Free software under GPL-3.0-or-later, without any warranty.<br>"
            "Based on ESP32-HD by Henzulea Daniel. Not affiliated with Harley-Davidson.<br>"
            "Uses python-can, can-isotp, pyserial and Qt (PySide6).", wrap=True))
        self.content.addWidget(about)
        self.finish()
