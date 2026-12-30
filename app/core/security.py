"""
security.py - High-performance security middleware & dependencies
===================================================================
1. X-API-Key verification (timing-attack resistant via hmac)
2. In-memory sliding window IP rate limiter (5 req/min, zero external dependencies)
3. Payload length validation (max 500 chars)
"""

import hmac
import logging
import threading
import time
from collections import deque
from typing import Dict, Optional

from fastapi import HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

from app.core.config import (
    ASSISTANT_API_KEY,
    ASSISTANT_RATE_LIMIT_PER_MINUTE,
    CHAT_API_KEY,
    MAX_QUERY_LENGTH,
    RATE_LIMIT_PER_MINUTE,
    REQUIRE_BRAND_SCOPE,
)
from app.core.logging_config import key_fingerprint
from app.core.scope import parse_brand_id

log = logging.getLogger("healthlete.security")


class IPRateLimiter:
    """Ultra-low-latency in-memory sliding window rate limiter.
    Zero external dependencies, sub-microsecond lookup.
    """
    def __init__(self, max_requests: int = 5, window_seconds: float = 60.0):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._ip_history: Dict[str, deque] = {}
        self._last_cleanup = time.time()
        # Requests are checked on worker threads.
        self._lock = threading.Lock()

    def _cleanup_old_records(self, now: float):
        """Periodically cleans up IPs that have been idle past the window."""
        if now - self._last_cleanup > 120.0:
            stale_ips = [
                ip for ip, timestamps in self._ip_history.items()
                if not timestamps or now - timestamps[-1] > self.window_seconds
            ]
            for ip in stale_ips:
                del self._ip_history[ip]
            self._last_cleanup = now

    def check_rate_limit(self, client_ip: str) -> None:
        with self._lock:
            self._check(client_ip, time.time())

    def _check(self, client_ip: str, now: float) -> None:
        self._cleanup_old_records(now)

        if client_ip not in self._ip_history:
            self._ip_history[client_ip] = deque()

        timestamps = self._ip_history[client_ip]
        cutoff = now - self.window_seconds

        # Remove requests older than the sliding window
        while timestamps and timestamps[0] < cutoff:
            timestamps.popleft()

        if len(timestamps) >= self.max_requests:
            retry_after = max(1, int(self.window_seconds - (now - timestamps[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded: maximum {self.max_requests} requests per minute allowed. Try again in {retry_after}s.",
                headers={"Retry-After": str(retry_after)},
            )

        # Record this request timestamp
        timestamps.append(now)


# Global rate limiter instance
_rate_limiter = IPRateLimiter(max_requests=RATE_LIMIT_PER_MINUTE, window_seconds=60.0)


def get_client_ip(request: Request) -> str:
    """Extracts client IP address supporting proxy headers (X-Forwarded-For)."""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = request.headers.get("X-Real-IP")
    if real_ip:
        return real_ip.strip()
    return request.client.host if request.client else "127.0.0.1"


api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
brand_id_header = APIKeyHeader(name="X-Brand-Id", auto_error=False)


def verify_api_key(x_api_key: Optional[str] = Security(api_key_header)) -> str:
    """Validates the private X-API-Key header against CHAT_API_KEY."""
    if not x_api_key:
        log.warning("Rejected (401): no X-API-Key header (analyst endpoint).")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing required security header: 'X-API-Key'",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    if not CHAT_API_KEY or not hmac.compare_digest(x_api_key.strip(), CHAT_API_KEY.strip()):
        log.warning(
            "Rejected (401): X-API-Key doesn't match CHAT_API_KEY. Received %s, expected %s.",
            key_fingerprint(x_api_key),
            key_fingerprint(CHAT_API_KEY),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid 'X-API-Key' provided.",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    return x_api_key


def enforce_security(
    request: Request,
    x_api_key: str = Security(verify_api_key),
    x_brand_id: Optional[str] = Security(brand_id_header),
) -> Optional[str]:
    """
    X-API-Key check, then a rate limit per brand user (per IP without one).
    Returns the brand user the website verified; it decides which stored AI
    data the call may touch.
    """
    try:
        brand_id = parse_brand_id(x_brand_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid 'X-Brand-Id'.")
    if not brand_id:
        if REQUIRE_BRAND_SCOPE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Missing 'X-Brand-Id' header."
            )
        log.warning("%s called without X-Brand-Id: using the shared store.", request.url.path)
    _rate_limiter.check_rate_limit(f"brand:{brand_id}" if brand_id else get_client_ip(request))
    return brand_id


def validate_payload_message(message: str) -> str:
    """Validates query message length to prevent prompt injection & token bloat."""
    cleaned = (message or "").strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="'message' cannot be empty."
        )
    if len(cleaned) > MAX_QUERY_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Message exceeds maximum allowed length of {MAX_QUERY_LENGTH} characters (received {len(cleaned)})."
        )
    return cleaned


# ── Brand assistant (service-to-service) ────────────────────────────────
# Only the NestJS backend calls /assistant/*. It sends its own key, so the
# browser proxy (which holds CHAT_API_KEY) cannot reach these endpoints.
# Every call comes from the backend's IP, so the limit is per brand instead.
_assistant_rate_limiter = IPRateLimiter(
    max_requests=ASSISTANT_RATE_LIMIT_PER_MINUTE, window_seconds=60.0
)

def enforce_assistant_security(
    request: Request,
    x_api_key: Optional[str] = Security(api_key_header),
    x_brand_id: Optional[str] = Security(brand_id_header),
) -> None:
    if not ASSISTANT_API_KEY:
        log.error("Rejected (503) %s: ASSISTANT_API_KEY is not set on this server.", request.url.path)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The brand assistant is not configured.",
        )
    if not x_api_key or not hmac.compare_digest(
        x_api_key.strip(), ASSISTANT_API_KEY.strip()
    ):
        log.warning(
            "Rejected (401) %s: X-API-Key doesn't match ASSISTANT_API_KEY. Received %s, expected %s.",
            request.url.path,
            key_fingerprint(x_api_key),
            key_fingerprint(ASSISTANT_API_KEY),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid 'X-API-Key' provided.",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    brand_id = (x_brand_id or "").strip()[:64]
    _assistant_rate_limiter.check_rate_limit(
        f"brand:{brand_id}" if brand_id else get_client_ip(request)
    )
