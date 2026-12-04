# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Polling live data from one or more modules, and recording it to CSV.

    session = LiveSession(client, [tables.module("ECM"), tables.module("ABS")])
    session.identify()                      # pick each module's DID 0x0200 layout (reads its calibration ID)
    sample = session.poll()                 # one reply from every module -> LiveSample
    print(sample.frames["ECM"].get("engine_speed").text)

Read-only: DID 0x0200 is a plain ReadDataByIdentifier, the same request the ESP32 makes for "Read Module Inputs".
"""
from __future__ import annotations

import csv
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from .live import LIVE_DID, Layout, LiveFrame, decode, identify_layout, supported_modules, to_display_units
from .tables import Module
from .uds import NoResponse, UdsError

KEEPALIVE_INTERVAL = 2.0      # seconds between TesterPresent (3E 80) messages, like the firmware


@dataclass
class LiveSample:
    timestamp: float
    frames: dict[str, LiveFrame] = field(default_factory=dict)      # module name -> decoded reply
    errors: dict[str, str] = field(default_factory=dict)            # module name -> why it has no frame


class LiveSession:
    def __init__(self, client, modules: list[Module], keepalive: float = KEEPALIVE_INTERVAL,
                 clock=time.monotonic):
        unsupported = [m.name for m in modules if m.name not in supported_modules()]
        if unsupported:
            raise ValueError(f"no live data for {', '.join(unsupported)} "
                             f"(supported: {', '.join(supported_modules())})")
        self.client = client
        self.modules = list(modules)
        self.layouts: dict[str, Layout] = {}
        self.keepalive = keepalive
        self.clock = clock
        self._last_keepalive = clock()

    def identify(self) -> dict[str, Layout]:
        """Read each module's calibration ID / part number and choose its layout (the default if unreadable)."""
        for m in self.modules:
            self.layouts[m.name] = identify_layout(self.client, m)
        return self.layouts

    def poll(self) -> LiveSample:
        """Read DID 0x0200 from every module once. Errors are reported per module, never raised."""
        if not self.layouts:
            self.identify()
        sample = LiveSample(timestamp=time.time())
        for m in self.modules:
            try:
                frame = decode(self.layouts[m.name], self.client.read_did(m, LIVE_DID))
            except NoResponse:
                sample.errors[m.name] = "no answer"
                continue
            except UdsError as exc:
                sample.errors[m.name] = str(exc)
                continue
            if frame is None:
                sample.errors[m.name] = "reply too short to decode"
            else:
                frame.timestamp = sample.timestamp
                sample.frames[m.name] = frame
        self._keep_alive()
        return sample

    def _keep_alive(self) -> None:
        now = self.clock()
        if now - self._last_keepalive < self.keepalive:
            return
        self._last_keepalive = now
        for m in self.modules:
            try:
                self.client.tester_present(m)
            except UdsError:
                pass


class CsvRecorder:
    """Writes samples as CSV rows: time, then one column per module value ("ECM engine_speed [RPM]").

    The columns are fixed by the first sample (values that appear later are not added); a value missing from
    a row - module did not answer, or N/A in its layout - is left empty. On/off values are written as 1 / 0.
    """

    def __init__(self, target: str | Path | IO[str], imperial: bool = False, keys: list[str] | None = None):
        self._own = not hasattr(target, "write")
        self._file = open(target, "w", newline="", encoding="utf-8") if self._own else target
        self._writer = csv.writer(self._file)
        self.imperial = imperial
        self.keys = keys                     # optional filter: only these value keys
        self.columns: list[tuple[str, str]] | None = None
        self.rows = 0
        self._start: float | None = None

    def write(self, sample: LiveSample) -> None:
        if self.columns is None:
            self._start = sample.timestamp
            self.columns, header = [], ["time", "elapsed_s"]
            for module, frame in sample.frames.items():
                for v in frame.values:
                    if self.keys and v.key not in self.keys:
                        continue
                    unit = to_display_units(v, self.imperial)[1]
                    self.columns.append((module, v.key))
                    header.append(f"{module} {v.key}" + (f" [{unit}]" if unit else ""))
            self._writer.writerow(header)
        row = [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(sample.timestamp))
               + f".{int(sample.timestamp * 1000) % 1000:03d}", f"{sample.timestamp - self._start:.3f}"]
        for module, key in self.columns:
            frame = sample.frames.get(module)
            item = frame.get(key) if frame else None
            if item is None or item.value is None:
                row.append("")
            elif item.discrete:
                row.append(f"{item.value:g}")
            else:
                row.append(f"{to_display_units(item, self.imperial)[0]:.{max(item.decimals, 2)}f}")
        self._writer.writerow(row)
        self.rows += 1
        self._file.flush()

    def close(self) -> None:
        if self._own:
            self._file.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()
