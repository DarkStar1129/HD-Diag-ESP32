# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""What every bike-changing operation needs: the extended session, security access with the module's own
seed -> key (ported from the firmware), and getting back to the default session afterwards."""
from __future__ import annotations

import time
from collections.abc import Callable

from . import security, tables
from .uds import NegativeResponse, UdsError

_NRC_TEXT = {0x12: "sub-function not supported", 0x13: "incorrect message length", 0x22: "conditions not correct",
             0x24: "request sequence error", 0x31: "request out of range", 0x33: "security access denied",
             0x35: "invalid key", 0x72: "general programming failure", 0x7E: "not supported in active session",
             0x7F: "service not supported in active session"}


def nrc_text(nrc: int) -> str:
    return _NRC_TEXT.get(nrc, "rejected")


class Refused(Exception):
    """An operation did not run: a safety rule said no, or the module refused (the message says which)."""


class EcuSession:
    """Extended session + security access on one module. Subclasses add the operations."""

    refused: type[Refused] = Refused

    def __init__(self, client, module: str, clock: Callable[[], float] = time.monotonic):
        self.client = client
        self.name = module
        self.module = tables.module(module)
        self.clock = clock
        self.session_active = False
        self.unlocked = False
        self.message = ""
        self._last_tx = clock()

    def _say(self, text: str) -> str:
        self.message = text
        return text

    def _refuse(self, text: str) -> Refused:
        return self.refused(self._say(text))

    def _send(self, request: bytes) -> bytes | None:
        """Send and ignore failures (release sequences, session exit)."""
        try:
            reply = self.client.request(self.module, request)
            self._last_tx = self.clock()
            return reply
        except UdsError:
            return None

    def _request(self, request: bytes, what: str) -> bytes:
        """Send; a refusal or no answer raises Refused naming `what`."""
        try:
            reply = self.client.request(self.module, request)
        except NegativeResponse as exc:
            raise self._refuse(f"{what} refused: {nrc_text(exc.nrc)} (NRC 0x{exc.nrc:02X})") from None
        except UdsError:
            raise self._refuse(f"{what}: no response from {self.name}") from None
        self._last_tx = self.clock()
        return reply

    def _ensure_session(self) -> None:
        if self.session_active:
            return
        try:
            self.client.session(self.module, 0x03)
        except NegativeResponse as exc:
            raise self._refuse(f"Extended session refused: {nrc_text(exc.nrc)} (NRC 0x{exc.nrc:02X})") from None
        except UdsError:
            raise self._refuse(f"No response from {self.name} (0x{self.module.request_id:03X}) to extended "
                               f"session request") from None
        self.session_active = True
        self.unlocked = False
        self._last_tx = self.clock()

    def _keep_alive(self, interval: float = 2.0) -> None:
        """3E 80 if the session has been quiet for `interval` seconds."""
        now = self.clock()
        if self.session_active and now - self._last_tx >= interval:
            self._last_tx = now
            try:
                self.client.tester_present(self.module)
            except UdsError:
                pass

    def _end_session(self) -> None:
        """Back to the default session (which also drops security access)."""
        if self.session_active:
            self._send(b"\x10\x01")
        self.session_active = self.unlocked = False

    # Module -> seed -> key (the radio's comes from DID 0xFDBD, read right before the seed request).
    _KEYS = {"SPEEDO": security.spdo_key, "ABS": security.abs_key, "BCM": security.bcm_key,
             "LHC": security.hc_key, "RHC": security.hc_key}
    KEYED_MODULES = ("ECM", "RADIO", *_KEYS)

    def unlock(self) -> None:
        """Security access (27 01 / 27 02) with the module's seed -> key, ported from the firmware."""
        if self.unlocked:
            return
        if self.name not in self.KEYED_MODULES:
            raise self._refuse(f"{self.name} asked for security access - no key algorithm is known for it")
        ids = {}
        if self.name == "ECM":                    # the ECM's identification picks the key table and flag
            for did in (0xF1EA, 0xF1F4, 0xF1EC):
                try:
                    ids[did] = bytes((0x62, did >> 8, did & 0xFF)) + self.client.read_did(self.module, did)
                except UdsError:
                    ids[did] = None
        fdbd = None
        if self.name == "RADIO":
            try:
                fdbd = self.client.read_did(self.module, 0xFDBD)
            except UdsError:
                fdbd = None
        reply, refused = None, False
        for attempt in range(3):                  # retried on no answer only; a refusal is final (e.g. NRC 0x37)
            if attempt:
                time.sleep(0.08)
            try:
                reply = self.client.request(self.module, b"\x27\x01")
                break
            except NegativeResponse:
                refused = True
                break
            except UdsError:
                continue
        if reply is None or len(reply) < 3:
            raise self._refuse("Security access: seed request failed"
                               + (" (rejected)" if refused else " (no response after 3 tries)" if reply is None else ""))
        seed = reply[2:6]
        if not any(seed):
            self.unlocked = True                  # zero seed: already unlocked
            return
        reason = ""
        if self.name == "ECM":
            table = security.ecm_select_table(ids[0xF1EA], ids[0xF1F4], ids[0xF1EC])
            key = security.ecm_key(seed, security.ecm_flag(ids[0xF1F4]), table)
        elif self.name == "RADIO":
            key, reason = security.radio_key(seed, fdbd)
        else:
            key = self._KEYS[self.name](seed)
        if key is None:
            raise self._refuse(reason or f"Security access: could not compute a key for seed {seed.hex(' ').upper()}")
        try:
            self.client.request(self.module, b"\x27\x02" + key)
        except NegativeResponse as exc:
            raise self._refuse(f"Security access: key rejected (NRC 0x{exc.nrc:02X})") from None
        except UdsError:
            raise self._refuse("Security access: no answer to the key") from None
        self.unlocked = True
        self._last_tx = self.clock()

    def _open_secured(self) -> None:
        self._ensure_session()
        self.unlock()
