# HD-Diag-ESP32 for a laptop (Python) - work in progress

A laptop version of the ESP32 diagnostic tool: Harley-Davidson UDS-over-CAN diagnostics from Python, through a
USB adapter and an OBD2-to-Harley 6-pin cable. It reuses this repository's knowledge - module IDs, the DTC
database, ECU-information items and, later, live-data layouts, output tests, special functions and the safety
rules - so the two tools stay in step.

> **Status: Phase 0 (foundation).** There are no diagnostic commands for a real bike yet - only a self-test
> against a simulated ECM. Nothing here has been used on a motorcycle.

## Try it (no hardware needed)

```bash
pip install -e "python[dev]"
python -m hd_diag selftest        # simulated ECM on a virtual CAN bus, queried end to end
cd python && python -m pytest     # all tests run against simulated modules
```

## Hardware (later phases)

```
Laptop --USB-- adapter --OBD2 (16-pin)-- OBD2-to-Harley cable --6-pin-- bike (2014+ CAN)
```

| Adapter | Status | Notes |
|---|---|---|
| **CANable PRO V2.0** (candleLight or slcan firmware) | Planned, Phase 1 | python-can interface `gs_usb` (candleLight) or `slcan`. Powered from USB; connect only CAN-H, CAN-L and GND (OBD2 pins 6, 14, 5). Full raw-CAN access - also needed for live bike data and the ESP32 bench rig. |
| **OBDLink EX** (STN chip) | Planned, Phase 1 | Over its USB serial port with STN/ELM commands; handles ISO-TP itself, and STN can send long requests (needed for key fobs). J1850 support on the EX is unconfirmed - the app will ask the adapter. |
| Cheap ELM327 clones | Not planned | Unreliable, cannot send requests longer than 7 bytes, usually no J1850. |

Classic CAN at 500 kbps is all these bikes use - no CAN FD adapter needed.

## Layout

| Path | What it is |
|---|---|
| `tools/gen_tables.py` | Generates `hd_diag/data/*.json` from the firmware headers (`src/core/config.h`, `src/diagnostics/hd_dtc_db.h`, `src/diagnostics/ecu_info_data.h`). The firmware headers are the single source of truth; CI fails if the JSON is stale. **Run it after changing those headers.** |
| `hd_diag/tables.py` | Loads the generated data: modules, service and DID IDs, DTC descriptions, ECU-info items. |
| `hd_diag/transport/` | The adapter interface (`Transport`) and `PyCanTransport` (any python-can interface + ISO-TP via can-isotp, framed like the firmware: 8-byte frames padded with 0x00, Flow Control `30 00 00`). |
| `hd_diag/uds.py` | Small UDS client: sessions, tester present, response-pending (NRC 0x78) waits, read DID, read/clear DTCs, readable negative-response errors. |
| `hd_diag/dtc.py` | DTC decoding with the same text as the firmware (`P0107-00`, status, description). |
| `hd_diag/sim/` | Simulated modules (Phase 0: ECM) on a CAN bus - virtual now; on a real bus later via the CANable, e.g. to act as a bike for the ESP32 firmware. Simulated data is synthetic. |
| `tests/` | Tables vs. firmware, DTC decoding, end-to-end client <-> simulator, and the raw frame format. |

## Plan

| Phase | Delivers | Tested with |
|---|---|---|
| **0. Foundation** - done | Package layout, table generator, transport interface + python-can/ISO-TP transport, UDS client, simulated ECM, tests and CI | Virtual CAN bus, CI |
| **1. Read-only diagnostics** | CLI: connect (adapter check), scan modules, VIN / ECU information, read and clear DTCs, DTC lookup. CANable and OBDLink EX transports. More simulated modules (ABS, BCM, ...) | Simulator; then a real bike |
| **2. Live data** | ECM / ABS / BCM / generic live-data decoding, live CLI view, CSV logging, km/h or mph | Simulator |
| **3. Web UI** | Local web server (127.0.0.1 only) serving the existing web UI with the same `/api/...` endpoints and WebSocket | Simulator in a browser |
| **4. Outputs and special functions** | Output tests and special functions with every firmware safety rule: fresh speed check before any output, "speed unknown" confirmation, operator heartbeat (4 s), 60 s output limit, and cleanup on exit / Ctrl+C / crash (control returned to the modules, default session) | Simulator incl. fault cases |
| **5. Security and procedures** | Guided ABS bleed; BCM PIN read; **key fob programming** - e.g. adding a spare fob or replacing a lost one on a used bike. Before any PIN or fob function the app shows a disclaimer that must be accepted: *"Only use this on a motorcycle you legally own or have the owner's direct consent to work on. By clicking Accept you take full legal responsibility for its use."* | Simulator; a real bike before relying on it |
| **6. Live bike data** | Raw broadcast-frame viewer and logger, RealDash bridge (see `docs/research/live-bike-data.md`) | CANable on a bike |
| **7. J1850 (older bikes)** | Via an STN adapter if it supports J1850 VPW (see `docs/research/j1850-older-bikes.md`) | Older bike |
| **Bench rig** | The simulator on a real CAN bus through the CANable, wired to an ESP32 board - tests the ESP32 firmware without a bike | CANable + ESP32 + transceiver |

## Licence

GPL-3.0-or-later, like the rest of the repository - this app is derived from the ESP32-HD firmware by Henzulea
Daniel. Uses [python-can](https://github.com/hardbyte/python-can) (LGPL-3.0) and
[can-isotp](https://github.com/pylessard/python-can-isotp) (MIT).
