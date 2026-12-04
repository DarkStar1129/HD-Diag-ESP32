# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Live data (DID 0x0200 "read module inputs") - ports of the firmware's decoders, driven by live_data.json.

Each module answers DID 0x0200 with a block of raw bytes. Which byte means what depends on the module's
software, so the firmware (and this port) first reads the module's calibration ID / part number, picks the
matching layout, then decodes every reply with it:

    layout = identify_layout(client, tables.module("ECM"))     # reads F1ED / F193, picks e.g. "M8"
    frame = decode(layout, client.read_did(ecm, 0x0200))         # -> LiveFrame with LiveValue items

The rules match src/core/config.h (classify*CalibrationId) and src/core/uds_handler.cpp (parse*Inputs0200);
tests/test_live_parity.py compiles that C++ and compares the results.
"""
from __future__ import annotations

import struct
import time
from dataclasses import dataclass, field
from functools import lru_cache

from .tables import Module, _load
from .text import clean_ascii

LIVE_DID = 0x0200

# Modules that report their family through the part number first (they answer NRC 0x31 to F1ED).
_PARTS_FIRST = ("BCM", "SCM", "LHC", "RHC")
_PARTS_FIRST_DIDS = (0xF1EA, 0xF1EE, 0xF1ED, 0xF193)
_CAL_FIRST_DIDS = (0xF1ED, 0xF193)

# The firmware module table calls the instrument cluster "SPDO"; the module list calls it SPEEDO.
_GEN_ALIASES = {"SPEEDO": "SPDO"}

# The generic modules' unit names as the web UI spells them -> the spelling used everywhere else.
_UNIT_NAMES = {"Volts": "V", "KM": "km", "Km/h": "km/h"}

# ECM on/off wording per key (uds_handler.cpp parseEcmInputs0200 step 2); anything else is On/Off.
_ECM_STATE_TEXT = {
    "tssm_security_state": ("Armed", "Disarmed"),
    "bank_angle_sensor_mode": ("Tipped", "Run Mode"),
    "neutral_switch_input": ("In Neutral", "In Gear"),
    "clutch_lever_switch_state": ("Pressed", "Released"),
}


def _f32(x: float) -> float:
    """Round to a 32-bit float, the precision the firmware computes in."""
    return struct.unpack("<f", struct.pack("<f", x))[0]


@lru_cache(maxsize=None)
def _data() -> dict:
    return _load("live_data.json")


@dataclass(frozen=True)
class LiveValue:
    key: str
    label: str
    unit: str            # firmware units: km/h, °C, kPa, V, ...
    value: float | None  # None = not available in this layout ("N/A"); flags are 1.0 / 0.0
    text: str            # what the firmware's web UI shows (number with the usual decimals, or the state wording)
    discrete: bool = False
    decimals: int = 2


@dataclass
class LiveFrame:
    module: str
    layout: str
    values: list[LiveValue]
    raw: bytes = b""
    timestamp: float = field(default_factory=time.time)

    def get(self, key: str) -> LiveValue | None:
        for item in self.values:
            if item.key == key:
                return item
        return None

    def as_dict(self) -> dict[str, float | None]:
        return {v.key: v.value for v in self.values}


@dataclass(frozen=True)
class Layout:
    """Which DID 0x0200 layout a module uses, and why."""
    module: str          # ECM, ABS, BCM, SCM, LHC, RHC, EHCU, SPEEDO
    family: str          # e.g. "M8", "C", "SPDO-E"
    rule: str            # the calibration prefix that matched, or "default"
    id_string: str = ""  # the calibration ID / part number it was chosen from
    by_rule: bool = True # BCM only: False lets the reply length pick the layout, like the firmware

    @property
    def description(self) -> str:
        source = f" from {self.id_string}" if self.id_string else ""
        return f"{self.module} layout {self.family} (rule '{self.rule}'{source})"


# ---- "which layout" rules ------------------------------------------------------------------------------------
def _trim(cal: str | None) -> str:
    return (cal or "").lstrip(" \t")


def classify_ecm(cal: str | None) -> tuple[str, str]:
    """Port of classifyCalibrationId(): ECM calibration ID -> (family, rule)."""
    d = _data()["ecm"]
    cal = _trim(cal)
    if not cal:
        return d["default_family"], "default"
    if "XL" in cal.upper():
        return "XL", "contains XL"
    for prefix, family in d["prefix_rules"]:
        if cal.startswith(prefix):
            return family, prefix
    if len(cal) >= 3 and all("0" <= c <= "9" for c in cal[:3]) and int(cal[:3]) < d["cable_numeric_limit"]:
        return "TC_CABLE", "numeric < 300"
    return d["default_family"], "default"


def classify_abs(cal: str | None) -> tuple[str, str]:
    """Port of classifyAbsCalibrationId(): first matching prefix in table order."""
    d = _data()["abs"]
    cal = _trim(cal)
    for prefix, family in d["rules"]:
        if cal.startswith(prefix):
            return family, prefix
    return d["default_family"], "default"


def classify_bcm(cal: str | None) -> tuple[str, str]:
    """Port of classifyBcmCalibrationId(): the longest matching prefix wins."""
    d = _data()["bcm"]
    cal = _trim(cal)
    best, family, rule = 0, d["default_family"], "default"
    for prefix, fam in d["rules"]:
        if len(prefix) > best and cal.startswith(prefix):
            best, family, rule = len(prefix), fam, prefix
    return family, rule


def _gen_module(name: str) -> dict | None:
    return _data()["gen"]["modules"].get(_GEN_ALIASES.get(name, name))


def classify_gen(module: str, cal: str | None) -> tuple[int, str]:
    """Port of classifyGenCalibrationId(): longest matching prefix (no blank trimming), else the default layout."""
    m = _gen_module(module)
    if m is None:
        raise KeyError(f"{module} has no live-data layout")
    best, layout, rule = 0, m["default_layout"], "default"
    for prefix, index in m["rules"]:
        if len(prefix) > best and (cal or "").startswith(prefix):
            best, layout, rule = len(prefix), index, prefix
    return layout, rule


def supported_modules() -> list[str]:
    """Modules with a DID 0x0200 decoder (names as in the module list)."""
    gen = [name for name in _data()["gen"]["modules"]]
    return ["ECM", "ABS", "BCM"] + [{v: k for k, v in _GEN_ALIASES.items()}.get(n, n) for n in gen]


def choose_layout(module: str, id_string: str | None) -> Layout:
    """Pick the layout for `module` from its calibration ID / part number (None or "" = could not be read)."""
    ident = (id_string or "").strip("\x00")
    if module == "ECM":
        family, rule = classify_ecm(ident)
        return Layout(module, family, rule, ident)
    if module == "ABS":
        family, rule = classify_abs(ident)
        return Layout(module, family, rule, ident)
    if module == "BCM":
        family, rule = classify_bcm(ident)
        return Layout(module, family, rule, ident, by_rule=rule != "default")
    m = _gen_module(module)
    if m is None:
        raise KeyError(f"{module} has no live-data layout")
    index, rule = classify_gen(module, ident) if ident else (m["default_layout"], "default")
    return Layout(module, m["layouts"][index]["name"], rule, ident)


def family_id_dids(module: str) -> tuple[int, ...]:
    """DIDs read (in order, first readable one wins) to pick the layout - readFamilyIdString() in the firmware."""
    if module == "ECM":
        return _CAL_FIRST_DIDS
    return _PARTS_FIRST_DIDS if module in _PARTS_FIRST else _CAL_FIRST_DIDS


def identify_layout(client, module: Module) -> Layout:
    """Read the module's calibration ID / part number and pick its layout (the default if none can be read)."""
    from .uds import UdsError
    for did in family_id_dids(module.name):
        try:
            text = clean_ascii(client.read_did(module, did))
        except UdsError:
            continue
        if text:
            return choose_layout(module.name, text)
    return choose_layout(module.name, None)


