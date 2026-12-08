# SPDX-License-Identifier: GPL-3.0-or-later
# Part of HD-Diag-ESP32 (based on ESP32-HD by Henzulea Daniel) - see LICENSE.
"""`hd-diag web`: the firmware's web UI and /api served from the laptop, against the simulated bike.

The API is tested directly (FirmwareApi.handle) and over HTTP / WebSocket (WebServer on a free port)."""
import base64
import http.client
import time
import json
import os
import socket
import struct

import pytest

from hd_diag.connection import open_connection
from hd_diag.secure import DISCLAIMER
from hd_diag.web import ws as wsproto
from hd_diag.web.api import FirmwareApi
from hd_diag.web.outputs_api import OutputsApi
from hd_diag.web.server import LOGIN_TEXT_LAPTOP, WebServer, _asset
from hd_diag.web.special_api import SpecialApi


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def conn():
    with open_connection("sim", sim_mode="engine_off") as c:
        yield c


@pytest.fixture
def api(conn):
    sent = []
    a = FirmwareApi(conn, broadcast=sent.append, clock=Clock())
    a.add_extension(OutputsApi(a))
    a.add_extension(SpecialApi(a))
    a.sent = sent
    return a


def call(api, method, path, accepted=False, **args):
    return api.handle(method, path, {k: str(v) for k, v in args.items()}, accepted=accepted)


# ---- assets -------------------------------------------------------------------------------------------------------
def test_assets_are_adapted_for_the_laptop():
    assert LOGIN_TEXT_LAPTOP in _asset("main.js").decode()
    assert "USB serial console at every boot" not in _asset("main.js").decode()
    index = _asset("index.html").decode()
    assert '<script src="/laptop.js"></script>' in index and index.index("/main.js") < index.index("/laptop.js")
    assert b"disclaimer_required" in _asset("laptop.js")


# ---- API on the simulated bike -------------------------------------------------------------------------------------
def test_status_and_unknown_routes(api):
    status, body = call(api, "GET", "/api/status")
    assert status == 200 and body["laptop"] and body["adapter"] == "Simulated bike"
    assert call(api, "GET", "/api/nope")[0] == 404
    status, body = call(api, "POST", "/api/reboot")
    assert status == 400 and "computer" in body["msg"]


def test_modules_dtcs_info_vin(api):
    _, body = call(api, "POST", "/api/uds/search_modules")
    assert {"ECM", "ABS", "BCM"} <= {m["acronym"] for m in body["modules"]}
    _, body = call(api, "POST", "/api/uds/read_dtc", id="0x7E0")
    assert body["ok"] and body["count"] >= 1 and body["dtcs"][0]["code"]
    _, plan = call(api, "POST", "/api/ecu/info/plan", id="0x7E0")
    assert plan["ok"] and plan["items"]
    _, item = call(api, "POST", "/api/ecu/info/item", id="0x7E0", i=0)
    assert item["ok"] and item["got"]
    _, vin = call(api, "POST", "/api/ecu/vin", id="0x7E0")
    assert vin["ok"] and len(vin["vin"]) == 17


def test_live_data_payloads(api):
    _, ecm = call(api, "POST", "/api/uds/inputs", id="0x7E0")
    assert ecm["ok"] and ecm["module"] == "ecm" and ecm["ecu_family"] in (1, 2, 3, 4)
    assert "battery_voltage" in ecm["data"] and "map" in ecm["data"]          # parameters + aliases
    assert api.sent and json.loads(api.sent[-1])["type"] == "live_data"       # pushed to the WebSocket too
    _, abs_ = call(api, "POST", "/api/uds/inputs", module="abs")
    assert abs_["ok"] and abs_["module"] == "abs" and "abs_family" in abs_
    _, rad = call(api, "POST", "/api/uds/inputs", id="0x7F1")
    assert rad["ok"] is False


def test_stream_needs_a_websocket_client(api):
    call(api, "POST", "/api/uds/inputs/stream", enable=1)
    api.clock.t += 1
    api.tick()
    assert not api.sent                                                      # nobody listening
    api.ws_clients = 1
    api.clock.t += 1
    api.tick()
    assert json.loads(api.sent[-1])["type"] == "live_data"


def test_outputs_neutral_interlock_and_deadman(api):
    _, cat = call(api, "GET", "/api/ecm/outputs")
    assert cat["event"] == "catalog" and cat["outputs"]
    key = next(o["key"] for o in cat["outputs"] if o["mode"] == 2)
    _, res = call(api, "POST", "/api/ecm/outputs/cmd", key=key, op="on")
    assert not res["ok"] and "neutral" in res["msg"]
    _, res = call(api, "POST", "/api/ecm/outputs/cmd", key=key, op="on", neutral=1)
    assert res["ok"], res
    _, st = call(api, "GET", "/api/ecm/outputs/status")
    assert st["outputs"][key]["s"] == 1
    api.clock.t += 5                                                         # no heartbeat for 5 s
    api.tick()
    assert any(json.loads(m).get("type") == "failsafe" for m in api.sent)
    _, st = call(api, "GET", "/api/ecm/outputs/status")
    assert st["outputs"][key]["s"] == 0
    assert call(api, "POST", "/api/ecm/outputs/exit")[1] == {"ok": True}


