# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""A small UDS (ISO 14229) client - the request/response rules the firmware's uds_handler follows.

    client = UdsClient(transport)
    ecm = tables.module("ECM")
    vin = client.read_did(ecm, 0xF1EF)          # -> bytes after "62 F1 EF"
    dtcs = client.read_dtcs(ecm)                # -> list[DtcRecord]
"""
from __future__ import annotations

import time

from .dtc import DtcRecord, decode_read_dtc_response
from .tables import Module
from .transport import Transport

# P2 = normal reply window; P2* = extended window after "response pending" (NRC 0x78).
P2_TIMEOUT = 1.0
P2_STAR_TIMEOUT = 5.0
NRC_RESPONSE_PENDING = 0x78

SESSION_DEFAULT = 0x01
SESSION_EXTENDED = 0x03

NRC_NAMES = {
    0x10: "General Reject", 0x11: "Service Not Supported", 0x12: "Sub-Function Not Supported",
    0x13: "Incorrect Message Length Or Invalid Format", 0x14: "Response Too Long", 0x21: "Busy Repeat Request",
    0x22: "Conditions Not Correct", 0x24: "Request Sequence Error", 0x25: "No Response From Subnet Component",
    0x26: "Failure Prevents Execution Of Requested Action", 0x31: "Request Out Of Range",
    0x33: "Security Access Denied", 0x35: "Invalid Key", 0x36: "Exceeded Number Of Attempts",
    0x37: "Required Time Delay Not Expired", 0x70: "Upload Download Not Accepted", 0x72: "General Programming Failure",
    0x78: "Request Correctly Received - Response Pending", 0x7E: "Sub-Function Not Supported In Active Session",
    0x7F: "Service Not Supported In Active Session",
}


class UdsError(Exception):
    """Base class for diagnostic errors."""


class NoResponse(UdsError):
    """The module did not answer in time (not present, asleep, or the wiring/adapter is wrong)."""


class NegativeResponse(UdsError):
    def __init__(self, service: int, nrc: int):
        self.service = service
        self.nrc = nrc
        super().__init__(f"service 0x{service:02X} rejected: NRC 0x{nrc:02X} {NRC_NAMES.get(nrc, 'Unknown')}")


class UnexpectedResponse(UdsError):
    """The module answered something that is not a reply to our request."""


class UdsClient:
    def __init__(self, transport: Transport, timeout: float = P2_TIMEOUT, pending_timeout: float = P2_STAR_TIMEOUT):
        self.transport = transport
        self.timeout = timeout
        self.pending_timeout = pending_timeout

    # ---- core request/response ----------------------------------------------------------------------------
    def request(self, module: Module, payload: bytes, expect_response: bool = True) -> bytes | None:
        """Send `payload` to `module` and return its positive response (starting with service + 0x40).

        Handles NRC 0x78 (response pending) by waiting up to `pending_timeout` for the real answer, like the
        firmware's P2* handling. Raises NegativeResponse, NoResponse or UnexpectedResponse.
        """
        if not payload:
            raise ValueError("empty request")
        service = payload[0]
        self.transport.flush(module.request_id, module.response_id)
        self.transport.send(module.request_id, module.response_id, payload)
        if not expect_response:
            return None

        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise NoResponse(f"no response from {module.name} (0x{module.request_id:03X}) to "
                                 f"service 0x{service:02X}")
            reply = self.transport.receive(module.request_id, module.response_id, remaining)
            if reply is None:
                continue
            if len(reply) >= 3 and reply[0] == 0x7F and reply[1] == service:
                if reply[2] == NRC_RESPONSE_PENDING:
                    deadline = time.monotonic() + self.pending_timeout     # the module is still working on it
                    continue
                raise NegativeResponse(service, reply[2])
            if reply[0] == service + 0x40:
                return reply
            # Anything else is a stale or unrelated reply; keep waiting for ours.

    # ---- services ------------------------------------------------------------------------------------------
    def session(self, module: Module, session_type: int) -> bytes:
        """0x10 DiagnosticSessionControl."""
        return self.request(module, bytes([0x10, session_type]))

    def tester_present(self, module: Module, suppress_response: bool = True) -> None:
        """0x3E TesterPresent - with the suppress bit (3E 80) the module sends no reply, as the firmware does."""
        if suppress_response:
            self.request(module, b"\x3E\x80", expect_response=False)
        else:
            self.request(module, b"\x3E\x00")

    def read_did(self, module: Module, did: int) -> bytes:
        """0x22 ReadDataByIdentifier - returns the data bytes after "62 <DID>"."""
        reply = self.request(module, bytes([0x22, did >> 8, did & 0xFF]))
        if len(reply) < 3 or ((reply[1] << 8) | reply[2]) != did:
            raise UnexpectedResponse(f"reply is for a different DID: {reply[:3].hex(' ')}")
        return reply[3:]

    def read_dtcs(self, module: Module, status_mask: int = 0x09) -> list[DtcRecord]:
        """0x19 02 ReadDTCInformation by status mask (the firmware uses 0x09: test failed or confirmed)."""
        return decode_read_dtc_response(self.request(module, bytes([0x19, 0x02, status_mask])))

    def clear_dtcs(self, module: Module, group: int = 0xFFFFFF) -> None:
        """0x14 ClearDiagnosticInformation (FF FF FF = all groups)."""
        self.request(module, bytes([0x14, (group >> 16) & 0xFF, (group >> 8) & 0xFF, group & 0xFF]))