# ---- decoders --------------------------------------------------------------------------------------------------
def _meta(section: str) -> dict[str, dict]:
    return {p["key"]: p for p in _data()[section]["params"]}


def _fmt(value: float, decimals: int) -> str:
    return f"{value:.{decimals}f}"


def _raw(payload: bytes, offset: int, length: int) -> int:
    raw = 0
    for b in payload[offset:offset + length]:
        raw = (raw << 8) | b
    return raw


def _states(payload: bytes, rows: list) -> dict[str, bool]:
    """On/off states that fit in the reply: (byte & mask) == mask. A key listed twice is on if either bit is set."""
    states: dict[str, bool] = {}
    for key, offset, mask in rows:
        if offset < len(payload):
            states[key] = states.get(key, False) or (payload[offset] & mask) == mask
    return states


def _scaled(raw: int, scale: float, add: float = 0.0) -> float:
    value = _f32(_f32(raw) * _f32(scale))          # (float)raw * scale: 4-byte raws lose precision too
    return _f32(value + _f32(add)) if add else value


def decode_ecm(payload: bytes, family: str) -> LiveFrame | None:
    """Port of parseEcmInputs0200(): `payload` is the reply after "62 02 00". None if too short to decode."""
    if len(payload) < 65:
        return None
    if len(payload) >= 68 and payload[:3] == b"\x62\x02\x00":
        payload = payload[3:]
    if len(payload) < 42:
        return None
    d = _data()["ecm"]
    rows = d["maps"].get(family, d["maps"][d["unknown_family_map"]])
    meta = _meta("ecm")
    first_flag = d["first_flag_index"]
    values = []
    for index, (key, offset, length, mask, scale, add) in enumerate(rows):
        info = meta.get(key, {"label": key, "unit": ""})
        discrete = index >= first_flag
        decimals = info.get("decimals", 2)
        if (offset == 0 and length == 0) or offset + length > len(payload):
            values.append(LiveValue(key, info["label"], info["unit"], None, "N/A", discrete, decimals))
        elif not discrete:
            v = _scaled(_raw(payload, offset, length), scale, add)
            values.append(LiveValue(key, info["label"], info["unit"], v, _fmt(v, decimals), False, decimals))
        elif key == "gear_position":
            gear = payload[offset]
            values.append(LiveValue(key, info["label"], "", float(gear), "Neutral" if gear == 0 else f"Gear {gear}",
                                    True, 0))
        else:
            on = (payload[offset] & mask) == mask
            on_text, off_text = _ECM_STATE_TEXT.get(key, ("on", "off") if key.startswith("cruise_") else ("On", "Off"))
            values.append(LiveValue(key, info["label"], "", 1.0 if on else 0.0, on_text if on else off_text, True, 0))
    return LiveFrame("ECM", family, values, bytes(payload))


