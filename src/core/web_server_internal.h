/**
 * ============================================================================
 * File     : src/core/web_server_internal.h
 * Project  : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright: (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License  : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/core/config.h
 * ============================================================================
 * Internal to the web server: state and helpers shared between web_server.cpp and the route
 * files (routes_*.cpp). Not for use elsewhere - everything is in namespace HdWeb.
 * ============================================================================
 */
#pragma once

#include "web_server.h"
#include "config.h"
#include "can_driver.h"
#include "uds_handler.h"
#include "ecm_outputs.h"
#include "bcm_outputs.h"
#include "abs_outputs.h"
#include "spdo_outputs.h"
#include "abs_special.h"
#include "bcm_special.h"
#include "spdo_special.h"
#include "rad_special.h"
#include "ecm_special.h"
#include "lhc_special.h"
#include "ecu_info.h"
#include "safe_boot.h"
#include "proc_runner.h"
#include "ecm_algo.h"
#include "bcm_algo.h"
#include "web_auth.h"
#include "device_secrets.h"

#include <WiFi.h>
#include <WebServer.h>
#include <Preferences.h>
#include <nvs_flash.h>

namespace HdWeb {

// ---- Sizes ------------------------------------------------------------------
constexpr size_t  ECM_0200_JSON_BUFFER_SIZE = 2560;
constexpr size_t  ABS_0200_JSON_BUFFER_SIZE = 1536;
constexpr size_t  BCM_0200_JSON_BUFFER_SIZE = 1536;
// 123 B per record. 48 records covers what a 256-byte ISO-TP response can carry (63) for any real module;
// the read_dtc reply flags "list_full" if the buffer filled up.
constexpr uint8_t WEB_MAX_DTCS = 48;

// ---- Server + route helpers (web_server.cpp) ----------------------------------
extern WebServer server;
// Registers an /api/* route that requires a logged-in session (see web_auth.h); also counts as operator heartbeat.
void onApi(const char *uri, HTTPMethod method, WebServer::THandlerFunction handler);
void jsonEscapeInto(char *destinationBuffer, size_t destinationCapacity, const char *sourceText);
const char *lookupModuleName(uint32_t canId);
void formatActuatorResponseJson(char *out, size_t outLen, const char *moduleName, uint32_t targetId,
                                bool succeeded, const ActuatorOutputResult &r);
// BCM helpers shared by the FOB / PIN routes.
void    bcmPayloadHex(const UdsRawResult &rr, char *out, size_t outLen);
bool    bcmUnlockRetry(int tries);
void    bcmReadDidConfirmed(uint8_t didHi, uint8_t didLo, char *out, size_t outLen, bool *confirmed);
uint8_t bcmHexToBytes(const char *hex, uint8_t *out, uint8_t maxBytes);

// ---- Shared state (web_server.cpp) --------------------------------------------
extern volatile bool     live_stream_0200_enabled;
extern volatile uint32_t live_stream_0200_module;
extern volatile uint32_t last_live_stream_0200_ms;
extern bool              outputs_view_active;
extern bool              abs_outputs_view_active;

extern EcmInputs0200 s_web_ecm_inputs;
extern AbsInputs0200 s_web_abs_inputs;
extern BcmInputs0200 s_web_bcm_inputs;
extern GenInputs0200 s_web_gen_inputs;
extern HDDtcRecord   s_web_dtcs[WEB_MAX_DTCS];
extern char          s_http_ecm_json[ECM_0200_JSON_BUFFER_SIZE];
extern char          s_http_abs_json[ABS_0200_JSON_BUFFER_SIZE];
extern char          s_http_bcm_json[BCM_0200_JSON_BUFFER_SIZE];
extern char          s_http_gen_json[2048];

// Response buffers (only ever used from the single web-server task).
extern char g_apiBufBig[9216];
extern char g_apiBufMed[3584];
extern char g_apiBufSmall[1280];

// Route groups (one file each).
void registerDiagnosticRoutes();
void registerOutputRoutes();
void registerSpecialRoutes();
void registerToolRoutes();
void registerSystemRoutes();

}  // namespace HdWeb

// The route files use these names unqualified, like the code did when it all lived in web_server.cpp.
using namespace HdWeb;
