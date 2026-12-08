# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""Security functions against the simulated bike: the disclaimer gate, the BCM anti-theft PIN, key-fob
assignment, auto-arm, TPMS sensor IDs, ECM pairing and VIN (identity) writes."""
import pytest

from hd_diag import secure
from hd_diag.secure import (BcmSecurity, DisclaimerNotAccepted, EcmPairing, Identity, SecurityRefused,
                            mask_can_id)


def test_disclaimer_gates_every_function(bike_client, bike):
    bcm = BcmSecurity(bike_client)                       # accepted defaults to False
    for call in (bcm.pin_read, lambda: bcm.pin_write("12345"), bcm.fob_status, bcm.auto_arm_read,
                 bcm.tpms_sensor_read):
        with pytest.raises(DisclaimerNotAccepted):
            call()
    with pytest.raises(DisclaimerNotAccepted):
        EcmPairing(bike_client).run()
    with pytest.raises(DisclaimerNotAccepted):
        Identity(bike_client, "ABS").read_vin()
    assert bike["BCM"].session == 0x01                   # nothing was sent


def test_masked_frame():
    assert mask_can_id(0x532) and not mask_can_id(0x7E0)
    assert 0x532 in secure.MASKED_CAN_IDS


def test_pin_round_trip(bike_client, bike):
    bcm_mod = bike["BCM"]
    bcm = BcmSecurity(bike_client, accepted=True)
    assert bcm.pin_read() == "12345"
    assert bcm_mod.session == 0x01 and b"\x27\x01" in bcm_mod.requests_seen   # read is secured
    assert bcm.pin_write("97531") == "97531"
    assert bcm_mod.dids[0x0141] == bytes([9, 7, 5, 3, 1, 0]) and bcm_mod.session == 0x01
    assert bcm.pin_read() == "97531"
    assert "restored" in bcm.pin_restore() and bcm_mod.dids[0x0141] == bytes([1, 2, 3, 4, 5, 0])


def test_pin_digit_range_is_checked_before_sending(bike_client, bike):
    bcm = BcmSecurity(bike_client, accepted=True)
    for bad in ("1234", "12340", "12A45"):
        with pytest.raises(SecurityRefused, match="range is 1 - 9|exactly 5 digits"):
            bcm.pin_write(bad)
    assert bike["BCM"].dids[0x0141] == bytes([1, 2, 3, 4, 5, 0]) and not bike["BCM"].requests_seen


def test_pin_verification_failure_restores(bike_client, bike):
    bcm_mod = bike["BCM"]
    original = bcm_mod._write_did

    def stubborn(req):
        reply = original(req)
        if req[1:3] == b"\x01\x41":
            bcm_mod.dids[0x0141] = bytes([1, 2, 3, 4, 5, 0])      # refuse to keep the new PIN
        return reply
    bcm_mod._write_did = stubborn
    bcm = BcmSecurity(bike_client, accepted=True)
    with pytest.raises(SecurityRefused, match="verification failed - previous value written back"):
        bcm.pin_write("98765")
    assert bcm_mod.dids[0x0141] == bytes([1, 2, 3, 4, 5, 0]) and bcm_mod.session == 0x01


def test_fob_assign_writes_and_activates(bike_client, bike):
    bcm_mod = bike["BCM"]
    bcm = BcmSecurity(bike_client, accepted=True)
    status = bcm.fob_status()
    assert status.fob1 == "0102030405060708090A0B0C" and status.fob2 == "000000000000000000000000"
    written = bcm.fob_assign(2, "AA-BB-CC-DD-EE-FF-00-11-22-33-44-55")
    assert written == "AABBCCDDEEFF001122334455"
    assert bcm_mod.dids[0x0173] == bytes.fromhex("AABBCCDDEEFF001122334455")
    assert bytes.fromhex("2F310110") in bcm_mod.requests_seen        # slot-2 activate bit
    assert bcm_mod.session == 0x01 and not bcm_mod.unlocked


def test_fob_assign_validates(bike_client, bike):
    bcm = BcmSecurity(bike_client, accepted=True)
    with pytest.raises(SecurityRefused, match="slot must be 1 or 2"):
        bcm.fob_assign(3, "00" * 12)
    with pytest.raises(SecurityRefused, match="12 hex bytes"):
        bcm.fob_assign(1, "0102")


def test_fob_activation_failure_is_reported(bike_client, bike):
    bcm_mod = bike["BCM"]
    original = bcm_mod._io_control

    def refuse_activate(req):
        if req == bytes.fromhex("2F310108"):
            from hd_diag.sim.module import nrc
            return [nrc(0x2F, 0x22)]                      # conditions not correct (fob out of range)
        return original(req)
    bcm_mod._io_control = refuse_activate
    bcm = BcmSecurity(bike_client, accepted=True)
    with pytest.raises(SecurityRefused, match="FOB activation failed - hold the fob"):
        bcm.fob_assign(1, "00" * 12)
    assert bcm_mod.session == 0x01


def test_auto_arm(bike_client, bike):
    bcm_mod = bike["BCM"]
    bcm = BcmSecurity(bike_client, accepted=True)
    assert bcm.auto_arm_read() is False
    assert "enabled" in bcm.auto_arm_set(True)
    assert bcm_mod.dids[0x0138][0] & 0x02 and bcm_mod.session == 0x01
    assert "already enabled" in bcm.auto_arm_set(True)
    assert "restored" in bcm.auto_arm_restore() and not bcm_mod.dids[0x0138][0] & 0x02


def test_tpms(bike_client, bike):
    bcm_mod = bike["BCM"]
    bcm = BcmSecurity(bike_client, accepted=True)
    assert bcm.tpms_status_read() == 0x03
    sensors = bcm.tpms_sensor_read()
    assert sensors.front == "11-22-33-44" and sensors.rear == "55-66-77-88"
    with pytest.raises(SecurityRefused, match="Confirmation required"):
        bcm.tpms_sensor_write("01020304", "05060708")
    assert bike["BCM"].dids[0x0189] == bytes.fromhex("11223344")
    written = bcm.tpms_sensor_write("01-02-03-04", "05-06-07-08", confirmed=True)
    assert written.front == "01-02-03-04"
    assert bcm_mod.dids[0x0189] == bytes.fromhex("01020304") and bcm_mod.dids[0x018A] == bytes.fromhex("05060708")


def test_tpms_bad_id(bike_client, bike):
    bcm = BcmSecurity(bike_client, accepted=True)
    with pytest.raises(SecurityRefused, match="4 hex byte pairs"):
        bcm.tpms_sensor_write("0102", "05060708", confirmed=True)


def test_ecm_pairing(bike_client, bike, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    ecm = bike["ECM"]
    pair = EcmPairing(bike_client, accepted=True)
    assert "attempt a normal start" in pair.run()
    assert b"\x27\x01" in ecm.requests_seen and ecm.session == 0x01 and not ecm.unlocked
    assert not ecm.dtcs                                   # cleared during pairing


def test_vin_round_trip(bike_client, bike):
    abs_ = bike["ABS"]
    ident = Identity(bike_client, "ABS", accepted=True)
    assert ident.read_vin() == "1HD1KEL10FB600000"
    assert ident.write_vin("1HD1KEL10FB600001") == "VIN written and verified: 1HD1KEL10FB600001".split(": ")[1] \
        or "verified" in ident.message
    assert abs_.dids[0xF1EF] == b"1HD1KEL10FB600001" and b"\x27\x01" in abs_.requests_seen
    assert abs_.session == 0x01


def test_vin_length_is_checked(bike_client, bike):
    ident = Identity(bike_client, "ABS", accepted=True)
    with pytest.raises(SecurityRefused, match="exactly 17 characters"):
        ident.write_vin("TOOSHORT")
    assert bike["ABS"].dids[0xF1EF] == b"1HD1KEL10FB600000"


def test_vin_on_speedo_uses_f190(bike_client, bike):
    ident = Identity(bike_client, "SPEEDO", accepted=True)
    assert ident.read_vin() == "1HD1KEL10FB600000"
    assert ident._vin_did() == 0xF190                    # the speedometer has no F1EF
    ident.write_vin("5HD1KEL10FB600009")
    assert bike["SPEEDO"].dids[0xF190] == b"5HD1KEL10FB600009"
