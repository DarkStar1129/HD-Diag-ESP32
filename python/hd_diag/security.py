# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""UDS Security Access (0x27) seed -> key, ported from the firmware (ecm_algo.cpp, spdo_algo.cpp,
abs_algo.cpp).

ECM (0x7E0): table lookup. Two 65,552-word tables ship as ecm_seedkey_t1.bin / ecm_seedkey_t2.bin (generated from
the firmware headers by tools/gen_tables.py). The ECM's own identification replies (22F1EA / 22F1F4 / 22F1EC)
pick the table; the low key byte is XOR'd with (F1F4 payload byte 1 & 0x4A).

SPEEDO (0x7F2): key16 = (6151 * seed16 ^ 8209) & 0xFFFF.
ABS (0x7E1, used by the guided bleed): m = ((seed16 - 25110) << 4) + 160, key = the low two bytes of m.
BCM (0x7E2): flat table lookup, key16 = table[seed16] (bcm_seedkey.bin, generated from bcm_algo_data.h).
LHC / RHC (0x7E3 / 0x7E5): key16 = seed16 XOR 0xFFFF.
RADIO (0x7F1): no algorithm - the key comes from DID 0xFDBD (see radio_key()).

tests/test_security_parity.py compiles the firmware's C++ and compares every seed of every algorithm.
"""
from __future__ import annotations

from functools import lru_cache
from importlib import resources

TABLE_LEN = 65552


@lru_cache(maxsize=None)
def _table(number: int) -> bytes:
    data = resources.files("hd_diag.data").joinpath(f"ecm_seedkey_t{number}.bin").read_bytes()
    if len(data) != 2 * TABLE_LEN:
        raise RuntimeError(f"ecm_seedkey_t{number}.bin is damaged ({len(data)} bytes)")
    return data


def ecm_word_index(seed16: int) -> int:
    """Both tables carry padding words at the 21845 / 43690 boundaries."""
    if seed16 >= 21845:
        return seed16 + 2 if seed16 - 21845 >= 21845 else seed16 + 1
    return seed16


def _field_equals(reply: bytes, template: str) -> bool:
    t = template.encode()
    if len(reply) < 3 + len(t) or reply[3:3 + len(t)] != t:
        return False
    if 3 + len(t) < len(reply):
        c = chr(reply[3 + len(t)])
        if c.isascii() and c.isalnum():
            return False
    return True


def ecm_select_table(f1ea: bytes | None, f1f4: bytes | None, f1ec: bytes | None) -> int:
    """Table 1 or 2, from the three full UDS replies ("62 F1 xx payload..."); missing/short replies -> 2."""
    if not f1ea or len(f1ea) < 4:
        return 2
    hay = (f1ec[3:11] if f1ec else b"") + f1ea[3:15]
    has724 = b"41000724" in hay[:21]
    a3 = f1ea[3]
    v = (f1f4[3] << 8 | f1f4[4]) if f1f4 and len(f1f4) >= 5 else 0
    if has724:
        if a3 != ord("4"):
            return 2
        match = _field_equals(f1ea, "41000326A")
    elif ((v - 0x1B59) & 0xFFFF) < 0x885 or a3 != ord("4"):
        match = _field_equals(f1ea, "41000509")
    else:
        match = _field_equals(f1ea, "41000326A")
    return 1 if match else 2


def ecm_flag(f1f4: bytes | None) -> int:
    """The key flag: F1F4 payload byte index 1 (reply byte 4); 0 if the read failed."""
    return f1f4[4] if f1f4 and len(f1f4) >= 5 else 0


def ecm_key(seed: bytes, flag: int = 0, table: int = 2) -> bytes | None:
    """Two-byte key for an ECM seed (only the first two seed bytes count, as in the firmware)."""
    if len(seed) < 2:
        return None
    index = ecm_word_index(seed[0] << 8 | seed[1])
    data = _table(1 if table == 1 else 2)
    if index >= TABLE_LEN:
        return None
    return bytes((data[2 * index], data[2 * index + 1] ^ (flag & 0x4A)))


def spdo_key(seed: bytes) -> bytes | None:
    """Two-byte key for a speedometer seed."""
    if len(seed) < 2:
        return None
    key16 = ((6151 * (seed[0] << 8 | seed[1])) ^ 8209) & 0xFFFF
    return key16.to_bytes(2, "big")


def abs_key(seed: bytes) -> bytes | None:
    """Two-byte key for an ABS seed (abs_algo.cpp: 32-bit signed arithmetic, low 16 bits kept)."""
    if len(seed) < 2:
        return None
    m = (((seed[0] << 8 | seed[1]) - 25110) << 4) + 160
    return (m & 0xFFFF).to_bytes(2, "big")


BCM_TABLE_LEN = 65536


@lru_cache(maxsize=None)
def _bcm_table() -> bytes:
    data = resources.files("hd_diag.data").joinpath("bcm_seedkey.bin").read_bytes()
    if len(data) != 2 * BCM_TABLE_LEN:
        raise RuntimeError(f"bcm_seedkey.bin is damaged ({len(data)} bytes)")
    return data


def bcm_key(seed: bytes) -> bytes | None:
    """Two-byte key for a BCM seed (bcm_algo.cpp: flat table, key16 = table[seed16], no flag)."""
    if len(seed) < 2:
        return None
    index = 2 * (seed[0] << 8 | seed[1])
    return _bcm_table()[index:index + 2]


def hc_key(seed: bytes) -> bytes | None:
    """Two-byte key for a hand control (LHC / RHC) seed: seed XOR 0xFFFF (lhc_special.cpp / rhc_special.cpp)."""
    if len(seed) < 2:
        return None
    return bytes((seed[0] ^ 0xFF, seed[1] ^ 0xFF))


def radio_key(seed: bytes, fdbd: bytes | None) -> tuple[bytes | None, str]:
    """The radio has no algorithm: the seed must equal bytes 1-2 of DID 0xFDBD (read just before the seed
    request) and the key is bytes 3-4 (rad_special.cpp radComputeSecurityKey). Returns (key, reason if None)."""
    if len(seed) < 2 or fdbd is None or len(fdbd) < 4:
        return None, f"RAD unlock failed: DID 0xFDBD returned only {len(fdbd or b'')} byte(s) (need at least 4)"
    if seed[:2] != fdbd[:2]:
        return None, (f"RAD unlock failed: seed {seed[:2].hex().upper()} from 27 01 does not match DID 0xFDBD "
                      f"bytes 1-2 ({fdbd[:2].hex().upper()})")
    return bytes(fdbd[2:4]), ""
