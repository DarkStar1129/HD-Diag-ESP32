# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Puts simulated modules on a CAN bus: each gets its own ISO-TP stack (reply ID <- request ID) and worker thread.

Works on the python-can "virtual" interface (no hardware), and - later - on a real bus through a USB-CAN adapter,
e.g. to act as a bike for the ESP32 firmware on the bench.
"""
from __future__ import annotations

import threading
import time

import can
import isotp

from ..transport.pycan import ISOTP_PARAMS
from .module import SimModule

# A real module takes a moment to answer, and longer when it first says "response pending".
REPLY_DELAY = 0.002
PENDING_DELAY = 0.15


class SimBus:
    def __init__(self, interface: str = "virtual", channel="hd-sim", bitrate: int = 500_000, **bus_kwargs):
        self._bus = can.Bus(interface=interface, channel=channel, bitrate=bitrate, **bus_kwargs)
        self._notifier = can.Notifier(self._bus, [], timeout=0.05)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._stacks: list[isotp.NotifierBasedCanStack] = []
        self.modules: list[SimModule] = []

    def add(self, sim: SimModule) -> SimModule:
        address = isotp.Address(isotp.AddressingMode.Normal_11bits,
                                txid=sim.module.response_id, rxid=sim.module.request_id)
        stack = isotp.NotifierBasedCanStack(self._bus, self._notifier, address=address, params=ISOTP_PARAMS)
        stack.start()
        thread = threading.Thread(target=self._serve, args=(sim, stack), daemon=True,
                                  name=f"sim-{sim.module.name}")
        thread.start()
        self._stacks.append(stack)
        self._threads.append(thread)
        self.modules.append(sim)
        return sim

    def start_broadcast(self, source, tick: float = 0.01) -> None:
        """Send `source.due(now)` frames (the bike's own broadcast data) from a background thread."""
        def run():
            while not self._stop.is_set():
                for can_id, data in source.due(time.monotonic()):
                    try:
                        self._bus.send(can.Message(arbitration_id=can_id, data=data, is_extended_id=False))
                    except can.CanError:
                        pass
                self._stop.wait(tick)
        thread = threading.Thread(target=run, daemon=True, name="sim-broadcast")
        thread.start()
        self._threads.append(thread)

    def _serve(self, sim: SimModule, stack: isotp.NotifierBasedCanStack) -> None:
        while not self._stop.is_set():
            request = stack.recv(block=True, timeout=0.05)
            if request is None:
                continue
            for i, reply in enumerate(sim.handle(bytes(request))):
                is_pending = len(reply) == 3 and reply[0] == 0x7F and reply[2] == 0x78
                time.sleep(REPLY_DELAY)
                stack.send(reply, send_timeout=2.0)
                if is_pending:
                    time.sleep(PENDING_DELAY)

    def close(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=1.0)
        for stack in self._stacks:
            stack.stop()
        self._notifier.stop()
        self._bus.shutdown()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
