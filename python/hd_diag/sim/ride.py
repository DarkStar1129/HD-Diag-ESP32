# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Synthetic live data for the simulated bike: a made-up ride, encoded into DID 0x0200 replies.

`RideModel` produces plausible, smoothly changing values (a 90-second loop: idle, pull away through the gears,
cruise, slow down with the turn signal on, stop). The encoders turn those values into the raw bytes each module's
firmware layout expects - the exact inverse of hd_diag.live's decoders - so the whole live-data path can be tested
without a motorcycle. None of this is recorded from a real bike.
"""
from __future__ import annotations

import math
import time
from collections.abc import Callable

from ..live import _data

CYCLE = 90.0                     # seconds per simulated ride loop
MODES = {"ride": "Riding (90 s loop)", "idle": "Parked, engine idling", "engine_off": "Parked, ignition on, engine off"}
GEAR_TOP_KMH = [0, 25, 42, 60, 78, 95, 200]   # upshift points (km/h) for gears 1..6
MC_FULL_KPA = 3200.0             # master-cylinder pressure with the lever / pedal fully applied


def _smooth(x: float) -> float:
    """0..1 ease-in-out."""
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


class RideModel:
    """Values of one simulated ride at the current time. Pass `clock` (seconds) to drive it from a test.

    `mode` (see MODES) parks the bike - stationary with the engine idling, or with the engine off - so output tests
    that need a stationary bike or a stopped engine can be tried. `battery_offset` (volts) simulates a weak battery.

    Brakes (for the guided ABS bleed): `front_brake` / `rear_brake` are the lever / pedal positions (0..1, the
    master-cylinder pressure follows); `brake_pumping` has the operator pumping both, so the pressure swings.
    `abs_pump` reports whether the ABS pump motor runs (the simulated ABS sets it).
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic, odometer_km: float = 12_345.678):
        self.clock = clock
        self.mode = "ride"
        self.battery_offset = 0.0
        self.start = clock()
        self.odometer_km = odometer_km
        self.trip_a_km = 152.4
        self.trip_b_km = 37.9
        self._last_t: float | None = None
        self.front_brake = 0.0
        self.rear_brake = 0.0
        self.brake_pumping = False
        self.abs_pump: Callable[[], bool] = lambda: False

    # ---- the ride profile -------------------------------------------------------------------------------------
    @staticmethod
    def speed_at(phase: float) -> tuple[float, str]:
        """Vehicle speed (km/h) and what the rider is doing at `phase` seconds into the loop."""
        if phase < 10:
            return 0.0, "idle"
        if phase < 40:
            return 100.0 * _smooth((phase - 10) / 30), "accelerate"
        if phase < 60:
            return 100.0 + 2.0 * math.sin(phase / 3), "cruise"
        if phase < 80:
            return 100.0 * (1 - _smooth((phase - 60) / 20)), "brake"
        return 0.0, "idle"

    def values(self) -> dict[str, float]:
        """Every simulated quantity, keyed by the firmware's live-data key names (km/h, °C, kPa, V, ms...)."""
        t = self.clock() - self.start
        if self._last_t is not None:                     # distance since the last read (for odometer / trips)
            dt = min(max(t - self._last_t, 0.0), 5.0)
            km = self.speed_at((t - dt / 2) % CYCLE)[0] * dt / 3600 if self.mode == "ride" else 0.0
            self.odometer_km += km
            self.trip_a_km += km
            self.trip_b_km += km
        self._last_t = t

        phase = t % CYCLE if self.mode == "ride" else 5.0
        speed, mode = self.speed_at(phase)
        speed = max(speed, 0.0)
        gear = 0 if mode == "idle" else next(g for g in range(1, 7) if speed < GEAR_TOP_KMH[g])
        lo, hi = GEAR_TOP_KMH[gear - 1], GEAR_TOP_KMH[gear] if gear else 1
        in_band = (speed - lo) / max(hi - lo, 1) if gear else 0.0
        if mode == "idle":
            rpm = 950 + 25 * math.sin(t * 2.1)
        elif mode == "cruise":
            rpm = 2750 + 40 * math.sin(t / 3)
        else:
            rpm = 1500 + 2600 * min(max(in_band, 0.0), 1.0) if gear < 6 else 1500 + speed * 13
        throttle = {"idle": 0.4, "accelerate": 38 + 14 * math.sin(t), "cruise": 17 + 2 * math.sin(t / 2),
                    "brake": 0.0}[mode]
        warm = _smooth(t / 300)                                # warms up over the first 5 minutes
        engine_temp = 95 + 65 * warm + 3 * math.sin(t / 7)
        map_kpa = 32 + throttle * 1.15
        battery = 14.15 + 0.08 * math.sin(t * 0.7)
        if self.mode == "engine_off":                         # not charging; nothing turning
            rpm, throttle, battery = 0.0, 0.0, 12.6 + 0.02 * math.sin(t * 0.7)
        battery += self.battery_offset
        blink = mode == "brake" and (t * 1.5) % 1 < 0.5        # left turn signal, 1.5 flashes per second
        braking = mode == "brake" or (mode == "idle" and phase > 80)
        front_mc, rear_mc = (1400.0, 900.0) if braking and self.mode == "ride" else (0.0, 0.0)
        front_mc = max(front_mc, self.front_brake * MC_FULL_KPA)
        rear_mc = max(rear_mc, self.rear_brake * MC_FULL_KPA)
        if self.brake_pumping:
            front_mc = rear_mc = 1700 + 1500 * math.sin(t * 2 * math.pi * 1.2)
        o2 = 0.45 + 0.38 * math.sin(t * 2 * math.pi * 1.3)
        values = {
            # engine
            "battery_voltage": battery, "map_kpa": map_kpa, "map_volts": 0.6 + map_kpa * 0.045,
            "engine_temperature": engine_temp, "engine_temperature_sensor": 2.6 - engine_temp * 0.01,
            "intake_air_temperature": 32 + 8 * warm, "intake_air_temperature_sensor": 2.2,
            "throttle_position": throttle, "throttle_position_sensor_1": 0.55 + throttle * 0.04,
            "throttle_position_sensor_2": 4.45 - throttle * 0.04, "twistgrip_position": throttle * 1.05,
            "twistgrip_sensor_1": 0.6 + throttle * 0.04, "twistgrip_sensor_2": 4.4 - throttle * 0.04,
            "idle_set_speed": 952, "engine_speed": rpm, "vehicle_speed": speed,
            "front_closed_loop_integrator": 100 + 3 * math.sin(t * 0.9),
            "rear_closed_loop_integrator": 100 + 3 * math.cos(t * 0.8),
            "front_adaptive_fuel_value": 101.5, "rear_adaptive_fuel_value": 99.2,
            "front_oxygen_sensor": o2, "rear_oxygen_sensor": 0.45 + 0.38 * math.sin(t * 2 * math.pi * 1.3 + 1.2),
            "injector_time_front": 2.4 + throttle * 0.09, "injector_time_rear": 2.5 + throttle * 0.09,
            "spark_advance_front": 14 + min(rpm, 4000) / 200 - throttle / 8,
            "spark_advance_rear": 13 + min(rpm, 4000) / 200 - throttle / 8,
            "front_spark_knock_retard": 0.0, "rear_spark_knock_retard": 0.5 if throttle > 45 else 0.0,
            "idle_air_control_steps": 38 if mode == "idle" else 0,
            "run_mode_flag": 1, "tssm_security_state": 0, "bank_angle_sensor_mode": 0,
            "neutral_switch_input": 1 if gear == 0 else 0, "clutch_lever_switch_state": 1 if gear == 0 else 0,
            "gear_position": gear, "cruise_brake_input": 1 if braking else 0,
            "cruise_set": 0, "cruise_res": 0, "cruise_enable_switch": 1, "cruise_mode": 1 if mode == "cruise" else 0,
            "cruise_rolloff_input": 0,
            # ABS
            "front_wheel_speed": speed * 1.004, "rear_wheel_speed": speed, "rear_right_wheel_speed": speed,
            "abs_ecu_module_voltage": battery - 0.2, "front_brake_switch": 1 if front_mc > 300 else 0,
            "rear_brake_switch": 1 if rear_mc > 300 else 0, "abs_enabled": 1,
            "front_master_cylinder_pressure": front_mc, "rear_master_cylinder_pressure": rear_mc,
            "front_caliper_circuit_pressure": front_mc * 0.97, "rear_caliper_circuit_pressure": rear_mc * 0.97,
            "pump_motor_status": 1 if self.abs_pump() else 0,
            # BCM
            "system_voltage": battery - 0.1, "fuel_pump": 1, "low_beam": 1, "run_position_lights": 1,
            "front_left_turn": 1 if blink else 0, "rear_left_turn": 1 if blink else 0,
            "left_turn_switch_input": 1 if mode == "brake" else 0, "brake_lamp": 1 if braking else 0,
            "switched_power": 1, "system_power": 1, "accessory_power": 1,
            # speedometer / other modules
            "odometer_km": self.odometer_km, "trip_a_displayed": self.trip_a_km, "trip_b_displayed": self.trip_b_km,
            "left_turn_telltale": 1 if blink else 0, "left_turn_indicator": 1 if blink else 0,
            "neutral_indicator_lamp": 1 if gear == 0 else 0, "neutral_telltale": 1 if gear == 0 else 0,
            "fuel_level_percent": max(5.0, 78 - t / 60), "battery_voltage_speedometer": battery - 0.15,
            "security_state": 1, "engine_run_switch": 1,
        }
        if self.mode == "engine_off":
            values.update({"injector_time_front": 0.0, "injector_time_rear": 0.0, "front_oxygen_sensor": 0.45,
                           "rear_oxygen_sensor": 0.45, "idle_air_control_steps": 0, "run_mode_flag": 0,
                           "spark_advance_front": 0.0, "spark_advance_rear": 0.0, "map_kpa": 98.0})
        return values