def decode_abs(payload: bytes, family: str) -> LiveFrame | None:
    """Port of parseAbsInputs0200(): items beyond the reply are left out. None if nothing could be decoded."""
    if not payload:
        return None
    d = _data()["abs"]
    fm = d["maps"][family]
    meta = _meta("abs")
    values = []
    for key, offset, length, scale, add in fm["values"]:
        if offset + length > len(payload):
            continue
        info = meta[key]
        v = _scaled(_raw(payload, offset, length), scale, add)
        values.append(LiveValue(key, info["label"], info["unit"], v, _fmt(v, info.get("decimals", 2)), False,
                                info.get("decimals", 2)))
    states = _states(payload, fm["states"])
    for key, on in states.items():
        on_text, off_text = d["state_text"][key]
        values.append(LiveValue(key, meta[key]["label"], "", 1.0 if on else 0.0, on_text if on else off_text, True, 0))
    if not values:
        return None
    order = {p["key"]: i for i, p in enumerate(d["params"])}       # the web UI's row order
    values.sort(key=lambda v: order.get(v.key, len(order)))
    return LiveFrame("ABS", family, values, bytes(payload))


def bcm_family_for(layout: Layout, payload_length: int) -> str:
    """The BCM family actually used: from the ID when a rule matched, otherwise from the reply length."""
    if layout.by_rule:
        return layout.family
    d = _data()["bcm"]
    return d["unmatched_long_family"] if payload_length >= d["unmatched_long_min_length"] else d["unmatched_short_family"]


