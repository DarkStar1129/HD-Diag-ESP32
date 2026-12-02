/**
 * ============================================================================
 * File      : src/core/ws_frame.h
 * Project   : HD Diag ESP32 - UDS Diagnostic Service Tester (ISO 14229 / ISO 15765-2)
 * Copyright : (c) 2026 Henzulea Daniel email: <zulea1@gmail.com>
 * License   : GNU General Public License v3.0 or later (GPL-3.0-or-later) - see LICENSE
 * Version   : see FIRMWARE_VERSION_STR / FIRMWARE_BUILD_NUM_STR in src/core/config.h
 * ============================================================================
 * RFC 6455 client-to-server frame decoder. Pure C++ (no Arduino) so it is unit-tested on the host
 * (test/test_ws_frame). Used by web_server.cpp's per-client receive buffer.
 * ============================================================================
 */
#pragma once
#include <stddef.h>
#include <stdint.h>

namespace WsFrame {

enum class Result {
    NeedMore,   // the frame has not fully arrived yet - keep the bytes and wait
    Frame,      // one complete frame: payload unmasked in place at buf + headerLen
    Error       // protocol violation - close the connection (reason in Info::error)
};

struct Info {
    bool        fin;
    uint8_t     opcode;      // 0x1 text, 0x8 close, 0x9 ping, 0xA pong, ...
    size_t      headerLen;   // bytes before the payload (incl. the 4-byte masking key)
    size_t      payloadLen;
    const char *error;       // set when Result::Error
};

// Decodes the frame at the start of buf[0..len). maxFrameLen bounds header + payload.
// Client frames must be masked (RFC 6455 5.1); 64-bit lengths are rejected (nothing the UI sends is that big).
inline Result parse(uint8_t *buf, size_t len, size_t maxFrameLen, Info &out) {
    out = Info{false, 0, 0, 0, nullptr};
    if (len < 2) return Result::NeedMore;
    out.fin    = (buf[0] & 0x80) != 0;
    out.opcode = buf[0] & 0x0F;
    const bool masked = (buf[1] & 0x80) != 0;
    size_t payloadLen = buf[1] & 0x7F;
    size_t headerLen  = 2;
    if (payloadLen == 126) {
        if (len < 4) return Result::NeedMore;
        payloadLen = ((size_t)buf[2] << 8) | buf[3];
        headerLen  = 4;
    } else if (payloadLen == 127) {
        out.error = "64-bit frame length not supported";
        return Result::Error;
    }
    if (!masked) { out.error = "unmasked client frame"; return Result::Error; }
    headerLen += 4;
    if (headerLen + payloadLen > maxFrameLen) { out.error = "frame too large"; return Result::Error; }
    if (len < headerLen + payloadLen) return Result::NeedMore;

    const uint8_t *maskKey = buf + headerLen - 4;
    uint8_t *payload = buf + headerLen;
    for (size_t i = 0; i < payloadLen; i++) payload[i] ^= maskKey[i % 4];
    out.headerLen  = headerLen;
    out.payloadLen = payloadLen;
    return Result::Frame;
}

}  // namespace WsFrame
