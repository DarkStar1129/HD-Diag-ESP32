/**
 * ============================================================================
 * File     : src/core/web_server.cpp
 * Project  : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright: (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License  : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/config.h
 * ============================================================================
 * ARCHITECTURAL OVERVIEW:
 *   Implements the HTTP REST API, WebSocket (`/ws`) telemetry broadcaster,
 *   and embedded Web UI server on Core 1 (Port 80).
 *
 *   1. ZERO-HEAP PROGMEM STREAMING:
 *      - All HTML, CSS, and JavaScript assets are compiled into flash memory
 *        (`PROGMEM`) by `build_web_ui.py` prior to compilation.
 *      - `sendProgmemAsset()` streams assets directly from flash in 4096-byte
 *        chunks, preventing heap fragmentation during concurrent UDS queries.
 *
 *   2. ECM, ABS & BCM DID 0x0200 LIVE TELEMETRY & WEBSOCKET STREAMING (`/ws`):
 *      - `serializeEcmInputs0200Json()`, `serializeAbsInputs0200Json()`, and
 *        `serializeBcmInputs0200Json()` serialize live parameters from DID 0x0200
 *        into static Core 1 JSON buffers (eliminating stack overflow panics).
 *      - Pushes real-time updates over `/ws` whenever a live stream update occurs.
 *
 *   3. ECM (0x7E0) & ABS (0x7E1) UDS 0x2F ACTUATOR CONTROL & FAILSAFE CLEANUP:
 *      - Processes WebSocket JSON commands:
 *        * `{"action":"control_abs_output","did":"0540","state":1}` (ABS 0x7E1)
 *        * `{"action":"enter_abs_outputs"}` / `{"action":"cleanup_abs_outputs"}`
 *        * `{"action":"control_output","did":"0502","state":1}` (ECM 0x7E0)
 *        * `{"action":"enter_outputs"}` / `{"action":"cleanup_outputs"}`
 *      - Services non-blocking `millis()` auto-reset timers for Pulse/Test Output DIDs
 *        (including 1000ms auto-reset `04 2F 05 40 00 00 00 00` for ABS Pump Motor).
 *      - Invokes `UdsHandler::cleanupAbsActuatorOutputs()` or `cleanupAllActuatorOutputs()`
 *        on page exit or WebSocket disconnect.
 * ============================================================================
 */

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
#include "proc_runner.h"    // generic guided-procedure engine (/api/proc/*)
#include "ecm_algo.h"       // ecmComputeSecurityKey() - reused for the LHC/RHC hand-control unlock (mode 0x0B)
#include "bcm_algo.h"       // bcmComputeSecurityKey() for the PIN read endpoint

// Auto-generated PROGMEM headers produced by build_web_ui.py
#include "web_ui/index_html.h"
#include "web_ui/style_css.h"
#include "web_ui/main_js.h"

#include <WiFi.h>
#include <WebServer.h>
#include <Preferences.h>
#include <nvs_flash.h>
#include "web_auth.h"
#include "web_server_internal.h"
#include "ws_frame.h"
#include "device_secrets.h"

namespace HdWeb { WebServer server(80); }
using namespace HdWeb;

// Operator heartbeat ("deadman"): the web UI sends {"action":"heartbeat"} over the WebSocket every second
// (or POST /api/heartbeat when the WebSocket is down), and every authenticated API call counts too. If an output
// is energized and nothing has been heard from the operator for OPERATOR_HEARTBEAT_TIMEOUT_MS - e.g. the phone
// dropped off Wi-Fi without the TCP connection closing - every output is released. See serviceOperatorDeadman().
static volatile uint32_t s_lastOperatorHeartbeatMs     = 0;
static const uint32_t    OPERATOR_HEARTBEAT_TIMEOUT_MS = 4000;
static inline void noteOperatorAlive() { s_lastOperatorHeartbeatMs = millis(); }

// Registers an /api/* route that requires a logged-in session (see web_auth.h).
namespace HdWeb {
void onApi(const char *uri, HTTPMethod method, WebServer::THandlerFunction handler) {
    server.on(uri, method, WebAuth::guard(server, [handler]() {
        noteOperatorAlive();
        handler();
    }));
}
}  // namespace HdWeb

// Escapes a C string for safe embedding in a JSON string literal.
namespace HdWeb {
void jsonEscapeInto(char *destinationBuffer, size_t destinationCapacity, const char *sourceText) {
    size_t writtenOffset = 0;
    if (destinationCapacity == 0) return;
    for (; sourceText && *sourceText && writtenOffset + 7 < destinationCapacity; ++sourceText) {
        unsigned char currentChar = (unsigned char)*sourceText;
        if (currentChar == '"' || currentChar == '\\') { destinationBuffer[writtenOffset++] = '\\'; destinationBuffer[writtenOffset++] = (char)currentChar; }
        else if (currentChar < 0x20)        { writtenOffset += snprintf(destinationBuffer + writtenOffset, destinationCapacity - writtenOffset, "\\u%04x", currentChar); }
        else                      { destinationBuffer[writtenOffset++] = (char)currentChar; }
    }
    destinationBuffer[writtenOffset] = '\0';
}
}  // namespace HdWeb

// Connected RFC 6455 WebSocket clients upgraded on "/ws"
static const size_t MAX_WS_CLIENTS = 4;
static WiFiClient   wsClients[MAX_WS_CLIENTS];
static bool         wsClientWasConnected[MAX_WS_CLIENTS] = {false, false, false, false};
// Per-client receive buffer: frames are parsed only once they have fully arrived (TCP may split them anywhere).
static const size_t  WS_RX_BUF_SIZE = 512;   // UI commands are < 200 B; anything bigger is a protocol violation
static uint8_t       wsRxBuf[MAX_WS_CLIENTS][WS_RX_BUF_SIZE];
static size_t        wsRxLen[MAX_WS_CLIENTS] = {0, 0, 0, 0};
namespace HdWeb { volatile bool     live_stream_0200_enabled = false; }
namespace HdWeb { volatile uint32_t live_stream_0200_module  = HD_ECU_ECM; }
static volatile bool     s_any_ws_client          = false;   // refreshed by the web loop, read by the poller task
namespace HdWeb { bool         outputs_view_active      = false; }
namespace HdWeb { bool         abs_outputs_view_active  = false; }
namespace HdWeb { volatile uint32_t last_live_stream_0200_ms = 0; }
static uint32_t     last_voltage_check_ms    = 0;

// Static Core 1 work structs & JSON buffers (prevents FreeRTOS loopTask stack overflow)

namespace HdWeb { EcmInputs0200   s_web_ecm_inputs; }
namespace HdWeb { AbsInputs0200   s_web_abs_inputs; }
namespace HdWeb { BcmInputs0200   s_web_bcm_inputs; }
// 123 B per record. 48 records covers what a 256-byte ISO-TP response can carry (63) for any real module;
// the read_dtc reply flags "list_full" if the buffer filled up.
namespace HdWeb { HDDtcRecord s_web_dtcs[WEB_MAX_DTCS]; }

// ---- Live DID 0x0200 poller task (own buffers; the web loop only broadcasts finished frames) ----
static EcmInputs0200     s_poll_ecm;
static AbsInputs0200     s_poll_abs;
static BcmInputs0200     s_poll_bcm;
static char              s_stream_json[ECM_0200_JSON_BUFFER_SIZE];
static GenInputs0200     s_poll_gen;
namespace HdWeb { GenInputs0200     s_web_gen_inputs; }
namespace HdWeb { char              s_http_gen_json[2048]; }
static size_t            s_stream_len        = 0;
static volatile uint32_t s_stream_seq        = 0;   // incremented by the poller per published frame
static uint32_t          s_stream_sent_seq   = 0;   // owned by the web loop
static SemaphoreHandle_t s_stream_mutex      = nullptr;
static TaskHandle_t      s_poll_task_handle  = nullptr;
static char            s_ws_ecm_json[ECM_0200_JSON_BUFFER_SIZE];
namespace HdWeb { char            s_http_ecm_json[ECM_0200_JSON_BUFFER_SIZE]; }
static char            s_ws_abs_json[ABS_0200_JSON_BUFFER_SIZE];
namespace HdWeb { char            s_http_abs_json[ABS_0200_JSON_BUFFER_SIZE]; }
static char            s_ws_bcm_json[BCM_0200_JSON_BUFFER_SIZE];
namespace HdWeb { char            s_http_bcm_json[BCM_0200_JSON_BUFFER_SIZE]; }

// ============================================================================
// Self-Contained RFC 3174 SHA-1 & RFC 4648 Base64 for WebSocket Handshake
// (Eliminates external mbedtls_sha1 linker symbol differences across ESP-IDF 4/5)
// ============================================================================
static inline uint32_t sha1Rol32(uint32_t value, unsigned int bits) {
    return (value << bits) | (value >> (32U - bits));
}

