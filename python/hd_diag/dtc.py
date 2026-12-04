# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""DTC decoding - mirrors UdsHandler::formatDtcCode() and lookupHDDtcDescription() in the firmware."""
from __future__ import annotations

from dataclasses import dataclass

from .tables import dtc_descriptions

_LETTERS = "PCBU"

# Category fallbacks used by the firmware when a code is not in the database.
_FALLBACKS = {
    "P": "HD Powertrain / Engine Fault",
    "B": "HD Body / Lighting / Switch Fault",
    "C": "HD ABS / Chassis Brake Fault",
    "U": "HD CAN Bus Network Communication Loss",
}


def lookup_description(code: str | None) -> str:
    """Description for a code such as "P0107", "p0107" or "P0107-00" (same rules as the firmware)."""
    if not code or len(code) < 4:
        return "HD Diagnostic Trouble Code"
    clean = "".join(c for c in code if c not in "- ").upper()[:5]
    found = dtc_descriptions().get(clean)
    if found is not None:
        return found
    return _FALLBACKS.get(clean[:1], "HD Diagnostic Trouble Code")


def describe_status(status: int) -> str:
    if status & 0x08:
        return f"Confirmed Fault (0x{status:02X})"
    if status & 0x04:
        return f"Pending Fault (0x{status:02X})"
    if status & 0x01:
        return f"Test Failed (0x{status:02X})"
    return f"(0x{status:02X})"


@dataclass(frozen=True)
class DtcRecord:
    code: str          # e.g. "B2206-00": SAE code + failure-type byte
    base_code: str     # e.g. "B2206"
    raw_hex: str       # the 3 DTC bytes, e.g. "A20600"
    status: int        # UDS DTC status byte
    status_text: str   # e.g. "Confirmed Fault (0x08)"
    description: str


def decode_dtc(b0: int, b1: int, b2: int, status: int) -> DtcRecord:
    letter = _LETTERS[(b0 >> 6) & 0x03]
    base = f"{letter}{(b0 >> 4) & 0x03:X}{b0 & 0x0F:X}{(b1 >> 4) & 0x0F:X}{b1 & 0x0F:X}"
    return DtcRecord(code=f"{base}-{b2:02X}", base_code=base, raw_hex=f"{b0:02X}{b1:02X}{b2:02X}",
                     status=status, status_text=describe_status(status), description=lookup_description(base))


def decode_read_dtc_response(payload: bytes) -> list[DtcRecord]:
    """Decode a positive 0x19 02 response: 59 02 <availability mask> then 4-byte records (3 DTC bytes + status)."""
    if len(payload) < 3 or payload[0] != 0x59 or payload[1] != 0x02:
        raise ValueError(f"not a ReadDTCInformation(0x02) response: {payload.hex(' ')}")
    records = []
    body = payload[3:]
    for i in range(0, len(body) - 3, 4):
        records.append(decode_dtc(body[i], body[i + 1], body[i + 2], body[i + 3]))
    return records
