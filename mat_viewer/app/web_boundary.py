"""Startup and request boundary for the development web server.

The Flask ``app.run`` server is a single-process local tool. It is not a
production WSGI boundary, and it does not trust forwarded client headers.
Loopback is the default listen address. A non-loopback bind is refused
unless the operator supplied ``ATOMAESTRO_API_TOKEN`` in the environment.
A configured token shorter than ``MIN_API_TOKEN_LENGTH`` characters is
refused at startup. The token is never read from a query string and is
not written into responses.

With no token configured, an unauthenticated peer is accepted only when
the TCP peer is loopback, the ``Host`` is itself loopback, and no
``Forwarded``, ``X-Forwarded-*``, or ``Via`` header shows a proxy hop. A
rebound name or a same-host reverse proxy therefore never passes as the
local browser. Once a token is configured, every client presents it,
loopback clients included.

Browser entry checks compare ``Origin`` (or ``Referer`` when Origin is
absent) with the ``Host`` header. ``POST /api/`` accepts JSON, multipart,
and a request with neither a content type nor a body; that check reads
headers only. ``text/plain`` and form-urlencoded bodies are rejected.
Preset paths stay inside the server's local directory unless the process
was started with external preset paths enabled. Every request body has a
ceiling: uploads stop at ``MAX_UPLOAD_BYTES`` plus multipart framing and
any other body at ``MAX_REQUEST_BYTES``. The ceiling is enforced from the
declared length and by a bounded WSGI input, so it does not depend on the
per-request ``max_content_length`` setter that only Flask 3.1 provides.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import logging
import os
import re
import sys
from dataclasses import dataclass

DEFAULT_BIND_HOST = "127.0.0.1"
API_TOKEN_ENV = "ATOMAESTRO_API_TOKEN"
ALLOW_EXTERNAL_PRESETS_ENV = "ATOMAESTRO_ALLOW_EXTERNAL_PRESETS"
TOKEN_HEADER = "X-Atomaestro-Token"
SESSION_COOKIE = "atomaestro_session"
# ``secrets.token_urlsafe(32)`` yields 43 characters; anything shorter than
# 32 is closer to a password than to a generated secret.
MIN_API_TOKEN_LENGTH = 32
# Same ceiling as preview structure text: a CIF that preview already
# accepts still uploads, and the read stops at this size.
MAX_UPLOAD_BYTES = 32 * 1024 * 1024
UPLOAD_FRAMING_BYTES = 64 * 1024
# Generous ceiling for every other request body: JSON API calls, other
# multipart posts, and Dash callbacks. It leaves room for a 32 MiB preview
# structure text after JSON escaping and for the base64 paired files of a
# science job, and still stops an unbounded body.
MAX_REQUEST_BYTES = 128 * 1024 * 1024
READ_CHUNK_BYTES = 64 * 1024
# A parser message longer than this is cut before it reaches the client.
UPLOAD_ERROR_DETAIL_CHARS = 200
LAYOUT_FAILURE_SUMMARY = (
    "⚠️ Layout generation failed. Check Server log for details."
)
UPLOAD_FAILURE_SUMMARY = "upload failed"
ERROR_CROSS_ORIGIN = "cross-origin request rejected"
ERROR_CONTENT_TYPE = "unsupported content type"
ERROR_AUTH = "authentication required"
ERROR_UPLOAD_SIZE = "upload exceeds the size limit"
ERROR_BODY_SIZE = "request body exceeds the size limit"
_SESSION_CONTEXT = b"atomaestro-web-session/v1"
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_JSON_MIME = "application/json"
_MULTIPART_MIME = "multipart/form-data"
_WS_PATHS = frozenset({"/api/v1/ws", "/api/v2/ws"})
_PROXY_HEADERS = frozenset({"forwarded", "via"})
_PROXY_HEADER_PREFIX = "x-forwarded-"
_PATH_START = r"(?:[A-Za-z]:[\\/]|\\\\|~?[\\/]|\.{1,2}[\\/])"
_QUOTED_PATH = re.compile(r"""(['"])(""" + _PATH_START + r"""[^'"]+)\1""")
_BARE_PATH = re.compile(
    r"""(?<![^\s(\[=,:])""" + _PATH_START + r"""[^\s'"()\[\]<>|,]+"""
)
_BACKSLASH_TOKEN = re.compile(r"""[^\s'"()\[\]<>|,]*\\[^\s'"()\[\]<>|,]*""")
_LOG = logging.getLogger("mat_viewer.app.web_boundary")


class UploadTooLarge(Exception):
    """The upload reader stopped because the body passed the ceiling."""


class BoundedInput:
    """WSGI input that fails once more than ``limit`` bytes are read.

    A chunked body has no declared length, and the development server
    marks it ``wsgi.input_terminated`` so werkzeug reads it to the end.
    Wrapping the input keeps that read bounded on every Flask version. At
    most one byte past ``limit`` is pulled from the client stream; the
    reader then raises werkzeug's ``RequestEntityTooLarge`` (413).
    """

    def __init__(self, stream, limit: int, message: str = ERROR_BODY_SIZE) -> None:
        self._stream = stream
        self._limit = int(limit)
        self._seen = 0
        self._message = message

    def _room(self) -> int:
        return max(self._limit - self._seen + 1, 1)

    def _take(self, block, wanted: int) -> bytes:
        if not block:
            return b""
        piece = bytes(block)[:wanted]
        self._seen += len(piece)
        if self._seen > self._limit:
            from werkzeug.exceptions import RequestEntityTooLarge

            raise RequestEntityTooLarge(description=self._message)
        return piece

    def read(self, size: int | None = -1) -> bytes:
        if size is None or size < 0:
            chunks: list[bytes] = []
            while True:
                block = self.read(READ_CHUNK_BYTES)
                if not block:
                    return b"".join(chunks)
                chunks.append(block)
        if size == 0:
            return b""
        wanted = min(int(size), self._room())
        return self._take(self._stream.read(wanted), wanted)

    def readline(self, size: int | None = -1) -> bytes:
        room = self._room()
        wanted = room if size is None or size < 0 else min(int(size), room)
        return self._take(self._stream.readline(wanted), wanted)

    def readinto(self, buffer) -> int:
        data = self.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)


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