static void computeRfc6455Sha1(const uint8_t *inputData, size_t inputLength, uint8_t outputHashBytes[20]) {
    uint32_t hashWord0 = 0x67452301UL;
    uint32_t hashWord1 = 0xEFCDAB89UL;
    uint32_t hashWord2 = 0x98BADCFEUL;
    uint32_t hashWord3 = 0x10325476UL;
    uint32_t hashWord4 = 0xC3D2E1F0UL;

    // WebSocket handshake input is ~60 bytes; 128-byte buffer handles up to 119 bytes (2 blocks)
    uint8_t paddedMessage[128];
    memset(paddedMessage, 0, sizeof(paddedMessage));
    if (inputLength > 119) inputLength = 119;
    memcpy(paddedMessage, inputData, inputLength);
    paddedMessage[inputLength] = 0x80;

    size_t totalBlockCount = ((inputLength + 8) >= 64) ? 2 : 1;
    size_t bitLengthOffset = (totalBlockCount * 64) - 8;
    uint64_t messageBitLength = (uint64_t)inputLength * 8ULL;
    for (int byteIndex = 0; byteIndex < 8; byteIndex++) {
        paddedMessage[bitLengthOffset + byteIndex] = (uint8_t)((messageBitLength >> (56 - (byteIndex * 8))) & 0xFFU);
    }

    for (size_t blockIndex = 0; blockIndex < totalBlockCount; blockIndex++) {
        uint32_t messageSchedule[80];
        const uint8_t *blockBytes = paddedMessage + (blockIndex * 64);
        for (int wordIndex = 0; wordIndex < 16; wordIndex++) {
            messageSchedule[wordIndex] = ((uint32_t)blockBytes[wordIndex * 4 + 0] << 24) |
                   ((uint32_t)blockBytes[wordIndex * 4 + 1] << 16) |
                   ((uint32_t)blockBytes[wordIndex * 4 + 2] << 8)  |
                   ((uint32_t)blockBytes[wordIndex * 4 + 3]);
        }
        for (int wordIndex = 16; wordIndex < 80; wordIndex++) {
            messageSchedule[wordIndex] = sha1Rol32(messageSchedule[wordIndex - 3] ^ messageSchedule[wordIndex - 8] ^ messageSchedule[wordIndex - 14] ^ messageSchedule[wordIndex - 16], 1);
        }

        uint32_t roundVarA = hashWord0;
        uint32_t roundVarB = hashWord1;
        uint32_t roundVarC = hashWord2;
        uint32_t roundVarD = hashWord3;
        uint32_t roundVarE = hashWord4;

        for (int roundIndex = 0; roundIndex < 80; roundIndex++) {
            uint32_t mixFunctionResult = 0;
            uint32_t roundConstant = 0;
            if (roundIndex < 20) {
                mixFunctionResult = (roundVarB & roundVarC) | ((~roundVarB) & roundVarD);
                roundConstant = 0x5A827999UL;
            } else if (roundIndex < 40) {
                mixFunctionResult = roundVarB ^ roundVarC ^ roundVarD;
                roundConstant = 0x6ED9EBA1UL;
            } else if (roundIndex < 60) {
                mixFunctionResult = (roundVarB & roundVarC) | (roundVarB & roundVarD) | (roundVarC & roundVarD);
                roundConstant = 0x8F1BBCDCUL;
            } else {
                mixFunctionResult = roundVarB ^ roundVarC ^ roundVarD;
                roundConstant = 0xCA62C1D6UL;
            }
            uint32_t rotatedSum = sha1Rol32(roundVarA, 5) + mixFunctionResult + roundVarE + roundConstant + messageSchedule[roundIndex];
            roundVarE = roundVarD;
            roundVarD = roundVarC;
            roundVarC = sha1Rol32(roundVarB, 30);
            roundVarB = roundVarA;
            roundVarA = rotatedSum;
        }

        hashWord0 += roundVarA;
        hashWord1 += roundVarB;
        hashWord2 += roundVarC;
        hashWord3 += roundVarD;
        hashWord4 += roundVarE;
    }

    uint32_t finalHashWords[5] = {hashWord0, hashWord1, hashWord2, hashWord3, hashWord4};
    for (int wordIndex = 0; wordIndex < 5; wordIndex++) {
        outputHashBytes[wordIndex * 4 + 0] = (uint8_t)((finalHashWords[wordIndex] >> 24) & 0xFFU);
        outputHashBytes[wordIndex * 4 + 1] = (uint8_t)((finalHashWords[wordIndex] >> 16) & 0xFFU);
        outputHashBytes[wordIndex * 4 + 2] = (uint8_t)((finalHashWords[wordIndex] >> 8)  & 0xFFU);
        outputHashBytes[wordIndex * 4 + 3] = (uint8_t)(finalHashWords[wordIndex] & 0xFFU);
    }
}

static void encodeRfc6455Base64(const uint8_t *sourceBytes, size_t sourceLength, char *outputString, size_t maxOutputLength) {
    static const char base64Alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t outputIndex = 0;
    for (size_t sourceIndex = 0; sourceIndex < sourceLength && (outputIndex + 4) < maxOutputLength; sourceIndex += 3) {
        uint32_t tripletValue = ((uint32_t)sourceBytes[sourceIndex]) << 16;
        if (sourceIndex + 1 < sourceLength) tripletValue |= ((uint32_t)sourceBytes[sourceIndex + 1]) << 8;
        if (sourceIndex + 2 < sourceLength) tripletValue |= ((uint32_t)sourceBytes[sourceIndex + 2]);

        outputString[outputIndex++] = base64Alphabet[(tripletValue >> 18) & 0x3FU];
        outputString[outputIndex++] = base64Alphabet[(tripletValue >> 12) & 0x3FU];
        outputString[outputIndex++] = (sourceIndex + 1 < sourceLength) ? base64Alphabet[(tripletValue >> 6) & 0x3FU] : '=';
        outputString[outputIndex++] = (sourceIndex + 2 < sourceLength) ? base64Alphabet[tripletValue & 0x3FU] : '=';
    }
    if (outputIndex < maxOutputLength) {
        outputString[outputIndex] = '\0';
    }
}

// ============================================================================
// Helper: Map HD CAN Request ID to Module Acronym
// ============================================================================
namespace HdWeb {
const char* lookupModuleName(uint32_t canId) {
    switch (canId) {
        case HD_ECU_SCM:    return "SCM";
        case HD_ECU_EHCU:   return "EHCU";
        case HD_ECU_ECM:    return "ECM";
        case HD_ECU_ABS:    return "ABS";
        case HD_ECU_BCM:    return "BCM";
        case HD_ECU_LHC:    return "LHC";
        case HD_ECU_RHC:    return "RHC";
        case HD_ECU_RADIO:  return "RAD";
        case HD_ECU_SPEEDO: return "SPDO";
        default:                return "";
    }
}
}  // namespace HdWeb

// ============================================================================
// Helper: Stream Flash-Resident PROGMEM Assets in 4 KB Chunks
// ============================================================================
static void sendProgmemAsset(const char *mimeType, const uint8_t *gzData, size_t totalLen) {
    // ETag = firmware version + build + flash stamp + asset length -> browser revalidates (304) instead of re-downloading.
    char etag[96];
    snprintf(etag, sizeof(etag), "\"%s-%s-%s-%u\"", FIRMWARE_VERSION_STR, FIRMWARE_BUILD_NUM_STR, SERIAL_FLASH_STAMP, (unsigned)totalLen);
    server.sendHeader("ETag", etag);
    server.sendHeader("Cache-Control", "no-cache, max-age=0, must-revalidate");
    if (server.hasHeader("If-None-Match") && server.header("If-None-Match") == etag) {
        server.send(304, mimeType, "");
        return;
    }
    server.sendHeader("Content-Encoding", "gzip");
    server.sendHeader("Vary", "Accept-Encoding");
    server.setContentLength(totalLen);
    server.send(200, mimeType, "");

    const size_t CHUNK_SIZE = 4096;
    size_t offset = 0;
    while (offset < totalLen) {
        size_t chunk = totalLen - offset;
        if (chunk > CHUNK_SIZE) chunk = CHUNK_SIZE;
        server.sendContent((const char *)(gzData + offset), chunk);
        offset += chunk;
    }
}

// ============================================================================
// RFC 6455 WebSocket Frame Transmitter & JSON Action Dispatcher
// ============================================================================
static void sendWsTextFrame(WiFiClient &client, const char *payload, size_t len) {
    if (!client.connected() || payload == nullptr || len == 0) return;

    uint8_t header[10];
    size_t headerLen = 0;
    header[0] = 0x81; // FIN=1, Opcode=0x1 (Text Frame)

    if (len <= 125) {
        header[1] = (uint8_t)len;
        headerLen = 2;
    } else if (len <= 65535) {
        header[1] = 126;
        header[2] = (uint8_t)((len >> 8) & 0xFF);
        header[3] = (uint8_t)(len & 0xFF);
        headerLen = 4;
    } else {
        return;
    }

    client.write(header, headerLen);
    client.write((const uint8_t *)payload, len);
}

void MainWebServer::broadcastWsJson(const char *jsonPayload, size_t payloadLength) {
    if (jsonPayload == nullptr) return;
    if (payloadLength == 0) payloadLength = strlen(jsonPayload);
    if (payloadLength == 0) return;

    for (size_t clientIndex = 0; clientIndex < MAX_WS_CLIENTS; clientIndex++) {
        if (wsClients[clientIndex] && wsClients[clientIndex].connected()) {
            sendWsTextFrame(wsClients[clientIndex], jsonPayload, payloadLength);
        }
    }
}

// Returns pointer to the value following  "key" <ws> : <ws> ["]  or nullptr if absent/malformed.
static const char *jsonValueAfterKey(const char *jsonText, const char *quotedKey) {
    const char *keyPosition = strstr(jsonText, quotedKey);
    if (keyPosition == nullptr) return nullptr;
    const char *valuePosition = keyPosition + strlen(quotedKey);
    while (*valuePosition == ' ' || *valuePosition == '\t' || *valuePosition == '\r' || *valuePosition == '\n') valuePosition++;
    if (*valuePosition != ':') return nullptr;
    valuePosition++;
    while (*valuePosition == ' ' || *valuePosition == '\t' || *valuePosition == '\r' || *valuePosition == '\n' || *valuePosition == '"') valuePosition++;
    return valuePosition;
}

// Copies the string value of "key" (e.g. "action") into out. Returns false if absent. Handles only the flat
// {"k":"v",...} objects the web UI sends.
static bool extractJsonString(const char *jsonText, const char *quotedKey, char *out, size_t outLen) {
    if (outLen == 0) return false;
    out[0] = '\0';
    const char *keyPosition = strstr(jsonText, quotedKey);
    if (keyPosition == nullptr) return false;
    const char *p = keyPosition + strlen(quotedKey);
    while (*p == ' ' || *p == '\t') p++;
    if (*p != ':') return false;
    p++;
    while (*p == ' ' || *p == '\t') p++;
    if (*p != '"') return false;
    p++;
    size_t n = 0;
    while (*p && *p != '"' && n + 1 < outLen) out[n++] = *p++;
    out[n] = '\0';
    return *p == '"';
}

static bool extractJsonDidAndState(const char *jsonText, uint16_t &outDid, uint8_t &outState) {
    outDid   = HD_DID_ACT_FUEL_PUMP;
    outState = 1;
    if (jsonText == nullptr) return false;

    const char *valueText = jsonValueAfterKey(jsonText, "\"did\"");
    if (valueText != nullptr) {
        if (valueText[0] == '0' && (valueText[1] == 'x' || valueText[1] == 'X')) valueText += 2;
        char *parseEndPointer = nullptr;
        unsigned long parsedDid = strtoul(valueText, &parseEndPointer, 16);
        if (parseEndPointer != valueText && parsedDid <= 0xFFFFUL) outDid = (uint16_t)parsedDid;
    }

    valueText = jsonValueAfterKey(jsonText, "\"state\"");
    if (valueText != nullptr) {
        char *parseEndPointer = nullptr;
        unsigned long parsedState = strtoul(valueText, &parseEndPointer, 10);
        if (parseEndPointer != valueText && parsedState <= 0xFFUL) outState = (uint8_t)parsedState;
    }
    return true;
}

