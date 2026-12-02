// Host-side unit tests for the WebSocket frame decoder (pio test -e native).
// Copyright (C) 2026 Henzulea Daniel email: <zulea1@gmail.com>. SPDX-License-Identifier: GPL-3.0-or-later (see LICENSE).
#include <unity.h>
#include <string.h>
#include <string>
#include <vector>
#include "ws_frame.h"

void setUp() {}
void tearDown() {}

// Builds a masked client frame the way a browser does.
static std::vector<uint8_t> clientFrame(uint8_t opcode, const char *text, bool fin = true, bool masked = true) {
    const size_t n = strlen(text);
    std::vector<uint8_t> f;
    f.push_back((uint8_t)((fin ? 0x80 : 0x00) | opcode));
    if (n < 126) {
        f.push_back((uint8_t)((masked ? 0x80 : 0) | n));
    } else {
        f.push_back((uint8_t)((masked ? 0x80 : 0) | 126));
        f.push_back((uint8_t)(n >> 8));
        f.push_back((uint8_t)(n & 0xFF));
    }
    const uint8_t key[4] = {0x37, 0xFA, 0x21, 0x3D};
    if (masked) f.insert(f.end(), key, key + 4);
    for (size_t i = 0; i < n; i++) f.push_back((uint8_t)(text[i] ^ (masked ? key[i % 4] : 0)));
    return f;
}

static void test_complete_text_frame() {
    auto f = clientFrame(0x1, "{\"action\":\"heartbeat\"}");
    WsFrame::Info info;
    TEST_ASSERT_TRUE(WsFrame::parse(f.data(), f.size(), 512, info) == WsFrame::Result::Frame);
    TEST_ASSERT_TRUE(info.fin);
    TEST_ASSERT_EQUAL_UINT8(0x1, info.opcode);
    TEST_ASSERT_EQUAL_INT(6, (int)info.headerLen);
    TEST_ASSERT_EQUAL_INT((int)strlen("{\"action\":\"heartbeat\"}"), (int)info.payloadLen);
    TEST_ASSERT_TRUE(memcmp(f.data() + info.headerLen, "{\"action\":\"heartbeat\"}", info.payloadLen) == 0);
}

static void test_every_partial_prefix_needs_more() {
    auto f = clientFrame(0x1, "{\"action\":\"start_stream\",\"module\":\"abs\"}");
    for (size_t cut = 0; cut < f.size(); cut++) {
        std::vector<uint8_t> part(f.begin(), f.begin() + cut);
        WsFrame::Info info;
        TEST_ASSERT_TRUE(WsFrame::parse(part.data(), part.size(), 512, info) == WsFrame::Result::NeedMore);
    }
}

static void test_16bit_length() {
    std::string big(300, 'x');
    auto f = clientFrame(0x1, big.c_str());
    WsFrame::Info info;
    TEST_ASSERT_TRUE(WsFrame::parse(f.data(), f.size(), 512, info) == WsFrame::Result::Frame);
    TEST_ASSERT_EQUAL_INT(8, (int)info.headerLen);
    TEST_ASSERT_EQUAL_INT(300, (int)info.payloadLen);
    TEST_ASSERT_EQUAL_UINT8('x', f[info.headerLen + 299]);
}

static void test_two_frames_back_to_back() {
    auto a = clientFrame(0x1, "first");
    auto b = clientFrame(0x9, "");
    std::vector<uint8_t> both(a);
    both.insert(both.end(), b.begin(), b.end());
    WsFrame::Info info;
    TEST_ASSERT_TRUE(WsFrame::parse(both.data(), both.size(), 512, info) == WsFrame::Result::Frame);
    const size_t consumed = info.headerLen + info.payloadLen;
    TEST_ASSERT_EQUAL_INT((int)a.size(), (int)consumed);
    TEST_ASSERT_TRUE(WsFrame::parse(both.data() + consumed, both.size() - consumed, 512, info) == WsFrame::Result::Frame);
    TEST_ASSERT_EQUAL_UINT8(0x9, info.opcode);
    TEST_ASSERT_EQUAL_INT(0, (int)info.payloadLen);
}

static void test_protocol_errors() {
    WsFrame::Info info;
    auto unmasked = clientFrame(0x1, "hi", true, false);
    TEST_ASSERT_TRUE(WsFrame::parse(unmasked.data(), unmasked.size(), 512, info) == WsFrame::Result::Error);

    std::string big(600, 'y');
    auto tooBig = clientFrame(0x1, big.c_str());
    TEST_ASSERT_TRUE(WsFrame::parse(tooBig.data(), tooBig.size(), 512, info) == WsFrame::Result::Error);
    // Rejected from the header alone - no need to wait for 600 bytes that would never fit.
    TEST_ASSERT_TRUE(WsFrame::parse(tooBig.data(), 8, 512, info) == WsFrame::Result::Error);

    uint8_t len64[2] = {0x81, 0xFF};
    TEST_ASSERT_TRUE(WsFrame::parse(len64, 2, 512, info) == WsFrame::Result::Error);
}

int main(int, char **) {
    UNITY_BEGIN();
    RUN_TEST(test_complete_text_frame);
    RUN_TEST(test_every_partial_prefix_needs_more);
    RUN_TEST(test_16bit_length);
    RUN_TEST(test_two_frames_back_to_back);
    RUN_TEST(test_protocol_errors);
    return UNITY_END();
}