# ---- encoders (inverse of hd_diag.live) ----------------------------------------------------------------------
def _put(buf: bytearray, offset: int, length: int, value: float, scale: float, add: float = 0.0) -> None:
    if length == 0 or scale == 0 or offset + length > len(buf):
        return
    raw = round((value - add) / scale)
    raw = min(max(raw, 0), (1 << (8 * length)) - 1)
    buf[offset:offset + length] = raw.to_bytes(length, "big")


def _flag(buf: bytearray, offset: int, mask: int, on: bool) -> None:
    if mask == 0 or offset >= len(buf):
        return
    buf[offset] = (buf[offset] | mask) if on else (buf[offset] & ~mask & 0xFF)


def encode_ecm(values: dict[str, float], family: str, length: int = 77) -> bytes:
    d = _data()["ecm"]
    buf = bytearray(length)
    rows = d["maps"][family]
    for index, (key, offset, size, mask, scale, add) in enumerate(rows):
        if key not in values or size == 0:
            continue
        if index < d["first_flag_index"]:
            _put(buf, offset, size, values[key], scale, add)
        elif key == "gear_position":
            buf[offset] = int(values[key]) & 0xFF
    for index, (key, offset, size, mask, _scale, _add) in enumerate(rows):   # flags last: they share bytes
        if index >= d["first_flag_index"] and key != "gear_position" and key in values and size:
            _flag(buf, offset, mask, bool(values[key]))
    return bytes(buf)