def api_token_problem(token: str | None) -> str | None:
    """Why a configured token is unusable, or None. Never echoes the token.

    A blank value means no token is configured and is not a problem here.
    """

    supplied = (token or "").strip()
    if supplied and len(supplied) < MIN_API_TOKEN_LENGTH:
        return (
            f"{API_TOKEN_ENV} must be at least {MIN_API_TOKEN_LENGTH} "
            "characters long. Generate one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )
    return None


def bind_block_reason(host: str | None, token: str | None = None) -> str | None:
    """Why a development-server bind must be refused, or None to allow it."""

    supplied = token if token is not None else os.environ.get(API_TOKEN_ENV, "")
    problem = api_token_problem(supplied)
    if problem:
        return problem
    if is_loopback_bind(host):
        return None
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
        "loopback interface. Every client, including a loopback one, must "
        "authenticate. This process is not a production deployment boundary "
        "and does not trust forwarded client addresses."
    )


def token_bind_notice(host: str | None, token: str | None = None) -> str | None:
    """Notice for a loopback bind that still requires the token, or None."""

    supplied = token if token is not None else os.environ.get(API_TOKEN_ENV, "")
    if not is_loopback_bind(host) or not (supplied or "").strip():
        return None
    return (
        f"{API_TOKEN_ENV} is set, so local clients must present it too. A "
        "browser asks for it as the HTTP Basic password; any user name works."
    )


