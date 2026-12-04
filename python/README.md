# HD-Diag-ESP32 for a laptop (Python) - work in progress

A laptop version of the ESP32 diagnostic tool: Harley-Davidson UDS-over-CAN diagnostics from Python, through a
USB adapter and an OBD2-to-Harley 6-pin cable. It reuses this repository's knowledge - module IDs, the DTC
database, ECU-information items and, later, live-data layouts, output tests, special functions and the safety
rules - so the two tools stay in step.

> **Status: Phase 1 (read-only diagnostics) + desktop GUI.** The `hd-diag` command and the `hd-diag-gui` app can
> scan for modules, read ECU identification and the VIN, and read / clear trouble codes - tested against simulated
> modules only. **Nothing
> here has been used on a real adapter or motorcycle yet.**

## Install

Python 3.10 or newer. From the repository folder:

```bash
pip install -e "python[dev]"          # add ,canable  ->  "python[dev,canable]"  for a CANable with candleLight firmware
```

## Try it without hardware

`--adapter sim` (the default) runs a simulated bike - ECM, ABS, BCM, speedometer and security module with made-up
data - inside the program:

```bash
hd-diag scan --dtc               # which modules answer, and their trouble codes
hd-diag info ECM                 # identification: part numbers, versions, configuration
hd-diag vin                      # VIN, decoded (model, year, engine)
hd-diag dtc read                 # trouble codes from every module (or: dtc read ABS)
hd-diag dtc clear ECM            # asks before clearing
hd-diag dtc lookup P0107         # offline description, no adapter needed
hd-diag selftest                 # quick end-to-end check
cd python && python -m pytest    # the test suite
```

Add `--json` before the command for machine-readable output.

## Desktop app (GUI)

A dark, orange-and-black window for the same features. Install the GUI extra and start it:

```bash
pip install -e "python[gui]"     # adds PySide6 (Qt)
hd-diag-gui                      # or: python -m hd_diag.gui
```

Pick **Simulated bike** on the Connection page to try it without hardware.

| | |
|---|---|
| ![Modules](docs/screenshots/03-modules-scan.png) Module scan with trouble-code counts; double-click a module for its ECU information | ![ECU Info](docs/screenshots/04-ecu-info.png) ECU information and the decoded VIN |
| ![Trouble codes](docs/screenshots/05-trouble-codes.png) Read / clear trouble codes (clearing asks first), offline lookup | ![Connection](docs/screenshots/02-connection-connected.png) Adapter choice and connection |

Working now: **Connection, Modules, ECU Info, Trouble Codes, Settings**. **Live Data, Output Tests, Special Functions
and Security & Key Fobs** are placeholders marked *soon* that show the planned layout - their features arrive in
Phases 2, 4 and 5. Every bike operation runs in the background (the window never freezes), one at a time, and is
listed in the Activity log. Screenshots come from `tools/gui_screenshots.py`, which drives the app against the
simulated bike.

## Using it on a bike

Bike on a stand, ignition **on**, engine off. Connect laptop -> adapter -> OBD2-to-Harley cable -> the bike's 6-pin
diagnostic connector. Phase 1 only *reads* (and clears trouble codes when asked); it never moves anything on the bike.

**CANable PRO V2.0** - check which firmware it shipped with:

| Firmware | Shows up as | Use |
|---|---|---|
| candleLight | a USB device (no COM port) | `hd-diag --adapter canable scan` - needs `pip install -e "python[canable]"` and libusb (Linux/macOS: usually present; Windows: the libusb-1.0 DLL, and the WinUSB driver if Windows does not install one automatically) |
| slcan | a serial port (COM5, /dev/ttyACM0) | `hd-diag --adapter slcan --port COM5 scan` |
| candleLight on Linux, via the kernel driver | `can0` | `sudo ip link set can0 up type can bitrate 500000`, then `hd-diag --adapter socketcan scan` (no libusb needed) |

These bikes use classic CAN at 500 kbps, so no CAN FD adapter is needed. Cheap ELM327 clones are not supported
(unreliable, and they cannot send requests longer than 7 bytes).

Wiring for a USB-CAN adapter: CAN-H to OBD2 pin 6, CAN-L to pin 14, GND to pin 5. The adapter is powered from
USB - do not connect 12 V. Leave the adapter's 120-ohm termination **off** (the bike's bus is already terminated).

