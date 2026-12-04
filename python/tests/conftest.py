# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
import uuid

import pytest

from hd_diag.sim import SimBus, SimEcm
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
