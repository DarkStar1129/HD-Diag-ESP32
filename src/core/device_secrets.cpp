/**
 * ============================================================================
 * File      : src/core/device_secrets.cpp
 * Project   : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright : (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License   : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/core/config.h
 * ============================================================================
 * See device_secrets.h.
 * ============================================================================
 */
#include "device_secrets.h"
#include <Preferences.h>
#include <nvs_flash.h>
#include <esp_random.h>

namespace {
const char *SEC_NAMESPACE = "hd_sec";
const char *KEY_DEV_PASS  = "dev_pass";
const char *KEY_ADMIN     = "admin_pass";
// No 0/O/1/l/I: the password is read off a serial console and typed on a phone.
const char PASS_ALPHABET[] = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789";

char s_devicePass[DeviceSecrets::DEVICE_PASS_LEN + 1] = {0};

bool isValidStoredPassword(const String &p) {
    return p.length() >= DeviceSecrets::MIN_PASS_LEN && p.length() <= DeviceSecrets::MAX_PASS_LEN;
}
}  // namespace

namespace DeviceSecrets {

void randomBytes(uint8_t *buf, size_t len) {
    esp_fill_random(buf, len);
}

bool constantTimeEquals(const char *a, const char *b) {
    if (a == nullptr || b == nullptr) return false;
    const size_t lenA = strlen(a), lenB = strlen(b);
    uint8_t diff = (lenA == lenB) ? 0 : 1;
    // Always walk the full length of b so the time depends only on the submitted value.
    for (size_t i = 0; i < lenB; i++) {
        const uint8_t ca = (i < lenA) ? (uint8_t)a[i] : 0;
        diff |= (uint8_t)(ca ^ (uint8_t)b[i]);
    }
    return diff == 0;
}

void ensure() {
    if (s_devicePass[0] != '\0') return;

    Preferences prefs;
    if (!prefs.begin(SEC_NAMESPACE, false)) {
        Serial.println("[SEC] ERROR: cannot open NVS namespace 'hd_sec'.");
        return;
    }
    String stored = prefs.isKey(KEY_DEV_PASS) ? prefs.getString(KEY_DEV_PASS, "") : String();
    if (!isValidStoredPassword(stored)) {
        char generated[DEVICE_PASS_LEN + 1];
        const size_t alphabetLen = sizeof(PASS_ALPHABET) - 1;   // 54 symbols -> ~69 bits for 12 chars
        const uint8_t unbiasedLimit = (uint8_t)((256 / alphabetLen) * alphabetLen);   // rejection sampling: no modulo bias
        size_t produced = 0;
        while (produced < DEVICE_PASS_LEN) {
            uint8_t r;
            randomBytes(&r, 1);
            if (r >= unbiasedLimit) continue;
            generated[produced++] = PASS_ALPHABET[r % alphabetLen];
        }
        generated[DEVICE_PASS_LEN] = '\0';
        prefs.putString(KEY_DEV_PASS, generated);
        stored = generated;
        Serial.println("[SEC] Generated a new random device password (first boot or full chip erase).");
    }
    prefs.end();
    strncpy(s_devicePass, stored.c_str(), sizeof(s_devicePass) - 1);
    s_devicePass[sizeof(s_devicePass) - 1] = '\0';

    Serial.println("==============================================================");
    Serial.printf("[SEC] Device password : %s\n", s_devicePass);
    Serial.println("[SEC] (default Wi-Fi AP password, safe-boot AP password and web UI login)");
    Serial.println("==============================================================");
}

const char *devicePassword() {
    return s_devicePass;
}

String adminPassword() {
    Preferences prefs;
    String admin;
    if (prefs.begin(SEC_NAMESPACE, true)) {
        if (prefs.isKey(KEY_ADMIN)) admin = prefs.getString(KEY_ADMIN, "");
        prefs.end();
    }
    if (isValidStoredPassword(admin)) return admin;
    return String(s_devicePass);
}

bool setAdminPassword(const String &newPassword) {
    if (!isValidStoredPassword(newPassword)) return false;
    Preferences prefs;
    if (!prefs.begin(SEC_NAMESPACE, false)) return false;
    const bool ok = prefs.putString(KEY_ADMIN, newPassword) > 0;
    prefs.end();
    return ok;
}

void factoryResetNvsKeepDevicePassword() {
    String keep;
    Preferences prefs;
    if (prefs.begin(SEC_NAMESPACE, true)) {
        if (prefs.isKey(KEY_DEV_PASS)) keep = prefs.getString(KEY_DEV_PASS, "");
        prefs.end();
    }
    if (keep.length() == 0) keep = String(s_devicePass);

    nvs_flash_deinit();
    nvs_flash_erase();
    nvs_flash_init();

    if (isValidStoredPassword(keep) && prefs.begin(SEC_NAMESPACE, false)) {
        prefs.putString(KEY_DEV_PASS, keep);
        prefs.end();
    }
}

}  // namespace DeviceSecrets
