#!/usr/bin/env python3
"""Smoke test for LocalServer: static files, HTTP proxy and WebSocket proxy."""

import http.client
import json
import socket
import sys
from pathlib import Path

HOST, PORT = "127.0.0.2", 18765
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else "  " + detail))
    if not condition:
        failures.append(name)


def request(method, path, body=None, headers=None):
    connection = http.client.HTTPConnection(HOST, PORT, timeout=10)
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse()
    data = response.read()
    connection.close()
    return response.status, data


status, data = request("GET", "/servers")
check("servers page falls back to SPA", status == 200 and b'<div id="app">' in data, f"status={status} len={len(data)}")

status, data = request("GET", "/")
check("bundled app index", status == 200 and b'<div id="app">' in data, f"status={status} len={len(data)}")

status, data = request("GET", "/settings")
check("SPA fallback", status == 200 and b'<div id="app">' in data, f"status={status} len={len(data)}")

status, data = request("GET", "/sw.js")
check("no-op service worker", status == 200 and b"skipWaiting" in data, f"status={status}")

assets = sorted(Path("assets/app/assets").glob("*.js"))
if assets:
    name = assets[0].name
    status, data = request("GET", "/assets/" + name)
    check("static asset", status == 200 and len(data) > 0, f"status={status} name={name}")
else:
    check("static asset", False, "assets/app/assets is empty")

status, data = request("GET", "/api/ping")
ok = False
try:
    ok = status == 200 and json.loads(data).get("ok") is True
except Exception:
    pass
check("HTTP proxy GET", ok, f"status={status} body={data[:80]!r}")

status, data = request("POST", "/api/echo", body="hello", headers={"Cookie": "a=b"})
ok = False
try:
    payload = json.loads(data)
    ok = status == 200 and payload.get("body") == "hello" and payload.get("cookie") == "a=b"
except Exception:
    pass
check("HTTP proxy POST", ok, f"status={status} body={data[:80]!r}")

try:
    client = socket.create_connection((HOST, PORT), timeout=10)
    request_text = (
        f"GET /ws/test HTTP/1.1\r\nHost: {HOST}:{PORT}\r\n"
        "Upgrade: websocket\r\nConnection: Upgrade\r\n"
        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    )
    client.sendall(request_text.encode())
    head = b""
    while b"\r\n\r\n" not in head:
        chunk = client.recv(4096)
        if not chunk:
            break
        head += chunk
    client.sendall(b"ping")
    echo = client.recv(4096)
    client.close()
    check("WebSocket proxy", b"101" in head and echo == b"ping", f"head={head[:40]!r} echo={echo!r}")
except Exception as exc:  # noqa: BLE001
    check("WebSocket proxy", False, repr(exc))

sys.exit(1 if failures else 0)