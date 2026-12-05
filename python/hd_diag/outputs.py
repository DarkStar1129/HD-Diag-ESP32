# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Output-test catalogue (generated from the firmware's *_outputs_data.h tables).

Which tests a module offers depends on its software: the firmware reads its calibration ID / part number and
picks a test set ("profile") by the longest matching prefix. This module only describes the tests; running them
(with every safety rule) is the output engine's job.

    profile = select_profile("ECM", "41000706")      # -> Profile("64B6A0", [...])
    for kind in profile.kinds: print(kind.name, kind.mode)
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from .tables import _load


@dataclass(frozen=True)
class Step:
    value: int           # shown to the user (rpm, %, km/h)
    request: str         # full request, hex


@dataclass(frozen=True)
class OutputKind:
    key: str
    name: str
    mode: str            # "pulse" (runs delay_s, then returns control), "onoff", "adjust" (stepped values)
    secure: bool         # may need security access (unlocked only if the module asks for it)
    engine: str          # what the engine must be doing to start it: "running", "off" or "any"
    delay_s: int         # pulse length
    start: str           # pulse: the request that starts it; adjust: the "arm" request
    on: str
    off: str
    ret: str             # pulse: the request that returns control after delay_s
    end: tuple[str, ...] # release sequence (onoff / adjust)
    warn: str            # shown before starting, if any
    steps: tuple[Step, ...]


@dataclass(frozen=True)
class Profile:
    index: int
    name: str
    kinds: tuple[OutputKind, ...]


@lru_cache(maxsize=None)
def _data() -> dict:
    return _load("outputs.json")["modules"]


def output_modules() -> list[str]:
    """Modules with output tests (ECM, ABS, BCM, SPEEDO)."""
    return list(_data())


def _module(module: str) -> dict:
    try:
        return _data()[module]
    except KeyError:
        raise KeyError(f"{module} has no output tests (modules with tests: {', '.join(output_modules())})") from None


@lru_cache(maxsize=None)
def kinds(module: str) -> dict[str, OutputKind]:
    return {k["key"]: OutputKind(k["key"], k["name"], k["mode"], k["secure"], k["engine"], k["delay_s"], k["start"],
                                 k["on"], k["off"], k["ret"], tuple(k["end"]), k["warn"],
                                 tuple(Step(s["value"], s["request"]) for s in k["steps"]))
            for k in _module(module)["kinds"]}


def profiles(module: str) -> list[Profile]:
    all_kinds = kinds(module)
    return [Profile(i, p["name"], tuple(all_kinds[k] for k in p["kinds"]))
            for i, p in enumerate(_module(module)["profiles"])]


def profile_index(module: str, ident: str | None) -> int:
    """Port of the firmware's classifyProfileFrom*(): longest matching prefix, else the default (-1 = none).
    `ident` None or "" (could not be read) gives the default, as in the firmware."""
    m = _module(module)
    best, profile = 0, m["default_profile"]
    for prefix, index in m["rules"]:
        if len(prefix) > best and (ident or "").startswith(prefix):
            best, profile = len(prefix), index
    return profile


def select_profile(module: str, ident: str | None) -> Profile | None:
    """The test set for a module with this calibration ID / part number; None if the database defines none."""
    index = profile_index(module, ident)
    return profiles(module)[index] if index >= 0 else None


def id_dids(module: str) -> tuple[int, ...]:
    """DIDs read (in this order, first readable one wins) to pick the test set - as each firmware engine does."""
    return tuple(_module(module)["id_dids"])


def limits(module: str) -> dict:
    """engine_running_rpm, onoff_max_s, adjust_max_s, keepalive_s, low_battery_v (None = not checked)."""
    return dict(_module(module)["limits"])
