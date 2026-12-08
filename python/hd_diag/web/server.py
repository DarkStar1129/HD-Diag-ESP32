# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""`hd-diag web`: serve the firmware's own web UI (index.html / style.css / main.js, built from web_src/) from this
computer, with the same /api/... endpoints and /ws WebSocket, so a phone or tablet can use the laptop's CAN adapter.

Login works as on the ESP32 (web_auth.cpp): a password (random per run, printed in the terminal), session tokens in
the X-Auth-Token header (?t= on /ws), the Origin check, 5 failed logins -> 30 s lockout, 8 h idle expiry.
"""
from __future__ import annotations

import hmac
import json
import mimetypes
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qsl, urlsplit

from .api import FirmwareApi
from .outputs_api import OutputsApi
from .special_api import SpecialApi
from .ws import ProtocolError, WebSocket, accept_key

MAX_SESSIONS = 4
SESSION_IDLE_S = 8 * 3600
MAX_FAILED_LOGINS = 5
LOCKOUT_S = 30.0
TICK_S = 0.05
MAX_BODY = 64 * 1024
LOGIN_TEXT_FW = ("device password printed on the USB serial console at every boot (the same as the Wi-Fi AP "
                 "password).")
LOGIN_TEXT_LAPTOP = "password printed in the terminal running hd-diag web."
STATIC = {"/": "index.html", "/index.html": "index.html", "/style.css": "style.css", "/main.js": "main.js"}


def _asset(name: str) -> bytes:
    if name == "laptop.js":
        return resources.files("hd_diag.web").joinpath("laptop.js").read_bytes()
    data = resources.files("hd_diag.data").joinpath("web", name).read_bytes()
    if name == "main.js":
        text = data.decode()
        if LOGIN_TEXT_FW not in text:
            raise RuntimeError("main.js login text changed - update LOGIN_TEXT_FW in hd_diag/web/server.py")
        data = text.replace(LOGIN_TEXT_FW, LOGIN_TEXT_LAPTOP).encode()
    elif name == "index.html":
        data = data.decode().replace("</body>", '  <script src="/laptop.js"></script>\n</body>', 1).encode()
    return data


class Auth:
    """web_auth.cpp: sessions, lockout and the per-session disclaimer acceptance."""

    def __init__(self, password: str, clock=time.monotonic):
        self.password = password
        self.clock = clock
        self.sessions: dict[str, dict] = {}          # token -> {"last": t, "accepted": bool}
        self.failed = 0
        self.lockout_until = 0.0
        self.lock = threading.Lock()

    def login(self, password: str) -> tuple[int, dict]:
        with self.lock:
            now = self.clock()
            if now < self.lockout_until:
                return 429, {"ok": False, "error": "too_many_attempts"}
            if not hmac.compare_digest(password.encode(), self.password.encode()):
                self.failed += 1
                if self.failed >= MAX_FAILED_LOGINS:
                    self.failed = 0
                    self.lockout_until = now + LOCKOUT_S
                return 401, {"ok": False, "error": "wrong_password"}
            self.failed = 0
            self._expire(now)
            while len(self.sessions) >= MAX_SESSIONS:
                oldest = min(self.sessions, key=lambda t: self.sessions[t]["last"])
                del self.sessions[oldest]
            token = secrets.token_hex(16)
            self.sessions[token] = {"last": now, "accepted": False}
            return 200, {"ok": True, "token": token}

    def _expire(self, now: float) -> None:
        for token in [t for t, s in self.sessions.items() if now - s["last"] > SESSION_IDLE_S]:
            del self.sessions[token]

    def session(self, token: str | None) -> dict | None:
        if not token or len(token) != 32:
            return None
        with self.lock:
            now = self.clock()
            self._expire(now)
            for known, session in self.sessions.items():
                if hmac.compare_digest(known, token):
                    session["last"] = now
                    return session
        return None

    def logout(self, token: str | None) -> None:
        with self.lock:
            self.sessions.pop(token or "", None)


def _host(value: str) -> str:
    value = value.strip().lower()
    if "://" in value:
        value = value.split("://", 1)[1]
    value = value.split("/", 1)[0]
    if value.startswith("["):
        return value.split("]", 1)[0] + "]"
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


class WebServer:
    def __init__(self, conn, host: str = "127.0.0.1", port: int = 8080, password: str | None = None,
                 settings: dict | None = None, quiet: bool = True):
        self.conn = conn
        self.password = password or secrets.token_urlsafe(9)
        self.auth = Auth(self.password)
        self.clients: list[WebSocket] = []
        self.clients_lock = threading.Lock()
        self.api = FirmwareApi(conn, broadcast=self._broadcast, settings=settings)
        self.api.add_extension(OutputsApi(self.api))
        self.special = SpecialApi(self.api)
        self.api.add_extension(self.special)
        self.assets = {name: _asset(name) for name in ("index.html", "style.css", "main.js", "laptop.js")}
        self.quiet = quiet
        self._stop = threading.Event()
        handler = type("Handler", (_Handler,), {"app": self})
        self.httpd = ThreadingHTTPServer((host, port), handler)
        self.httpd.daemon_threads = True
        self._threads: list[threading.Thread] = []

    @property
    def port(self) -> int:
        return self.httpd.server_address[1]

    # ---- WebSocket clients ------------------------------------------------------------------------------------
    def _broadcast(self, text: str) -> None:
        with self.clients_lock:
            clients = list(self.clients)
        for ws in clients:
            if not ws.send_text(text):
                self._drop(ws)

    def _drop(self, ws: WebSocket) -> None:
        with self.clients_lock:
            if ws not in self.clients:
                return
            self.clients.remove(ws)
            remaining = len(self.clients)
        self.api.ws_clients = remaining
        ws.close()
        # failsafeReleaseAll(): the operator's page went away - give every output back to the ECUs.
        self.api.failsafe("websocket closed")

    def serve_ws(self, ws: WebSocket) -> None:
        with self.clients_lock:
            self.clients.append(ws)
            self.api.ws_clients = len(self.clients)
        try:
            while not self._stop.is_set():
                text = ws.receive()
                if text is None:
                    break
                self.api.ws_message(text)
        except (ProtocolError, OSError):
            pass
        finally:
            self._drop(ws)

    # ---- lifecycle --------------------------------------------------------------------------------------------
    def _tick_loop(self) -> None:
        while not self._stop.wait(TICK_S):
            try:
                self.api.tick()
            except Exception as exc:                     # keep the timers alive whatever one module does
                if not self.quiet:
                    print(f"tick: {exc}")

    def start(self) -> None:
        for target in (self.httpd.serve_forever, self._tick_loop):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self._threads.append(thread)

    def serve_forever(self) -> None:
        self.start()
        try:
            while not self._stop.wait(0.5):
                pass
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def stop(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        self.api.reset_module_state()
        with self.clients_lock:
            clients, self.clients = list(self.clients), []
        for ws in clients:
            ws.close()
        self.httpd.shutdown()
        self.httpd.server_close()


class _Handler(BaseHTTPRequestHandler):
    app: WebServer
    protocol_version = "HTTP/1.1"
    server_version = "hd-diag-web"

    def log_message(self, fmt, *args):
        if not self.app.quiet:
            super().log_message(fmt, *args)

    # ---- helpers ----------------------------------------------------------------------------------------------
    def _send(self, status: int, body: bytes, ctype: str = "application/json", extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj) -> None:
        self._send(status, json.dumps(obj, separators=(",", ":")).encode())

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        if not origin or origin == "null":
            return False
        return _host(origin) == _host(self.headers.get("Host", ""))

    def _args(self, query: str) -> dict[str, str]:
        args = dict(parse_qsl(query, keep_blank_values=True))
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ValueError("body too large")
        if length:
            body = self.rfile.read(length)
            if "application/x-www-form-urlencoded" in (self.headers.get("Content-Type") or ""):
                args.update(parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True))
        return args

    # ---- verbs ------------------------------------------------------------------------------------------------
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("HEAD")

    def do_POST(self):
        self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        url = urlsplit(self.path)
        path = url.path
        try:
            args = self._args(url.query)
        except ValueError:
            self._json(413, {"ok": False, "error": "too_large"})
            return
        if method in ("GET", "HEAD") and (path in STATIC or path == "/laptop.js"):
            name = STATIC.get(path, "laptop.js")
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self._send(200, self.app.assets[name], ctype)
            return
        if path == "/ws" and method == "GET":
            self._websocket(args)
            return
        if path == "/api/login" and method == "POST":
            if not self._origin_ok():
                self._json(403, {"ok": False, "error": "bad_origin"})
                return
            self._json(*self.app.auth.login(args.get("password", "")))
            return
        if path == "/api/logout" and method == "POST":
            self.app.auth.logout(self.headers.get("X-Auth-Token"))
            self._json(200, {"ok": True})
            return
        if not path.startswith("/api/"):
            self._json(404, {"ok": False, "error": "not found"})
            return
        session = self.app.auth.session(self.headers.get("X-Auth-Token")) if self._origin_ok() else None
        if session is None:
            self._json(401, {"ok": False, "error": "auth_required"})
            return
        if path == "/api/laptop/disclaimer" and method == "POST":
            session["accepted"] = True
            self._json(200, {"ok": True, "accepted": True})
            return
        if path == "/api/laptop/disclaimer" and method == "GET":
            from ..secure import DISCLAIMER
            self._json(200, {"ok": True, "accepted": session["accepted"], "text": DISCLAIMER})
            return
        try:
            status, body = self.app.api.handle(method, path, args, accepted=session["accepted"])
        except Exception as exc:                          # never leave the browser without an answer
            status, body = 500, {"ok": False, "error": "internal", "msg": f"hd-diag error: {exc}"}
        self._json(status, body)

    def _websocket(self, args: dict[str, str]) -> None:
        token = self.headers.get("X-Auth-Token") or args.get("t")
        if not self._origin_ok() or self.app.auth.session(token) is None:
            self._json(401, {"ok": False, "error": "auth_required"})
            return
        key = self.headers.get("Sec-WebSocket-Key")
        if "websocket" not in (self.headers.get("Upgrade") or "").lower() or not key:
            self._json(400, {"ok": False, "error": "websocket upgrade expected"})
            return
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept_key(key))
        self.end_headers()
        self.wfile.flush()
        self.close_connection = True
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.connection.settimeout(None)
        self.app.serve_ws(WebSocket(self.connection, self.rfile))
