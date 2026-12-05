#!/usr/bin/env python3
"""Tiny HTTP + raw WebSocket echo server used by the LocalServer smoke test."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, body, content_type="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Upgrade", "").lower() == "websocket":
            self.send_response(101, "Switching Protocols")
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", "dGVzdA==")
            self.end_headers()
            while True:
                data = self.connection.recv(4096)
                if not data:
                    break
                self.connection.sendall(data)
            return
        if self.path.startswith("/api/ping"):
            self._send(200, json.dumps({"ok": True, "path": self.path}).encode())
        elif self.path.startswith("/api/file"):
            self._send(200, b"0123456789" * 1000, "application/octet-stream")
        else:
            self._send(404, b'{"detail":"not found"}')

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        payload = {
            "method": "POST",
            "body": body.decode("utf-8", "replace"),
            "cookie": self.headers.get("Cookie", ""),
        }
        self._send(200, json.dumps(payload).encode())


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.2", 18000), Handler)
    print("mock backend on http://127.0.0.2:18000", flush=True)
    server.serve_forever()