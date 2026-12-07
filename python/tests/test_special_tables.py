# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""procedures.json and special.json must match the firmware: compiles proc_tables.h and ecm_special_data.h (plus
ecm_special.cpp's classifyProfileFromCalibration()), dumps every step / function / rule and compares, then compares
the test-set choice for thousands of calibration IDs. Skipped if no C++ compiler is installed; CI always has one."""
from __future__ import annotations

import json
import random
import shutil
import subprocess
from importlib import resources
from pathlib import Path

import pytest

from hd_diag import special

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
CXX = shutil.which("g++") or shutil.which("clang++")

HARNESS = r'''
#include <stdio.h>
#include <string.h>
#include "proc_tables.h"
#include "ecm_special_data.h"
@CLASSIFY@
static const char* KINDS[] = {"info","confirm","input","session","send","seed","unlock","liveread","actuate","write",
                              "bitwrite","dwell","end"};
static const char* TAGS[] = {"none","gate_a","gate_b","finalize","complete_q"};
static const char* TYPES[] = {"","idle","cfgbit","reset","pair","speedo","","","","unsupported"};
int main() {
    for (int i = 0; i < PROC_DEFS_N; i++) {
        const ProcDef& d = PROC_DEFS[i];
        printf("PROC %s|%s|%s|%d|%d\n", d.id, d.name, d.desc, d.liveModule, d.flags);
        for (int j = 0; j < d.n; j++) { const ProcStep& s = d.steps[j];
            printf("STEP %s|%d|%s|%s|%s\n", KINDS[s.kind], s.target, TAGS[s.tag], s.text, s.note); }
    }
    for (int i = 0; i < ECM_SPC_KIND_COUNT; i++) { const EcmSpcKind& k = ECM_SPC_KINDS[i];
        printf("KIND %s|%s|%s|%s|%s|%d|%d|%d|%d|%d|%s|%d\n", k.key, k.name, k.desc, k.note, TYPES[k.type], k.pos, k.mask,
               k.vmin, k.vmax, k.step, k.cmd, k.delay_ms); }
    for (int i = 0; i < ECM_SPC_PROFILE_COUNT; i++) { printf("PROFILE %s|", ECM_SPC_PROFILES[i].name);
        for (int j = 0; j < ECM_SPC_PROFILES[i].count; j++) printf("%s;", ECM_SPC_KINDS[ECM_SPC_PROFILES[i].kinds[j]].key);
        printf("\n"); }
    char line[256];
    while (fgets(line, sizeof line, stdin)) { line[strcspn(line, "\r\n")] = 0; printf("%d\n", classifyProfileFromCalibration(line)); }
}
'''


def _extract(source: str, signature: str) -> str:
    start = source.index(signature)
    depth, j = 0, source.index("{", start)
    while True:
        depth += {"{": 1, "}": -1}.get(source[j], 0)
        if depth == 0:
            return source[start:j + 1]
        j += 1


@pytest.mark.skipif(CXX is None, reason="no C++ compiler")
def test_tables_match_firmware(tmp_path):
    (tmp_path / "Arduino.h").write_text("#pragma once\n#include <stdint.h>\n")
    (tmp_path / "async_log.h").write_text("#pragma once\n")
    shutil.copy(SRC / "core" / "config.h", tmp_path / "config.h")
    classify = _extract((SRC / "modules" / "ecm" / "ecm_special.cpp").read_text(),
                        "static int classifyProfileFromCalibration(")
    (tmp_path / "main.cpp").write_text("typedef void* SemaphoreHandle_t;\n#include \"config.h\"\n" + HARNESS.replace("@CLASSIFY@", classify))
    exe = tmp_path / "special"
    subprocess.run([CXX, "-std=c++17", "-w", f"-I{tmp_path}", f"-I{SRC / 'core'}", f"-I{SRC / 'modules' / 'ecm'}",
                    "-o", str(exe), str(tmp_path / "main.cpp")], check=True, capture_output=True, text=True)

    data = special._ecm()
    rules = [r[0] for r in data["rules"]]
    rng = random.Random(4)
    idents = ["", "x"] + rules + [r[:-1] for r in rules] + [r + "A" for r in rules]
    idents += ["".join(rng.choice("0123456789-ABC") for _ in range(rng.randrange(1, 11))) for _ in range(2000)]
    out = subprocess.run([str(exe)], input="\n".join(idents) + "\n", capture_output=True, text=True,
                         check=True).stdout.splitlines()

    procs = json.loads(resources.files("hd_diag.data").joinpath("procedures.json").read_text())["procedures"]
    expected = []
    for p in procs:
        expected.append(f"PROC {p['id']}|{p['name']}|{p['desc']}|{p['live_module']}|{int(p['wheel_interlock'])}")
        expected += [f"STEP {k}|{t}|{tag}|{text}|{note}" for k, t, tag, text, note in p["steps"]]
    expected += [f"KIND {k['key']}|{k['name']}|{k['desc']}|{k['note']}|{k['type']}|{k['pos']}|{k['mask']}|{k['vmin']}|"
                 f"{k['vmax']}|{k['step']}|{k['cmd']}|{k['delay_ms']}" for k in data["kinds"]]
    expected += [f"PROFILE {p['name']}|{''.join(k + ';' for k in p['kinds'])}" for p in data["profiles"]]
    assert out[:len(expected)] == expected
    choices = out[len(expected):]
    assert len(choices) == len(idents)
    for ident, choice in zip(idents, choices):
        assert special.ecm_profile_index(ident) == int(choice), ident
