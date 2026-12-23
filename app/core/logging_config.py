"""
logging_config.py - Logs that show up live in `pm2 logs`
=========================================================
Without this, Python's logging has no handler: every log.info() is dropped and
only bare warnings reach stderr. Under pm2, stdout is not a terminal, so Python
also buffers it and lines appear late or not at all.

DEBUG=true  shows everything: startup keys, every request, rejected keys.
DEBUG=false (default) shows only errors (crashes), so normal traffic stays quiet.
"""

import hashlib
import logging
import os
import sys
import time
import uuid
import zlib
from typing import Optional

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_FORMAT = "%(asctime)s %(levelname)s [%(process)d] %(name)s: %(message)s"

request_log = logging.getLogger("healthlete.request")


def is_debug() -> bool:
    """True when DEBUG is true / 1 / yes in the environment."""
    return os.getenv("DEBUG", "false").strip().lower() in ("true", "1", "yes")


def setup_logging() -> None:
    """Sends all logs to stdout, one line at a time, so pm2 shows them live."""
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(line_buffering=True)
            except Exception:
                pass

    level = logging.INFO if is_debug() else logging.ERROR
    logging.basicConfig(level=level, format=_FORMAT, stream=sys.stdout, force=True)
    # The request middleware below logs every request, so uvicorn's own access
    # lines would only repeat them.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


def key_fingerprint(value: Optional[str]) -> str:
    """Length and a short hash of a key, so keys can be compared in logs without printing them."""
    cleaned = (value or "").strip()
    if not cleaned:
        return "none"
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:12]
    return f"len={len(cleaned)} sha256={digest}"


def _client_ip(scope: Scope) -> str:
    headers = dict(scope.get("headers") or [])
    forwarded = headers.get(b"x-forwarded-for", b"").decode("latin-1")
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = headers.get(b"x-real-ip", b"").decode("latin-1").strip()
    if real_ip:
        return real_ip
    client = scope.get("client")
    return client[0] if client else "-"


# Headers whose values are never logged. X-API-Key is logged as a hash instead.
_SECRET_HEADERS = {
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "x-healthlete-ai-pass",
}
_KEY_HEADERS = {"x-api-key"}


def _max_body_chars() -> int:
    """How much of each request/response body is logged (DEBUG_LOG_MAX_CHARS, default 3000)."""
    try:
        return max(200, int(os.getenv("DEBUG_LOG_MAX_CHARS", "3000")))
    except ValueError:
        return 3000


def _format_headers(raw_headers) -> str:
    parts = []
    for name, value in raw_headers or []:
        key = name.decode("latin-1").lower()
        text = value.decode("latin-1")
        if key in _KEY_HEADERS:
            text = f"<{key_fingerprint(text)}>"
        elif key in _SECRET_HEADERS:
            text = "<hidden>"
        parts.append(f"{key}: {text}")
    return "{" + ", ".join(parts) + "}"


def _format_body(chunks: bytearray, total: int, encoding: str, limit: int) -> str:
    """Readable, shortened body: gunzips compressed bodies and cuts long ones."""
    if total == 0:
        return "<empty>"
    data = bytes(chunks)
    if "gzip" in encoding or "deflate" in encoding:
        try:
            wbits = zlib.MAX_WBITS | 32  # accepts gzip and zlib headers
            data = zlib.decompressobj(wbits).decompress(data, limit * 4)
        except Exception:
            return f"<{total} bytes, compressed ({encoding}), could not decode>"
    text = data.decode("utf-8", errors="replace")
    if len(text) > limit or total > len(chunks):
        return f"{text[:limit]} ...<cut, {total} bytes in total>"
    return text


class RequestLogMiddleware:
    """
    DEBUG only. Logs each request in full so you can see where a problem is:
    who called, the request headers and body, and the response status,
    headers and body. Secrets are hidden: X-API-Key shows only as a hash,
    cookies / Authorization / the AI pass are masked. Long bodies are cut.

    Pure ASGI, so streamed answers (SSE) still go out token by token; the
    response body is logged when the stream ends.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = _max_body_chars()
        # Keep a little more than we print, so compressed bodies can still be decoded.
        keep = limit * 4
        request_id = uuid.uuid4().hex[:8]
        started = time.perf_counter()
        method = scope.get("method")
        path = scope.get("path")
        query = scope.get("query_string", b"").decode("latin-1")
        request_headers = scope.get("headers") or []
        request_encoding = dict(request_headers).get(b"content-encoding", b"").decode("latin-1").lower()

        request_body = bytearray()
        request_size = 0
        response_body = bytearray()
        response_size = 0
        response_headers = []
        response_encoding = ""
        status_code = 500

        async def receive_and_record() -> Message:
            nonlocal request_size
            message = await receive()
            if message["type"] == "http.request":
                chunk = message.get("body", b"")
                request_size += len(chunk)
                if len(request_body) < keep:
                    request_body.extend(chunk[: keep - len(request_body)])
            return message

        async def send_and_record(message: Message):
            nonlocal status_code, response_headers, response_encoding, response_size
            if message["type"] == "http.response.start":
                status_code = message["status"]
                response_headers = message.get("headers") or []
                response_encoding = (
                    dict(response_headers).get(b"content-encoding", b"").decode("latin-1").lower()
                )
            elif message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                response_size += len(chunk)
                if len(response_body) < keep:
                    response_body.extend(chunk[: keep - len(response_body)])
            await send(message)

        request_log.info(
            "[%s] --> %s %s%s from %s\n  request headers: %s",
            request_id,
            method,
            path,
            f"?{query}" if query else "",
            _client_ip(scope),
            _format_headers(request_headers),
        )

        try:
            await self.app(scope, receive_and_record, send_and_record)
        except Exception:
            request_log.exception("[%s] %s %s crashed", request_id, method, path)
            raise
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            level = logging.WARNING if status_code >= 400 else logging.INFO
            request_log.log(
                level,
                "[%s] <-- %s %s -> %s in %.0fms\n"
                "  request body: %s\n"
                "  response headers: %s\n"
                "  response body: %s",
                request_id,
                method,
                path,
                status_code,
                elapsed_ms,
                _format_body(request_body, request_size, request_encoding, limit),
                _format_headers(response_headers),
                _format_body(response_body, response_size, response_encoding, limit),
            )
