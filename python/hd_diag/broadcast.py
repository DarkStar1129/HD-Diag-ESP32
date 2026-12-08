# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Live bike data from the bus itself: besides answering diagnostic requests, the modules keep broadcasting their
own frames. This listens to them - passively, it never transmits for it - and offers:

* BusMonitor - every ID seen, its rate and its latest bytes (with recently changed bytes marked), plus the
  signals decoded so far (decode_signals);
* FrameRecorder / read_frames / Replayer - record the raw frames to CSV, and play a recording back through the
  same path (so the pages work without a bike);
* RealDashServer / realdash_frame / realdash_xml - a TCP bridge for the RealDash dashboard app ("44" frames) and
  its XML channel description.

    monitor = BusMonitor()
    monitor.attach(conn.client.transport)        # python-can adapters and the simulator
    ...monitor.snapshot(), monitor.signals()
    monitor.detach()

Safety: broadcast frame 0x532 ("Pin Code") is masked everywhere - it is counted, never stored, decoded, shown,
recorded, replayed or bridged (secure.MASKED_CAN_IDS). Recordings can contain the VIN and location-linked data;
PRIVACY_NOTE says so wherever a log is saved.

Two sources for the signals, both unconfirmed (see docs/research/live-bike-data.md):
* frames seen on one 2017 Sportster XL1200X (the Harley-Davidson-CAN-Bus project, MIT) - battery, neutral, side
  stand, throttle, lights, clutch, menu button; scaling not known, so shown raw;
* the community map in HarleyDroid EVO's passive CAN decoder (HarleyCan.kt, commit 668b63e - Copyright (C)
  2010-2012 Stelian Pop, (C) 2026 Quickosss, GPL-3.0-or-later) - road speed (0x521), odometer (0x5C0), engine
  temperature (0x541) and a tentative engine speed (0x5C1), decoded as HarleyDroid EVO does. Its author calls the
  map best-effort and says layouts vary across models and years.
