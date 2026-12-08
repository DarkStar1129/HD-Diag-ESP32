# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""config.json must match the firmware: compiles bcm_special_data.h, spdo_special_data.h and rad_special_data.h,
dumps every function, option and identification rule, and compares. Skipped if no C++ compiler is installed; CI
always has one."""
from __future__ import annotations

import json
import shutil
import subprocess
from importlib import resources
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MODULES = REPO / "src" / "modules"
CXX = shutil.which("g++") or shutil.which("clang++")

HARNESS = r'''
#include <stdio.h>
#include "bcm_special_data.h"
#include "spdo_special_data.h"
#include "rad_special_data.h"
static void dumpFns(const char* module, const CfgProfile* profiles, int n) {
    for (int p = 0; p < n; p++) {
        printf("PROFILE %s|%s\n", module, profiles[p].name);
        for (int i = 0; i < profiles[p].count; i++) { const CfgFn& f = profiles[p].fns[i];
            printf("FN %s|%s|%s|%d|%d|%d|%d|%d|%d|%d|%s\n", f.key, f.name, f.desc, f.did, f.pos, f.mask, f.rmask,
                   f.did2, f.pos2, f.mask2, f.warn);
            for (int o = 0; o < f.nopt; o++) printf("OPT %s|%d|%d\n", f.opts[o].text, f.opts[o].val, f.opts[o].val2); }
    }
}
int main() {
    printf("PROFILE BCM|BCM\n");
    for (int i = 0; i < BCM_SPC_FN_COUNT; i++) { const BcmSpcFn& f = BCM_SPC_FNS[i];
        printf("FN %s|%s|%s|%d|0|%d|%d|0|0|0|%s\n", f.key, f.name, f.desc, f.did, f.mask, f.rmask, f.warn);
        for (int o = 0; o < f.nopt; o++) printf("OPT %s|%d|0\n", f.opts[o].text, f.opts[o].val); }
    dumpFns("SPEEDO", SPDO_SPC_PROFILES, 1);
    dumpFns("RADIO", RAD_SPC_PROFILES, RAD_SPC_PROFILE_COUNT);
    for (unsigned i = 0; i < RAD_SPC_RULE_COUNT; i++) printf("RULE %s|%d\n", RAD_SPC_RULES[i].prefix, RAD_SPC_RULES[i].profile);
    printf("DEFAULT %d\n", RAD_SPC_DEFAULT_PROFILE);
}
'''


@pytest.mark.skipif(CXX is None, reason="no C++ compiler")
def test_config_tables_match_firmware(tmp_path):
    (tmp_path / "Arduino.h").write_text("#pragma once\n#include <stdint.h>\n")
    (tmp_path / "main.cpp").write_text(HARNESS)
    exe = tmp_path / "config"
    subprocess.run([CXX, "-std=c++17", "-w", f"-I{tmp_path}", f"-I{MODULES / 'cfg'}", f"-I{MODULES / 'bcm'}",
                    f"-I{MODULES / 'spdo'}", f"-I{MODULES / 'rad'}", "-o", str(exe), str(tmp_path / "main.cpp")],
                   check=True, capture_output=True, text=True)
    out = subprocess.run([str(exe)], capture_output=True, text=True, check=True).stdout.splitlines()

    data = json.loads(resources.files("hd_diag.data").joinpath("config.json").read_text())
    expected = []
    for module in ("BCM", "SPEEDO", "RADIO"):
        for p in data[module]["profiles"]:
            expected.append(f"PROFILE {module}|{p['name']}")
            for f in p["functions"]:
                expected.append(f"FN {f['key']}|{f['name']}|{f['desc']}|{f['did']}|{f['pos']}|{f['mask']}|{f['rmask']}|"
                                f"{f['did2']}|{f['pos2']}|{f['mask2']}|{f['warn']}")
                expected += [f"OPT {text}|{val}|{val2}" for text, val, val2 in f["options"]]
    expected += [f"RULE {prefix}|{index}" for prefix, index in data["RADIO"]["rules"]]
    expected.append(f"DEFAULT {data['RADIO']['default_profile']}")
    assert out == expected