def prepare_development_bind(parser, host: str | None) -> None:
    """Refuse an unauthenticated non-loopback bind or a short token before the app starts."""

    reason = bind_block_reason(host)
    if reason:
        parser.error(reason)
    for notice in (remote_bind_warning(host), token_bind_notice(host)):
        if notice:
            print(notice, file=sys.stderr)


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


def upload_failure_summary(exc: BaseException | None) -> str:
    """One-line client summary for a failed background upload.

    The result is ``upload failed: <message>``: the first non-empty line of
    the exception message, with every filesystem path reduced to its final
    name and the text cut at ``UPLOAD_ERROR_DETAIL_CHARS``. The exception
    class, the traceback, and directories are left out.
    """

    try:
        text = str(exc) if exc is not None else ""
    except Exception:
        text = ""
    line = next((item.strip() for item in text.splitlines() if item.strip()), "")
    detail = " ".join(_redact_paths(line).split())
    if not detail:
        return UPLOAD_FAILURE_SUMMARY
    if len(detail) > UPLOAD_ERROR_DETAIL_CHARS:
        detail = detail[: UPLOAD_ERROR_DETAIL_CHARS - 3].rstrip() + "..."
    return f"{UPLOAD_FAILURE_SUMMARY}: {detail}"


def record_upload_failure(name: str, exc: BaseException | None = None) -> str:
    """Log the active upload exception and return the client summary.

    The server log keeps the traceback. The returned summary is what an
    authenticated client sees through the upload status endpoint.
    """

    _LOG.exception("background upload failed for %s", name)
    if exc is None:
        exc = sys.exc_info()[1]
    return upload_failure_summary(exc)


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
    proxied: bool = False,
) -> Decision:
    """Shared allow/deny decision for REST, WebSocket, and browser entry.

    ``proxied`` is True when the request carries ``Forwarded``,
    ``X-Forwarded-*``, or ``Via`` (see ``has_proxy_headers``). The
    token-less loopback path applies only when no token is configured and
    no proxy hop is visible; a same-host reverse proxy that rewrites
    ``Host`` must not turn every outside caller into the local browser.
    """

    clean_path = _path_only(path)
    websocket = _is_websocket(clean_path, upgrade)
    verb = (method or "").upper()
    unsafe = verb in _UNSAFE_METHODS
    api = _is_api_path(clean_path)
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
    token = (api_token or "").strip()
    if (
        not token
        and not proxied
        and is_loopback_peer(remote_addr)
        and is_loopback_request_host(host)
    ):
        return Decision(True)
    secret = _presented_secret(authorization, token_header)
    if token and secret and _secret_equal(secret, token):
        return Decision(True, set_session=True)
    if token and _cookie_matches(session_cookie, token):
        return Decision(True)
    return Decision(False, 401, ERROR_AUTH)


def has_proxy_headers(headers) -> bool:
    """True when ``Forwarded``, ``X-Forwarded-*``, or ``Via`` is present.

    The value is not parsed or trusted; any such header only removes the
    token-less loopback path.
    """

    names = headers.keys() if hasattr(headers, "keys") else headers
    for name in names:
        lowered = str(name).strip().lower()
        if lowered in _PROXY_HEADERS or lowered.startswith(_PROXY_HEADER_PREFIX):
            return True
    return False


def request_body_limit(method: str | None, path: str) -> int:
    """Byte ceiling for one request body.

    Upload routes allow ``MAX_UPLOAD_BYTES`` plus multipart framing. Every
    other request gets ``MAX_REQUEST_BYTES``. The module constants are read
    on each call.
    """

    if _is_upload_request(method, _path_only(path)):
        return MAX_UPLOAD_BYTES + UPLOAD_FRAMING_BYTES
    return MAX_REQUEST_BYTES


