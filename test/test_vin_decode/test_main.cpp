// Host-side unit tests for the VIN decoder (pio test -e native). Pure C++, no Arduino.
// Copyright (C) 2026 Henzulea Daniel email: <zulea1@gmail.com>. SPDX-License-Identifier: GPL-3.0-or-later (see LICENSE).
#include <unity.h>
#include <string.h>
#include "vin_decode.h"

void setUp() {}
void tearDown() {}

static void test_touring_2015() {
    VinInfo info;
    TEST_ASSERT_TRUE(vinDecode("1HD1KEL10FB600000", info));
    TEST_ASSERT_EQUAL_STRING("Harley Davidson", info.manufacturer);
    TEST_ASSERT_EQUAL_STRING("Touring", info.model);
    TEST_ASSERT_EQUAL_INT(2015, info.year);
    TEST_ASSERT_EQUAL_STRING("USA", info.country);
    TEST_ASSERT_NOT_NULL(strstr(info.engine, "Twin Cam 103"));
}

static void test_softail_m8_2019() {
    VinInfo info;
    TEST_ASSERT_TRUE(vinDecode("1HD1YBJ12KB000000", info));
    TEST_ASSERT_EQUAL_STRING("Softail", info.model);
    TEST_ASSERT_EQUAL_INT(2019, info.year);
    TEST_ASSERT_NOT_NULL(strstr(info.engine, "Milwaukee-Eight"));
    TEST_ASSERT_EQUAL_STRING("2018-", info.range);
}

static void test_rejects_garbage() {
    VinInfo info;
    TEST_ASSERT_FALSE(vinDecode("XYZ", info));
    TEST_ASSERT_FALSE(vinDecode("", info));
    TEST_ASSERT_EQUAL_INT(0, info.year);
}

int main(int, char **) {
    UNITY_BEGIN();
    RUN_TEST(test_touring_2015);
    RUN_TEST(test_softail_m8_2019);
    RUN_TEST(test_rejects_garbage);
    return UNITY_END();
}
