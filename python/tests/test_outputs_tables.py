# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Output-test catalogue: outputs.json and the "which test set" rule must match the firmware exactly.

Compiles each module's *_outputs_data.h and its classifyProfileFrom*() function (cut out of *_outputs.cpp), dumps
every test, test set and rule, and compares with the generated JSON; then compares the profile choice for
thousands of calibration IDs / part numbers. Skipped if no C++ compiler is installed; CI always has one.
"""
from __future__ import annotations

import random
import shutil
import subprocess
from pathlib import Path

import pytest

from hd_diag import outputs

REPO = Path(__file__).resolve().parents[2]
MODULES = REPO / "src" / "modules"
CXX = shutil.which("g++") or shutil.which("clang++")

# module -> (folder, symbol prefix, classify function, C expression for the engine rule, extra field printers)
SPEC = {
    "ECM": ("ecm", "ECM", "classifyProfileFromCalibration", 'k.engine_on ? "running" : "off"',
            'k.secure', 'k.delay_s', 'k.start', 'k.off', 'k.ret', '""'),
    "ABS": ("abs", "ABS", "classifyProfileFromCalibration", 'k.engine_off ? "off" : "any"',
            'false', 'k.delay_s', 'k.start', 'k.off', 'k.ret', 'k.warn'),
    "BCM": ("bcm", "BCM", "classifyProfileFromPartsNumber", 'k.engine_off ? "off" : "any"',
            'false', 'k.delay_s', 'k.start', 'k.off', 'k.ret', 'k.warn'),
    "SPEEDO": ("spdo", "SPDO", "classifyProfileFromPartsNumber", '"any"',
               'k.secure', '0', '""', '""', '""', '""'),
}


def _extract(source: str, signature: str) -> str:
    start = source.index(signature)
    depth, j = 0, source.index("{", start)
    while True:
        depth += {"{": 1, "}": -1}.get(source[j], 0)
        if depth == 0:
            return source[start:j + 1]
        j += 1


def _program(module: str) -> str:
    folder, sym, classify, engine, secure, delay, start, off, ret, warn = SPEC[module]
    cpp = (MODULES / folder / f"{folder}_outputs.cpp").read_text()
    fn = _extract(cpp, f"static int {classify}(")
    ends = ("k.end1, k.end2, k.end3" if module == "SPEEDO" else "k.end1, k.end2, \"\"")
    has_steps = module in ("ECM", "SPEEDO")
    steps = r'''
        for (int s = 0; s < k.steps; s++) {
            char req[96]; const char* t = k.on; const char* c = k.cmds[s];
            if (strstr(t, "##")) { size_t p = strstr(t, "##") - t; snprintf(req, sizeof req, "%.*s%s%s", (int)p, t, c, t + p + 2); }
            else snprintf(req, sizeof req, "%s", c);
            printf("%d=%s;", k.vals[s], req);
        }''' if has_steps else ""
    return f'''
#include <stdio.h>
#include <string.h>
#include "{folder}_outputs_data.h"
{fn}
int main() {{
    printf("KINDS %d\\n", (int)(sizeof({sym}_OUT_KINDS) / sizeof({sym}_OUT_KINDS[0])));
    for (size_t i = 0; i < sizeof({sym}_OUT_KINDS) / sizeof({sym}_OUT_KINDS[0]); i++) {{
        const auto& k = {sym}_OUT_KINDS[i];
        const char* ends[3] = {{{ends}}};
        printf("%s|%s|%d|%d|%s|%d|%s|%s|%s|%s|", k.key, k.name, (int)k.mode, (int)({secure}), {engine}, (int)({delay}),
               {start}, k.on, {off}, {ret});
        for (int e = 0; e < 3; e++) if (ends[e][0]) printf("%s;", ends[e]);
        printf("|%s|", {warn});{steps}
        printf("\\n");
    }}
    for (size_t i = 0; i < sizeof({sym}_OUT_PROFILES) / sizeof({sym}_OUT_PROFILES[0]); i++) {{
        printf("PROFILE %s|", {sym}_OUT_PROFILES[i].name);
        for (int j = 0; j < {sym}_OUT_PROFILES[i].count; j++) printf("%s;", {sym}_OUT_KINDS[{sym}_OUT_PROFILES[i].kinds[j]].key);
        printf("\\n");
    }}
    printf("DEFAULT %d\\n", (int){sym}_OUT_DEFAULT_PROFILE);
    char line[256];
    while (fgets(line, sizeof line, stdin)) {{ line[strcspn(line, "\\r\\n")] = 0; printf("%d\\n", {classify}(line)); }}
}}
'''


@pytest.mark.skipif(CXX is None, reason="no C++ compiler")
@pytest.mark.parametrize("module", list(SPEC))
def test_catalogue_and_rules_match_firmware(module, tmp_path):
    folder = SPEC[module][0]
    src = tmp_path / f"{folder}.cpp"
    src.write_text(_program(module))
    exe = tmp_path / folder
    subprocess.run([CXX, "-std=c++17", "-w", f"-I{MODULES / folder}", "-o", str(exe), str(src)],
                   check=True, capture_output=True, text=True)

    rng = random.Random(module)
    rules = [r[0] for r in outputs._data()[module]["rules"]]
    idents = ["", "x", "SIM-PN"] + rules + [r[:-1] for r in rules] + [r + "Z" for r in rules]
    alphabet = "0123456789-ABCFZ"
    idents += ["".join(rng.choice(alphabet) for _ in range(rng.randrange(1, 11))) for _ in range(2000)]
    idents += [rng.choice(rules) + "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 3)))
               for _ in range(500) if rules]
    out = subprocess.run([str(exe)], input="\n".join(idents) + "\n", capture_output=True, text=True,
                         check=True).stdout.splitlines()

    count = int(out[0].split()[1])
    mode_codes = {"pulse": 1, "onoff": 2, "adjust": 3}
    expected_kinds = out[1:1 + count]
    got_kinds = [f"{k.key}|{k.name}|{mode_codes[k.mode]}|{int(k.secure)}|{k.engine}|{k.delay_s}|{k.start}|{k.on}|"
                 f"{k.off}|{k.ret}|{''.join(e + ';' for e in k.end)}|{k.warn}|"
                 f"{''.join(f'{s.value}={s.request};' for s in k.steps)}"
                 for k in outputs.kinds(module).values()]
    assert got_kinds == expected_kinds

    rest = out[1 + count:]
    profile_lines = [line for line in rest if line.startswith("PROFILE ")]
    assert [f"PROFILE {p.name}|{''.join(k.key + ';' for k in p.kinds)}" for p in outputs.profiles(module)] == \
        profile_lines
    default_line = rest[len(profile_lines)]
    assert default_line == f"DEFAULT {outputs._data()[module]['default_profile']}"
    choices = rest[len(profile_lines) + 1:]
    assert len(choices) == len(idents)
    for ident, expected in zip(idents, choices):
        assert outputs.profile_index(module, ident) == int(expected), (module, ident)


def test_catalogue_basics():
    assert outputs.output_modules() == ["ECM", "ABS", "BCM", "SPEEDO"]
    sim_ecm = outputs.select_profile("ECM", "41000706")             # the simulated ECM's calibration ID
    assert sim_ecm.name == "64B6A0"
    assert [k.key for k in sim_ecm.kinds][:3] == ["chassis_fan", "fan_a", "fan_b"]
    idle = outputs.kinds("ECM")["idle_speed_control"]
    assert idle.mode == "adjust" and idle.engine == "running" and idle.steps[1] == outputs.Step(1100, "2F050403028A")
    assert outputs.select_profile("ECM", "41001151") is None        # the database defines no tests for it
    assert outputs.select_profile("BCM", "SIM-UNKNOWN") is None     # BCM default: none
    assert outputs.select_profile("ABS", "41100060A").index == 6    # longest prefix wins over 41100060
    assert outputs.select_profile("SPEEDO", None).name == "Standard (CAN)"
    assert outputs.kinds("BCM")["fuel_pump"].warn.startswith("Don't do this activation")
    assert outputs.limits("ECM") == {"engine_running_rpm": 150, "onoff_max_s": 60.0, "adjust_max_s": 120.0,
                                     "keepalive_s": 2.0, "low_battery_v": 11.8}
    assert outputs.id_dids("BCM")[0] == 0xF1EA
    with pytest.raises(KeyError):
        outputs.kinds("RADIO")
