# Live bike data (on hold)

**Idea:** besides answering diagnostic requests, the bike's modules continuously broadcast their own data on the
CAN bus. A passive "listen only" mode could show that data live, log it, and feed the RealDash phone dashboard -
without opening a diagnostic session and **without ever transmitting** on those IDs.

**Status:** the laptop app (`python/`) implements the plan below - viewer, decoded signals, CSV record / replay and
the RealDash bridge, with 0x532 masked - tested against its simulated bike (`hd-diag monitor`, GUI *Bus Monitor*).
The ESP32 firmware side is still on hold - it needs a 2014+ CAN bike, or a second ESP32 + CAN transceiver acting as a
bike simulator. Neither has been tried on a real motorcycle yet.

## What is known

Broadcast frames seen on a **2017 Sportster XL1200X (Forty-Eight)**, 500 kbps, from the
[Harley-Davidson-CAN-Bus](https://github.com/earnaz/Harley-Davidson-CAN-Bus) project (MIT). One bike only - other
models and years may differ. `**` = byte not decoded, `xx` = the value.

| CAN ID | Signal | Length | Data |
|---|---|---|---|
| 0x530 | Battery voltage | 8 | `** ** ** ** ** xx ** **` |
| 0x530 | Neutral light / neutral gear | 8 | `** ** 81 ** ** ** ** **` |
| 0x532 | "Pin Code" | 8 | **Do not decode or display - see Safety below** |
| 0x542 | Side (jiffy) stand up / down | 8 | `00 ...` = up, `30 ...` = down |
| 0x544 | Throttle | 8 | `C8 ** ** ** ** ** ** **` |
| 0x550 | Low beam | 6 | `00 00 02 00 00 00` |
| 0x550 | High beam | 6 | `08 ** ** ** ** **` |
| 0x550 | Clutch pressed | 6 | `01 ** ** ** ** **` |
| 0x550 | Menu / scroll button | 8 | `04 06 00 00 00 B4 00 FF` |

Scaling (e.g. volts per count, throttle %) is not known yet - it has to be worked out by watching the bus while
operating the controls.

The same project confirmed the 6-pin diagnostic connector's **pin 1 = CAN-H, pin 3 = CAN-L** (now in the README).

### Community map from HarleyDroid EVO

[HarleyDroid EVO](https://github.com/QuickosssLabs/HarleyDroidEVO) (the 2026 continuation of HarleyDroid, GPL-3.0-or-later,
Copyright (C) 2010-2012 Stelian Pop, (C) 2026 Quickosss) has a passive CAN decoder, `HarleyCan.kt` (commit
668b63e), built from a community / RealDash-style map. Its author calls it **best-effort - layouts vary across models
and years**. The laptop app's Bus Monitor decodes these the same way, marked `*`:

| CAN ID | Signal | How HarleyDroid EVO decodes it |
|---|---|---|
| 0x521 | Road speed | byte 1 in km/h; byte 2 instead when byte 1 is 0 and byte 2 is not |
| 0x5C0 | Odometer | bytes 5-7, 24-bit big endian, in km (a shorter frame: its last 3 bytes) |
| 0x541 | Engine temperature | byte 5 in degrees C (a shorter frame: its last byte) |
| 0x5C1 | Engine speed (tentative) | bytes 0-1 big endian / 4 when 1-9000 rpm, else bytes 2-3 |

It also reads the clutch from 0x550 byte 0 bit 0 and neutral from 0x530 byte 2 (`& 0x81`), matching the table above,
and estimates the gear from engine speed / road speed - not ported here (a guess, not a bus signal).

## Where the firmware stands

- `CanDriver::init()` sets the ESP32 (SJA1000-style) acceptance filter to **0x7C0-0x7FF only** - the diagnostic
  range - so broadcast frames are dropped in hardware today.
- `CanDriver::setHardwareFilter()` already exists (and is safe to call while running - it takes the TX and RX locks
  before re-installing the driver) but nothing calls it yet.
- The SJA1000 **dual-filter mode** can accept two ID ranges at once, e.g. 0x7C0-0x7FF (top 5 ID bits `11111`) and
  0x500-0x5FF (top 3 bits `101`), so diagnostics would keep working while listening.

## Plan (when work resumes)

1. **Filter:** a dual-filter option in `CanDriver`, and a Settings toggle "Listen to broadcast data". The receive
   path must pass broadcast frames to a new handler instead of the UDS handler.
2. **Raw frame viewer + logger page:** every ID seen, its rate, its latest bytes with changed bytes highlighted;
   a Record button that saves a CSV in the browser (the ESP32 has no SD card). This is the tool for decoding more
   signals, so it comes first.
3. **Replay / demo mode:** play a recorded CSV back through the same path, so the pages can be developed without a bike.
4. **Live gauges** for the decoded signals above; add more as they are confirmed.
5. **RealDash bridge:** a TCP server on the Wi-Fi network that RealDash connects to, sending each frame as a
   RealDash "44" frame - 4 header bytes `44 33 22 11`, the CAN ID as a 32-bit little-endian value, then the 8 data
   bytes (format as used by the Harley-Davidson-CAN-Bus project) - plus a RealDash XML channel description for the
   decoded signals.

## Safety and privacy

- **Listen only.** Never transmit on broadcast IDs.
- **0x532 ("Pin Code")** must be masked everywhere - viewer, CSV logs, replay files and RealDash - so the tool can
  never expose an anti-theft PIN, and it must not be decoded.
- Logs can contain the VIN and location-linked data; say so in the UI before sharing a log.