static void checkAndBroadcastBatterySafeguard(uint32_t targetModuleId) {
    float battVolts = 0.0f;
    float engineRpm = 0.0f;
    if (UdsHandler::readBatteryVoltage0200(targetModuleId, battVolts, engineRpm, 350)) {
        bool isLow = (battVolts > 0.5f && battVolts < BATTERY_LOW_WARN_VOLTS);
        char telJson[220];
        snprintf(telJson, sizeof(telJson),
                 "{\"type\":\"outputs_telemetry\",\"battery_voltage\":%.2f,\"engine_speed\":%.0f,\"low_battery\":%s}",
                 battVolts, engineRpm, isLow ? "true" : "false");
        MainWebServer::broadcastWsJson(telJson);

        if (isLow) {
            char warnJson[280];
            snprintf(warnJson, sizeof(warnJson),
                     "{\"type\":\"battery_warning\",\"voltage\":%.2f,\"threshold\":%.1f,\"rpm\":%.0f,"
                     "\"message\":\"LOW BATTERY SAFEGUARD: Battery voltage dropped to %.1fV (< 11.8V) during service testing!\"}",
                     battVolts, BATTERY_LOW_WARN_VOLTS, engineRpm, battVolts);
            MainWebServer::broadcastWsJson(warnJson);
            Serial.printf("[BATTERY-SAFEGUARD] WARNING: Battery voltage dropped to %.2fV (< 11.8V) during actuator test!\n", battVolts);
        }
    }
}

static void checkAndBroadcastAbsOutputsSafeguard() {
    if (UdsHandler::readAbsInputs0200Synchronous(HD_ECU_ABS, s_web_abs_inputs, 350)) {
        MainWebServer::broadcastAbsInputs0200(s_web_abs_inputs);
        bool isMoving = (s_web_abs_inputs.front_wheel_speed > 0.0f || s_web_abs_inputs.rear_wheel_speed > 0.0f ||
                         s_web_abs_inputs.rear_right_wheel_speed > 0.0f || s_web_abs_inputs.vehicle_speed > 0.0f);
        bool isLow    = (s_web_abs_inputs.abs_ecu_module_voltage > 0.5f && s_web_abs_inputs.abs_ecu_module_voltage < BATTERY_LOW_WARN_VOLTS);
        char absTelJson[280];
        snprintf(absTelJson, sizeof(absTelJson),
                 "{\"type\":\"abs_outputs_telemetry\",\"module\":\"abs\",\"battery_voltage\":%.1f,"
                 "\"front_wheel_speed\":%.2f,\"rear_wheel_speed\":%.2f,\"vehicle_moving\":%s,\"low_battery\":%s}",
                 (double)s_web_abs_inputs.abs_ecu_module_voltage,
                 (double)s_web_abs_inputs.front_wheel_speed,
                 (double)s_web_abs_inputs.rear_wheel_speed,
                 isMoving ? "true" : "false",
                 isLow ? "true" : "false");
        MainWebServer::broadcastWsJson(absTelJson);
    }
}

// Shared JSON for an actuator command result (WebSocket broadcast + HTTP reply).
namespace HdWeb {
void formatActuatorResponseJson(char *out, size_t outLen, const char *moduleName, uint32_t targetId,
                                       bool succeeded, const ActuatorOutputResult &r) {
    snprintf(out, outLen,
             "{\"type\":\"actuator_response\",\"module\":\"%s\",\"target_id\":\"0x%03X\",\"ok\":%s,"
             "\"did\":\"%04X\",\"requested_state\":%u,\"state\":%u,\"pulse_ms\":%u,"
             "\"got_reply\":%s,\"is_positive\":%s,\"is_negative\":%s,\"rpm_interlock\":%s,\"speed_interlock\":%s,"
             "\"speed_unknown\":%s,\"nrc\":%u,\"tx_hex\":\"%s\",\"rx_hex\":\"%s\",\"message\":\"%s\"}",
             moduleName, (unsigned)targetId, succeeded ? "true" : "false",
             r.did, r.requested_state, r.current_state, (unsigned)r.pulse_duration_ms,
             r.got_reply ? "true" : "false", r.is_positive ? "true" : "false", r.is_negative ? "true" : "false",
             r.rpm_interlock ? "true" : "false", r.speed_interlock ? "true" : "false", r.speed_unknown ? "true" : "false",
             r.nrc, r.tx_frame_hex, r.rx_frame_hex, r.message);
}
}  // namespace HdWeb

void MainWebServer::processWsActionJson(const char *messageBuffer) {
    if (messageBuffer == nullptr || messageBuffer[0] == '\0') return;
    noteOperatorAlive();   // any message from the UI proves the operator is still connected

    // Dispatch on the exact "action" (or "cmd") value - not on substrings anywhere in the message.
    char action[40];
    if (!extractJsonString(messageBuffer, "\"action\"", action, sizeof(action)) &&
        !extractJsonString(messageBuffer, "\"cmd\"", action, sizeof(action))) {
        Serial.println("[WS] Ignoring message without an action.");
        return;
    }
    auto actionIs = [&action](const char *name) { return strcmp(action, name) == 0; };
    if (actionIs("heartbeat")) return;

    // 1A. ABS UDS Service 0x2F Actuator Control (Target CAN ID: 0x7E1):
    //     {"action":"control_abs_output", "did":"0540", "state": 1}
    if (actionIs("control_abs_output")) {
        outputs_view_active     = true;
        abs_outputs_view_active = true;
        uint16_t did   = HD_DID_ACT_ABS_PUMP_MOTOR;
        uint8_t  state = 1;
        extractJsonDidAndState(messageBuffer, did, state);
        if (did == HD_DID_ACT_FUEL_PUMP && strstr(messageBuffer, "\"did\"") == nullptr) {
            did = HD_DID_ACT_ABS_PUMP_MOTOR;
        }

        // "confirm_speed":1 = the operator acknowledged the "wheel speed could not be read" warning.
        const bool confirmSpeed = strstr(messageBuffer, "\"confirm_speed\":1") != nullptr ||
                                  strstr(messageBuffer, "\"confirm_speed\":true") != nullptr;
        ActuatorOutputResult actuatorResult;
        bool succeeded = UdsHandler::controlAbsActuatorOutput(did, state, actuatorResult, 600, confirmSpeed);

        char responseJson[560];
        formatActuatorResponseJson(responseJson, sizeof(responseJson), "abs", HD_ECU_ABS, succeeded, actuatorResult);
        broadcastWsJson(responseJson);

        last_voltage_check_ms = millis();
        return;
    }

    // 1B. ABS Failsafe Cleanup: {"action":"cleanup_abs_outputs"}
    if (actionIs("cleanup_abs_outputs")) {
        abs_outputs_view_active = false;
        outputs_view_active     = false;
        UdsHandler::cleanupAbsActuatorOutputs();
        broadcastWsJson("{\"type\":\"actuator_cleanup\",\"module\":\"abs\",\"ok\":true,"
                        "\"reset_frame\":\"04 2F 05 40 00 00 00 00\",\"session_reset\":\"02 10 01 00 00 00 00 00\","
                        "\"message\":\"ABS Hydraulic Pump Motor (0x0540) returned to ECU (04 2F 05 40 00 00 00 00), Default Session (02 10 01) restored, and 02 3E 80 TesterPresent stopped.\"}");
        return;
    }

    // 1C. Enter ABS Outputs View Notification: {"action":"enter_abs_outputs"}
    if (actionIs("enter_abs_outputs")) {
        outputs_view_active     = true;
        abs_outputs_view_active = true;
        settings.active_module_id = HD_ECU_ABS;
        strncpy(settings.active_module_name, "ABS", sizeof(settings.active_module_name) - 1);
        UdsHandler::setAbsOutputsPageActive(true);
        last_voltage_check_ms = millis();
        checkAndBroadcastAbsOutputsSafeguard();
        broadcastWsJson("{\"type\":\"abs_session_active\",\"module\":\"abs\",\"target_id\":\"0x7E1\","
                        "\"extended_session\":\"02 10 03 00 00 00 00 00\",\"tester_present\":\"02 3E 80 00 00 00 00 00\"}");
        return;
    }

    // 1D. ECM UDS Service 0x2F Actuator Control: {"action":"control_output", "did":"0502", "state": 1}
    if (actionIs("control_output")) {
        outputs_view_active = true;
        uint16_t did   = HD_DID_ACT_FUEL_PUMP;
        uint8_t  state = 1;
        extractJsonDidAndState(messageBuffer, did, state);

        uint32_t targetModuleId = (settings.active_module_id != 0) ? settings.active_module_id : HD_ECU_ECM;
        if (did == HD_DID_ACT_ABS_PUMP_MOTOR || targetModuleId == HD_ECU_ABS) {
            abs_outputs_view_active = true;
            ActuatorOutputResult absActuatorResult;
            bool absSucceeded = UdsHandler::controlAbsActuatorOutput(did, state, absActuatorResult, 600);
            char absResponseJson[560];
            formatActuatorResponseJson(absResponseJson, sizeof(absResponseJson), "abs", HD_ECU_ABS, absSucceeded, absActuatorResult);
            broadcastWsJson(absResponseJson);
            return;
        }

        // ECM output tests moved to the dedicated engine (EcmOutputs, /api/ecm/outputs/*).
        broadcastWsJson("{\"type\":\"ecm_out\",\"event\":\"status\",\"msg\":\"Legacy control_output is no longer used for the ECM - use the new Outputs page\"}");
        return;
    }

    // 2. Failsafe Cleanup: {"action":"cleanup_outputs"}
    if (actionIs("cleanup_outputs")) {
        outputs_view_active = false;
        uint32_t targetModuleId = (settings.active_module_id != 0) ? settings.active_module_id : HD_ECU_ECM;
        if (abs_outputs_view_active || targetModuleId == HD_ECU_ABS || UdsHandler::isAbsOutputsPageActive()) {
            abs_outputs_view_active = false;
            UdsHandler::cleanupAbsActuatorOutputs();
            broadcastWsJson("{\"type\":\"actuator_cleanup\",\"module\":\"abs\",\"ok\":true,"
                            "\"reset_frame\":\"04 2F 05 40 00 00 00 00\",\"session_reset\":\"02 10 01 00 00 00 00 00\","
                            "\"message\":\"ABS Hydraulic Pump Motor (0x0540) returned to ECU (04 2F 05 40 00 00 00 00), Default Session (02 10 01) restored, and 02 3E 80 TesterPresent stopped.\"}");
            return;
        }
        EcmOutputs::exitPage("cleanup");
        SpdoOutputs::exitPage("cleanup");
        BcmOutputs::exitPage("cleanup");
        AbsOutputs::exitPage("cleanup");
        EcmSpecial::exitPage("failsafe");
        BcmSpecial::exitPage("failsafe");
        AbsSpecial::exitPage("failsafe");
        SpdoSpecial::exitPage("failsafe");
        RadSpecial::exitPage("failsafe");
        LhcSpecial::exitPage("failsafe");
        return;
    }

    // 3. Enter Outputs View Notification: {"action":"enter_outputs"}
    if (actionIs("enter_outputs")) {
        outputs_view_active = true;
        uint32_t targetModuleId = (settings.active_module_id != 0) ? settings.active_module_id : HD_ECU_ECM;
        last_voltage_check_ms = millis();
        if (targetModuleId == HD_ECU_ABS) {
            abs_outputs_view_active = true;
            UdsHandler::setAbsOutputsPageActive(true);
            checkAndBroadcastAbsOutputsSafeguard();
        }
        return;
    }

    // 4. Live Stream DID 0x0200 Start / Stop (Supports ECM 0x7E0, ABS 0x7E1, and BCM 0x7E2)
    if (actionIs("start_stream") || actionIs("stop_stream")) {
        // Target module: "module":"abs|bcm|ecm" or "id":"0x7E1", else the active module.
        char moduleText[12], idText[12];
        extractJsonString(messageBuffer, "\"module\"", moduleText, sizeof(moduleText));
        extractJsonString(messageBuffer, "\"id\"", idText, sizeof(idText));
        const uint32_t idValue = idText[0] ? (uint32_t)strtoul(idText, nullptr, 16) : 0;
        if (strcasecmp(moduleText, "abs") == 0)      live_stream_0200_module = HD_ECU_ABS;
        else if (strcasecmp(moduleText, "bcm") == 0) live_stream_0200_module = HD_ECU_BCM;
        else if (strcasecmp(moduleText, "ecm") == 0) live_stream_0200_module = HD_ECU_ECM;
        else if (idValue == HD_ECU_ABS || idValue == HD_ECU_BCM || idValue == HD_ECU_ECM || idValue == HD_ECU_SCM ||
                 idValue == HD_ECU_LHC || idValue == HD_ECU_RHC || idValue == HD_ECU_EHCU || idValue == HD_ECU_SPEEDO)
            live_stream_0200_module = idValue;
        else if (settings.active_module_id != 0)     live_stream_0200_module = settings.active_module_id;
        MainWebServer::setLiveStream0200(actionIs("start_stream"));
        return;
    }
    Serial.printf("[WS] Unknown action '%s' ignored.\n", action);
}

