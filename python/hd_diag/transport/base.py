# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The adapter interface every transport implements."""
from __future__ import annotations

from abc import ABC, abstractmethod


class TransportError(Exception):
    """The adapter could not send a request (bus down, adapter unplugged, ...)."""


class Transport(ABC):
    """Sends complete diagnostic messages (UDS payloads) to a module and receives its complete replies.

    Splitting long messages into CAN frames (ISO-TP) is the transport's job, so callers only ever see whole
    payloads such as b"\\x22\\xF1\\xEF" and b"\\x62\\xF1\\xEF1HD1...".
    """

    @abstractmethod
    def send(self, request_id: int, response_id: int, payload: bytes) -> None:
        """Send one request from the tester to `request_id`; replies are expected on `response_id`.
        Raises TransportError if it cannot be sent."""

    @abstractmethod
    def receive(self, request_id: int, response_id: int, timeout: float) -> bytes | None:
        """Wait up to `timeout` seconds for the next complete reply on `response_id`; None on timeout."""

    def add_frame_listener(self, callback) -> None:
        """Receive every raw 11-bit CAN frame the adapter sees as `callback(time_s, can_id, data)` (listen only:
        nothing is ever transmitted for it). Adapters that cannot do this alongside diagnostics raise
        TransportError."""
        raise TransportError("this adapter cannot listen to broadcast frames - use a CANable, SocketCAN or "
                             "the simulated bike")

    def remove_frame_listener(self, callback) -> None:
        """Stop delivering frames to `callback` (no-op if it was never added)."""

    def flush(self, request_id: int, response_id: int) -> None:
        """Drop replies that arrived late for an earlier request (default: read until nothing is left)."""
        while self.receive(request_id, response_id, 0) is not None:
            pass

    def close(self) -> None:
        """Release the adapter."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
