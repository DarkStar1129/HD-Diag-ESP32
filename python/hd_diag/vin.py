# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""VIN -> vehicle details. Port of src/diagnostics/vin_decode.cpp, using the same pattern table (vin.json)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .tables import _load

_YEAR_CODES = "ABCDEFGHJKLMNPRSTVWXY"     # VIN character 10: 2010 .. 2030 (the cycle repeats every 30 years)


@dataclass(frozen=True)
class VinInfo:
    vin: str
    manufacturer: str
    model: str        # family, e.g. "Touring"
    engine: str       # e.g. "1690 cc (Twin Cam 103)"
    type: str         # e.g. "Motorcycle (Custom)"
    range: str        # model-year range of the matched pattern, e.g. "2014-2016"
    year: int         # 0 = unknown
    country: str


def _country(vin: str) -> str:
    return {"1HD": "USA", "5HD": "USA", "932": "Brazil", "MEG": "India", "MLY": "Thailand"}.get(vin[:3], "")


def _year_candidate(code: str) -> int:
    if code in _YEAR_CODES:
        return 2010 + _YEAR_CODES.index(code)
    if "1" <= code <= "9":
        return 2000 + int(code)
    return 0


def decode_vin(vin: str | None) -> VinInfo | None:
    """Decode a 17-character VIN; None if it is not 17 characters or matches no pattern."""
    if not vin or len(vin) != 17:
        return None
    vin = vin.upper()
    key = vin[0] + vin[1] + vin[2] + vin[4] + vin[5] + vin[6] + vin[9]
    data = _load("vin.json")
    for pattern, man, fam, eng, typ in data["table"]:
        if any(p != "#" and p != k for p, k in zip(pattern, key)):
            continue
        type_text, _, range_part = data["types"][typ].partition("|")
        low, high, range_text = 0, 9999, ""
        match = re.match(r"\((\d+)(?:-(\d*))?\)", range_part)
        if match:
            range_text = range_part[1:range_part.index(")")]
            low = int(match.group(1))
            if match.group(2) is None:            # "(2014)" - a single year
                high = low
            elif match.group(2):                  # "(2014-2016)"
                high = int(match.group(2))
        year = _year_candidate(vin[9])
        if year and not (low <= year <= high) and low <= year - 30 <= high:
            year -= 30
        return VinInfo(vin=vin, manufacturer=data["manufacturers"][man], model=data["families"][fam],
                       engine=data["engines"][eng], type=type_text, range=range_text, year=year,
                       country=_country(vin))
    return None