// ----------------------------------------------------------------------------
// Failsafe: return every actuator / service session to the ECUs.
// Used when the operator's WebSocket disconnects or closes, and by the heartbeat deadman.
// ----------------------------------------------------------------------------
static bool anyOutputEnergized() {
    return EcmOutputs::anyOutputActive() || BcmOutputs::anyOutputActive() || AbsOutputs::anyOutputActive() ||
           SpdoOutputs::anyOutputActive() || UdsHandler::isAnyActuatorActive();
}

static bool anyServiceSessionActive() {
    return abs_outputs_view_active || UdsHandler::isAbsOutputsPageActive() || anyOutputEnergized() ||
           EcmOutputs::pageActive() || BcmOutputs::pageActive() || AbsOutputs::pageActive() || SpdoOutputs::pageActive() ||
           EcmSpecial::pageActive() || BcmSpecial::pageActive() || AbsSpecial::pageActive() || SpdoSpecial::pageActive() ||
           RadSpecial::pageActive() || LhcSpecial::pageActive() || ProcRunner::isActive();
}

static void failsafeReleaseAll(const char *reason) {
    Serial.printf("[FAILSAFE] %s -> returning all outputs to the ECUs + default session.\n", reason);
    outputs_view_active = false;
    if (abs_outputs_view_active || UdsHandler::isAbsOutputsPageActive()) {
        abs_outputs_view_active = false;
        UdsHandler::cleanupAbsActuatorOutputs();   // 04 2F 05 40 00.. + 02 10 01, stops 02 3E 80
    }
    // Each module only if it has something open, so an idle module sees no extra bus traffic.
    if (EcmOutputs::pageActive()  || EcmOutputs::anyOutputActive())  EcmOutputs::exitPage("failsafe");
    if (BcmOutputs::pageActive()  || BcmOutputs::anyOutputActive())  BcmOutputs::exitPage("failsafe");
    if (AbsOutputs::pageActive()  || AbsOutputs::anyOutputActive())  AbsOutputs::exitPage("failsafe");
    if (SpdoOutputs::pageActive() || SpdoOutputs::anyOutputActive()) SpdoOutputs::exitPage("failsafe");
    if (EcmSpecial::pageActive())  EcmSpecial::exitPage("failsafe");
    if (BcmSpecial::pageActive())  BcmSpecial::exitPage("failsafe");
    if (AbsSpecial::pageActive())  AbsSpecial::exitPage("failsafe");
    if (SpdoSpecial::pageActive()) SpdoSpecial::exitPage("failsafe");
    if (RadSpecial::pageActive())  RadSpecial::exitPage("failsafe");
    if (LhcSpecial::pageActive())  LhcSpecial::exitPage("failsafe");
    if (ProcRunner::isActive())    ProcRunner::abort(reason, nullptr, 0);
}

// Deadman: an energized output with no sign of life from the operator for OPERATOR_HEARTBEAT_TIMEOUT_MS is released.
// (Guided procedures are not cut by the deadman - the operator may be pumping the brake lever with the phone
// locked - but they are still aborted when the WebSocket disconnects.)
static void serviceOperatorDeadman() {
    static bool wasEnergized = false;
    const bool energized = anyOutputEnergized();
    if (energized && !wasEnergized) noteOperatorAlive();   // the command that switched it on counts as alive
    wasEnergized = energized;
    if (!energized) return;
    if ((uint32_t)(millis() - s_lastOperatorHeartbeatMs) < OPERATOR_HEARTBEAT_TIMEOUT_MS) return;
    failsafeReleaseAll("operator heartbeat lost (no contact from the web UI for 4 s)");
    wasEnergized = false;
    MainWebServer::broadcastWsJson("{\"type\":\"failsafe\",\"reason\":\"heartbeat\","
                                   "\"message\":\"Lost contact with the web UI for 4 s - all outputs were returned to the ECUs.\"}");
}

// Reads what has arrived from one WebSocket client and handles every COMPLETE frame (RFC 6455). Partial frames
// stay buffered until the rest arrives. Oversized, unmasked or fragmented client frames close the connection.
static void closeWsClient(size_t clientIndex, const char *why) {
    Serial.printf("[WS] Closing client %u: %s\n", (unsigned)clientIndex, why);
    const uint8_t closeFrame[2] = {0x88, 0x00};
    wsClients[clientIndex].write(closeFrame, 2);
    wsClients[clientIndex].stop();
    wsClientWasConnected[clientIndex] = false;
    wsRxLen[clientIndex] = 0;
    if (anyServiceSessionActive()) failsafeReleaseAll("WebSocket closed");
}

static void pumpWsClient(size_t clientIndex) {
    WiFiClient &client = wsClients[clientIndex];
    uint8_t *buf = wsRxBuf[clientIndex];
    size_t &len = wsRxLen[clientIndex];

    int avail = client.available();
    if (avail > 0) {
        size_t room = WS_RX_BUF_SIZE - len;
        if (room == 0) { closeWsClient(clientIndex, "receive buffer overflow"); return; }
        int got = client.read(buf + len, ((size_t)avail < room) ? (size_t)avail : room);
        if (got > 0) len += (size_t)got;
    }

    while (len >= 2) {
        WsFrame::Info frame;
        const WsFrame::Result result = WsFrame::parse(buf, len, WS_RX_BUF_SIZE, frame);
        if (result == WsFrame::Result::NeedMore) return;            // wait for the rest of the frame
        if (result == WsFrame::Result::Error) { closeWsClient(clientIndex, frame.error); return; }
        const bool    fin        = frame.fin;
        const uint8_t opcode     = frame.opcode;
        const size_t  headerLen  = frame.headerLen;
        const size_t  payloadLen = frame.payloadLen;
        uint8_t      *payload    = buf + headerLen;

        if (!fin || opcode == 0x00) {
            closeWsClient(clientIndex, "fragmented frames not supported"); return;
        }
        if (opcode == 0x08) {                                      // Close
            closeWsClient(clientIndex, "closed by the client"); return;
        } else if (opcode == 0x09) {                               // Ping -> Pong with the same payload
            if (payloadLen <= 125) {
                uint8_t pongHeader[2] = {0x8A, (uint8_t)payloadLen};
                client.write(pongHeader, 2);
                if (payloadLen) client.write(payload, payloadLen);
            }
        } else if (opcode == 0x01) {                               // Text command from the web UI
            char message[WS_RX_BUF_SIZE];
            memcpy(message, payload, payloadLen);
            message[payloadLen] = '\0';
            MainWebServer::processWsActionJson(message);
        }                                                          // 0x0A Pong and binary frames: ignored

        const size_t consumed = headerLen + payloadLen;
        memmove(buf, buf + consumed, len - consumed);
        len -= consumed;
    }
}

static void serviceWsClients() {
    for (size_t clientIndex = 0; clientIndex < MAX_WS_CLIENTS; clientIndex++) {
        bool currentlyConnected = (wsClients[clientIndex] && wsClients[clientIndex].connected());
        if (!currentlyConnected && wsClientWasConnected[clientIndex]) {
            wsClientWasConnected[clientIndex] = false;
            wsRxLen[clientIndex] = 0;
            Serial.println("[WS] WebSocket client disconnected.");
            // Failsafe: the operator's WebSocket dropped while something was running -> return control to the
            // ECUs (ReturnControlToECU + Default Session 02 10 01 + stop TesterPresent).
            if (anyServiceSessionActive()) failsafeReleaseAll("WebSocket connection dropped");
        }

        if (currentlyConnected) {
            wsClientWasConnected[clientIndex] = true;
            pumpWsClient(clientIndex);
        }
    }
}

