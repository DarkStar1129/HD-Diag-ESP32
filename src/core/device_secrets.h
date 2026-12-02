/**
 * ============================================================================
 * File      : src/core/device_secrets.h
 * Project   : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright : (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License   : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/core/config.h
 * ============================================================================
 *
 * Per-device credentials, shared by the main app and the safe-boot firmware.
 *
 *  - Device password ("dev_pass"): a random 12-character password generated ONCE on the very
 *    first boot (or after a full chip erase) and kept in its own NVS namespace ("hd_sec").
 *    It is the default Wi-Fi AP password (main app and safe-boot rescue AP) and the default
 *    web UI admin password. It is printed on the USB serial console at every boot.
 *    A settings factory reset keeps it (so the device stays reachable); only a full chip
 *    erase (env:flash_full / esptool erase_flash) generates a new one.
 *
 *  - Admin password ("admin_pass"): the password the web UI login asks for. Unset means
 *    "use the device password". A settings factory reset clears it.
 *
 * Generation needs a true-random source: call ensure() only AFTER Wi-Fi has been started
 * (WiFi.mode(...)), which enables the RF subsystem that feeds the ESP32 hardware RNG.
 * ============================================================================
 */
#pragma once
#include <Arduino.h>

namespace DeviceSecrets {

static const size_t DEVICE_PASS_LEN = 12;
static const size_t MIN_PASS_LEN    = 8;
static const size_t MAX_PASS_LEN    = 63;

// Loads the device password from NVS, generating + storing it first if it does not exist.
// Safe to call more than once. Requires Wi-Fi to be started (see file header).
void ensure();

// The device password (empty string until ensure() has run).
const char *devicePassword();

// The current web UI admin password: the stored admin password, or the device password if none is set.
String adminPassword();

// Stores a new admin password (MIN_PASS_LEN..MAX_PASS_LEN chars). Returns false if rejected.
bool setAdminPassword(const String &newPassword);

// Erases the whole NVS partition (settings factory reset) but keeps the device password,
// so the board does not become unreachable after a reset. Clears the admin password.
void factoryResetNvsKeepDevicePassword();

// Fills buf with len random bytes from the hardware RNG.
void randomBytes(uint8_t *buf, size_t len);

// Constant-time string comparison (avoids leaking the match length through timing).
bool constantTimeEquals(const char *a, const char *b);

}  // namespace DeviceSecrets
