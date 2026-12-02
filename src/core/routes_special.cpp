/**
 * ============================================================================
 * File     : src/core/routes_special.cpp
 * Project  : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright: (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License  : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/core/config.h
 * ============================================================================
 * Special-function routes for ECM, BCM, ABS, LHC/RHC, SPDO and RAD.
 * Moved out of web_server.cpp; registered from MainWebServer::init(). Shared web-server
 * state and helpers come from web_server_internal.h.
 * ============================================================================
 */
#include "web_server_internal.h"

namespace HdWeb {

void registerSpecialRoutes() {
    // ------------------------------------------------------------------------
    // ECM special functions (database driven, see ecm_special.h)
    //     GET  /api/ecm/special               -> open the page (identifies the profile) + function list
    //     POST /api/ecm/special/read          -> key=<id>                      current value / state
    //     POST /api/ecm/special/run           -> key=<id>&value=<n>            execute (0/1, rpm, raw value, confirm=1 for pairing)
    //     POST /api/ecm/special/restore       -> key=<id>                      write back the original configuration block
    //     GET  /api/ecm/special/status        -> session / progress
    //     POST /api/ecm/special/exit          -> default session
    //     POST /api/ecm/special/profile       -> set=<n> | auto
    // ------------------------------------------------------------------------
    onApi("/api/ecm/special", HTTP_GET, []() {
        char *responseBuffer = g_apiBufBig;
        MainWebServer::setLiveStream0200(false);
        char statusMessage[96];
        EcmSpecial::enter(statusMessage, sizeof(statusMessage));
        if (EcmSpecial::catalogJson(responseBuffer, sizeof(g_apiBufBig)) == 0) { server.send(500, "application/json", "{\"ok\":false,\"error\":\"catalog too large\"}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecm/special/read", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        EcmSpecial::read(server.arg("key").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecm/special/run", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        int value = server.hasArg("value") ? server.arg("value").toInt() : 0;
        if (server.hasArg("confirm") && server.arg("confirm") == "1" && !server.hasArg("value")) value = 1;
        EcmSpecial::run(server.arg("key").c_str(), value, responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecm/special/restore", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        EcmSpecial::restore(server.arg("key").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecm/special/status", HTTP_GET, []() {
        char *responseBuffer = g_apiBufSmall;
        if (EcmSpecial::statusJson(responseBuffer, sizeof(g_apiBufSmall)) == 0) { server.send(500, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecm/special/exit", HTTP_POST, []() {
        EcmSpecial::exitPage("page closed");
        server.send(200, "application/json", "{\"ok\":true}");
    });
    onApi("/api/ecm/special/profile", HTTP_POST, []() {
        String set = server.arg("set");
        bool succeeded = (set == "auto") ? EcmSpecial::setProfile(-1) : EcmSpecial::setProfile(set.toInt());
        char *responseBuffer = g_apiBufBig;
        if (!succeeded || EcmSpecial::catalogJson(responseBuffer, sizeof(g_apiBufBig)) == 0) { server.send(400, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    // Standalone actions (always offered, not calibration-scoped) - the former ecm_tps_reset / ecm_relearn /
    // vin_write_ecm guided procedures, now plain one-shot actions like every other ECM special function.
    onApi("/api/ecm/special/tps_reset", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        EcmSpecial::runTpsReset(responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecm/special/relearn", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        EcmSpecial::runClearAdaptations(responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecm/special/vin/read", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        EcmSpecial::readVin(responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/ecm/special/vin/write", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        EcmSpecial::writeVin(server.arg("vin").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });

    // ------------------------------------------------------------------------
    // BCM special functions (configuration options, see bcm_special.h)
    //     GET  /api/bcm/special          -> open the page + function list
    //     POST /api/bcm/special/read     -> key=<id>
    //     POST /api/bcm/special/run      -> key=<id>&value=<option index>[&confirm=1]
    //     POST /api/bcm/special/restore  -> key=<id>
    //     POST /api/bcm/special/exit     -> default session
    // ------------------------------------------------------------------------
    onApi("/api/bcm/special", HTTP_GET, []() {
        char *responseBuffer = g_apiBufBig;
        MainWebServer::setLiveStream0200(false);
        char statusMessage[96];
        BcmSpecial::enter(statusMessage, sizeof(statusMessage));
        if (BcmSpecial::catalogJson(responseBuffer, sizeof(g_apiBufBig)) == 0) { server.send(500, "application/json", "{\"ok\":false,\"error\":\"catalog too large\"}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/bcm/special/read", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        BcmSpecial::read(server.arg("key").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/bcm/special/run", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        int value = server.hasArg("value") ? server.arg("value").toInt() : 0;
        BcmSpecial::run(server.arg("key").c_str(), value, server.arg("confirm") == "1", responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/bcm/special/restore", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        BcmSpecial::restore(server.arg("key").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/bcm/special/boost", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        BcmSpecial::readBoost(responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/bcm/special/boost/apply", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        BcmSpecial::writeBoost(server.arg("value").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/bcm/special/boost/restore", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        BcmSpecial::restoreBoost(responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/bcm/special/tpms11", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        BcmSpecial::tpmsConfigRead(responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/bcm/special/tpms12/read", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        BcmSpecial::tpmsSensorRead(responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/bcm/special/tpms12/write", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        BcmSpecial::tpmsSensorWrite(server.arg("front").c_str(), server.arg("rear").c_str(), server.arg("confirm") == "1", responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });

    // No /api/bcm/special/vin/{read,write} - the BCM has no VIN DID (removed 2026-10-31, see bcm_special.cpp).

    onApi("/api/bcm/special/exit", HTTP_POST, []() {
        BcmSpecial::exitPage("page closed");
        server.send(200, "application/json", "{\"ok\":true}");
    });

    // ------------------------------------------------------------------------
    // ABS special functions (see abs_special.h). The catalog lists the FRONT and REAR bleed procedures as
    // type-9 guided procedures; they run through the shared /api/proc/* engine (proc ids abs_bleed_front /
    // abs_bleed_rear), so /api/abs/special/run has no native functions left.
    //     GET  /api/abs/special          -> open the page + function list (FRONT bleed, REAR bleed)
    //     POST /api/abs/special/exit     -> default session
    // ------------------------------------------------------------------------
    onApi("/api/abs/special", HTTP_GET, []() {
        char *responseBuffer = g_apiBufMed;
        MainWebServer::setLiveStream0200(false);
        char statusMessage[160];
        AbsSpecial::enter(statusMessage, sizeof(statusMessage));
        if (AbsSpecial::catalogJson(responseBuffer, sizeof(g_apiBufMed)) == 0) { server.send(500, "application/json", "{\"ok\":false,\"error\":\"catalog too large\"}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/abs/special/run", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        int value = server.hasArg("value") ? server.arg("value").toInt() : 0;
        AbsSpecial::run(server.arg("key").c_str(), value, server.arg("confirm") == "1", responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/abs/special/exit", HTTP_POST, []() {
        AbsSpecial::exitPage("page closed");
        server.send(200, "application/json", "{\"ok\":true}");
    });
    onApi("/api/abs/special/vin/read", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        AbsSpecial::readVin(responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/abs/special/vin/write", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        AbsSpecial::writeVin(server.arg("vin").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });

    // LHC special functions (LhcSpecial, src/modules/lhc/lhc_special.h/.cpp - same per-module shape as
    // ECM/ABS/BCM/SPDO/RAD). The only function here is the Cruise / Push-to-Talk grip side - exposed as a
    // single config option with two values (read / apply / restore), writing DID F1E8 on
    // BOTH hand controls (LHC 0x7E3 + RHC 0x7E5). option 0 = cruise LEFT/PTT RIGHT, option 1 = cruise RIGHT.
    onApi("/api/lhc/special", HTTP_GET, []() {
        MainWebServer::setLiveStream0200(false);
        char *responseBuffer = g_apiBufBig;
        LhcSpecial::enter(nullptr, 0);
        if (LhcSpecial::catalogJson(responseBuffer, sizeof(g_apiBufBig)) == 0) { server.send(500, "application/json", "{\"ok\":false,\"error\":\"catalog too large\"}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/lhc/special/read", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        LhcSpecial::read(server.arg("key").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/lhc/special/run", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        int value = server.hasArg("value") ? server.arg("value").toInt() : 0;
        LhcSpecial::run(server.arg("key").c_str(), value, server.arg("confirm") == "1", responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/lhc/special/restore", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        LhcSpecial::restore(server.arg("key").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/lhc/special/exit", HTTP_POST, []() {
        LhcSpecial::exitPage("page closed");
        server.send(200, "application/json", "{\"ok\":true}");
    });

    // ------------------------------------------------------------------------
    // SPDO special functions (configuration options, see spdo_special.h)
    //     GET  /api/spdo/special          -> open the page + function list
    //     POST /api/spdo/special/read     -> key=<id>
    //     POST /api/spdo/special/run      -> key=<id>&value=<option index>[&confirm=1]
    //     POST /api/spdo/special/restore  -> key=<id>
    //     POST /api/spdo/special/exit     -> default session
    //     POST /api/spdo/special/profile  -> set=<n> (manual) or set=auto
    // ------------------------------------------------------------------------
    onApi("/api/spdo/special", HTTP_GET, []() {
        char *responseBuffer = g_apiBufBig;
        MainWebServer::setLiveStream0200(false);
        char statusMessage[96];
        SpdoSpecial::enter(statusMessage, sizeof(statusMessage));
        if (SpdoSpecial::catalogJson(responseBuffer, sizeof(g_apiBufBig)) == 0) { server.send(500, "application/json", "{\"ok\":false,\"error\":\"catalog too large\"}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/spdo/special/read", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        SpdoSpecial::read(server.arg("key").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/spdo/special/run", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        int value = server.hasArg("value") ? server.arg("value").toInt() : 0;
        SpdoSpecial::run(server.arg("key").c_str(), value, server.arg("confirm") == "1", responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/spdo/special/restore", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        SpdoSpecial::restore(server.arg("key").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/spdo/special/exit", HTTP_POST, []() {
        SpdoSpecial::exitPage("page closed");
        server.send(200, "application/json", "{\"ok\":true}");
    });
    onApi("/api/spdo/special/profile", HTTP_POST, []() {
        String set = server.arg("set");
        bool succeeded = (set == "auto") ? SpdoSpecial::setProfile(-1) : SpdoSpecial::setProfile(set.toInt());
        char *responseBuffer = g_apiBufBig;
        if (!succeeded || SpdoSpecial::catalogJson(responseBuffer, sizeof(g_apiBufBig)) == 0) { server.send(400, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/spdo/special/vin/read", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        SpdoSpecial::readVin(responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/spdo/special/vin/write", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        SpdoSpecial::writeVin(server.arg("vin").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/spdo/special/idblocks", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        SpdoSpecial::readIdBlocks(responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/spdo/special/idblocks/write", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        SpdoSpecial::writeIdBlocks(server.arg("blk157").c_str(), server.arg("blk158").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });

    // ------------------------------------------------------------------------
    // RAD special functions (radio configuration options, see rad_special.h)
    //     GET  /api/rad/special          -> open the page + function list
    //     POST /api/rad/special/read     -> key=<id>
    //     POST /api/rad/special/run      -> key=<id>&value=<option index>[&confirm=1]
    //     POST /api/rad/special/restore  -> key=<id>
    //     POST /api/rad/special/exit     -> default session
    //     POST /api/rad/special/profile  -> set=<n> (manual) or set=auto
    // ------------------------------------------------------------------------
    onApi("/api/rad/special", HTTP_GET, []() {
        char *responseBuffer = g_apiBufBig;
        MainWebServer::setLiveStream0200(false);
        char statusMessage[96];
        RadSpecial::enter(statusMessage, sizeof(statusMessage));
        if (RadSpecial::catalogJson(responseBuffer, sizeof(g_apiBufBig)) == 0) { server.send(500, "application/json", "{\"ok\":false,\"error\":\"catalog too large\"}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/rad/special/read", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        RadSpecial::read(server.arg("key").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/rad/special/run", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        int value = server.hasArg("value") ? server.arg("value").toInt() : 0;
        RadSpecial::run(server.arg("key").c_str(), value, server.arg("confirm") == "1", responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/rad/special/restore", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        RadSpecial::restore(server.arg("key").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/rad/special/exit", HTTP_POST, []() {
        RadSpecial::exitPage("page closed");
        server.send(200, "application/json", "{\"ok\":true}");
    });
    onApi("/api/rad/special/profile", HTTP_POST, []() {
        String set = server.arg("set");
        bool succeeded = (set == "auto") ? RadSpecial::setProfile(-1) : RadSpecial::setProfile(set.toInt());
        char *responseBuffer = g_apiBufBig;
        if (!succeeded || RadSpecial::catalogJson(responseBuffer, sizeof(g_apiBufBig)) == 0) { server.send(400, "application/json", "{\"ok\":false}"); return; }
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/rad/special/vin/read", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        RadSpecial::readVin(responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
    onApi("/api/rad/special/vin/write", HTTP_POST, []() {
        char *responseBuffer = g_apiBufSmall;
        RadSpecial::writeVin(server.arg("vin").c_str(), responseBuffer, sizeof(g_apiBufSmall));
        server.send(200, "application/json", responseBuffer);
    });
}

}  // namespace HdWeb
