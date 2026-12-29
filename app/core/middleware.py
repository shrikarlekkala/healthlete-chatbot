import zlib

from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.limits import (
    MAX_COMPRESSED_BODY_BYTES,
    PayloadTooLarge,
    bounded_decompress,
)


async def _reject(send: Send, status: int, detail: bytes) -> None:
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [(b"content-type", b"application/json")],
    })
    await send({"type": "http.response.body", "body": b'{"detail":"' + detail + b'"}'})


def _limited(receive: Receive) -> Receive:
    """Stops reading a body that is larger than allowed (Content-Length may be missing or wrong)."""
    received = 0

    async def limited_receive():
        nonlocal received
        message = await receive()
        received += len(message.get("body", b""))
        if received > MAX_COMPRESSED_BODY_BYTES:
            raise PayloadTooLarge("Request body is too large.")
        return message

    return limited_receive


class GzipDecompressionMiddleware:
    """
    ASGI middleware that decompresses incoming gzip/deflate request bodies.
    Allows clients to send large payloads with 'Content-Encoding: gzip',
    reducing payload size by up to 90% and passing through WAF filters safely.

    Security: this runs before authentication, so both the
    compressed body and the decompressed result are size-limited — otherwise
    one small "zip bomb" request could exhaust the server's memory.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers", []))
            encoding = headers.get(b"content-encoding", b"").decode("latin-1").lower()
            if "gzip" in encoding or "deflate" in encoding:
                body = bytearray()
                while True:
                    message = await receive()
                    body.extend(message.get("body", b""))
                    if len(body) > MAX_COMPRESSED_BODY_BYTES:
                        await _reject(send, 413, b"Request body is too large.")
                        return
                    if not message.get("more_body", False):
                        break

                try:
                    decompressed = bounded_decompress(
                        bytes(body), "gzip" if "gzip" in encoding else "deflate"
                    )
                except PayloadTooLarge:
                    await _reject(send, 413, b"Request body is too large.")
                    return
                except zlib.error:
                    # Not actually compressed: keep the old behaviour (pass through).
                    decompressed = bytes(body)

                new_headers = [
                    (k, v) for k, v in scope["headers"]
                    if k.lower() not in (b"content-encoding", b"content-length")
                ]
                new_headers.append((b"content-length", str(len(decompressed)).encode("latin-1")))
                scope["headers"] = new_headers

                has_sent = False

                async def custom_receive():
                    nonlocal has_sent
                    if not has_sent:
                        has_sent = True
                        return {"type": "http.request", "body": decompressed, "more_body": False}
                    return {"type": "http.request", "body": b"", "more_body": False}

                await self.app(scope, custom_receive, send)
                return

            length = headers.get(b"content-length", b"0")
            if length.isdigit() and int(length) > MAX_COMPRESSED_BODY_BYTES:
                await _reject(send, 413, b"Request body is too large.")
                return
            await self.app(scope, _limited(receive), send)
            return

        await self.app(scope, receive, send)
