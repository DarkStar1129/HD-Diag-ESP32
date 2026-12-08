# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""ECM special functions (ported from src/modules/ecm/ecm_special.cpp): speedometer calibration, TPS reset,
air-fuel value (AFV) reset and clear adaptations.

    with EcmSpecial(client) as ecm:
        ecm.identify()                         # calibration ID (F193, then F1ED) -> function set
        value = ecm.read_speedo_cal()
        ecm.write_speedo_cal(suggest_speedo_cal(value, speedometer=105, gps=100))
        ecm.afv_reset()                        # timed: call tick() until busy is False

Which functions a calibration has comes from special.json (generated from ecm_special_data.h by
tools/gen_tables.py). Idle speed (engine running) and configuration bits (F1E8, backed up before the first change,
verified, restorable) are here too. Pairing comes with the anti-theft functions.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
import json
from functools import lru_cache
from importlib import resources

from . import live
from .ecu_session import EcuSession, Refused
from .text import clean_ascii
from .uds import NegativeResponse, UdsError

ENGINE_RUNNING = 150           # ECMS_ENGINE_RUNNING (rpm)
CAL_DIDS = (0xF193, 0xF1ED)    # HD_DID_CALIBRATION_F193, HD_DID_CALIBRATION_ID
SPEEDO_DID = 0x0100
IDLE_DID = 0x0101
CFG_DID = 0xF1E8               # configuration block
CFG_MAX = 56                   # ECMS_CFG_MAX: largest block that can be written back
TPS_RESET = "2F05080301"
CLEAR_ADAPTATIONS = "14FFFFFF"


class SpecialRefused(Refused):
    """A special function did not run (the message says why)."""


@dataclass(frozen=True)
class SpecialKind:
    key: str
    name: str
    desc: str
    note: str
    type: str                  # idle / cfgbit / reset / pair / speedo / unsupported
    pos: int
    mask: int
    vmin: int
    vmax: int
    step: int
    cmd: str
    delay_ms: int


@dataclass(frozen=True)
class SpecialProfile:
    index: int
    name: str
    kinds: tuple[SpecialKind, ...]

    def first(self, type_: str) -> SpecialKind | None:
        return next((k for k in self.kinds if k.type == type_), None)


@lru_cache(maxsize=None)
def _ecm() -> dict:
    return json.loads(resources.files("hd_diag.data").joinpath("special.json").read_text())["ecm"]


@lru_cache(maxsize=None)
def profiles() -> tuple[SpecialProfile, ...]:
    data = _ecm()
    kinds = {k["key"]: SpecialKind(**k) for k in data["kinds"]}
    return tuple(SpecialProfile(i, p["name"], tuple(kinds[k] for k in p["kinds"]))
                 for i, p in enumerate(data["profiles"]))


def ecm_profile_index(ident: str | None) -> int:
    """classifyProfileFromCalibration(): the longest matching calibration prefix wins; no match -> default."""
    data = _ecm()
    best, choice = 0, data["default_profile"]
    for prefix, index in data["rules"]:
        if len(prefix) > best and (ident or "").startswith(prefix):
            best, choice = len(prefix), index
    return choice


def idle_from_byte(b: int) -> int:
    """idleFromByte(): rpm from DID 0x0101."""
    return b * 8 + 1000 if b < 0x83 else (b - 0x83) * 8