def test_websocket_drop_releases_outputs(api):
    _, cat = call(api, "GET", "/api/ecm/outputs")
    key = next(o["key"] for o in cat["outputs"] if o["mode"] == 2)
    assert call(api, "POST", "/api/ecm/outputs/cmd", key=key, op="on", neutral=1)[1]["ok"]
    api.failsafe("websocket closed")
    _, st = call(api, "GET", "/api/ecm/outputs/status")
    assert st["page"] is False and not st["outputs"]


def test_ecm_special_catalog_and_cfgbit(api, conn):
    _, cat = call(api, "GET", "/api/ecm/special")
    assert cat["type"] == "ecm_spc" and cat["functions"]
    toggle = next(f for f in cat["functions"] if f["type"] == 6)
    assert toggle["opts"] == ["Disabled", "Enabled"]
    _, read = call(api, "POST", "/api/ecm/special/read", key=toggle["key"])
    assert read["ok"] and read["option"] in (0, 1)
    want = 1 - read["option"]
    _, run = call(api, "POST", "/api/ecm/special/run", key=toggle["key"], value=want)
    assert run["ok"] and run["option"] == want and run["changed"]
    _, restore = call(api, "POST", "/api/ecm/special/restore", key=toggle["key"])
    assert restore["ok"]
    _, read2 = call(api, "POST", "/api/ecm/special/read", key=toggle["key"])
    assert read2["option"] == read["option"]
    _, status = call(api, "GET", "/api/ecm/special/status")
    assert status["event"] == "status" and status["backup"]
    assert call(api, "POST", "/api/ecm/special/exit")[1] == {"ok": True}


def test_config_modules(api):
    _, cat = call(api, "GET", "/api/bcm/special")
    keys = [f["key"] for f in cat["functions"]]
    assert cat["boost_label"] == "Anti-theft PIN" and keys.index("tpms11") == keys.index("fork_lock_switch") + 1
    _, read = call(api, "POST", "/api/bcm/special/read", key="sidecar")
    assert read["ok"] and read["text"]
    for kind in ("spdo", "rad"):
        _, cat = call(api, "GET", f"/api/{kind}/special")
        assert cat["type"] == f"{kind}_spc" and cat["functions"]
        _, read = call(api, "POST", f"/api/{kind}/special/read", key=cat["functions"][0]["key"])
        assert read["ok"], read
    _, cat = call(api, "GET", "/api/lhc/special")
    assert cat["functions"][0]["key"] == "hc_cruise"
    _, read = call(api, "POST", "/api/lhc/special/read", key="hc_cruise")
    assert read["ok"] and read["option"] in (0, 1)


def test_security_functions_need_the_disclaimer(api, conn):
    gated = [("POST", "/api/bcm/special/boost", {}), ("GET", "/api/bcm/pin_read", {}),
             ("GET", "/api/bcm/fob_status", {}), ("POST", "/api/bcm/special/tpms12/read", {}),
             ("POST", "/api/spdo/special/idblocks", {}),
             ("POST", "/api/abs/special/vin/write", {"vin": "1HD1KTP1XNB000001"})]
    for method, path, args in gated:
        status, body = call(api, method, path, **args)
        assert status == 403 and body["error"] == "disclaimer_required" and body["msg"] == DISCLAIMER, path
    assert conn.sim_modules["BCM"].dids[0x0141] == bytes([1, 2, 3, 4, 5, 0])
    status, body = call(api, "POST", "/api/bcm/special/boost", accepted=True)
    assert status == 200 and body["ok"] and body["value"] == "12345"
    _, body = call(api, "GET", "/api/bcm/fob_status", accepted=True)
    assert body["ok"] and body["fob1"] == "0102030405060708090A0B0C"
    _, body = call(api, "POST", "/api/spdo/special/idblocks", accepted=True)
    assert body["ok"] and len(body["blk157"]) >= 24


def test_abs_bleed_procedure(api):
    _, cat = call(api, "GET", "/api/abs/special")
    assert [f["proc"] for f in cat["functions"]] == ["abs_bleed_front", "abs_bleed_rear"]
    _, start = call(api, "POST", "/api/proc/start", id="abs_bleed_front")
    assert start["ok"] and start["active"] and start["prompt"]
    _, live = call(api, "GET", "/api/proc/live")
    assert live["ok"] and "mc_kpa" in live
    _, stop = call(api, "POST", "/api/proc/abort")
    assert stop["aborted"] and stop["kind"] == "abort"
    assert call(api, "POST", "/api/proc/start", id="nope")[1]["ok"] is False


