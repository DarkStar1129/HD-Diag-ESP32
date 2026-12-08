# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Broadcast frames from the simulated bike, so the bus monitor and the RealDash bridge can be tried without one.

The IDs and byte positions follow docs/research/live-bike-data.md; every value is synthetic, made up from the
simulated ride (RideModel) - not recorded from a real motorcycle. The raw scales chosen here (battery = volts x 10,
throttle = percent x 2) are the simulator's own, not the bike's (which are not known yet). Road speed (0x521),
odometer (0x5C0), engine temperature (0x541) and engine speed (0x5C1) are encoded the way HarleyDroid EVO's
community map decodes them.

0x532 is broadcast too, with made-up filler bytes, only so the masking can be seen working: it must never appear
in the monitor, a recording or the RealDash bridge.
"""
from __future__ import annotations

from .ride import RideModel

# CAN ID -> seconds between frames
SCHEDULE = {0x521: 0.1, 0x530: 0.1, 0x532: 1.0, 0x541: 1.0, 0x542: 0.25, 0x544: 0.05, 0x550: 0.1, 0x5C0: 1.0,
            0x5C1: 0.05}
MASKED_FILLER = bytes([0x5A] * 8)          # synthetic; never shown anywhere


class BikeBroadcast:
    """Produces the frames that are due at a given time."""

    def __init__(self, ride: RideModel, schedule: dict[int, float] | None = None):
        self.ride = ride
        self.schedule = dict(schedule or SCHEDULE)
        self._next: dict[int, float] = {}

    def due(self, now: float) -> list[tuple[int, bytes]]:
        ids = [i for i, period in self.schedule.items() if now >= self._next.get(i, 0.0)]
        if not ids:
            return []
        v = self.ride.values()
        out = []
        for can_id in ids:
            self._next[can_id] = max(self._next.get(can_id, now), now - self.schedule[can_id]) + self.schedule[can_id]
            out.append((can_id, self.frame(can_id, v)))
        return out

    def frame(self, can_id: int, v: dict[str, float]) -> bytes:
        neutral = v["gear_position"] == 0
        if can_id == 0x530:
            battery = min(max(round(v["battery_voltage"] * 10), 0), 255)
            return bytes([0x00, 0x00, 0x81 if neutral else 0x00, 0x00, 0x00, battery, 0x00, 0x00])
        if can_id == 0x532:
            return MASKED_FILLER
        if can_id == 0x542:
            parked = self.ride.mode != "ride"
            return bytes([0x30 if parked else 0x00] + [0x00] * 7)
        if can_id == 0x544:
            return bytes([min(max(round(v["throttle_position"] * 2), 0), 200)] + [0x00] * 7)
        if can_id == 0x550:
            clutch = 0x01 if v["clutch_lever_switch_state"] else 0x00
            high = 0x08 if v["vehicle_speed"] > 90 else 0x00
            return bytes([clutch | high, 0x00, 0x02 if v["low_beam"] else 0x00, 0x00, 0x00, 0x00])
        if can_id == 0x521:
            return bytes([0x00, min(max(round(v["vehicle_speed"]), 0), 255)] + [0x00] * 6)
        if can_id == 0x541:
            return bytes([0x00] * 5 + [min(max(round(v["engine_temperature"]), 0), 255), 0x00, 0x00])
        if can_id == 0x5C0:
            return bytes([0x00] * 5) + min(max(round(v["odometer_km"]), 0), 0xFFFFFF).to_bytes(3, "big")
        if can_id == 0x5C1:
            raw = min(max(round(v["engine_speed"]) * 4, 0), 0xFFFF)
            return raw.to_bytes(2, "big") + bytes(6)
        raise KeyError(f"no simulated frame for 0x{can_id:03X}")