def snap_idle(value: int, kind: SpecialKind) -> int:
    """To the database's step (8 rpm), as the firmware rounds it."""
    value = kind.vmin + (value - kind.vmin + kind.step // 2) // kind.step * kind.step
    return min(value, kind.vmax)


@dataclass(frozen=True)
class CfgBitState:
    enabled: bool
    changed: bool                  # differs from the backup taken before the first change
    block: bytes


def suggest_speedo_cal(current: int, speedometer: float, gps: float) -> int:
    """The web UI's estimate: current x GPS / speedometer (the database has no formula)."""
    if current <= 0 or speedometer <= 0 or gps <= 0:
        raise ValueError("current value, speedometer and GPS speed must all be above zero")
    return round(current * gps / speedometer)


class EcmSpecial(EcuSession):
    refused = SpecialRefused

    def __init__(self, client, *, clock: Callable[[], float] = time.monotonic):
        super().__init__(client, "ECM", clock)
        self.ident: str | None = None
        self.profile: SpecialProfile = profiles()[_ecm()["default_profile"]]
        self.manual_profile = False
        self.rpm: float | None = None
        self.busy_name = ""
        self.busy_until: float | None = None
        self._layout: live.Layout | None = None
        self.cfg_backup: bytes | None = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- identification ---------------------------------------------------------------------------------------
    def identify(self) -> SpecialProfile:
        self.ident = None
        for did in CAL_DIDS:
            try:
                text = clean_ascii(self.client.read_did(self.module, did))
            except UdsError:
                continue
            if text:
                self.ident = text
                break
        if not self.manual_profile:
            self.profile = profiles()[ecm_profile_index(self.ident)]
        self._say(f"Special functions ready (profile {self.profile.name})")
        return self.profile

    def set_profile(self, index: int | None) -> SpecialProfile:
        self.manual_profile = index is not None
        self.profile = profiles()[ecm_profile_index(self.ident) if index is None else index]
        return self.profile

    def cfg_kinds(self) -> list[SpecialKind]:
        """The configuration bits this calibration offers (each once)."""
        seen, kinds = set(), []
        for k in self.profile.kinds:
            if k.type == "cfgbit" and k.key not in seen:
                seen.add(k.key)
                kinds.append(k)
        return kinds

    def cfg_kind(self, key: str) -> SpecialKind:
        kind = next((k for k in self.cfg_kinds() if k.key == key), None)
        if kind is None:
            raise self._refuse(f"Not available for this calibration (profile {self.profile.name})")
        return kind

    def kind(self, type_: str) -> SpecialKind:
        kind = self.profile.first(type_)
        if kind is None:
            raise self._refuse(f"Not available for this calibration (profile {self.profile.name})")
        return kind

    def read_rpm(self) -> float | None:
        try:
            if self._layout is None:
                self._layout = live.identify_layout(self.client, self.module)
            frame = live.decode(self._layout, self.client.read_did(self.module, live.LIVE_DID))
        except UdsError:
            return None
        value = frame.get("engine_speed") if frame else None
        self.rpm = value.value if value is not None else None
        return self.rpm

    @property
    def engine_running(self) -> bool:
        return self.rpm is not None and self.rpm >= ENGINE_RUNNING

    @property
    def busy(self) -> bool:
        return self.busy_until is not None

    def _not_busy(self) -> None:
        if self.busy:
            raise self._refuse(f"{self.busy_name} is still in progress")

    def _finish(self, text: str) -> str:
        self._end_session()
        return self._say(text)

    def _run(self, request: bytes, what: str, secured: bool = True) -> bytes:
        """Open the session (and unlock), send; any failure closes the session and raises."""
        try:
            if secured:
                self._open_secured()
            else:
                self._ensure_session()
            return self._request(request, what)
        except Refused:
            self._end_session()
            raise

    # ---- speedometer calibration ------------------------------------------------------------------------------
    def read_speedo_cal(self) -> int:
        self.kind("speedo")
        try:
            data = self.client.read_did(self.module, SPEEDO_DID)
        except UdsError:
            raise self._refuse("Reading speedometer calibration failed") from None
        if len(data) < 2:
            raise self._refuse("Reading speedometer calibration failed")
        value = data[0] << 8 | data[1]
        self._say(f"Speedometer calibration value {value}")
        return value

    def write_speedo_cal(self, value: int) -> int | None:
        """Write the calibration value; returns what the ECM reports afterwards (None if the re-read failed)."""
        kind = self.kind("speedo")
        self._not_busy()
        if not kind.vmin <= value <= kind.vmax:
            raise self._refuse(f"Value out of range ({kind.vmin}..{kind.vmax})")
        self._run(bytes((0x2E, SPEEDO_DID >> 8, SPEEDO_DID & 0xFF, value >> 8 & 0xFF, value & 0xFF)),
                  "Speedometer calibration")
        try:
            data = self.client.read_did(self.module, SPEEDO_DID)
            reported = data[0] << 8 | data[1] if len(data) >= 2 else None
        except UdsError:
            reported = None
        self._finish(f"Speedometer calibration set to {value}"
                     + (f" (ECU reports {reported})" if reported is not None else ""))
        return reported

    # ---- idle speed -------------------------------------------------------------------------------------------
    def read_idle(self) -> int:
        self.kind("idle")
        try:
            data = self.client.read_did(self.module, IDLE_DID)
        except UdsError:
            data = b""
        if not data:
            raise self._refuse("Reading idle speed failed")
        value = idle_from_byte(data[0])
        self._say(f"Idle speed {value} rpm")
        return value

    def write_idle(self, value: int) -> int | None:
        """Only with the engine running. Rounded to the 8 rpm step; returns what the ECM reports afterwards."""
        kind = self.kind("idle")
        self._not_busy()
        if self.read_rpm() is None:
            raise self._refuse("No engine data from ECM")
        if not self.engine_running:
            raise self._refuse("Idle speed adjustment can be changed only with engine running")
        if not kind.vmin <= value <= kind.vmax:
            raise self._refuse(f"Idle speed out of range ({kind.vmin}..{kind.vmax} rpm)")
        value = snap_idle(value, kind)
        self._run(bytes((0x2E, IDLE_DID >> 8, IDLE_DID & 0xFF, int((value - 1000) / 8) & 0xFF)), "Idle speed write")
        try:
            data = self.client.read_did(self.module, IDLE_DID)
            reported = idle_from_byte(data[0]) if data else None
        except UdsError:
            reported = None
        self._finish(f"Idle speed set to {value} rpm" + (f" (ECU reports {reported} rpm)" if reported is not None else ""))
        return reported

    # ---- configuration bits (F1E8) ----------------------------------------------------------------------------
    def _read_cfg(self) -> bytes:
        reply = None
        for _ in range(3):
            try:
                reply = self.client.read_did(self.module, CFG_DID)
                break
            except NegativeResponse:
                raise self._refuse("Reading configuration (F1E8) failed - rejected") from None
            except UdsError:
                continue
        if reply is None:
            raise self._refuse("Reading configuration (F1E8) failed - no response after retries")
        if not 0 < len(reply) <= CFG_MAX:
            raise self._refuse(f"Configuration block has an unexpected length ({len(reply) + 3})")
        return bytes(reply)

    def _write_cfg(self, block: bytes) -> None:
        self._request(bytes((0x2E, CFG_DID >> 8, CFG_DID & 0xFF)) + block, "Writing configuration")

    def read_cfgbit(self, key: str) -> CfgBitState:
        kind = self.cfg_kind(key)
        block = self._read_cfg()
        if kind.pos >= len(block):
            raise self._refuse(f"Configuration block is too short ({len(block)} bytes) for this function")
        enabled = block[kind.pos] & kind.mask == kind.mask
        backup = self.cfg_backup
        changed = (backup is not None and kind.pos < len(backup)
                   and (backup[kind.pos] & kind.mask == kind.mask) != enabled)
        self._say(f"{kind.name} is {'enabled' if enabled else 'disabled'}")
        return CfgBitState(enabled, changed, block)

    def write_cfgbit(self, key: str, enable: bool) -> str:
        """Back up the block before the first change, write the whole block, read it back; on a mismatch the
        previous block is written back."""
        kind = self.cfg_kind(key)
        self._not_busy()
        word = "enabled" if enable else "disabled"
        try:
            self._open_secured()
            block = self._read_cfg()
            if kind.pos >= len(block):
                raise self._refuse(f"Configuration block is too short ({len(block)} bytes) for this function")
            if self.cfg_backup is None:
                self.cfg_backup = block
            new = bytearray(block)
            new[kind.pos] = new[kind.pos] | kind.mask if enable else new[kind.pos] & ~kind.mask & 0xFF
            if bytes(new) == block:
                return self._finish(f"{kind.name} is already {word}")
            self._write_cfg(bytes(new))
            try:
                ok = self._read_cfg() == bytes(new)
            except SpecialRefused:
                ok = False
            if not ok:
                try:
                    self._write_cfg(block)
                    back = "previous configuration written back"
                except SpecialRefused:
                    back = "could NOT write the previous configuration back"
                raise self._refuse(f"Verification failed after writing {kind.name} - {back}")
        except Refused:
            self._end_session()
            raise
        return self._finish(f"{kind.name} {word} and verified (cycle ignition to apply)")

    def restore_cfg(self) -> str:
        if self.cfg_backup is None:
            raise self._refuse("No saved configuration - nothing was changed in this session")
        self._not_busy()
        try:
            self._open_secured()
            self._write_cfg(self.cfg_backup)
            try:
                ok = self._read_cfg() == self.cfg_backup
            except SpecialRefused:
                ok = False
        except Refused:
            self._end_session()
            raise
        if not ok:
            self._end_session()
            raise self._refuse("Restore written but verification failed")
        return self._finish("Original configuration restored and verified")

    # ---- resets -----------------------------------------------------------------------------------------------
    def tps_reset(self) -> str:
        """runTpsReset(): offered on every calibration."""
        self._not_busy()
        self._run(bytes.fromhex(TPS_RESET), "TPS reset")
        return self._finish("TPS reset sent - cycle the ignition and let the ECM relearn idle")

    def clear_adaptations(self) -> str:
        """runClearAdaptations(): 14 FF FF FF in the extended session (also clears the ECM's trouble codes)."""
        self._not_busy()
        self._run(bytes.fromhex(CLEAR_ADAPTATIONS), "Clear adaptations", secured=False)
        return self._finish("Adaptations cleared - attempt a normal start once; the engine may start and stall "
                            "while relearning")

    def afv_reset(self) -> str:
        """Air-fuel value reset: the calibration's command, then the session stays open (keep-alive) for the
        function's time before going back to the default session. Call tick() until busy is False."""
        kind = self.kind("reset")
        self._not_busy()
        self._run(bytes.fromhex(kind.cmd), kind.name)
        self.busy_name = kind.name
        self.busy_until = self.clock() + kind.delay_ms / 1000
        return self._say(f"{kind.name} in progress ({kind.delay_ms // 1000} s) - keep ignition on")

    def remaining(self) -> float:
        return max(0.0, self.busy_until - self.clock()) if self.busy_until is not None else 0.0

    def tick(self) -> list[str]:
        """Keep-alive while a session is open; finishes a timed reset."""
        events = []
        if self.busy_until is not None and self.clock() >= self.busy_until:
            self.busy_until = None
            events.append(self._finish(f"{self.busy_name} finished"))
        self._keep_alive()
        return events

    def close(self) -> str:
        """Back to the default session. A timed reset still running is abandoned (the ECM finishes or times out
        by itself)."""
        abandoned = self.busy
        self.busy_until = None
        self._end_session()
        return self._say(f"{self.busy_name} abandoned - session closed" if abandoned else "Session closed")
