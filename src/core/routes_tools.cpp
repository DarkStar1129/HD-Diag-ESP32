/**
 * ============================================================================
 * File     : src/core/routes_tools.cpp
 * Project  : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright: (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License  : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/core/config.h
 * ============================================================================
 * UI flags and settings toggles, DTC lookup, vehicle info, BCM key FOB / PIN,
 *             guided procedures (/api/proc/...) and raw UDS requests.
 * Moved out of web_server.cpp; registered from MainWebServer::init(). Shared web-server
 * state and helpers come from web_server_internal.h.
 * ============================================================================
 */
#include "web_server_internal.h"
#include "hd_dtc_db.h"      // lookupHDDtcDescription()

namespace HdWeb {

void registerToolRoutes() {
    // ------------------------------------------------------------------------
    // UI flags.
    //     GET  /api/flags                        -> { canlog_enabled, devtest_enabled }
    // ------------------------------------------------------------------------
    onApi("/api/flags", HTTP_GET, []() {
        char buf[160];
        snprintf(buf, sizeof(buf), "{\"canlog_enabled\":%s,\"devtest_enabled\":%s,\"units_mph\":%s}",
                 settings.canlog_enabled ? "true" : "false", settings.devtest_enabled ? "true" : "false",
                 settings.units_mph ? "true" : "false");
        server.send(200, "application/json", buf);
    });
    // DTC reference lookup: GET /api/dtc/lookup?code=P0107 -> { code, desc } from the 1,695-code DTC database.
    onApi("/api/dtc/lookup", HTTP_GET, []() {
        String code = server.arg("code");
        code.trim(); code.toUpperCase();
        const char *desc = lookupHDDtcDescription(code.c_str());
        char esc[160]; size_t q = 0;
        for (const char *p = desc; *p && q < sizeof(esc) - 2; p++) { if (*p == '"' || *p == '\\') esc[q++] = '\\'; esc[q++] = *p; }
        esc[q] = 0;
        char buf[256];
        snprintf(buf, sizeof(buf), "{\"ok\":true,\"code\":\"%s\",\"desc\":\"%s\"}", code.c_str(), esc);
        server.send(200, "application/json", buf);
    });
    // Vehicle info (read-only): odometer in km + miles (from the SPDO 0x0200 live block) and VIN (from the ECM).
    // GET /api/vehicle/info -> { ok, km, mi, vin }. No writes - odometer adjustment is intentionally not offered.
    onApi("/api/vehicle/info", HTTP_GET, []() {
        float km = -1.0f;
        GenInputs0200 gi;
        if (UdsHandler::readGenInputs0200Synchronous(HD_ECU_SPEEDO, gi, 700) && gi.valid)
            for (uint8_t i = 0; i < gi.count; i++)
                if (strcmp(GEN_KEYS[gi.key[i]], "odometer_km") == 0) { km = gi.value[i]; break; }
        char vinbuf[256]; vinbuf[0] = 0;
        EcuInfo::vinJson(HD_ECU_ECM, vinbuf, sizeof(vinbuf));
        char vin[24] = "";
        const char *p = strstr(vinbuf, "\"vin\":\"");
        if (p) { p += 7; uint8_t j = 0; while (*p && *p != '"' && j < sizeof(vin) - 1) vin[j++] = *p++; vin[j] = 0; }
        char buf[256]; int w = snprintf(buf, sizeof(buf), "{\"ok\":true,");
        if (km >= 0) w += snprintf(buf + w, sizeof(buf) - w, "\"km\":%.1f,\"mi\":%.1f,", (double)km, (double)(km * 0.621371f));
        else         w += snprintf(buf + w, sizeof(buf) - w, "\"km\":null,\"mi\":null,");
        snprintf(buf + w, sizeof(buf) - w, "\"vin\":\"%s\"}", vin);
        server.send(200, "application/json", buf);
    });
    // Read-only current FOB assignment from the BCM (0x7E2): keyless/FOB status (22 0203) and the stored
    // serial for each slot (2E 0178 <slot> selects the slot, 22 0170 reads its 12-byte "Serial Number Block
    // 1-6"). No Security Access and no programming - the slot-select is an unsecured write done before
    // unlocking. GET /api/bcm/fob_status -> { ok, status, fob1, fob2 } (hex).
    onApi("/api/bcm/fob_status", HTTP_GET, []() {
        UdsRawResult r;
        char status[48] = "", s0[40] = "", s1[40] = "";
        bool unlocked = false, conf0 = false, conf1 = false;
        uint8_t ses[2] = {0x10, 0x03}; UdsHandler::rawTransaction(HD_ECU_BCM, ses, 2, r, 400);
        uint8_t idq[3] = {0x22, 0xF1, 0xEA}; UdsHandler::rawTransaction(HD_ECU_BCM, idq, 3, r, 400);
        // The FOB serials read only AFTER a BCM unlock.
        // Retry the unlock for the flaky WiFi bridge; a 0x0000 seed needs no key (handled in bcmUnlockRetry).
        unlocked = bcmUnlockRetry(3);
        uint8_t q203[3] = {0x22, 0x02, 0x03}; if (UdsHandler::rawTransaction(HD_ECU_BCM, q203, 3, r, 600)) bcmPayloadHex(r, status, sizeof(status));
        bcmReadDidConfirmed(0x01, 0x70, s0, sizeof(s0), &conf0);   // FOB 1 (read 2-3x, confirm)
        bcmReadDidConfirmed(0x01, 0x73, s1, sizeof(s1), &conf1);   // FOB 2 (read 2-3x, confirm)
        uint8_t def[2] = {0x10, 0x01}; UdsHandler::rawTransaction(HD_ECU_BCM, def, 2, r, 300);
        char buf[260];
        snprintf(buf, sizeof(buf), "{\"ok\":true,\"unlocked\":%s,\"status\":\"%s\",\"fob1\":\"%s\",\"fob2\":\"%s\",\"conf1\":%s,\"conf2\":%s}",
                 unlocked ? "true" : "false", status, s0, s1, conf0 ? "true" : "false", conf1 ? "true" : "false");
        server.send(200, "application/json", buf);
    });
    // Assign one key FOB slot per call. POST /api/bcm/fob_write?s1=<hex>  (FOB 1, DID 0170) and/or
    // &s2=<hex> (FOB 2, DID 0173) - serials with no separators. Each slot given runs its OWN complete,
    // independent pass (own identification reads, own unlock, own write+activate block, own read-back) -
    // run as two full passes, one after the other, each with its own operator hand-off (confirm, place THIS
    // fob near the bike).
    // The web UI calls this once per FOB (fob1Assign() for a single FOB; fob2Assign() calls it twice, FOB 1
    // then FOB 2, each after its own confirm+place-FOB popups) so the operator sees the same step-by-step
    // flow for either card. Giving only s1 or only s2 writes just that slot - if a later pass fails, an
    // earlier one that already completed stays programmed.
    //   22 F1EF/F190/F1EA/F193            identification + security-code reads (compatibility check)
    //   27 01 / 27 02                      SecurityAccess unlock (BCM algorithm)
    //   2E 0178 00  -> 22 0178           clear FOB-programming flag, read back
    //   2E 0170/73 <12-byte serial>       write the slot's serial (FOB 1 = DID 0170, FOB 2 = DID 0173)
    //   22 0200                           status
    //   2F 31 01 01                       routine start
    //   2E 0178 01  -> 22 0178           set flag, read back
    //   2F 31 01 08 (FOB1) / 10 (FOB2)    ACTIVATE this FOB slot (the activation bits are cumulative)
    //   22 0203                           status
    //   2E 0178 00  -> 22 0178           finalize (clear the flag again)
    onApi("/api/bcm/fob_write", HTTP_POST, []() {
        String a1 = server.arg("s1"), a2 = server.arg("s2");
        uint8_t b1[12], b2[12];
        uint8_t n1 = a1.length() ? bcmHexToBytes(a1.c_str(), b1, sizeof(b1)) : 0;
        uint8_t n2 = a2.length() ? bcmHexToBytes(a2.c_str(), b2, sizeof(b2)) : 0;
        char buf[480];   // two 24-hex serials + the escaped message
        if ((a1.length() && !n1) || (a2.length() && !n2) || (!a1.length() && !a2.length())) {
            snprintf(buf, sizeof(buf), "{\"ok\":false,\"msg\":\"serial must be an even number of hex digits (up to 12 bytes)\"}");
            server.send(200, "application/json", buf); return;
        }
        UdsRawResult r;
        uint8_t ses[2] = {0x10, 0x03}; UdsHandler::rawTransaction(HD_ECU_BCM, ses, 2, r, 400);
        // Identification + security-code reads used for the FOB-model/market compatibility
        // check (step 9 of the procedure). Informational: a short/failed reply here does not block the
        // assignment (this firmware has no FOB-family database to check them against), matching how "Read ECU
        // information" treats any one slow/missing identifier.
        uint8_t qF1EF[3] = {0x22, 0xF1, 0xEF}; UdsHandler::rawTransaction(HD_ECU_ECM, qF1EF, 3, r, 400);   // ECM id
        uint8_t qF190[3] = {0x22, 0xF1, 0x90}; UdsHandler::rawTransaction(HD_ECU_BCM, qF190, 3, r, 400);   // VIN
        uint8_t qF1EA[3] = {0x22, 0xF1, 0xEA}; UdsHandler::rawTransaction(HD_ECU_BCM, qF1EA, 3, r, 400);   // BCM id
        uint8_t qF193[3] = {0x22, 0xF1, 0x93}; UdsHandler::rawTransaction(HD_ECU_BCM, qF193, 3, r, 400);   // security code
        if (!bcmUnlockRetry(3)) {
            uint8_t def[2] = {0x10, 0x01}; UdsHandler::rawTransaction(HD_ECU_BCM, def, 2, r, 300);
            snprintf(buf, sizeof(buf), "{\"ok\":false,\"msg\":\"BCM unlock failed - check the link and retry\"}");
            server.send(200, "application/json", buf); return;
        }
        bool w1 = false, w2 = false;
        // failMsg1/2 record WHICH step of the pass actually failed, so the response message can point at the
        // real cause instead of one generic line.
        char failMsg1[200] = "", failMsg2[200] = "";   // long enough for the full FOB-range hints
        // One FOB-slot pass: clear/read-back flag, write serial, status, routine start, set/read-back flag,
        // activate THIS slot (activateBit), status, finalize flag. didHi/didLo select DID 0170 (FOB 1) or
        // DID 0173 (FOB 2); activateBit is 0x08 for FOB 1, 0x10 for FOB 2 (cumulative).
        // IMPORTANT: a pass is only reported as successful if BOTH the serial write AND the ACTIVATE routine
        // (2F 31 01 nn) get a POSITIVE reply - earlier builds returned success as soon as the serial write
        // (2E 0170/0173) was accepted, ignoring the activate step's own result entirely. That let an
        // assignment report "assigned" even when the FOB was never actually near the antenna, because writing
        // the serial into NVRAM and activating the FOB's RF pairing are two separate UDS exchanges - the BCM
        // happily stores the serial bytes regardless of the FOB being present, but the ACTIVATE routine
        // (which is what actually performs/confirms the RF handshake - the FOB must stay within antenna
        // range through the activation step) can - and on real hardware did - come back negative
        // (NRC, most likely 0x22 "conditions not correct") when the FOB wasn't in range. That NRC is now
        // captured and is exactly what decides the real pass/fail result below.
        auto fobPass = [&](uint8_t didHi, uint8_t didLo, const uint8_t *serial, uint8_t serialLen, uint8_t activateBit,
                            char *failMsg, size_t failMsgLen) -> bool {
            uint8_t clrFlag[4] = {0x2E, 0x01, 0x78, 0x00}; UdsHandler::rawTransaction(HD_ECU_BCM, clrFlag, 4, r, 500);
            uint8_t rbFlag[3]  = {0x22, 0x01, 0x78}; UdsHandler::rawTransaction(HD_ECU_BCM, rbFlag, 3, r, 400);
            uint8_t cmd[3 + 12] = {0x2E, didHi, didLo}; memcpy(cmd + 3, serial, serialLen);
            UdsHandler::rawTransaction(HD_ECU_BCM, cmd, (uint8_t)(3 + serialLen), r, 700);
            bool wroteSerial = r.got_reply && r.positive;
            if (!wroteSerial) {
                if (r.got_reply) snprintf(failMsg, failMsgLen, "serial write rejected (NRC 0x%02X) - check the entered serial (24 hex digits)", r.nrc);
                else             snprintf(failMsg, failMsgLen, "serial write: no response from the BCM");
            }
            uint8_t status0200[3] = {0x22, 0x02, 0x00}; UdsHandler::rawTransaction(HD_ECU_BCM, status0200, 3, r, 400);
            uint8_t routineStart[4] = {0x2F, 0x31, 0x01, 0x01}; UdsHandler::rawTransaction(HD_ECU_BCM, routineStart, 4, r, 600);
            uint8_t setFlag[4] = {0x2E, 0x01, 0x78, 0x01}; UdsHandler::rawTransaction(HD_ECU_BCM, setFlag, 4, r, 500);
            UdsHandler::rawTransaction(HD_ECU_BCM, rbFlag, 3, r, 400);
            uint8_t activate[4] = {0x2F, 0x31, 0x01, activateBit};
            UdsHandler::rawTransaction(HD_ECU_BCM, activate, 4, r, 600);
            bool activateOk = r.got_reply && r.positive;
            if (wroteSerial && !activateOk) {
                if (r.got_reply) snprintf(failMsg, failMsgLen, "FOB activation rejected (NRC 0x%02X) - hold the FOB close to the motorcycle, within antenna range, through activation, and check its battery", r.nrc);
                else             snprintf(failMsg, failMsgLen, "FOB activation: no response from the BCM - hold the FOB close to the motorcycle, within antenna range, through activation");
                Serial.printf("[FOB] activate (2F 31 01 %02X) rejected/no reply, NRC 0x%02X\n", activateBit, r.nrc);
            }
            uint8_t status0203[3] = {0x22, 0x02, 0x03}; UdsHandler::rawTransaction(HD_ECU_BCM, status0203, 3, r, 400);
            UdsHandler::rawTransaction(HD_ECU_BCM, clrFlag, 4, r, 500);                 // finalize: clear the flag again
            UdsHandler::rawTransaction(HD_ECU_BCM, rbFlag, 3, r, 400);
            return wroteSerial && activateOk;
        };
        if (n1) w1 = fobPass(0x01, 0x70, b1, n1, 0x08, failMsg1, sizeof(failMsg1));     // FOB 1 pass (DID 0170, activate bit 08)
        if (n2) w2 = fobPass(0x01, 0x73, b2, n2, 0x10, failMsg2, sizeof(failMsg2));     // FOB 2 pass (DID 0173, activate bit 10)
        char s0[40] = "", s1[40] = ""; bool c0 = false, c1 = false;
        bcmReadDidConfirmed(0x01, 0x70, s0, sizeof(s0), &c0);                       // read back FOB 1
        bcmReadDidConfirmed(0x01, 0x73, s1, sizeof(s1), &c1);                       // read back FOB 2
        uint8_t def[2] = {0x10, 0x01}; UdsHandler::rawTransaction(HD_ECU_BCM, def, 2, r, 300);
        bool ok = (!n1 || w1) && (!n2 || w2);
        char msg[240];
        if (ok) {
            snprintf(msg, sizeof(msg), "New Key FOB was assigned");
        } else if (n1 && !w1 && failMsg1[0]) {
            snprintf(msg, sizeof(msg), "Programming FOB failed - %s", failMsg1);
        } else if (n2 && !w2 && failMsg2[0]) {
            snprintf(msg, sizeof(msg), "Programming FOB failed - %s", failMsg2);
        } else {
            snprintf(msg, sizeof(msg), "Programming FOB failed - check the read-back value, FOB range, and that it is close to the motorcycle");
        }
        char msgEsc[260]; jsonEscapeInto(msgEsc, sizeof(msgEsc), msg);
        snprintf(buf, sizeof(buf),
                 "{\"ok\":%s,\"fob1\":\"%s\",\"fob2\":\"%s\",\"conf1\":%s,\"conf2\":%s,\"msg\":\"%s\"}",
                 ok ? "true" : "false", s0, s1, c0 ? "true" : "false", c1 ? "true" : "false", msgEsc);
        server.send(200, "application/json", buf);
    });
    // Read the current 5-digit anti-theft PIN from the BCM (0x7E2, DID 0141). Unlocks only if the module
    // asks for it (a 0x0000 seed means no unlock - the key is NOT sent). GET /api/bcm/pin_read -> { ok, pin }.
    onApi("/api/bcm/pin_read", HTTP_GET, []() {
        UdsRawResult r; char pin[16] = ""; bool unlocked = false, conf = false;
        uint8_t ses[2] = {0x10, 0x03}; UdsHandler::rawTransaction(HD_ECU_BCM, ses, 2, r, 400);
        uint8_t idq[3] = {0x22, 0xF1, 0xEA}; UdsHandler::rawTransaction(HD_ECU_BCM, idq, 3, r, 400);
        unlocked = bcmUnlockRetry(3);                  // retry the unlock for the flaky bridge (0x0000 seed = no key)
        // DID 0141 payload = 5 PIN digit-bytes. Read it the reliable way (up to 6 tries, accept on 2 agreeing)
        // and decode from the confirmed hex string, so a single dropped frame no longer shows a read error.
        char hex[40] = "";
        bcmReadDidConfirmed(0x01, 0x41, hex, sizeof(hex), &conf);
        size_t q = 0;
        for (size_t i = 0; hex[i] && hex[i + 1] && q + 1 < sizeof(pin) && q < 5; i += 2) {
            auto nib = [](char c) -> int { return (c >= '0' && c <= '9') ? c - '0' : (c >= 'A' && c <= 'F') ? c - 'A' + 10 : (c >= 'a' && c <= 'f') ? c - 'a' + 10 : -1; };
            int hi = nib(hex[i]), lo = nib(hex[i + 1]);
            uint8_t b = (uint8_t)((hi < 0 ? 0 : hi) << 4 | (lo < 0 ? 0 : lo));
            pin[q++] = (b <= 9) ? (char)('0' + b) : ((b >= 0x20 && b < 0x7F) ? (char)b : '?');
        }
        pin[q] = 0;
        uint8_t def[2] = {0x10, 0x01}; UdsHandler::rawTransaction(HD_ECU_BCM, def, 2, r, 300);
        char buf[96];
        snprintf(buf, sizeof(buf), "{\"ok\":true,\"unlocked\":%s,\"conf\":%s,\"pin\":\"%s\"}",
                 unlocked ? "true" : "false", conf ? "true" : "false", pin);
        server.send(200, "application/json", buf);
    });
    // Generic guided-procedure engine (shared by every module's interactive special functions).
    //   POST /api/proc/start?id=<procId>                 -> open + advance to the first prompt
    //   POST /api/proc/step?answer=<0|1>&input=<hex/str> -> advance one operator step
    //   POST /api/proc/abort                             -> stop + return the module to default session
    onApi("/api/proc/start", HTTP_POST, []() {
        char *buf = g_apiBufSmall;
        MainWebServer::setLiveStream0200(false);
        ProcRunner::start(ProcRunner::find(server.arg("id").c_str()), buf, sizeof(g_apiBufSmall));
        server.send(200, "application/json", buf);
    });
    onApi("/api/proc/step", HTTP_POST, []() {
        char *buf = g_apiBufSmall;
        int answer = server.hasArg("answer") ? server.arg("answer").toInt() : 1;
        String input = server.arg("input");
        ProcRunner::step(answer, input.length() ? input.c_str() : nullptr, buf, sizeof(g_apiBufSmall));
        server.send(200, "application/json", buf);
    });
    onApi("/api/proc/abort", HTTP_POST, []() {
        char *buf = g_apiBufSmall;
        ProcRunner::abort("operator stop", buf, sizeof(g_apiBufSmall));
        server.send(200, "application/json", buf);
    });
    // Live master-cylinder pressure for the pressure gate / on-screen readout (polled while a popup waits).
    onApi("/api/proc/live", HTTP_GET, []() {
        char *buf = g_apiBufSmall;
        ProcRunner::liveJson(buf, sizeof(g_apiBufSmall));
        server.send(200, "application/json", buf);
    });
    // Display units: POST /api/settings/units?mph=1|0 -> mph + miles, or km/h + km (default). Saved to NVS.
    onApi("/api/settings/units", HTTP_POST, []() {
        const bool mph = (server.arg("mph") == "1" || server.arg("mph") == "true");
        settings.units_mph = mph;
        Preferences prefs;
        prefs.begin("hd_cfg", false);
        prefs.putBool("units_mph", mph);
        prefs.end();
        char buf[64];
        snprintf(buf, sizeof(buf), "{\"ok\":true,\"units_mph\":%s}", mph ? "true" : "false");
        server.send(200, "application/json", buf);
    });
    onApi("/api/settings/canlog", HTTP_POST, []() {
        bool en = (server.arg("enabled") == "1" || server.arg("enabled") == "true");
        settings.canlog_enabled = en;
        Preferences prefs;
        prefs.begin("hd_cfg", false);
        prefs.putBool("canlog_en", en);
        prefs.end();
        char buf[64];
        snprintf(buf, sizeof(buf), "{\"ok\":true,\"canlog_enabled\":%s}", en ? "true" : "false");
        server.send(200, "application/json", buf);
    });
    // Developer test mode: shows "Continue (debug)" on guided-procedure brake-pressure gates (ABS bleed
    // press/release/pumpwait) so the operator can skip the live pressure check. Off by default, persisted to
    // NVS like every other UI flag here, so a factory NVS reset also clears it back to off.
    onApi("/api/settings/devtest", HTTP_POST, []() {
        bool en = (server.arg("enabled") == "1" || server.arg("enabled") == "true");
        settings.devtest_enabled = en;
        Preferences prefs;
        prefs.begin("hd_cfg", false);
        prefs.putBool("devtest_en", en);
        prefs.end();
        char buf[64];
        snprintf(buf, sizeof(buf), "{\"ok\":true,\"devtest_enabled\":%s}", en ? "true" : "false");
        server.send(200, "application/json", buf);
    });
    onApi("/api/uds/special", HTTP_POST, []() {
        uint32_t target_id = settings.active_module_id != 0 ? settings.active_module_id : 0x7E0;
        char json[380];
        snprintf(
            json,
            sizeof(json),
            "{\"ok\":true,\"operation\":\"Special Functions\",\"module_id\":\"0x%03lX\",\"module_name\":\"%s\","
            "\"status\":\"Placeholder\",\"message\":\"Special Functions interface ready. HD key fob pairing, ABS brake bleed, and calibration routines will be integrated in future release.\"}",
            target_id,
            lookupModuleName(target_id)
        );
        server.send(200, "application/json", json);
    });

    // ------------------------------------------------------------------------
    // 9. Standard Custom UDS Execution & Direct Query
    // ------------------------------------------------------------------------
    onApi("/api/uds", HTTP_POST, []() {
        // Numbers accept decimal or 0x-prefixed hex (strtoul base 0); all fields are range-checked.
        auto argU = [](const char *name, unsigned long def) -> unsigned long {
            if (!server.hasArg(name)) return def;
            String v = server.arg(name);
            v.trim();
            if (v.length() == 0) return def;
            char *end = nullptr;
            unsigned long r = strtoul(v.c_str(), &end, 0);
            return (end == v.c_str()) ? def : r;
        };
        unsigned long target_id = argU("target_id", settings.active_module_id != 0 ? settings.active_module_id : 0x7E0);
        unsigned long sid       = argU("sid", 0x22);
        unsigned long sub       = argU("sub", 0xF1);
        unsigned long did_low   = argU("did_low", 0xEF);
        String        raw       = server.hasArg("raw") ? server.arg("raw") : "";

        if (live_stream_0200_enabled) {
            server.send(409, "application/json", "{\"tx_ok\":false,\"error\":\"live DID 0200 stream active - stop it first\"}");
            return;
        }

        if (target_id < HD_MIN_DIAG_ID || target_id > 0x7FF || sid > 0xFF || sub > 0xFF || did_low > 0xFF || raw.length() > 48) {
            server.send(400, "application/json", "{\"tx_ok\":false,\"error\":\"invalid parameter\"}");
            return;
        }

        bool tx_ok = UdsHandler::sendDiagnosticRequest((uint32_t)target_id, (uint8_t)sid, (uint8_t)sub, (uint8_t)did_low, raw.c_str());
        server.send(200, "application/json", tx_ok ? "{\"tx_ok\":true}" : "{\"tx_ok\":false}");
    });

    onApi("/api/uds/result", HTTP_GET, []() {
        static char s_asciiEsc[400];
        static char s_decodedEsc[400];
        static char s_resultJson[1100];
        UdsPendingTransaction pendingTransaction = UdsHandler::getLatestResult();
        char hexData[32] = {0};
        if (pendingTransaction.completed) {
            char *p = hexData;
            for (uint8_t i = 0; i < pendingTransaction.rx_dlc && i < 8; i++) {
                p += sprintf(p, i == 0 ? "%02X" : " %02X", pendingTransaction.rx_data[i]);
            }
        }
        jsonEscapeInto(s_asciiEsc, sizeof(s_asciiEsc), pendingTransaction.ascii_payload);
        jsonEscapeInto(s_decodedEsc, sizeof(s_decodedEsc), pendingTransaction.decoded);
        snprintf(
            s_resultJson,
            sizeof(s_resultJson),
            "{\"pending\":%s,\"completed\":%s,\"is_negative\":%s,\"rx_id\":\"0x%03X\",\"elapsed_ms\":%u,\"data\":\"%s\",\"ascii\":\"%s\",\"decoded\":\"%s\"}",
            pendingTransaction.pending ? "true" : "false",
            pendingTransaction.completed ? "true" : "false",
            pendingTransaction.is_negative ? "true" : "false",
            (unsigned)pendingTransaction.rx_id,
            (unsigned)pendingTransaction.elapsed_ms,
            hexData,
            s_asciiEsc,
            s_decodedEsc
        );
        server.send(200, "application/json", s_resultJson);
    });
}

}  // namespace HdWeb
