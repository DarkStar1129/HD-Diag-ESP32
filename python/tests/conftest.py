# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
import uuid

import pytest

from hd_diag.sim import SimBus, SimEcm, default_bike
from hd_diag.sim.ride import RideModel
from hd_diag.transport import PyCanTransport
from hd_diag.uds import UdsClient


@pytest.fixture
def channel():
    """A fresh virtual CAN channel per test, so tests never hear each other."""
    return f"hd-test-{uuid.uuid4().hex[:8]}"


@pytest.fixture
def sim_ecm(channel):
    with SimBus(interface="virtual", channel=channel) as sim:
        yield sim.add(SimEcm())


@pytest.fixture
def client(channel, sim_ecm):
    with PyCanTransport(interface="virtual", channel=channel) as transport:
        yield UdsClient(transport, timeout=0.5, pending_timeout=2.0)


@pytest.fixture
def ride():
    """The simulated ride behind the bike's live data (set .mode to park the bike or stop the engine)."""
    return RideModel()


@pytest.fixture
def bike(channel, ride):
    """The whole simulated bike: ECM, ABS, BCM, speedometer, security module, radio, hand controls."""
    with SimBus(interface="virtual", channel=channel) as sim:
        for module in default_bike(ride):
            sim.add(module)
        yield {m.module.name: m for m in sim.modules}


@pytest.fixture
def bike_client(channel, bike):
    with PyCanTransport(interface="virtual", channel=channel) as transport:
        yield UdsClient(transport, timeout=0.5, pending_timeout=2.0)
