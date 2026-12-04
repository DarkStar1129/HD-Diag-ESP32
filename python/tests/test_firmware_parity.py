# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The Python ports must give exactly the firmware's output. These tests compile the firmware's own C++ code
(VIN decoder, cleanAsciiString, ECU-info decode) for this computer and compare thousands of inputs.
Skipped if no C++ compiler is installed; CI always has one."""
from __future__ import annotations

import json
import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from hd_diag.ecu_info import decode_item
from hd_diag.text import clean_ascii
from hd_diag.vin import decode_vin

REPO = Path(__file__).resolve().parents[2]
DIAG = REPO / "src" / "diagnostics"
CXX = shutil.which("g++") or shutil.which("clang++")
pytestmark = pytest.mark.skipif(CXX is None, reason="no C++ compiler")


def _extract_function(source: str, signature: str) -> str:
    """Return the full text of the C++ function that starts with `signature`."""
    start = source.index(signature)
    depth, j = 0, source.index("{", start)
    while True:
        depth += {"{": 1, "}": -1}.get(source[j], 0)
        if depth == 0:
            return source[start:j + 1]
        j += 1


def _build(tmp_path: Path, name: str, code: str, *sources: Path) -> Path:
    src = tmp_path / f"{name}.cpp"
    src.write_text(code)
    exe = tmp_path / name
    subprocess.run([CXX, "-O1", "-std=c++17", f"-I{DIAG}", "-o", str(exe), str(src), *map(str, sources)],
                   check=True, capture_output=True)
    return exe


def _run(exe: Path, lines: list[str]) -> list[str]:
    out = subprocess.run([str(exe)], input="\n".join(lines) + "\n", capture_output=True, text=True, check=True)
    return out.stdout.split("\n")[: len(lines)]


def test_vin_decoder_matches_firmware(tmp_path):
    exe = _build(tmp_path, "vin", r'''
#include "vin_decode.h"
#include <stdio.h>
#include <string.h>
int main(){ char l[64]; while (fgets(l,sizeof l,stdin)) { l[strcspn(l,"\r\n")]=0; VinInfo v;
  if(!vinDecode(l,v)) printf("-\n"); else printf("%s|%s|%s|%s|%s|%d|%s\n",v.manufacturer,v.model,v.engine,v.type,v.range,v.year,v.country);} }
''', DIAG / "vin_decode.cpp")
    rng = random.Random(7)
    table = json.loads((REPO / "python/hd_diag/data/vin.json").read_text())["table"]
    alnum = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"
    vins = []
    for pattern, *_ in rng.sample(table, 1500):
        chars = [rng.choice(alnum) for _ in range(17)]
        for pos, ch in zip((0, 1, 2, 4, 5, 6, 9), pattern):
            if ch != "#":
                chars[pos] = ch
        vins.append("".join(chars))
    vins += ["".join(rng.choice(alnum) for _ in range(17)) for _ in range(200)] + ["1hd1kel10fb600000"]
    for vin, expected in zip(vins, _run(exe, vins)):
        v = decode_vin(vin)
        got = "-" if v is None else f"{v.manufacturer}|{v.model}|{v.engine}|{v.type}|{v.range}|{v.year}|{v.country}"
        assert got == expected, vin


def test_clean_ascii_matches_firmware(tmp_path):
    body = _extract_function((REPO / "src/core/uds_handler.cpp").read_text(), "void UdsHandler::cleanAsciiString(")
    body = body.replace("void UdsHandler::cleanAsciiString(", "static void cleanAsciiString(", 1)
    exe = _build(tmp_path, "clean", "#include <stdio.h>\n#include <stdint.h>\n#include <string.h>\n" + body + r'''
int main(){ char l[1024]; while(fgets(l,sizeof l,stdin)){ l[strcspn(l,"\r\n")]=0; uint8_t b[512]; size_t n=0;
  for(size_t k=0; l[k] && l[k+1]; k+=2){ unsigned v; sscanf(l+k,"%2x",&v); b[n++]=(uint8_t)v; }
  char out[600]; cleanAsciiString(b,n,out,sizeof out); printf("%s\n",out);} }
''')
    rng = random.Random(3)
    pool = [0x00, 0xFF, 0x2E, 0x20, 0x41, 0x7E, 0x7F, 0x0A, 0x31, 0x2D]
    cases = [bytes(rng.choice(pool) if rng.random() < 0.5 else rng.randint(0, 255) for _ in range(rng.randint(1, 40)))
             for _ in range(3000)] + [b"41000706\x00\x00", b"\xff\xffHD9-A14\x00", b"..", b"\x01\x2a", b"A"]
    for case, expected in zip(cases, _run(exe, [c.hex() for c in cases])):
        assert clean_ascii(case) == expected, case.hex()


def test_ecu_info_decode_matches_firmware(tmp_path):
    body = _extract_function((DIAG / "ecu_info.cpp").read_text(), "static void decode(const InfoItem &item")
    exe = _build(tmp_path, "info", '#include <stdio.h>\n#include <stdint.h>\n#include <string.h>\n#include "ecu_info_data.h"\n'
                 + body + r'''
int main(){ int m,s,k; char h[512]; while(scanf("%d %d %d %511s",&m,&s,&k,h)==4){ uint8_t b[256]; size_t n=0;
  if(strcmp(h,"-")) for(size_t q=0;h[q]&&h[q+1];q+=2){unsigned v;sscanf(h+q,"%2x",&v);b[n++]=v;}
  char out[200]; decode(INFO_MODULES[m].sets[s].items[k],b,(uint8_t)n,out,sizeof out); printf("%s\n",out);} }
''')
    info = json.loads((REPO / "python/hd_diag/data/ecu_info.json").read_text())
    rng = random.Random(11)
    cases = []
    for mi, module in enumerate(info["modules"]):
        for si, item_set in enumerate(module["sets"]):
            for ki, item in enumerate(item_set["items"]):
                for length in range(0, 12):
                    data = bytes(rng.choice([rng.randint(0, 255), 0x20, 0x41, 0x00, 0xFF]) for _ in range(length))
                    cases.append((item, f"{mi} {si} {ki} {data.hex() or '-'}", data))
    for (item, _line, data), expected in zip(cases, _run(exe, [c[1] for c in cases])):
        assert decode_item(item, data) == expected, (item["label"], data.hex())
