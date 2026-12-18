"""Verify the final bytes on a real Werkzeug connection after a WS upgrade."""

import base64
import os
import socket
import threading
from unittest.mock import Mock

import pytest

from flask import Flask
from werkzeug.serving import make_server

from mat_viewer.api.ws import _finish_werkzeug_close, register_ws_routes
from mat_viewer.app.web_boundary import install_web_boundary


@pytest.mark.parametrize("version", ["v1", "v2"])
@pytest.mark.parametrize("mode", ["peer", "eof", "reject", "error", "boundary"])
def test_werkzeug_does_not_append_http_after_websocket_close(monkeypatch, caplog, version, mode):
    class Backend:
        def websocket_snapshot(self, **kwargs):
            if mode == "error":
                raise RuntimeError("snapshot failed")
            return {"version": 0}

    monkeypatch.delenv("ATOMAESTRO_API_TOKEN", raising=False)
    app = Flask(__name__)
    if mode == "boundary":
        install_web_boundary(app)
    origin = "Origin: https://example.invalid\r\n" if mode in ("reject", "boundary") else ""
    register_ws_routes(app, Backend())
    with make_server("127.0.0.1", 0, app) as server:
        thread = threading.Thread(target=server.handle_request, daemon=True)
        thread.start()
        with socket.create_connection(server.server_address, timeout=5) as client:
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            client.sendall((
                f"GET /api/{version}/ws HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{server.server_port}\r\n"
                "Connection: Upgrade\r\nUpgrade: websocket\r\n"
                f"{origin}Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii"))
            with client.makefile("rb") as wire:
                status = wire.readline().split()[1]
                if mode == "boundary":
                    assert status == b"403"
                else:
                    assert status == b"101"
                while header := wire.readline():
                    if header == b"\r\n":
                        break
                if mode in ("reject", "peer", "eof"):
                    opcode, length = wire.read(2)
                    assert opcode == 0x81 and length < 126
                    text = wire.read(length)
                    assert (b"cross-origin" if mode == "reject" else b"version") in text
                if mode == "peer":
                    # Masked client close with status 1000.
                    client.sendall(bytes.fromhex("88 82 01 02 03 04 02 ea"))
                elif mode == "eof":
                    client.shutdown(socket.SHUT_WR)
                # Check through EOF. A WS parser can discard trailing HTTP.
                tail = wire.read()
                if mode != "boundary":
                    expected = {"error": "88 02 03 f3", "eof": ""}
                    assert tail == bytes.fromhex(expected.get(mode, "88 02 03 e8"))
        thread.join(timeout=5)
        assert not thread.is_alive()
        if mode == "error":
            assert "RuntimeError: snapshot failed" in caplog.text


def test_stalled_reader_forces_abort_and_other_servers_keep_ownership(caplog):
    transport = Mock()
    ws = Mock(mode="gunicorn", connected=False)
    with Flask(__name__).test_request_context(environ_overrides={"werkzeug.socket": transport}):
        _finish_werkzeug_close(ws, 1000)
        transport.shutdown.assert_not_called()
        ws.mode = "werkzeug"
        ws.thread.is_alive.return_value = True
        _finish_werkzeug_close(ws, 1000)
        transport.shutdown.assert_called_once_with(socket.SHUT_RDWR)
        assert "aborting transport" in caplog.text
