# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Live data (DID 0x0200): the Python decoders and "which layout" rules must give exactly the firmware's results.

Compiles the firmware's own parse*Inputs0200() functions (cut out of src/core/uds_handler.cpp) and the
classify*CalibrationId() rules + tables (src/core/config.h) for this computer, then feeds both sides the same
thousands of random replies and calibration IDs. Skipped if no C++ compiler is installed; CI always has one.
"""
from __future__ import annotations

import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from hd_diag import live
from hd_diag.tables import _load

REPO = Path(__file__).resolve().parents[2]
CORE = REPO / "src" / "core"
CXX = shutil.which("g++") or shutil.which("clang++")
pytestmark = pytest.mark.skipif(CXX is None, reason="no C++ compiler")

DATA = _load("live_data.json")
ECM_FAMILIES = ["UNKNOWN", "M8", "TC_ETC", "TC_CABLE", "XL"]       # enum EcuFamily order
ABS_FAMILIES = list(DATA["abs"]["maps"])                             # A..D
BCM_FAMILIES = list(DATA["bcm"]["maps"])                             # A..E
GEN_MODULES = DATA["gen"]["modules"]


def _extract(source: str, signature: str) -> str:
    start = source.index(signature)
    depth, j = 0, source.index("{", start)
    while True:
        depth += {"{": 1, "}": -1}.get(source[j], 0)
        if depth == 0:
            return source[start:j + 1]
        j += 1


HARNESS = r'''
#include <stdio.h>
#include <stdlib.h>
typedef void* SemaphoreHandle_t;   // FreeRTOS type used by config.h's runtime structs (not needed here)
#include "config.h"
static uint32_t millis() { return 0; }
static EcuFamily current_ecu_family = ECU_FAMILY_TC_ETC;
static AbsFamily abs_family_current = ABS_FAMILY_DEFAULT;
static BcmFamily bcm_family_current = BCM_FAMILY_DEFAULT;
static bool      bcm_family_by_rule = false;
static uint8_t   gen_layout_current = 0;
static uint32_t  gen_layout_module  = 0;
static bool      gen_layout_latched = false;
@STRUCTS@
@FUNCTIONS@
static size_t hex(const char* s, uint8_t* out) {
    size_t n = 0; while (s[0] && s[1] && s[0] != '\n') { unsigned v; sscanf(s, "%2x", &v); out[n++] = (uint8_t)v; s += 2; }
    return n;
}
int main() {
    static char line[4096]; static uint8_t buf[2048];
    while (fgets(line, sizeof line, stdin)) {
        line[strcspn(line, "\r\n")] = 0;
        char cmd[8]; int arg = 0, arg2 = 0; char rest[3000] = "";
        if (sscanf(line, "%7s %d %d %2999[^\n]", cmd, &arg, &arg2, rest) < 3) { printf("?\n"); continue; }
        if (!strcmp(cmd, "cecm")) { const char* r = 0; int f = classifyCalibrationId(rest + 1, &r); printf("%d|%s\n", f, r); continue; }
        if (!strcmp(cmd, "cabs")) { const char* r = 0; int f = classifyAbsCalibrationId(rest + 1, &r); printf("%d|%s\n", f, r); continue; }
        if (!strcmp(cmd, "cbcm")) { const char* r = 0; int f = classifyBcmCalibrationId(rest + 1, &r); printf("%d|%s\n", f, r); continue; }
        if (!strcmp(cmd, "cgen")) { const char* r = 0; int f = classifyGenCalibrationId(findGenModule(arg), rest + 1, &r); printf("%d|%s\n", f, r ? r : "default"); continue; }
        size_t n = hex(rest, buf);
        if (!strcmp(cmd, "ecm")) {
            current_ecu_family = (EcuFamily)arg; EcmInputs0200 o;
            if (!UdsHandler_parseEcmInputs0200(buf, n, o)) { printf("-\n"); continue; }
            for (int i = 0; i < TOTAL_PARAM_COUNT; i++) {
                if (o.param_is_na[i]) printf("N;"); else printf("%.9g/%s;", (double)o.param_values[i], o.param_strings[i]);
            }
            printf("\n");
        } else if (!strcmp(cmd, "abs")) {
            abs_family_current = (AbsFamily)arg; AbsInputs0200 o;
            if (!UdsHandler_parseAbsInputs0200(buf, n, o)) { printf("-\n"); continue; }
            printf("%x|%x|%x|", o.value_present, o.state_present, o.state_on);
            for (int i = 0; i < ABSV_COUNT; i++) if (o.value_present & (1U << i)) printf("%.9g;", (double)o.values[i]);
            printf("\n");
        } else if (!strcmp(cmd, "bcm")) {
            bcm_family_current = (BcmFamily)arg; bcm_family_by_rule = arg2 != 0; BcmInputs0200 o;
            if (!UdsHandler_parseBcmInputs0200(buf, n, o)) { printf("-\n"); continue; }
            printf("%d|", o.family);
            if (o.voltage_present) printf("%.9g", (double)o.system_voltage);
            printf("|%llx|%llx\n", (unsigned long long)o.state_present, (unsigned long long)o.state_on);
        } else if (!strcmp(cmd, "gen")) {
            gen_layout_module = (uint32_t)arg; gen_layout_current = (uint8_t)arg2; gen_layout_latched = true; GenInputs0200 o;
            if (!UdsHandler_parseGenInputs0200((uint32_t)arg, buf, n, o)) { printf("-\n"); continue; }
            printf("%d|", o.layout);
            for (int i = 0; i < o.count; i++) printf("%s=%.9g;", GEN_KEYS[o.key[i]], (double)o.value[i]);
            printf("\n");
        }
    }
}
'''


@pytest.fixture(scope="module")
def firmware(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("live")
    (tmp / "async_log.h").write_text("#pragma once\n")       # config.h's logger include is not needed here
    shutil.copy(CORE / "config.h", tmp / "config.h")           # copied so "async_log.h" resolves to the stub
    header = (CORE / "uds_handler.h").read_text()
    structs = "\n".join(_extract(header, f"struct {name} {{") + ";" for name in
                        ("EcmInputs0200", "AbsInputs0200", "BcmInputs0200", "GenInputs0200"))
    source = (CORE / "uds_handler.cpp").read_text()
    functions = "\n".join(
        _extract(source, f"bool UdsHandler::{name}(").replace(f"bool UdsHandler::{name}(", f"static bool UdsHandler_{name}(", 1)
        for name in ("parseEcmInputs0200", "parseAbsInputs0200", "parseBcmInputs0200", "parseGenInputs0200"))
    src = tmp / "live.cpp"
    src.write_text(HARNESS.replace("@STRUCTS@", structs).replace("@FUNCTIONS@", functions))
    exe = tmp / "live"
    subprocess.run([CXX, "-O1", "-std=c++17", "-w", f"-I{tmp}", f"-I{REPO / 'test' / 'shims'}",
                    "-o", str(exe), str(src)], check=True, capture_output=True, text=True)

    def run(lines: list[str]) -> list[str]:
        out = subprocess.run([str(exe)], input="\n".join(lines) + "\n", capture_output=True, text=True, check=True)
        return out.stdout.split("\n")[: len(lines)]
    return run


def _g(v: float) -> str:
    return f"{v:.9g}"


def _payloads(rng: random.Random, lengths: list[int], count: int) -> list[bytes]:
    out = []
    for _ in range(count):
        n = rng.choice(lengths)
        style = rng.random()
        if style < 0.15:
            out.append(bytes([rng.choice((0x00, 0xFF))]) * n)
        else:
            out.append(bytes(rng.randrange(256) for _ in range(n)))
    return out


def test_ecm_decoder_matches_firmware(firmware):
    rng = random.Random(1)
    payloads = _payloads(rng, [0, 30, 41, 42, 64, 65, 66, 67, 68, 70, 74, 77, 80, 102, 120], 1500)
    payloads += [b"\x62\x02\x00" + p for p in _payloads(rng, [62, 65, 66, 74, 77], 200)]   # header left in
    cases = [(f, p) for p in payloads for f in range(len(ECM_FAMILIES))][::2]
    expected = firmware([f"ecm {f} 0 {p.hex()}" for f, p in cases])
    for (f, p), exp in zip(cases, expected):
        family = ECM_FAMILIES[f]
        frame = live.decode_ecm(p, family if family != "UNKNOWN" else "M8")
        if frame is None:
            assert exp == "-", (family, p.hex())
            continue
        got = "".join("N;" if v.value is None else
                      f"{_g(v.value)}/{v.text if v.discrete else format(v.value, '.2f')};" for v in frame.values)
        assert got == exp, (family, p.hex())


def test_abs_decoder_matches_firmware(firmware):
    rng = random.Random(2)
    keys = [k for k in DATA["abs"]["state_text"]]
    value_keys = ["front_wheel_speed", "rear_wheel_speed", "rear_right_wheel_speed", "vehicle_speed",
                  "abs_ecu_module_voltage", "front_actuator_current", "rear_actuator_current",
                  "front_actuator_voltage", "rear_actuator_voltage", "front_master_cylinder_pressure",
                  "rear_master_cylinder_pressure", "front_caliper_circuit_pressure", "rear_caliper_circuit_pressure"]
    cases = [(f, p) for p in _payloads(rng, list(range(0, 24)), 1500) for f in range(len(ABS_FAMILIES))]
    expected = firmware([f"abs {f} 0 {p.hex()}" for f, p in cases])
    for (f, p), exp in zip(cases, expected):
        frame = live.decode_abs(p, ABS_FAMILIES[f])
        if frame is None:
            assert exp == "-", p.hex()
            continue
        vp = sum(1 << value_keys.index(v.key) for v in frame.values if not v.discrete)
        sp = sum(1 << keys.index(v.key) for v in frame.values if v.discrete)
        so = sum(1 << keys.index(v.key) for v in frame.values if v.discrete and v.value)
        vals = {v.key: v.value for v in frame.values if not v.discrete}
        got = f"{vp:x}|{sp:x}|{so:x}|" + "".join(f"{_g(vals[k])};" for k in value_keys if k in vals)
        assert got == exp, (ABS_FAMILIES[f], p.hex())
        assert all(v.text == DATA["abs"]["state_text"][v.key][0 if v.value else 1] for v in frame.values if v.discrete)


def test_bcm_decoder_matches_firmware(firmware):
    rng = random.Random(3)
    keys = list(DATA["bcm"]["state_text"])
    cases = [(f, by_rule, p) for p in _payloads(rng, [0, 1, 5, 16, 17, 20, 28, 31, 47, 48, 50, 64, 70], 1200)
             for f in range(len(BCM_FAMILIES)) for by_rule in (0, 1)][::2]
    expected = firmware([f"bcm {f} {r} {p.hex()}" for f, r, p in cases])
    for (f, by_rule, p), exp in zip(cases, expected):
        layout = live.Layout("BCM", BCM_FAMILIES[f], "x" if by_rule else "default", by_rule=bool(by_rule))
        frame = live.decode(layout, p)
        if frame is None:
            assert exp == "-", p.hex()
            continue
        volt = frame.get("system_voltage")
        states = [v for v in frame.values if v.discrete]
        sp = sum(1 << keys.index(v.key) for v in states)
        so = sum(1 << keys.index(v.key) for v in states if v.value)
        got = f"{BCM_FAMILIES.index(frame.layout)}|{_g(volt.value) if volt else ''}|{sp:x}|{so:x}"
        assert got == exp, (BCM_FAMILIES[f], by_rule, p.hex())


def test_generic_decoder_matches_firmware(firmware):
    rng = random.Random(4)
    cases = []
    for name, m in GEN_MODULES.items():
        for li in range(len(m["layouts"])):
            for p in _payloads(rng, list(range(0, 50)) + [60, 80], 250):
                cases.append((name, m["request_id"], li, p))
    expected = firmware([f"gen {mid} {li} {p.hex()}" for _, mid, li, p in cases])
    for (name, _mid, li, p), exp in zip(cases, expected):
        module = "SPEEDO" if name == "SPDO" else name
        frame = live.decode_gen(module, p, GEN_MODULES[name]["layouts"][li]["name"])
        if frame is None:
            assert exp == "-", (name, li, p.hex())
            continue
        got = f"{li}|" + "".join(f"{v.key}={_g(v.value)};" for v in frame.values)
        assert got == exp, (name, li, p.hex())


def _cal_ids(rng: random.Random, rules: list[str]) -> list[str]:
    """Calibration IDs near the rule prefixes (exact, extended, truncated, mutated) plus random ones."""
    chars = "0123456789ABCXLxl-"
    ids = ["", " ", "\t41000706", "XL", "xl883", "  32107-11", "299", "300", "29", "2995", "abc", "STREET", "SERENGETI1"]
    for prefix in rules:
        ids += [prefix, prefix + rng.choice(chars) + rng.choice(chars), prefix[:-1], " " + prefix,
                prefix[:-1] + rng.choice(chars)]
    ids += ["".join(rng.choice(chars) for _ in range(rng.randrange(1, 12))) for _ in range(800)]
    return [i for i in ids if "\n" not in i]


def test_layout_rules_match_firmware(firmware):
    rng = random.Random(5)
    ecm_ids = _cal_ids(rng, [r[0] for r in DATA["ecm"]["prefix_rules"]])
    abs_ids = _cal_ids(rng, [r[0] for r in DATA["abs"]["rules"]])
    bcm_ids = _cal_ids(rng, [r[0] for r in DATA["bcm"]["rules"]])
    gen_cases = [(name, m["request_id"], cal) for name, m in GEN_MODULES.items()
                 for cal in _cal_ids(rng, [r[0] for r in m["rules"]])]
    lines = ([f"cecm 0 0 |{c}" for c in ecm_ids] + [f"cabs 0 0 |{c}" for c in abs_ids] +
             [f"cbcm 0 0 |{c}" for c in bcm_ids] + [f"cgen {mid} 0 |{c}" for _, mid, c in gen_cases])
    expected = iter(firmware(lines))
    for cal in ecm_ids:
        family, rule = live.classify_ecm(cal)
        assert f"{ECM_FAMILIES.index(family)}|{rule}" == next(expected), repr(cal)
    for cal in abs_ids:
        family, rule = live.classify_abs(cal)
        assert f"{ABS_FAMILIES.index(family)}|{rule}" == next(expected), repr(cal)
    for cal in bcm_ids:
        family, rule = live.classify_bcm(cal)
        assert f"{BCM_FAMILIES.index(family)}|{rule}" == next(expected), repr(cal)
    for name, _mid, cal in gen_cases:
        index, rule = live.classify_gen("SPEEDO" if name == "SPDO" else name, cal)
        assert f"{index}|{rule}" == next(expected), (name, repr(cal))


def test_generated_tables_match_compiled_sizes(firmware):
    """Sanity check on the generator: row counts in live_data.json agree with what the compiler sees."""
    assert all(len(rows) == 41 for rows in DATA["ecm"]["maps"].values())
    assert re.search(r"#define GEN_KEY_COUNT (\d+)", (CORE / "config.h").read_text()).group(1) == \
        str(len(DATA["gen"]["meta"]))
