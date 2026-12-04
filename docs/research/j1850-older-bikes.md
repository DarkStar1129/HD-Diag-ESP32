# J1850 support for older bikes (on hold)

**Idea:** older Harleys (roughly up to 2013, depending on the model) use **SAE J1850 VPW** instead of CAN. Supporting
it would let the tool read live data and trouble codes on those bikes.

**Status:** on hold - needs a pre-2014 J1850 bike (or a J1850 simulator) and a choice of interface hardware.

All message details below come from **[HarleyDroid](https://github.com/stelian42/HarleyDroid)** (GPL-3.0,
(c) 2010-2014 Stelian Pop), which worked them out by observation on a Sportster ("no official Harley Davidson
documentation was used"). Credit it when code based on these notes is added.

## The bus

- **J1850 VPW**, 10.4 kbps, one data wire. HarleyDroid talked to it through an ELM327 set to protocol 2
  (`ATSP2`, = J1850 VPW), with headers on (`ATH1`) and monitor-all mode (`ATMA`) to receive the broadcast stream.
- **Data port** (4-pin Deutsch connector near the battery on HarleyDroid's Sportster):

  | Port pin | Wire colour | Signal |
  |---|---|---|
  | 1 | - | not used |
  | 2 | brown | ground |
  | 3 | green | J1850 data |
  | 4 | white | +12 V |

- **Message check byte:** CRC-8, polynomial 0x1D, initial value 0xFF, run over the whole message *including* the
  received CRC byte; a valid message gives **0xC4** (HarleyDroid `J1850.crc()`).

## Broadcast data (no request needed)

Bytes are hex. `xx xx` = a 16-bit big-endian value.

| Message | Meaning |
|---|---|
| `28 1B 10 02 xx xx` | RPM = value / 4 |
| `48 29 10 02 xx xx` | Speed: km/h = value / 128 |
| `48 3B 40 xx` | Neutral if `xx & 0x20`; clutch engaged if `xx & 0x80` |
| `48 DA 40 39 xx` | Turn signals: 1 = left, 2 = right, 3 = both |
| `68 88 10 03` / `68 88 10 83` | Check-engine light off / on |
| `A8 3B 10 03 xx` | Gear: `xx` = 1, 3, 7, 15, 31, 63 for gears 1-6 |
| `A8 49 10 10 xx` | Engine temperature, degrees Fahrenheit |
| `A8 69 10 06 xx xx` | Odometer counter, 1 tick = 0.4 m (`86` instead of `06` when it wrapped) |
| `A8 83 10 0A xx xx` | Fuel used counter, 1 tick = 0.000040 l (`8A` when it wrapped) |
| `A8 83 61 12 Dx` | Fuel gauge level 0-15 (low nibble) |

## Requests (tool -> bike)

Requests use header `6C <target> F1` (F1 = the tester). HarleyDroid sends to targets **0x10, 0x40 and 0x60**.
Only **0x10 = ECM** is identified in its code; 0x40 and 0x60 are probably the turn-signal/security module and the
instrument cluster, but **that is unconfirmed**.

| Purpose | Request | Reply |
|---|---|---|
| ECM part number (2 halves) | `6C 10 F1 3C 01`, `... 3C 02` | `0C F1 10 7C 01 <6 chars>`, `... 7C 02 <6 chars>` |
| ECM calibration ID (2 halves) | `6C 10 F1 3C 03`, `... 3C 04` | `0C F1 10 7C 03/04 <6 chars>` |
| ECM software level | `6C 10 F1 3C 0B` | `0C F1 10 7C 0B <level>` |
| VIN (3 parts: 6 + 6 + 5 chars) | `6C 10 F1 3C 0F`, `3C 10`, `3C 11` | `0C F1 10 7C 0F/10/11 <chars>` |
| Read DTCs | `6C <target> F1 19 52 FF 00` | `6C F1 <target> 59 <dtc hi> <dtc lo> ...` |
| Clear DTCs | `6C <target> F1 14` | `6C F1 <target> 54` |

**DTC replies:** bytes 4-5 are the code; `00 00` = no code. They decode the standard SAE way: top 2 bits = letter
(0 P, 1 C, 2 B, 3 U), then the next 2 bits and three 4-bit digits, e.g. `01 34` -> P0134 (HarleyDroid's emulator
uses `6C F1 10 59 01 34 11 67`). HarleyDroid waited up to 2 s for DTC replies and 0.5 s for others.

**Open question - current vs historic codes:** HarleyDroid labels a reply as *historic* when byte 2 is 0x10 and as
*current* when it is 0x40. But byte 2 is also the address of the module that replied (requests go to 0x10, 0x40 and
0x60), so this may really be "which module" rather than "current vs stored". Check on a real bike before relying on it.

## Hardware options (decide when work resumes)

| Option | How | For | Against |
|---|---|---|---|
| **A. Discrete interface + ESP32 RMT** | A transistor stage to drive the bus (~7 V high level) and a divider/comparator to read it; the ESP32's RMT peripheral generates and measures the 64/128 us VPW pulses | Cheapest, self-contained single board | New circuit to get right; more firmware (link layer, arbitration) |
| **B. ELM327 / STN1110 module on a UART** | The chip handles J1850; the ESP32 sends AT commands (as HarleyDroid did) | Least firmware, proven | Many cheap ELM327 clones **lack J1850 support** - needs a genuine ELM327 or an STN-based module |

## Plan (when work resumes)

1. Pick the hardware option; build and bench-test the interface (a simulator that replays the broadcast table above
   is enough to start).
2. J1850 link layer: send/receive with the CRC check above.
3. Decoder for the broadcast table -> live data page (reusing the units setting).
4. ECM info (part number, calibration, VIN) and DTC read/clear for targets 0x10/0x40/0x60, using the existing
   offline DTC database for descriptions.
5. A separate module list in the UI for J1850 bikes; auto-detect CAN vs J1850 at startup.
6. Check the forum/website sources listed in [README.md](README.md) against the results (especially the TSM/TSSM
   security module codes), and confirm what targets 0x40 and 0x60 are.
