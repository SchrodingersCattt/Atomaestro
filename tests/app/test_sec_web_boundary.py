"""Negative checks for the development-server web boundary.

Access control, preset paths, upload size, and cross-site entry are
covered here without starting the Dash viewer. Filename sanitization and
artifact-id checks stay in their existing owners; these tests only prove
the new boundary does not skip them.
"""

from __future__ import annotations

import argparse
import base64
import importlib
import io
import json
import logging
import os
from pathlib import Path

import pytest
from flask import Flask, Request, jsonify, make_response, request

from mat_viewer.api.shared import register_error_handler
from mat_viewer.app.web_boundary import (
    ALLOW_EXTERNAL_PRESETS_ENV,
    API_TOKEN_ENV,
    DEFAULT_BIND_HOST,
    ERROR_AUTH,
    ERROR_BODY_SIZE,
    ERROR_CONTENT_TYPE,
    ERROR_CROSS_ORIGIN,
    ERROR_UPLOAD_SIZE,
    LAYOUT_FAILURE_SUMMARY,
    MIN_API_TOKEN_LENGTH,
    READ_CHUNK_BYTES,
    SESSION_COOKIE,
    UPLOAD_ERROR_DETAIL_CHARS,
    UPLOAD_FAILURE_SUMMARY,
    UploadTooLarge,
    has_proxy_headers,
    install_web_boundary,
    is_loopback_bind,
    is_loopback_peer,
    prepare_development_bind,
    preset_target_allowed,
    read_bounded,
    record_layout_failure,
    record_upload_failure,
    session_value,
    upload_failure_summary,
)

_REMOTE = "203.0.113.10"
_TOKEN = "unit-test-token-with-more-than-32-characters"
_PROXY_HEADERS = (
    {"Forwarded": "for=203.0.113.10;host=viewer.example"},
    {"X-Forwarded-For": "203.0.113.10"},
    {"X-Forwarded-Host": "viewer.example"},
    {"Via": "1.1 reverse-proxy"},
)