def encode_abs(values: dict[str, float], family: str, length: int = 20) -> bytes:
    fm = _data()["abs"]["maps"][family]
    buf = bytearray(length)
    for key, offset, size, scale, add in fm["values"]:
        if key in values:
            _put(buf, offset, size, values[key], scale, add)
    for key, offset, mask in fm["states"]:
        if key in values:
            _flag(buf, offset, mask, bool(values[key]))
    return bytes(buf)


def encode_bcm(values: dict[str, float], family: str, length: int = 48) -> bytes:
    fm = _data()["bcm"]["maps"][family]
    buf = bytearray(length)
    offset, size, scale = fm["voltage"]
    if "system_voltage" in values:
        _put(buf, offset, size, values["system_voltage"], scale)
    for key, offset, mask in fm["states"]:
        if key in values:
            _flag(buf, offset, mask, bool(values[key]))
    return bytes(buf)


def encode_gen(values: dict[str, float], module: str, layout_name: str) -> bytes:
    m = _data()["gen"]["modules"]["SPDO" if module == "SPEEDO" else module]
    layout = next(lay for lay in m["layouts"] if lay["name"] == layout_name)
    buf = bytearray(max(pos + n for _k, _kind, n, pos, _m, _s in layout["items"]))
    for key, kind, n, pos, mask, scale in layout["items"]:
        if key not in values:
            continue
        if kind == "flag":
            _flag(buf, pos, mask, bool(values[key]))
        else:
            _put(buf, pos, n, values[key], scale)
    return bytes(buf)
