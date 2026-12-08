# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""The small piece of RFC 6455 (WebSocket) the web UI needs: the handshake, text frames both ways, ping/pong and
close. Same limits as the firmware (src/core/ws_frame.h): client frames must be masked, unfragmented and small."""
from __future__ import annotations

import base64
import hashlib
import socket
import struct
import threading

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_CLIENT_FRAME = 512        # WS_RX_BUF_SIZE: UI commands are < 200 bytes


def accept_key(client_key: str) -> str:
    return base64.b64encode(hashlib.sha1((client_key.strip() + GUID).encode("ascii")).digest()).decode("ascii")


def encode_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    """A server -> client frame (never masked)."""
    head = bytes([0x80 | opcode])
    n = len(payload)
    if n <= 125:
        head += bytes([n])
    elif n <= 0xFFFF:
        head += bytes([126]) + struct.pack(">H", n)
    else:
        head += bytes([127]) + struct.pack(">Q", n)
    return head + payload


class ProtocolError(Exception):
    pass


class WebSocket:
    """One connected client. send_text() may be called from any thread; receive() from the reader thread only."""

    def __init__(self, sock: socket.socket, rfile=None):
        self.sock = sock
        self.rfile = rfile or sock.makefile("rb")
        self._send_lock = threading.Lock()
        self.closed = False

    def send_text(self, text: str) -> bool:
        return self._send(encode_frame(text.encode("utf-8")))

    def _send(self, data: bytes) -> bool:
        if self.closed:
            return False
        try:
            with self._send_lock:
                self.sock.sendall(data)
            return True
        except OSError:
            self.closed = True
            return False

    def _read_exact(self, n: int) -> bytes:
        data = self.rfile.read(n)
        if data is None or len(data) < n:
            raise ConnectionError("connection closed")
        return data

    def receive(self) -> str | None:
        """The next text message; None when the client closed the connection. Raises ProtocolError on a frame
        the firmware would also reject (unmasked, fragmented, too large)."""
        while True:
            b0, b1 = self._read_exact(2)
            fin, opcode = bool(b0 & 0x80), b0 & 0x0F
            masked, length = bool(b1 & 0x80), b1 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            if not masked:
                raise ProtocolError("client frames must be masked")
            if length > MAX_CLIENT_FRAME:
                raise ProtocolError("frame too large")
            mask = self._read_exact(4)
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(self._read_exact(length)))
            if not fin or opcode == 0x0:
                raise ProtocolError("fragmented frames not supported")
            if opcode == 0x8:                       # close
                self.close()
                return None
            if opcode == 0x9:                       # ping -> pong
                self._send(encode_frame(payload, 0xA))
                continue
            if opcode == 0x1:
                return payload.decode("utf-8", errors="replace")
            # pong / binary: ignored

    def close(self) -> None:
        if not self.closed:
            self._send(encode_frame(b"", 0x8))
            self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
