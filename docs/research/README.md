# Research notes (features on hold)

Two features are planned but **on hold until there is hardware and a bike to test with**. These notes keep the
research so the work can start from here later. Nothing in this folder is built into the firmware yet.

| Feature | Notes | Needs before work can start |
|---|---|---|
| Live bike data (passive CAN viewer, logger, gauges, RealDash bridge) | [live-bike-data.md](live-bike-data.md) | A 2014+ CAN bike, or a second ESP32 + CAN transceiver acting as a bike simulator |
| J1850 support for older (pre-CAN) bikes | [j1850-older-bikes.md](j1850-older-bikes.md) | A pre-2014 J1850 bike (or a J1850 simulator) and a choice of J1850 interface hardware |

## Sources reviewed (December 2026)

| Source | Licence | Used for |
|---|---|---|
| [HarleyDroid](https://github.com/stelian42/HarleyDroid) - Android J1850 data analyser, (c) 2010-2014 Stelian Pop | GPL-3.0 (compatible) | J1850 message table, DTC read/clear messages, J1850 CRC, data-port wiring. 10 of its DTCs were added to `src/diagnostics/hd_dtc_db.h`. |
| [Harley-Davidson-CAN-Bus](https://github.com/earnaz/Harley-Davidson-CAN-Bus) - CAN sniffing on a 2017 Sportster XL1200X | MIT | Broadcast CAN IDs, RealDash frame format, 6-pin connector CAN pins (now in the README). |
| [Harley-Davidson-TC265](https://github.com/jakka351/Harley-Davidson-TC265) - notes on flashing the TC265 ECM | **No licence** (all rights reserved) | A pointer only, for the possible "ECM map read/write" feature: security access with a fixed seed/key per ECU, read via UDS 0x23 after uploading a secondary bootloader, write via 0x34/0x36. Its bootloader binary must not be copied. Writing an ECM can brick it - this needs a recovery plan and bench testing before any work. |
| [Performance-Harley-Davidson-Tuning](https://github.com/aaronlumen/Performance-Harley-Davidson-Tuning) | GPL-3.0 on the repo | **Deliberately not used.** It contains Harley ECM calibration dumps, tuning-tool files and, per bike, files naming a VIN together with key-fob IDs and the anti-theft PIN. None of it may be copied into this project. |
| harley-insider.com DTC page; harley-davidsonforums.com threads on Sportster DTCs, TSM/TSSM codes and resetting security codes | Site content (copyrighted) | **Not read yet** - the sites could not be reached from the session that did this research. They mostly cover pre-CAN bikes and the older TSM/TSSM security modules, so they belong with the J1850 work. Use them to check facts against, not to copy text from. |
