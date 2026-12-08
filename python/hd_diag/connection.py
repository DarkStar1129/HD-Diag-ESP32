# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Opening an adapter - shared by the command line and the GUI.

    conn = open_connection("sim")                          # simulated bike, no hardware
    conn = open_connection("obdlink", port="COM4")
    try:
        ...conn.client.read_dtcs(...)
    finally:
        conn.close()
"""
from __future__ import annotations

import contextlib
import uuid
from dataclasses import dataclass

from .transport import PyCanTransport, StnTransport
from .transport.stn import AdapterInfo
from .uds import UdsClient


@dataclass(frozen=True)
class AdapterChoice:
    key: str            # value for --adapter
    label: str          # shown in the GUI
    needs_port: bool    # serial port required
    hint: str


ADAPTERS = [
    AdapterChoice("sim", "Simulated bike (no hardware)", False,
                  "A made-up ECM, ABS, BCM, speedometer and security module - for trying the app."),
    AdapterChoice("canable", "CANable (candleLight firmware)", False,
                  "USB-CAN adapter with candleLight firmware (shows up as a USB device, not a COM port)."),
    AdapterChoice("slcan", "CANable (slcan firmware)", True,
                  "USB-CAN adapter with slcan firmware (shows up as a serial / COM port)."),
    AdapterChoice("socketcan", "Linux SocketCAN (can0)", False,
                  "Linux only: bring the interface up first with 'ip link set can0 up type can bitrate 500000'."),
    AdapterChoice("obdlink", "OBDLink EX", True,
                  "OBDLink EX or another STN-chip adapter, on its USB serial port."),
]
ADAPTER_KEYS = tuple(a.key for a in ADAPTERS)


def adapter_choice(key: str) -> AdapterChoice:
    for choice in ADAPTERS:
        if choice.key == key:
            return choice
    raise KeyError(f"unknown adapter {key!r}")


class Connection:
    """An open adapter plus a UdsClient on it. Close it when done (it also stops the simulated bike)."""

    def __init__(self, adapter: str, client: UdsClient, stack: contextlib.ExitStack, description: str,
                 ride=None, sim_modules=None):
        self.adapter = adapter
        self.client = client
        self.description = description
        self.ride = ride                        # simulated bike only: its RideModel (set .mode to park it)
        self.sim_modules = sim_modules or {}    # simulated bike only: name -> SimModule
        self._stack = stack

    @property
    def info(self) -> AdapterInfo | None:
        """Adapter identification for STN/ELM adapters (device name, bike voltage); None for raw-CAN adapters."""
        return getattr(self.client.transport, "info", None)

    def close(self) -> None:
        self._stack.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def open_connection(adapter: str, port: str | None = None, channel=None, bitrate: int = 500_000,
                    baud: int = 115200, serial_log: str | None = None, sim_mode: str = "ride") -> Connection:
    """Open the chosen adapter. Raises ValueError for missing settings, TransportError if the adapter fails.
    `sim_mode` (simulated bike only): "ride", "idle" (parked, engine idling) or "engine_off"."""
    choice = adapter_choice(adapter)
    ride, sim_modules = None, {}
    if choice.needs_port and not port:
        raise ValueError(f"{choice.label} needs a serial port (e.g. COM5 on Windows, /dev/ttyACM0 on Linux)")
    stack = contextlib.ExitStack()
    try:
        if adapter == "sim":
            from .sim import SimBus, default_bike
            from .sim.ride import MODES, RideModel
            if sim_mode not in MODES:
                raise ValueError(f"unknown simulator mode {sim_mode!r} (choose {', '.join(MODES)})")
            ride = RideModel()
            ride.mode = sim_mode
            sim_channel = f"hd-sim-{uuid.uuid4().hex[:8]}"
            sim = stack.enter_context(SimBus(interface="virtual", channel=sim_channel))
            for module in default_bike(ride):
                sim_modules[module.module.name] = sim.add(module)
            from .sim.broadcast import BikeBroadcast
            sim.start_broadcast(BikeBroadcast(ride))
            transport = stack.enter_context(PyCanTransport(interface="virtual", channel=sim_channel))
            description = "Simulated bike"
        elif adapter == "canable":
            transport = stack.enter_context(PyCanTransport(interface="gs_usb", channel=channel or 0, bitrate=bitrate))
            description = f"CANable (candleLight) @ {bitrate // 1000} kbps"
        elif adapter == "slcan":
            transport = stack.enter_context(PyCanTransport(interface="slcan", channel=port, bitrate=bitrate))
            description = f"CANable (slcan) on {port} @ {bitrate // 1000} kbps"
        elif adapter == "socketcan":
            transport = stack.enter_context(PyCanTransport(interface="socketcan", channel=channel or "can0",
                                                           bitrate=None))
            description = f"SocketCAN {channel or 'can0'}"
        else:  # obdlink
            transport = stack.enter_context(StnTransport(port=port, baudrate=baud, log_path=serial_log))
            info = transport.info
            description = f"{(info.device or info.stn_id or info.elm_id or 'STN adapter') if info else 'STN adapter'} on {port}"
    except BaseException:
        stack.close()
        raise
    return Connection(adapter, UdsClient(transport), stack, description, ride, sim_modules)


def serial_ports() -> list[tuple[str, str]]:
    """Available serial ports as (device, description), e.g. ("COM4", "OBDLink EX"). Empty if pyserial can't list."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    return [(p.device, p.description or p.device) for p in sorted(list_ports.comports(), key=lambda p: p.device)]