"""
from __future__ import annotations

import csv
import io
import queue
import socket
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from xml.sax.saxutils import quoteattr

from .secure import MASKED_CAN_IDS, mask_can_id

DIAGNOSTIC_IDS = range(0x7C0, 0x800)     # the UDS request / reply range - our own diagnostic traffic
CHANGED_FOR = 1.0                        # seconds a byte stays marked after it changed
RATE_WINDOW = 2.0                        # seconds of history behind the frame rate
REALDASH_PORT = 35000                    # RealDash's default port for a CAN-over-TCP connection
REALDASH_HEADER = bytes((0x44, 0x33, 0x22, 0x11))
PRIVACY_NOTE = ("Recordings can contain the VIN and location-linked data - check a log before you share it. "
                "Frame 0x532 (anti-theft PIN) is never recorded.")
UNCONFIRMED = ("unconfirmed: from one 2017 Sportster (raw values) and HarleyDroid EVO's community map (marked *) - "
               "other models and years may differ")

FrameCallback = Callable[[float, int, bytes], None]


# ---- decoded signals -------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class SignalDef:
    key: str
    name: str
    can_id: int
    length: int | None          # frame length the signal lives in (None: any)
    byte: int                   # byte index the value comes from
    kind: str                   # "raw" (byte value), "flag" (bit mask), "match" (byte == value), "stand";
                                # HarleyDroid EVO map: "speed", "odometer", "temp", "rpm"
    arg: int = 0
    source: str = "sportster"   # "sportster" (one 2017 XL1200X) or "harleydroid" (HarleyDroid EVO community map)


SIGNAL_DEFS = [
    SignalDef("battery_raw", "Battery voltage (raw)", 0x530, None, 5, "raw"),
    SignalDef("neutral", "Neutral", 0x530, None, 2, "match", 0x81),
    SignalDef("side_stand", "Side stand", 0x542, None, 0, "stand"),
    SignalDef("throttle_raw", "Throttle (raw)", 0x544, None, 0, "raw"),
    SignalDef("low_beam", "Low beam", 0x550, 6, 2, "flag", 0x02),
    SignalDef("high_beam", "High beam", 0x550, 6, 0, "flag", 0x08),
    SignalDef("clutch", "Clutch pulled in", 0x550, 6, 0, "flag", 0x01),
    SignalDef("menu_button", "Menu / scroll button", 0x550, 8, 0, "match", 0x04),
    # HarleyDroid EVO's community map (HarleyCan.kt) - best-effort upstream, any frame length it accepts
    SignalDef("road_speed", "Road speed *", 0x521, None, 1, "speed", source="harleydroid"),
    SignalDef("odometer", "Odometer *", 0x5C0, None, 5, "odometer", source="harleydroid"),
    SignalDef("engine_temp", "Engine temperature *", 0x541, None, 5, "temp", source="harleydroid"),
    SignalDef("engine_speed", "Engine speed (tentative) *", 0x5C1, None, 0, "rpm", source="harleydroid"),
]
MIN_LENGTH = {"speed": 2, "odometer": 3, "temp": 1, "rpm": 2}


@dataclass(frozen=True)
class Signal:
    key: str
    name: str
    text: str                    # what to show ("on", "down", "141"...)
    raw: int                     # the byte it came from (HarleyDroid map: the decoded number)
    can_id: int
    source: str = "sportster"


def _community(defn: SignalDef, data: bytes) -> tuple[int, str] | None:
    """HarleyDroid EVO HarleyCan.parse(), value for value (None where it would mark the frame unknown)."""
    if len(data) < MIN_LENGTH[defn.kind]:
        return None
    if defn.kind == "speed":                 # byte 1; byte 2 when byte 1 is 0 and byte 2 is not
        kmh = data[2] if len(data) >= 3 and data[1] == 0 and data[2] else data[1]
        return kmh, f"{kmh} km/h"
    if defn.kind == "odometer":              # 24-bit big endian in bytes 5-7 (the last three of a short frame)
        part = data[5:8] if len(data) >= 8 else data[-3:]
        km = int.from_bytes(part, "big")
        return km, f"{km} km"
    if defn.kind == "temp":                  # byte 5 in degrees C (the last byte of a short frame)
        celsius = data[5] if len(data) >= 6 else data[-1]
        return celsius, f"{celsius} \u00b0C"
    # rpm: bytes 0-1 big endian / 4 when plausible, else bytes 2-3
    for start in (0, 2):
        if len(data) >= start + 2:
            rpm = int.from_bytes(data[start:start + 2], "big") // 4
            if 1 <= rpm <= 9000:
                return rpm, f"{rpm} rpm"
    return None


def _decode(defn: SignalDef, data: bytes) -> Signal | None:
    if defn.length is not None and len(data) != defn.length:
        return None
    if defn.source == "harleydroid":
        value = _community(defn, data)
        return Signal(defn.key, defn.name, value[1], value[0], defn.can_id, defn.source) if value else None
    if len(data) <= defn.byte:
        return None
    raw = data[defn.byte]
    if defn.kind == "raw":
        text = str(raw)
    elif defn.kind == "flag":
        text = "on" if raw & defn.arg else "off"
    elif defn.kind == "match":
        text = "yes" if raw == defn.arg else "no"
    else:  # stand
        text = {0x00: "up", 0x30: "down"}.get(raw, f"0x{raw:02X}?")
    return Signal(defn.key, defn.name, text, raw, defn.can_id)


def decode_signals(frames: dict[tuple[int, int], bytes]) -> list[Signal]:
    """Decode the known signals from the latest frame per (CAN ID, length)."""
    out = []
    for defn in SIGNAL_DEFS:
        candidates = [data for (can_id, length), data in frames.items()
                      if can_id == defn.can_id and (defn.length is None or length == defn.length)]
        for data in candidates:
            sig = _decode(defn, data)
            if sig is not None:
                out.append(sig)
                break
    return out


# ---- the monitor -----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FrameStats:
    can_id: int
    count: int
    data: bytes
    changed: tuple[bool, ...]    # per byte: changed within the last CHANGED_FOR seconds
    rate_hz: float
    age_s: float                 # seconds since the last frame


class _Entry:
    __slots__ = ("count", "data", "changed_at", "times")

    def __init__(self):
        self.count = 0
        self.data = b""
        self.changed_at: list[float] = []
        self.times: deque[float] = deque(maxlen=256)


class BusMonitor:
    """Collects broadcast frames (thread-safe: frames arrive on the adapter's receive thread).

    `include_diagnostic`: also show the 0x7C0-0x7FF range (our own diagnostic requests and the modules' replies).
    Subscribers (recorder, RealDash bridge) get every frame that is not masked."""

    def __init__(self, include_diagnostic: bool = False, clock: Callable[[], float] = time.monotonic):
        self.include_diagnostic = include_diagnostic
        self.clock = clock
        self._lock = threading.Lock()
        self._entries: dict[int, _Entry] = {}
        self._latest: dict[tuple[int, int], bytes] = {}
        self._subscribers: list[FrameCallback] = []
        self._transport = None
        self.masked_frames = 0
        self.total_frames = 0

    # ---- input ----------------------------------------------------------------------------------------------
    def feed(self, t: float, can_id: int, data: bytes) -> None:
        if mask_can_id(can_id):                       # counted, never stored or passed on
            with self._lock:
                self.masked_frames += 1
            return
        if not self.include_diagnostic and can_id in DIAGNOSTIC_IDS:
            return
        data = bytes(data[:8])
        with self._lock:
            entry = self._entries.get(can_id)
            if entry is None:
                entry = self._entries[can_id] = _Entry()
            prev = entry.data
            if len(entry.changed_at) < len(data):
                entry.changed_at.extend([float("-inf")] * (len(data) - len(entry.changed_at)))
            if entry.count:
                for i, b in enumerate(data):
                    if i >= len(prev) or prev[i] != b:
                        entry.changed_at[i] = t
            entry.data = data
            entry.count += 1
            entry.times.append(t)
            self._latest[(can_id, len(data))] = data
            self.total_frames += 1
            subscribers = list(self._subscribers)
        for callback in subscribers:
            try:
                callback(t, can_id, data)
            except Exception:      # noqa: BLE001 - one broken subscriber must not stop the others
                pass

    def attach(self, transport) -> None:
        """Start listening on an adapter (raises TransportError if it cannot listen)."""
        transport.add_frame_listener(self.feed)
        self._transport = transport

    def detach(self) -> None:
        if self._transport is not None:
            self._transport.remove_frame_listener(self.feed)
            self._transport = None

    @property
    def attached(self) -> bool:
        return self._transport is not None

    def subscribe(self, callback: FrameCallback) -> None:
        with self._lock:
            if callback not in self._subscribers:
                self._subscribers.append(callback)

    def unsubscribe(self, callback: FrameCallback) -> None:
        with self._lock:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._latest.clear()
            self.masked_frames = 0
            self.total_frames = 0

    # ---- output ---------------------------------------------------------------------------------------------
    def snapshot(self, now: float | None = None) -> list[FrameStats]:
        """Every ID seen, sorted by ID."""
        now = self.clock() if now is None else now
        rows = []
        with self._lock:
            for can_id in sorted(self._entries):
                e = self._entries[can_id]
                recent = [t for t in e.times if now - t <= RATE_WINDOW]
                rate = (len(recent) - 1) / (recent[-1] - recent[0]) if len(recent) >= 2 and \
                    recent[-1] > recent[0] else 0.0
                changed = tuple(now - e.changed_at[i] <= CHANGED_FOR for i in range(len(e.data)))
                rows.append(FrameStats(can_id, e.count, e.data, changed, rate, now - e.times[-1]))
        return rows

    def signals(self) -> list[Signal]:
        with self._lock:
            latest = dict(self._latest)
        return decode_signals(latest)

    def masked_ids_seen(self) -> list[int]:
        return sorted(MASKED_CAN_IDS) if self.masked_frames else []


def format_data(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


# ---- recording and replay --------------------------------------------------------------------------------------
CSV_COLUMNS = ["time_s", "id", "dlc", "data"]


class FrameRecorder:
    """Writes frames to CSV: time (s since the first frame), ID (hex), length, data bytes (hex). Masked IDs are
    never written. Use as a BusMonitor subscriber."""

    def __init__(self, path_or_file):
        if isinstance(path_or_file, (str, bytes)) or hasattr(path_or_file, "__fspath__"):
            self._file = open(path_or_file, "w", newline="", encoding="ascii")
            self._own = True
        else:
            self._file = path_or_file
            self._own = False
        self._writer = csv.writer(self._file)
        self._writer.writerow(CSV_COLUMNS)
        self._lock = threading.Lock()
        self._t0: float | None = None
        self.frames = 0

    def __call__(self, t: float, can_id: int, data: bytes) -> None:
        self.write(t, can_id, data)

    def write(self, t: float, can_id: int, data: bytes) -> None:
        if mask_can_id(can_id):
            return
        with self._lock:
            if self._file is None:
                return
            if self._t0 is None:
                self._t0 = t
            self._writer.writerow([f"{t - self._t0:.4f}", f"0x{can_id:03X}", len(data), format_data(data)])
            self.frames += 1

    def close(self) -> None:
        with self._lock:
            if self._file is not None:
                self._file.flush()
                if self._own:
                    self._file.close()
                self._file = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def read_frames(path_or_text) -> list[tuple[float, int, bytes]]:
    """Read a recording (a path, or CSV text). Masked IDs and unreadable lines are skipped."""
    if isinstance(path_or_text, str) and "\n" in path_or_text:
        handle = io.StringIO(path_or_text)
    else:
        handle = open(path_or_text, newline="", encoding="ascii", errors="replace")
    frames = []
    with handle:
        for row in csv.DictReader(handle):
            try:
                t = float(row["time_s"])
                can_id = int(row["id"], 16)
                data = bytes.fromhex(row.get("data") or "")
            except (KeyError, TypeError, ValueError):
                continue
            if mask_can_id(can_id) or not 0 <= can_id <= 0x7FF or len(data) > 8:
                continue
            frames.append((t, can_id, data))
    frames.sort(key=lambda f: f[0])
    return frames


class Replayer:
    """Plays recorded frames into a callback (normally BusMonitor.feed) with their original timing, on a
    background thread. `speed` 2.0 = twice as fast; `loop` starts again at the end."""

    def __init__(self, frames: list[tuple[float, int, bytes]], callback: FrameCallback, speed: float = 1.0,
                 loop: bool = False, clock: Callable[[], float] = time.monotonic):
        self.frames = frames
        self.callback = callback
        self.speed = max(speed, 0.01)
        self.loop = loop
        self.clock = clock
        self.played = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> "Replayer":
        self._thread = threading.Thread(target=self._run, daemon=True, name="replay")
        self._thread.start()
        return self

    def _run(self) -> None:
        if not self.frames:
            return
        while not self._stop.is_set():
            start = self.clock()
            first = self.frames[0][0]
            for t, can_id, data in self.frames:
                due = start + (t - first) / self.speed
                wait = due - self.clock()
                if wait > 0 and self._stop.wait(wait):
                    return
                self.callback(self.clock(), can_id, data)
                self.played += 1
            if not self.loop:
                return

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for a non-looping replay to finish; True if it did."""
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()


# ---- RealDash bridge -------------------------------------------------------------------------------------------
def realdash_frame(can_id: int, data: bytes) -> bytes:
    """One RealDash "44" frame: 44 33 22 11, the CAN ID as 32-bit little endian, 8 data bytes (padded)."""
    if mask_can_id(can_id):
        raise ValueError(f"CAN ID 0x{can_id:03X} is masked and is never sent")
    return REALDASH_HEADER + can_id.to_bytes(4, "little") + bytes(data[:8]).ljust(8, b"\x00")


class _Client:
    def __init__(self, sock: socket.socket, address):
        self.sock = sock
        self.address = address
        self.queue: queue.Queue[bytes | None] = queue.Queue(maxsize=4000)
        self.alive = True
        self.dropped = 0


class RealDashServer:
    """A TCP server RealDash connects to (Connection type "CAN", "RealDash CAN" protocol over TCP). Every frame
    the monitor passes on is sent to every connected client; what clients send is read and thrown away - nothing
    ever reaches the bike's bus. Sending never blocks the caller (each client has its own queue and thread; a
    client that cannot keep up loses frames)."""

    def __init__(self, host: str = "0.0.0.0", port: int = REALDASH_PORT):
        self.host = host
        self.port = port
        self._server: socket.socket | None = None
        self._clients: list[_Client] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.frames_sent = 0

    def start(self) -> "RealDashServer":
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            server.bind((self.host, self.port))
            server.listen(4)
        except OSError:
            server.close()
            raise
        server.settimeout(0.2)
        self._server = server
        self.port = server.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True, name="realdash-accept").start()
        return self

    @property
    def running(self) -> bool:
        return self._server is not None

    @property
    def client_count(self) -> int:
        with self._lock:
            return sum(1 for c in self._clients if c.alive)

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                sock, address = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            client = _Client(sock, address)
            with self._lock:
                self._clients.append(client)
            threading.Thread(target=self._writer, args=(client,), daemon=True, name="realdash-tx").start()
            threading.Thread(target=self._reader, args=(client,), daemon=True, name="realdash-rx").start()

    def _writer(self, client: _Client) -> None:
        try:
            while client.alive:
                chunk = client.queue.get()
                if chunk is None:
                    break
                client.sock.sendall(chunk)
        except OSError:
            pass
        self._drop(client)

    def _reader(self, client: _Client) -> None:
        """Discard whatever RealDash sends - this bridge never writes to the bike."""
        try:
            while client.alive:
                if not client.sock.recv(1024):
                    break
        except OSError:
            pass
        self._drop(client)

    def _drop(self, client: _Client) -> None:
        if not client.alive:
            return
        client.alive = False
        try:
            client.queue.put_nowait(None)
        except queue.Full:
            pass
        try:
            client.sock.close()
        except OSError:
            pass
        with self._lock:
            if client in self._clients:
                self._clients.remove(client)

    def __call__(self, t: float, can_id: int, data: bytes) -> None:
        self.send(can_id, data)

    def send(self, can_id: int, data: bytes) -> None:
        if mask_can_id(can_id):
            return
        frame = realdash_frame(can_id, data)
        with self._lock:
            clients = [c for c in self._clients if c.alive]
        for client in clients:
            try:
                client.queue.put_nowait(frame)
            except queue.Full:
                client.dropped += 1
        if clients:
            self.frames_sent += 1

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
            self._server = None
        with self._lock:
            clients = list(self._clients)
        for client in clients:
            self._drop(client)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


def realdash_xml() -> str:
    """A RealDash CAN description (Settings -> Connections -> RealDash CAN -> select this file) for the decoded
    signals. The Sportster values are raw bytes (scaling not known yet - set gauge ranges / indicators in RealDash);
    the HarleyDroid EVO map values are scaled as that project decodes them."""
    names = {
        "battery_raw": "HD Battery raw (0x530 b5)",
        "neutral": "HD Neutral byte (0x530 b2, 129 = neutral)",
        "side_stand": "HD Side stand byte (0x542 b0, 0 up / 48 down)",
        "throttle_raw": "HD Throttle raw (0x544 b0)",
        "lights0": "HD Lights byte 0 (0x550 b0: 1 clutch, 8 high beam)",
        "lights2": "HD Lights byte 2 (0x550 b2: 2 low beam)",
        "road_speed": "HD Road speed km/h (0x521 b1, HarleyDroid map)",
        "engine_temp": "HD Engine temperature C (0x541 b5, HarleyDroid map)",
        "odometer": "HD Odometer km (0x5C0 b5-7, HarleyDroid map)",
        "engine_speed": "HD Engine speed rpm (0x5C1 b0-1 / 4, tentative, HarleyDroid map)",
    }
    # key, offset, length, conversion (multi-byte values are big endian)
    frames = {0x530: [("battery_raw", 5, 1, ""), ("neutral", 2, 1, "")], 0x542: [("side_stand", 0, 1, "")],
              0x544: [("throttle_raw", 0, 1, "")], 0x550: [("lights0", 0, 1, ""), ("lights2", 2, 1, "")],
              0x521: [("road_speed", 1, 1, "")], 0x541: [("engine_temp", 5, 1, "")],
              0x5C0: [("odometer", 5, 3, "")], 0x5C1: [("engine_speed", 0, 2, "V/4")]}
    lines = ['<?xml version="1.0" encoding="utf-8"?>',
             f"<!-- HD-Diag-ESP32: Harley-Davidson broadcast frames ({UNCONFIRMED}). -->",
             '<RealDashCAN version="2">', "  <frames>"]
    for can_id, values in frames.items():
        assert not mask_can_id(can_id)
        lines.append(f'    <frame id="0x{can_id:03X}">')
        for key, offset, length, conversion in values:
            extra = (' endianness="big"' if length > 1 else "") + (f' conversion="{conversion}"' if conversion else "")
            lines.append(f'      <value name={quoteattr(names[key])} offset="{offset}" length="{length}"{extra}>'
                         '</value>')
        lines.append("    </frame>")
    lines += ["  </frames>", "</RealDashCAN>", ""]
    return "\n".join(lines)
