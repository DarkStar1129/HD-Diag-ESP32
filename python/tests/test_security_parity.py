# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Seed -> key must match the firmware exactly: every seed of both ECM tables, the speedometer, the ABS and the
BCM, plus the ECM table choice for thousands of identification replies. Compiles ecm_algo.cpp / spdo_algo.cpp /
abs_algo.cpp / bcm_algo.cpp unchanged (with stub Arduino headers). Skipped if no C++ compiler is installed; CI always
has one."""
from __future__ import annotations

import random
import shutil
import subprocess
from pathlib import Path

import pytest

from hd_diag import security

REPO = Path(__file__).resolve().parents[2]
CXX = shutil.which("g++") or shutil.which("clang++")

HARNESS = r'''
#include <stdio.h>
#include <string.h>
#include "ecm_algo.h"
#include "spdo_algo.h"
#include "abs_algo.h"
#include "bcm_algo.h"
static int unhex(const char* s, uint8_t* out) { int n = 0; while (s[0] && s[1]) { unsigned v; sscanf(s, "%2x", &v); out[n++] = v; s += 2; } return n; }
int main(int argc, char** argv) {
    if (argc > 1 && !strcmp(argv[1], "keys")) {          // every seed: t2 flag 0, t2 flag FF, t1 flag 0x4A, spdo
        for (unsigned s = 0; s < 65536; s++) {
            uint8_t seed[2] = {(uint8_t)(s >> 8), (uint8_t)s}, k[8], kl;
            ecmComputeSecurityKeyTable(2, 0x00, seed, 2, k, &kl); printf("%02X%02X ", k[0], k[1]);
            ecmComputeSecurityKeyTable(2, 0xFF, seed, 2, k, &kl); printf("%02X%02X ", k[0], k[1]);
            ecmComputeSecurityKeyTable(1, 0x4A, seed, 2, k, &kl); printf("%02X%02X ", k[0], k[1]);
            spdoComputeSecurityKey(seed, 2, k, &kl); printf("%02X%02X ", k[0], k[1]);
            absComputeSecurityKey(seed, 2, k, &kl); printf("%02X%02X ", k[0], k[1]);
            bcmComputeSecurityKey(seed, 2, k, &kl); printf("%02X%02X\n", k[0], k[1]);
        }
        return 0;
    }
    char line[512];                                    // "f1ea f1f4 f1ec" hex per line ("-" = missing)
    while (fgets(line, sizeof line, stdin)) {
        char a[200], b[200], c[200]; uint8_t A[100], B[100], C[100];
        if (sscanf(line, "%199s %199s %199s", a, b, c) != 3) continue;
        int la = a[0] == '-' ? -1 : unhex(a, A), lb = b[0] == '-' ? -1 : unhex(b, B), lc = c[0] == '-' ? -1 : unhex(c, C);
        printf("%d\n", ecmSelectSecurityTable(la < 0 ? nullptr : A, la < 0 ? 0 : la, lb < 0 ? nullptr : B, lb < 0 ? 0 : lb,
                                               lc < 0 ? nullptr : C, lc < 0 ? 0 : lc));
    }
}
'''


@pytest.fixture(scope="module")
def firmware(tmp_path_factory):
    if CXX is None:
        pytest.skip("no C++ compiler")
    tmp = tmp_path_factory.mktemp("algo")
    (tmp / "Arduino.h").write_text("#pragma once\n")
    (tmp / "pgmspace.h").write_text("#pragma once\n#define PROGMEM\n#define pgm_read_word(p) (*(p))\n")
    (tmp / "main.cpp").write_text(HARNESS)
    exe = tmp / "algo"
    ecm, spdo, abs_, bcm = (REPO / "src" / "modules" / m for m in ("ecm", "spdo", "abs", "bcm"))
    subprocess.run([CXX, "-std=c++17", "-O1", "-w", f"-I{tmp}", f"-I{ecm}", f"-I{spdo}", f"-I{abs_}", f"-I{bcm}",
                    "-o", str(exe), str(tmp / "main.cpp"), str(ecm / "ecm_algo.cpp"), str(spdo / "spdo_algo.cpp"),
                    str(abs_ / "abs_algo.cpp"), str(bcm / "bcm_algo.cpp")],
                   check=True, capture_output=True, text=True)
    return exe


def test_every_seed_matches_firmware(firmware):
    lines = subprocess.run([str(firmware), "keys"], capture_output=True, text=True, check=True).stdout.splitlines()
    assert len(lines) == 65536
    for s, line in enumerate(lines):
        seed = s.to_bytes(2, "big")
        got = " ".join(k.hex().upper() for k in (security.ecm_key(seed, 0x00, 2), security.ecm_key(seed, 0xFF, 2),
                                                 security.ecm_key(seed, 0x4A, 1), security.spdo_key(seed),
                                                 security.abs_key(seed), security.bcm_key(seed)))
        assert got == line, f"seed {seed.hex()}"


def _reply(did: int, payload: bytes) -> bytes:
    return bytes((0x62, did >> 8, did & 0xFF)) + payload


def test_table_choice_matches_firmware(firmware):
    rng = random.Random(7)
    parts = [b"41000326A", b"41000326", b"41000509", b"41000509B", b"41000724", b"41000706", b"32107-11", b"4",
             b"41000326A ", b"x41000724", b""]
    cases = []
    for _ in range(3000):
        def payload():
            p = rng.choice(parts) + bytes(rng.choice(b"AZ09 -\x00") for _ in range(rng.randrange(0, 6)))
            return p if rng.random() < 0.8 else bytes(rng.randrange(256) for _ in range(rng.randrange(0, 14)))
        a = None if rng.random() < 0.05 else _reply(0xF1EA, payload())
        b = None if rng.random() < 0.1 else _reply(0xF1F4, bytes(rng.randrange(256) for _ in range(rng.randrange(0, 4))))
        if b is not None and rng.random() < 0.3:          # around the 0x1B59..0x23DD window
            v = rng.choice([0x1B58, 0x1B59, 0x2000, 0x23DD, 0x23DE])
            b = _reply(0xF1F4, bytes((v >> 8, v & 0xFF, rng.randrange(256))))
        c = None if rng.random() < 0.2 else _reply(0xF1EC, payload())
        cases.append((a, b, c))
    text = "".join(" ".join(x.hex() if x is not None else "-" for x in case) + "\n" for case in cases)
    expected = subprocess.run([str(firmware)], input=text, capture_output=True, text=True, check=True).stdout.split()
    assert len(expected) == len(cases)
    assert sum(1 for e in expected if e == "1") > 50       # the cases do reach table 1
    for case, e in zip(cases, expected):
        assert security.ecm_select_table(*case) == int(e), case


def test_known_pairs():
    assert security.spdo_key(bytes.fromhex("7355")) == bytes.fromhex("3F42")   # the pair quoted in spdo_algo.h
    assert security.abs_key(bytes.fromhex("9AED")) == bytes.fromhex("8E10")    # the pair quoted in abs_algo.h
    assert security.bcm_key(bytes.fromhex("66EE")) == bytes.fromhex("76CB")    # the pair quoted in bcm_algo.h
    assert security.hc_key(bytes.fromhex("062D")) == bytes.fromhex("F9D2")     # the pair quoted in lhc_special.cpp
    assert security.radio_key(b"\x12\x34", bytes.fromhex("1234ABCD99")) == (bytes.fromhex("ABCD"), "")
    key, why = security.radio_key(b"\x12\x35", bytes.fromhex("1234ABCD"))
    assert key is None and "seed 1235" in why and "(1234)" in why
    assert security.radio_key(b"\x12\x34", b"\x12")[0] is None
    assert security.ecm_key(b"\x00") is None and security.spdo_key(b"") is None
    assert security.ecm_flag(bytes.fromhex("62F1F40145")) == 0x45 and security.ecm_flag(None) == 0
    assert security.ecm_select_table(_reply(0xF1EA, b"41000326A"), None, None) == 1
    assert security.ecm_select_table(_reply(0xF1EA, b"41000706"), None, None) == 2
