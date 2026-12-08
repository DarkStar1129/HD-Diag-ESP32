# HD-Diag-ESP32

**An open-source UDS/CAN diagnostic service tester for Harley-Davidson motorcycles — full dealer-tool-grade diagnostics, on a $10 microcontroller.**

HD-Diag-ESP32 talks native **UDS (ISO 14229)** over **CAN-TP (ISO 15765-2)**, directly on the bike's 500 kbps HS-CAN bus, to every module HD puts on it: ECM, ABS, BCM, SCM, SPDO, RAD, and the handlebar control modules. No laptop, no dongle, no subscription — just an ESP32, a CAN transceiver, and a browser.

> Based on ESP32-HD by Henzulea Daniel, modified since December 2026.  Changes include additional updates, security safe guards, and select feature improvements and a few customization for preferences.

> Not affiliated with, endorsed by, or sponsored by Harley-Davidson; "Harley-Davidson" and "HD" are used only to describe which motorcycles this tool works with, and the trademarks belong to their owner.

> ⚠️ **This talks to live vehicle control modules and can command real actuators (ABS pump/valves, relays, fuel pump).** Read the [Safety](#safety) section before connecting it to a running vehicle.

---

## Why

Factory and aftermarket HD scan tools are expensive, licensed, and closed. HD-Diag-ESP32 is the opposite on every axis: it's a few dollars of hardware, the full firmware and web UI source are published under the GPL, and it runs as a self-hosted Wi-Fi access point — connect any phone or laptop to it and open a browser, no app install required.

## Features

| Area | What it does |
|---|---|
| **Module scan** | Auto-detects every responding module on the bus (0x7DF broadcast) and shows live DTC counts per module |
| **DTCs** | Read and clear diagnostic trouble codes per module, plus a fully offline **1,695-code lookup database** — no internet needed at the bike |
| **ECU identification** | VIN, calibration ID, part numbers, homologation ID, serial number — decoded per module, with VIN-based vehicle info (model, engine, year) |
| **Live data** | Real-time module inputs — up to 41 live parameters on the ECM alone (sensors, switches, session/security state) |
| **Actuator tests** | Command outputs directly — fans, relays, fuel pump, lamps — for bench and functional testing |
| **Special functions** | Per-module service routines: idle relearn, TPS reset, speedo calibration, TPMS sensor ID/status, security-module pairing |
| **BCM security** | Read/write the Anti-theft PIN and assign Key FOBs (1 or 2), with the real seed/key security-access handshake |
| **Guided ABS bleed** | A real, step-by-step hydraulic brake-bleed procedure (front & rear circuits) — live pump/solenoid commands, live brake-pressure feedback, and automatic pump-cycle detection |
| **OTA updates** | Flash new firmware from the browser after the first USB flash — no cables, no disassembly |
| **Access control** | WPA2 Wi-Fi with a per-device password, login-protected web UI and recovery portal |

## Screenshots

| | |
|---|---|
| ![Module scan](docs/screenshots/01-module-scan.png) Module auto-scan with live DTC counts | ![ECU identification](docs/screenshots/02-ecu-identification.png) ECU identification + decoded vehicle info |
| ![Live inputs](docs/screenshots/03-live-inputs.png) Live module inputs (41 ECM parameters) | ![Output tests](docs/screenshots/04-output-tests.png) Actuator/output bench tests |
| ![DTC read/clear](docs/screenshots/05-dtc-read-clear.png) Diagnostic trouble codes, read & clear | ![PIN & FOB](docs/screenshots/06-pin-and-fob.png) Anti-theft PIN write + Key FOB assignment |
| ![ABS bleed](docs/screenshots/07-abs-bleed-procedure.png) Guided ABS bleed procedure with live pump-pulse tracking | |

The screenshots were taken from the original ESP32-HD firmware with the header updated to the new name; the login screen and the new settings fields are not shown yet. A short demo video of the web UI is in [`docs/esp32-hd-webui-demo-video.mp4`](docs/esp32-hd-webui-demo-video.mp4).

## Hardware

- **MCU**: ESP32 (dual-core Xtensa LX6 @ 240 MHz), 4 MB flash
- **CAN PHY interface**: a regular CAN transceiver (SN65HVD230 recommended; TJA1050/MCP2551 work with a level divider) on the ESP32's built-in TWAI/CAN controller. **TJA1043** (or compatible) is supported as a **2nd PHY option**, adding standby/enable/fault-monitoring control on top of plain TX/RX.
- **Bus**: 500 kbps High-Speed CAN (ISO 11898-2), tapped at the bike's diagnostic connector

Note: the STB/EN/ERR_N pins below are **optional** — only needed if you use the TJA1043 (2nd PHY option). A plain transceiver only needs the TX/RX pins.

| Signal | ESP32 pin |
|---|---|
| CAN TX → transceiver TXD | GPIO 22 |
| CAN RX ← transceiver RXD | GPIO 21 |
| Transceiver STB (standby, active HIGH = normal) — *optional, TJA1043 (2nd PHY option) only* | GPIO 19 |
| Transceiver EN (active HIGH = normal) — *optional, TJA1043 (2nd PHY option) only* | GPIO 18 |
| Transceiver ERR_N (active LOW fault) — *optional, TJA1043 (2nd PHY option) only* | GPIO 33 |
| CAN activity LED | GPIO 2 |
| System status LED | GPIO 15 |
| Safe-boot / recovery button (pull LOW at power-up) | GPIO 4 |

**Strapping pins:** GPIO 2 (CAN activity LED) and GPIO 15 (status LED) are ESP32 boot-strapping pins. The LEDs are fine on a standard dev board, but on a custom board keep GPIO 2 from being pulled HIGH at reset (it must be LOW/floating to enter the USB download mode) and remember GPIO 15 controls the boot-log output. Avoid GPIO 0, 2, 5, 12 and 15 for anything that drives them at power-up.

All of the GPIO pins above can be reassigned from the web UI's Settings page and are stored in NVS — the table shows the **defaults** the firmware falls back to after a full NVM/settings reset, not fixed pins.

Any ESP32 dev board with 4 MB flash and a CAN transceiver breakout wired to TX/RX above will work. A TJA1043 (or similar) breakout is also supported as a 2nd PHY option, with its extra STB/EN/ERR_N pins wired as shown for standby control and fault monitoring.

### Parts list

| Part | Example | Notes |
|---|---|---|
| ESP32 board | ESP32-DevKitC / any ESP32-WROOM-32 board, 4 MB flash | Not ESP32-S2/S3/C3 - the firmware targets the original ESP32. |
| CAN transceiver | **SN65HVD230** breakout (3.3 V) | Recommended: runs on 3.3 V like the ESP32. TJA1050/MCP2551 boards are 5 V parts - see *Logic levels* below. |
| 12 V → 5 V converter | Buck module rated for **≥ 30 V input**, ≥ 500 mA out | e.g. an LM2596-class module, or a 12 V USB car charger. The bike's 12 V can spike well above 14 V. |
| Input protection | 1 A inline fuse, Schottky diode (e.g. SS34), TVS diode (e.g. SMBJ18A) | Fuse first, diode against reversed wires, TVS across the input against spikes. |
| Diagnostic plug | Deutsch DT-series 6-pin, the counterpart of the plug on your bike | See *The bike's 6-pin connector* below. |
| Wire | Twisted pair for CAN-H/CAN-L, ~0.5 mm² (20 AWG) for power | Keep the CAN pair twisted and as short as practical. |
| Optional | Push button (safe boot, GPIO 4 to GND), 2 LEDs + 330 Ω resistors, small enclosure | Most dev boards already have an LED on GPIO 2. |

### Power

The ESP32 needs 5 V (into the board's 5V/VIN pin) or 3.3 V, never the bike's 12 V directly. A running bike's electrical system sits around 14 V and can spike much higher when cranking or if a battery terminal comes loose, so:

- Put a **1 A fuse** right at the 12 V source.
- Add a **Schottky diode** in series so swapped wires can't destroy anything, and a **TVS diode** (e.g. SMBJ18A) from 12 V to ground after it.
- Use a buck converter rated for at least 30 V input to make 5 V for the board.
- Power it only while you work on the bike (from the ignition-switched supply, or unplug it). It is a service tool, not something to leave connected while riding.

During development you can simply power the ESP32 from its USB cable and connect only CAN-H, CAN-L and ground to the bike.

### Wiring

```
 Bike 6-pin connector                 Protection + power                     ESP32 board
 ─────────────────────                ──────────────────                     ───────────
 +12 V ──── 1 A fuse ── diode ─┬─ TVS to GND ── buck 12 V→5 V ── 5 V ───────── 5V / VIN
 Ground ───────────────────────┴───────────────────────────── GND ─────────── GND

                                      CAN transceiver (SN65HVD230)
 CAN-H ─────── twisted pair ───────── CANH          3V3 ──────────────────── 3V3
 CAN-L ─────── twisted pair ───────── CANL          GND ──────────────────── GND
                                                    CTX / TXD ────────────── GPIO 22
                                                    CRX / RXD ────────────── GPIO 21
```

All grounds (bike, buck converter, transceiver, ESP32) must be connected together.

### Termination resistor

A CAN bus needs exactly two 120 Ω resistors, one at each end, and the bike already has both. Most cheap transceiver boards (SN65HVD230, TJA1050, MCP2551) also have a 120 Ω resistor fitted between CANH and CANL, usually marked `121` (often R2 on SN65HVD230 boards). For a short tap into the bike's bus it often still works, but it lowers the bus resistance from ~60 Ω to ~40 Ω and can cause errors. **Remove it** (desolder it, or cut one end). With the bike off and the board unplugged you should measure about 60 Ω between CAN-H and CAN-L at the bike connector.

### Logic levels (TJA1050 / MCP2551 boards)

These transceivers run on 5 V and their RXD output swings to 5 V, but ESP32 pins are 3.3 V only. If you use one, power it from 5 V and put a voltage divider on RXD (e.g. 1 kΩ from the transceiver's RXD to GPIO 21, and 2 kΩ from GPIO 21 to GND). TXD can be driven directly from the ESP32. The SN65HVD230 avoids this entirely.

### The bike's 6-pin connector

![HD 6-pin connector](docs/hd-6pin-connector.png)

This is the bike's own native 6-pin connector (not an OBD-II port) — usually a black weatherproof plug tucked under the seat or side cover, near the battery. This is where you tap into the HS-CAN bus with the CAN transceiver above.

| Pin | Signal | Confirmed on a real bike |
|---|---|---|
| 1 | CAN High | Yes - 2017 Sportster XL1200X (Forty-Eight) |
| 2 | Ground | Not yet |
| 3 | CAN Low | Yes - 2017 Sportster XL1200X (Forty-Eight) |
| 4 | Not used / reserved | - |
| 5 | Battery +12 V | Not yet |
| 6 | Not used / reserved | - |

The CAN pins were independently confirmed by the [Harley-Davidson-CAN-Bus](https://github.com/earnaz/Harley-Davidson-CAN-Bus) project on a 2017 XL1200X. If you check the pinout on your bike, please report the model and year with the *Tested on my bike* issue template so this table can grow.

**Mating connector:** the diagnostic connector is a Deutsch DT-series 6-pin connector. Buy the *opposite half* of what is on your bike: a DT04-6P (pins) mates with a DT06-6S (sockets) and vice versa, plus the matching wedge lock (W6P for DT04, W6S for DT06) and size-16 contacts. Ready-made "Harley 6-pin diagnostic" pigtails are also sold online and save you the crimping.

**Verify before building a cable**: pin numbering, wire colors, and connector shell style can vary by model/year. Cross-check against your bike's own wiring diagram, or probe the connector with a multimeter/scope (CAN H and L sit around 2.5 V idle, moving in opposite directions when there's bus traffic) before wiring it up.

## Installing (no build tools needed)

- **Browser flasher:** open https://darkstar1129.github.io/HD-Diag-ESP32/ in Chrome or Edge on a computer, plug the ESP32 in over USB and click **Install**. Tick *Erase device* for a new board.
- **Release files:** every [release](https://github.com/DarkStar1129/HD-Diag-ESP32/releases) has the `.bin` files: `hd-diag-esp32-app.bin` to update an existing board from the web UI's firmware update button (settings are kept), and `hd-diag-esp32-full-NEW-BOARDS-ONLY.bin` for `esptool.py --chip esp32 write_flash 0x0 ...` on a blank chip.

Releases and the flasher page are published by `.github/workflows/release.yml` when a version tag is pushed. Tags follow the firmware's version and build in `src/core/config.h` (`FIRMWARE_VERSION_STR` / `FIRMWARE_BUILD_NUM_STR`): v12 build 14 is tag `v12.14`.

## Building & flashing

Built with [PlatformIO](https://platformio.org/).

```bash
git clone <this-repo>
cd HD-Diag-ESP32
pio run -e esp32_hd -t upload      # build + flash the full diagnostic app over USB
```

The web UI (`web_src/`) is packaged into the firmware image automatically by a PlatformIO pre-build hook (`build_web_ui.py`) — no separate web build step.

A minimal safe-boot/recovery firmware (`env:safeboot_hd`) also ships in the factory partition, so a bad OTA update can never brick the device — see the comments in `platformio.ini` for how to flash it (one-time, over USB). If the main app crashes (panic or watchdog) three times in a row shortly after boot, it hands over to the safe-boot firmware automatically.

The files in `src/web_ui/` are generated from `web_src/` at build time and are not committed.

### Flashing a totally new/blank chip

For a brand-new ESP32 (or to force a guaranteed-clean re-flash), use the `env:flash_full` target. It fully erases the chip, builds **both** firmwares (main app + safe-boot/recovery), and writes everything — bootloader, partition table, boot_app0, the safe-boot firmware (factory slot), and the main app (ota_0 slot) — in one command:

```bash
pio run -e flash_full -t fullflash
pio run -e flash_full -t fullflash --upload-port /dev/ttyUSB0   # Linux/macOS, if autodetect picks the wrong port
pio run -e flash_full -t fullflash --upload-port COM5           # Windows, if autodetect picks the wrong port
```

**Warning**: this erases NVS too, so all saved settings (Wi-Fi SSID/password, CAN bitrate, GPIO pin assignments, etc.) are wiped back to firmware defaults. For routine app-only updates where you want to keep your settings, use the normal `pio run -e esp32_hd -t upload` above instead — it never touches NVS or the factory partition. See `flash_full.py` for exactly what it does, including the manual `esptool` command sequence if the custom target doesn't run on your PlatformIO Core version.

### Using it

1. Power the board up with the USB serial console open (`pio device monitor`, 921600 baud). On every boot it prints the **device password**:
   ```
   [SEC] Device password : xxxxxxxxxxxx
   ```
   This random password is generated on the very first boot and is unique to your board. Write it down.
2. The board starts a WPA2 Wi-Fi access point (`HD-Diag-ESP32` by default) secured with that password. Connect your phone/laptop to it and open `http://192.168.4.1` (or whatever address your client gets).
   Boards that were set up before the rename keep the Wi-Fi names saved in their settings (e.g. `ESP-32-HD`) until you change them in Settings or do a factory reset.
   No home/hotspot network is configured by default. To have the board join your phone hotspot or shop Wi-Fi instead, enter it under **Settings → Station (STA) SSID & Password**; if that network is not around, the board falls back to its own access point. (Older firmware shipped with a built-in `ESP32-HD` / `1122334455` network; boards still carrying it forget it on the next boot.)
3. Log in to the web UI with the same device password. You can set your own AP password and admin password under **Settings**.
4. Tap **Search** (or **Display All**) to find modules on the bus, pick one, and start diagnosing.

### Access control

Every action in the web UI (and in the safe-boot recovery portal) requires a login, because this device can drive actuators, pair key FOBs and flash firmware.

- **Device password**: generated once per board, stored in NVS, printed on the serial console at every boot. It is the default Wi-Fi AP password, the safe-boot rescue AP password and the default admin password. A settings **factory reset keeps it**; only a full chip erase (`pio run -e flash_full -t fullflash`) generates a new one.
- **Admin password**: optional, set in Settings. A factory reset clears it (back to the device password).
- Sessions are kept in RAM (a reboot logs you out); 5 wrong passwords lock the login for 30 seconds.
- The safe-boot updater only accepts HD-Diag-ESP32 main-app images (it checks for a marker string in the `.bin`), so the safe-boot image or another project's firmware is rejected.

## Development

- `pio run -e esp32_hd` / `pio run -e safeboot_hd` build the two firmwares; `pio test -e native` runs the host-side unit tests in `test/` (no ESP32 needed).
- GitHub Actions (`.github/workflows/build.yml`) builds both firmwares and runs the unit tests on every push and pull request, and keeps the `.bin` files as build artifacts.
- `python/` is a laptop version in progress (command line + desktop app: diagnostics, live data, output tests, special functions, configuration options and the guided ABS bleed, so far tested against a simulated bike) - see [`python/README.md`](python/README.md).
- `web_src/` is the source of the web UI. The script lives in `web_src/js/` as numbered parts (`01-core-auth.js` ... `09-firmware-update-init.js`) that `build_web_ui.py` joins, in name order, into the single `main.js` the device serves. `build_web_ui.py` turns everything into the gzip'd headers in `src/web_ui/` before each build.
- `src/core/web_server.cpp` holds the WebSocket and core routes; the per-area HTTP routes live in `src/core/routes_*.cpp` (see `web_server_internal.h`).

## Project status

Actively developed. The UDS/CAN transport layer, module scanning, DTC read/clear, live data, actuator tests, ECU identification, and the ABS guided-bleed and BCM security procedures are implemented and working against real hardware. Contributions — new module coverage, additional special functions, bug reports from real bikes — are welcome.

Currently only CAN/UDS (ISO 14229 over ISO 15765-2) is implemented. Two features are researched but **on hold until there is hardware and a bike to test with**: a passive *live bike data* mode (broadcast CAN viewer, logger, gauges, RealDash bridge) and **J1850 VPW** support for older bikes that predate the CAN bus. The research notes are in [`docs/research/`](docs/research/). **ECM map read/write for ECU tuning** remains a possible future feature; it can brick an ECM, so it needs a recovery plan and bench testing first.

## Safety

This tool can energize ABS pump motors and solenoids, command relays and fuel pumps, and write security-relevant data (PINs, key FOB assignments) to vehicle modules. Only use it with the vehicle on a stand, wheels off the ground, by someone who understands what each function does. The guided procedures include built-in interlocks (e.g. refusing to actuate ABS valves while a wheel is turning), but they are not a substitute for following the on-screen safety checklist or for basic shop safety practice.

## License

GPL-3.0-or-later — see [`LICENSE`](LICENSE). 
