# HD-Diag-ESP32 for a laptop (Python) - work in progress

A laptop version of the ESP32 diagnostic tool: Harley-Davidson UDS-over-CAN diagnostics from Python, through a
USB adapter and an OBD2-to-Harley 6-pin cable. It reuses this repository's knowledge - module IDs, the DTC
database, ECU-information items, live-data layouts, output tests, special functions, seed/key algorithms and the
safety rules - so the two tools stay in step.

> **Status: Phase 6 (live bike data); phases 0-6, including the Phase 3 web UI, are done on the simulator.** The
> `hd-diag` command, the `hd-diag-gui` app and the browser UI served by `hd-diag web` can scan for modules, read ECU
> identification and the VIN, read / clear trouble codes, show and record live data, run output tests, calibrate
> the speedometer, set idle speed and engine configuration bits, reset TPS / air-fuel values, guide an ABS bleed,
> change BCM, instrument-cluster, radio and hand-control options, run the security functions behind their
> disclaimer, and (command line and app) watch the bike's broadcast frames, listen only - tested against simulated
> modules only. **Nothing here has been used on a real adapter or motorcycle yet.**

## Install

Python 3.10 or newer. From the repository folder:

```bash
pip install -e "python[dev]"          # add ,canable  ->  "python[dev,canable]"  for a CANable with candleLight firmware
```

## Try it without hardware

`--adapter sim` (the default) runs a simulated bike - ECM, ABS, BCM, speedometer, security module, radio and hand
controls with made-up data - inside the program:

```bash
hd-diag scan --dtc               # which modules answer, and their trouble codes
hd-diag info ECM                 # identification: part numbers, versions, configuration
hd-diag vin                      # VIN, decoded (model, year, engine)
hd-diag dtc read                 # trouble codes from every module (or: dtc read ABS)
hd-diag dtc clear ECM            # asks before clearing
hd-diag dtc lookup P0107         # offline description, no adapter needed
hd-diag live ECM ABS             # live data in the terminal (Ctrl+C stops); --csv ride.csv records it,
                                 #   --units imperial shows mph / miles / °F, --keys engine_speed,... picks values
hd-diag outputs BCM              # the output tests a module offers
hd-diag output ECM fan_a --seconds 5     # run one (starts at once; Ctrl+C returns control)
hd-diag special speedo-cal --speedometer 105 --gps 100   # speedometer calibration: current value + suggestion
hd-diag special speedo-cal --write 1752  # write it (read back afterwards)
hd-diag special afv-reset        # also: tps-reset, clear-adaptations
hd-diag special idle --write 1000        # idle speed (engine running)
hd-diag special cfgbit side_stand_switch --enable   # ECM configuration bit (lists them without a name)
hd-diag config bcm               # configuration options with current values (also: speedo, radio, hc)
hd-diag config speedo odometer_unit Km   # change one (read back and verified)
hd-diag config hc right          # cruise switch on the right grip, push-to-talk on the left
hd-diag security pin --accept    # anti-theft PIN (disclaimer accepted up front; also: fob, auto-arm, tpms, pair, vin)
hd-diag security vin abs 1HD1KEL10FB600000   # write a module's VIN (asks for the disclaimer)
hd-diag monitor                  # broadcast frames on the bus - listen only (Ctrl+C stops)
hd-diag monitor --csv bus.csv --realdash   # ...record them and feed the RealDash app (TCP port 35000)
hd-diag monitor --replay bus.csv # play a recording back - no adapter needed
hd-diag realdash-xml hd.xml      # RealDash channel description for the decoded signals
hd-diag procedure abs_bleed_front        # guided ABS bleed, step by step (the simulated bike works the brake)
hd-diag selftest                 # quick end-to-end check
cd python && python -m pytest    # the test suite
```

