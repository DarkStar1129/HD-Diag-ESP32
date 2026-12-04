# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Simulated HD modules on a CAN bus, for development and tests without a motorcycle.

    with SimBus(interface="virtual", channel="hd-sim") as sim:
        sim.add(SimEcm())
        ...  # point a PyCanTransport at the same virtual channel and talk to it

The simulated data is synthetic (made-up VIN, part numbers and codes chosen to exercise the code paths). It
follows the formats the firmware expects, but a real bike can still behave differently.
"""
from .bus import SimBus
from .module import SimModule
from .ecm import SimEcm

__all__ = ["SimBus", "SimModule", "SimEcm"]