// ============================================================================
// DID 0x0200 Dynamic Multi-Profile JSON Serializer & WebSocket Broadcaster
// Dynamically serializes all 41 TOTAL_PARAM_COUNT parameters from the active
// ECU generation matrix (Map_M8_0200, Map_TC_ETC_0200, Map_TC_CABLE_0200, or
// Map_XL_0200) directly bound to p.json_key.
// ============================================================================
size_t MainWebServer::serializeEcmInputs0200Json(const EcmInputs0200 &ecmInputs, char *outputJsonBuffer, size_t maxJsonLength, bool includeOkFlag) {
    if (outputJsonBuffer == nullptr || maxJsonLength < 768) return 0;

    const DynamicParamMap *activeParamMap = UdsHandler::getActiveParamMap();
    size_t writtenPosition = 0;

    int headerLength = snprintf(
        outputJsonBuffer,
        maxJsonLength,
        "{%s\"type\":\"live_data\",\"module\":\"ecm\",\"did\":\"0200\",\"ecu_family\":%d,\"data\":{",
        includeOkFlag ? "\"ok\":true," : "",
        (int)ecmInputs.ecu_family
    );
    if (headerLength <= 0 || (size_t)headerLength >= maxJsonLength) return 0;
    writtenPosition = (size_t)headerLength;

    // 1. Dynamically serialize all 41 TOTAL_PARAM_COUNT parameters bound to paramMapEntry.json_key
    for (int paramIndex = 0; paramIndex < (int)TOTAL_PARAM_COUNT; paramIndex++) {
        const DynamicParamMap &paramMapEntry = activeParamMap[paramIndex];
        int appendedLength = 0;
        const char *separator = (paramIndex == 0) ? "" : ",";

        if (ecmInputs.param_is_na[paramIndex] || (paramMapEntry.byte_offset == 0 && paramMapEntry.data_length == 0)) {
            appendedLength = snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "%s\"%s\":\"N/A\"", separator, paramMapEntry.json_key);
        } else if (ecmInputs.param_is_string[paramIndex] || paramMapEntry.bit_mask != 0xFF || strcmp(paramMapEntry.json_key, "gear_position") == 0) {
            appendedLength = snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "%s\"%s\":\"%s\"", separator, paramMapEntry.json_key, ecmInputs.param_strings[paramIndex]);
        } else {
            appendedLength = snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "%s\"%s\":%.2f", separator, paramMapEntry.json_key, (double)ecmInputs.param_values[paramIndex]);
        }

        if (appendedLength <= 0 || writtenPosition + (size_t)appendedLength >= maxJsonLength - 64) {
            Serial.printf("[WS-0200] ERROR: JSON buffer overflow at param %d (%s)\n", paramIndex, paramMapEntry.json_key);
            return 0;
        }
        writtenPosition += (size_t)appendedLength;
    }

    // 2. Append compatibility alias keys for seamless UI binding
    int tailLength = snprintf(
        outputJsonBuffer + writtenPosition,
        maxJsonLength - writtenPosition,
        ",\"idle_speed_required\":%.1f,"
        "\"cylinder_head_temp\":%.1f,"
        "\"cylinder_head_temp_voltage\":%.2f,"
        "\"map\":%.2f,"
        "\"tps_voltage\":%.3f,"
        "\"intake_air_temp\":%.1f,"
        "\"iat_voltage\":%.2f,"
        "\"idle_air_control\":%.1f,"
        "\"injector_pw_front\":%.2f,"
        "\"injector_pw_rear\":%.2f,"
        "\"knock_front_retard\":%.2f,"
        "\"knock_rear_retard\":%.2f,"
        "\"o2_sensor_front\":%.1f,"
        "\"o2_sensor_rear\":%.1f,"
        "\"afr_front_integrator\":%.2f,"
        "\"afr_rear_integrator\":%.2f,"
        "\"engine_run_stop_switch\":\"%s\","
        "\"vehicle_theft_deterrent\":\"%s\","
        "\"vehicle_tipped\":\"%s\","
        "\"neutral_switch\":\"%s\","
        "\"clutch_switch\":\"%s\""
        "}}",
        (double)ecmInputs.idle_set_speed,
        (double)ecmInputs.engine_temperature,
        (double)ecmInputs.engine_temperature_sensor,
        (double)ecmInputs.map_kpa,
        (double)ecmInputs.throttle_position_sensor_1,
        (double)ecmInputs.intake_air_temperature,
        (double)ecmInputs.intake_air_temperature_sensor,
        (double)ecmInputs.idle_air_control_steps,
        (double)ecmInputs.injector_time_front,
        (double)ecmInputs.injector_time_rear,
        (double)ecmInputs.front_spark_knock_retard,
        (double)ecmInputs.rear_spark_knock_retard,
        (double)ecmInputs.front_oxygen_sensor,
        (double)ecmInputs.rear_oxygen_sensor,
        (double)ecmInputs.front_closed_loop_integrator,
        (double)ecmInputs.rear_closed_loop_integrator,
        ecmInputs.run_mode_flag[0] ? ecmInputs.run_mode_flag : "Off",
        ecmInputs.tssm_security_state[0] ? ecmInputs.tssm_security_state : "Disarmed",
        ecmInputs.bank_angle_sensor_mode[0] ? ecmInputs.bank_angle_sensor_mode : "Run Mode",
        ecmInputs.neutral_switch_input[0] ? ecmInputs.neutral_switch_input : "In Gear",
        ecmInputs.clutch_lever_switch_state[0] ? ecmInputs.clutch_lever_switch_state : "Released"
    );

    if (tailLength <= 0 || writtenPosition + (size_t)tailLength >= maxJsonLength) {
        Serial.printf("[WS-0200] ERROR: JSON tail buffer overflow\n");
        return 0;
    }
    writtenPosition += (size_t)tailLength;
    return writtenPosition;
}

void MainWebServer::broadcastEcmInputs0200(const EcmInputs0200 &ecmInputs) {
    size_t serializedLength = serializeEcmInputs0200Json(ecmInputs, s_ws_ecm_json, sizeof(s_ws_ecm_json), false);
    if (serializedLength == 0) return;
    broadcastWsJson(s_ws_ecm_json, serializedLength);
}

// ============================================================================
// ABS (0x7E1) DID 0x0200 JSON Serializer & WebSocket Broadcaster
// Format: {"type":"live_data","module":"abs","did":"0200","data":{"front_wheel_speed":0.0,...}}
// ============================================================================
size_t MainWebServer::serializeAbsInputs0200Json(const AbsInputs0200 &absInputs, char *outputJsonBuffer, size_t maxJsonLength, bool includeOkFlag) {
    if (outputJsonBuffer == nullptr || maxJsonLength < 256) return 0;

    // Only the parameters that exist in the active ABS family (and fit in the received payload) are emitted;
    // the UI builds its rows from the keys present in "data".
    size_t writtenPosition = (size_t)snprintf(
        outputJsonBuffer, maxJsonLength,
        "{%s\"type\":\"live_data\",\"module\":\"abs\",\"did\":\"0200\",\"abs_family\":\"%s\",\"data\":{",
        includeOkFlag ? "\"ok\":true," : "",
        ABS_FAMILY_MAPS[absInputs.family < ABS_FAMILY_COUNT ? absInputs.family : (uint8_t)ABS_FAMILY_DEFAULT].name);
    if (writtenPosition >= maxJsonLength) return 0;

    bool isFirstField = true;
    for (uint8_t valueIndex = 0; valueIndex < ABSV_COUNT; valueIndex++) {
        if (!(absInputs.value_present & (1U << valueIndex))) continue;
        int appendedLength = snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "%s\"%s\":%.3f", isFirstField ? "" : ",", ABS_VALUE_KEYS[valueIndex], (double)absInputs.values[valueIndex]);
        if (appendedLength < 0 || (size_t)appendedLength >= maxJsonLength - writtenPosition) { Serial.println("[WS-ABS-0200] ERROR: JSON buffer overflow"); return 0; }
        writtenPosition += (size_t)appendedLength; isFirstField = false;
    }
    for (uint8_t stateIndex = 0; stateIndex < ABSS_COUNT; stateIndex++) {
        if (!(absInputs.state_present & (1UL << stateIndex))) continue;
        const bool isStateOn = (absInputs.state_on & (1UL << stateIndex)) != 0;
        const char *stateText = ABS_STATE_YESNO[stateIndex] ? (isStateOn ? "Yes" : "No") : (isStateOn ? "On" : "Off");
        int appendedLength = snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "%s\"%s\":\"%s\"", isFirstField ? "" : ",", ABS_STATE_KEYS[stateIndex], stateText);
        if (appendedLength < 0 || (size_t)appendedLength >= maxJsonLength - writtenPosition) { Serial.println("[WS-ABS-0200] ERROR: JSON buffer overflow"); return 0; }
        writtenPosition += (size_t)appendedLength; isFirstField = false;
    }
    int closingLength = snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "}}");
    if (closingLength < 0 || (size_t)closingLength >= maxJsonLength - writtenPosition) return 0;
    return writtenPosition + (size_t)closingLength;
}

void MainWebServer::broadcastAbsInputs0200(const AbsInputs0200 &absInputs) {
    size_t serializedLength = serializeAbsInputs0200Json(absInputs, s_ws_abs_json, sizeof(s_ws_abs_json), false);
    if (serializedLength == 0) return;
    broadcastWsJson(s_ws_abs_json, serializedLength);
}

// ============================================================================
// BCM (0x7E2) DID 0x0200 JSON Serializer & WebSocket Broadcaster
// Format: {"type":"live_data","module":"bcm","did":"0200","data":{"system_voltage":12.6,...}}
// ============================================================================
size_t MainWebServer::serializeBcmInputs0200Json(const BcmInputs0200 &bcmInputs, char *outputJsonBuffer, size_t maxJsonLength, bool includeOkFlag) {
    if (outputJsonBuffer == nullptr || maxJsonLength < 256) return 0;

    // Only parameters that exist in the active BCM family (and fit in the received payload) are emitted.
    size_t writtenPosition = (size_t)snprintf(
        outputJsonBuffer, maxJsonLength,
        "{%s\"type\":\"live_data\",\"module\":\"bcm\",\"did\":\"0200\",\"bcm_family\":\"%s\",\"data\":{",
        includeOkFlag ? "\"ok\":true," : "",
        BCM_FAMILY_MAPS[bcmInputs.family < BCM_FAMILY_COUNT ? bcmInputs.family : (uint8_t)BCM_FAMILY_DEFAULT].name);
    if (writtenPosition >= maxJsonLength) return 0;

    bool isFirstField = true;
    if (bcmInputs.voltage_present) {
        int appendedLength = snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "\"system_voltage\":%.3f", (double)bcmInputs.system_voltage);
        if (appendedLength < 0 || (size_t)appendedLength >= maxJsonLength - writtenPosition) return 0;
        writtenPosition += (size_t)appendedLength; isFirstField = false;
    }
    for (uint8_t stateIndex = 0; stateIndex < BCMS_COUNT; stateIndex++) {
        if (!(bcmInputs.state_present & (1ULL << stateIndex))) continue;
        const bool isStateOn = (bcmInputs.state_on & (1ULL << stateIndex)) != 0;
        int appendedLength = snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "%s\"%s\":\"%s\"", isFirstField ? "" : ",", BCM_STATE_KEYS[stateIndex], BCM_STATE_TEXT[stateIndex][isStateOn ? 0 : 1]);
        if (appendedLength < 0 || (size_t)appendedLength >= maxJsonLength - writtenPosition) { Serial.println("[WS-BCM-0200] ERROR: JSON buffer overflow"); return 0; }
        writtenPosition += (size_t)appendedLength; isFirstField = false;
    }
    int closingLength = snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "}}");
    if (closingLength < 0 || (size_t)closingLength >= maxJsonLength - writtenPosition) return 0;
    return writtenPosition + (size_t)closingLength;
}

