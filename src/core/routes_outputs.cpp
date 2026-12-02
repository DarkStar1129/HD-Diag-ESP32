/**
 * ============================================================================
 * File     : src/core/routes_outputs.cpp
 * Project  : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright: (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License  : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/core/config.h
 * ============================================================================
 * Output (actuator) test routes: the legacy ABS pump test and the database-driven
 *             ECM/BCM/ABS/SPDO output-test engines.
 * Moved out of web_server.cpp; registered from MainWebServer::init(). Shared web-server
 * state and helpers come from web_server_internal.h.
 * ============================================================================
 */
#include "web_server_internal.h"

namespace HdWeb {

void registerOutputRoutes() {
    onApi("/api/uds/outputs", HTTP_POST, []() {
        uint32_t target_id = settings.active_module_id != 0 ? settings.active_module_id : HD_ECU_ECM;
        if (server.hasArg("id")) {
            String moduleIdArgText = server.arg("id");
            moduleIdArgText.trim();
            if (moduleIdArgText.startsWith("0x") || moduleIdArgText.startsWith("0X")) {
                target_id = (uint32_t)strtoul(moduleIdArgText.c_str(), nullptr, 16);
            } else {
                target_id = (uint32_t)moduleIdArgText.toInt();
            }
        }
        if (server.hasArg("module") && server.arg("module").equalsIgnoreCase("abs")) {
            target_id = HD_ECU_ABS;
        }

        uint16_t did = (target_id == HD_ECU_ABS) ? HD_DID_ACT_ABS_PUMP_MOTOR : HD_DID_ACT_FUEL_PUMP;
        if (server.hasArg("did")) {
            String didArg = server.arg("did");
            didArg.trim();
            if (didArg.startsWith("0x") || didArg.startsWith("0X")) {
                did = (uint16_t)strtoul(didArg.c_str(), nullptr, 16);
            } else {
                did = (uint16_t)strtoul(didArg.c_str(), nullptr, 16);
            }
        }
        uint8_t state = server.hasArg("state") ? (uint8_t)server.arg("state").toInt() : 1;

        if (!(target_id == HD_ECU_ABS || did == HD_DID_ACT_ABS_PUMP_MOTOR)) {
            server.send(404, "application/json", "{\"ok\":false,\"error\":\"ECM output tests moved to /api/ecm/outputs\"}");
            return;
        }
        outputs_view_active = true;
        ActuatorOutputResult actuatorResult;
        bool succeeded = false;
        if (target_id == HD_ECU_ABS || did == HD_DID_ACT_ABS_PUMP_MOTOR) {
            abs_outputs_view_active = true;
            const bool confirmSpeed = server.hasArg("confirm_speed") && server.arg("confirm_speed") == "1";
            succeeded = UdsHandler::controlAbsActuatorOutput(did, state, actuatorResult, 600, confirmSpeed);
        } else {
            succeeded = UdsHandler::controlActuatorOutput(target_id, did, state, actuatorResult, 550);
        }

        const bool isAbs = (target_id == HD_ECU_ABS || did == HD_DID_ACT_ABS_PUMP_MOTOR);
        char respJson[560];
        formatActuatorResponseJson(respJson, sizeof(respJson), isAbs ? "abs" : "ecm", isAbs ? HD_ECU_ABS : target_id,
                                   succeeded, actuatorResult);
        MainWebServer::broadcastWsJson(respJson);
        server.send(200, "application/json", respJson);
    });

    onApi("/api/uds/outputs/cleanup", HTTP_POST, []() {
        uint32_t target_id = settings.active_module_id != 0 ? settings.active_module_id : HD_ECU_ECM;
        if (server.hasArg("module") && server.arg("module").equalsIgnoreCase("abs")) {
            target_id = HD_ECU_ABS;
        }
        outputs_view_active = false;
        if (abs_outputs_view_active || target_id == HD_ECU_ABS || UdsHandler::isAbsOutputsPageActive()) {
            abs_outputs_view_active = false;
            UdsHandler::cleanupAbsActuatorOutputs();
            const char *absCleanJson = "{\"type\":\"actuator_cleanup\",\"module\":\"abs\",\"ok\":true,"
                                       "\"reset_frame\":\"04 2F 05 40 00 00 00 00\",\"session_reset\":\"02 10 01 00 00 00 00 00\","
                                       "\"message\":\"ABS Hydraulic Pump Motor (0x0540) returned to ECU (04 2F 05 40 00 00 00 00), Default Session (02 10 01) restored, and 02 3E 80 TesterPresent stopped.\"}";
            MainWebServer::broadcastWsJson(absCleanJson);
            server.send(200, "application/json", absCleanJson);
            return;
        }
        EcmOutputs::exitPage("failsafe");
        BcmOutputs::exitPage("failsafe");
        AbsOutputs::exitPage("failsafe");
        SpdoOutputs::exitPage("failsafe");
        EcmSpecial::exitPage("failsafe");
        BcmSpecial::exitPage("failsafe");
        AbsSpecial::exitPage("failsafe");
        SpdoSpecial::exitPage("failsafe");
        RadSpecial::exitPage("failsafe");
        LhcSpecial::exitPage("failsafe");
        const char *ecmCleanJson ="{\"type\":\"actuator_cleanup\",\"module\":\"ecm\",\"ok\":true,\"session_reset\":\"02 10 01 00 00 00 00 00\","
                                   "\"message\":\"All 7 actuator DIDs returned to ECU (0x00) and Default Session (02 10 01) restored.\"}";
        MainWebServer::broadcastWsJson(ecmCleanJson);
        server.send(200, "application/json", ecmCleanJson);
    });

    // ------------------------------------------------------------------------
    // 8B. ECM output tests (database-driven engine, see ecm_outputs.cpp)
    //     GET  /api/ecm/outputs               -> open the page (identifies the profile) + catalogue
    //     POST /api/ecm/outputs/cmd           -> key=<id>&op=on|off|fire|stop|arm|set&value=<step>&neutral=1
    //     POST /api/ecm/outputs/exit          -> return control of everything + default session
    //     POST /api/ecm/outputs/profile       -> set=<n> (manual) or set=auto
    // ------------------------------------------------------------------------
    onApi("/api/ecm/outputs", HTTP_GET, []() {
        char *responseBuffer = g_apiBufMed;
        MainWebServer::setLiveStream0200(false);
        char statusMessage[96];
        EcmOutputs::enter(statusMessage, sizeof(statusMessage));
        size_t len = EcmOutputs::catalogJson(responseBuffer, sizeof(g_apiBufMed));
        if (len == 0) { server.send(500, "application/json", "{\"ok\":false,\"error\":\"catalog too large\"}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecm/outputs/cmd", HTTP_POST, []() {
        String key = server.arg("key"), op = server.arg("op");
        int value = server.hasArg("value") ? server.arg("value").toInt() : 0;
        bool neutral = server.hasArg("neutral") && server.arg("neutral") == "1";
        char statusMessage[128];
        bool succeeded = EcmOutputs::command(key.c_str(), op.c_str(), value, neutral, statusMessage, sizeof(statusMessage));
        char out[220];
        snprintf(out, sizeof(out), "{\"ok\":%s,\"msg\":\"%s\"}", succeeded ? "true" : "false", statusMessage);
        server.send(200, "application/json", out);
    });
    onApi("/api/ecm/outputs/status", HTTP_GET, []() {
        char *responseBuffer = g_apiBufSmall;
        if (EcmOutputs::statusJson(responseBuffer, sizeof(g_apiBufSmall)) == 0) { server.send(500, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecm/outputs/exit", HTTP_POST, []() {
        if (server.hasArg("keep")) EcmOutputs::returnAll("manual return");
        else EcmOutputs::exitPage("page closed");
        server.send(200, "application/json", "{\"ok\":true}");
    });
    onApi("/api/ecm/outputs/profile", HTTP_POST, []() {
        String set = server.arg("set");
        bool succeeded = (set == "auto") ? EcmOutputs::setProfile(-1) : EcmOutputs::setProfile(set.toInt());
        char *responseBuffer = g_apiBufMed;
        if (!succeeded || EcmOutputs::catalogJson(responseBuffer, sizeof(g_apiBufMed)) == 0) { server.send(400, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });

    // ------------------------------------------------------------------------
    // BCM output tests (database driven, see bcm_outputs.h)
    //     GET  /api/bcm/outputs          -> open the page (identifies the profile from the Parts Number) + catalogue
    //     POST /api/bcm/outputs/cmd      -> key=<id>&op=on|off|fire|stop
    //     POST /api/bcm/outputs/exit     -> return control of everything + default session (keep=1: stay on the page)
    //     POST /api/bcm/outputs/profile  -> set=<n> (manual) or set=auto
    // ------------------------------------------------------------------------
    onApi("/api/bcm/outputs", HTTP_GET, []() {
        char *responseBuffer = g_apiBufMed;
        MainWebServer::setLiveStream0200(false);
        char statusMessage[96];
        BcmOutputs::enter(statusMessage, sizeof(statusMessage));
        if (BcmOutputs::catalogJson(responseBuffer, sizeof(g_apiBufMed)) == 0) { server.send(500, "application/json", "{\"ok\":false,\"error\":\"catalog too large\"}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/bcm/outputs/cmd", HTTP_POST, []() {
        String key = server.arg("key"), op = server.arg("op");
        char statusMessage[128];
        bool succeeded = BcmOutputs::command(key.c_str(), op.c_str(), statusMessage, sizeof(statusMessage));
        char out[220];
        snprintf(out, sizeof(out), "{\"ok\":%s,\"msg\":\"%s\"}", succeeded ? "true" : "false", statusMessage);
        server.send(200, "application/json", out);
    });
    onApi("/api/bcm/outputs/status", HTTP_GET, []() {
        char *responseBuffer = g_apiBufSmall;
        if (BcmOutputs::statusJson(responseBuffer, sizeof(g_apiBufSmall)) == 0) { server.send(500, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/bcm/outputs/exit", HTTP_POST, []() {
        if (server.hasArg("keep")) BcmOutputs::returnAll("manual return");
        else BcmOutputs::exitPage("page closed");
        server.send(200, "application/json", "{\"ok\":true}");
    });
    onApi("/api/bcm/outputs/profile", HTTP_POST, []() {
        String set = server.arg("set");
        bool succeeded = (set == "auto") ? BcmOutputs::setProfile(-1) : BcmOutputs::setProfile(set.toInt());
        char *responseBuffer = g_apiBufMed;
        if (!succeeded || BcmOutputs::catalogJson(responseBuffer, sizeof(g_apiBufMed)) == 0) { server.send(400, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });

    // ------------------------------------------------------------------------
    // ABS output tests (database driven, see abs_outputs.h)
    //     GET  /api/abs/outputs          -> open the page (identifies the profile from the Calibration ID) + catalogue
    //     POST /api/abs/outputs/cmd      -> key=<id>&op=on|off|fire|stop
    //     POST /api/abs/outputs/exit     -> return control of everything + default session (keep=1: stay on the page)
    //     POST /api/abs/outputs/profile  -> set=<n> (manual) or set=auto
    // ------------------------------------------------------------------------
    onApi("/api/abs/outputs", HTTP_GET, []() {
        char *responseBuffer = g_apiBufMed;
        MainWebServer::setLiveStream0200(false);
        char statusMessage[96];
        AbsOutputs::enter(statusMessage, sizeof(statusMessage));
        if (AbsOutputs::catalogJson(responseBuffer, sizeof(g_apiBufMed)) == 0) { server.send(500, "application/json", "{\"ok\":false,\"error\":\"catalog too large\"}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/abs/outputs/cmd", HTTP_POST, []() {
        String key = server.arg("key"), op = server.arg("op");
        char statusMessage[128];
        const bool confirmSpeed = server.hasArg("confirm_speed") && server.arg("confirm_speed") == "1";
        bool speedUnknown = false;
        bool succeeded = AbsOutputs::command(key.c_str(), op.c_str(), statusMessage, sizeof(statusMessage), confirmSpeed, &speedUnknown);
        char out[240];
        snprintf(out, sizeof(out), "{\"ok\":%s,\"speed_unknown\":%s,\"msg\":\"%s\"}", succeeded ? "true" : "false",
                 speedUnknown ? "true" : "false", statusMessage);
        server.send(200, "application/json", out);
    });
    onApi("/api/abs/outputs/status", HTTP_GET, []() {
        char *responseBuffer = g_apiBufSmall;
        if (AbsOutputs::statusJson(responseBuffer, sizeof(g_apiBufSmall)) == 0) { server.send(500, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/abs/outputs/exit", HTTP_POST, []() {
        if (server.hasArg("keep")) AbsOutputs::returnAll("manual return");
        else AbsOutputs::exitPage("page closed");
        server.send(200, "application/json", "{\"ok\":true}");
    });
    onApi("/api/abs/outputs/profile", HTTP_POST, []() {
        String set = server.arg("set");
        bool succeeded = (set == "auto") ? AbsOutputs::setProfile(-1) : AbsOutputs::setProfile(set.toInt());
        char *responseBuffer = g_apiBufMed;
        if (!succeeded || AbsOutputs::catalogJson(responseBuffer, sizeof(g_apiBufMed)) == 0) { server.send(400, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });

    // ------------------------------------------------------------------------
    // SPDO output tests (database driven, see spdo_outputs.h)
    //     GET  /api/spdo/outputs          -> open the page (identifies the profile from the Parts Number) + catalogue
    //     POST /api/spdo/outputs/cmd      -> key=<id>&op=on|off|stop|set&value=<step>
    //     POST /api/spdo/outputs/exit     -> return control of everything + default session (keep=1: stay on the page)
    //     POST /api/spdo/outputs/profile  -> set=<n> (manual) or set=auto
    // ------------------------------------------------------------------------
    onApi("/api/spdo/outputs", HTTP_GET, []() {
        char *responseBuffer = g_apiBufMed;
        MainWebServer::setLiveStream0200(false);
        char statusMessage[96];
        SpdoOutputs::enter(statusMessage, sizeof(statusMessage));
        if (SpdoOutputs::catalogJson(responseBuffer, sizeof(g_apiBufMed)) == 0) { server.send(500, "application/json", "{\"ok\":false,\"error\":\"catalog too large\"}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/spdo/outputs/cmd", HTTP_POST, []() {
        String key = server.arg("key"), op = server.arg("op");
        int value = server.hasArg("value") ? server.arg("value").toInt() : 0;
        char statusMessage[128];
        bool succeeded = SpdoOutputs::command(key.c_str(), op.c_str(), value, statusMessage, sizeof(statusMessage));
        char out[220];
        snprintf(out, sizeof(out), "{\"ok\":%s,\"msg\":\"%s\"}", succeeded ? "true" : "false", statusMessage);
        server.send(200, "application/json", out);
    });
    onApi("/api/spdo/outputs/status", HTTP_GET, []() {
        char *responseBuffer = g_apiBufSmall;
        if (SpdoOutputs::statusJson(responseBuffer, sizeof(g_apiBufSmall)) == 0) { server.send(500, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/spdo/outputs/exit", HTTP_POST, []() {
        if (server.hasArg("keep")) SpdoOutputs::returnAll("manual return");
        else SpdoOutputs::exitPage("page closed");
        server.send(200, "application/json", "{\"ok\":true}");
    });
    onApi("/api/spdo/outputs/profile", HTTP_POST, []() {
        String set = server.arg("set");
        bool succeeded = (set == "auto") ? SpdoOutputs::setProfile(-1) : SpdoOutputs::setProfile(set.toInt());
        char *responseBuffer = g_apiBufMed;
        if (!succeeded || SpdoOutputs::catalogJson(responseBuffer, sizeof(g_apiBufMed)) == 0) { server.send(400, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
}

}  // namespace HdWeb