**OBDLink EX** - `hd-diag --adapter obdlink --port COM4 adapter` first: it shows the adapter's ID and the bike's
battery voltage. Then use `scan`, `info`, `vin`, `dtc` with the same `--adapter obdlink --port ...`.
The OBDLink support is written from the ELM327/STN documentation and tested against an emulated adapter. Please add
`--serial-log obdlink.log` on the first real runs and keep the log - it records the whole adapter conversation and
shows quickly if a step needs adjusting (marked VERIFY in `hd_diag/transport/stn.py`: Flow Control settings for the
SCM's 7D0/7D8 IDs, and how the adapter reports "response pending").

## Layout

| Path | What it is |
|---|---|
| `tools/gen_tables.py` | Generates `hd_diag/data/*.json` from the firmware headers (`src/core/config.h`, `src/diagnostics/hd_dtc_db.h`, `src/diagnostics/ecu_info_data.h`, `src/diagnostics/vin_data.h`). The firmware headers are the single source of truth; CI fails if the JSON is stale. **Run it after changing those headers.** |
| `hd_diag/tables.py` | Loads the generated data: modules, service and DID IDs, DTC descriptions, ECU-info items. |
| `hd_diag/transport/` | The adapter interface (`Transport`); `PyCanTransport` (any python-can interface + ISO-TP via can-isotp, framed like the firmware: 8-byte frames padded with 0x00, Flow Control `30 00 00`); `StnTransport` (OBDLink EX and other STN/ELM327 adapters: text commands over USB serial, ISO-TP reassembled here). |
| `hd_diag/uds.py` | Small UDS client: sessions, tester present, response-pending (NRC 0x78) waits, read DID, read/clear DTCs, readable negative-response errors. |
| `hd_diag/dtc.py` | DTC decoding with the same text as the firmware (`P0107-00`, status, description). |
| `hd_diag/ecu_info.py`, `vin.py`, `text.py` | ECU identification (item set chosen by part / calibration number, exactly like the firmware), VIN reading and decoding. Ports of `ecu_info.cpp`, `vin_decode.cpp` and `cleanAsciiString`. |
| `hd_diag/scan.py` | Which modules answer (each module asked directly, so it works on every adapter). |
| `hd_diag/cli.py` | The `hd-diag` command. |
| `hd_diag/connection.py` | Opening an adapter - shared by the command line and the GUI. |
| `hd_diag/gui/` | The desktop app (PySide6): `main_window.py` (top bar, sidebar, activity log, background tasks), `pages.py`, `theme.py` (dark theme, orange accent). |
| `hd_diag/sim/` | Simulated modules (ECM, ABS, BCM, speedometer, security module) on a CAN bus - virtual now; on a real bus later via the CANable, e.g. to act as a bike for the ESP32 firmware - plus an emulated OBDLink/STN adapter. Simulated data is synthetic. |
| `tests/` | Tables vs. firmware; **parity tests that compile the firmware's own C++** (VIN decoder, ECU-info decoding, ASCII cleaning) and compare thousands of inputs with the Python ports; DTC decoding; client <-> simulated bike over a virtual CAN bus and over the emulated OBDLink; the raw frame format; the CLI. |

## Plan

| Phase | Delivers | Tested with |
|---|---|---|
| **0. Foundation** - done | Package layout, table generator, transport interface + python-can/ISO-TP transport, UDS client, simulated ECM, tests and CI | Virtual CAN bus, CI |
| **1. Read-only diagnostics** - done (simulator) | CLI: adapter check, scan modules, VIN / ECU information, read and clear DTCs, DTC lookup. CANable and OBDLink EX transports. Simulated ECM, ABS, BCM, speedometer, security module | Simulator + emulated OBDLink; a real bike still to come |
| **2. Live data** | ECM / ABS / BCM / generic live-data decoding, live CLI view, CSV logging, km/h or mph | Simulator |
| **GUI** - done (simulator) | Desktop app with the Phase 1 features; placeholders for live data, outputs, special functions and security | Simulator, headless GUI tests |
| **3. Web UI** | Optional: serve the existing ESP32 web UI from the laptop (same `/api/...` endpoints), e.g. for a phone or tablet | Simulator in a browser |
| **4. Outputs and special functions** | Output tests and special functions with every firmware safety rule: fresh speed check before any output, "speed unknown" confirmation, operator heartbeat (4 s), 60 s output limit, and cleanup on exit / Ctrl+C / crash (control returned to the modules, default session) | Simulator incl. fault cases |
| **5. Security and procedures** | Guided ABS bleed; BCM PIN read; **key fob programming** - e.g. adding a spare fob or replacing a lost one on a used bike. Before any PIN or fob function the app shows a disclaimer that must be accepted: *"Only use this on a motorcycle you legally own or have the owner's direct consent to work on. By clicking Accept you take full legal responsibility for its use."* | Simulator; a real bike before relying on it |
| **6. Live bike data** | Raw broadcast-frame viewer and logger, RealDash bridge (see `docs/research/live-bike-data.md`) | CANable on a bike |
| **7. J1850 (older bikes)** | Via an STN adapter if it supports J1850 VPW (see `docs/research/j1850-older-bikes.md`) | Older bike |
| **Bench rig** | The simulator on a real CAN bus through the CANable, wired to an ESP32 board - tests the ESP32 firmware without a bike | CANable + ESP32 + transceiver |

## Licence

GPL-3.0-or-later, like the rest of the repository - this app is derived from the ESP32-HD firmware by Henzulea
Daniel. Uses [python-can](https://github.com/hardbyte/python-can) (LGPL-3.0) and
[can-isotp](https://github.com/pylessard/python-can-isotp) (MIT).
