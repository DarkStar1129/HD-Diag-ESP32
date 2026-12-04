# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Data tables generated from the firmware headers by python/tools/gen_tables.py (do not edit the JSON by hand)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources


@lru_cache(maxsize=None)
def _load(name: str) -> dict:
    return json.loads(resources.files("hd_diag.data").joinpath(name).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Module:
    name: str            # e.g. "ECM"
    description: str     # e.g. "Engine Control Module"
    request_id: int      # tester -> module, e.g. 0x7E0
    response_id: int     # module -> tester, e.g. 0x7E8


def modules() -> list[Module]:
    """Every HD module the firmware knows, in the firmware's order."""
    return [Module(**m) for m in _load("modules.json")["modules"]]


def module(name_or_id: str | int) -> Module:
    """Look a module up by name ("ECM", case-insensitive) or request ID (0x7E0)."""
    for m in modules():
        if (isinstance(name_or_id, int) and m.request_id == name_or_id) or \
           (isinstance(name_or_id, str) and m.name.lower() == name_or_id.lower()):
            return m
    raise KeyError(f"unknown module: {name_or_id!r}")


def service_ids() -> dict[str, int]:
    return dict(_load("modules.json")["services"])


def did_ids() -> dict[str, int]:
    return dict(_load("modules.json")["dids"])


def dtc_descriptions() -> dict[str, str]:
    """Base code (e.g. "P0107") -> English description, from the firmware's offline database."""
    return _load("dtc_db.json")["codes"]


def ecu_info() -> dict:
    """ECU identification items per module (sets selected by part-number prefix rules), plus enums."""
    return _load("ecu_info.json")
