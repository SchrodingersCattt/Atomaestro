"""Verify the final bytes on a real Werkzeug connection after a WS upgrade."""

import base64
import os
import socket
import threading

from flask import Flask
from werkzeug.serving import make_server

from mat_viewer.api.ws import register_ws_routes


def test_werkzeug_does_not_append_http_after_websocket_close(monkeypatch):
    class Backend:
        def websocket_snapshot(self, **kwargs):
            return {"version": 0}

    monkeypatch.delenv("ATOMAESTRO_API_TOKEN", raising=False)
    app = Flask(__name__)
    register_ws_routes(app, Backend())
    with make_server("127.0.0.1", 0, app) as server:
        thread = threading.Thread(target=server.handle_request, daemon=True)
        thread.start()
        with socket.create_connection(server.server_address, timeout=5) as client:
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            client.sendall((
                "GET /api/v2/ws HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{server.server_port}\r\n"
                "Connection: Upgrade\r\nUpgrade: websocket\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii"))
            with client.makefile("rb") as wire:
                assert wire.readline().split()[1] == b"101"
                while header := wire.readline():
                    if header == b"\r\n":
                        break
                # Read the short, uncompressed initial snapshot.
                opcode, length = wire.read(2)
                assert opcode == 0x81 and length < 126
                wire.read(length)
                # Masked client close (1000). Check through EOF because a WS
                # parser may silently discard an HTTP response after close.
                client.sendall(b"\x88\x82\x01\x02\x03\x04\x02\xea")
                assert wire.read() == b"\x88\x02\x03\xe8"
        thread.join(timeout=5)
        assert not thread.is_alive()
