# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Live Data page: tiles for the main values, charts for chosen values, the full list, CSV recording."""
from __future__ import annotations

import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QGridLayout,
                               QHBoxLayout, QListWidget, QListWidgetItem, QSizePolicy, QVBoxLayout, QWidget)

from .. import tables
from ..live import LiveValue, supported_modules, to_display_units
from ..live_session import CsvRecorder, LiveSample, LiveSession
from . import theme
from .pages import Page
from .widgets import Card, button, label, make_table, run_in_background, set_rows

# (module, key, tile title) - a tile shows "--" when its module is not read or the value is not in its layout.
TILES = [("ECM", "engine_speed", "Engine speed"), ("ECM", "vehicle_speed", "Vehicle speed"),
         ("ECM", "battery_voltage", "Battery"), ("ECM", "engine_temperature", "Engine temp"),
         ("ECM", "throttle_position", "Throttle"), ("ECM", "gear_position", "Gear"),
         ("ABS", "front_wheel_speed", "Front wheel"), ("ABS", "rear_wheel_speed", "Rear wheel")]
DEFAULT_CHART = [("ECM", "engine_speed"), ("ECM", "vehicle_speed"), ("ECM", "throttle_position")]
CHART_COLORS = [theme.ORANGE, "#4FA3F7", theme.GOOD, "#C792EA"]
MAX_CHARTS = 4
CHART_SECONDS = 60
INTERVALS = [("4 per second", 0.25), ("2 per second", 0.5), ("1 per second", 1.0), ("Every 2 seconds", 2.0)]


class ChartStrip(QWidget):
    """One value over the last CHART_SECONDS: a line with its own scale, the current reading and min / max."""

    def __init__(self, title: str, color: str):
        super().__init__()
        self.title = title
        self.color = QColor(color)
        self.unit = ""
        self.points: deque[tuple[float, float]] = deque()
        self.setMinimumHeight(84)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def add(self, t: float, value: float | None, unit: str) -> None:
        self.unit = unit
        if value is not None:
            self.points.append((t, value))
        while self.points and self.points[0][0] < t - CHART_SECONDS:
            self.points.popleft()
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.setBrush(QColor(theme.SURFACE))
        p.drawRoundedRect(r, 8, 8)
        text_w = 190
        p.setPen(QColor(theme.MUTED))
        small = QFont(self.font())
        small.setPointSizeF(max(self.font().pointSizeF() - 1, 7))
        p.setFont(small)
        p.drawText(QRectF(r.left() + 12, r.top() + 8, text_w, 18), Qt.AlignLeft, self.title)
        if self.points:
            values = [v for _, v in self.points]
            lo, hi = min(values), max(values)
            big = QFont(self.font())
            big.setPointSizeF(self.font().pointSizeF() + 5)
            big.setBold(True)
            p.setFont(big)
            p.setPen(self.color)
            p.drawText(QRectF(r.left() + 12, r.top() + 26, text_w, 30), Qt.AlignLeft,
                       f"{values[-1]:.{_decimals(values[-1])}f} {self.unit}".strip())
            p.setFont(small)
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(r.left() + 12, r.top() + 58, text_w, 18), Qt.AlignLeft,
                       f"min {lo:.{_decimals(lo)}f}  ·  max {hi:.{_decimals(hi)}f}")
            plot = QRectF(r.left() + text_w + 10, r.top() + 10, r.width() - text_w - 22, r.height() - 20)
            p.setPen(QPen(QColor(theme.BORDER), 1, Qt.DashLine))
            p.drawLine(QPointF(plot.left(), plot.center().y()), QPointF(plot.right(), plot.center().y()))
            if hi - lo < 1e-9:
                lo, hi = lo - 1, hi + 1
            now = self.points[-1][0]
            span = min(CHART_SECONDS, max(10.0, now - self.points[0][0]))   # fill the width until 60 s are in
            path = QPainterPath()
            for i, (t, v) in enumerate(self.points):
                pt = QPointF(plot.right() - (now - t) / span * plot.width(),
                             plot.bottom() - (v - lo) / (hi - lo) * plot.height())
                path.lineTo(pt) if i else path.moveTo(pt)
            p.setPen(QPen(self.color, 2))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        else:
            p.drawText(QRectF(r.left() + 12, r.top() + 30, r.width() - 24, 30), Qt.AlignLeft, "waiting for data")
        p.end()