# ---- HTTP + WebSocket ---------------------------------------------------------------------------------------------
@pytest.fixture
def server(conn):
    srv = WebServer(conn, port=0, password="s3cret-pass")
    srv.start()
    yield srv
    srv.stop()


def request(srv, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    h = {"Host": f"127.0.0.1:{srv.port}", **(headers or {})}
    if body is not None:
        h["Content-Type"] = "application/x-www-form-urlencoded"
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def login(srv):
    status, data = request(srv, "POST", "/api/login", "password=s3cret-pass")
    assert status == 200
    return json.loads(data)["token"]


def test_http_login_static_and_auth(server):
    status, page = request(server, "GET", "/")
    assert status == 200 and b"/laptop.js" in page
    assert request(server, "GET", "/main.js")[0] == 200
    assert request(server, "GET", "/api/status")[0] == 401
    token = login(server)
    status, data = request(server, "GET", "/api/status", headers={"X-Auth-Token": token})
    assert status == 200 and json.loads(data)["laptop"]
    status, _ = request(server, "GET", "/api/status",
                     headers={"X-Auth-Token": token, "Origin": "http://evil.example"})
    assert status == 401


def test_http_login_lockout(server):
    for _ in range(5):
        assert request(server, "POST", "/api/login", "password=wrong")[0] == 401
    assert request(server, "POST", "/api/login", "password=s3cret-pass")[0] == 429


def test_http_disclaimer_is_per_login(server):
    token = login(server)
    hdr = {"X-Auth-Token": token}
    status, data = request(server, "POST", "/api/bcm/special/boost", headers=hdr)
    assert status == 403 and json.loads(data)["error"] == "disclaimer_required"
    assert request(server, "POST", "/api/laptop/disclaimer", headers=hdr)[0] == 200
    status, data = request(server, "POST", "/api/bcm/special/boost", headers=hdr)
    assert status == 200 and json.loads(data)["value"] == "12345"
    other = {"X-Auth-Token": login(server)}
    assert request(server, "POST", "/api/bcm/special/boost", headers=other)[0] == 403
    # form-encoded bodies work as on the ESP32 (fob_write posts its serials in the body)
    status, data = request(server, "POST", "/api/bcm/fob_write", "s2=", headers=hdr)
    assert status == 200 and json.loads(data)["ok"] is False


def _ws_send(sock, text):
    payload = text.encode()
    mask = os.urandom(4)
    head = bytes((0x81, 0x80 | len(payload))) + mask
    sock.sendall(head + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))


def _ws_recv(sock):
    head = sock.recv(2, socket.MSG_WAITALL)
    length = head[1] & 0x7F
    if length == 126:
        length = struct.unpack(">H", sock.recv(2, socket.MSG_WAITALL))[0]
    elif length == 127:
        length = struct.unpack(">Q", sock.recv(8, socket.MSG_WAITALL))[0]
    return sock.recv(length, socket.MSG_WAITALL).decode()


def test_websocket_stream_and_failsafe(server):
    token = login(server)
    key = base64.b64encode(os.urandom(16)).decode()
    sock = socket.create_connection(("127.0.0.1", server.port), timeout=10)
    sock.sendall((f"GET /ws?t={token} HTTP/1.1\r\nHost: 127.0.0.1:{server.port}\r\nUpgrade: websocket\r\n"
                  f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    reply = b""
    while b"\r\n\r\n" not in reply:
        reply += sock.recv(1)
    assert b" 101 " in reply and wsproto.accept_key(key).encode() in reply
    _ws_send(sock, json.dumps({"action": "start_stream", "module": "ecm"}))
    for _ in range(20):
        msg = json.loads(_ws_recv(sock))
        if msg.get("type") == "live_data":
            break
    assert msg["module"] == "ecm" and "engine_speed" in msg["data"]
    hdr = {"X-Auth-Token": token}
    _, data = request(server, "GET", "/api/ecm/outputs", headers=hdr)
    out = next(o["key"] for o in json.loads(data)["outputs"] if o["mode"] == 2)
    _, data = request(server, "POST", f"/api/ecm/outputs/cmd?key={out}&op=on&neutral=1", headers=hdr)
    assert json.loads(data)["ok"]
    sock.close()                                                               # the page went away
    for _ in range(50):
        if not server.api.extensions[0].sessions:
            break
        time.sleep(0.05)
    assert not server.api.extensions[0].sessions                               # released and closed
    assert request(server, "GET", "/ws")[0] == 401                                # no token, no socket


def test_cli_web_command_options():
    from hd_diag.cli import build_parser
    args = build_parser().parse_args(["--adapter", "sim", "web", "--host", "0.0.0.0", "--http-port", "0",
                                      "--password", "pw"])
    assert (args.host, args.http_port, args.password) == ("0.0.0.0", 0, "pw") and args.func.__name__ == "cmd_web"
