"""
limits.py - Size limits for request bodies (standard library only).

A small gzip body can expand to gigabytes ("zip bomb"). Every place that
decompresses client data goes through bounded_decompress so one request
cannot exhaust the server's memory.
"""

import zlib

# Largest compressed request body we read (the frontend proxy allows 5 MB).
MAX_COMPRESSED_BODY_BYTES = 6 * 1024 * 1024
# Largest decompressed payload (an athlete profile is far smaller than this).
MAX_DECOMPRESSED_BYTES = 20 * 1024 * 1024


class PayloadTooLarge(ValueError):
    """The body is bigger than allowed, before or after decompression."""


def bounded_decompress(data: bytes, encoding: str, limit: int = MAX_DECOMPRESSED_BYTES) -> bytes:
    """
    Decompresses gzip or zlib/deflate data, stopping as soon as the output
    would pass `limit` bytes. Raises PayloadTooLarge (too big) or zlib.error
    (not valid compressed data).
    """
    # 16 + MAX_WBITS = gzip header; MAX_WBITS = zlib header; -MAX_WBITS = raw deflate.
    if encoding == "gzip":
        candidates = [16 + zlib.MAX_WBITS]
    else:
        candidates = [zlib.MAX_WBITS, -zlib.MAX_WBITS]

    last_error: Exception = zlib.error("not compressed data")
    for wbits in candidates:
        try:
            decompressor = zlib.decompressobj(wbits)
            out = decompressor.decompress(data, limit + 1)
            if len(out) > limit or decompressor.unconsumed_tail:
                raise PayloadTooLarge(f"Decompressed body exceeds {limit} bytes")
            out += decompressor.flush()
            if len(out) > limit:
                raise PayloadTooLarge(f"Decompressed body exceeds {limit} bytes")
            return out
        except PayloadTooLarge:
            raise
        except zlib.error as exc:
            last_error = exc
    raise last_error