def _decimals(value: float) -> int:
    return 0 if abs(value) >= 100 else (1 if abs(value) >= 10 else 2)


class ChooseValuesDialog(QDialog):
    """Pick up to MAX_CHARTS values (from the ones the modules are reporting) to chart."""

    def __init__(self, parent, available: list[tuple[str, str, str]], chosen: list[tuple[str, str]]):
        super().__init__(parent)
        self.setWindowTitle("Chart values")
        self.resize(460, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(label(f"Choose up to {MAX_CHARTS} values to chart.", "muted"))
        self.list = QListWidget()
        for module, key, title in available:
            item = QListWidgetItem(f"{module}  ·  {title}")
            item.setData(Qt.UserRole, (module, key))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if (module, key) in chosen else Qt.Unchecked)
            self.list.addItem(item)
        self.list.itemChanged.connect(self._limit)
        lay.addWidget(self.list)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _limit(self, item: QListWidgetItem) -> None:
        if item.checkState() == Qt.Checked and len(self.chosen()) > MAX_CHARTS:
            item.setCheckState(Qt.Unchecked)

    def chosen(self) -> list[tuple[str, str]]:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked]


class LiveDataPage(Page):
    title = "Live Data"
    subtitle = ("Real-time values, read the same way as the ESP32 tool (DID 0x0200, read-only). Each module's layout "
                "is chosen from its calibration ID. Double-click a value to add it to the charts.")
    needs_connection = True

    def __init__(self, win):
        super().__init__(win)
        self.session: LiveSession | None = None
        self.running = False
        self.in_flight = None
        self.recorder: CsvRecorder | None = None
        self.samples = 0
        self.last: LiveSample | None = None
        self.chart_keys: list[tuple[str, str]] = list(DEFAULT_CHART)
        self.strips: dict[tuple[str, str], ChartStrip] = {}
        self.t0 = time.monotonic()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._poll)

        controls = Card("Modules")
        row = QHBoxLayout()
        row.setSpacing(14)
        self.module_boxes: dict[str, QCheckBox] = {}
        for name in supported_modules():
            box = QCheckBox(name)
            box.setToolTip(tables.module(name).description)
            box.setChecked(name in ("ECM", "ABS"))
            self.module_boxes[name] = box
            row.addWidget(box)
        row.addStretch(1)
        controls.body.addLayout(row)
        row = QHBoxLayout()
        self.interval = QComboBox()
        for text, seconds in INTERVALS:
            self.interval.addItem(text, seconds)
        self.interval.setCurrentIndex(1)
        self.start_btn = button("Start live data", "primary")
        self.start_btn.clicked.connect(self.toggle)
        self.record_btn = button("Record CSV...", tooltip="Record every reading to a CSV file (spreadsheet)")
        self.record_btn.clicked.connect(self.toggle_recording)
        self.choose_btn = button("Chart values...")
        self.choose_btn.clicked.connect(self.choose_values)
        row.addWidget(label("Read", "muted"))
        row.addWidget(self.interval)
        row.addSpacing(8)
        row.addWidget(self.start_btn)
        row.addWidget(self.record_btn)
        row.addWidget(self.choose_btn)
        row.addStretch(1)
        controls.body.addLayout(row)
        self.status = label("Connect, pick the modules, then Start.", "muted", wrap=True)
        controls.body.addWidget(self.status)
        self.content.addWidget(controls)
        self.action_buttons = [self.start_btn]

        grid = QGridLayout()
        grid.setSpacing(14)
        self.tiles: dict[tuple[str, str], tuple[QWidget, QWidget, QWidget]] = {}
        for i, (module, key, title) in enumerate(TILES):
            tile = Card()
            tile.body.setSpacing(2)
            tile.body.addWidget(label(f"{title}  ·  {module}", "muted"))
            value = label("--")
            value.setStyleSheet(f"font-size: 22pt; font-weight: 800; color: {theme.BORDER};")
            unit = label("", "muted")
            tile.body.addWidget(value)
            tile.body.addWidget(unit)
            self.tiles[(module, key)] = (tile, value, unit)
            grid.addWidget(tile, i // 4, i % 4)
        self.content.addLayout(grid)

        charts = Card("Charts (last 60 seconds)")
        self.chart_box = QVBoxLayout()
        self.chart_box.setSpacing(8)
        charts.body.addLayout(self.chart_box)
        self.content.addWidget(charts)
        self._rebuild_charts()

        values = Card("All values")
        self.table = make_table(["Module", "Value", "Reading", "Unit"], stretch_column=1)
        self.table.setMinimumHeight(360)
        self.table.cellDoubleClicked.connect(self._toggle_chart_row)
        values.body.addWidget(self.table)
        self.content.addWidget(values)
        self.finish()

    # ---- state ---------------------------------------------------------------------------------------------------
    @property
    def imperial(self) -> bool:
        return self.win.settings.value("units", "metric") == "imperial"

    def update_state(self, connected: bool, busy: bool) -> None:
        self.start_btn.setEnabled(connected and (self.running or not busy))
        self.record_btn.setEnabled(connected and (self.running or not busy))
        for box in self.module_boxes.values():
            box.setEnabled(not self.running)
        self.interval.setEnabled(True)
        if not connected and self.running:
            self.stop()

    def selected_modules(self) -> list[tables.Module]:
        return [tables.module(n) for n, box in self.module_boxes.items() if box.isChecked()]

    # ---- start / stop ------------------------------------------------------------------------------------------------
    def toggle(self) -> None:
        self.stop() if self.running else self.start()

    def start(self) -> None:
        if self.running or self.win.conn is None or self.win.busy:
            return
        modules = self.selected_modules()
        if not modules:
            self.status.setText("Pick at least one module.")
            return
        self.session = LiveSession(self.win.conn.client, modules)
        session = self.session

        def identified(layouts):
            for layout in layouts.values():
                self.win.log(layout.description)
            self.running = True
            self.samples = 0
            self.t0 = time.monotonic()
            for strip in self.strips.values():
                strip.points.clear()
            self.start_btn.setText("Stop")
            self.win.set_streaming(f"Live data  ·  {', '.join(m.name for m in modules)}")
            self._poll()

        self.win.run_task("Identifying module layouts", session.identify, identified)

    def stop(self) -> None:
        if not self.running:
            return
        self.running = False
        self.timer.stop()
        self.start_btn.setText("Start live data")
        self._stop_recording()
        self.win.set_streaming(None)
        self.status.setText(f"Stopped after {self.samples} readings.")

    def wait_idle(self, timeout_ms: int = 3000) -> None:
        """Block until the reading in progress (if any) has finished - before the adapter is closed."""
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().waitForDone(timeout_ms)

    def _poll(self) -> None:
        if not self.running or self.in_flight is not None or self.session is None:
            return
        started = time.monotonic()
        session = self.session

        def done(sample: LiveSample):
            self.in_flight = None
            if not self.running:
                return
            self._show(sample)
            delay = self.interval.currentData() - (time.monotonic() - started)
            self.timer.start(max(0, int(delay * 1000)))

        def failed(exc: BaseException):
            self.in_flight = None
            self.win.log(f"Live data stopped: {exc}", "error")
            self.stop()

        self.in_flight = run_in_background(session.poll, done, failed)

    # ---- display -------------------------------------------------------------------------------------------------
    def _show(self, sample: LiveSample) -> None:
        self.last = sample
        self.samples += 1
        imperial = self.imperial
        if self.recorder:
            try:
                self.recorder.write(sample)
            except OSError as exc:
                self.win.log(f"CSV recording stopped: {exc}", "error")
                self._stop_recording()

        parts = [f"{self.samples} readings"]
        for name, frame in sample.frames.items():
            parts.append(f"{name} layout {frame.layout}")
        for name, error in sample.errors.items():
            parts.append(f"{name}: {error}")
        if self.recorder:
            parts.append(f"recording {self.recorder.rows} rows to {Path(self.recorder_path).name}")
        self.status.setText("  ·  ".join(parts))

        for (module, key), (_tile, value_lab, unit_lab) in self.tiles.items():
            frame = sample.frames.get(module)
            item = frame.get(key) if frame else None
            if item is None or item.value is None:
                value_lab.setText("--")
                value_lab.setStyleSheet(f"font-size: 22pt; font-weight: 800; color: {theme.BORDER};")
                if frame:
                    unit_lab.setText("not in this layout")
                else:
                    unit_lab.setText(sample.errors.get(module, "module not selected"))
                continue
            _v, unit, text = to_display_units(item, imperial)
            if not item.discrete and key in ("engine_speed", "vehicle_speed", "front_wheel_speed",
                                              "rear_wheel_speed", "engine_temperature"):
                text = f"{_v:.0f}"
            value_lab.setText(text)
            value_lab.setStyleSheet(f"font-size: 22pt; font-weight: 800; color: {theme.TEXT};")
            unit_lab.setText(unit)

        t = time.monotonic() - self.t0
        for (module, key), strip in self.strips.items():
            frame = sample.frames.get(module)
            item = frame.get(key) if frame else None
            if item is not None:
                v, unit, _text = to_display_units(item, imperial)
                strip.title = f"{module}  ·  {item.label}"
                strip.add(t, v, unit)

        rows, colors = [], {}
        for name, frame in sample.frames.items():
            for item in frame.values:
                _v, unit, text = to_display_units(item, imperial)
                r = len(rows)
                rows.append([name, item.label, text, unit])
                colors[(r, 2)] = _state_color(item)
        set_rows(self.table, rows, colors)

    # ---- charts --------------------------------------------------------------------------------------------------
    def _title(self, module: str, key: str) -> str:
        frame = self.last.frames.get(module) if self.last else None
        item = frame.get(key) if frame else None
        return f"{module}  ·  {item.label if item else key.replace('_', ' ')}"

    def _rebuild_charts(self) -> None:
        old = self.strips
        while self.chart_box.count():
            widget = self.chart_box.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
        self.strips = {}
        for i, ck in enumerate(self.chart_keys[:MAX_CHARTS]):
            strip = old.get(ck) or ChartStrip(self._title(*ck), CHART_COLORS[i % len(CHART_COLORS)])
            strip.color = QColor(CHART_COLORS[i % len(CHART_COLORS)])
            self.strips[ck] = strip
            self.chart_box.addWidget(strip)
        if not self.strips:
            self.chart_box.addWidget(label("No values chosen - use Chart values... or double-click a value.", "muted"))

    def _toggle_chart_row(self, row: int, _col: int) -> None:
        if not self.last:
            return
        module = self.table.item(row, 0).text()
        frame = self.last.frames.get(module)
        if frame is None:
            return
        title = self.table.item(row, 1).text()
        item = next((v for v in frame.values if v.label == title), None)
        if item is None:
            return
        ck = (module, item.key)
        if ck in self.chart_keys:
            self.chart_keys.remove(ck)
        elif len(self.chart_keys) < MAX_CHARTS:
            self.chart_keys.append(ck)
        else:
            self.win.statusBar().showMessage(f"Up to {MAX_CHARTS} charts - remove one first", 4000)
            return
        self._rebuild_charts()

    def choose_values(self) -> None:
        available = []
        if self.last:
            for name, frame in self.last.frames.items():
                available += [(name, v.key, v.label) for v in frame.values if not v.discrete]
        else:
            available = [(m, k, self._title(m, k).split("  ·  ")[1]) for m, k in DEFAULT_CHART]
        dialog = ChooseValuesDialog(self, available, self.chart_keys)
        if dialog.exec() == QDialog.Accepted:
            self.chart_keys = dialog.chosen()
            self._rebuild_charts()

    # ---- CSV -----------------------------------------------------------------------------------------------------
    def toggle_recording(self, path: str | None = None) -> None:
        if self.recorder:
            self._stop_recording()
            return
        if not path:
            default = time.strftime("hd-diag-live-%Y%m%d-%H%M%S.csv")
            path, _ = QFileDialog.getSaveFileName(self, "Record live data to", default, "CSV files (*.csv)")
            if not path:
                return
        try:
            self.recorder = CsvRecorder(path, imperial=self.imperial)
        except OSError as exc:
            self.win.log(f"Cannot write {path}: {exc}", "error")
            return
        self.recorder_path = path
        self.record_btn.setText("Stop recording")
        self.win.log(f"Recording live data to {path}", "ok")
        if not self.running:
            self.start()

    def _stop_recording(self) -> None:
        if self.recorder is None:
            return
        self.recorder.close()
        self.win.log(f"Saved {self.recorder.rows} readings to {self.recorder_path}", "ok")
        self.recorder = None
        self.record_btn.setText("Record CSV...")


def _state_color(item: LiveValue) -> str:
    if item.value is None:
        return theme.MUTED
    if not item.discrete:
        return theme.TEXT
    if not item.value:
        return theme.MUTED
    return theme.BAD if ("fault" in item.key or "failed" in item.key or "warning" in item.key) else theme.ORANGE
