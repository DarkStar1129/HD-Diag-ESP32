/**
 * ============================================================================
 * File      : src/core/web_auth.cpp
 * Project   : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright : (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License   : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/core/config.h
 * ============================================================================
 * See web_auth.h.
 * ============================================================================
 */
#include "web_auth.h"
#include "device_secrets.h"

namespace {

const size_t   MAX_SESSIONS        = 4;
const uint32_t SESSION_IDLE_MS     = 8UL * 60UL * 60UL * 1000UL;   // 8 h without any request
const uint8_t  MAX_FAILED_LOGINS   = 5;
const uint32_t LOGIN_LOCKOUT_MS    = 30UL * 1000UL;                 // after MAX_FAILED_LOGINS failures

struct Session {
    bool     used;
    char     token[33];
    uint32_t lastUseMs;
};

Session  s_sessions[MAX_SESSIONS] = {};
uint8_t  s_failedLogins           = 0;
uint32_t s_lockoutUntilMs         = 0;
portMUX_TYPE s_authMux            = portMUX_INITIALIZER_UNLOCKED;

void newToken(char out[33]) {
    uint8_t rnd[16];
    DeviceSecrets::randomBytes(rnd, sizeof(rnd));
    for (size_t i = 0; i < sizeof(rnd); i++) snprintf(out + i * 2, 3, "%02x", rnd[i]);
    out[32] = '\0';
}

bool tokenValid(const String &token) {
    if (token.length() != 32) return false;
    const uint32_t now = millis();
    bool ok = false;
    portENTER_CRITICAL(&s_authMux);
    for (size_t i = 0; i < MAX_SESSIONS; i++) {
        Session &s = s_sessions[i];
        if (!s.used) continue;
        if (now - s.lastUseMs > SESSION_IDLE_MS) { s.used = false; continue; }   // expired
        if (DeviceSecrets::constantTimeEquals(token.c_str(), s.token)) { s.lastUseMs = now; ok = true; }
    }
    portEXIT_CRITICAL(&s_authMux);
    return ok;
}

void storeSession(const char *token) {
    const uint32_t now = millis();
    portENTER_CRITICAL(&s_authMux);
    size_t slot = 0;
    uint32_t oldestAge = 0;
    for (size_t i = 0; i < MAX_SESSIONS; i++) {
        if (!s_sessions[i].used) { slot = i; break; }
        const uint32_t age = now - s_sessions[i].lastUseMs;
        if (age >= oldestAge) { oldestAge = age; slot = i; }   // evict the least recently used
    }
    s_sessions[slot].used = true;
    memcpy(s_sessions[slot].token, token, 33);
    s_sessions[slot].lastUseMs = now;
    portEXIT_CRITICAL(&s_authMux);
}

String extractHost(const String &value) {
    // "http://192.168.4.1:80/x" -> "192.168.4.1:80"; "192.168.4.1" -> "192.168.4.1"
    int start = value.indexOf("://");
    start = (start >= 0) ? start + 3 : 0;
    int end = value.indexOf('/', start);
    String host = (end >= 0) ? value.substring(start, end) : value.substring(start);
    host.toLowerCase();
    if (host.endsWith(":80")) host.remove(host.length() - 3);
    return host;
}

void sendUnauthorized(WebServer &server) {
    server.sendHeader("Cache-Control", "no-store");
    server.send(401, "application/json", "{\"ok\":false,\"error\":\"auth_required\"}");
}

}  // namespace

namespace WebAuth {

bool originAllowed(WebServer &server) {
    if (!server.hasHeader("Origin")) return true;   // non-browser client, or same-origin GET
    const String origin = server.header("Origin");
    if (origin.length() == 0 || origin == "null") return false;
    const String host = server.hasHeader("Host") ? server.header("Host") : server.hostHeader();
    return extractHost(origin) == extractHost(host);
}

bool isAuthorized(WebServer &server, bool allowQueryToken) {
    if (!originAllowed(server)) return false;
    if (server.hasHeader(TOKEN_HEADER) && tokenValid(server.header(TOKEN_HEADER))) return true;
    if (allowQueryToken && server.hasArg("t") && tokenValid(server.arg("t"))) return true;
    return false;
}

bool require(WebServer &server, bool allowQueryToken) {
    if (isAuthorized(server, allowQueryToken)) return true;
    sendUnauthorized(server);
    return false;
}

WebServer::THandlerFunction guard(WebServer &server, WebServer::THandlerFunction handler) {
    WebServer *srv = &server;
    return [srv, handler]() {
        if (!require(*srv)) return;
        handler();
    };
}

WebServer::THandlerFunction guardUpload(WebServer &server, WebServer::THandlerFunction uploadHandler) {
    WebServer *srv = &server;
    return [srv, uploadHandler]() {
        if (!isAuthorized(*srv)) return;   // drop every chunk of an unauthorized upload
        uploadHandler();
    };
}

void revokeAll() {
    portENTER_CRITICAL(&s_authMux);
    for (size_t i = 0; i < MAX_SESSIONS; i++) s_sessions[i].used = false;
    portEXIT_CRITICAL(&s_authMux);
}

void registerRoutes(WebServer &server) {
    WebServer *srv = &server;

    server.on("/api/login", HTTP_POST, [srv]() {
        srv->sendHeader("Cache-Control", "no-store");
        if (!originAllowed(*srv)) {
            srv->send(403, "application/json", "{\"ok\":false,\"error\":\"bad_origin\"}");
            return;
        }
        const uint32_t now = millis();
        if (s_lockoutUntilMs != 0 && (int32_t)(s_lockoutUntilMs - now) > 0) {
            srv->send(429, "application/json", "{\"ok\":false,\"error\":\"too_many_attempts\"}");
            return;
        }
        s_lockoutUntilMs = 0;

        const String submitted = srv->hasArg("password") ? srv->arg("password") : String();
        const String expected  = DeviceSecrets::adminPassword();
        if (expected.length() == 0 || !DeviceSecrets::constantTimeEquals(submitted.c_str(), expected.c_str())) {
            if (++s_failedLogins >= MAX_FAILED_LOGINS) {
                s_failedLogins   = 0;
                s_lockoutUntilMs = now + LOGIN_LOCKOUT_MS;
                Serial.println("[AUTH] Too many failed logins - locked for 30 s.");
            }
            Serial.printf("[AUTH] Failed login from %s\n", srv->client().remoteIP().toString().c_str());
            delay(400);   // slow down guessing
            srv->send(401, "application/json", "{\"ok\":false,\"error\":\"wrong_password\"}");
            return;
        }
        s_failedLogins = 0;
        char token[33];
        newToken(token);
        storeSession(token);
        Serial.printf("[AUTH] Login OK from %s\n", srv->client().remoteIP().toString().c_str());
        char json[64];
        snprintf(json, sizeof(json), "{\"ok\":true,\"token\":\"%s\"}", token);
        srv->send(200, "application/json", json);
    });

    server.on("/api/logout", HTTP_POST, [srv]() {
        if (srv->hasHeader(TOKEN_HEADER)) {
            const String token = srv->header(TOKEN_HEADER);
            portENTER_CRITICAL(&s_authMux);
            for (size_t i = 0; i < MAX_SESSIONS; i++) {
                if (s_sessions[i].used && token.length() == 32 &&
                    DeviceSecrets::constantTimeEquals(token.c_str(), s_sessions[i].token)) {
                    s_sessions[i].used = false;
                }
            }
            portEXIT_CRITICAL(&s_authMux);
        }
        srv->send(200, "application/json", "{\"ok\":true}");
    });
}

}  // namespace WebAuth
