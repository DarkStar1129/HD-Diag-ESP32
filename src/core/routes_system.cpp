/**
 * ============================================================================
 * File     : src/core/routes_system.cpp
 * Project  : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright: (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License  : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/core/config.h
 * ============================================================================
 * Device configuration, reboot, safe boot and factory reset routes.
 * Moved out of web_server.cpp; registered from MainWebServer::init(). Shared web-server
 * state and helpers come from web_server_internal.h.
 * ============================================================================
 */
#include "web_server_internal.h"

namespace HdWeb {

void registerSystemRoutes() {
    // ------------------------------------------------------------------------
    // 10. Device Configuration, SafeBoot, Reboot & OTA
    // ------------------------------------------------------------------------
    onApi("/api/config", HTTP_GET, []() {
        // Passwords are never sent back to the browser (write-only fields).
        char nn[80], ws[80], as[80];
        jsonEscapeInto(nn, sizeof(nn), settings.node_name);
        jsonEscapeInto(ws, sizeof(ws), settings.wifi_ssid);
        jsonEscapeInto(as, sizeof(as), settings.ap_ssid);
        const char *canChipStr = (settings.can_chip_type == CAN_CHIP_TJA1043) ? "tja1043" : "plain";
        char json[700];
        snprintf(
            json,
            sizeof(json),
            "{\"node_name\":\"%s\",\"wifi_mode\":\"%s\",\"wifi_ssid\":\"%s\",\"wifi_pass\":\"\","
            "\"ap_ssid\":\"%s\",\"ap_pass\":\"\",\"ap_secured\":%s,\"can_bitrate\":%u,"
            "\"active_module_id\":%u,\"mac_addr\":\"%s\","
            "\"can_chip\":\"%s\",\"can_tx_pin\":%u,\"can_rx_pin\":%u,"
            "\"tja_stb_pin\":%u,\"tja_en_pin\":%u,\"tja_err_pin\":%u,\"tja_led_pin\":%u}",
            nn,
            settings.wifi_ap_mode ? "AP" : "STA",
            ws,
            as,
            strlen(settings.ap_pass) >= 8 ? "true" : "false",
            (unsigned)settings.can_bitrate,
            (unsigned)settings.active_module_id,
            WiFi.macAddress().c_str(),
            canChipStr,
            (unsigned)settings.can_tx_pin,
            (unsigned)settings.can_rx_pin,
            (unsigned)settings.tja_stb_pin,
            (unsigned)settings.tja_en_pin,
            (unsigned)settings.tja_err_pin,
            (unsigned)settings.tja_led_pin
        );
        server.send(200, "application/json", json);
    });

    onApi("/api/config", HTTP_POST, []() {
        Serial.println("[WEB] POST /api/config -> Validating and updating NVS configuration...");
        // ---- validate first, write only if everything is acceptable ----
        if (server.hasArg("node_name") && (server.arg("node_name").length() < 1 || server.arg("node_name").length() > 47)) {   // settings.node_name holds 47 + NUL
            server.send(400, "application/json", "{\"ok\":false,\"error\":\"node_name length 1..47\"}"); return;
        }
        if (server.hasArg("ap_ssid") && (server.arg("ap_ssid").length() < 1 || server.arg("ap_ssid").length() > 32)) {
            server.send(400, "application/json", "{\"ok\":false,\"error\":\"ap_ssid length 1..32\"}"); return;
        }
        if (server.hasArg("ap_pass") && server.arg("ap_pass").length() != 0 &&
            (server.arg("ap_pass").length() < 8 || server.arg("ap_pass").length() > 63)) {
            server.send(400, "application/json", "{\"ok\":false,\"error\":\"ap_pass length 8..63 (or empty to use the device password)\"}"); return;
        }
        // Web UI admin password: optional, write-only. Empty/absent = leave unchanged.
        const bool adminPassSubmitted = server.hasArg("admin_pass") && server.arg("admin_pass").length() != 0;
        if (adminPassSubmitted &&
            (server.arg("admin_pass").length() < DeviceSecrets::MIN_PASS_LEN || server.arg("admin_pass").length() > DeviceSecrets::MAX_PASS_LEN)) {
            server.send(400, "application/json", "{\"ok\":false,\"error\":\"admin_pass length 8..63\"}"); return;
        }
        if (server.hasArg("wifi_ssid") && server.arg("wifi_ssid").length() > 32) {
            server.send(400, "application/json", "{\"ok\":false,\"error\":\"wifi_ssid too long\"}"); return;
        }
        if (server.hasArg("wifi_pass") && server.arg("wifi_pass").length() > 63) {
            server.send(400, "application/json", "{\"ok\":false,\"error\":\"wifi_pass too long\"}"); return;
        }
        uint32_t newBitrate = 0;
        if (server.hasArg("can_bitrate")) {
            newBitrate = (uint32_t)server.arg("can_bitrate").toInt();
            if (newBitrate != 125000 && newBitrate != 250000 && newBitrate != 500000 && newBitrate != 1000000) {
                server.send(400, "application/json", "{\"ok\":false,\"error\":\"can_bitrate must be 125000/250000/500000/1000000\"}"); return;
            }
        }

        // ---- CAN transceiver chip type + GPIO pin assignment validation ----
        int newCanChipType = -1;
        if (server.hasArg("can_chip")) {
            String cc = server.arg("can_chip");
            if (cc == "tja1043" || cc == "0") newCanChipType = CAN_CHIP_TJA1043;
            else if (cc == "plain" || cc == "1") newCanChipType = CAN_CHIP_PLAIN;
            else {
                server.send(400, "application/json", "{\"ok\":false,\"error\":\"can_chip must be 'tja1043' or 'plain'\"}"); return;
            }
        }

        // Each entry: {form arg name, current value, parsed-new-value pointer}
        struct PinField { const char *argName; uint8_t currentValue; };
        // NOTE: the CAN-activity LED (GPIO 2) and status LED (GPIO 15) are hardwired in
        // firmware and intentionally NOT part of this configurable set.
        PinField pinFields[5] = {
            { "can_tx_pin",  settings.can_tx_pin  },
            { "can_rx_pin",  settings.can_rx_pin  },
            { "tja_stb_pin", settings.tja_stb_pin },
            { "tja_en_pin",  settings.tja_en_pin  },
            { "tja_err_pin", settings.tja_err_pin },
        };
        uint8_t effectivePins[5];
        bool    pinSubmitted[5];
        for (int i = 0; i < 5; i++) {
            if (server.hasArg(pinFields[i].argName)) {
                long parsedPin = server.arg(pinFields[i].argName).toInt();
                if (parsedPin < 0 || parsedPin > 39) {
                    server.send(400, "application/json", "{\"ok\":false,\"error\":\"GPIO pin out of range (0-39)\"}"); return;
                }
                if (parsedPin >= 6 && parsedPin <= 11) {
                    server.send(400, "application/json", "{\"ok\":false,\"error\":\"GPIO 6-11 are reserved for internal flash and cannot be used\"}"); return;
                }
                if (parsedPin == (long)SAFEBOOT_BUTTON_PIN || parsedPin == (long)STATUS_LED_PIN || parsedPin == (long)CAN_ACTIVITY_LED_PIN) {
                    server.send(400, "application/json", "{\"ok\":false,\"error\":\"GPIO pin collides with a fixed system pin (Safe Boot button, status LED or CAN activity LED)\"}"); return;
                }
                effectivePins[i] = (uint8_t)parsedPin;
                pinSubmitted[i]  = true;
            } else {
                effectivePins[i] = pinFields[i].currentValue;
                pinSubmitted[i]  = false;
            }
        }
        // Reject duplicate GPIO assignments among the resulting (submitted + unchanged) CAN pin set
        for (int i = 0; i < 5; i++) {
            for (int j = i + 1; j < 5; j++) {
                if (effectivePins[i] == effectivePins[j]) {
                    server.send(400, "application/json", "{\"ok\":false,\"error\":\"Duplicate GPIO pin assigned to more than one CAN interface signal\"}"); return;
                }
            }
        }

        Preferences prefs;
        prefs.begin("hd_cfg", false);
        if (server.hasArg("node_name")) prefs.putString("node_name", server.arg("node_name"));
        if (server.hasArg("wifi_mode")) {
            String wm = server.arg("wifi_mode");
            prefs.putBool("ap_mode", (wm == "AP" || wm == "0"));
        }
        if (server.hasArg("ap_ssid")) prefs.putString("ap_ssid", server.arg("ap_ssid"));
        if (server.hasArg("ap_pass")) prefs.putString("ap_pass", server.arg("ap_pass"));
        if (server.hasArg("wifi_ssid")) prefs.putString("ssid", server.arg("wifi_ssid"));
        if (server.hasArg("wifi_pass")) prefs.putString("pass", server.arg("wifi_pass"));
        if (newBitrate) prefs.putUInt("bitrate", newBitrate);
        if (newCanChipType >= 0) prefs.putUChar("can_chip", (uint8_t)newCanChipType);
        if (pinSubmitted[0]) prefs.putUChar("can_tx_pin", effectivePins[0]);
        if (pinSubmitted[1]) prefs.putUChar("can_rx_pin", effectivePins[1]);
        if (pinSubmitted[2]) prefs.putUChar("tja_stb_pin", effectivePins[2]);
        if (pinSubmitted[3]) prefs.putUChar("tja_en_pin", effectivePins[3]);
        if (pinSubmitted[4]) prefs.putUChar("tja_err_pin", effectivePins[4]);
        prefs.end();
        if (adminPassSubmitted) {
            DeviceSecrets::setAdminPassword(server.arg("admin_pass"));
            WebAuth::revokeAll();
        }
        server.send(200, "application/json", "{\"ok\":true}");
        delay(300);
        ESP.restart();
    });

    auto handleSystemReboot = []() {
        Serial.println("[WEB] System Reboot requested via Web UI. Restarting ESP32...");
        server.send(200, "application/json", "{\"ok\":true}");
        delay(250);
        ESP.restart();
    };
    onApi("/api/reboot", HTTP_POST, handleSystemReboot);
    onApi("/api/system/reboot", HTTP_POST, handleSystemReboot);

    auto handleSystemSafeBoot = []() {
        Serial.println("[WEB] Safe Boot Recovery Mode requested via Web UI.");
        server.send(200, "application/json", "{\"ok\":true}");
        delay(200);
        SafeBoot::enableAndReboot();
    };
    onApi("/api/safeboot", HTTP_POST, handleSystemSafeBoot);
    onApi("/api/system/safeboot", HTTP_POST, handleSystemSafeBoot);

    auto handleSystemFactoryReset = []() {
        Serial.println("[WEB] Factory Reset requested via Web UI. Erasing NVS flash...");
        // Wipes all settings (and the admin password) but keeps the per-device password, so the
        // board is still reachable afterwards with the password printed on the serial console.
        DeviceSecrets::factoryResetNvsKeepDevicePassword();
        server.send(200, "application/json", "{\"ok\":true}");
        delay(300);
        ESP.restart();
    };
    onApi("/api/factory_reset", HTTP_POST, handleSystemFactoryReset);
    onApi("/api/system/factory_reset", HTTP_POST, handleSystemFactoryReset);
}

}  // namespace HdWeb
