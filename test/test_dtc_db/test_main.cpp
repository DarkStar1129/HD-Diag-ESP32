// Host-side unit tests for the offline DTC database (pio test -e native).
// Copyright (C) 2026 Henzulea Daniel email: <zulea1@gmail.com>. SPDX-License-Identifier: GPL-3.0-or-later (see LICENSE).
#include <unity.h>
#include <set>
#include <string>
#include "hd_dtc_db.h"

void setUp() {}
void tearDown() {}

static void test_codes_are_well_formed_and_unique() {
    std::set<std::string> seen;
    for (size_t i = 0; i < HD_DTC_DATABASE_SIZE; i++) {
        const char *code = HD_DTC_DATABASE[i].code;
        TEST_ASSERT_EQUAL_INT(5, (int)strlen(code));
        TEST_ASSERT_TRUE(strchr("PCBU", code[0]) != NULL);
        for (int k = 1; k < 5; k++) TEST_ASSERT_TRUE(isxdigit((unsigned char)code[k]) && !islower((unsigned char)code[k]));
        TEST_ASSERT_TRUE(seen.insert(code).second);                      // no duplicates
        const size_t descLen = strlen(HD_DTC_DATABASE[i].desc);
        TEST_ASSERT_TRUE(descLen > 0 && descLen < sizeof(HD_DTC_DATABASE[i].desc));   // fits, NUL-terminated
    }
}

static void test_size_matches_header_totals() {
    // Keep in step with the "Totals" line at the top of hd_dtc_db.h and the count quoted in the README / UI.
    TEST_ASSERT_EQUAL_INT(1695, (int)HD_DTC_DATABASE_SIZE);
}

static void test_lookup_known_and_new_codes() {
    TEST_ASSERT_EQUAL_STRING("VSS Control Module Fail", lookupHDDtcDescription("P0608"));
    TEST_ASSERT_EQUAL_STRING("Aux Relay Driver Circuit Fault", lookupHDDtcDescription("P1601"));
    TEST_ASSERT_EQUAL_STRING("Fuel Pump Short to Ground", lookupHDDtcDescription("p0628-00"));   // case + suffix ignored
}

static void test_lookup_fallbacks() {
    TEST_ASSERT_EQUAL_STRING("HD Powertrain / Engine Fault", lookupHDDtcDescription("P9999"));
    TEST_ASSERT_EQUAL_STRING("HD Diagnostic Trouble Code", lookupHDDtcDescription("X1"));
    TEST_ASSERT_EQUAL_STRING("HD Diagnostic Trouble Code", lookupHDDtcDescription(nullptr));
}

int main(int, char **) {
    UNITY_BEGIN();
    RUN_TEST(test_codes_are_well_formed_and_unique);
    RUN_TEST(test_size_matches_header_totals);
    RUN_TEST(test_lookup_known_and_new_codes);
    RUN_TEST(test_lookup_fallbacks);
    return UNITY_END();
}
