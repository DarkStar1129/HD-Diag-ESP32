# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Security & Key Fobs page: the anti-theft PIN, key-fob assignment, auto-arm, TPMS sensor IDs, ECM / security-
module pairing and VIN (identity) writes. Every function acts on the bike's theft protection or identity, so the
whole page stays locked behind the responsibility disclaimer until the operator accepts it (once per session).

Reads and writes run on the shared background task runner (one bike operation at a time). Writes are read back
and verified by the engine (hd_diag/secure.py), which restores the old value on a mismatch. TPMS sensor-ID, VIN
and pairing writes ask once in a dialog before they run. Broadcast frame 0x532 ("Pin Code") is never shown; the
PIN only ever comes from the secured DID 0x0141 read."""
from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QMessageBox, QWidget

from ..secure import DISCLAIMER, BcmSecurity, EcmPairing, Identity, SecurityRefused
from . import theme
from .pages import Page
from .widgets import Card, button, label

VIN_MODULES = [("ABS", "ABS module"), ("SPEEDO", "Instrument cluster (speedometer)"),
               ("RADIO", "Radio (Boom!Box)"), ("ECM", "Engine control (ECM)")]


def _fob_text(serial: str) -> str:
    return "(empty)" if not serial or set(serial) <= {"0"} else serial


class SecurityPage(Page):
    title = "Security & Key Fobs"
    subtitle = ("Anti-theft PIN, key fobs, auto-arm, TPMS sensor IDs, ECM pairing and VIN writes. For a bike you "
                "own or have the owner's consent to work on.")
    needs_connection = True

    def __init__(self, win):
        super().__init__(win)
        self.accepted = False
        self._bcm_cache: BcmSecurity | None = None
        self.sec_buttons: list = []

        gate = Card("Before you start")
        gate.body.addWidget(label(DISCLAIMER, wrap=True))
        row = QHBoxLayout()
        row.addStretch(1)
        self.accept_btn = button("Accept", "primary", "Accept responsibility and unlock these functions")
        self.accept_btn.clicked.connect(self.accept)
        row.addWidget(self.accept_btn)
        gate.body.addLayout(row)
        self.gate_state = label("Not accepted - the functions below are locked.", "muted")
        gate.body.addWidget(self.gate_state)
        self.content.addWidget(gate)

        self.status = label("Accept the disclaimer, then read or change a value.", "muted", wrap=True)
        self.content.addWidget(self.status)

        self.body = QWidget()
        from PySide6.QtWidgets import QVBoxLayout
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(16)
        self._build_pin()
        self._build_fobs()
        self._build_auto_arm()
        self._build_tpms()
        self._build_pairing()
        self._build_vin()
        self.body.setEnabled(False)
        self.content.addWidget(self.body)
        self.finish()

    # ---- card builders --------------------------------------------------------------------------------------
    def _act(self, text: str, kind: str | None, tooltip: str, slot) -> "QWidget":
        btn = button(text, kind, tooltip)
        btn.clicked.connect(slot)
        self.sec_buttons.append(btn)
        return btn

    def _build_pin(self) -> None:
        card = Card("Anti-theft PIN")
        card.body.addWidget(label("The 5-digit PIN used to start the bike with the hand-held security routine. "
                                  "Each digit is 1-9.", "muted", wrap=True))
        self.pin_value = label("not read", "muted")
        card.body.addWidget(self.pin_value)
        row = QHBoxLayout()
        self.pin_input = QLineEdit()
        self.pin_input.setPlaceholderText("new PIN, 5 digits 1-9")
        self.pin_input.setMaxLength(5)
        self.pin_input.setMaximumWidth(200)
        row.addWidget(self.pin_input)
        row.addWidget(self._act("Read PIN", "primary", "Read the current PIN (DID 0x0141)", self.read_pin))
        row.addWidget(self._act("Write PIN", None, "Write the entered PIN, read it back and verify", self.write_pin))
        row.addWidget(self._act("Restore", None, "Put back the PIN first read this session", self.restore_pin))
        row.addStretch(1)
        card.body.addLayout(row)
        self.body_layout.addWidget(card)

    def _build_fobs(self) -> None:
        card = Card("Key fobs")
        card.body.addWidget(label("Assign and RF-activate a key fob to a slot (a spare, or a replacement on a used "
                                  "bike). Hold the fob within antenna range through activation.", "muted", wrap=True))
        self.fob_labels = {1: label("slot 1: not read", "muted"), 2: label("slot 2: not read", "muted")}
        card.body.addWidget(self.fob_labels[1])
        card.body.addWidget(self.fob_labels[2])
        row = QHBoxLayout()
        self.fob_slot = QComboBox()
        self.fob_slot.addItem("Slot 1", 1)
        self.fob_slot.addItem("Slot 2", 2)
        row.addWidget(self.fob_slot)
        self.fob_input = QLineEdit()
        self.fob_input.setPlaceholderText("12-byte serial, e.g. 01-02-03-04-05-06-07-08-09-0A-0B-0C")
        row.addWidget(self.fob_input, 1)
        row.addWidget(self._act("Read fobs", "primary", "Read both slots' serials", self.read_fobs))
        row.addWidget(self._act("Program fob", None, "Write and activate the fob in the chosen slot", self.program_fob))
        card.body.addLayout(row)
        self.body_layout.addWidget(card)

    def _build_auto_arm(self) -> None:
        card = Card("Auto-arm")
        card.body.addWidget(label("Arm the security system automatically a short time after the ignition is turned "
                                  "off.", "muted", wrap=True))
        self.auto_value = label("not read", "muted")
        card.body.addWidget(self.auto_value)
        row = QHBoxLayout()
        row.addWidget(self._act("Read", "primary", "Read the auto-arm setting", self.read_auto_arm))
        row.addWidget(self._act("Enable", None, "Turn auto-arm on", lambda: self.set_auto_arm(True)))
        row.addWidget(self._act("Disable", None, "Turn auto-arm off", lambda: self.set_auto_arm(False)))
        row.addWidget(self._act("Restore", None, "Put back the value first read this session", self.restore_auto_arm))
        row.addStretch(1)
        card.body.addLayout(row)
        self.body_layout.addWidget(card)

    def _build_tpms(self) -> None:
        card = Card("Tyre-pressure sensors (TPMS)")
        card.body.addWidget(label("Read the TPMS status and the assigned sensor IDs, or write new sensor IDs after "
                                  "fitting replacement sensors.", "muted", wrap=True))
        self.tpms_status = label("status: not read", "muted")
        self.tpms_front = label("front: not read", "muted")
        self.tpms_rear = label("rear: not read", "muted")
        for lab in (self.tpms_status, self.tpms_front, self.tpms_rear):
            card.body.addWidget(lab)
        row = QHBoxLayout()
        self.tpms_front_input = QLineEdit()
        self.tpms_front_input.setPlaceholderText("front ID, 4 bytes e.g. AA-BB-CC-DD")
        self.tpms_rear_input = QLineEdit()
        self.tpms_rear_input.setPlaceholderText("rear ID, 4 bytes")
        row.addWidget(self.tpms_front_input, 1)
        row.addWidget(self.tpms_rear_input, 1)
        row.addWidget(self._act("Read", "primary", "Read the status and both sensor IDs", self.read_tpms))
        row.addWidget(self._act("Write IDs", None, "Write both sensor IDs (asks first)", self.write_tpms))
        card.body.addLayout(row)
        self.body_layout.addWidget(card)

    def _build_pairing(self) -> None:
        card = Card("ECM / security-module pairing")
        card.body.addWidget(label("Run the password-learn pairing after replacing the ECM or the security module. "
                                  "Afterwards, try a normal start one time.", "muted", wrap=True))
        row = QHBoxLayout()
        row.addWidget(self._act("Run pairing", "primary", "Send the pairing sequence to the ECM", self.run_pairing))
        row.addStretch(1)
        card.body.addLayout(row)
        self.body_layout.addWidget(card)

    def _build_vin(self) -> None:
        card = Card("VIN (identity)")
        card.body.addWidget(label("Read or write a module's stored VIN (17 characters). Write it after replacing a "
                                  "module so its identity matches the bike.", "muted", wrap=True))
        self.vin_value = label("not read", "muted")
        card.body.addWidget(self.vin_value)
        row = QHBoxLayout()
        self.vin_module = QComboBox()
        for key, text in VIN_MODULES:
            self.vin_module.addItem(text, key)
        row.addWidget(self.vin_module)
        self.vin_input = QLineEdit()
        self.vin_input.setPlaceholderText("new 17-character VIN")
        self.vin_input.setMaxLength(17)
        row.addWidget(self.vin_input, 1)
        row.addWidget(self._act("Read VIN", "primary", "Read the VIN from the chosen module", self.read_vin))
        row.addWidget(self._act("Write VIN", None, "Write the entered VIN (asks first)", self.write_vin))
        card.body.addLayout(row)
        self.body_layout.addWidget(card)

    # ---- disclaimer + state ---------------------------------------------------------------------------------
    def accept(self) -> None:
        self.accepted = True
        self.accept_btn.setText("Accepted")
        self.accept_btn.setEnabled(False)
        self.gate_state.setText("Accepted for this session. You take full responsibility for these functions.")
        self.body.setEnabled(True)
        self.status.setText("Disclaimer accepted - read or change a value.")
        self.win.log("Security disclaimer accepted", "warn")
        self._refresh()

    def update_state(self, connected: bool, busy: bool) -> None:
        if not connected:
            self._bcm_cache = None
        self.accept_btn.setEnabled(not self.accepted)
        free = connected and not busy and self.accepted
        for btn in self.sec_buttons:
            btn.setEnabled(free)

    def _refresh(self) -> None:
        self.update_state(self.win.conn is not None, self.win.busy or self.win.streaming is not None)

    def _bcm(self) -> BcmSecurity:
        client = self.win.conn.client
        if self._bcm_cache is None or self._bcm_cache.client is not client:
            self._bcm_cache = BcmSecurity(client, accepted=True)
        return self._bcm_cache

    def _task(self, title: str, fn, done) -> None:
        def run():
            try:
                return fn()
            except SecurityRefused as exc:
                return exc

        def finished(result):
            if isinstance(result, SecurityRefused):
                self.status.setText(str(result))
                self.win.log(str(result), "warn")
            else:
                done(result)
            self._refresh()
        self.win.run_task(title, run, finished)

    def _confirm(self, title: str, text: str) -> bool:
        answer = QMessageBox.warning(self, title, text, QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        return answer == QMessageBox.Yes

    # ---- PIN ------------------------------------------------------------------------------------------------
    def read_pin(self) -> None:
        def done(pin):
            self.pin_value.setText(f"<span style='color:{theme.TEXT}'>Current PIN: {pin}</span>")
            self.win.log(self._bcm().message, "ok")
        self._task("Reading the PIN", lambda: self._bcm().pin_read(), done)

    def write_pin(self) -> None:
        digits = self.pin_input.text().strip()

        def done(pin):
            self.pin_value.setText(f"<span style='color:{theme.TEXT}'>Current PIN: {pin}</span>")
            self.status.setText(self._bcm().message)
            self.win.log(self._bcm().message, "ok")
        self._task("Writing the PIN", lambda: self._bcm().pin_write(digits), done)

    def restore_pin(self) -> None:
        def done(message):
            self.pin_value.setText("restored (read again to confirm)")
            self.status.setText(message)
            self.win.log(message, "ok")
        self._task("Restoring the PIN", lambda: self._bcm().pin_restore(), done)

    # ---- fobs -----------------------------------------------------------------------------------------------
    def read_fobs(self) -> None:
        def done(status):
            self.fob_labels[1].setText(f"slot 1: {_fob_text(status.fob1)}")
            self.fob_labels[2].setText(f"slot 2: {_fob_text(status.fob2)}")
            self.win.log(self._bcm().message, "ok")
        self._task("Reading the key fobs", lambda: self._bcm().fob_status(), done)

    def program_fob(self) -> None:
        slot = self.fob_slot.currentData()
        serial = self.fob_input.text().strip()

        def done(written):
            self.fob_labels[slot].setText(f"slot {slot}: {_fob_text(written)}")
            self.status.setText(self._bcm().message)
            self.win.log(self._bcm().message, "ok")
        self._task(f"Programming key fob {slot}", lambda: self._bcm().fob_assign(slot, serial), done)

    # ---- auto-arm -------------------------------------------------------------------------------------------
    def read_auto_arm(self) -> None:
        def done(on):
            self.auto_value.setText(f"Auto-arm is {'enabled' if on else 'disabled'}")
            self.win.log(self._bcm().message, "ok")
        self._task("Reading auto-arm", lambda: self._bcm().auto_arm_read(), done)

    def set_auto_arm(self, enable: bool) -> None:
        def done(message):
            self.auto_value.setText(f"Auto-arm is {'enabled' if enable else 'disabled'}")
            self.status.setText(message)
            self.win.log(message, "ok")
        self._task(f"{'Enabling' if enable else 'Disabling'} auto-arm",
                   lambda: self._bcm().auto_arm_set(enable), done)

    def restore_auto_arm(self) -> None:
        def done(message):
            self.status.setText(message)
            self.win.log(message, "ok")
            self.read_auto_arm()
        self._task("Restoring auto-arm", lambda: self._bcm().auto_arm_restore(), done)

    # ---- TPMS -----------------------------------------------------------------------------------------------
    def read_tpms(self) -> None:
        def done(result):
            status, sensors = result
            self.tpms_status.setText(f"status: byte 0x{status:02X}")
            self.tpms_front.setText(f"front: {sensors.front}")
            self.tpms_rear.setText(f"rear: {sensors.rear}")
            self.win.log(self._bcm().message, "ok")
        self._task("Reading the TPMS sensors",
                   lambda: (self._bcm().tpms_status_read(), self._bcm().tpms_sensor_read()), done)

    def write_tpms(self) -> None:
        front = self.tpms_front_input.text().strip()
        rear = self.tpms_rear_input.text().strip()
        if not self._confirm("TPMS sensor IDs",
                             f"This changes the vehicle's assigned TPMS sensor IDs.\n\n"
                             f"Write front {front or '(blank)'} / rear {rear or '(blank)'}?"):
            self.status.setText("TPMS: nothing written")
            return

        def done(sensors):
            self.tpms_front.setText(f"front: {sensors.front}")
            self.tpms_rear.setText(f"rear: {sensors.rear}")
            self.status.setText(self._bcm().message)
            self.win.log(self._bcm().message, "ok")
        self._task("Writing the TPMS sensor IDs",
                   lambda: self._bcm().tpms_sensor_write(front, rear, confirmed=True), done)

    # ---- pairing --------------------------------------------------------------------------------------------
    def run_pairing(self) -> None:
        if not self._confirm("ECM pairing",
                             "Run the ECM / security-module pairing sequence now?\n\n"
                             "Do this only after replacing the ECM or the security module."):
            self.status.setText("Pairing: not run")
            return
        client = self.win.conn.client

        def done(message):
            self.status.setText(message)
            self.win.log(message, "ok")
        self._task("Running ECM pairing", lambda: EcmPairing(client, accepted=True).run(), done)

    # ---- VIN ------------------------------------------------------------------------------------------------
    def read_vin(self) -> None:
        module = self.vin_module.currentData()
        client = self.win.conn.client

        def done(vin):
            self.vin_value.setText(f"<span style='color:{theme.TEXT}'>{module} VIN: {vin}</span>")
            self.win.log(f"{module} VIN: {vin}", "ok")
        self._task(f"Reading the {module} VIN", lambda: Identity(client, module, accepted=True).read_vin(), done)

    def write_vin(self) -> None:
        module = self.vin_module.currentData()
        vin = self.vin_input.text().strip()
        client = self.win.conn.client
        if not self._confirm("Write VIN", f"Write this VIN to the {module}?\n\n{vin}\n\n"
                                          "The module's stored identity will change."):
            self.status.setText("VIN: nothing written")
            return

        def done(message):
            self.vin_value.setText(f"<span style='color:{theme.TEXT}'>{message}</span>")
            self.status.setText(message)
            self.win.log(message, "ok")
        self._task(f"Writing the {module} VIN",
                   lambda: Identity(client, module, accepted=True).write_vin(vin), done)
