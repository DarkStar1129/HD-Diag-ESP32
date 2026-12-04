# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Text helpers that must behave exactly like the firmware's."""
from __future__ import annotations


def clean_ascii(raw: bytes) -> str:
    """Port of UdsHandler::cleanAsciiString(): readable text from a DID value, or hex if it is not text.

    - Trailing 0x00 / 0xFF / control / non-ASCII / '.' bytes are dropped, leading 0x00 / 0xFF bytes too.
    - If at least 2 characters and at least 60 % of the rest are printable, non-printable bytes become '.',
      and trailing dots are cut.
    - Otherwise the raw bytes are shown as hex ("01 2A FF").
    """
    end = len(raw)
    while end > 0 and (raw[end - 1] in (0x00, 0xFF) or raw[end - 1] < 32 or raw[end - 1] > 126 or raw[end - 1] == ord(".")):
        end -= 1
    start = 0
    while start < end and raw[start] in (0x00, 0xFF):
        start += 1
    printable = sum(1 for c in raw[start:end] if 32 <= c <= 126)
    if end > start and printable >= 2 and (printable * 10) // (end - start) >= 6:
        text = "".join(chr(c) if 32 <= c <= 126 else "." for c in raw[start:end]).rstrip(".")
        if text:
            return text
    return " ".join(f"{b:02X}" for b in raw)
