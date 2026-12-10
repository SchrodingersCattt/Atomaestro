"""Startup and request boundary for the development web server.

The Flask ``app.run`` server is a single-process local tool. It is not a
production WSGI boundary, and it does not trust forwarded client headers.
Loopback is the default listen address. A non-loopback bind is refused
unless the operator supplied ``ATOMAESTRO_API_TOKEN`` in the environment.
That token is never read from a query string and is not written into
responses.

Browser entry checks compare ``Origin`` (or ``Referer`` when Origin is
absent) with the ``Host`` header. An unauthenticated loopback peer is
accepted only when that ``Host`` is itself loopback, so a rebound name
still needs the token. ``POST /api/`` accepts JSON, multipart, and a
request with neither a content type nor a body. ``text/plain`` and
form-urlencoded bodies are rejected. Preset paths stay inside
the server's local directory unless the process was started with external
preset paths enabled. Upload bodies are read up to a fixed ceiling.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import logging
import os
import sys
from dataclasses import dataclass

DEFAULT_BIND_HOST = "127.0.0.1"
API_TOKEN_ENV = "ATOMAESTRO_API_TOKEN"
ALLOW_EXTERNAL_PRESETS_ENV = "ATOMAESTRO_ALLOW_EXTERNAL_PRESETS"
TOKEN_HEADER = "X-Atomaestro-Token"
SESSION_COOKIE = "atomaestro_session"
# Same ceiling as preview structure text: a CIF that preview already
# accepts still uploads, and the read stops at this size.
MAX_UPLOAD_BYTES = 32 * 1024 * 1024
UPLOAD_FRAMING_BYTES = 64 * 1024
READ_CHUNK_BYTES = 64 * 1024
LAYOUT_FAILURE_SUMMARY = (
    "⚠️ Layout generation failed. Check Server log for details."
)
UPLOAD_FAILURE_SUMMARY = "upload failed"
ERROR_CROSS_ORIGIN = "cross-origin request rejected"
ERROR_CONTENT_TYPE = "unsupported content type"
ERROR_AUTH = "authentication required"
ERROR_UPLOAD_SIZE = "upload exceeds the size limit"
_SESSION_CONTEXT = b"atomaestro-web-session/v1"
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_JSON_MIME = "application/json"
_MULTIPART_MIME = "multipart/form-data"
_WS_PATHS = frozenset({"/api/v1/ws", "/api/v2/ws"})
_LOG = logging.getLogger("mat_viewer.app.web_boundary")


class UploadTooLarge(Exception):
    """The upload reader stopped because the body passed the ceiling."""


@dataclass(frozen=True)
class Decision:
    """Result of one request-boundary check.

    ``error`` is a fixed summary. It never carries a credential, a
    traceback, or an exception class name.
    """

    allowed: bool
    status: int = 200
    error: str = ""
    set_session: bool = False


def external_presets_enabled() -> bool:
    """True only when this process was started with external preset paths."""

    raw = os.environ.get(ALLOW_EXTERNAL_PRESETS_ENV, "")
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def is_loopback_request_host(host: str | None) -> bool:
    """True when the request ``Host`` is loopback, with an optional port.

    ``localhost``, ``127.0.0.0/8``, and ``::1`` qualify. A public name does
    not, even when the TCP peer is loopback.
    """

    text = (host or "").strip().lower()
    if not text:
        return False
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return False
        name = text[1:end]
        rest = text[end + 1:]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return False
        return _name_is_loopback(name)
    if text.count(":") > 1:
        return _name_is_loopback(text)
    if ":" in text:
        name, port = text.rsplit(":", 1)
        if not port.isdigit():
            return False
        text = name
    return _name_is_loopback(text)


def is_loopback_bind(host: str | None) -> bool:
    """True when ``host`` is a loopback name or address.

    Unspecified addresses (``0.0.0.0``, ``::``) are not loopback. Names
    other than ``localhost`` are not resolved; a public name fails closed.
    """

    token = _host_token(host)
    if token == "localhost":
        return True
    address = _parse_ip(token)
    return bool(address is not None and address.is_loopback)


def is_loopback_peer(remote_addr: str | None) -> bool:
    """True when the TCP peer is loopback. Missing addresses fail closed."""

    if not remote_addr:
        return False
    address = _parse_ip(remote_addr.strip().split("%", 1)[0])
    return bool(address is not None and address.is_loopback)


def bind_block_reason(host: str | None, token: str | None = None) -> str | None:
    """Why a development-server bind must be refused, or None to allow it."""

    if is_loopback_bind(host):
        return None
    supplied = token if token is not None else os.environ.get(API_TOKEN_ENV, "")
    if supplied and supplied.strip():
        return None
    return (
        "refusing to bind the development server to a non-loopback address "
        f"without {API_TOKEN_ENV}. The Flask development server is a "
        "single-process local tool, not a production deployment boundary."
    )


def remote_bind_warning(host: str | None) -> str | None:
    """Operator notice for an explicit non-loopback bind. Never includes a token."""

    if is_loopback_bind(host):
        return None
    return (
        "Atomaestro is starting its Flask development server beyond the "
        "loopback interface. Non-loopback clients must authenticate. This "
        "process is not a production deployment boundary and does not trust "
        "forwarded client addresses."
    )


def prepare_development_bind(parser, host: str | None) -> None:
    """Refuse an unauthenticated non-loopback bind before the app starts."""

    reason = bind_block_reason(host)
    if reason:
        parser.error(reason)
    warning = remote_bind_warning(host)
    if warning:
        print(warning, file=sys.stderr)


def preset_target_allowed(
    resolved: str,
    *,
    safe_root: str,
    startup_path: str,
    allow_external: bool,
) -> bool:
    """Whether the server may read or write this already-resolved preset path.

    The startup preset remains available so the operator's own file still
    saves. Any other path outside ``safe_root`` requires the process-wide
    external-preset switch. Callers must not pass a request-controlled flag.
    """

    if allow_external:
        return True
    candidate = os.path.realpath(resolved)
    if candidate == os.path.realpath(startup_path):
        return True
    root = os.path.realpath(safe_root)
    try:
        return os.path.commonpath([candidate, root]) == root
    except ValueError:
        return False


def configured_api_token() -> str:
    """Process token from the live server config, then the environment."""

    try:
        from flask import current_app, has_request_context

        if has_request_context():
            configured = current_app.config.get("ATOMAESTRO_API_TOKEN") or ""
            if str(configured).strip():
                return str(configured).strip()
    except RuntimeError:
        pass
    return os.environ.get(API_TOKEN_ENV, "").strip()


def session_value(token: str) -> str:
    """HttpOnly cookie value derived from the process token. Not the token."""

    return hmac.new(
        token.encode("utf-8"), _SESSION_CONTEXT, hashlib.sha256
    ).hexdigest()


def read_bounded(stream, limit: int | None = None) -> bytes:
    """Read ``stream`` until EOF or one byte past ``limit``.

    The extra byte distinguishes a body that fits from one that does not,
    and the rest of the stream is left unread.
    """

    cap = MAX_UPLOAD_BYTES if limit is None else int(limit)
    if cap < 0:
        raise UploadTooLarge(ERROR_UPLOAD_SIZE)
    chunks: list[bytes] = []
    total = 0
    while total <= cap:
        wanted = min(READ_CHUNK_BYTES, cap - total + 1)
        block = stream.read(wanted)
        if not block:
            break
        if not isinstance(block, (bytes, bytearray)):
            raise TypeError("upload stream must yield bytes")
        piece = bytes(block)
        if len(piece) > wanted:
            piece = piece[:wanted]
        total += len(piece)
        if total > cap:
            raise UploadTooLarge(ERROR_UPLOAD_SIZE)
        chunks.append(piece)
    return b"".join(chunks)


def record_layout_failure() -> str:
    """Log the active exception and return the page summary."""

    _LOG.exception("layout generation failed")
    return LAYOUT_FAILURE_SUMMARY


def record_upload_failure(name: str) -> str:
    """Log the active upload exception and return the client summary."""

    _LOG.exception("background upload failed for %s", name)
    return UPLOAD_FAILURE_SUMMARY


def decide_request(
    *,
    method: str,
    path: str,
    remote_addr: str | None,
    host: str | None,
    origin: str | None,
    referer: str | None,
    content_type: str | None,
    authorization: str | None,
    token_header: str | None,
    session_cookie: str | None,
    api_token: str | None,
    upgrade: str | None = None,
    untyped_body_present: bool = False,
) -> Decision:
    """Shared allow/deny decision for REST, WebSocket, and browser entry."""

    clean_path = _path_only(path)
    websocket = _is_websocket(clean_path, upgrade)
    verb = (method or "").upper()
    unsafe = verb in _UNSAFE_METHODS
    api = clean_path == "/api" or clean_path.startswith("/api/")
    if (unsafe or websocket or api) and not _origin_matches(
        origin=origin, referer=referer, host=host or ""
    ):
        return Decision(False, 403, ERROR_CROSS_ORIGIN)
    # POST is the form method. An empty POST with no content type is how
    # body-less routes such as /perf/clear are called. text/plain and
    # form-urlencoded stay rejected; multipart stays accepted for uploads.
    if verb == "POST" and api and _post_mime_rejected(
        content_type, untyped_body_present=untyped_body_present
    ):
        return Decision(False, 415, ERROR_CONTENT_TYPE)
    if is_loopback_peer(remote_addr) and is_loopback_request_host(host):
        return Decision(True)
    token = (api_token or "").strip()
    secret = _presented_secret(authorization, token_header)
    if token and secret and _secret_equal(secret, token):
        return Decision(True, set_session=True)
    if token and _cookie_matches(session_cookie, token):
        return Decision(True)
    return Decision(False, 401, ERROR_AUTH)


def install_web_boundary(server) -> None:
    """Attach the shared request policy to a Flask server. Idempotent."""

    if server.config.get("ATOMAESTRO_BOUNDARY_INSTALLED"):
        return
    server.config["ATOMAESTRO_BOUNDARY_INSTALLED"] = True
    existing = server.config.get("ATOMAESTRO_API_TOKEN")
    if isinstance(existing, str) and existing.strip():
        server.config["ATOMAESTRO_API_TOKEN"] = existing.strip()
    else:
        server.config["ATOMAESTRO_API_TOKEN"] = os.environ.get(API_TOKEN_ENV, "").strip()
    from flask import abort, g, make_response, request

    @server.before_request
    def _atomaestro_web_boundary():
        path = _path_only(request.path or "/")
        if request.method == "POST" and path.startswith("/api/") and path.endswith("/upload"):
            request.max_content_length = MAX_UPLOAD_BYTES + UPLOAD_FRAMING_BYTES
        decision = decide_request(
            method=request.method,
            path=path,
            remote_addr=request.remote_addr,
            host=request.host,
            origin=request.headers.get("Origin"),
            referer=request.headers.get("Referer"),
            content_type=request.content_type,
            authorization=request.headers.get("Authorization"),
            token_header=request.headers.get(TOKEN_HEADER),
            session_cookie=request.cookies.get(SESSION_COOKIE),
            api_token=server.config.get("ATOMAESTRO_API_TOKEN") or "",
            upgrade=request.headers.get("Upgrade"),
            untyped_body_present=_untyped_post_has_body(request),
        )
        if decision.set_session:
            g.atomaestro_set_session = True
        if not decision.allowed:
            # API denials go through the JSON error handler. Other entry
            # points return the status directly: re-raising there becomes
            # a 500 because the API handler only formats /api/ paths.
            if path == "/api" or path.startswith("/api/"):
                abort(decision.status, description=decision.error)
            return make_response(decision.error, decision.status)

    @server.after_request
    def _atomaestro_session_cookie(response):
        if response.status_code == 401 and "WWW-Authenticate" not in response.headers:
            response.headers["WWW-Authenticate"] = 'Basic realm="Atomaestro"'
        token = (server.config.get("ATOMAESTRO_API_TOKEN") or "").strip()
        if token and getattr(g, "atomaestro_set_session", False):
            response.set_cookie(
                SESSION_COOKIE,
                session_value(token),
                httponly=True,
                samesite="Strict",
                path="/",
            )
        for header in ("Access-Control-Allow-Origin", "Access-Control-Allow-Credentials"):
            if header in response.headers:
                del response.headers[header]
        return response


def _host_token(host: str | None) -> str:
    text = (host or "").strip().lower()
    if text.startswith("[") and "]" in text:
        text = text[1:text.index("]")]
    return text.rstrip(".")


def _parse_ip(value: str | None):
    if not value:
        return None
    token = value.strip().split("%", 1)[0]
    if token.startswith("[") and token.endswith("]"):
        token = token[1:-1]
    try:
        address = ipaddress.ip_address(token)
    except ValueError:
        return None
    mapped = getattr(address, "ipv4_mapped", None)
    return mapped or address


def _path_only(path: str) -> str:
    clean = (path or "/").split("?", 1)[0]
    if len(clean) > 1:
        clean = clean.rstrip("/")
    return clean or "/"


def _is_websocket(path: str, upgrade: str | None) -> bool:
    if path in _WS_PATHS:
        return True
    return (upgrade or "").lower() == "websocket"


def _mime(content_type: str | None) -> str:
    if not content_type:
        return ""
    return content_type.split(";", 1)[0].strip().lower()


def _accepted_api_mime(content_type: str | None) -> bool:
    return _mime(content_type) in {_JSON_MIME, _MULTIPART_MIME}


def _post_mime_rejected(content_type: str | None, *, untyped_body_present: bool) -> bool:
    """True when a POST body is a form type or an untyped non-empty body."""

    if _accepted_api_mime(content_type):
        return False
    return bool(_mime(content_type) or untyped_body_present)


def _untyped_post_has_body(request) -> bool:
    """Whether an untyped POST carries bytes. Typed requests are not read."""

    if request.method != "POST" or (request.content_type or "").strip():
        return False
    length = request.content_length
    if length is not None:
        return length > 0
    return bool(request.stream.read(1))


def _name_is_loopback(token: str) -> bool:
    token = token.strip().rstrip(".")
    if token == "localhost":
        return True
    address = _parse_ip(token)
    return bool(address is not None and address.is_loopback)


def _netloc(url: str | None) -> str | None:
    """Return a lowercase host[:port], ``""`` when the value is unusable, or None if absent."""

    if url is None or url == "":
        return None
    from urllib.parse import urlsplit

    text = url.strip()
    if text.lower() == "null":
        return ""
    parts = urlsplit(text)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return ""
    return parts.netloc.lower()


def _origin_matches(*, origin: str | None, referer: str | None, host: str) -> bool:
    """False when a browser source is present and is not this host.

    A missing Origin and Referer is a non-browser client. ``Origin: null``
    and an unparseable source are rejected.
    """

    source = _netloc(origin)
    if source is None:
        source = _netloc(referer)
    if source is None:
        return True
    return bool(source) and source == (host or "").strip().lower()


def _presented_secret(authorization: str | None, token_header: str | None) -> str | None:
    if token_header and token_header.strip():
        return token_header.strip()
    if not authorization:
        return None
    kind, _, rest = authorization.partition(" ")
    rest = rest.strip()
    if not rest:
        return None
    if kind.lower() == "bearer":
        return rest
    if kind.lower() != "basic":
        return None
    try:
        decoded = base64.b64decode(rest, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeError, ValueError):
        return None
    if ":" not in decoded:
        return None
    return decoded.split(":", 1)[1]


def _secret_equal(presented: str, expected: str) -> bool:
    left = presented.encode("utf-8")
    right = expected.encode("utf-8")
    if len(left) != len(right):
        return False
    return hmac.compare_digest(left, right)


def _cookie_matches(cookie: str | None, token: str) -> bool:
    if not cookie or not token:
        return False
    return _secret_equal(cookie.strip(), session_value(token))
