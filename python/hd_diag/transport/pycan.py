# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Transport over any python-can interface, with ISO-TP (ISO 15765-2) handled by the can-isotp package.

Examples:
    PyCanTransport(interface="virtual", channel="hd-sim")               # simulator / tests, no hardware
    PyCanTransport(interface="gs_usb", channel=0, bitrate=500_000)      # CANable PRO with candleLight firmware
    PyCanTransport(interface="slcan", channel="COM5", bitrate=500_000)  # CANable with slcan firmware (Windows)
    PyCanTransport(interface="socketcan", channel="can0", bitrate=None) # Linux SocketCAN (bitrate set with `ip link`)
"""
from __future__ import annotations

import threading
import time

import can
import isotp

from .base import Transport, TransportError

# Matches what the ESP32 firmware does on the bike's bus: every frame padded to 8 bytes with 0x00, and Flow Control
# "30 00 00" (continue, no block limit, no separation time) for replies we receive.
ISOTP_PARAMS = {
    "tx_padding": 0x00,
    "tx_data_min_length": 8,
    "stmin": 0,
    "blocksize": 0,
    "rx_flowcontrol_timeout": 1000,       # ms to wait for the module's Flow Control after our First Frame
    "rx_consecutive_frame_timeout": 1000,  # ms between the module's Consecutive Frames
    "max_frame_size": 4095,
    "blocking_send": True,
}


class _FrameForwarder(can.Listener):
    """Passes received frames to a callback. Never raises: an exception escaping a python-can listener would stop
    the shared Notifier thread - and with it the ISO-TP stacks diagnostics run on."""

    def __init__(self, callback):
        self.callback = callback

    def on_message_received(self, msg: can.Message) -> None:
        if msg.is_error_frame or msg.is_remote_frame or msg.is_extended_id:
            return
        try:
            self.callback(time.monotonic(), msg.arbitration_id, bytes(msg.data))
        except Exception:      # noqa: BLE001 - a display bug must not take the bus down
            pass

    def on_error(self, exc: Exception) -> bool:
        return True


class PyCanTransport(Transport):
    def __init__(self, interface: str, channel, bitrate: int | None = 500_000, bus: can.BusABC | None = None,
                 **bus_kwargs):
        """Open a python-can bus (or use an already-open `bus`) and run ISO-TP on top of it.
        `bitrate=None` leaves the bitrate to the system (SocketCAN, where it is set with `ip link`)."""
        if bitrate is not None:
            bus_kwargs["bitrate"] = bitrate
        try:
            self._bus = bus or can.Bus(interface=interface, channel=channel, **bus_kwargs)
        except Exception as exc:  # python-can raises different types per interface
            raise TransportError(f"could not open CAN interface {interface!r} channel {channel!r}: {exc}") from exc
        self._own_bus = bus is None
        self._notifier = can.Notifier(self._bus, [], timeout=0.05)
        self._stacks: dict[tuple[int, int], isotp.NotifierBasedCanStack] = {}
        self._forwarders: dict = {}           # callback -> forwarder (bound methods hash equal)
        self._lock = threading.Lock()

    def add_frame_listener(self, callback) -> None:
        with self._lock:
            if callback in self._forwarders:
                return
            forwarder = _FrameForwarder(callback)
            self._forwarders[callback] = forwarder
        self._notifier.add_listener(forwarder)

    def remove_frame_listener(self, callback) -> None:
        with self._lock:
            forwarder = self._forwarders.pop(callback, None)
        if forwarder is not None:
            try:
                self._notifier.remove_listener(forwarder)
            except ValueError:
                pass

    def _stack(self, request_id: int, response_id: int) -> isotp.NotifierBasedCanStack:
        key = (request_id, response_id)
        with self._lock:
            stack = self._stacks.get(key)
            if stack is None:
                address = isotp.Address(isotp.AddressingMode.Normal_11bits, txid=request_id, rxid=response_id)
                stack = isotp.NotifierBasedCanStack(self._bus, self._notifier, address=address, params=ISOTP_PARAMS)
                stack.start()
                self._stacks[key] = stack
            return stack

    def send(self, request_id: int, response_id: int, payload: bytes) -> None:
        try:
            self._stack(request_id, response_id).send(bytes(payload), send_timeout=2.0)
        except Exception as exc:
            raise TransportError(f"send to 0x{request_id:03X} failed: {exc}") from exc

    def receive(self, request_id: int, response_id: int, timeout: float) -> bytes | None:
        stack = self._stack(request_id, response_id)
        data = stack.recv(block=timeout > 0, timeout=timeout if timeout > 0 else None)
        return bytes(data) if data is not None else None

    def close(self) -> None:
        with self._lock:
            for stack in self._stacks.values():
                stack.stop()
            self._stacks.clear()
        self._notifier.stop()
        if self._own_bus:
            self._bus.shutdown()
