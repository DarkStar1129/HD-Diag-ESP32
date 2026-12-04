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
OUT_DIR = REPO / "python" / "hd_diag" / "data"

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


def render(data: dict) -> str:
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
    }
    stale = []
    for filename, data in outputs.items():
        path = OUT_DIR / filename
        content = render(data)
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current == content:
            continue
        if args.check:
            stale.append(filename)
        else:
            path.write_text(content, encoding="utf-8")
            print(f"gen_tables: wrote {path.relative_to(REPO)}")
    if stale:
        print("gen_tables: out of date (run python/tools/gen_tables.py): " + ", ".join(stale), file=sys.stderr)
        return 1
    if args.check:
        print("gen_tables: generated data is up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
