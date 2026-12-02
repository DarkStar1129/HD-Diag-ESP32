/**
 * ============================================================================
 * File      : src/core/web_auth.h
 * Project   : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright : (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License   : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/core/config.h
 * ============================================================================
 *
 * Web UI login + session tokens, shared by the main app and the safe-boot firmware.
 *
 *  - POST /api/login   (form field "password")  -> {"ok":true,"token":"<32 hex>"}
 *  - POST /api/logout  (token header)            -> {"ok":true}
 *
 * Every protected request must carry the token in the "X-Auth-Token" header. WebSocket
 * upgrades (where browsers cannot set headers) pass it as the "t" query argument instead.
 * A custom header also defeats cross-site request forgery: a page on another origin cannot
 * attach it without a CORS preflight, which this server never approves.
 *
 * Tokens live in RAM only (a reboot logs everyone out), expire after SESSION_IDLE_MS without
 * use, and at most MAX_SESSIONS are kept (oldest is evicted). Failed logins are rate limited.
 * ============================================================================
 */
#pragma once
#include <Arduino.h>
#include <WebServer.h>

namespace WebAuth {

static const char *const TOKEN_HEADER = "X-Auth-Token";

// Header names the server must collect for auth. Pass these to WebServer::collectHeaders()
// (merged with any other headers the server needs).
inline const char *AUTH_HEADER_KEYS[] = {"X-Auth-Token", "Origin", "Host"};   // non-const pointers: matches collectHeaders()
inline const size_t AUTH_HEADER_KEY_COUNT = 3;

// Registers /api/login and /api/logout on the given server.
void registerRoutes(WebServer &server);

// True if the current request carries a valid session token (header, or "t" arg if allowQueryToken).
bool isAuthorized(WebServer &server, bool allowQueryToken = false);

// isAuthorized(), and if not, sends a 401 JSON reply. Use as: if (!WebAuth::require(server)) return;
bool require(WebServer &server, bool allowQueryToken = false);

// True if the request has no Origin header, or its Origin host matches the Host header.
bool originAllowed(WebServer &server);

// Wraps a handler so it only runs for authorized requests.
WebServer::THandlerFunction guard(WebServer &server, WebServer::THandlerFunction handler);

// Wraps a file-upload callback: chunks of unauthorized uploads are dropped (never reach flash).
// The final (non-upload) handler must still be wrapped with guard().
WebServer::THandlerFunction guardUpload(WebServer &server, WebServer::THandlerFunction uploadHandler);

// Logs out every session (e.g. after the admin password changes).
void revokeAll();

}  // namespace WebAuth
