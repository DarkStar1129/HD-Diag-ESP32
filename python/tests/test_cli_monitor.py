# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""`hd-diag monitor` and `hd-diag realdash-xml` against the simulated bike."""
import json
import socket
import threading
import time

from hd_diag.broadcast import read_frames, realdash_frame
from hd_diag.cli import main


def run(capsys, *argv):
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_monitor_shows_frames_and_signals(capsys):
    code, out, err = run(capsys, "monitor", "--seconds", "1.3", "--interval", "0.1")
    assert code == 0 and "nothing is transmitted" in err
    for can_id in ("0x530", "0x542", "0x544", "0x550"):
        assert can_id in out
    assert "Battery voltage (raw)" in out and "Side stand" in out
    assert "0x532 (anti-theft PIN frame)" in out and "masked" in out
    assert "5A 5A" not in out                                     # its bytes never shown


def test_monitor_json(capsys):
    code, out, _ = run(capsys, "--sim-mode", "engine_off", "--json", "monitor", "--seconds", "1.3",
                       "--interval", "0.1")
    data = json.loads(out)
    assert code == 0 and data["signals"]["side_stand"] == "down" and data["signals"]["throttle_raw"] == "0"
    assert "0x532" not in {f["id"] for f in data["frames"]} and data["masked_frames"] >= 1


def test_record_then_replay(capsys, tmp_path):
    path = tmp_path / "bus.csv"
    code, _, err = run(capsys, "monitor", "--seconds", "0.5", "--interval", "0.1", "--csv", str(path))
    assert code == 0 and "VIN and location-linked data" in err and "Wrote" in err
    frames = read_frames(path)
    assert frames and {f[1] for f in frames} >= {0x530, 0x544} and "0x532" not in path.read_text()
    code, out, err = run(capsys, "monitor", "--replay", str(path), "--speed", "5", "--interval", "0.05")
    assert code == 0 and f"Replaying {len(frames)} frames" in err and "0x544" in out


def test_realdash_bridge(capsys):
    with socket.socket() as probe:                               # a free port
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    received = bytearray()

    def client():
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1) as sock:
                    sock.settimeout(1)
                    while len(received) < 64:
                        chunk = sock.recv(256)
                        if not chunk:
                            break
                        received.extend(chunk)
                return
            except OSError:
                time.sleep(0.05)
    thread = threading.Thread(target=client, daemon=True)
    thread.start()
    code, _, err = run(capsys, "monitor", "--seconds", "1.0", "--interval", "0.1", "--realdash", str(port),
                       "--realdash-host", "127.0.0.1")
    thread.join(2)
    assert code == 0 and f"TCP port {port}" in err
    assert received[:4] == bytes.fromhex("44332211") and len(received) >= 16
    ids = {int.from_bytes(received[i + 4:i + 8], "little") for i in range(0, len(received) - 15, 16)}
    assert 0x532 not in ids and ids & {0x530, 0x542, 0x544, 0x550}


def test_realdash_xml(capsys, tmp_path):
    code, out, _ = run(capsys, "realdash-xml")
    assert code == 0 and out.startswith("<?xml") and "0x532" not in out
    path = tmp_path / "hd.xml"
    assert main(["realdash-xml", str(path)]) == 0 and "<RealDashCAN" in path.read_text()


def test_frame_bytes_match_bridge_format():
    assert realdash_frame(0x544, b"\xC8")[:8] == bytes.fromhex("4433221144050000")
