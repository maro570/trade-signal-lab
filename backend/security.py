"""Small, dependency-light API perimeter controls for single-instance deployments.

For multi-instance/production use a gateway/WAF and a shared rate-limit store.
"""
from __future__ import annotations

import hmac
import os
import time
from collections import defaultdict, deque
from threading import Lock
from typing import Deque

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

_EXEMPT = {"/health", "/openapi.json", "/docs", "/redoc"}
_BUCKETS: dict[str, Deque[float]] = defaultdict(deque)
_LOCK = Lock()


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    """Parse an integer security setting without turning bad config into a 500."""
    try:
        value = int(os.getenv(name, str(default)).strip())
    except (TypeError, ValueError):
        value = default
    return min(max(value, minimum), maximum)


def install_security(app: FastAPI) -> None:
    """Install opt-in bearer/API-key auth, body cap, and per-process rate limiting.

    Auth is opt-in for backwards compatibility during local development. A public
    deployment must set TSL_REQUIRE_AUTH=true and TSL_API_TOKEN to a random secret
    of at least 32 characters. Health remains public for platform health checks.
    """
    @app.middleware("http")
    async def perimeter(request: Request, call_next):
        path = request.url.path
        if path not in _EXEMPT and _truthy(os.getenv("TSL_REQUIRE_AUTH")):
            # The MT5 Expert Advisor cannot safely hold the app-wide API token.
            # Its dedicated long random bridge token authorizes ingestion only.
            if path == "/exness/mt5/ingest":
                expected = os.getenv("MT5_BRIDGE_TOKEN", "").strip()
                supplied = request.headers.get("x-mt5-bridge-token", "")
            else:
                expected = os.getenv("TSL_API_TOKEN", "").strip()
                supplied = request.headers.get("x-api-key", "")
                auth = request.headers.get("authorization", "")
                if auth.lower().startswith("bearer "):
                    supplied = auth[7:].strip()
            if len(expected) < 32:
                return JSONResponse({"detail": "API authentication is misconfigured"}, status_code=503)
            if not supplied or not hmac.compare_digest(supplied, expected):
                return JSONResponse({"detail": "Authentication required"}, status_code=401,
                                    headers={"WWW-Authenticate": "Bearer"})

        max_bytes = _bounded_int("TSL_MAX_REQUEST_BYTES", 16777216, 1, 104857600)
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > max_bytes:
                    return JSONResponse({"detail": "Request body too large"}, status_code=413)
            except ValueError:
                return JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)

        limit = _bounded_int("TSL_RATE_LIMIT_PER_MINUTE", 120, 1, 100000)
        now = time.monotonic()
        client_host = request.client.host if request.client else "unknown"
        key = f"{client_host}:{path}"
        with _LOCK:
            bucket = _BUCKETS[key]
            while bucket and now - bucket[0] >= 60:
                bucket.popleft()
            if len(bucket) >= limit:
                return JSONResponse({"detail": "Rate limit exceeded"}, status_code=429,
                                    headers={"Retry-After": "60"})
            bucket.append(now)
        return await call_next(request)
