# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""ECU identification ("Read ECU Information"). Port of src/diagnostics/ecu_info.cpp and the firmware's
family-ID read (readFamilyIdString in uds_handler.cpp), driven by the same item tables (ecu_info.json)."""
from __future__ import annotations

import struct
from dataclasses import dataclass

from .tables import Module, _load, module as find_module
from .text import clean_ascii
from .uds import NegativeResponse, NoResponse, UdsClient
from .vin import VinInfo, decode_vin

# Which DIDs identify a module's family (to pick its item set): BCM/SCM/LHC/RHC try part number first, the others
# go straight to the calibration ID - exactly as the firmware does.
_PARTS_FIRST_MODULES = {"BCM", "SCM", "LHC", "RHC"}
_PARTS_FIRST = (0xF1EA, 0xF1EE, 0xF1ED, 0xF193)
_CAL_FIRST = (0xF1ED, 0xF193)
VIN_DIDS = (0xF1EF, 0xF190)


@dataclass(frozen=True)
class InfoValue:
    label: str
    value: str        # decoded text, or "N/A"
    got: bool         # True when the module answered and the value decoded
    nrc: int          # negative response code if the module refused the DID, else 0
    did: int


@dataclass(frozen=True)
class EcuInfoResult:
    module: str
    set_name: str            # the firmware's internal name of the item set used
    identification: str      # the string the set was chosen by ("" if the module did not answer)
    items: list[InfoValue]


def _info_module(module: Module) -> dict | None:
    return next((m for m in _load("ecu_info.json")["modules"] if m["request_id"] == module.request_id), None)


def read_identification(client: UdsClient, module: Module) -> str:
    """The module's family ID (part number or calibration ID) - '' if none of the DIDs answered."""
    dids = _PARTS_FIRST if module.name in _PARTS_FIRST_MODULES else _CAL_FIRST
    for did in dids:
        try:
            text = clean_ascii(client.read_did(module, did))
        except (NoResponse, NegativeResponse):
            continue
        if text:
            return text
    return ""


def select_set(info_module: dict, identification: str) -> int:
    """Longest matching part/calibration prefix wins; otherwise the module's default set."""
    selected, best = info_module["default_set"], 0
    if identification:
        for rule in info_module["rules"]:
            prefix = rule["prefix"]
            if len(prefix) > best and identification.startswith(prefix):
                best, selected = len(prefix), rule["set"]
    return selected if selected < len(info_module["sets"]) else 0


def _float32(value: float) -> float:
    """The firmware stores scale/offset as C `float` (32-bit); 0.001 becomes 0.0010000000474974513. Using the same
    value keeps large readings (e.g. the odometer) identical to what the ESP32 shows, down to the last digit."""
    return struct.unpack("<f", struct.pack("<f", value))[0]


def decode_item(item: dict, data: bytes) -> str:
    """Decode one item from its DID's data bytes - same rules and text as the firmware's decode()."""
    pos, length, kind = item["byte_position"], item["byte_length"], item["kind"]
    if kind != "ascii" and pos + length > len(data):
        return "N/A"
    if kind == "ascii":
        end = pos + length if length else len(data)
        text = "".join(chr(b) for b in data[pos:end] if 0x20 <= b <= 0x7E).rstrip(" ")
        return text or "N/A"
    chunk = data[pos:pos + length]
    if kind == "hex":
        return " ".join(f"{b:02X}" for b in chunk)
    if kind == "date":
        return "".join(f"{b:02X}" for b in chunk)
    if kind == "num":
        value = int.from_bytes(chunk, "big") * _float32(item["scale"]) + _float32(item["offset"])
        return f"{value:.1f}" if item["decimals"] else f"{value:.0f}"
    if kind == "mask":
        return item["on"] if (data[pos] & item["mask"]) == item["mask"] else item["off"]
    if kind == "enum":
        enum = _load("ecu_info.json")["enums"][item["enum"]]
        return enum["values"].get(str(data[pos]), enum["default"])
    raise ValueError(f"unknown item kind {kind!r}")


def read_ecu_info(client: UdsClient, module: Module) -> EcuInfoResult:
    """Read every identification item the firmware lists for this module (one read per DID, one retry on no reply)."""
    info_module = _info_module(module)
    if info_module is None:
        raise KeyError(f"no ECU information list for {module.name}")
    identification = read_identification(client, module)
    item_set = info_module["sets"][select_set(info_module, identification)]

    cache: dict[int, tuple[bytes | None, int]] = {}
    values = []
    for item in item_set["items"]:
        did = item["did"]
        if did not in cache:
            data, nrc = None, 0
            for _attempt in range(2):
                try:
                    data = client.read_did(module, did)
                    break
                except NegativeResponse as exc:      # the module answered "no" - don't retry
                    nrc = exc.nrc
                    break
                except NoResponse:
                    continue
            cache[did] = (data, nrc)
        data, nrc = cache[did]
        value = decode_item(item, data) if data is not None else "N/A"
        values.append(InfoValue(label=item["label"], value=value, got=value != "N/A", nrc=nrc, did=did))
    return EcuInfoResult(module=module.name, set_name=item_set["name"], identification=identification, items=values)


def read_vin(client: UdsClient, module: Module) -> str | None:
    """The VIN as the firmware reads it: from this module (F1EF, then F190), then from the ECM. None if unavailable."""
    ecm = find_module("ECM")
    targets = [module] if module.request_id == ecm.request_id else [module, ecm]
    for target in targets:
        for did in VIN_DIDS:
            try:
                data = client.read_did(target, did)
            except (NoResponse, NegativeResponse):
                continue
            vin = "".join(chr(b) for b in data if 0x21 <= b <= 0x7E)
            if len(data) >= 17 and len(vin) == 17:
                return vin
    return None


def read_vehicle(client: UdsClient, module: Module | None = None) -> tuple[str | None, VinInfo | None]:
    """VIN plus its decoded vehicle details (model, engine, year...)."""
    vin = read_vin(client, module or find_module("ECM"))
    return vin, decode_vin(vin) if vin else None