@pytest.fixture
def guarded(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(API_TOKEN_ENV, raising=False)
    monkeypatch.delenv(ALLOW_EXTERNAL_PRESETS_ENV, raising=False)
    hits = {"state": 0, "dash": 0, "ws": 0}
    app = Flask("sec-boundary")
    app.config["ATOMAESTRO_API_TOKEN"] = ""

    @app.get("/")
    def page():
        return "page"

    @app.get("/api/v2/state")
    def state_get():
        hits["state"] += 1
        response = make_response(jsonify({"ok": True}))
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Credentials"] = "true"
        return response

    @app.post("/api/v2/state")
    def state_post():
        body = request.get_json(silent=True)
        hits["state"] += 1
        return jsonify({"ok": True, "body": body})

    @app.post("/_dash-update-component")
    def dash_callback():
        raw = request.get_data()
        hits["dash"] += 1
        return jsonify({"ok": True, "bytes": len(raw)})

    @app.get("/api/v2/ws")
    def websocket():
        hits["ws"] += 1
        return "ws"

    register_error_handler(app)
    install_web_boundary(app)
    return app.test_client(), hits, app


def _chunked(body: bytes) -> dict:
    """Request kwargs for a body with no declared length.

    The development server marks a dechunked body ``wsgi.input_terminated``
    and werkzeug then ignores ``Content-Length`` because of the
    ``Transfer-Encoding`` header.
    """

    return {
        "input_stream": io.BytesIO(body),
        "headers": {"Transfer-Encoding": "chunked"},
        "environ_overrides": {"wsgi.input_terminated": True},
    }


def _multipart(payload: bytes, filename: str) -> tuple[bytes, str]:
    boundary = "atomaestro-test-boundary"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("ascii")
    tail = f"\r\n--{boundary}--\r\n".encode("ascii")
    return head + payload + tail, f"multipart/form-data; boundary={boundary}"


def test_serve_and_factory_parsers_default_to_loopback() -> None:
    from mat_viewer.app.factory import _build_parser
    from mat_viewer.cli import _build_serve_parser

    parser = argparse.ArgumentParser()
    _build_serve_parser(parser.add_subparsers(dest="command"))
    served = parser.parse_args(["serve"])
    factory_args = _build_parser().parse_args([])

    assert served.host == "127.0.0.1" == DEFAULT_BIND_HOST
    assert factory_args.host == DEFAULT_BIND_HOST
    assert served.allow_external_presets is False


def test_serve_flag_sets_the_external_preset_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # serve_main writes os.environ itself. Recording the variable first makes
    # monkeypatch restore it at teardown, so "1" does not leak into other tests.
    monkeypatch.setenv(ALLOW_EXTERNAL_PRESETS_ENV, "0")
    monkeypatch.delenv(ALLOW_EXTERNAL_PRESETS_ENV)
    seen: dict[str, object] = {}

    def fake_main(argv):
        seen["argv"] = list(argv)
        seen["env"] = os.environ.get(ALLOW_EXTERNAL_PRESETS_ENV)

    monkeypatch.setattr("mat_viewer.app.factory.main", fake_main)
    from mat_viewer.app.serve_cli import serve_main

    serve_main(
        argparse.Namespace(
            preset=None,
            host="127.0.0.1",
            port=50001,
            structure=None,
            cif=[],
            api_only=False,
            input=None,
            input_format=None,
            type_map=None,
            property_data=None,
            color_by=None,
            frame=0,
            allow_external_presets=True,
        )
    )
    assert seen["env"] == "1"
    assert seen["argv"][:2] == ["--host", "127.0.0.1"]


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "127.0.0.2", "[::1]"])
def test_loopback_bind_starts_without_a_token(
    host: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(API_TOKEN_ENV, raising=False)
    parser = argparse.ArgumentParser(prog="mat-vis")
    prepare_development_bind(parser, host)
    captured = capsys.readouterr()
    assert captured.err == ""
    assert is_loopback_bind(host)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.0.2.10", "example.com"])
def test_non_loopback_bind_without_a_token_is_refused(
    host: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(API_TOKEN_ENV, raising=False)
    parser = argparse.ArgumentParser(prog="mat-vis")
    with pytest.raises(SystemExit) as caught:
        prepare_development_bind(parser, host)
    assert caught.value.code == 2
    err = capsys.readouterr().err
    assert API_TOKEN_ENV in err
    assert "development server" in err


def test_blank_token_does_not_authorize_a_remote_bind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(API_TOKEN_ENV, "   ")
    parser = argparse.ArgumentParser(prog="mat-vis")
    with pytest.raises(SystemExit) as caught:
        prepare_development_bind(parser, "0.0.0.0")
    assert caught.value.code == 2


def test_remote_bind_warning_does_not_echo_the_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(API_TOKEN_ENV, _TOKEN)
    parser = argparse.ArgumentParser(prog="mat-vis")
    prepare_development_bind(parser, "0.0.0.0")
    captured = capsys.readouterr()
    assert "authenticate" in captured.err
    assert _TOKEN not in captured.err
    assert _TOKEN not in captured.out


def test_loopback_bind_with_a_token_says_local_clients_must_present_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(API_TOKEN_ENV, _TOKEN)
    prepare_development_bind(argparse.ArgumentParser(prog="mat-vis"), "127.0.0.1")
    err = capsys.readouterr().err
    assert API_TOKEN_ENV in err
    assert "local clients must present it" in err
    assert _TOKEN not in err


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_short_token_is_refused_at_startup(
    host: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    short = "s" * (MIN_API_TOKEN_LENGTH - 1)
    monkeypatch.setenv(API_TOKEN_ENV, short)
    with pytest.raises(SystemExit) as caught:
        prepare_development_bind(argparse.ArgumentParser(prog="mat-vis"), host)
    assert caught.value.code == 2
    err = capsys.readouterr().err
    assert f"at least {MIN_API_TOKEN_LENGTH} characters" in err
    assert short not in err

    app = Flask("short-token")
    with pytest.raises(ValueError, match=f"at least {MIN_API_TOKEN_LENGTH} characters") as raised:
        install_web_boundary(app)
    assert short not in str(raised.value)
    assert not app.config.get("ATOMAESTRO_BOUNDARY_INSTALLED")

    monkeypatch.delenv(API_TOKEN_ENV)
    configured = Flask("short-config-token")
    configured.config["ATOMAESTRO_API_TOKEN"] = short
    with pytest.raises(ValueError, match="at least"):
        install_web_boundary(configured)


def test_token_of_the_minimum_length_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    exact = "t" * MIN_API_TOKEN_LENGTH
    monkeypatch.setenv(API_TOKEN_ENV, exact)
    prepare_development_bind(argparse.ArgumentParser(prog="mat-vis"), "0.0.0.0")
    app = Flask("exact-token")
    install_web_boundary(app)
    assert app.config["ATOMAESTRO_API_TOKEN"] == exact


def test_mapped_loopback_peer_is_local_and_missing_peer_is_not() -> None:
    assert is_loopback_peer("::ffff:127.0.0.1")
    assert is_loopback_peer("127.0.0.1")
    assert not is_loopback_peer(_REMOTE)
    assert not is_loopback_peer(None)
    assert not is_loopback_peer("")


def test_loopback_json_and_same_origin_dash_stay_available(guarded) -> None:
    client, hits, _app = guarded
    page = client.get("/")
    state = client.post("/api/v2/state", json={"atom_scale": 1.0})
    dash = client.post(
        "/_dash-update-component",
        data=b"{}",
        content_type="application/json",
        headers={"Origin": "http://localhost", "Host": "localhost"},
    )
    mapped = client.get("/api/v2/state", environ_overrides={"REMOTE_ADDR": "::ffff:127.0.0.1"})

    assert page.status_code == 200
    assert state.status_code == 200
    assert state.get_json()["body"] == {"atom_scale": 1.0}
    assert dash.status_code == 200
    assert mapped.status_code == 200
    assert hits == {"state": 2, "dash": 1, "ws": 0}
    assert "Access-Control-Allow-Origin" not in mapped.headers
    assert "Access-Control-Allow-Credentials" not in mapped.headers


def test_cross_origin_api_websocket_and_dash_are_rejected(guarded) -> None:
    client, hits, _app = guarded
    evil = {"Origin": "https://evil.example"}
    api = client.post("/api/v2/state", json={"atom_scale": 1.0}, headers=evil)
    read = client.get("/api/v2/state", headers=evil)
    socket = client.get("/api/v2/ws", headers=evil)
    null_origin = client.post("/api/v2/state", json={"atom_scale": 1.0}, headers={"Origin": "null"})
    referer = client.get("/api/v2/state", headers={"Referer": "https://evil.example/x"})
    dash = client.post(
        "/_dash-update-component",
        data=b"{}",
        content_type="application/json",
        headers=evil,
    )
    plain = client.get("/api/v2/state", headers={"Origin": "http://localhost", "Host": "localhost"})

    assert api.status_code == 403
    assert read.status_code == 403
    assert socket.status_code == 403
    assert null_origin.status_code == 403
    assert referer.status_code == 403
    assert dash.status_code == 403
    assert dash.get_data(as_text=True) == ERROR_CROSS_ORIGIN
    assert "Traceback" not in dash.get_data(as_text=True)
    assert plain.status_code == 200
    assert hits["state"] == 1
    assert hits["dash"] == 0
    assert hits["ws"] == 0
    assert api.get_json()["error"] == ERROR_CROSS_ORIGIN
    assert "Access-Control-Allow-Origin" not in api.headers


def test_bodyless_delete_stays_available_and_cross_origin_delete_does_not() -> None:
    from mat_viewer.app.web_boundary import decide_request

    kwargs = dict(
        path="/api/v2/science/jobs/job-1",
        remote_addr="127.0.0.1",
        host="localhost",
        referer=None,
        content_type=None,
        authorization=None,
        token_header=None,
        session_cookie=None,
        api_token="",
    )
    allowed = decide_request(method="DELETE", origin=None, **kwargs)
    rejected = decide_request(method="DELETE", origin="https://evil.example", **kwargs)
    assert allowed.allowed
    assert rejected.allowed is False
    assert rejected.status == 403


def test_text_plain_and_form_mutations_are_rejected(guarded) -> None:
    client, hits, _app = guarded
    plain = client.post("/api/v2/state", data=b'{"atom_scale": 1}', content_type="text/plain")
    form = client.post(
        "/api/v2/state",
        data=b"atom_scale=1",
        content_type="application/x-www-form-urlencoded",
    )
    missing = client.post("/api/v2/state", data=b"{}")
    allowed = client.post(
        "/api/v2/state",
        data=b'{"atom_scale": 1}',
        content_type="application/json; charset=utf-8",
    )
    empty = client.post("/api/v2/state")
    upload = client.post(
        "/api/v2/state",
        data={"note": (io.BytesIO(b"cif"), "note.cif")},
    )

    assert plain.status_code == 415
    assert form.status_code == 415
    assert missing.status_code == 415
    assert allowed.status_code == 200
    assert empty.status_code == 200
    assert upload.status_code == 200
    assert plain.get_json()["error"] == ERROR_CONTENT_TYPE
    assert hits["state"] == 3


def test_untyped_chunked_body_is_judged_from_headers_without_reading_it(guarded) -> None:
    client, hits, _app = guarded
    payload = b'{"atom_scale": 1}'

    api = client.post("/api/v2/state", **_chunked(payload))
    dash = client.post("/_dash-update-component", **_chunked(payload))
    typed = client.post(
        "/api/v2/state", content_type="application/json", **_chunked(payload)
    )

    assert api.status_code == 415
    assert api.get_json()["error"] == ERROR_CONTENT_TYPE
    # A non-API POST is not inspected, and its view still gets every byte.
    assert dash.status_code == 200
    assert dash.get_json()["bytes"] == len(payload)
    assert typed.status_code == 200
    assert typed.get_json()["body"] == {"atom_scale": 1}
    assert hits["state"] == 1


def test_bodyless_perf_clear_post_returns_200(monkeypatch: pytest.MonkeyPatch) -> None:
    """``POST /api/v1/perf/clear`` has no body and no content type."""

    monkeypatch.delenv(API_TOKEN_ENV, raising=False)
    from flask import Blueprint

    from mat_viewer.api.v1_legacy import register_v1_routes
    from mat_viewer.api.v2_perf import register_perf_routes

    app = Flask("perf-clear-boundary")
    v1 = Blueprint("perf_clear_v1", __name__, url_prefix="/api/v1")
    register_v1_routes(
        v1,
        object(),
        {
            "_perf_payload": lambda: None,
            "healthz_v2": lambda: None,
            "upload_cif": lambda: None,
            "structures": lambda: None,
            "scene": lambda: None,
            "screenshot": lambda: None,
            "preset_save": lambda: None,
            "preset_load": lambda: None,
            "export_static": lambda: None,
            "export_cif": lambda: None,
        },
    )
    v2 = Blueprint("perf_clear_v2", __name__, url_prefix="/api/v2")
    register_perf_routes(v2, object())
    app.register_blueprint(v1)
    app.register_blueprint(v2)
    register_error_handler(app)
    install_web_boundary(app)
    client = app.test_client()

    cleared = client.post("/api/v1/perf/clear")
    also = client.post("/api/v2/perf/clear")
    form = client.post(
        "/api/v1/perf/clear",
        data=b"x=1",
        content_type="application/x-www-form-urlencoded",
    )

    assert cleared.status_code == 200
    assert cleared.get_json() == {"cleared": True}
    assert also.status_code == 200
    assert also.get_json() == {"cleared": True}
    assert form.status_code == 415


def test_documented_bodyless_posts_pass_the_mime_gate() -> None:
    from mat_viewer.app.web_boundary import decide_request

    for path in (
        "/api/v1/perf/clear",
        "/api/v2/perf/clear",
        "/api/v2/config/reload",
        "/api/v2/selection/all",
        "/api/v2/selection/invert",
        "/api/v2/operate/undo",
        "/api/v2/operate/redo",
    ):
        decision = decide_request(
            method="POST",
            path=path,
            remote_addr="127.0.0.1",
            host="127.0.0.1:50001",
            origin=None,
            referer=None,
            content_type=None,
            authorization=None,
            token_header=None,
            session_cookie=None,
            api_token="",
            untyped_body_present=False,
        )
        assert decision.allowed, path


def test_rebound_loopback_host_requires_a_token(guarded) -> None:
    client, hits, app = guarded
    evil = {
        "Host": "r.evil.example:50001",
        "Origin": "http://r.evil.example:50001",
    }
    unbound = client.post("/api/v2/state", json={"atom_scale": 1}, headers=evil)
    app.config["ATOMAESTRO_API_TOKEN"] = _TOKEN
    api = client.post("/api/v2/state", json={"atom_scale": 1}, headers=evil)
    dash = client.post(
        "/_dash-update-component",
        data=b"{}",
        content_type="application/json",
        headers=evil,
    )
    socket = client.get("/api/v2/ws", headers=evil)
    authed = client.post(
        "/api/v2/state",
        json={"atom_scale": 1},
        headers={**evil, "Authorization": f"Bearer {_TOKEN}"},
    )

    assert unbound.status_code == 401
    assert api.status_code == 401
    assert api.get_json()["error"] == ERROR_AUTH
    assert dash.status_code == 401
    assert dash.get_data(as_text=True) == ERROR_AUTH
    assert socket.status_code == 401
    assert authed.status_code == 200
    assert _TOKEN not in authed.get_data(as_text=True)
    assert hits == {"state": 1, "dash": 0, "ws": 0}

    # Without a configured token, a loopback Host keeps the local workflow.
    app.config["ATOMAESTRO_API_TOKEN"] = ""
    fresh = app.test_client()
    for host in ("localhost", "localhost:50001", "127.0.0.1", "127.0.0.1:50001", "[::1]:50001"):
        response = fresh.get("/api/v2/state", headers={"Host": host})
        assert response.status_code == 200, host


def test_configured_token_is_required_from_loopback_clients(guarded) -> None:
    # The test client's default peer is 127.0.0.1 and its Host is localhost.
    client, hits, app = guarded
    app.config["ATOMAESTRO_API_TOKEN"] = _TOKEN
    local: dict[str, str] = {}

    page = client.get("/", headers=local)
    api = client.get("/api/v2/state", headers=local)
    dash = client.post(
        "/_dash-update-component", data=b"{}", content_type="application/json", headers=local
    )
    socket = client.get("/api/v2/ws", headers={**local, "Upgrade": "websocket"})
    wrong = client.get("/api/v2/state", headers={**local, "Authorization": "Bearer " + "x" * 40})

    assert page.status_code == 401
    assert "WWW-Authenticate" in page.headers
    assert api.status_code == 401
    assert api.get_json()["error"] == ERROR_AUTH
    assert dash.status_code == 401
    assert socket.status_code == 401
    assert wrong.status_code == 401
    assert hits == {"state": 0, "dash": 0, "ws": 0}

    basic = base64.b64encode(b"anyone:" + _TOKEN.encode()).decode("ascii")
    browser = client.get("/", headers={**local, "Authorization": f"Basic {basic}"})
    followed = client.post(
        "/_dash-update-component", data=b"{}", content_type="application/json", headers=local
    )
    header = app.test_client().get("/api/v2/state", headers={**local, "X-Atomaestro-Token": _TOKEN})

    assert browser.status_code == 200
    assert SESSION_COOKIE in browser.headers.get("Set-Cookie", "")
    assert followed.status_code == 200
    assert header.status_code == 200
    assert hits == {"state": 1, "dash": 1, "ws": 0}


@pytest.mark.parametrize("proxy", _PROXY_HEADERS, ids=lambda item: next(iter(item)))
def test_proxy_headers_remove_the_loopback_exemption(guarded, proxy: dict) -> None:
    client, hits, app = guarded
    local = {"Host": "127.0.0.1:50001"}

    page = client.get("/", headers={**local, **proxy})
    api = client.get("/api/v2/state", headers={**local, **proxy})
    dash = client.post(
        "/_dash-update-component",
        data=b"{}",
        content_type="application/json",
        headers={**local, **proxy},
    )
    direct = client.get("/api/v2/state", headers=local)

    assert page.status_code == 401
    assert api.status_code == 401
    assert api.get_json()["error"] == ERROR_AUTH
    assert dash.status_code == 401
    assert direct.status_code == 200
    assert hits == {"state": 1, "dash": 0, "ws": 0}

    app.config["ATOMAESTRO_API_TOKEN"] = _TOKEN
    proxied = app.test_client().get(
        "/api/v2/state",
        headers={**local, **proxy, "Authorization": f"Bearer {_TOKEN}"},
    )
    assert proxied.status_code == 200


def test_proxy_header_detection_reads_names_only() -> None:
    for proxy in _PROXY_HEADERS:
        assert has_proxy_headers(proxy)
        assert has_proxy_headers({key.lower(): value for key, value in proxy.items()})
    assert has_proxy_headers({"X-Forwarded-Proto": "https"})
    assert not has_proxy_headers({"Host": "localhost", "Origin": "http://localhost"})
    assert not has_proxy_headers({"X-Forwarder": "not a proxy header"})


def test_non_loopback_requires_a_presented_secret_not_a_query_token(guarded) -> None:
    client, hits, app = guarded
    app.config["ATOMAESTRO_API_TOKEN"] = _TOKEN
    remote = {"REMOTE_ADDR": _REMOTE}
    page = client.get("/", environ_overrides=remote)
    denied = client.get("/api/v2/state", environ_overrides=remote)
    query = client.get(f"/api/v2/state?token={_TOKEN}", environ_overrides=remote)
    bearer = client.get(
        "/api/v2/state",
        headers={"Authorization": f"Bearer {_TOKEN}"},
        environ_overrides=remote,
    )
    cookie = bearer.headers.get("Set-Cookie", "")
    again = client.get("/api/v2/state", environ_overrides=remote)
    header = client.get(
        "/api/v2/state",
        headers={"X-Atomaestro-Token": _TOKEN},
        environ_overrides=remote,
    )
    basic = base64.b64encode(b"operator:" + _TOKEN.encode()).decode("ascii")
    password = client.get(
        "/",
        headers={"Authorization": f"Basic {basic}"},
        environ_overrides=remote,
    )
    wrong = app.test_client().get(
        "/api/v2/state",
        headers={"Authorization": "Bearer wrong-token"},
        environ_overrides=remote,
    )

    assert page.status_code == 401
    assert page.get_data(as_text=True) == ERROR_AUTH
    assert "WWW-Authenticate" in page.headers
    assert denied.status_code == 401
    assert query.status_code == 401
    assert denied.get_json()["error"] == ERROR_AUTH
    assert "WWW-Authenticate" in denied.headers
    assert _TOKEN not in denied.get_data(as_text=True)
    assert _TOKEN not in query.get_data(as_text=True)
    assert bearer.status_code == 200
    assert SESSION_COOKIE in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Strict" in cookie
    assert _TOKEN not in cookie
    assert session_value(_TOKEN) in cookie
    assert again.status_code == 200
    assert header.status_code == 200
    assert password.status_code == 200
    assert _TOKEN not in password.get_data(as_text=True)
    assert wrong.status_code == 401
    assert hits["state"] == 3


def test_preset_target_follows_the_server_switch(tmp_path: Path) -> None:
    root = tmp_path / "jail"
    root.mkdir()
    inside = root / "kept.json"
    outside = tmp_path / "outside.json"
    startup = tmp_path / "startup.json"
    assert preset_target_allowed(str(inside), safe_root=str(root), startup_path=str(startup), allow_external=False)
    assert preset_target_allowed(str(startup), safe_root=str(root), startup_path=str(startup), allow_external=False)
    assert not preset_target_allowed(
        str(outside), safe_root=str(root), startup_path=str(startup), allow_external=False
    )
    assert preset_target_allowed(str(outside), safe_root=str(root), startup_path=str(startup), allow_external=True)


def test_upload_reader_stops_one_byte_past_the_limit() -> None:
    class _Stream:
        def __init__(self, payload: bytes) -> None:
            self.payload = payload
            self.pos = 0

        def read(self, size: int = -1) -> bytes:
            if self.pos >= len(self.payload):
                return b""
            take = len(self.payload) - self.pos if size is None or size < 0 else size
            piece = self.payload[self.pos : self.pos + take]
            self.pos += len(piece)
            return piece

    # The limit spans more than one read chunk, so the final read must be
    # shortened to the remaining room instead of a full chunk.
    limit = READ_CHUNK_BYTES + 10
    huge = _Stream(b"a" * (3 * READ_CHUNK_BYTES))
    with pytest.raises(UploadTooLarge):
        read_bounded(huge, limit=limit)
    assert huge.pos == limit + 1

    small = _Stream(b"a" * 1000)
    with pytest.raises(UploadTooLarge):
        read_bounded(small, limit=32)
    assert small.pos == 33
    assert read_bounded(_Stream(b"abcd"), limit=4) == b"abcd"

    class _Greedy:
        def __init__(self) -> None:
            self.calls = 0

        def read(self, _size: int = -1) -> bytes:
            self.calls += 1
            return b"" if self.calls > 1 else b"x" * 5000

    greedy = _Greedy()
    with pytest.raises(UploadTooLarge):
        read_bounded(greedy, limit=32)
    assert greedy.calls == 1


class _ReadOnlyLimitRequest(Request):
    """Flask before 3.1: ``max_content_length`` is a property without a setter."""

    @property
    def max_content_length(self):
        return None


def _upload_app(monkeypatch: pytest.MonkeyPatch, request_class) -> tuple[Flask, dict]:
    from flask import Blueprint

    from mat_viewer.api.v2_state import register_state_routes

    seen: dict[str, object] = {}

    class _Bundle:
        def metadata(self):
            return {"name": "kept"}

    class _Backend:
        def add_uploaded_file_bytes(self, data, filename):
            seen["data"] = data
            seen["filename"] = filename
            return _Bundle()

        def upload_scene_id(self, _bundle):
            return None

    monkeypatch.delenv(API_TOKEN_ENV, raising=False)
    app = Flask("upload-boundary")
    app.request_class = request_class
    blueprint = Blueprint("upload_v2", __name__, url_prefix="/api/v2")
    register_state_routes(blueprint, _Backend())
    app.register_blueprint(blueprint)
    register_error_handler(app)
    install_web_boundary(app)
    return app, seen


def test_upload_route_enforces_the_ceiling_and_forwards_the_filename(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mat_viewer.app import web_boundary

    app, seen = _upload_app(monkeypatch, Request)
    client = app.test_client()

    monkeypatch.setattr(web_boundary, "MAX_UPLOAD_BYTES", 8)
    monkeypatch.setattr(web_boundary, "UPLOAD_FRAMING_BYTES", 1024 * 1024)
    oversized = client.post(
        "/api/v2/upload",
        data={"file": (io.BytesIO(b"a" * 64), "too-big.cif")},
    )
    assert oversized.status_code == 413
    assert oversized.get_json()["error"] == ERROR_UPLOAD_SIZE
    assert "filename" not in seen

    monkeypatch.setattr(web_boundary, "MAX_UPLOAD_BYTES", 16)
    monkeypatch.setattr(web_boundary, "UPLOAD_FRAMING_BYTES", 0)
    framed = client.post(
        "/api/v2/upload",
        data={"file": (io.BytesIO(b"abcdef"), "../../x.cif")},
    )
    assert framed.status_code == 413
    assert framed.get_json()["error"] == ERROR_UPLOAD_SIZE
    assert "filename" not in seen

    monkeypatch.setattr(web_boundary, "MAX_UPLOAD_BYTES", 1024)
    monkeypatch.setattr(web_boundary, "UPLOAD_FRAMING_BYTES", 64 * 1024)
    accepted = client.post(
        "/api/v2/upload",
        data={"file": (io.BytesIO(b"data"), "../../x.cif")},
    )
    assert accepted.status_code == 200
    assert seen["data"] == b"data"
    assert seen["filename"] == "../../x.cif"


@pytest.mark.parametrize(
    "request_class", [Request, _ReadOnlyLimitRequest], ids=["flask-request", "read-only-limit"]
)
def test_upload_ceiling_holds_without_the_flask_3_1_setter(
    monkeypatch: pytest.MonkeyPatch, request_class
) -> None:
    """Declared and chunked bodies stop at the ceiling on either request class."""

    from mat_viewer.app import web_boundary

    app, seen = _upload_app(monkeypatch, request_class)
    if request_class is _ReadOnlyLimitRequest:
        with app.test_request_context("/api/v2/upload", method="POST"):
            with pytest.raises(AttributeError):
                request.max_content_length = 1
    monkeypatch.setattr(web_boundary, "MAX_UPLOAD_BYTES", 1024)
    monkeypatch.setattr(web_boundary, "UPLOAD_FRAMING_BYTES", 256)
    limit = 1024 + 256
    client = app.test_client()
    big, big_type = _multipart(b"a" * (4 * limit), "big.cif")

    declared = client.post("/api/v2/upload", data=big, content_type=big_type)
    chunked_kwargs = _chunked(big)
    stream = chunked_kwargs["input_stream"]
    chunked = client.post("/api/v2/upload", content_type=big_type, **chunked_kwargs)

    assert declared.status_code == 413
    assert declared.get_json()["error"] == ERROR_UPLOAD_SIZE
    assert chunked.status_code == 413
    assert chunked.get_json()["error"] == ERROR_UPLOAD_SIZE
    assert stream.tell() <= limit + 1
    assert "filename" not in seen

    small, small_type = _multipart(b"data", "small.cif")
    fits = client.post("/api/v2/upload", content_type=small_type, **_chunked(small))
    assert fits.status_code == 200
    assert seen["data"] == b"data"
    assert seen["filename"] == "small.cif"


def test_every_request_body_has_a_global_ceiling(
    guarded, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mat_viewer.app import web_boundary

    client, hits, _app = guarded
    monkeypatch.setattr(web_boundary, "MAX_REQUEST_BYTES", 64)
    large = {"atom_scale": 1.0, "label": "x" * 200}
    raw = json.dumps(large).encode("utf-8")

    api = client.post("/api/v2/state", json=large)
    multipart = client.post(
        "/api/v2/state",
        data={"note": (io.BytesIO(b"n" * 200), "note.cif")},
    )
    dash = client.post("/_dash-update-component", data=raw, content_type="application/json")
    api_chunked = client.post(
        "/api/v2/state", content_type="application/json", **_chunked(raw)
    )
    dash_chunked = client.post(
        "/_dash-update-component", content_type="application/json", **_chunked(raw)
    )
    fits = client.post("/api/v2/state", json={"atom_scale": 1.0})

    for response in (api, multipart, api_chunked):
        assert response.status_code == 413
        assert response.get_json()["error"] == ERROR_BODY_SIZE
    for response in (dash, dash_chunked):
        assert response.status_code == 413
        assert response.get_data(as_text=True) == ERROR_BODY_SIZE
    assert fits.status_code == 200
    assert hits == {"state": 1, "dash": 0, "ws": 0}


def test_artifact_ids_are_still_rejected_before_path_use(tmp_path: Path) -> None:
    from mat_viewer.effects.errors import ValidationError
    from mat_viewer.workbench.artifacts import Artifacts

    artifacts = Artifacts(tmp_path)
    for raw in ("../x", "..", "/etc/passwd", "not-a-digest", "A" * 64, "g" * 64, "0" * 63):
        with pytest.raises(ValidationError, match="invalid scientific artifact ID"):
            artifacts.path(raw)


def test_websocket_handler_rejects_before_any_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    from mat_viewer.api import ws

    monkeypatch.delenv(API_TOKEN_ENV, raising=False)
    routes = {}

    class Sock:
        def __init__(self, server):
            pass

        def route(self, path, **kwargs):
            def register(fn):
                routes[path] = fn
                return fn

            return register

    class Backend:
        snapshots = 0

        def websocket_snapshot(self, **_kwargs):
            Backend.snapshots += 1
            raise AssertionError("a rejected socket must not build a snapshot")

    class Socket:
        def __init__(self):
            self.sent = []

        def send(self, message):
            self.sent.append(json.loads(message))

        def receive(self, **_kwargs):
            raise AssertionError("a rejected socket must not read messages")

    monkeypatch.setattr(ws, "Sock", Sock)
    ws.register_ws_routes(object(), Backend())
    assert routes["/api/v1/ws"] is routes["/api/v2/ws"]
    server = Flask("ws-boundary")

    cases = (
        ({"REMOTE_ADDR": _REMOTE}, {}, "", ERROR_AUTH),
        ({"REMOTE_ADDR": "127.0.0.1"}, {"Origin": "https://evil.example"}, "", ERROR_CROSS_ORIGIN),
        ({"REMOTE_ADDR": "127.0.0.1"}, {"X-Forwarded-For": _REMOTE}, "", ERROR_AUTH),
        ({"REMOTE_ADDR": "127.0.0.1"}, {}, _TOKEN, ERROR_AUTH),
    )
    for environ, headers, token, error in cases:
        server.config["ATOMAESTRO_API_TOKEN"] = token
        socket = Socket()
        with server.test_request_context("/api/v2/ws", environ_base=environ, headers=headers):
            routes["/api/v2/ws"](socket)
        assert socket.sent == [{"error": error}], (environ, headers)
    assert Backend.snapshots == 0


def test_v1_and_v2_preset_routes_ignore_a_client_external_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from flask import Blueprint

    from mat_viewer.api.v1_legacy import register_v1_routes
    from mat_viewer.api.v2_export import register_export_routes

    monkeypatch.delenv(API_TOKEN_ENV, raising=False)
    calls: list[tuple[str, object]] = []

    class _Backend:
        # No ``allow_external`` keyword: passing one would fail the request.
        def save_preset(self, path=None):
            calls.append(("save", path))
            return {"path": path}

        def load_preset_from_path(self, path):
            calls.append(("load", path))
            return {"path": path}

    backend = _Backend()
    app = Flask("preset-routes")
    v2 = Blueprint("preset_routes_v2", __name__, url_prefix="/api/v2")
    handlers = {
        name: (lambda: None)
        for name in ("_perf_payload", "healthz_v2", "upload_cif", "structures", "scene")
    }
    handlers.update(register_export_routes(v2, backend))
    v1 = Blueprint("preset_routes_v1", __name__, url_prefix="/api/v1")
    register_v1_routes(v1, backend, handlers)
    app.register_blueprint(v2)
    app.register_blueprint(v1)
    register_error_handler(app)
    install_web_boundary(app)
    client = app.test_client()

    for prefix in ("/api/v1", "/api/v2"):
        for action in ("save", "load"):
            response = client.post(
                f"{prefix}/preset/{action}?allow_external=true",
                json={"path": "kept.json", "allow_external": True},
            )
            assert response.status_code == 200, (prefix, action)
            assert response.get_json() == {"path": "kept.json"}
            assert calls[-1] == (action, "kept.json")
    assert len(calls) == 4


def test_layout_failure_summary_omits_exception_text(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.ERROR, logger="mat_viewer.app.web_boundary")
    secret = "secret internal path"
    try:
        raise RuntimeError(secret)
    except RuntimeError:
        summary = record_layout_failure()

    assert summary == LAYOUT_FAILURE_SUMMARY
    assert secret not in summary
    assert "Traceback" not in summary
    assert secret in caplog.text


def test_upload_failure_summary_is_one_sanitized_line(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.ERROR, logger="mat_viewer.app.web_boundary")
    # A quoted path may contain spaces, as a Windows profile directory can.
    target = tmp_path / "private-dir" / "upload.cif"
    quoted = ValueError(f"cannot parse '{target}' near line 3\nTraceback (most recent call last):")
    try:
        raise quoted
    except ValueError as exc:
        logged = record_upload_failure("upload.cif", exc)
    bare = [
        upload_failure_summary(RuntimeError(f"{raw}:12:5: syntax error"))
        for raw in ("/srv/private-dir/upload.cif", "C:\\data\\private-dir\\upload.cif")
    ]

    assert logged == f"{UPLOAD_FAILURE_SUMMARY}: cannot parse 'upload.cif' near line 3"
    assert bare == [f"{UPLOAD_FAILURE_SUMMARY}: upload.cif:12:5: syntax error"] * 2
    assert upload_failure_summary(ValueError("invalid type symbol Fe3+")) == (
        f"{UPLOAD_FAILURE_SUMMARY}: invalid type symbol Fe3+"
    )
    assert upload_failure_summary(ValueError("Expected '/' or 'and/or' at 1/2")) == (
        f"{UPLOAD_FAILURE_SUMMARY}: Expected '/' or 'and/or' at 1/2"
    )
    assert upload_failure_summary(RuntimeError("")) == UPLOAD_FAILURE_SUMMARY
    for summary in (logged, *bare):
        assert "private-dir" not in summary
        assert str(tmp_path) not in summary
        assert "ValueError" not in summary
        assert "Traceback" not in summary
        assert "\n" not in summary
    long = upload_failure_summary(ValueError("x" * (3 * UPLOAD_ERROR_DETAIL_CHARS)))
    assert len(long) <= len(UPLOAD_FAILURE_SUMMARY) + 2 + UPLOAD_ERROR_DETAIL_CHARS
    assert long.endswith("...")
    assert "private-dir" in caplog.text


def _asset_name() -> str:
    from mat_viewer.app.build_info import frontend_asset_dir

    return sorted(path.name for path in Path(frontend_asset_dir()).glob("*.js"))[0]


def test_create_app_entry_points_pass_the_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(API_TOKEN_ENV, raising=False)
    from mat_viewer.app import create_app

    app = create_app(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        asset = app.get_asset_url(_asset_name())
        client = app.server.test_client()
        page = client.get("/")
        layout = client.get("/_dash-layout")
        dependencies = client.get("/_dash-dependencies")
        # Flask serves assets from an open file; close each 200 response so
        # the handle does not surface as an unraisable ResourceWarning.
        script = client.get(asset)
        script_status, script_data = script.status_code, script.data
        script.close()

        assert page.status_code == 200
        assert layout.status_code == 200, layout.get_data(as_text=True)[:500]
        assert "crystal-graph" in layout.get_data(as_text=True)
        assert dependencies.status_code == 200
        assert script_status == 200
        assert script_data

        remote = {"REMOTE_ADDR": _REMOTE}
        assert client.get("/_dash-layout", environ_overrides=remote).status_code == 401
        assert client.get(asset, environ_overrides=remote).status_code == 401
        socket = client.get(
            "/api/v2/ws",
            headers={"Upgrade": "websocket", "Connection": "Upgrade"},
            environ_overrides=remote,
        )
        assert socket.status_code == 401

        app.server.config["ATOMAESTRO_API_TOKEN"] = _TOKEN
        local = app.server.test_client()
        assert local.get("/_dash-layout").status_code == 401
        assert local.get(asset).status_code == 401
        signed_in = local.get("/_dash-layout", headers={"Authorization": f"Bearer {_TOKEN}"})
        assert signed_in.status_code == 200
        signed_asset = local.get(asset)
        signed_asset_status = signed_asset.status_code
        signed_asset.close()
        assert signed_asset_status == 200
    finally:
        app.crystal_backend.close(wait=True)


def test_create_app_layout_failure_serves_only_the_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv(API_TOKEN_ENV, raising=False)
    caplog.set_level(logging.ERROR, logger="mat_viewer.app.web_boundary")
    from mat_viewer.app import create_app

    factory = importlib.import_module("mat_viewer.app.factory")
    secret = "secret internal path"
    app = create_app(preset_path=str(tmp_path / "preset.json"), root_dir=str(tmp_path))
    try:
        client = app.server.test_client()
        assert client.get("/_dash-layout").status_code == 200

        def explode(*_args, **_kwargs):
            raise RuntimeError(secret)

        monkeypatch.setattr(factory, "status_bar_parts", explode)
        failed = client.get("/_dash-layout")
        body = failed.get_data(as_text=True)

        assert failed.status_code == 200, body[:500]
        assert "Layout generation failed" in body
        assert secret not in body
        assert "Traceback" not in body
        assert secret in caplog.text
    finally:
        app.crystal_backend.close(wait=True)
