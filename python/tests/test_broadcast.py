# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Broadcast data: the monitor (rates, changed bytes, decoded signals), masking of 0x532 everywhere, CSV recording
and replay, the RealDash bridge, and listening on the simulated bike alongside diagnostics."""
import socket
import time

import pytest

from hd_diag import broadcast, tables
from hd_diag.broadcast import (BusMonitor, FrameRecorder, RealDashServer, Replayer, decode_signals, read_frames,
                               realdash_frame, realdash_xml)
from hd_diag.connection import open_connection
from hd_diag.sim.broadcast import MASKED_FILLER, BikeBroadcast
from hd_diag.sim.ride import RideModel
from hd_diag.transport import StnTransport
from hd_diag.transport.base import TransportError


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def wait_for(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not condition():
        time.sleep(0.01)
    assert condition(), "condition not reached"


def test_monitor_rates_and_changed_bytes():
    clock = Clock()
    m = BusMonitor(clock=clock)
    for i in range(11):                                       # 10 Hz for 1 s
        m.feed(i * 0.1, 0x544, bytes([0x10, 0, 0, 0, 0, 0, 0, 0]))
    m.feed(1.05, 0x544, bytes([0x20, 0, 0, 0, 0, 0, 0, 0]))   # byte 0 changes
    clock.t = 1.1
    (row,) = m.snapshot()
    assert row.can_id == 0x544 and row.count == 12 and row.data[0] == 0x20
    assert row.changed == (True,) + (False,) * 7
    assert 9.0 < row.rate_hz < 12.0
    clock.t = 5.0                                             # quiet for a while: no longer "changed", rate 0
    (row,) = m.snapshot()
    assert not any(row.changed) and row.rate_hz == 0.0 and row.age_s == pytest.approx(3.95)


def test_diagnostic_range_is_hidden_unless_asked():
    m = BusMonitor()
    m.feed(0.0, 0x7E8, b"\x02\x7E\x00")
    m.feed(0.0, 0x530, bytes(8))
    assert [r.can_id for r in m.snapshot()] == [0x530]
    m = BusMonitor(include_diagnostic=True)
    m.feed(0.0, 0x7E8, b"\x02\x7E\x00")
    assert [r.can_id for r in m.snapshot()] == [0x7E8]


def test_0x532_is_masked_everywhere(tmp_path):
    m = BusMonitor()
    got = []
    m.subscribe(lambda t, i, d: got.append(i))
    m.feed(0.0, 0x532, MASKED_FILLER)
    m.feed(0.0, 0x530, bytes(8))
    assert [r.can_id for r in m.snapshot()] == [0x530] and got == [0x530]
    assert m.masked_frames == 1 and m.masked_ids_seen() == [0x532]
    assert all(s.can_id != 0x532 for s in m.signals())
    path = tmp_path / "log.csv"
    with FrameRecorder(path) as rec:                          # even if handed one directly
        rec.write(0.0, 0x532, MASKED_FILLER)
        rec.write(0.1, 0x530, bytes(8))
    assert "0x532" not in path.read_text() and rec.frames == 1
    text = "time_s,id,dlc,data\n0.0,0x532,8,5A 5A 5A 5A 5A 5A 5A 5A\n0.1,0x530,8,00 00 00 00 00 00 00 00\n"
    assert [f[1] for f in read_frames(text)] == [0x530]       # a hand-made replay file can't smuggle it in
    with pytest.raises(ValueError, match="masked"):
        realdash_frame(0x532, MASKED_FILLER)
    assert "0x532" not in realdash_xml()


def test_signal_decoding():
    frames = {(0x530, 8): bytes([0, 0, 0x81, 0, 0, 141, 0, 0]), (0x542, 8): bytes([0x30] + [0] * 7),
              (0x544, 8): bytes([0xC8] + [0] * 7), (0x550, 6): bytes([0x09, 0, 0x02, 0, 0, 0]),
              (0x550, 8): bytes([0x04, 0x06, 0, 0, 0, 0xB4, 0, 0xFF])}
    sig = {s.key: s.text for s in decode_signals(frames)}
    assert sig == {"battery_raw": "141", "neutral": "yes", "side_stand": "down", "throttle_raw": "200",
                   "low_beam": "on", "high_beam": "on", "clutch": "on", "menu_button": "yes"}
    sig = {s.key: s.text for s in decode_signals({(0x542, 8): bytes(8), (0x550, 6): bytes(6)})}
    assert sig == {"side_stand": "up", "low_beam": "off", "high_beam": "off", "clutch": "off"}


def test_record_and_replay_round_trip(tmp_path):
    path = tmp_path / "ride.csv"
    rec = FrameRecorder(path)
    for i in range(5):
        rec(10.0 + i * 0.02, 0x544, bytes([i] + [0] * 7))
    rec.close()
    frames = read_frames(path)
    assert [f[2][0] for f in frames] == [0, 1, 2, 3, 4] and frames[0][0] == 0.0 and frames[-1][0] == pytest.approx(0.08)
    m = BusMonitor()
    replay = Replayer(frames, m.feed, speed=4.0).start()
    assert replay.wait(5.0) and replay.played == 5
    (row,) = m.snapshot()
    assert row.count == 5 and row.data[0] == 4


def test_realdash_frame_format():
    assert realdash_frame(0x530, b"\x01\x02") == bytes.fromhex("44332211" "30050000" "0102000000000000")


def test_realdash_bridge_sends_frames_and_ignores_input():
    m = BusMonitor()
    with RealDashServer(host="127.0.0.1", port=0) as server:
        m.subscribe(server)
        sock = socket.create_connection(("127.0.0.1", server.port), timeout=2)
        wait_for(lambda: server.client_count == 1)
        sock.sendall(b"anything RealDash sends is discarded")
        m.feed(0.0, 0x532, MASKED_FILLER)                     # masked: never bridged
        m.feed(0.0, 0x544, bytes([0xC8] + [0] * 7))
        data = b""
        while len(data) < 16:
            data += sock.recv(64)
        assert data == realdash_frame(0x544, bytes([0xC8] + [0] * 7))
        sock.close()
        wait_for(lambda: server.client_count == 0)


def test_xml_describes_the_decoded_frames():
    xml = realdash_xml()
    assert xml.startswith('<?xml') and '<frame id="0x544">' in xml and 'offset="5"' in xml
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml)
    assert root.tag == "RealDashCAN" and len(root.find("frames")) == 8


def test_simulated_bike_broadcasts():
    ride = RideModel()
    ride.mode = "engine_off"
    b = BikeBroadcast(ride)
    frames = dict(b.due(0.0))
    assert set(frames) == {0x521, 0x530, 0x532, 0x541, 0x542, 0x544, 0x550, 0x5C0, 0x5C1} and b.due(0.0) == []
    assert frames[0x542][0] == 0x30 and frames[0x544][0] == 0 and frames[0x530][2] == 0x81
    assert frames[0x530][5] == round(ride.values()["battery_voltage"] * 10)
    assert [i for i, _ in b.due(0.06)] == [0x544, 0x5C1]             # 20 Hz throttle and engine-speed frames


def test_listening_alongside_diagnostics():
    with open_connection("sim") as conn:
        m = BusMonitor()
        m.attach(conn.client.transport)
        wait_for(lambda: {0x530, 0x542, 0x544, 0x550} <= {r.can_id for r in m.snapshot()})
        assert conn.client.read_did(tables.module("ECM"), 0xF1EF)      # diagnostics keep working meanwhile
        wait_for(lambda: m.masked_frames > 0)                 # the simulated 0x532 arrived ... and was dropped
        assert 0x532 not in {r.can_id for r in m.snapshot()}
        assert all(r.can_id not in broadcast.DIAGNOSTIC_IDS for r in m.snapshot())
        rate = {r.can_id: r.rate_hz for r in m.snapshot()}[0x544]
        m.detach()
        count = sum(r.count for r in m.snapshot())
        time.sleep(0.2)
        assert sum(r.count for r in m.snapshot()) == count and rate > 5


def test_obdlink_cannot_listen():
    transport = StnTransport.__new__(StnTransport)
    with pytest.raises(TransportError, match="cannot listen"):
        transport.add_frame_listener(lambda *a: None)


def test_harleydroid_community_map():
    """HarleyDroid EVO's own test vectors (HarleyCanParseTest.kt) give the same values here."""
    def one(can_id, data):
        sigs = decode_signals({(can_id, len(data)): bytes(data)})
        assert len(sigs) <= 1 and all(s.source == "harleydroid" for s in sigs)
        return sigs[0] if sigs else None

    assert one(0x521, [0x00, 0x64, 0, 0, 0, 0, 0]).text == "100 km/h"
    assert one(0x521, [0x00, 0x00, 0x32, 0, 0, 0, 0, 0]).raw == 0x32          # byte 2 when byte 1 is 0
    assert one(0x5C0, [0, 0, 0, 0, 0, 0x00, 0x13, 0x88]).text == "5000 km"
    assert one(0x5C0, [0x00, 0x13, 0x88]).raw == 5000                         # short frame: last three bytes
    assert one(0x541, [0, 0, 0, 0, 0, 0x50, 0, 0]).text == "80 °C"
    rpm = 1885
    assert one(0x5C1, [(rpm * 4) >> 8, (rpm * 4) & 0xFF, 0, 0, 0, 0, 0, 0]).text == "1885 rpm"
    assert one(0x5C1, [0xFF, 0xFF, 0x1D, 0x74, 0, 0, 0, 0]).raw == 1885       # implausible pair -> bytes 2-3
    assert one(0x5C1, [0, 0, 0, 0]) is None                                   # no plausible value: not shown
    assert one(0x521, [0x10]) is None                                         # too short


def test_simulated_bike_sends_the_community_frames():
    from hd_diag.sim.broadcast import BikeBroadcast
    from hd_diag.sim.ride import RideModel
    ride = RideModel()
    frames = {(i, len(d)): d for i, d in BikeBroadcast(ride).due(0.0)}
    sig = {s.key: s for s in decode_signals(frames)}
    v = ride.values()
    assert sig["odometer"].raw == round(v["odometer_km"]) and sig["engine_temp"].raw == round(v["engine_temperature"])
    assert abs(sig["engine_speed"].raw - v["engine_speed"]) <= 1


def test_realdash_xml_scales_the_community_values():
    xml = realdash_xml()
    assert '<frame id="0x5C1">' in xml and 'length="2" endianness="big" conversion="V/4"' in xml
    assert '<frame id="0x5C0">' in xml and 'offset="5" length="3" endianness="big"' in xml
