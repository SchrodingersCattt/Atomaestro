"""Negative checks for the development-server web boundary.

Access control, preset paths, upload size, and cross-site entry are
covered here without starting the Dash viewer. Filename sanitization and
artifact-id checks stay in their existing owners; these tests only prove
the new boundary does not skip them.
"""

from __future__ import annotations

import argparse
import base64
import io
import logging
import os
from pathlib import Path

import pytest
from flask import Flask, jsonify, make_response

from mat_viewer.api.shared import register_error_handler
from mat_viewer.app.web_boundary import (
    ALLOW_EXTERNAL_PRESETS_ENV,
    API_TOKEN_ENV,
    DEFAULT_BIND_HOST,
    ERROR_AUTH,
    ERROR_CONTENT_TYPE,
    ERROR_CROSS_ORIGIN,
    ERROR_UPLOAD_SIZE,
    LAYOUT_FAILURE_SUMMARY,
    SESSION_COOKIE,
    UploadTooLarge,
    install_web_boundary,
    is_loopback_bind,
    is_loopback_peer,
    prepare_development_bind,
    preset_target_allowed,
    read_bounded,
    record_layout_failure,
    session_value,
)

_REMOTE = "203.0.113.10"
_TOKEN = "unit-test-token"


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
        hits["state"] += 1
        return jsonify({"ok": True, "body": True})

    @app.post("/_dash-update-component")
    def dash_callback():
        hits["dash"] += 1
        return jsonify({"ok": True})

    @app.get("/api/v2/ws")
    def websocket():
        hits["ws"] += 1
        return "ws"

    register_error_handler(app)
    install_web_boundary(app)
    return app.test_client(), hits, app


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
    monkeypatch.delenv(ALLOW_EXTERNAL_PRESETS_ENV, raising=False)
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
def test_loopback_bind_starts_without_a_token(host: str, capsys: pytest.CaptureFixture[str]) -> None:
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

    fresh = app.test_client()
    for host in ("localhost", "localhost:50001", "127.0.0.1", "127.0.0.1:50001", "[::1]:50001"):
        response = fresh.get("/api/v2/state", headers={"Host": host})
        assert response.status_code == 200, host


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


def test_upload_reader_stops_before_the_rest_of_the_body() -> None:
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

    huge = _Stream(b"a" * 1000)
    with pytest.raises(UploadTooLarge):
        read_bounded(huge, limit=32)
    assert huge.pos <= 32 + 64 * 1024
    assert huge.pos < len(huge.payload)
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


def test_upload_route_enforces_the_ceiling_and_forwards_the_filename(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mat_viewer.api.v2_state import register_state_routes
    from mat_viewer.app import web_boundary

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
    from flask import Blueprint

    blueprint = Blueprint("upload_v2", __name__, url_prefix="/api/v2")
    register_state_routes(blueprint, _Backend())
    app.register_blueprint(blueprint)
    register_error_handler(app)
    install_web_boundary(app)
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


def test_artifact_ids_are_still_rejected_before_path_use(tmp_path: Path) -> None:
    from mat_viewer.effects.errors import ValidationError
    from mat_viewer.workbench.artifacts import Artifacts

    artifacts = Artifacts(tmp_path)
    for raw in ("../x", "..", "/etc/passwd", "not-a-digest", "A" * 64, "g" * 64, "0" * 63):
        with pytest.raises(ValidationError, match="invalid scientific artifact ID"):
            artifacts.path(raw)


def test_websocket_handler_decides_before_any_snapshot() -> None:
    import inspect

    from mat_viewer.api.ws import register_ws_routes

    source = inspect.getsource(register_ws_routes)
    assert source.index("decide_request") < source.index("websocket_snapshot")
    assert source.index("if not decision.allowed") < source.index("websocket_snapshot")


def test_v1_preset_routes_delegate_without_a_client_flag() -> None:
    import inspect

    from mat_viewer.api import v1_legacy, v2_export

    legacy = inspect.getsource(v1_legacy.register_v1_routes)
    export = inspect.getsource(v2_export.register_export_routes)
    assert "return preset_save()" in legacy
    assert "return preset_load()" in legacy
    assert "allow_external" not in legacy
    assert 'request.args.get("allow_external"' not in export
    assert "save_preset(path=payload.get(\"path\"))" in export
    assert "load_preset_from_path(payload.get(\"path\"))" in export


def test_layout_failure_summary_omits_exception_text(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.ERROR, logger="mat_viewer.app.web_boundary")
    secret = "secret internal path"
    try:
        raise RuntimeError(secret)
    except RuntimeError:
        summary = record_layout_failure()
    source = Path(__file__).resolve().parents[2].joinpath("mat_viewer/app/factory.py").read_text(encoding="utf-8")
    upload = Path(__file__).resolve().parents[2].joinpath("mat_viewer/app/backend_io.py").read_text(encoding="utf-8")

    assert summary == LAYOUT_FAILURE_SUMMARY
    assert secret not in summary
    assert "Traceback" not in summary
    assert secret in caplog.text
    assert "tb[:500]" not in source
    assert "tb[:2000]" not in source
    assert "record_layout_failure" in source
    assert "record_upload_failure" in upload
    assert '{type(exc).__name__}' not in upload