Add `--json` before the command for machine-readable output. `--sim-mode idle` or `--sim-mode engine_off` parks the
simulated bike (output tests and procedures that need a stationary bike or a stopped engine).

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
| ![Live data](docs/screenshots/06-live-data.png) Live data: main values as tiles, several modules at once | ![Live data values](docs/screenshots/06b-live-data-values.png) Charts of chosen values (double-click a value) and the full list |
| ![Bus monitor](docs/screenshots/06c-bus-monitor.png) Bus Monitor: broadcast frames, listen only - rates, changed bytes, 0x532 masked | ![Decoded signals](docs/screenshots/06d-bus-signals.png) Decoded broadcast signals (`*` = HarleyDroid EVO community map) |
| ![Output tests](docs/screenshots/07-output-tests.png) Output tests: the module's own test set, live state and time limits | ![Special functions](docs/screenshots/08-special-functions.png) Speedometer calibration with a suggested value, TPS / AFV reset |
| ![ABS bleed](docs/screenshots/09-abs-bleed.png) Guided ABS bleed: live brake pressure and the pump-pulse count | ![Engine configuration](docs/screenshots/08b-engine-configuration.png) Idle speed and engine configuration bits (saved, verified, restorable) |
| ![Configuration](docs/screenshots/09b-configuration.png) Configuration options of the BCM, cluster, radio and hand controls | ![Security & Key Fobs](docs/screenshots/10-security.png) Security & Key Fobs: anti-theft PIN, fobs, auto-arm, TPMS, VIN - behind the disclaimer |

Working now: **Connection, Modules, ECU Info, Trouble Codes, Live Data, Bus Monitor, Output Tests, Special
Functions, Configuration, Security & Key Fobs, Settings**. Every bike operation runs in the background (the
window never freezes), one at a time, and is listed in the Activity log. While live data, output tests or a guided
procedure run, other bike operations wait. Screenshots come from `tools/gui_screenshots.py`, which drives the app
against the simulated bike.

## Web UI in a browser (phone or tablet)

`hd-diag web` serves the ESP32's own web UI - the same page, built from `web_src/` - from the laptop, with the
same `/api/...` endpoints and `/ws` WebSocket answered by this package instead of the ESP32. Any browser can then
use the laptop's CAN adapter:

```bash
hd-diag --adapter sim web                       # http://localhost:8080/ - the password is printed at start
hd-diag --adapter canable web --host 0.0.0.0    # reachable from a phone / tablet on the same network
```

| | | |
|---|---|---|
| ![Modules](docs/screenshots/12-web-phone-modules.png) Scan DTC on a phone | ![Live data](docs/screenshots/12b-web-phone-live.png) Live data over the WebSocket | ![Disclaimer](docs/screenshots/12c-web-phone-disclaimer.png) Security functions ask for the disclaimer first |

- **Login** as on the ESP32: a password (a new random one each run, printed in the terminal; `--password` sets
  your own), session tokens, the Origin check, 5 wrong passwords -> 30 s lockout. By default it listens on
  127.0.0.1 only; `--host 0.0.0.0` opens it to the network - use it on a network you trust (plain HTTP, like the
  ESP32). `--http-port` changes the port (default 8080).
- **Same safety rules**: output tests keep every interlock, time limit and the 4 s operator deadman; if the page's
  WebSocket drops, every output goes back to the ECUs at once, as on the ESP32. Ctrl+C in the terminal does the
  same before it stops.
- **Security functions** (anti-theft PIN, key fobs, TPMS sensor IDs, ECM pairing, VIN and identity writes) show
  the disclaimer - *"Only use this on a motorcycle you legally own or have the owner's direct consent to work on.
  By clicking Accept you take full legal responsibility for its use."* - and only work after **Accept**, once per
  login. The ESP32 itself has no such prompt; it is added by `hd-diag web` (`hd_diag/web/laptop.js`).
- ESP32-only settings (Wi-Fi, admin password, pins, firmware update, reboot, safe boot, factory reset) are hidden.
- The page comes from `hd_diag/data/web/`, generated by `tools/gen_tables.py` from `web_src/` (same join order as
  `build_web_ui.py`), so CI fails if the laptop's copy falls behind the firmware's UI.

## Using it on a bike

Bike on a stand, ignition **on**, engine off unless a test says otherwise. Connect laptop -> adapter ->
OBD2-to-Harley cable -> the bike's 6-pin diagnostic connector. Reading (scan, ECU info, codes, live data) changes
nothing. **Output tests, special functions, configuration changes and procedures do act on the bike** - fans, relays, lamps, the throttle,
ABS solenoids and pump, calibration values. They start as soon as their button is pressed; the firmware's safety
rules (below) still apply, but using them sensibly is up to you.

## Output tests

Each module offers the tests its software supports: the test set is chosen from its calibration ID or part number,
exactly as in the firmware (or by hand when the database has no rule for it). The rules ported from the firmware:

* **Engine:** tests marked *engine off* refuse while the engine runs (>= 150 rpm) and stop if it starts; tests marked
  *engine running* refuse while it doesn't. If the engine speed cannot be read, those tests do not start.