def install_web_boundary(server) -> None:
    """Attach the shared request policy to a Flask server. Idempotent.

    Raises ``ValueError`` when the configured token is shorter than
    ``MIN_API_TOKEN_LENGTH``. The message never contains the token.
    """

    if server.config.get("ATOMAESTRO_BOUNDARY_INSTALLED"):
        return
    existing = server.config.get("ATOMAESTRO_API_TOKEN")
    if isinstance(existing, str) and existing.strip():
        token = existing.strip()
    else:
        token = os.environ.get(API_TOKEN_ENV, "").strip()
    problem = api_token_problem(token)
    if problem:
        raise ValueError(problem)
    server.config["ATOMAESTRO_API_TOKEN"] = token
    server.config["ATOMAESTRO_BOUNDARY_INSTALLED"] = True
    from flask import abort, g, jsonify, make_response, request

    def _deny(path: str, status: int, error: str):
        # API denials go through the JSON error handler. Other entry
        # points return the status directly: re-raising there becomes
        # a 500 because the API handler only formats /api/ paths.
        if _is_api_path(path):
            abort(status, description=error)
        return make_response(error, status)

    @server.before_request
    def _atomaestro_web_boundary():
        path = _path_only(request.path or "/")
        verb = (request.method or "").upper()
        upgrade = request.headers.get("Upgrade")
        decision = decide_request(
            method=verb,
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
            upgrade=upgrade,
            # Only an /api/ POST needs this, and it reads headers only.
            untyped_body_present=(
                verb == "POST" and _is_api_path(path) and _untyped_post_has_body(request)
            ),
            proxied=has_proxy_headers(request.headers),
        )
        if decision.set_session:
            g.atomaestro_set_session = True
        if not decision.allowed:
            return _deny(path, decision.status, decision.error)
        limit = request_body_limit(verb, path)
        message = ERROR_UPLOAD_SIZE if _is_upload_request(verb, path) else ERROR_BODY_SIZE
        length = request.content_length
        if length is not None and length > limit:
            return _deny(path, 413, message)
        stream = request.environ.get("wsgi.input")
        if length is None and stream is not None and not _is_websocket(path, upgrade):
            # No declared length: a chunked body. Bound the read itself
            # instead of relying on Flask's per-request limit setter.
            request.environ["wsgi.input"] = BoundedInput(stream, limit, message)

    @server.errorhandler(413)
    def _atomaestro_body_too_large(exc):
        # Raised by BoundedInput while a view reads a chunked body. Dash
        # routes need a 413 here too; the API handler would re-raise there.
        path = _path_only(request.path or "/")
        message = getattr(exc, "description", None)
        if message not in (ERROR_UPLOAD_SIZE, ERROR_BODY_SIZE):
            message = ERROR_BODY_SIZE
        if _is_api_path(path):
            return jsonify({"error": message, "type": "RequestEntityTooLarge"}), 413
        return make_response(message, 413)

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


def _is_api_path(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def _is_upload_request(method: str | None, path: str) -> bool:
    return (method or "").upper() == "POST" and path.startswith("/api/") and path.endswith("/upload")


def _path_name(text: str) -> str:
    parts = [part for part in re.split(r"[\\/]+", text) if part]
    return parts[-1] if parts else "<path>"


def _redact_paths(text: str) -> str:
    """Reduce filesystem paths in ``text`` to their final component."""

    text = _QUOTED_PATH.sub(
        lambda match: f"{match.group(1)}{_path_name(match.group(2))}{match.group(1)}",
        text,
    )
    text = _BARE_PATH.sub(lambda match: _path_name(match.group(0)), text)
    return _BACKSLASH_TOKEN.sub(lambda match: _path_name(match.group(0)), text)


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
    """Whether an untyped POST declares a body, judged from headers only.

    The stream is never read, so the view still receives every byte of a
    chunked body. Without ``Content-Length`` a ``Transfer-Encoding`` header
    is the only way an HTTP/1.1 request carries a body.
    """

    if request.method != "POST" or (request.content_type or "").strip():
        return False
    length = request.content_length
    if length is not None:
        return length > 0
    return bool((request.headers.get("Transfer-Encoding") or "").strip())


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
