#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Generate the Python app's data files from the ESP32 firmware's C headers.

The firmware headers stay the single source of truth: add a DTC, module or ECU-info item there, run this
script, and the Python app picks it up. CI runs it with --check to make sure the JSON is never stale.

    python python/tools/gen_tables.py           # (re)write python/hd_diag/data/*.json
    python python/tools/gen_tables.py --check   # exit 1 if any JSON file is out of date

Reads:  src/core/config.h              -> modules.json  (module CAN IDs, UDS service IDs, well-known DIDs)
        src/diagnostics/hd_dtc_db.h    -> dtc_db.json   (offline DTC descriptions)
        src/diagnostics/ecu_info_data.h -> ecu_info.json (ECU identification items per module)
        src/diagnostics/vin_data.h     -> vin.json      (VIN pattern table for the VIN decoder)
        src/core/config.h (5-5D) + web_src/js/04-live-inputs.js -> live_data.json (DID 0x0200 layouts, labels, units)
        src/modules/*/*_outputs_data.h + *_outputs.cpp -> outputs.json (output tests, test sets, time limits)
        src/core/proc_tables.h       -> procedures.json (guided procedures: ABS bleed, ABS complete installation...)
        src/modules/ecm/ecm_special_data.h -> special.json (ECM special functions per calibration)
        src/modules/ecm/ecm_algo_data*.h -> ecm_seedkey_t1.bin / ecm_seedkey_t2.bin (ECM seed->key tables,
                                            big-endian 16-bit words in firmware order)
        src/modules/{bcm,spdo,rad}/*_special_data.h -> config.json (configuration options per module)
        src/modules/bcm/bcm_algo_data.h  -> bcm_seedkey.bin (BCM seed->key table, flat, big-endian words)
        web_src/                         -> web/index.html, web/style.css, web/main.js (the ESP32 web UI, served
                                            by `hd-diag web`; assembled exactly as build_web_ui.py does)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONFIG_H = REPO / "src" / "core" / "config.h"
DTC_DB_H = REPO / "src" / "diagnostics" / "hd_dtc_db.h"
ECU_INFO_H = REPO / "src" / "diagnostics" / "ecu_info_data.h"
VIN_DATA_H = REPO / "src" / "diagnostics" / "vin_data.h"
LIVE_JS = REPO / "web_src" / "js" / "04-live-inputs.js"
OUT_DIR = REPO / "python" / "hd_diag" / "data"
WEB_SRC = REPO / "web_src"

# "Engine Control Module" style names for the module list (the firmware comments carry them).
_DEFINE = re.compile(r"^#define\s+(\w+)\s+(0x[0-9A-Fa-f]+)\s*(?://\s*(.*))?$", re.M)


def _c_string(literal: str) -> str:
    """Unescape the body of a C string literal (the firmware tables only use \\" and \\\\)."""
    return re.sub(r"\\(.)", r"\1", literal)


def parse_config(text: str) -> dict:
    modules, services, dids = [], {}, {}
    for name, value, comment in _DEFINE.findall(text):
        number = int(value, 16)
        comment = (comment or "").strip()
        if name.startswith("HD_ECU_"):
            acronym = name[len("HD_ECU_"):]
            description = re.sub(r"\s*\(.*\)\s*$", "", comment)          # drop "(reply 0x7D8)" style notes
            modules.append({"name": acronym, "description": description,
                            "request_id": number, "response_id": number + 8})
        elif name.startswith("UDS_SID_"):
            services[name[len("UDS_SID_"):]] = number
        elif name.startswith("HD_DID_"):
            dids[name[len("HD_DID_"):]] = number
    if not modules or not services:
        raise SystemExit(f"gen_tables: no modules/services found in {CONFIG_H}")
    return {"_source": "src/core/config.h", "modules": modules, "services": services, "dids": dids}


def parse_dtc_db(text: str) -> dict:
    entries = re.findall(r'^\s*\{\s*"([PCBU][0-9A-F]{4})",\s*"((?:[^"\\]|\\.)*)"\s*\}', text, re.M)
    if not entries:
        raise SystemExit(f"gen_tables: no DTC entries found in {DTC_DB_H}")
    codes = {code: _c_string(desc) for code, desc in entries}
    if len(codes) != len(entries):
        raise SystemExit("gen_tables: duplicate DTC codes in hd_dtc_db.h")
    return {"_source": "src/diagnostics/hd_dtc_db.h", "count": len(codes), "codes": codes}


_STR = r'"((?:[^"\\]|\\.)*)"'
_NUM = r"(-?[0-9.]+f?|0x[0-9A-Fa-f]+)"


def _num(token: str) -> float | int:
    token = token.rstrip("f")
    if token.lower().startswith("0x"):
        return int(token, 16)
    return float(token) if "." in token else int(token)


def parse_ecu_info(text: str) -> dict:
    kinds = {0: "ascii", 1: "hex", 2: "date", 3: "num", 4: "mask", 5: "enum"}

    # Enums: INFO_ENUM_n[] = {{v,"text"},...}; INFO_ENUMS[] = {{INFO_ENUM_n,count,"default"},...}
    enum_values = {}
    for idx, body in re.findall(r"static const InfoEnumEntry INFO_ENUM_(\d+)\[\] = \{(.*?)\};", text):
        enum_values[int(idx)] = {int(v): _c_string(t) for v, t in re.findall(r"\{(\d+)," + _STR + r"\}", body)}
    enums_body = re.search(r"static const InfoEnum INFO_ENUMS\[\] = \{(.*?)\};", text).group(1)
    enums = []
    for idx, _count, default in re.findall(r"\{INFO_ENUM_(\d+),(\d+)," + _STR + r"\}", enums_body):
        enums.append({"values": {str(k): v for k, v in enum_values[int(idx)].items()}, "default": _c_string(default)})

    # Item arrays: INFO_Mxxx_n[] = { {"label",kind,0xDID,pos,len,0xMASK,enumId,scale,offset,dec,"on","off"}, ... };
    item_re = re.compile(r"\{" + _STR + r",(\d+),(0x[0-9A-Fa-f]+),(\d+),(\d+),(0x[0-9A-Fa-f]+),(\d+),"
                         + _NUM + "," + _NUM + r",(\d+)," + _STR + "," + _STR + r"\}")
    item_arrays = {}
    for name, body in re.findall(r"static const InfoItem (INFO_M\w+)\[\] = \{(.*?)\n\};", text, re.S):
        items = []
        for (label, kind, did, pos, length, mask, enum_id, scale, offset, dec, on, off) in item_re.findall(body):
            items.append({"label": _c_string(label), "kind": kinds[int(kind)], "did": int(did, 16),
                          "byte_position": int(pos), "byte_length": int(length), "mask": int(mask, 16),
                          "enum": int(enum_id), "scale": float(_num(scale)), "offset": float(_num(offset)),
                          "decimals": int(dec), "on": _c_string(on), "off": _c_string(off)})
        item_arrays[name] = items

    def sets_for(prefix: str) -> list:
        body = re.search(r"static const InfoSetDef " + prefix + r"_SETS\[\] = \{(.*?)\};", text).group(1)
        result = []
        for set_name, arr, count in re.findall(r"\{" + _STR + r",(INFO_M\w+),(\d+)\}", body):
            if len(item_arrays[arr]) != int(count):
                raise SystemExit(f"gen_tables: {arr} has {len(item_arrays[arr])} items, header says {count}")
            result.append({"name": _c_string(set_name), "items": item_arrays[arr]})
        return result

    def rules_for(prefix: str) -> list:
        body = re.search(r"static const InfoRule " + prefix + r"_RULES\[\] = \{(.*?)\};", text).group(1)
        return [{"prefix": _c_string(p), "set": int(s)} for p, s in re.findall(r"\{" + _STR + r",(\d+)\}", body)]

    modules_body = re.search(r"static const InfoModuleDef INFO_MODULES\[\] = \{(.*?)\n\};", text, re.S).group(1)
    modules = []
    for mod_id, mod_name, prefix, _set_count, _rules_arr, rule_count, default_set in re.findall(
            r"\{(0x[0-9A-Fa-f]+)," + _STR + r",(INFO_M\w+)_SETS,(\d+),(INFO_M\w+)_RULES,(\d+),(\d+)\}", modules_body):
        rules = rules_for(prefix)[: int(rule_count)]          # the firmware only consults the first rule_count rules
        modules.append({"request_id": int(mod_id, 16), "name": _c_string(mod_name), "sets": sets_for(prefix),
                        "rules": rules, "default_set": int(default_set)})
    if not modules:
        raise SystemExit(f"gen_tables: no modules found in {ECU_INFO_H}")
    return {"_source": "src/diagnostics/ecu_info_data.h", "enums": enums, "modules": modules}


def parse_vin_data(text: str) -> dict:
    def string_list(name: str) -> list[str]:
        body = re.search(r"static const char\* const " + name + r"\[\] = \{(.*?)\};", text).group(1)
        return [_c_string(s) for s in re.findall(_STR, body)]

    entries = re.findall(r"\{\{'(.)','(.)','(.)','(.)','(.)','(.)','(.)'\},(\d+),(\d+),(\d+),(\d+)\}", text)
    declared = int(re.search(r"#define VIN_TABLE_COUNT (\d+)", text).group(1))
    if len(entries) != declared:
        raise SystemExit(f"gen_tables: parsed {len(entries)} VIN entries, header declares {declared}")
    table = [["".join(e[:7]), int(e[7]), int(e[8]), int(e[9]), int(e[10])] for e in entries]
    return {"_source": "src/diagnostics/vin_data.h",
            "_format": "table rows: [pattern of VIN chars 1,2,3,5,6,7,10 ('#' = any), manufacturer, family, engine, type]",
            "manufacturers": string_list("VIN_MAN"), "families": string_list("VIN_FAM"),
            "engines": string_list("VIN_ENG"), "types": string_list("VIN_TYP"), "table": table}


# ---- live data (DID 0x0200) ---------------------------------------------------------------------------------
def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def _c_block(text: str, name: str) -> str:
    """Body of the brace initializer `name[...] = { ... };` (or of `enum name ... { ... }`)."""
    match = re.search(r"\b" + re.escape(name) + r"\b[^={;]*(?:=\s*)?\{", text)
    if not match:
        raise SystemExit(f"gen_tables: {name} not found in config.h")
    depth, start = 1, match.end()
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i]
    raise SystemExit(f"gen_tables: unterminated {name}")


def _c_rows(body: str) -> list[list[str]]:
    """Top-level `{a, b, "c"}` rows of an initializer body, as token lists."""
    return [[t.strip() for t in re.findall(r'"(?:[^"\\]|\\.)*"|[^,]+', row)]
            for row in re.findall(r"\{([^{}]*)\}", body)]


def _c_value(token: str, enums: dict[str, int]):
    if token.startswith('"'):
        return _c_string(token[1:-1])
    if token in enums:
        return enums[token]
    return _num(token)


def _c_enum(text: str, name: str) -> list[str]:
    body = _c_block(text, name)
    return [n.split("=")[0].strip() for n in body.split(",") if n.strip()]


def _c_strings(text: str, name: str) -> list[str]:
    return [_c_string(s) for s in re.findall(_STR, _c_block(text, name))]


def _js_params(js: str, name: str) -> list[dict]:
    """Display metadata (label / unit / decimals) the web UI keeps for each live-data key."""
    body = re.search(r"const " + name + r" = \[(.*?)\n\];", js, re.S).group(1)
    params = []
    for row in re.findall(r"\{([^{}]*)\}", body):
        fields = dict(re.findall(r"(\w+):\s*('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|[\w.]+)", row))
        entry = {"key": fields["key"][1:-1], "label": fields["label"][1:-1], "unit": fields["unit"][1:-1]}
        if fields.get("isDiscrete") == "true":
            entry["discrete"] = True
        else:
            entry["decimals"] = int(fields.get("decimals", 2))
        params.append(entry)
    return params


def parse_live_data(config_text: str, js_text: str) -> dict:
    text = _strip_comments(config_text)
    no_enums: dict[str, int] = {}

    # ECM: one 41-slot map per engine family + the calibration-ID prefix rules.
    param_index = _c_enum(text, "ParamIndex")
    count = param_index.index("TOTAL_PARAM_COUNT")
    ecm_maps = {}
    for family in ("M8", "TC_ETC", "TC_CABLE", "XL"):
        rows = [[_c_value(t, no_enums) for t in row] for row in _c_rows(_c_block(text, f"Map_{family}_0200"))]
        if len(rows) != count:
            raise SystemExit(f"gen_tables: Map_{family}_0200 has {len(rows)} rows, expected {count}")
        ecm_maps[family] = [[r[5], r[0], r[1], r[2], r[3], r[4]] for r in rows]
    ecm_rules = [[_c_string(p[1:-1]), f.replace("ECU_FAMILY_", "")] for p, f in _c_rows(_c_block(text, "ECU_PREFIX_RULES"))]
    default = re.search(r"#define\s+ECU_FAMILY_DEFAULT\s+ECU_FAMILY_(\w+)", text).group(1)
    cable_limit = int(re.search(r"#define\s+ECU_CABLE_NUMERIC_LIMIT\s+(\d+)", text).group(1))
    ecm = {"maps": ecm_maps, "first_flag_index": param_index.index("IDX_FLAG_RUN"), "prefix_rules": ecm_rules,
           "default_family": default, "unknown_family_map": "M8", "cable_numeric_limit": cable_limit,
           "params": _js_params(js_text, "ECM_DID_0200_PARAMETERS")}

    # ABS: four families of values + on/off states.
    abs_v = {n: i for i, n in enumerate(_c_enum(text, "AbsValueIdx"))}
    abs_s = {n: i for i, n in enumerate(_c_enum(text, "AbsStateIdx"))}
    value_keys, state_keys = _c_strings(text, "ABS_VALUE_KEYS"), _c_strings(text, "ABS_STATE_KEYS")
    yes_no = [int(v) for v in _c_block(text, "ABS_STATE_YESNO").split(",")]
    abs_maps = {}
    for name in re.findall(r'\{"(\w)",\s*AbsMap\w_Values', _c_block(text, "ABS_FAMILY_MAPS")):
        values = [[value_keys[abs_v[r[0]]], _num(r[1]), _num(r[2]), _num(r[3]), _num(r[4])]
                  for r in _c_rows(_c_block(text, f"AbsMap{name}_Values"))]
        states = [[state_keys[abs_s[r[0]]], _num(r[1]), _num(r[2])] for r in _c_rows(_c_block(text, f"AbsMap{name}_States"))]
        abs_maps[name] = {"values": values, "states": states}
    abs_rules = [[_c_string(p[1:-1]), f.replace("ABS_FAMILY_", "")] for p, f in _c_rows(_c_block(text, "ABS_CAL_RULES"))]
    abs_ = {"maps": abs_maps, "rules": abs_rules,
            "default_family": re.search(r"#define\s+ABS_FAMILY_DEFAULT\s+ABS_FAMILY_(\w+)", text).group(1),
            "state_text": {k: (["Yes", "No"] if yes_no[i] else ["On", "Off"]) for i, k in enumerate(state_keys)},
            "params": _js_params(js_text, "ABS_DID_0200_PARAMETERS")}

    # BCM: five families (battery voltage + on/off states with per-state wording).
    bcm_s = {n: i for i, n in enumerate(_c_enum(text, "BcmStateIdx"))}
    bcm_keys = _c_strings(text, "BCM_STATE_KEYS")
    bcm_text = [[_c_string(a), _c_string(b)] for a, b in re.findall(r"\{\s*" + _STR + r"\s*,\s*" + _STR + r"\s*\}",
                                                                     _c_block(text, "BCM_STATE_TEXT"))]
    bcm_maps = {}
    for name, volt, states in re.findall(r'\{"(\w)",\s*\{([^}]*)\},\s*(\w+)', _c_block(text, "BCM_FAMILY_MAPS")):
        off, length, scale = (t.strip() for t in volt.split(","))
        bcm_maps[name] = {"voltage": [_num(off), _num(length), _num(scale)],
                          "states": [[bcm_keys[bcm_s[r[0]]], _num(r[1]), _num(r[2])]
                                     for r in _c_rows(_c_block(text, states))]}
    bcm_rules = [[_c_string(p[1:-1]), f.replace("BCM_FAMILY_", "")] for p, f in _c_rows(_c_block(text, "BCM_CAL_RULES"))]
    bcm = {"maps": bcm_maps, "rules": bcm_rules,
           "default_family": re.search(r"#define\s+BCM_FAMILY_DEFAULT\s+BCM_FAMILY_(\w+)", text).group(1),
           "unmatched_long_family": "E", "unmatched_short_family": "B", "unmatched_long_min_length": 48,
           "state_text": dict(zip(bcm_keys, bcm_text)),
           "params": _js_params(js_text, "BCM_DID_0200_PARAMETERS")}

    # Generic modules (SCM, LHC, RHC, EHCU, SPEEDO).
    gen_keys = _c_strings(text, "GEN_KEYS")
    gen_modules = {}
    for row in re.findall(r"\{(0x[0-9A-Fa-f]+),\s*\"(\w+)\",\s*(\w+),\s*(\d+),\s*(\w+),\s*(\d+),\s*(\d+)\}",
                          _c_block(text, "GEN_MODULES")):
        module_id, name, layouts_name, _, rules_name, _, default_layout = row
        layouts = []
        for lname, items_name, _ in re.findall(r'\{"([\w-]+)",\s*(\w+),\s*(\d+)\}', _c_block(text, layouts_name)):
            items = [[gen_keys[int(r[0])], "flag" if int(r[1]) else "value", int(r[2]), int(r[3]), int(r[4]), _num(r[5])]
                     for r in _c_rows(_c_block(text, items_name))]
            layouts.append({"name": lname, "items": items})
        rules = [] if rules_name == "nullptr" else [[_c_string(p[1:-1]), int(i)]
                                                   for p, i in _c_rows(_c_block(text, rules_name))]
        gen_modules[name] = {"request_id": int(module_id, 16), "layouts": layouts, "rules": rules,
                             "default_layout": int(default_layout)}
    meta = json.loads(re.search(r"const GEN_PARAM_META = (\{.*?\});\n", js_text).group(1))
    gen = {"modules": gen_modules, "meta": meta}

    return {"_source": "src/core/config.h (sections 5-5D) + web_src/js/04-live-inputs.js (labels, units)",
            "_format": {"ecm.maps": "[key, byte offset, length (0 = N/A), bit mask (0xFF = analog), scale, offset]",
                        "abs.maps": "values [key, offset, length, scale, add]; states [key, offset, mask]",
                        "bcm.maps": "voltage [offset, length, scale]; states [key, offset, mask]",
                        "gen.modules": "layout items [key, kind, bytes, offset, mask, scale]"},
            "ecm": ecm, "abs": abs_, "bcm": bcm, "gen": gen}


# ---- output tests ---------------------------------------------------------------------------------------------
def _c_tree(body: str) -> list:
    """Parse a brace initializer body into nested lists of raw tokens: {a, "b", {1, 2}} -> [['a', '"b"', ['1', '2']]]."""
    tokens = re.findall(r'"(?:[^"\\]|\\.)*"|[{},]|[^{},\s"]+(?:\s+[^{},\s"]+)*', body)
    stack: list[list] = [[]]
    for tok in tokens:
        if tok == "{":
            stack.append([])
        elif tok == "}":
            done = stack.pop()
            stack[-1].append(done)
        elif tok != ",":
            stack[-1].append(tok)
    return stack[0]


def _c_struct_fields(text: str, name: str) -> list[str]:
    """Field names of `struct name { type field; type field[5]; ... }` in declaration order."""
    body = _c_block(text, name)
    return [m.group(1) for m in re.finditer(r"\b(\w+)\s*(?:\[[^\]]*\])?\s*;", body)]


def _c_scalar(token, enums: dict[str, int]):
    if isinstance(token, list):
        return [_c_scalar(t, enums) for t in token]
    if token in ("true", "false"):
        return token == "true"
    return _c_value(token, enums)


def _c_int_define(text: str, name: str) -> int:
    return int(re.search(r"#define\s+" + name + r"\s+(-?\d+)", text).group(1))


# Module, header, symbol prefix, source of its constants. The DIDs each firmware engine reads to pick the test set.
_OUTPUT_MODULES = [
    ("ECM", "ecm", "ECM", "ECMO_", [0xF193, 0xF1ED]),
    ("ABS", "abs", "ABS", "ABSO_", [0xF193, 0xF1ED]),
    ("BCM", "bcm", "BCM", "BCMO_", [0xF1EA, 0xF1EE, 0xF1ED, 0xF193]),
    ("SPEEDO", "spdo", "SPDO", "SPDOO_", [0xF1ED, 0xF193]),
]
_MODE_NAMES = {1: "pulse", 2: "onoff", 3: "adjust"}


def parse_outputs(src_dir: Path) -> dict:
    modules = {}
    for name, folder, sym, const_prefix, id_dids in _OUTPUT_MODULES:
        header = _strip_comments((src_dir / "modules" / folder / f"{folder}_outputs_data.h").read_text(encoding="utf-8"))
        engine = _strip_comments((src_dir / "modules" / folder / f"{folder}_outputs.cpp").read_text(encoding="utf-8"))
        mode_enum = re.search(r"enum\s+\w+OutMode\s*:\s*uint8_t\s*\{([^}]*)\}", header).group(1)
        enums = {n.strip(): int(v) for n, v in re.findall(r"(\w+)\s*=\s*(\d+)", mode_enum)}
        fields = _c_struct_fields(header, f"{sym.title() if sym != 'SPDO' else 'Spdo'}OutKind")
        kinds = []
        for row in _c_tree(_c_block(header, f"{sym}_OUT_KINDS")):
            raw = dict(zip(fields, (_c_scalar(t, enums) for t in row)))
            if len(row) != len(fields):
                raise SystemExit(f"gen_tables: {sym}_OUT_KINDS row has {len(row)} fields, expected {len(fields)}")
            if "engine_on" in raw:                     # ECM: running-only tests, all others need the engine off
                engine_rule = "running" if raw["engine_on"] else "off"
            elif "engine_off" in raw:                  # ABS / BCM: some tests need the engine off
                engine_rule = "off" if raw["engine_off"] else "any"
            else:                                      # speedometer: no engine rule
                engine_rule = "any"
            # Adjust steps as full requests: the ECM table holds a byte for the '##' in its 'on' template,
            # the speedometer table already holds whole requests.
            steps = [{"value": v, "request": raw["on"].replace("##", c) if "##" in raw.get("on", "") else c}
                     for v, c in zip(raw.get("vals", []), raw.get("cmds", []))][:raw.get("steps", 0)]
            kinds.append({
                "key": raw["key"], "name": raw["name"], "mode": _MODE_NAMES[raw["mode"]],
                "secure": bool(raw.get("secure", False)), "engine": engine_rule, "delay_s": raw.get("delay_s", 0),
                "start": raw.get("start", ""), "on": raw.get("on", ""), "off": raw.get("off", ""),
                "ret": raw.get("ret", ""), "end": [e for e in (raw.get("end1", ""), raw.get("end2", ""),
                                                             raw.get("end3", "")) if e],
                "warn": raw.get("warn", ""), "steps": steps,
            })
        profiles = []
        for row in _c_tree(_c_block(header, f"{sym}_OUT_PROFILES")):
            pname, count, indexes = _c_string(row[0][1:-1]), int(row[1]), [int(i) for i in row[2]]
            profiles.append({"name": pname, "kinds": [kinds[i]["key"] for i in indexes[:count]]})
        rule_count = re.search(r"#define\s+" + sym + r"_OUT(?:_CAL)?_RULE_COUNT\s+(\d+)", header)
        rules_name = f"{sym}_OUT_CAL_RULES" if f"{sym}_OUT_CAL_RULES" in header else f"{sym}_OUT_RULES"
        rules = [[_c_string(r[0][1:-1]), int(r[1])] for r in _c_tree(_c_block(header, rules_name))]
        rules = rules[:int(rule_count.group(1))] if rule_count else rules
        consts = {n: int(v) for n, v in re.findall(r"static const uint32_t\s+" + const_prefix + r"(\w+)\s*=\s*(\d+)", engine)}
        low_batt = re.search(r"static const float\s+" + const_prefix + r"LOW_BATT_V\s*=\s*([0-9.]+)f", engine)
        modules[name] = {
            "id_dids": id_dids,
            "kinds": kinds, "profiles": profiles, "rules": rules,
            "default_profile": _c_int_define(header, f"{sym}_OUT_DEFAULT_PROFILE"),
            "limits": {
                "engine_running_rpm": consts["ENGINE_RUNNING_RPM"],
                "onoff_max_s": (consts.get("MAX_ON_MS_ONOFF") or consts["MAX_ON_MS"]) / 1000,
                "adjust_max_s": consts.get("MAX_ON_MS_ADJUST", 0) / 1000,
                "keepalive_s": consts["KEEPALIVE_MS"] / 1000,
                "low_battery_v": float(low_batt.group(1)) if low_batt else None,
            },
        }
    return {"_source": "src/modules/{ecm,abs,bcm,spdo}/*_outputs_data.h + limits from *_outputs.cpp",
            "_format": {"kinds": "mode pulse = start, wait delay_s, then ret; onoff = on / off, end on release; "
                                 "adjust = start (arm), then steps[i].request, end on "
                                 "release. engine: 'running' / 'off' / 'any' = what the engine must be doing.",
                        "rules": "[calibration or part-number prefix, profile index] - longest prefix wins; "
                                 "profile -1 = no tests defined",
                        "id_dids": "DIDs read in this order to pick the profile (first one readable wins)"},
            "modules": modules}


# ---- guided procedures and ECM special functions ---------------------------------------------------------------
def parse_procedures(src_dir: Path) -> dict:
    """proc_tables.h -> every procedure's steps (kind, target, tag, text, note) and its flags."""
    runner_h = _strip_comments((src_dir / "core" / "proc_runner.h").read_text(encoding="utf-8"))
    tables = _strip_comments((src_dir / "core" / "proc_tables.h").read_text(encoding="utf-8"))
    tables = re.sub(r'"\s+"', "", tables)                     # join adjacent string literals
    config = (src_dir / "core" / "config.h").read_text(encoding="utf-8")
    kind_names = [n.strip().split("=")[0].strip() for n in _c_block(runner_h, "ProcKind").split(",") if n.strip()]
    tag_names = [n.strip().split("=")[0].strip() for n in _c_block(runner_h, "ProcTag").split(",") if n.strip()]
    enums = {n: i for i, n in enumerate(kind_names)} | {n: i for i, n in enumerate(tag_names)}
    enums |= {"PF_NONE": 0, "PF_WHEEL_INTERLOCK": 1}
    enums |= {m.group(1): int(m.group(2), 16) for m in re.finditer(r"#define\s+(HD_ECU_\w+)\s+0x([0-9A-Fa-f]+)", config)}
    procedures = []
    for row in _c_tree(_c_block(tables, "PROC_DEFS")):
        pid, name, desc, live, flags, steps_sym = row[:6]
        steps = []
        for srow in _c_tree(_c_block(tables, steps_sym)):
            kind, target, tag, text, note = srow
            steps.append([kind_names[enums[kind]][2:].lower(), _c_value(target, enums),
                          tag_names[enums[tag]][3:].lower(), _c_string(text[1:-1]), _c_string(note[1:-1])])
        procedures.append({"id": _c_string(pid[1:-1]), "name": _c_string(name[1:-1]), "desc": _c_string(desc[1:-1]),
                           "live_module": _c_value(live, enums), "wheel_interlock": _c_value(flags, enums) == 1,
                           "steps": steps})
    return {"_source": "src/core/proc_tables.h (steps) + proc_runner.h (step kinds)",
            "_format": {"steps": "[kind, target CAN id (0 = operator prompt), tag, text (prompt or UDS hex, {V} = "
                                 "operator input), note (log text; 'press' / 'release' / 'pumpwait' gates a prompt)]"},
            "procedures": procedures}


def parse_ecm_special(src_dir: Path) -> dict:
    """ecm_special_data.h -> ECM special-function kinds, test sets and calibration rules."""
    header = _strip_comments((src_dir / "modules" / "ecm" / "ecm_special_data.h").read_text(encoding="utf-8"))
    type_names = {int(v): n[5:].lower() for n, v in re.findall(r"(ECMS_\w+)\s*=\s*(\d+)", header)}
    fields = _c_struct_fields(header, "EcmSpcKind")
    kinds = []
    for row in _c_tree(_c_block(header, "ECM_SPC_KINDS")):
        raw = dict(zip(fields, (_c_scalar(t, {}) for t in row)))
        raw["type"] = type_names[raw["type"]]
        kinds.append(raw)
    profiles = []
    for row in _c_tree(_c_block(header, "ECM_SPC_PROFILES")):
        indexes = [int(i) for i in row[2]][:int(row[1])]
        profiles.append({"name": _c_string(row[0][1:-1]), "kinds": [kinds[i]["key"] for i in indexes]})
    rules = [[_c_string(r[0][1:-1]), int(r[1])] for r in _c_tree(_c_block(header, "ECM_SPC_CAL_RULES"))]
    return {"_source": "src/modules/ecm/ecm_special_data.h",
            "_format": {"kinds": "type: idle / cfgbit / reset / pair / speedo / unsupported; vmin..vmax = allowed "
                                 "value range; cmd = request for 'reset'; delay_ms = how long it runs",
                        "rules": "[calibration prefix, profile index] - longest prefix wins"},
            "ecm": {"kinds": kinds, "profiles": profiles, "rules": rules,
                    "default_profile": _c_int_define(header, "ECM_SPC_DEFAULT_PROFILE")}}


# ---- configuration options (BCM / speedometer / radio) ---------------------------------------------------------
def _cfg_options(header: str) -> dict[str, list]:
    """Every `static const CfgOpt NAME[] = {...}` / `BcmSpcOpt` option list: name -> [[text, val, val2], ...]."""
    options = {}
    for name in re.findall(r"static const CfgOpt\s+(\w+)\s*\[\]", header):
        options[name] = [[_c_string(r[0][1:-1]), _num(r[1]), _num(r[2])] for r in _c_tree(_c_block(header, name))]
    return options


def _cfg_string(token: str, header: str) -> str:
    """A string literal, or a `#define NAME "..."` used in its place."""
    if token.startswith('"'):
        return _c_string(token[1:-1])
    match = re.search(r"#define\s+" + re.escape(token) + r"\s+" + _STR, header)
    if not match:
        raise SystemExit(f"gen_tables: string {token} not found")
    return _c_string(match.group(1))


def _cfg_functions(header: str, name: str) -> list[dict]:
    """CfgFn rows -> dicts; `nopt` may be a number or NOPT(array) (= the whole option list)."""
    options = _cfg_options(header)
    fns = []
    for row in _c_tree(_c_block(header, name)):
        key, title, desc, did, pos, mask, rmask, did2, pos2, mask2, opts, nopt, warn = row
        opt_list = options[opts]
        count = len(opt_list) if "(" in nopt else int(nopt)
        if not 0 < count <= len(opt_list):
            raise SystemExit(f"gen_tables: {name} {key}: bad option count {nopt}")
        fns.append({"key": _c_string(key[1:-1]), "name": _c_string(title[1:-1]), "desc": _c_string(desc[1:-1]),
                    "did": _num(did), "pos": _num(pos), "mask": _num(mask), "rmask": _num(rmask),
                    "did2": _num(did2), "pos2": _num(pos2), "mask2": _num(mask2),
                    "options": opt_list[:count], "warn": _cfg_string(warn, header)})
    return fns


def _cfg_profiles(header: str, name: str) -> list[dict]:
    rows = re.findall(r'\{\s*' + _STR + r'\s*,\s*(\w+)\s*,', _c_block(header, name))
    return [{"name": _c_string(title), "functions": _cfg_functions(header, fns)} for title, fns in rows]


def parse_config_options(src_dir: Path) -> dict:
    """bcm/spdo/rad *_special_data.h -> configuration options per module."""
    def read(path: str) -> tuple[str, str]:
        raw = (src_dir / "modules" / path).read_text(encoding="utf-8")
        return raw, _strip_comments(raw)

    _, bcm = read("bcm/bcm_special_data.h")
    bcm_fns = []
    for row in _c_tree(_c_block(bcm, "BCM_SPC_FNS")):
        key, title, desc, did, mask, rmask, nopt, opts, warn = row
        bcm_fns.append({"key": _c_string(key[1:-1]), "name": _c_string(title[1:-1]), "desc": _c_string(desc[1:-1]),
                        "did": _num(did), "pos": 0, "mask": _num(mask), "rmask": _num(rmask),
                        "did2": 0, "pos2": 0, "mask2": 0,
                        "options": [[_c_string(o[0][1:-1]), _num(o[1]), 0] for o in opts][:int(nopt)],
                        "warn": _cfg_string(warn, bcm)})
    if len(bcm_fns) != _c_int_define(bcm, "BCM_SPC_FN_COUNT"):
        raise SystemExit("gen_tables: BCM_SPC_FN_COUNT does not match BCM_SPC_FNS")
    _, spdo = read("spdo/spdo_special_data.h")
    _, rad = read("rad/rad_special_data.h")
    rad_rules = [[_c_string(p), int(i)] for p, i in re.findall(r"\{\s*" + _STR + r"\s*,\s*(-?\d+)\s*\}",
                                                                 _c_block(rad, "RAD_SPC_RULES"))]
    return {"_source": "src/modules/bcm/bcm_special_data.h, spdo/spdo_special_data.h, rad/rad_special_data.h",
            "_format": {"functions": "pos = byte index in the DID's data block; mask = bits written; rmask = bits "
                                     "compared to recognise an option; did2/pos2/mask2 = a linked second field "
                                     "(written with the option's third value); options = [text, value, value2]; "
                                     "warn = needs confirmation",
                        "rules": "[identification prefix, profile index] - longest prefix wins"},
            "BCM": {"profiles": [{"name": "BCM", "functions": bcm_fns}], "rules": [], "default_profile": 0},
            "SPEEDO": {"profiles": _cfg_profiles(spdo, "SPDO_SPC_PROFILES"), "rules": [], "default_profile": 0},
            "RADIO": {"profiles": _cfg_profiles(rad, "RAD_SPC_PROFILES"), "rules": rad_rules,
                      "default_profile": _c_int_define(rad, "RAD_SPC_DEFAULT_PROFILE")}}


def _compact(value, indent: int = 0) -> str:
    """JSON with lists of plain values kept on one line (readable tables, small diffs)."""
    pad = " " * (indent + 1)
    if isinstance(value, dict):
        items = [f"{pad}{json.dumps(k)}: {_compact(v, indent + 1)}" for k, v in value.items()]
        return "{\n" + ",\n".join(items) + "\n" + " " * indent + "}" if items else "{}"
    if isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value):
        return "[\n" + ",\n".join(pad + _compact(v, indent + 1) for v in value) + "\n" + " " * indent + "]"
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))


def parse_seedkey_table(text: str, name: str) -> bytes:
    """`const uint16_t NAME[] PROGMEM = {0x...};` -> big-endian words, checked against NAME_LEN."""
    words = [int(w, 16) for w in re.findall(r"0x([0-9A-Fa-f]{4})", _c_block(_strip_comments(text), name))]
    size = re.search(r"\b" + name + r"\s*\[\s*(\d+)\s*\]", text)
    expected = int(size.group(1)) if size else _c_int_define(text, name + "_LEN")
    if len(words) != expected:
        raise ValueError(f"{name}: {len(words)} words, header says {expected}")
    return b"".join(w.to_bytes(2, "big") for w in words)


def web_assets(web_src: Path, config_text: str) -> dict[str, bytes]:
    """The firmware web UI as build_web_ui.py assembles it: web_src/js/*.js joined in name order into main.js, and
    @@FW_VERSION@@ / @@FW_BUILD@@ replaced from config.h. Comments are kept (the laptop has no flash to save)."""
    version = re.search(r'^\s*#define\s+FIRMWARE_VERSION_STR\s+"([^"]*)"', config_text, re.M).group(1)
    build = re.search(r'^\s*#define\s+FIRMWARE_BUILD_NUM_STR\s+"([^"]*)"', config_text, re.M).group(1)

    def fill(text: str) -> bytes:
        return text.replace("@@FW_VERSION@@", version).replace("@@FW_BUILD@@", build).encode("utf-8")

    js = "".join(part.read_text(encoding="utf-8") for part in sorted((web_src / "js").glob("*.js")))
    return {"web/index.html": fill((web_src / "index.html").read_text(encoding="utf-8")),
            "web/style.css": fill((web_src / "style.css").read_text(encoding="utf-8")),
            "web/main.js": fill(js)}


def render(data: dict) -> str:
    if data.get("_compact"):
        return _compact({k: v for k, v in data.items() if k != "_compact"}) + "\n"
    if "table" in data:   # VIN table: one compact row per line keeps the file readable and diffs small
        head = {k: v for k, v in data.items() if k != "table"}
        rows = ",\n".join("  " + json.dumps(row, separators=(",", ":")) for row in data["table"])
        return json.dumps(head, indent=1, ensure_ascii=False)[:-2] + ',\n "table": [\n' + rows + "\n ]\n}\n"
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if the generated files are out of date")
    args = parser.parse_args()

    outputs = {
        "modules.json": parse_config(CONFIG_H.read_text(encoding="utf-8")),
        "dtc_db.json": parse_dtc_db(DTC_DB_H.read_text(encoding="utf-8")),
        "ecu_info.json": parse_ecu_info(ECU_INFO_H.read_text(encoding="utf-8")),
        "vin.json": parse_vin_data(VIN_DATA_H.read_text(encoding="utf-8")),
        "outputs.json": {"_compact": True, **parse_outputs(REPO / "src")},
        "procedures.json": {"_compact": True, **parse_procedures(REPO / "src")},
        "special.json": {"_compact": True, **parse_ecm_special(REPO / "src")},
        "config.json": {"_compact": True, **parse_config_options(REPO / "src")},
        "live_data.json": {"_compact": True, **parse_live_data(CONFIG_H.read_text(encoding="utf-8"),
                                                                LIVE_JS.read_text(encoding="utf-8"))},
    }
    algo = REPO / "src" / "modules" / "ecm"
    outputs["ecm_seedkey_t1.bin"] = parse_seedkey_table(
        (algo / "ecm_algo_data_t1.h").read_text(encoding="utf-8"), "ECM_SEEDKEY_TABLE1")
    outputs["ecm_seedkey_t2.bin"] = parse_seedkey_table(
        (algo / "ecm_algo_data.h").read_text(encoding="utf-8"), "ECM_SEEDKEY_TABLE")
    outputs["bcm_seedkey.bin"] = parse_seedkey_table(
        (REPO / "src" / "modules" / "bcm" / "bcm_algo_data.h").read_text(encoding="utf-8"), "BCM_SEEDKEY_TABLE")
    outputs.update(web_assets(WEB_SRC, CONFIG_H.read_text(encoding="utf-8")))
    stale = []
    for filename, data in outputs.items():
        path = OUT_DIR / filename
        content = data if isinstance(data, bytes) else render(data).encode("utf-8")
        current = path.read_bytes() if path.exists() else None
        if current == content:
            continue
        if args.check:
            stale.append(filename)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            print(f"gen_tables: wrote {path.relative_to(REPO)}")
    if stale:
        print("gen_tables: out of date (run python/tools/gen_tables.py): " + ", ".join(stale), file=sys.stderr)
        return 1
    if args.check:
        print("gen_tables: generated data is up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
