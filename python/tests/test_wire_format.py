# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The raw CAN frames must look like the ones the ESP32 firmware puts on the bike's bus."""
import time

import can

from hd_diag import tables

ECM = tables.module("ECM")


def _capture(channel):
    """A third bus node on the same virtual channel that records every frame."""
    listener_bus = can.Bus(interface="virtual", channel=channel)
    frames = []
    notifier = can.Notifier(listener_bus, [frames.append], timeout=0.05)
    return listener_bus, notifier, frames


def test_frames_match_firmware(channel, client):
    bus, notifier, frames = _capture(channel)
    try:
        client.read_did(ECM, 0xF1ED)          # 11-byte reply (62 F1 ED + 8 chars): already multi-frame
        client.read_did(ECM, 0xF1EF)          # "pending" first, then a 20-byte multi-frame reply
        time.sleep(0.1)
    finally:
        notifier.stop()
        bus.shutdown()

    assert frames, "no frames captured"
    assert all(f.dlc == 8 and not f.is_extended_id for f in frames)          # classic 11-bit CAN, 8-byte frames

    to_ecm = [bytes(f.data) for f in frames if f.arbitration_id == ECM.request_id]
    from_ecm = [bytes(f.data) for f in frames if f.arbitration_id == ECM.response_id]
    assert to_ecm[0] == bytes.fromhex("03 22 F1 ED 00 00 00 00")              # same as the firmware's request
    assert bytes.fromhex("03 7F 22 78 00 00 00 00") in from_ecm              # response pending, padded
    assert bytes.fromhex("30 00 00 00 00 00 00 00") in to_ecm                # our Flow Control: CTS, BS 0, STmin 0
    first_frames = [f for f in from_ecm if f[0] & 0xF0 == 0x10]
    assert first_frames[0][:5] == bytes.fromhex("10 0B 62 F1 ED")             # 11 bytes: 62 F1 ED + 8 chars
    assert first_frames[1][:5] == bytes.fromhex("10 14 62 F1 EF")             # 20 bytes: 62 F1 EF + 17 VIN chars
    assert to_ecm.count(bytes.fromhex("30 00 00 00 00 00 00 00")) == 2       # one Flow Control per multi-frame reply