* **Battery:** ECM tests refuse below 11.8 V.
* **Wheels:** ABS tests refuse while a wheel turns (ABS speeds, then the ECM's) and stop if one starts turning. If
  neither module reports speed, the test only starts after you confirm the bike is stationary.
* **Time limits:** a pulse returns control after its time; on/off tests stop after 60 s, stepped tests after 120 s.
* **Deadman:** if the window (or the CLI) stops responding for 4 s, every output is returned to the module. Leaving
  the page, disconnecting, closing the app or Ctrl+C does the same; the module's own session timeout covers a crash.
* **Security access:** where a module asks for it (NRC 0x33), the app unlocks with the module's seed/key algorithm
  (ported from the firmware and checked seed-for-seed against it) and retries.

## Special functions and the ABS bleed

* **Speedometer calibration (ECM DID 0x0100):** read, enter what the speedometer showed and the real (GPS) speed, and
  the suggested value is current × GPS ÷ speedometer - the web UI's estimate (the database has no formula). The value
  is written (500..5000) after security access and read back. Check against GPS afterwards.
* **TPS reset / throttle relearn**, **air-fuel value (AFV) reset** (the calibration's own command; about 10 s with the
  ignition on) and **clear adaptations** (14 FF FF FF - also clears the ECM's codes). Which functions a calibration
  has comes from the firmware's special-function database.
* **ABS bleed (front / rear)** and **ABS complete installation** (clears the service-required flag, DID 0151) run
  the firmware's guided procedures step by step. "Apply" / "release" steps wait until the master-cylinder pressure
  confirms it (over 2000 kPa / under 1000 kPa for 2 s), the pump step counts the ABS pump's three pulses and checks
  that you keep pumping, and every actuation is blocked if a wheel turns. Cancel, closing the dialog or disconnecting
  stops the procedure and returns the ABS to its default session. On the simulated bike, *Hold brake* / *Pump brake*
  buttons stand in for your hand.

* **Idle speed (ECM DID 0x0101):** 592..2000 rpm in steps of 8, only with the engine running; read back afterwards.
* **Engine configuration (ECM DID 0xF1E8):** the option bits this calibration has (exhaust actuator, ACR, side stand
  switch, EITMS, fans, cruise...). The whole block is saved before the first change; every change is read back and,
  if it does not match, the previous block is written back. *Restore original* writes the saved block. Cycle the
  ignition to apply.

## Security & Key Fobs

The **Security & Key Fobs** page (and `hd-diag security`) ports the firmware's theft-protection and identity
functions. They act on the bike's security and identity, so the whole page is locked behind a disclaimer that must
be accepted first - *"Only use this on a motorcycle you legally own or have the owner's direct consent to work on.
By clicking Accept you take full legal responsibility for its use."* (the command line asks for `--accept`, or
prompts). Each function opens the extended session, unlocks with the module's seed/key, reads every write back and
writes the old value back on a mismatch, and returns the module to its default session.

* **Anti-theft PIN (BCM DID 0x0141)** - read the 5-digit PIN, or write a new one (each digit 1-9); *Restore* puts
  back the value first read this session. The PIN only ever comes from this secured read - the broadcast "Pin Code"
  frame (0x532) is never decoded or shown.
* **Key fobs** - assign and RF-activate a fob to slot 1 or 2 (a spare, or a replacement on a used bike). The serial
  is written and the activation routine run; hold the fob within antenna range through activation.
* **Auto-arm (BCM DID 0x0138)** - arm the security system automatically a short time after the ignition is off.
* **TPMS sensor IDs** - read the status and the assigned front/rear sensor IDs, or write new IDs after fitting
  replacement sensors (asks first).
* **ECM / security-module pairing** - the password-learn sequence after replacing the ECM or security module
  (clear codes, extended session, security access, settle, default session). Afterwards, try a normal start once.
* **VIN (identity)** - read or write a module's stored 17-character VIN (ABS, cluster, radio or ECM) after a module
  swap, so its identity matches the bike (asks first).

All of the simulator's values here are synthetic (made up, not from any real motorcycle).

## Configuration options

The **Configuration** page (and `hd-diag config`) offers the firmware's configuration options:

* **BCM** - lighting (turn signals, fog lamps, run lighting), fitted equipment (sidecar, ABS, radio, power locks,
  telematics), service mode, keyless ignition... (one byte per option; auto-arm belongs to the anti-theft functions).
* **Instrument cluster** - ABS telltale, odometer unit, TPMS display, parking brake, two wheels / trike.
* **Radio** - speaker set, region, CB, navigation, intercom, Bluetooth, tuners...; the option set (classic Boom!Box
  or GTS) is chosen from the radio's part number, or by hand.
* **Hand controls** - which grip has the cruise switch (push-to-talk moves to the other). Written to both hand
  controls, each with the selector scheme its part number uses.

*Read all* shows each option's current value. *Apply* reads the option's byte, changes only its bits, writes the block
back and reads it again; if the value did not take, the old value is written back. *Restore* puts back the value
first read in this session. Options the firmware marks with a warning (for example *Remote immobilization*, which can
disable the motorcycle) ask before writing. Each operation opens the extended session, unlocks the module if it asks
(BCM, cluster, hand-control and radio keys ported from the firmware), and returns it to its default session.

## Bus Monitor and RealDash

Besides answering diagnostic requests, the bike's modules keep broadcasting their own frames. The **Bus Monitor**
page (and `hd-diag monitor`) listens to them - **listen only: nothing is ever transmitted for it** - while the rest
of the app keeps working (scan, codes and live data still run alongside).

* **Frames** - every ID seen with its rate, count and latest bytes; bytes that changed in the last second are
  orange (`*` in the terminal). Operate a control and watch which byte follows it - this is the tool for decoding
  more signals. The 0x7C0-0x7FF diagnostic range is hidden unless asked for.
* **Decoded signals** - all unconfirmed, see `docs/research/live-bike-data.md`; other models and years may differ:
  * battery, neutral, side stand, throttle, low / high beam, clutch, menu button, from frames seen on one 2017
    Sportster (the Harley-Davidson-CAN-Bus project) - scaling not known yet, so shown raw;
  * road speed (0x521), odometer (0x5C0), engine temperature (0x541) and a tentative engine speed (0x5C1), marked
    `*`, from the community map in [HarleyDroid EVO](https://github.com/QuickosssLabs/HarleyDroidEVO) (GPL-3.0),
    decoded and scaled exactly as it does. Its author calls the map best-effort.
* **Record / replay** - frames to CSV (time, ID, length, bytes), and a recording played back through the same path,
  so the page works without a bike or adapter. **Recordings can contain the VIN and location-linked data** - check a
  log before sharing it.
* **RealDash bridge** - a TCP server the RealDash phone / tablet app connects to over Wi-Fi (CAN connection,
  "RealDash CAN" protocol, port 35000 by default). Each frame goes out as a RealDash "44" frame (`44 33 22 11`, the
  CAN ID as 32-bit little endian, 8 data bytes); what RealDash sends is read and thrown away, never put on the bus.
  *Save RealDash XML* / `hd-diag realdash-xml` writes the channel description for the decoded signals.
* **0x532 ("Pin Code") is masked everywhere** - it is only ever counted: never shown, decoded, recorded, replayed
  (even from a hand-made file) or bridged.

Listening needs a raw-CAN adapter: a CANable (candleLight or slcan), SocketCAN, or the simulated bike, which
broadcasts made-up frames (and made-up 0x532 filler, so the masking can be seen working). The OBDLink EX cannot
listen alongside diagnostics. **Not yet tried on a real motorcycle.** (The ESP32 firmware's own listen mode is still
on hold - see the research note.)

## Live data

Live data is the ESP32 tool's "Read Module Inputs": each module answers DID 0x0200 with a block of raw bytes, and
which byte means what depends on the module's software. As in the firmware, the app first reads the module's
calibration ID (or part number for BCM / SCM / hand controls), picks the matching layout, then decodes every reply:

| Module | Layouts | Values |
|---|---|---|
| ECM | Milwaukee-Eight, Twin Cam electronic throttle (also the default), Twin Cam cable throttle, Sportster/XL | 41: engine speed, vehicle speed, temperatures, throttle / twist grip, MAP, O2, injector time, spark advance, knock retard, gear, switches, cruise inputs |
| ABS | Families A-D | wheel speeds, battery, brake pressures, actuators, brake switches, ABS / sensor-fault states |
| BCM | Families A-E (an unknown calibration ID: chosen by the reply length, as in the firmware) | battery, lamps, turn signals, switches, tip-over |
| SCM, LHC, RHC, EHCU, speedometer | Generic tables | battery, switches, odometer, trip meters, fuel level, telltales |

Values the chosen layout does not have show as N/A. The modules report metric; **Settings > Units** (GUI) or
`--units imperial` (CLI) converts speed, distance and temperature. CSV recordings have one row per reading and one
column per value (on/off states as 1 / 0), ready for a spreadsheet.

The layouts, rules, labels and units are generated from the firmware (`src/core/config.h` sections 5-5D and
`web_src/js/04-live-inputs.js`), and `tests/test_live_parity.py` compiles the firmware's own decoders and checks the
Python ports against them on thousands of random replies. The simulated bike rides a 90-second loop (idle, pull away
through the gears, cruise, brake with the turn signal on) with made-up values, so everything can be tried without a
bike. **Not yet confirmed on a real motorcycle** - a recording from a real bike (`--csv`) would be the first check.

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
| `tools/gen_tables.py` | Generates `hd_diag/data/*.json` / `*.bin` from the firmware headers (`src/core/config.h`, `src/diagnostics/hd_dtc_db.h`, `src/diagnostics/ecu_info_data.h`, `src/diagnostics/vin_data.h`), the web UI's live-data labels (`web_src/js/04-live-inputs.js`), the output-test tables (`src/modules/*/*_outputs_data.h`), the ECM and BCM seed/key tables, the guided procedures (`src/core/proc_tables.h`), the ECM special functions (`src/modules/ecm/ecm_special_data.h`) and the configuration options (`src/modules/{bcm,spdo,rad}/*_special_data.h`) and the web UI (`web_src/` -> `hd_diag/data/web/`). The firmware headers are the single source of truth; CI fails if the JSON is stale. **Run it after changing those headers.** |
| `hd_diag/tables.py` | Loads the generated data: modules, service and DID IDs, DTC descriptions, ECU-info items. |
| `hd_diag/transport/` | The adapter interface (`Transport`); `PyCanTransport` (any python-can interface + ISO-TP via can-isotp, framed like the firmware: 8-byte frames padded with 0x00, Flow Control `30 00 00`); `StnTransport` (OBDLink EX and other STN/ELM327 adapters: text commands over USB serial, ISO-TP reassembled here). |
| `hd_diag/uds.py` | Small UDS client: sessions, tester present, response-pending (NRC 0x78) waits, read DID, read/clear DTCs, readable negative-response errors. |
| `hd_diag/dtc.py` | DTC decoding with the same text as the firmware (`P0107-00`, status, description). |
| `hd_diag/ecu_info.py`, `vin.py`, `text.py` | ECU identification (item set chosen by part / calibration number, exactly like the firmware), VIN reading and decoding. Ports of `ecu_info.cpp`, `vin_decode.cpp` and `cleanAsciiString`. |
| `hd_diag/live.py`, `live_session.py` | Live data: layout rules and DID 0x0200 decoders (ports of `classify*CalibrationId` and `parse*Inputs0200`), unit conversion; polling several modules with TesterPresent keep-alive; CSV recording. |
| `hd_diag/outputs.py`, `output_session.py` | Output-test catalogue (every test per module, the test sets and the rule that picks one) and the engine that runs them with the firmware's interlocks. |
| `hd_diag/security.py`, `ecu_session.py` | Seed/key for the ECM, speedometer and ABS (ports of `ecm_algo.cpp`, `spdo_algo.cpp`, `abs_algo.cpp`); extended session, unlock, keep-alive and the return to the default session, shared by everything that changes the bike. |
| `hd_diag/special.py`, `procedure.py` | ECM special functions incl. idle speed and configuration bits (port of `ecm_special.cpp`) and the guided-procedure engine (port of `proc_runner.cpp`) with the web UI's brake-pressure and pump gates. |
| `hd_diag/config.py` | Configuration options: the BCM engine (`bcm_special.cpp`), the block engine for cluster and radio (`cfg_special.cpp`), and the hand controls' cruise side (`lhc_special.cpp` / `rhc_special.cpp`). |
| `hd_diag/scan.py` | Which modules answer (each module asked directly, so it works on every adapter). |
| `hd_diag/cli.py` | The `hd-diag` command. |
| `hd_diag/web/` | `hd-diag web`: HTTP server with the ESP32's login rules and WebSocket (`server.py`, `ws.py`), the firmware's API answered by the Python engines (`api.py` - status, modules, DTCs, ECU info, live data; `outputs_api.py`; `special_api.py` - special functions, configuration, procedures, security tools), and `laptop.js` (disclaimer, hides ESP32-only settings). |
| `hd_diag/connection.py` | Opening an adapter - shared by the command line and the GUI. |
| `hd_diag/gui/` | The desktop app (PySide6): `main_window.py` (top bar, sidebar, activity log, background tasks), `pages.py`, `live_page.py` (tiles, charts, value list, CSV), `outputs_page.py`, `special_page.py` (functions and the procedure dialog), `config_page.py`, `theme.py` (dark theme, orange accent). |
| `hd_diag/sim/` | Simulated modules (ECM, ABS, BCM, speedometer, security module, radio, both hand controls) that answer output tests, security access, configuration writes and the ABS bleed (brake pressures, pump pulses), with a simulated ride for live data (`ride.py`) on a CAN bus - virtual now; on a real bus later via the CANable, e.g. to act as a bike for the ESP32 firmware - plus an emulated OBDLink/STN adapter. Simulated data is synthetic. |
| `tests/` | Tables vs. firmware; **parity tests that compile the firmware's own C++** (VIN decoder, ECU-info decoding, ASCII cleaning, live-data decoders and layout rules, output-test tables and test-set rules, every seed of the seed/key algorithms, the procedure, special-function and configuration tables) and compare thousands of inputs with the Python ports; DTC decoding; client <-> simulated bike over a virtual CAN bus and over the emulated OBDLink; the raw frame format; the CLI. |

## Plan

| Phase | Delivers | Tested with |
|---|---|---|
| **0. Foundation** - done | Package layout, table generator, transport interface + python-can/ISO-TP transport, UDS client, simulated ECM, tests and CI | Virtual CAN bus, CI |
| **1. Read-only diagnostics** - done (simulator) | CLI: adapter check, scan modules, VIN / ECU information, read and clear DTCs, DTC lookup. CANable and OBDLink EX transports. Simulated ECM, ABS, BCM, speedometer, security module | Simulator + emulated OBDLink; a real bike still to come |
| **2. Live data** - done (simulator) | ECM / ABS / BCM / generic live-data decoding, `hd-diag live` terminal view, GUI page with tiles, charts and the full list, CSV recording, metric or imperial | Simulator, firmware parity tests; a real bike still to come |
| **GUI** - done (simulator) | Desktop app with every finished phase | Simulator, headless GUI tests |
| **3. Web UI** - done (simulator) | `hd-diag web`: the existing ESP32 web UI served from the laptop (same `/api/...` endpoints and `/ws` WebSocket), e.g. for a phone or tablet; same login, interlocks and WebSocket failsafe; security functions behind the disclaimer | Simulator, API / HTTP / WebSocket tests, headless Chromium |
| **4. Outputs and special functions** - done (simulator) | Output tests with every firmware safety rule (engine / battery / wheel-speed interlocks, "speed unknown" confirmation, 4 s operator deadman, time limits, cleanup on exit / Ctrl+C / crash); speedometer calibration, TPS / AFV reset, clear adaptations; guided ABS bleed and ABS complete installation | Simulator incl. fault cases; a real bike still to come |
| **4b. Configuration** - done (simulator) | ECM option bits (EITMS, ACR, fans, cruise...) with backup, verify and restore; idle-speed adjustment; BCM, instrument-cluster and radio options; cruise / push-to-talk side | Simulator incl. verification failures; a real bike still to come |
| **5. Security** - done (simulator) | Anti-theft PIN read/write, **key fob programming** (a spare, or replacing a lost one on a used bike), auto-arm, TPMS sensor IDs, ECM / security-module pairing, VIN (identity) writes. The whole page is locked behind a disclaimer that must be accepted: *"Only use this on a motorcycle you legally own or have the owner's direct consent to work on. By clicking Accept you take full legal responsibility for its use."* | Simulator; a real bike before relying on it |
| **6. Live bike data** - done (simulator) | Broadcast-frame viewer (listen only), decoded signals, CSV recording and replay, RealDash bridge + XML; 0x532 masked everywhere (see `docs/research/live-bike-data.md`) | Simulator; CANable on a bike still to come |
| **7. J1850 (older bikes)** | Via an STN adapter if it supports J1850 VPW (see `docs/research/j1850-older-bikes.md`) | Older bike |
| **Bench rig** | The simulator on a real CAN bus through the CANable, wired to an ESP32 board - tests the ESP32 firmware without a bike | CANable + ESP32 + transceiver |

## Licence

GPL-3.0-or-later, like the rest of the repository - this app is derived from the ESP32-HD firmware by Henzulea
Daniel. Uses [python-can](https://github.com/hardbyte/python-can) (LGPL-3.0) and
[can-isotp](https://github.com/pylessard/python-can-isotp) (MIT).