size_t MainWebServer::serializeGenInputs0200Json(const GenInputs0200 &genInputs, char *outputJsonBuffer, size_t maxJsonLength, bool includeOkFlag) {
    if (outputJsonBuffer == nullptr || maxJsonLength < 256) return 0;
    const GenModuleDef* genModuleDef = findGenModule(genInputs.module_id);
    if (!genModuleDef) return 0;
    char lowercaseModuleName[8]; size_t nameCharIndex = 0;
    for (; genModuleDef->name[nameCharIndex] && nameCharIndex < sizeof(lowercaseModuleName) - 1; nameCharIndex++) lowercaseModuleName[nameCharIndex] = (char)tolower((unsigned char)genModuleDef->name[nameCharIndex]);
    lowercaseModuleName[nameCharIndex] = 0;
    size_t writtenPosition = (size_t)snprintf(outputJsonBuffer, maxJsonLength,
        "{%s\"type\":\"live_data\",\"module\":\"%s\",\"did\":\"0200\",\"gen_layout\":\"%s\",\"data\":{",
        includeOkFlag ? "\"ok\":true," : "", lowercaseModuleName,
        genModuleDef->layouts[genInputs.layout < genModuleDef->layout_count ? genInputs.layout : genModuleDef->default_layout].name);
    if (writtenPosition >= maxJsonLength) return 0;
    for (uint8_t itemIndex = 0; itemIndex < genInputs.count; itemIndex++) {
        int appendedLength = (genInputs.kind[itemIndex] == GEN_FLAG)
            ? snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "%s\"%s\":%d", itemIndex ? "," : "", GEN_KEYS[genInputs.key[itemIndex]], genInputs.value[itemIndex] > 0.5f ? 1 : 0)
            : snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "%s\"%s\":%.3f", itemIndex ? "," : "", GEN_KEYS[genInputs.key[itemIndex]], (double)genInputs.value[itemIndex]);
        if (appendedLength < 0 || (size_t)appendedLength >= maxJsonLength - writtenPosition) { Serial.println("[WS-GEN-0200] ERROR: JSON buffer overflow"); return 0; }
        writtenPosition += (size_t)appendedLength;
    }
    int closingLength = snprintf(outputJsonBuffer + writtenPosition, maxJsonLength - writtenPosition, "}}");
    if (closingLength < 0 || (size_t)closingLength >= maxJsonLength - writtenPosition) return 0;
    return writtenPosition + (size_t)closingLength;
}

void MainWebServer::broadcastGenInputs0200(const GenInputs0200 &genInputs) {
    static char genJsonBuffer[2048];
    size_t serializedLength = serializeGenInputs0200Json(genInputs, genJsonBuffer, sizeof(genJsonBuffer), false);
    if (serializedLength == 0) return;
    broadcastWsJson(genJsonBuffer, serializedLength);
}

void MainWebServer::broadcastBcmInputs0200(const BcmInputs0200 &bcmInputs) {
    size_t serializedLength = serializeBcmInputs0200Json(bcmInputs, s_ws_bcm_json, sizeof(s_ws_bcm_json), false);
    if (serializedLength == 0) return;
    broadcastWsJson(s_ws_bcm_json, serializedLength);
}

void MainWebServer::setLiveStream0200(bool enableStreaming) {
    live_stream_0200_enabled = enableStreaming;
    if (enableStreaming) {
        // When entering "Read Module Inputs" (DID 0x0200 live streaming), pause standard
        // TesterPresent (0x3E 00) because the rapid periodic ReadDataByIdentifier (0x22 0x02 0x00)
        // frames naturally act as a functional keep-alive for the ECU.
        outputs_view_active     = false;
        abs_outputs_view_active = false;
        UdsHandler::setAbsOutputsPageActive(false);
        uint32_t targetModuleId = (live_stream_0200_module != 0)
            ? live_stream_0200_module
            : ((settings.active_module_id != 0) ? settings.active_module_id : HD_ECU_ECM);
        UdsHandler::setTesterPresent(false, targetModuleId);
        // Set timestamp to millis() so the initial HTTP /api/uds/inputs query does not
        // collide back-to-back with the 200ms WebSocket poll in the same loop iteration.
        last_live_stream_0200_ms = millis();
        Serial.printf("[WS-0200] Live telemetry stream ENABLED for %s (0x%03lX) DID 0x0200 (Standard 0x3E paused; 0x22 0200 acts as functional keep-alive).\n",
                      lookupModuleName(targetModuleId),
                      targetModuleId);
    } else {
        // Immediately resume standard TesterPresent (0x3E 00) every 2000ms whenever DID 0x0200
        // streaming stops or the user navigates away from the Inputs menu.
        uint32_t resumeTargetModuleId = (settings.active_module_id != 0)
            ? settings.active_module_id
            : ((live_stream_0200_module != 0) ? live_stream_0200_module : HD_ECU_ECM);
        if (resumeTargetModuleId >= HD_MIN_DIAG_ID && resumeTargetModuleId <= HD_MAX_DIAG_ID) {
            UdsHandler::setTesterPresent(true, resumeTargetModuleId);
        }
        Serial.printf("[WS-0200] Live telemetry stream STOPPED for DID 0x0200 -> Resumed standard TesterPresent (0x3E 00 every 2000ms) on 0x%03lX.\n",
                      resumeTargetModuleId);
    }
}

void MainWebServer::handleClient() {
    server.handleClient();
    serviceWsClients();
    serviceOperatorDeadman();

    // 1. Service non-blocking asynchronous pulse timers for UDS 0x2F actuators
    //    (e.g., 1000ms auto-reset for ABS Pump Motor 0x0540 on 0x7E1, 2000ms for Fuel Pump 0x0502 on 0x7E0)
    uint16_t resetDid = 0;
    uint32_t resetTargetId = HD_ECU_ECM;
    char resetTxHex[32] = {0};
    if (UdsHandler::serviceActuatorTimers(resetDid, resetTargetId, resetTxHex, sizeof(resetTxHex))) {
        char autoResetJson[300];
        snprintf(autoResetJson, sizeof(autoResetJson),
                 "{\"type\":\"actuator_response\",\"module\":\"%s\",\"target_id\":\"0x%03lX\",\"ok\":true,"
                 "\"did\":\"%04X\",\"state\":0,\"auto_reset\":true,\"is_positive\":true,\"tx_hex\":\"%s\","
                 "\"message\":\"Pulse complete -> Returned control to ECU [%s].\"}",
                 (resetTargetId == HD_ECU_ABS) ? "abs" : "ecm",
                 resetTargetId,
                 resetDid,
                 resetTxHex,
                 resetTxHex);
        broadcastWsJson(autoResetJson);
    }

    // 1B. ECM output-test engine: keep-alive, pulse timers, engine-speed interlock, status push
    EcmOutputs::loop();
    BcmOutputs::loop();
    AbsOutputs::loop();
    SpdoOutputs::loop();
    EcmSpecial::loop();
    BcmSpecial::loop();
    AbsSpecial::loop();
    SpdoSpecial::loop();
    RadSpecial::loop();
    {
        static char ecmOutStatus[1280];
        if (EcmOutputs::takeStatusUpdate(ecmOutStatus, sizeof(ecmOutStatus))) {
            broadcastWsJson(ecmOutStatus);
        }
        if (BcmOutputs::takeStatusUpdate(ecmOutStatus, sizeof(ecmOutStatus))) {
            broadcastWsJson(ecmOutStatus);
        }
        if (AbsOutputs::takeStatusUpdate(ecmOutStatus, sizeof(ecmOutStatus))) {
            broadcastWsJson(ecmOutStatus);
        }
        if (SpdoOutputs::takeStatusUpdate(ecmOutStatus, sizeof(ecmOutStatus))) {
            broadcastWsJson(ecmOutStatus);
        }
    }

    // 2. Voltage & Wheel Speed Interlock Monitor (Battery & ABS Safeguard):
    //    CRITICAL BUS ARBITRATION GATE: Only execute when !live_stream_0200_enabled so the
    //    1200ms background safeguard never collides with or blocks the 200ms DID 0x0200 WebSocket stream!
    if (!live_stream_0200_enabled &&
        (UdsHandler::isAnyActuatorActive() || outputs_view_active || abs_outputs_view_active)) {
        uint32_t now = millis();
        if (now - last_voltage_check_ms >= 1200) {
            last_voltage_check_ms = now;
            uint32_t targetModuleId = (settings.active_module_id != 0) ? settings.active_module_id : HD_ECU_ECM;
            if (abs_outputs_view_active || targetModuleId == HD_ECU_ABS) {
                checkAndBroadcastAbsOutputsSafeguard();
            } else {
                checkAndBroadcastBatterySafeguard(targetModuleId);
            }
        }
    }

    // 3. Live DID 0x0200 telemetry: polling happens in liveStreamPollTask(); this loop only
    //    tells the poller whether any WebSocket client is connected and forwards finished frames.
    {
        bool anyWsConnected = false;
        for (size_t clientIndex = 0; clientIndex < MAX_WS_CLIENTS; clientIndex++) {
            if (wsClients[clientIndex] && wsClients[clientIndex].connected()) {
                anyWsConnected = true;
                break;
            }
        }
        s_any_ws_client = anyWsConnected;

        if (anyWsConnected && s_stream_mutex != nullptr && s_stream_seq != s_stream_sent_seq) {
            if (xSemaphoreTake(s_stream_mutex, 0) == pdTRUE) {
                s_stream_sent_seq = s_stream_seq;
                if (s_stream_len > 0) {
                    broadcastWsJson(s_stream_json, s_stream_len);
                }
                xSemaphoreGive(s_stream_mutex);
            }
        }
    }
}