def decode_bcm(payload: bytes, family: str) -> LiveFrame | None:
    """Port of parseBcmInputs0200() for an already-chosen family (see bcm_family_for)."""
    if not payload:
        return None
    d = _data()["bcm"]
    fm = d["maps"][family]
    meta = _meta("bcm")
    values = []
    offset, length, scale = fm["voltage"]
    if offset + length <= len(payload):
        info = meta["system_voltage"]
        v = _scaled(_raw(payload, offset, length), scale)
        values.append(LiveValue("system_voltage", info["label"], info["unit"], v, _fmt(v, info.get("decimals", 2)),
                                False, info.get("decimals", 2)))
    states = _states(payload, fm["states"])
    for key in d["state_text"]:                                         # firmware order (BcmStateIdx)
        if key in states:
            on_text, off_text = d["state_text"][key]
            values.append(LiveValue(key, meta[key]["label"], "", 1.0 if states[key] else 0.0,
                                    on_text if states[key] else off_text, True, 0))
    if not values:
        return None
    return LiveFrame("BCM", family, values, bytes(payload))


def decode_gen(module: str, payload: bytes, layout_name: str) -> LiveFrame | None:
    """Port of parseGenInputs0200() (SCM, LHC, RHC, EHCU, SPEEDO)."""
    m = _gen_module(module)
    if m is None or not payload:
        return None
    layout = next((lay for lay in m["layouts"] if lay["name"] == layout_name), m["layouts"][m["default_layout"]])
    meta = _data()["gen"]["meta"]
    values = []
    for key, kind, nbytes, pos, mask, scale in layout["items"]:
        if pos + nbytes > len(payload):
            continue
        info = meta.get(key, {"label": key, "unit": "", "t": "v", "dec": 2})
        if kind == "flag":
            on = (payload[pos] & mask) != 0
            values.append(LiveValue(key, info["label"], "", 1.0 if on else 0.0,
                                    info.get("on", "on") if on else info.get("off", "off"), True, 0))
        else:
            v = _scaled(_raw(payload, pos, nbytes), scale)
            dec = info.get("dec", 2)
            unit = _UNIT_NAMES.get(info.get("unit", ""), info.get("unit", ""))
            values.append(LiveValue(key, info["label"], unit, v, _fmt(v, dec), False, dec))
    if not values:
        return None
    return LiveFrame(module, layout["name"], values, bytes(payload))


def decode(layout: Layout, payload: bytes) -> LiveFrame | None:
    """Decode a DID 0x0200 reply (the bytes after "62 02 00") with a module's layout."""
    if layout.module == "ECM":
        return decode_ecm(payload, layout.family)
    if layout.module == "ABS":
        return decode_abs(payload, layout.family)
    if layout.module == "BCM":
        return decode_bcm(payload, bcm_family_for(layout, len(payload)))
    return decode_gen(layout.module, payload, layout.family)


# ---- units -------------------------------------------------------------------------------------------------------
KMH_PER_MPH = 1.609344


def to_display_units(value: LiveValue, imperial: bool) -> tuple[float | None, str, str]:
    """(value, unit, text) for showing `value` in metric or imperial units (speed, distance, temperature)."""
    if not imperial or value.value is None or value.discrete:
        return value.value, value.unit, value.text
    unit = value.unit
    low = unit.lower()
    if low == "km/h":
        v, unit = value.value / KMH_PER_MPH, "mph"
    elif low == "km":
        v, unit = value.value / KMH_PER_MPH, "mi"
    elif unit == "°C":
        v, unit = value.value * 9 / 5 + 32, "°F"
    else:
        return value.value, value.unit, value.text
    return v, unit, _fmt(v, value.decimals)
