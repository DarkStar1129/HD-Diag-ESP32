# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Bus Monitor page: the frames the bike's modules broadcast on their own - listen only, nothing is transmitted.

Every ID seen with its rate and latest bytes (bytes that changed in the last second in orange), the signals decoded
so far, recording to CSV, replaying a recording (no bike or adapter needed), and the RealDash bridge. Listening
runs beside everything else - diagnostics keep working. Frame 0x532 (anti-theft PIN) is masked everywhere: it is
only ever counted."""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QGridLayout, QHBoxLayout, QSpinBox, QTableWidgetItem)

from ..broadcast import (PRIVACY_NOTE, REALDASH_PORT, UNCONFIRMED, BusMonitor, FrameRecorder, RealDashServer,
                         Replayer, read_frames, realdash_xml)
from ..transport.base import TransportError
from . import theme
from .pages import Page
from .widgets import Card, button, label, make_table

REFRESH_MS = 250
BYTE_COLUMNS = [f"D{i}" for i in range(8)]


class BusMonitorPage(Page):
    title = "Bus Monitor"
    subtitle = ("The frames the bike's modules broadcast on their own - listen only, nothing is transmitted. "
                "For working out new signals, recording, and feeding the RealDash dashboard app.")
    needs_connection = False                  # replaying a recording needs no adapter

    def __init__(self, win):
        super().__init__(win)
        self.monitor = BusMonitor()
        self.recorder: FrameRecorder | None = None
        self.record_path = ""
        self.server: RealDashServer | None = None
        self.replay: Replayer | None = None
        self.replay_path = ""

        source = Card("Source")
        row = QHBoxLayout()
        self.listen_btn = button("Listen", "primary", "Listen to the connected adapter (python-can adapters and the "
                                 "simulated bike)")
        self.listen_btn.clicked.connect(self.listen)
        self.replay_btn = button("Replay recording...", tooltip="Play a recorded CSV back (loops; no adapter needed)")
        self.replay_btn.clicked.connect(lambda: self.start_replay())
        self.stop_btn = button("Stop", tooltip="Stop listening / replaying")
        self.stop_btn.clicked.connect(self.stop)
        self.clear_btn = button("Clear", tooltip="Forget the frames seen so far")
        self.clear_btn.clicked.connect(self.clear)
        for btn in (self.listen_btn, self.replay_btn, self.stop_btn, self.clear_btn):
            row.addWidget(btn)
        self.include_diag = QCheckBox("Show the diagnostic range (0x7C0-0x7FF)")
        self.include_diag.toggled.connect(self._diag_toggled)
        row.addWidget(self.include_diag)
        row.addStretch(1)
        source.body.addLayout(row)
        self.status = label("Connect an adapter and press Listen, or replay a recording.", "muted", wrap=True)
        source.body.addWidget(self.status)
        self.masked = label("", "muted", wrap=True)
        source.body.addWidget(self.masked)
        self.content.addWidget(source)

        frames = Card("Frames")
        self.table = make_table(["ID", "Hz", "Count"] + BYTE_COLUMNS)
        self.table.setMinimumHeight(220)
        self.table.horizontalHeader().setStretchLastSection(True)
        frames.body.addWidget(self.table)
        frames.body.addWidget(label("Bytes that changed in the last second are orange - operate a control and watch "
                                    "which byte follows it.", "muted", wrap=True))
        self.content.addWidget(frames)

        signals = self.signals_card = Card("Decoded signals")
        signals.body.addWidget(label(f"Known so far ({UNCONFIRMED}).", "muted", wrap=True))
        self.signal_grid = QGridLayout()
        self.signal_grid.setHorizontalSpacing(24)
        self.signal_labels: dict[str, tuple] = {}
        signals.body.addLayout(self.signal_grid)
        self.content.addWidget(signals)

        record = Card("Record")
        row = QHBoxLayout()
        self.record_btn = button("Record to CSV...", tooltip="Save every frame (except 0x532) to a CSV file")
        self.record_btn.clicked.connect(lambda: self.start_recording())
        self.stop_record_btn = button("Stop recording")
        self.stop_record_btn.clicked.connect(self.stop_recording)
        row.addWidget(self.record_btn)
        row.addWidget(self.stop_record_btn)
        row.addStretch(1)
        record.body.addLayout(row)
        self.record_state = label("Not recording.", "muted")
        record.body.addWidget(self.record_state)
        record.body.addWidget(label(PRIVACY_NOTE, "muted", wrap=True))
        self.content.addWidget(record)

        bridge = Card("RealDash bridge")
        bridge.body.addWidget(label("RealDash (phone / tablet dashboard app) connects over Wi-Fi: add a CAN connection, "
                                    "protocol 'RealDash CAN', TCP, this computer's address and the port below. "
                                    "What RealDash sends is ignored - nothing reaches the bike.", "muted", wrap=True))
        row = QHBoxLayout()
        row.addWidget(label("Port"))
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(REALDASH_PORT)
        row.addWidget(self.port)
        self.local_only = QCheckBox("This computer only")
        self.local_only.setToolTip("Listen on 127.0.0.1 instead of every network interface")
        row.addWidget(self.local_only)
        self.bridge_btn = button("Start bridge", "primary")
        self.bridge_btn.clicked.connect(self.toggle_bridge)
        row.addWidget(self.bridge_btn)
        self.xml_btn = button("Save RealDash XML...", tooltip="Channel description for the decoded signals")
        self.xml_btn.clicked.connect(lambda: self.save_xml())
        row.addWidget(self.xml_btn)
        row.addStretch(1)
        bridge.body.addLayout(row)
        self.bridge_state = label("Bridge off.", "muted")
        bridge.body.addWidget(self.bridge_state)
        self.content.addWidget(bridge)
        self.finish()

        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    # ---- state ----------------------------------------------------------------------------------------------
    @property
    def listening(self) -> bool:
        return self.monitor.attached

    @property
    def replaying(self) -> bool:
        return self.replay is not None and self.replay.running

    def update_state(self, connected: bool, busy: bool) -> None:
        active = self.listening or self.replaying
        self.listen_btn.setEnabled(connected and not active)
        self.replay_btn.setEnabled(not active)
        self.stop_btn.setEnabled(active)
        self.record_btn.setEnabled(self.recorder is None)
        self.stop_record_btn.setEnabled(self.recorder is not None)
        self.port.setEnabled(self.server is None)
        self.local_only.setEnabled(self.server is None)
        self.bridge_btn.setText("Stop bridge" if self.server is not None else "Start bridge")

    def _refresh_state(self) -> None:
        self.update_state(self.win.conn is not None, self.win.busy)

    # ---- sources --------------------------------------------------------------------------------------------
    def listen(self) -> None:
        conn = self.win.conn
        if conn is None or self.listening:
            return
        try:
            self.monitor.attach(conn.client.transport)
        except TransportError as exc:
            self.status.setText(str(exc))
            self.win.log(str(exc), "warn")
            return
        self.status.setText(f"Listening on {conn.description} - nothing is transmitted.")
        self.win.log(f"Bus monitor: listening on {conn.description}", "ok")
        self._refresh_state()

    def start_replay(self, path: str | None = None) -> None:
        if self.listening or self.replaying:
            return
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, "Replay a recording", "", "CSV files (*.csv)")
            if not path:
                return
        try:
            frames = read_frames(path)
        except OSError as exc:
            self.status.setText(f"Cannot read {path}: {exc}")
            return
        if not frames:
            self.status.setText(f"{path}: no frames to replay")
            return
        self.replay = Replayer(frames, self.monitor.feed, loop=True).start()
        self.replay_path = path
        self.status.setText(f"Replaying {len(frames)} frames from {path} (looping).")
        self.win.log(f"Bus monitor: replaying {path}", "ok")
        self._refresh_state()

    def stop(self, reason: str = "") -> None:
        was = self.listening or self.replaying
        self.monitor.detach()
        if self.replay is not None:
            self.replay.stop()
            self.replay = None
        if was:
            self.status.setText("Stopped" + (f" ({reason})" if reason else "") + ".")
            self.win.log("Bus monitor stopped" + (f" ({reason})" if reason else ""))
        self._refresh_state()

    def clear(self) -> None:
        self.monitor.clear()
        self.refresh()

    def _diag_toggled(self, on: bool) -> None:
        self.monitor.include_diagnostic = on

    # ---- recording ------------------------------------------------------------------------------------------
    def start_recording(self, path: str | None = None) -> None:
        if self.recorder is not None:
            return
        if path is None:
            default = time.strftime("bus-%Y%m%d-%H%M%S.csv")
            path, _ = QFileDialog.getSaveFileName(self, "Record broadcast frames to", default, "CSV files (*.csv)")
            if not path:
                return
        try:
            self.recorder = FrameRecorder(path)
        except OSError as exc:
            self.record_state.setText(f"Cannot write {path}: {exc}")
            return
        self.record_path = path
        self.monitor.subscribe(self.recorder)
        self.win.log(f"Bus monitor: recording to {path}", "ok")
        self._refresh_state()

    def stop_recording(self) -> None:
        if self.recorder is None:
            return
        self.monitor.unsubscribe(self.recorder)
        self.recorder.close()
        text = f"Saved {self.recorder.frames} frames to {self.record_path}."
        self.recorder = None
        self.record_state.setText(text)
        self.win.log(f"Bus monitor: {text}", "ok")
        self._refresh_state()

    # ---- RealDash -------------------------------------------------------------------------------------------
    def toggle_bridge(self) -> None:
        if self.server is not None:
            self.monitor.unsubscribe(self.server)
            self.server.stop()
            self.server = None
            self.bridge_state.setText("Bridge off.")
            self.win.log("RealDash bridge stopped")
        else:
            host = "127.0.0.1" if self.local_only.isChecked() else "0.0.0.0"
            try:
                self.server = RealDashServer(host=host, port=self.port.value()).start()
            except OSError as exc:
                self.bridge_state.setText(f"Cannot listen on port {self.port.value()}: {exc}")
                return
            self.monitor.subscribe(self.server)
            self.win.log(f"RealDash bridge on TCP port {self.server.port}", "ok")
        self._refresh_state()
        self.refresh()

    def save_xml(self, path: str | None = None) -> None:
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Save RealDash XML", "hd-diag-realdash.xml", "XML (*.xml)")
            if not path:
                return
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(realdash_xml())
        self.win.log(f"RealDash XML saved to {path}", "ok")

    # ---- display --------------------------------------------------------------------------------------------
    def refresh(self) -> None:
        if self.replay is not None and not self.replay.running:
            self.replay = None
            self._refresh_state()
        rows = self.monitor.snapshot()
        self.table.setRowCount(len(rows))
        orange = QColor(theme.ORANGE)
        for r, row in enumerate(rows):
            cells = [f"0x{row.can_id:03X}", f"{row.rate_hz:.1f}", str(row.count)]
            cells += [f"{b:02X}" for b in row.data] + [""] * (8 - len(row.data))
            for c, text in enumerate(cells):
                item = self.table.item(r, c)
                if item is None:
                    item = QTableWidgetItem()
                    self.table.setItem(r, c, item)
                item.setText(text)
                changed = c >= 3 and c - 3 < len(row.changed) and row.changed[c - 3]
                item.setForeground(orange if changed else QColor(theme.TEXT))
        self.masked.setText(f"0x532 (anti-theft PIN frame): {self.monitor.masked_frames} frames masked - never "
                            f"shown, recorded or bridged." if self.monitor.masked_frames else "")
        for sig in self.monitor.signals():
            if sig.key not in self.signal_labels:
                n = len(self.signal_labels)
                name, value = label(sig.name, "muted"), label("")
                self.signal_grid.addWidget(name, n // 2, (n % 2) * 2)
                self.signal_grid.addWidget(value, n // 2, (n % 2) * 2 + 1)
                self.signal_labels[sig.key] = (name, value)
            self.signal_labels[sig.key][1].setText(f"<b>{sig.text}</b>")
        if self.recorder is not None:
            self.record_state.setText(f"Recording to {self.record_path}: {self.recorder.frames} frames.")
        if self.server is not None:
            self.bridge_state.setText(f"Bridge on TCP port {self.server.port} "
                                      f"({'this computer only' if self.server.host == '127.0.0.1' else 'all networks'})"
                                      f" - {self.server.client_count} RealDash client(s) connected.")

    def shutdown(self) -> None:
        """Window closing: stop everything this page started."""
        self.stop()
        self.stop_recording()
        if self.server is not None:
            self.toggle_bridge()
        self.timer.stop()