// ============================================================================
// Core 1 background task: periodic UDS DID 0x0200 read (every 500 ms / 2 Hz) -> JSON frame.
// Runs at priority 2 (above the Arduino loop task) but spends nearly all its time blocked
// waiting for ECU replies, so the HTTP/WebSocket loop stays responsive. All UDS access is
// serialized with the rest of the firmware by the UdsHandler bus lock.
// ============================================================================
static void liveStreamPollTask(void *taskParam) {
    (void)taskParam;
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(10));
        if (!live_stream_0200_enabled || !s_any_ws_client) continue;

        uint32_t now = millis();
        if ((uint32_t)(now - last_live_stream_0200_ms) < 500) continue;   // 500 ms / 2 Hz live read
        last_live_stream_0200_ms = now;

        uint32_t targetModuleId = (live_stream_0200_module != 0)
            ? live_stream_0200_module
            : ((settings.active_module_id != 0) ? settings.active_module_id : HD_ECU_ECM);

        // 1) Read from the ECU (blocking, but only this task waits).
        bool readSucceeded = false;
        if (targetModuleId == HD_ECU_ABS) {
            readSucceeded = UdsHandler::readAbsInputs0200Synchronous(targetModuleId, s_poll_abs, 350);
        } else if (targetModuleId == HD_ECU_BCM) {
            readSucceeded = UdsHandler::readBcmInputs0200Synchronous(targetModuleId, s_poll_bcm, 350);
        } else if (targetModuleId == HD_ECU_ECM) {
            readSucceeded = UdsHandler::readEcmInputs0200Synchronous(targetModuleId, s_poll_ecm, 380);
        } else if (findGenModule(targetModuleId)) {
            readSucceeded = UdsHandler::readGenInputs0200Synchronous(targetModuleId, s_poll_gen, 380);
        }

        // 2) Serialize straight into the shared frame buffer (sub-millisecond). The stream may have been
        //    stopped while the read was in flight -> drop the stale frame.
        if (readSucceeded && live_stream_0200_enabled && s_stream_mutex != nullptr &&
            xSemaphoreTake(s_stream_mutex, pdMS_TO_TICKS(20)) == pdTRUE) {
            size_t serializedLength = 0;
            if (targetModuleId == HD_ECU_ABS) {
                serializedLength = MainWebServer::serializeAbsInputs0200Json(s_poll_abs, s_stream_json, sizeof(s_stream_json), false);
            } else if (targetModuleId == HD_ECU_BCM) {
                serializedLength = MainWebServer::serializeBcmInputs0200Json(s_poll_bcm, s_stream_json, sizeof(s_stream_json), false);
            } else if (findGenModule(targetModuleId)) {
                serializedLength = MainWebServer::serializeGenInputs0200Json(s_poll_gen, s_stream_json, sizeof(s_stream_json), false);
            } else {
                serializedLength = MainWebServer::serializeEcmInputs0200Json(s_poll_ecm, s_stream_json, sizeof(s_stream_json), false);
            }
            s_stream_len = serializedLength;
            if (serializedLength > 0) s_stream_seq = s_stream_seq + 1;
            xSemaphoreGive(s_stream_mutex);
        }
    }
}

// ============================================================================
// Initialize Web Server & Register Diagnostic Endpoints
// ============================================================================
// Shared static response buffers for the HTTP API. The web server (WebServer::handleClient()) processes one
// request at a time on a single task, so these are safe to reuse across routes - doing so saves several KB of
// DRAM versus a separate static buffer per endpoint (each "static" local otherwise reserves .bss for the life
// of the program, not just while in use).
namespace HdWeb { char g_apiBufBig[9216]; }     // ecm/bcm/rad/spdo special catalog & profile responses (largest JSON; the radio speaker-configuration list alone is ~4 KB)
namespace HdWeb { char g_apiBufMed[3584]; }     // ecm/outputs + bcm/outputs catalog & profile responses, ecu/info/plan
namespace HdWeb { char g_apiBufSmall[1280]; }   // every other single-item JSON response (read/run/restore/raw/status/vin/item)

// ----------------------------------------------------------------------------
// BCM key-FOB helpers (shared by /api/bcm/fob_status and /api/bcm/fob_write).
// The CAN link here is a WiFi UDS-CAN bridge, so single transactions can time
// out or drop. These helpers lengthen timeouts and retry, and reads are only
// trusted once two attempts agree.
// ----------------------------------------------------------------------------

// Append the DID payload (everything past SID + 2 DID bytes) of a positive reply as uppercase hex.
namespace HdWeb {
void bcmPayloadHex(const UdsRawResult &rr, char *out, size_t outLen) {
    out[0] = 0;
    if (!rr.got_reply || !rr.positive || rr.len <= 3) return;
    size_t q = 0;
    for (uint8_t i = 3; i < rr.len && q + 2 < outLen; i++) q += snprintf(out + q, outLen - q, "%02X", rr.data[i]);
}
}  // namespace HdWeb

// Unlock the BCM (Security Access, BCM algorithm). A 0x0000 seed means "already unlocked / no key" and the
// key is NOT sent. Retries the seed request up to `tries` times for the flaky bridge. Returns true if unlocked.
namespace HdWeb {
bool bcmUnlockRetry(int tries) {
    for (int attempt = 0; attempt < tries; attempt++) {
        UdsRawResult r;
        uint8_t seedReq[2] = {0x27, 0x01};
        if (UdsHandler::rawTransaction(HD_ECU_BCM, seedReq, 2, r, 600) && r.positive && r.len >= 2) {
            uint8_t sl = (uint8_t)(r.len - 2);
            bool seedZero = true;
            for (uint8_t i = 0; i < sl; i++) if (r.data[2 + i]) seedZero = false;
            if (seedZero) return true;                                   // no unlock required
            uint8_t key[16], kl = 0;
            if (bcmComputeSecurityKey(&r.data[2], sl, key, &kl) && kl) {
                uint8_t kr2[18] = {0x27, 0x02}; memcpy(kr2 + 2, key, kl);
                UdsRawResult kr; UdsHandler::rawTransaction(HD_ECU_BCM, kr2, (uint8_t)(2 + kl), kr, 600);
                if (kr.got_reply && kr.positive) return true;
            }
        }
        yield();   // feed the watchdog between attempts
    }
    return false;
}
}  // namespace HdWeb

// Read a DID up to 6 times and only accept a value once ANY two reads agree (returns early then). Uses the
// same per-read budget that "Read ECU information" uses and never errors with (readDid: 500 ms + a short pause
// between tries) - that short-timeout-but-retry-often pattern is what makes it reliable over the WiFi bridge.
// If no two of the six agree, falls back to the first non-empty read. *confirmed is true only on a 2-of-N match.
namespace HdWeb {
void bcmReadDidConfirmed(uint8_t didHi, uint8_t didLo, char *out, size_t outLen, bool *confirmed) {
    out[0] = 0; *confirmed = false;
    char samples[6][40]; int ns = 0;
    for (int t = 0; t < 6; t++) {
        UdsRawResult rr;
        uint8_t q[3] = {0x22, didHi, didLo};
        if (UdsHandler::rawTransaction(HD_ECU_BCM, q, 3, rr, 500)) bcmPayloadHex(rr, samples[ns], sizeof(samples[ns]));
        else samples[ns][0] = 0;
        for (int p = 0; p < ns; p++) {
            if (samples[ns][0] && strcmp(samples[ns], samples[p]) == 0) {   // two reads agree -> trust it
                strncpy(out, samples[ns], outLen - 1); out[outLen - 1] = 0; *confirmed = true; return;
            }
        }
        ns++;
        delay(60);   // let the bridge settle between tries (and feed the watchdog), like readDid()
    }
    for (int p = 0; p < ns; p++) if (samples[p][0]) { strncpy(out, samples[p], outLen - 1); out[outLen - 1] = 0; return; }
}
}  // namespace HdWeb

// Parse a hex string (no separators) into bytes. Returns the byte count, 0 on malformed/odd-length input.
namespace HdWeb {
uint8_t bcmHexToBytes(const char *hex, uint8_t *out, uint8_t maxBytes) {
    size_t n = strlen(hex);
    if (n == 0 || (n & 1) || (n / 2) > maxBytes) return 0;
    auto nib = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        return -1;
    };
    for (size_t i = 0; i < n; i += 2) {
        int hiN = nib(hex[i]), loN = nib(hex[i + 1]);
        if (hiN < 0 || loN < 0) return 0;
        out[i / 2] = (uint8_t)((hiN << 4) | loN);
    }
    return (uint8_t)(n / 2);
}
}  // namespace HdWeb

// ----------------------------------------------------------------------------
// Hand Control (LHC 0x7E3 / RHC 0x7E5) "Cruise / Push-to-Talk side" special function now lives in its own
// module, same shape as the other ECUs - see LhcSpecial (src/modules/lhc/lhc_special.h/.cpp). The
// /api/lhc/special/* handlers below just delegate to it.

