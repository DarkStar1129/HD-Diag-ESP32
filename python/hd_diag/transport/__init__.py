# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""How diagnostic messages reach the bike.

Every adapter implements the same small interface (Transport): send one diagnostic request to a module and
receive its replies. Implementations:
    PyCanTransport - any python-can interface (CANable / candleLight "gs_usb", "slcan", SocketCAN, "virtual")
                     with ISO-TP done in Python (can-isotp).
    StnTransport   - STN / ELM327 adapters such as the OBDLink EX, over a USB serial port.
"""
from .base import Transport, TransportError
from .pycan import PyCanTransport
from .stn import AdapterInfo, StnTransport

__all__ = ["Transport", "TransportError", "PyCanTransport", "StnTransport", "AdapterInfo"]
