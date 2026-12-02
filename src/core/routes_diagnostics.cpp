/**
 * ============================================================================
 * File     : src/core/routes_diagnostics.cpp
 * Project  : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright: (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License  : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/core/config.h
 * ============================================================================
 * Diagnostic routes: single DID reads, ECU identification, module search and DTC scan,
 *             read/clear DTCs, and live module inputs (DID 0x0200).
 * Moved out of web_server.cpp; registered from MainWebServer::init(). Shared web-server
 * state and helpers come from web_server_internal.h.
 * ============================================================================
 */
#include "web_server_internal.h"

namespace HdWeb {

void registerDiagnosticRoutes() {
    // ------------------------------------------------------------------------
    // 5. POST /api/uds/read_did - Single Synchronous DID Query (with auto-retry)
    // ------------------------------------------------------------------------
    auto handleReadSingleDid = []() {
        uint32_t target_id = settings.active_module_id != 0 ? settings.active_module_id : 0x7E0;
        if (server.hasArg("id")) {
            String moduleIdArgText = server.arg("id");
            moduleIdArgText.trim();
            if (moduleIdArgText.startsWith("0x") || moduleIdArgText.startsWith("0X")) {
                target_id = (uint32_t)strtoul(moduleIdArgText.c_str(), nullptr, 16);
            } else {
                target_id = (uint32_t)moduleIdArgText.toInt();
            }
        }

        uint16_t did = HD_DID_VIN;
        if (server.hasArg("did")) {
            String didArg = server.arg("did");
            didArg.trim();
            if (didArg.startsWith("0x") || didArg.startsWith("0X")) {
                did = (uint16_t)strtoul(didArg.c_str(), nullptr, 16);
            } else {
                did = (uint16_t)didArg.toInt();
            }
        }

        Serial.printf("[WEB] POST /api/uds/read_did -> Target ECU: 0x%03lX, DID: 0x%04X\n", target_id, did);

        // If requesting DID 0x0200 (Read Module Inputs) for ABS (0x7E1), BCM (0x7E2), or ECM (0x7E0), parse & broadcast via WebSocket
        if (did == HD_DID_ECM_LIVE_INPUTS) {
            if (target_id == HD_ECU_ABS) {
                bool gotAbs = UdsHandler::readAbsInputs0200Synchronous(target_id, s_web_abs_inputs, 650);
                if (gotAbs) {
                    MainWebServer::broadcastAbsInputs0200(s_web_abs_inputs);
                    MainWebServer::serializeAbsInputs0200Json(s_web_abs_inputs, s_http_abs_json, sizeof(s_http_abs_json), true);
                    server.send(200, "application/json", s_http_abs_json);
                    return;
                }
                server.send(200, "application/json", "{\"ok\":false,\"no_reply\":true,\"module\":\"abs\",\"did\":\"0200\",\"error\":\"No ECU Response\"}");
                return;
            }
            if (target_id == HD_ECU_BCM) {
                bool gotBcm = UdsHandler::readBcmInputs0200Synchronous(target_id, s_web_bcm_inputs, 650);
                if (gotBcm) {
                    MainWebServer::broadcastBcmInputs0200(s_web_bcm_inputs);
                    MainWebServer::serializeBcmInputs0200Json(s_web_bcm_inputs, s_http_bcm_json, sizeof(s_http_bcm_json), true);
                    server.send(200, "application/json", s_http_bcm_json);
                    return;
                }
                server.send(200, "application/json", "{\"ok\":false,\"no_reply\":true,\"module\":\"bcm\",\"did\":\"0200\",\"error\":\"No ECU Response\"}");
                return;
            }

            if (findGenModule(target_id)) {
                if (UdsHandler::readGenInputs0200Synchronous(target_id, s_web_gen_inputs, 650)) {
                    MainWebServer::broadcastGenInputs0200(s_web_gen_inputs);
                    MainWebServer::serializeGenInputs0200Json(s_web_gen_inputs, s_http_gen_json, sizeof(s_http_gen_json), true);
                    server.send(200, "application/json", s_http_gen_json);
                } else {
                    server.send(200, "application/json", "{\"ok\":false,\"no_reply\":true,\"did\":\"0200\",\"error\":\"No ECU Response\"}");
                }
                return;
            }

            bool got0200 = UdsHandler::readEcmInputs0200Synchronous(target_id, s_web_ecm_inputs, 650);
            if (got0200) {
                MainWebServer::broadcastEcmInputs0200(s_web_ecm_inputs);
                MainWebServer::serializeEcmInputs0200Json(s_web_ecm_inputs, s_http_ecm_json, sizeof(s_http_ecm_json), true);
                server.send(200, "application/json", s_http_ecm_json);
                return;
            }
            server.send(200, "application/json", "{\"ok\":false,\"no_reply\":true,\"module\":\"ecm\",\"did\":\"0200\",\"error\":\"No ECU Response\"}");
            return;
        }

        char readValue[48] = {0};
        UdsHandler::setDiagnosticSequenceActive(true);
        bool got = UdsHandler::readDidSynchronous(target_id, did, readValue, sizeof(readValue), 600);
        UdsHandler::setDiagnosticSequenceActive(false);

        char json[256];
        snprintf(
            json,
            sizeof(json),
            "{\"ok\":true,\"module_id\":\"0x%03lX\",\"module_name\":\"%s\",\"did\":\"0x%04X\",\"got\":%s,\"value\":\"%s\"}",
            target_id,
            lookupModuleName(target_id),
            did,
            got ? "true" : "false",
            got ? readValue : "N/A (No ECU Response)"
        );
        server.send(200, "application/json", json);
    };
    onApi("/api/uds/read_did", HTTP_POST, handleReadSingleDid);
    // ------------------------------------------------------------------------
    // Read ECU Information (database driven, see ecu_info.h)
    //     POST /api/ecu/info/plan?id=0x7E2          -> item list chosen from the module identification string
    //     POST /api/ecu/info/item?id=0x7E2&i=<n>    -> read + decode one item
    // ------------------------------------------------------------------------
    auto ecuInfoModuleId = []() -> uint32_t {
        uint32_t moduleId = settings.active_module_id != 0 ? settings.active_module_id : 0x7E0;
        if (server.hasArg("id")) {
            String a = server.arg("id");
            a.trim();
            moduleId = (a.startsWith("0x") || a.startsWith("0X")) ? (uint32_t)strtoul(a.c_str(), nullptr, 16) : (uint32_t)a.toInt();
        }
        return moduleId;
    };
    onApi("/api/ecu/info/plan", HTTP_POST, [ecuInfoModuleId]() {
        char *responseBuffer = g_apiBufMed;
        MainWebServer::setLiveStream0200(false);
        EcuInfo::plan(ecuInfoModuleId(), responseBuffer, sizeof(g_apiBufMed));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecu/vin", HTTP_POST, [ecuInfoModuleId]() {
        char *responseBuffer = g_apiBufSmall;
        EcuInfo::vinJson(ecuInfoModuleId(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecu/info/item", HTTP_POST, [ecuInfoModuleId]() {
        char *responseBuffer = g_apiBufSmall;
        int itemIndex = server.hasArg("i") ? server.arg("i").toInt() : 0;
        EcuInfo::item(ecuInfoModuleId(), (uint8_t)(itemIndex < 0 ? 0 : itemIndex), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });

    onApi("/api/uds/read_did", HTTP_GET, handleReadSingleDid);

    // ------------------------------------------------------------------------
    // 5.2 POST /api/uds/ecu_info - Sequential DID Query: 0xF1EF, 0xF1EA, 0xF1ED, 0xF1EE
    // ------------------------------------------------------------------------
    onApi("/api/uds/ecu_info", HTTP_POST, []() {
        uint32_t target_id = settings.active_module_id != 0 ? settings.active_module_id : 0x7E0;
        if (server.hasArg("id")) {
            String moduleIdArgText = server.arg("id");
            moduleIdArgText.trim();
            if (moduleIdArgText.startsWith("0x") || moduleIdArgText.startsWith("0X")) {
                target_id = (uint32_t)strtoul(moduleIdArgText.c_str(), nullptr, 16);
            } else {
                target_id = (uint32_t)moduleIdArgText.toInt();
            }
        }

        Serial.printf("[WEB] POST /api/uds/ecu_info -> Reading all 4 DIDs from ECU 0x%03lX\n", target_id);

        char vin[48] = {0};
        char parts[48] = {0};
        char calib[48] = {0};
        char homol[48] = {0};

        // Hold diagnostic sequence lock across all 4 DID reads so background TesterPresent (0x3E) never collides
        UdsHandler::setDiagnosticSequenceActive(true);

        bool gotVin   = UdsHandler::readDidSynchronous(target_id, HD_DID_VIN, vin, sizeof(vin), 600);
        delay(60);
        bool gotParts = UdsHandler::readDidSynchronous(target_id, HD_DID_PARTS_NUMBER, parts, sizeof(parts), 600);
        delay(60);
        bool gotCalib = UdsHandler::readDidSynchronous(target_id, HD_DID_CALIBRATION_F193, calib, sizeof(calib), 600);
        if (!gotCalib) {
            delay(40);
            gotCalib = UdsHandler::readDidSynchronous(target_id, HD_DID_CALIBRATION_ID, calib, sizeof(calib), 600);
        }
        if (gotCalib) {
            if (target_id == HD_ECU_ECM) UdsHandler::identifyEcuFamily(calib);
            else if (target_id == HD_ECU_ABS) UdsHandler::identifyAbsFamily(calib);
            else if (target_id == HD_ECU_BCM) UdsHandler::identifyBcmFamily(calib);
            else if (findGenModule(target_id)) UdsHandler::identifyGenLayout(target_id, calib);
        }
        delay(60);
        bool gotHomol = UdsHandler::readDidSynchronous(target_id, HD_DID_HOMOLOGATION_ID, homol, sizeof(homol), 600);

        UdsHandler::setDiagnosticSequenceActive(false);

        char json[512];
        snprintf(
            json,
            sizeof(json),
            "{\"ok\":true,\"module_id\":\"0x%03lX\",\"module_name\":\"%s\","
            "\"vin\":\"%s\",\"parts_number\":\"%s\",\"calibration_id\":\"%s\",\"homologation_id\":\"%s\","
            "\"status\":{\"vin\":%s,\"parts\":%s,\"calibration\":%s,\"homologation\":%s}}",
            target_id,
            lookupModuleName(target_id),
            gotVin ? vin : "N/A (No ECU Response)",
            gotParts ? parts : "N/A (No ECU Response)",
            gotCalib ? calib : "N/A (No ECU Response)",
            gotHomol ? homol : "N/A (No ECU Response)",
            gotVin ? "true" : "false",
            gotParts ? "true" : "false",
            gotCalib ? "true" : "false",
            gotHomol ? "true" : "false"
        );
        server.send(200, "application/json", json);
    });

    // ------------------------------------------------------------------------
    // 5.5 POST /api/uds/search_modules - Broadcast TesterPresent (0x7DF) Scan
    // ------------------------------------------------------------------------
    onApi("/api/uds/search_modules", HTTP_POST, []() {
        Serial.println("[WEB] POST /api/uds/search_modules -> Initiating 4000 ms CAN broadcast scan (0x7DF)");
        uint32_t detectedModuleIds[16] = {0};
        uint8_t count = 0;
        // Wait up to 4 seconds (4000 ms) for all modules to reply - some ECUs answer late.
        UdsHandler::searchModulesSynchronous(detectedModuleIds, 16, &count, 2000);

        // Sort detected modules strictly in ascending order of their ID address
        for (uint8_t i = 0; i < count; i++) {
            for (uint8_t j = i + 1; j < count; j++) {
                if (detectedModuleIds[j] < detectedModuleIds[i]) {
                    uint32_t swapTemp = detectedModuleIds[i];
                    detectedModuleIds[i] = detectedModuleIds[j];
                    detectedModuleIds[j] = swapTemp;
                }
            }
        }

        String json;
        json.reserve(count * 150 + 64);
        json = "{\"ok\":true,\"count\":" + String(count) + ",\"modules\":[";
        for (uint8_t i = 0; i < count; i++) {
            uint32_t moduleId = detectedModuleIds[i];
            char moduleIdHex[10];
            char responseIdHex[10];
            snprintf(moduleIdHex, sizeof(moduleIdHex), "0x%03lX", moduleId);
            snprintf(responseIdHex, sizeof(responseIdHex), "0x%03lX", moduleId + 8);

            const char *acronym = "";
            String moduleDescriptionText = "";
            bool isPrimary = false;
            if (moduleId == HD_ECU_ECM) { acronym = "ECM"; moduleDescriptionText = "ECM (Engine Control Module)"; isPrimary = true; }
            else if (moduleId == HD_ECU_ABS) { acronym = "ABS"; moduleDescriptionText = "ABS (Anti-lock Braking System)"; isPrimary = true; }
            else if (moduleId == HD_ECU_BCM) { acronym = "BCM"; moduleDescriptionText = "BCM (Body Control Module)"; isPrimary = true; }
            else if (moduleId == HD_ECU_LHC) { acronym = "LHC"; moduleDescriptionText = "LHC (Left Hand Controls)"; isPrimary = true; }
            else if (moduleId == HD_ECU_RHC) { acronym = "RHC"; moduleDescriptionText = "RHC (Right Hand Controls)"; isPrimary = true; }
            else if (moduleId == HD_ECU_RADIO) { acronym = "RAD"; moduleDescriptionText = "RAD (Radio / Infotainment Module)"; isPrimary = true; }
            else if (moduleId == HD_ECU_SPEEDO) { acronym = "SPDO"; moduleDescriptionText = "SPDO (Speedometer Module)"; isPrimary = true; }
            else if (moduleId == HD_ECU_SCM) { acronym = "SCM"; moduleDescriptionText = "SCM (Security Control Module)"; isPrimary = true; }
            else if (moduleId == HD_ECU_EHCU) { acronym = "EHCU"; moduleDescriptionText = "EHCU (Electro-Hydraulic Control Unit)"; isPrimary = true; }
            else {
                moduleDescriptionText = moduleIdHex;
            }

            if (i > 0) json += ",";
            json += "{\"id\":" + String(moduleId) + ",\"id_hex\":\"" + String(moduleIdHex) + "\",";
            json += "\"acronym\":\"" + String(acronym) + "\",";
            json += "\"description\":\"" + moduleDescriptionText + "\",";
            json += "\"name\":\"" + moduleDescriptionText + "\",";
            json += "\"is_primary\":" + String(isPrimary ? "true" : "false") + ",";
            json += "\"response_id\":\"" + String(responseIdHex) + "\"}";
        }
        json += "]}";
        server.send(200, "application/json", json);
    });

    // ------------------------------------------------------------------------
    // 5.6 POST /api/uds/scan_all_dtc - Single-Button Broadcast Discovery + DTC Scan
    //     Detects all responding HD ECUs (0x7DF) and reads DTC count (0x19) for each
    // ------------------------------------------------------------------------
    onApi("/api/uds/scan_all_dtc", HTTP_POST, []() {
        Serial.println("[WEB] POST /api/uds/scan_all_dtc -> Detecting responding modules (0x7DF) and scanning DTCs (0x19)...");
        UdsHandler::setDiagnosticSequenceActive(true);

        uint32_t detectedModuleIds[16] = {0};
        uint8_t count = 0;
        UdsHandler::searchModulesSynchronous(detectedModuleIds, 16, &count, 2000);   // 2 s

        for (uint8_t i = 0; i < count; i++) {
            for (uint8_t j = i + 1; j < count; j++) {
                if (detectedModuleIds[j] < detectedModuleIds[i]) {
                    uint32_t swapTemp = detectedModuleIds[i];
                    detectedModuleIds[i] = detectedModuleIds[j];
                    detectedModuleIds[j] = swapTemp;
                }
            }
        }

        uint16_t totalDtcCount = 0;
        String json;
        json.reserve(count * 150 + 64);
        json = "{\"ok\":true,\"count\":" + String(count) + ",\"modules\":[";
        for (uint8_t i = 0; i < count; i++) {
            uint32_t moduleId = detectedModuleIds[i];
            delay(50);
            uint8_t dtcCount = 0;
            bool responded = UdsHandler::readDtcSynchronous(moduleId, s_web_dtcs, WEB_MAX_DTCS, &dtcCount, 1200);
            if (!responded) dtcCount = 0;
            totalDtcCount += dtcCount;

            char moduleIdHex[10];
            char responseIdHex[10];
            snprintf(moduleIdHex, sizeof(moduleIdHex), "0x%03lX", moduleId);
            snprintf(responseIdHex, sizeof(responseIdHex), "0x%03lX", moduleId + 8);

            const char *acronym = "";
            String moduleDescriptionText = "";
            bool isPrimary = false;
            if (moduleId == HD_ECU_ECM) { acronym = "ECM"; moduleDescriptionText = "ECM (Engine Control Module)"; isPrimary = true; }
            else if (moduleId == HD_ECU_ABS) { acronym = "ABS"; moduleDescriptionText = "ABS (Anti-lock Braking System)"; isPrimary = true; }
            else if (moduleId == HD_ECU_BCM) { acronym = "BCM"; moduleDescriptionText = "BCM (Body Control Module)"; isPrimary = true; }
            else if (moduleId == HD_ECU_LHC) { acronym = "LHC"; moduleDescriptionText = "LHC (Left Hand Controls)"; isPrimary = true; }
            else if (moduleId == HD_ECU_RHC) { acronym = "RHC"; moduleDescriptionText = "RHC (Right Hand Controls)"; isPrimary = true; }
            else if (moduleId == HD_ECU_RADIO) { acronym = "RAD"; moduleDescriptionText = "RAD (Radio / Infotainment Module)"; isPrimary = true; }
            else if (moduleId == HD_ECU_SPEEDO) { acronym = "SPDO"; moduleDescriptionText = "SPDO (Speedometer Module)"; isPrimary = true; }
            else if (moduleId == HD_ECU_SCM) { acronym = "SCM"; moduleDescriptionText = "SCM (Security Control Module)"; isPrimary = true; }
            else if (moduleId == HD_ECU_EHCU) { acronym = "EHCU"; moduleDescriptionText = "EHCU (Electro-Hydraulic Control Unit)"; isPrimary = true; }
            else {
                moduleDescriptionText = moduleIdHex;
            }

            if (i > 0) json += ",";
            json += "{\"id\":" + String(moduleId) + ",\"id_hex\":\"" + String(moduleIdHex) + "\",";
            json += "\"acronym\":\"" + String(acronym) + "\",";
            json += "\"description\":\"" + moduleDescriptionText + "\",";
            json += "\"name\":\"" + moduleDescriptionText + "\",";
            json += "\"is_primary\":" + String(isPrimary ? "true" : "false") + ",";
            json += "\"response_id\":\"" + String(responseIdHex) + "\",";
            json += "\"dtc_count\":" + String(dtcCount) + "}";
        }
        json += "],\"total_dtcs\":" + String(totalDtcCount) + "}";

        UdsHandler::setDiagnosticSequenceActive(false);
        server.send(200, "application/json", json);
    });

    // ------------------------------------------------------------------------
    // 6. POST /api/uds/read_dtc - Read Diagnostic Trouble Codes (Service 0x19)
    // ------------------------------------------------------------------------
    onApi("/api/uds/read_dtc", HTTP_POST, []() {
        uint32_t target_id = settings.active_module_id != 0 ? settings.active_module_id : 0x7E0;
        if (server.hasArg("id")) {
            String moduleIdArgText = server.arg("id");
            if (moduleIdArgText.startsWith("0x") || moduleIdArgText.startsWith("0X")) {
                target_id = (uint32_t)strtoul(moduleIdArgText.c_str(), nullptr, 16);
            } else {
                target_id = (uint32_t)moduleIdArgText.toInt();
            }
        }

        Serial.printf("[WEB] POST /api/uds/read_dtc -> Reading DTCs from ECU 0x%03lX\n", target_id);

        uint8_t count = 0;
        bool responded = UdsHandler::readDtcSynchronous(target_id, s_web_dtcs, WEB_MAX_DTCS, &count, 1200);

        char modHex[10];
        snprintf(modHex, sizeof(modHex), "0x%03lX", target_id);

        if (!responded) {
            String json = "{\"ok\":false,\"no_reply\":true,\"module_id\":\"" + String(modHex) + "\",";
            json += "\"module_name\":\"" + String(lookupModuleName(target_id)) + "\",";
            json += "\"error\":\"No ECU Response\",\"message\":\"No reply received from module on CAN bus.\"}";
            server.send(200, "application/json", json);
            return;
        }

        String json;
        json.reserve(count * 180 + 160);
        json = "{\"ok\":true,\"module_id\":\"" + String(modHex) + "\",";
        json += "\"module_name\":\"" + String(lookupModuleName(target_id)) + "\",";
        json += "\"count\":" + String(count) + ",\"list_full\":" + String(count >= WEB_MAX_DTCS ? "true" : "false") + ",\"dtcs\":[";

        for (uint8_t i = 0; i < count; i++) {
            if (i > 0) json += ",";
            json += "{\"code\":\"" + String(s_web_dtcs[i].code) + "\",";
            json += "\"raw_hex\":\"" + String(s_web_dtcs[i].raw_hex) + "\",";
            json += "\"status_byte\":" + String(s_web_dtcs[i].status_byte) + ",";
            json += "\"status_desc\":\"" + String(s_web_dtcs[i].status_desc) + "\",";
            json += "\"description\":\"" + String(s_web_dtcs[i].description) + "\"}";
        }
        json += "],\"message\":\"" + String(count > 0 ? "Fault codes detected in ECU memory." : "No fault codes stored in module memory.") + "\"}";
        server.send(200, "application/json", json);
    });

    // ------------------------------------------------------------------------
    // 7. POST /api/uds/clear_dtc - Clear Diagnostic Trouble Codes (Service 0x14)
    // ------------------------------------------------------------------------
    onApi("/api/uds/clear_dtc", HTTP_POST, []() {
        uint32_t target_id = settings.active_module_id != 0 ? settings.active_module_id : 0x7E0;
        if (server.hasArg("id")) {
            String moduleIdArgText = server.arg("id");
            if (moduleIdArgText.startsWith("0x") || moduleIdArgText.startsWith("0X")) {
                target_id = (uint32_t)strtoul(moduleIdArgText.c_str(), nullptr, 16);
            } else {
                target_id = (uint32_t)moduleIdArgText.toInt();
            }
        }

        Serial.printf("[WEB] POST /api/uds/clear_dtc -> Clearing DTCs on ECU 0x%03lX\n", target_id);

        bool cleared = UdsHandler::clearDtcSynchronous(target_id, 1000);

        char modHex[10];
        snprintf(modHex, sizeof(modHex), "0x%03lX", target_id);

        if (!cleared) {
            String json = "{\"ok\":false,\"no_reply\":true,\"module_id\":\"" + String(modHex) + "\",";
            json += "\"module_name\":\"" + String(lookupModuleName(target_id)) + "\",";
            json += "\"error\":\"No ECU Response\",\"message\":\"No reply received or negative response from module on CAN bus.\"}";
            server.send(200, "application/json", json);
            return;
        }

        char json[256];
        snprintf(
            json,
            sizeof(json),
            "{\"ok\":true,\"module_id\":\"0x%03lX\",\"module_name\":\"%s\",\"cleared\":true,\"message\":\"Clear DTC command (Service 0x14) acknowledged by ECU.\"}",
            target_id,
            lookupModuleName(target_id)
        );
        server.send(200, "application/json", json);
    });

    // ------------------------------------------------------------------------
    // 8. Read Module Inputs (DID 0x0200 - ECM 0x7E0 [41 Params], ABS 0x7E1 [13 Params], BCM 0x7E2 [12 Params])
    // ------------------------------------------------------------------------
    auto handleReadModuleInputs = []() {
        uint32_t target_id = settings.active_module_id != 0 ? settings.active_module_id : HD_ECU_ECM;
        bool hasExplicitId = false;
        if (server.hasArg("id")) {
            String moduleIdArgText = server.arg("id");
            moduleIdArgText.trim();
            if (moduleIdArgText.length() > 0) {
                if (moduleIdArgText.startsWith("0x") || moduleIdArgText.startsWith("0X")) {
                    target_id = (uint32_t)strtoul(moduleIdArgText.c_str(), nullptr, 16);
                } else {
                    target_id = (uint32_t)moduleIdArgText.toInt();
                }
                if (target_id >= HD_MIN_DIAG_ID && target_id <= HD_MAX_DIAG_ID) {
                    hasExplicitId = true;
                }
            }
        }
        if (!hasExplicitId && server.hasArg("module")) {
            String modArg = server.arg("module");
            modArg.trim();
            if (modArg.equalsIgnoreCase("abs")) {
                target_id = HD_ECU_ABS;
            } else if (modArg.equalsIgnoreCase("bcm")) {
                target_id = HD_ECU_BCM;
            } else if (modArg.equalsIgnoreCase("lhc")) {
                target_id = HD_ECU_LHC;
            } else if (modArg.equalsIgnoreCase("rhc")) {
                target_id = HD_ECU_RHC;
            } else if (modArg.equalsIgnoreCase("rad") || modArg.equalsIgnoreCase("radio")) {
                target_id = HD_ECU_RADIO;
            } else if (modArg.equalsIgnoreCase("spdo") || modArg.equalsIgnoreCase("speedo")) {
                target_id = HD_ECU_SPEEDO;
            } else if (modArg.equalsIgnoreCase("scm")) {
                target_id = HD_ECU_SCM;
            } else if (modArg.equalsIgnoreCase("ehcu")) {
                target_id = HD_ECU_EHCU;
            } else if (modArg.equalsIgnoreCase("ecm")) {
                target_id = HD_ECU_ECM;
            }
        }

        if (server.hasArg("stream")) {
            String st = server.arg("stream");
            live_stream_0200_module = target_id;
            MainWebServer::setLiveStream0200(st == "1" || st == "true" || st == "start");
        }

        if (target_id == HD_ECU_ABS) {
            Serial.printf("[WEB] /api/uds/inputs -> Querying ABS DID 0x0200 (ABS Live Sensor Inputs) from ECU 0x%03lX\n", target_id);
            bool got = UdsHandler::readAbsInputs0200Synchronous(target_id, s_web_abs_inputs, 650);
            last_live_stream_0200_ms = millis();
            if (got) {
                MainWebServer::broadcastAbsInputs0200(s_web_abs_inputs);
                MainWebServer::serializeAbsInputs0200Json(s_web_abs_inputs, s_http_abs_json, sizeof(s_http_abs_json), true);
                server.send(200, "application/json", s_http_abs_json);
                return;
            }

            char errAbs[256];
            snprintf(
                errAbs,
                sizeof(errAbs),
                "{\"ok\":false,\"no_reply\":true,\"type\":\"live_data\",\"module\":\"abs\",\"module_id\":\"0x%03lX\",\"did\":\"0200\",\"error\":\"No ECU Response\"}",
                target_id
            );
            server.send(200, "application/json", errAbs);
            return;
        }

        if (target_id == HD_ECU_BCM) {
            Serial.printf("[WEB] /api/uds/inputs -> Querying BCM DID 0x0200 (BCM Live Body & Security Inputs) from ECU 0x%03lX\n", target_id);
            bool got = UdsHandler::readBcmInputs0200Synchronous(target_id, s_web_bcm_inputs, 650);
            last_live_stream_0200_ms = millis();
            if (got) {
                MainWebServer::broadcastBcmInputs0200(s_web_bcm_inputs);
                MainWebServer::serializeBcmInputs0200Json(s_web_bcm_inputs, s_http_bcm_json, sizeof(s_http_bcm_json), true);
                server.send(200, "application/json", s_http_bcm_json);
                return;
            }

            char errBcm[256];
            snprintf(
                errBcm,
                sizeof(errBcm),
                "{\"ok\":false,\"no_reply\":true,\"type\":\"live_data\",\"module\":\"bcm\",\"module_id\":\"0x%03lX\",\"did\":\"0200\",\"error\":\"No ECU Response\"}",
                target_id
            );
            server.send(200, "application/json", errBcm);
            return;
        }

        if (findGenModule(target_id)) {
            bool gotGen = UdsHandler::readGenInputs0200Synchronous(target_id, s_web_gen_inputs, 650);
            last_live_stream_0200_ms = millis();
            if (gotGen) {
                MainWebServer::broadcastGenInputs0200(s_web_gen_inputs);
                MainWebServer::serializeGenInputs0200Json(s_web_gen_inputs, s_http_gen_json, sizeof(s_http_gen_json), true);
                server.send(200, "application/json", s_http_gen_json);
            } else {
                char errGen[256];
                snprintf(errGen, sizeof(errGen),
                    "{\"ok\":false,\"no_reply\":true,\"type\":\"live_data\",\"module\":\"%s\",\"module_id\":\"0x%03lX\",\"did\":\"0200\",\"error\":\"No ECU Response\"}",
                    lookupModuleName(target_id), target_id);
                server.send(200, "application/json", errGen);
            }
            return;
        }

        if (target_id != HD_ECU_ECM) {
            Serial.printf("[WEB] /api/uds/inputs -> Module 0x%03lX (%s) does not use ECM 0x0200 profile.\n", target_id, lookupModuleName(target_id));
            char errOther[256];
            snprintf(
                errOther,
                sizeof(errOther),
                "{\"ok\":false,\"no_reply\":true,\"type\":\"live_data\",\"module\":\"%s\",\"module_id\":\"0x%03lX\",\"did\":\"0200\",\"error\":\"DID 0x0200 not supported on this module\"}",
                lookupModuleName(target_id),
                target_id
            );
            server.send(200, "application/json", errOther);
            return;
        }

        Serial.printf("[WEB] /api/uds/inputs -> Querying ECM DID 0x0200 (41 Parameters) from ECU 0x%03lX\n", target_id);

        bool got = UdsHandler::readEcmInputs0200Synchronous(target_id, s_web_ecm_inputs, 650);
        last_live_stream_0200_ms = millis();
        if (got) {
            MainWebServer::broadcastEcmInputs0200(s_web_ecm_inputs);
            MainWebServer::serializeEcmInputs0200Json(s_web_ecm_inputs, s_http_ecm_json, sizeof(s_http_ecm_json), true);
            server.send(200, "application/json", s_http_ecm_json);
            return;
        }

        char errJson[256];
        snprintf(
            errJson,
            sizeof(errJson),
            "{\"ok\":false,\"no_reply\":true,\"type\":\"live_data\",\"module\":\"ecm\",\"module_id\":\"0x%03lX\",\"did\":\"0200\",\"error\":\"No ECU Response\"}",
            target_id
        );
        server.send(200, "application/json", errJson);
    };
    onApi("/api/uds/inputs", HTTP_POST, handleReadModuleInputs);
    onApi("/api/uds/inputs", HTTP_GET, handleReadModuleInputs);

    onApi("/api/uds/inputs/stream", HTTP_POST, []() {
        bool enable = true;
        if (server.hasArg("enable")) {
            String e = server.arg("enable");
            enable = (e == "1" || e == "true" || e == "start");
        }
        MainWebServer::setLiveStream0200(enable);
        server.send(200, "application/json", enable ? "{\"ok\":true,\"streaming\":true}" : "{\"ok\":true,\"streaming\":false}");
    });
}

}  // namespace HdWeb