void MainWebServer::init() {
    const char *headerKeys[] = {"Upgrade", "Connection", "Sec-WebSocket-Key", "If-None-Match",
                                WebAuth::AUTH_HEADER_KEYS[0], WebAuth::AUTH_HEADER_KEYS[1], WebAuth::AUTH_HEADER_KEYS[2]};
    server.collectHeaders(headerKeys, sizeof(headerKeys) / sizeof(headerKeys[0]));
    WebAuth::registerRoutes(server);   // /api/login, /api/logout (public)
    onApi("/api/heartbeat", HTTP_POST, []() {   // HTTP fallback for the operator deadman (onApi notes it)
        server.send(200, "application/json", "{\"ok\":true}");
    });

    // ------------------------------------------------------------------------
    // 0. GET /ws - RFC 6455 WebSocket Upgrade Endpoint for Live Telemetry
    // ------------------------------------------------------------------------
    server.on("/ws", HTTP_GET, []() {
        // Browsers cannot set headers on a WebSocket upgrade: the session token comes as ?t=<token>.
        // The Origin check inside isAuthorized() also blocks cross-site WebSocket hijacking.
        if (!WebAuth::require(server, true)) return;
        if (!server.hasHeader("Sec-WebSocket-Key")) {
            server.send(400, "text/plain", "WebSocket Upgrade Required");
            return;
        }
        String wsKey = server.header("Sec-WebSocket-Key");
        wsKey.trim();
        String concat = wsKey + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";

        uint8_t sha1Hash[20];
        computeRfc6455Sha1((const uint8_t *)concat.c_str(), concat.length(), sha1Hash);

        char acceptBase64[40] = {0};
        encodeRfc6455Base64(sha1Hash, sizeof(sha1Hash), acceptBase64, sizeof(acceptBase64));

        WiFiClient client = server.client();
        if (client) {
            client.setNoDelay(true);
            client.print(
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Accept: " + String(acceptBase64) + "\r\n\r\n"
            );

            bool stored = false;
            for (size_t i = 0; i < MAX_WS_CLIENTS; i++) {
                if (!wsClients[i] || !wsClients[i].connected()) {
                    wsClients[i] = client;
                    wsClientWasConnected[i] = true;
                    wsRxLen[i] = 0;
                    stored = true;
                    break;
                }
            }
            if (!stored) {
                wsClients[0].stop();
                wsClients[0] = client;
                wsClientWasConnected[0] = true;
                wsRxLen[0] = 0;
            }
            Serial.println("[WS] Client connected to /ws telemetry stream.");
        }
    });

    // ------------------------------------------------------------------------
    // 1. Static Web UI Assets (Chunked zero-heap PROGMEM streaming)
    // ------------------------------------------------------------------------
    auto handleRootView = []() {
        Serial.println("[WEB] GET / -> Serving index.html (Resetting active ECU session)");
        if (abs_outputs_view_active || UdsHandler::isAbsOutputsPageActive()) {
            abs_outputs_view_active = false;
            outputs_view_active     = false;
            UdsHandler::cleanupAbsActuatorOutputs();
        } else if (EcmOutputs::pageActive() || EcmOutputs::anyOutputActive() || BcmOutputs::pageActive() || BcmOutputs::anyOutputActive() || AbsOutputs::pageActive() || AbsOutputs::anyOutputActive() || SpdoOutputs::pageActive() || SpdoOutputs::anyOutputActive() || BcmSpecial::pageActive() || AbsSpecial::pageActive() || SpdoSpecial::pageActive() || RadSpecial::pageActive() || LhcSpecial::pageActive()) {
            outputs_view_active = false;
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
        }
        MainWebServer::setLiveStream0200(false);
        UdsHandler::setTesterPresent(false, 0);
        UdsHandler::resetEcuFamilyLatch();
        settings.active_module_id = 0;
        settings.active_module_name[0] = '\0';
        sendProgmemAsset("text/html", INDEX_HTML_GZ, INDEX_HTML_GZ_LEN);
    };
    server.on("/", HTTP_GET, handleRootView);
    server.on("/index.html", HTTP_GET, handleRootView);
    server.on("/style.css", HTTP_GET, []() {
        sendProgmemAsset("text/css", STYLE_CSS_GZ, STYLE_CSS_GZ_LEN);
    });
    server.on("/main.js", HTTP_GET, []() {
        sendProgmemAsset("application/javascript", MAIN_JS_GZ, MAIN_JS_GZ_LEN);
    });

    // ------------------------------------------------------------------------
    // 2. GET /api/status - Device & HD Diagnostic Session Telemetry
    // ------------------------------------------------------------------------
    onApi("/api/status", HTTP_GET, []() {
        SystemMetrics snap;
        if (xSemaphoreTake(metricsMutex, pdMS_TO_TICKS(5)) == pdTRUE) {
            snap = metrics;
            xSemaphoreGive(metricsMutex);
        } else {
            snap = metrics;
        }

        const char *busStateStr = "RUNNING";
        if (snap.twai_state == 0) busStateStr = "STOPPED";
        else if (snap.twai_state == 2) busStateStr = "BUS-OFF";
        else if (snap.twai_state == 3) busStateStr = "RECOVERING";

        String ipStr = settings.wifi_ap_mode ? WiFi.softAPIP().toString() : WiFi.localIP().toString();
        int32_t rssi = settings.wifi_ap_mode ? -42 : WiFi.RSSI();

        char activeIdHex[16] = "NONE";
        if (settings.active_module_id != 0) {
            snprintf(activeIdHex, sizeof(activeIdHex), "0x%03lX", settings.active_module_id);
        }

        const char *canChipStr = (settings.can_chip_type == CAN_CHIP_TJA1043) ? "tja1043" : "plain";

        char json[960];
        snprintf(
            json,
            sizeof(json),
            "{\"app_name\":\"%s\",\"node_name\":\"%s\",\"copyright\":\"%s\",\"fw_version\":\"%s\",\"fw_build\":\"%s\","
            "\"chip\":\"%s\",\"rev\":%d,\"cpu_mhz\":%lu,\"uptime\":%lu,\"free_heap\":%lu,\"heap\":%lu,"
            "\"flash\":%lu,\"sketch_size\":%lu,\"ota_slot_size\":%u,\"mac\":\"%s\","
            "\"wifi_mode\":\"%s\",\"wifi_ssid\":\"%s\",\"nvs_ssid\":\"%s\",\"ip\":\"%s\",\"rssi\":%d,\"can_bitrate\":%lu,\"bus_state\":\"%s\","
            "\"active_module_id\":\"%s\",\"active_module_name\":\"%s\",\"tester_present\":%s,"
            "\"can_rx\":%lu,\"can_tx\":%lu,\"can_err\":%lu,\"uds_queries\":%lu,\"uds_replies\":%lu,\"safeboot_gpio\":%d,"
            "\"can_chip\":\"%s\",\"can_tx_pin\":%u,\"can_rx_pin\":%u,"
            "\"tja_stb_pin\":%u,\"tja_en_pin\":%u,\"tja_err_pin\":%u,\"tja_led_pin\":%u}",
            APP_NAME_STR,
            settings.node_name,
            APP_COPYRIGHT_STR,
            FIRMWARE_VERSION_STR,
            FIRMWARE_BUILD_NUM_STR,
            ESP.getChipModel(),
            ESP.getChipRevision(),
            ESP.getCpuFreqMHz(),
            millis() / 1000UL,
            ESP.getFreeHeap(),
            ESP.getFreeHeap(),
            ESP.getFlashChipSize(),
            ESP.getSketchSize(),
            OTA_PARTITION_SIZE_BYTES,
            WiFi.macAddress().c_str(),
            settings.wifi_ap_mode ? "AP" : "STA",
            settings.wifi_ap_mode ? settings.ap_ssid : settings.wifi_ssid,
            settings.wifi_ssid,
            ipStr.c_str(),
            (int)rssi,
            settings.can_bitrate / 1000U,
            busStateStr,
            activeIdHex,
            settings.active_module_name,
            UdsHandler::isTesterPresentEnabled() ? "true" : "false",
            snap.can_rx_count,
            snap.can_tx_count,
            snap.can_err_count,
            snap.uds_queries_count,
            snap.uds_replies_count,
            (int)SAFEBOOT_BUTTON_PIN,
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

    // ------------------------------------------------------------------------
    // 3. POST /api/module/select (and /api/uds/module/select)
    //    Select HD ECU & Start TesterPresent Keepalive (0x3E 0x00)
    // ------------------------------------------------------------------------
    auto handleModuleSelect = []() {
        uint32_t moduleId = 0x7E0;
        if (server.hasArg("id")) {
            String moduleIdArgText = server.arg("id");
            moduleIdArgText.trim();
            if (moduleIdArgText.startsWith("0x") || moduleIdArgText.startsWith("0X")) {
                moduleId = (uint32_t)strtoul(moduleIdArgText.c_str(), nullptr, 16);
            } else {
                moduleId = (uint32_t)moduleIdArgText.toInt();
            }
        }

        const char* moduleName = lookupModuleName(moduleId);
        if (settings.active_module_id != moduleId) {
            UdsHandler::resetEcuFamilyLatch();   // different ECU -> re-identify calibration/family
        }
        settings.active_module_id = moduleId;
        strncpy(settings.active_module_name, moduleName, sizeof(settings.active_module_name) - 1);
        settings.active_module_name[sizeof(settings.active_module_name) - 1] = '\0';

        Serial.printf("[WEB] POST /api/uds/module/select -> Active ECU: 0x%03lX (%s), Response ID: 0x%03lX\n",
                      moduleId, strlen(moduleName) ? moduleName : "CUSTOM", moduleId + 8);

        // Start 2-second TesterPresent keepalive on Core 0
        UdsHandler::setTesterPresent(true, moduleId);

        char json[256];
        snprintf(
            json,
            sizeof(json),
            "{\"ok\":true,\"id\":\"0x%03lX\",\"name\":\"%s\",\"response_id\":\"0x%03lX\",\"tester_present\":true}",
            moduleId,
            moduleName,
            moduleId + 8
        );
        server.send(200, "application/json", json);
    };

    onApi("/api/module/select", HTTP_POST, handleModuleSelect);
    onApi("/api/uds/module/select", HTTP_POST, handleModuleSelect);

    // ------------------------------------------------------------------------
    // 4. POST /api/module/exit (and /api/uds/module/exit) - Exit Module
    // ------------------------------------------------------------------------
    auto handleModuleExit = []() {
        if (settings.active_module_id != 0) {
            Serial.printf("[WEB] POST /api/uds/module/exit -> Exiting ECU 0x%03lX (%s)\n",
                          settings.active_module_id, settings.active_module_name);
        }
        if (abs_outputs_view_active || UdsHandler::isAbsOutputsPageActive()) {
            abs_outputs_view_active = false;
            outputs_view_active     = false;
            UdsHandler::cleanupAbsActuatorOutputs();
        } else if (EcmOutputs::pageActive() || EcmOutputs::anyOutputActive() || BcmOutputs::pageActive() || BcmOutputs::anyOutputActive() || AbsOutputs::pageActive() || AbsOutputs::anyOutputActive() || SpdoOutputs::pageActive() || SpdoOutputs::anyOutputActive() || BcmSpecial::pageActive() || AbsSpecial::pageActive() || SpdoSpecial::pageActive() || RadSpecial::pageActive() || LhcSpecial::pageActive()) {
            outputs_view_active = false;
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
        }
        MainWebServer::setLiveStream0200(false);
        UdsHandler::setTesterPresent(false, 0);
        UdsHandler::resetEcuFamilyLatch();
        settings.active_module_id = 0;
        settings.active_module_name[0] = '\0';
        server.send(200, "application/json", "{\"ok\":true,\"tester_present\":false}");
    };

    onApi("/api/module/exit", HTTP_POST, handleModuleExit);
    onApi("/api/uds/module/exit", HTTP_POST, handleModuleExit);

    // Route groups, one file each (src/core/routes_*.cpp).
    HdWeb::registerDiagnosticRoutes();   // read DID, ECU info, module search/scan, DTCs, live inputs
    HdWeb::registerOutputRoutes();       // actuator / output tests
    HdWeb::registerSpecialRoutes();      // per-module special functions
    HdWeb::registerToolRoutes();         // flags, DTC lookup, vehicle info, FOB/PIN, guided procedures, raw UDS
    HdWeb::registerSystemRoutes();       // config, reboot, safe boot, factory reset

    // Firmware updates are written from the safe-boot (factory) firmware only - see safe_boot.cpp /update.
    // The main app runs from ota_0 and cannot overwrite itself, so it has no upload endpoint.

    if (s_stream_mutex == nullptr) s_stream_mutex = xSemaphoreCreateMutex();
    if (s_poll_task_handle == nullptr) {
        xTaskCreatePinnedToCore(liveStreamPollTask, "udsPoll", 8192, nullptr, 2, &s_poll_task_handle, 1);
    }
    server.begin();
    Serial.printf("[WEB] %s v%s #%s (%s) HTTP Server started on port 80\n",
                  APP_NAME_STR, FIRMWARE_VERSION_STR, FIRMWARE_BUILD_NUM_STR, APP_COPYRIGHT_STR);
}
