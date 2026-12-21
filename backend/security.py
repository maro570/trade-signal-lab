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

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

_EXEMPT = {"/health", "/openapi.json", "/docs", "/redoc"}
# Read-only status surfaces that carry no credential, no account identifier and no order path.
# /system is the one screen the owner opens on his phone, and /system/overview is the payload
# it renders; both are analysis only. Everything else, including the journal and the cycle
# trigger, stays behind the API token.
_PUBLIC_PATHS = {"/health", "/system", "/system/overview"}
_BUCKETS: dict[str, Deque[float]] = defaultdict(deque)
_LOCK = Lock()


def _error_payload(status: int, code: str, message: str, *, details=None, request_id=None) -> dict:
    payload = {
        "detail": message,
        "error": {"code": code, "message": message, "status": status},
    }
    if details:
        payload["error"]["details"] = details
    if request_id:
        payload["error"]["request_id"] = request_id
    return payload


def _safe_request_id(request: Request) -> str | None:
    value = request.headers.get("x-tsl-request-id", "").strip()
    if 8 <= len(value) <= 100 and all(ch.isalnum() or ch in "-_." for ch in value):
        return value
    return None


def _http_error_code(status: int) -> str:
    return {
        400: "bad_request", 401: "unauthorized", 403: "forbidden",
        404: "not_found", 409: "conflict", 413: "payload_too_large",
        422: "validation_error", 429: "rate_limited",
        500: "internal_error", 502: "upstream_error",
        503: "service_unavailable", 504: "upstream_timeout",
    }.get(status, f"http_{status}")


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    """Parse an integer security setting without turning bad config into a 500."""
    try:
        value = int(os.getenv(name, str(default)).strip())
    except (TypeError, ValueError):
        value = default
    return min(max(value, minimum), maximum)


def _edge_proxy_gate(request: Request) -> JSONResponse | None:
    """Optionally require the shared Worker secret before accepting public API traffic."""
    if not _truthy(os.getenv("TSL_REQUIRE_EDGE_PROXY")) or request.url.path in _EXEMPT:
        return None
    client_host = request.client.host if request.client else ""
    if client_host in {"127.0.0.1", "::1", "localhost"}:
        return None
    expected = os.getenv("TSL_EDGE_ORIGIN_SECRET", "").strip()
    if len(expected) < 32:
        return JSONResponse(
            _error_payload(503, "edge_proxy_auth_misconfigured",
                           "Trusted edge proxy authentication is not configured",
                           request_id=_safe_request_id(request)),
            status_code=503,
        )
    supplied = request.headers.get("x-tsl-edge-secret", "").strip()
    if not supplied or not hmac.compare_digest(supplied, expected):
        return JSONResponse(
            _error_payload(403, "trusted_edge_required",
                           "Requests must pass through the trusted Cloudflare edge",
                           request_id=_safe_request_id(request)),
            status_code=403,
        )
    return None


class _RequestBodyTooLarge(Exception):
    """Raised when streamed request bytes exceed the configured perimeter cap."""


def _carries_body_too_large(exc: BaseException) -> bool:
    """True when the error is the body cap, including inside an exception group.

    Starlette's BaseHTTPMiddleware reads the request inside an anyio task group, so a
    raise from receive() arrives here wrapped in a BaseExceptionGroup rather than as
    the bare exception. Unwrapping it is what keeps the 413 a 413 instead of a 500.
    """
    if isinstance(exc, _RequestBodyTooLarge):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_carries_body_too_large(inner) for inner in exc.exceptions)
    return False


class _RequestBodyLimitMiddleware:
    """Enforce the request cap while ASGI body chunks are consumed, not just by header."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        max_bytes = _bounded_int("TSL_MAX_REQUEST_BYTES", 16777216, 1, 104857600)
        received_bytes = 0
        response_started = False

        async def limited_receive():
            nonlocal received_bytes
            message = await receive()
            if message.get("type") == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > max_bytes:
                    raise _RequestBodyTooLarge
            return message

        async def tracking_send(message):
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except BaseException as exc:
            if response_started or not _carries_body_too_large(exc):
                raise
            response = JSONResponse(
                _error_payload(413, "payload_too_large", "Request body too large"),
                status_code=413,
            )
            await response(scope, receive, send)


def install_security(app: FastAPI) -> None:
    """Install fail-closed auth, streamed body cap, and per-process rate limiting.

    Authentication is required by default. Only /health remains public.
    Set TSL_ALLOW_INSECURE_LOCAL_DEV=true only for isolated local development.
    """
    app.add_exception_handler(HTTPException, _handle_http_exception)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(Exception, _handle_unexpected_exception)

    @app.middleware("http")
    async def perimeter(request: Request, call_next):
        path = request.url.path
        edge_denied = _edge_proxy_gate(request)
        if edge_denied is not None:
            return edge_denied
        if path.rstrip("/") not in {item.rstrip("/") for item in _PUBLIC_PATHS} and (
                not _truthy(os.getenv("TSL_ALLOW_INSECURE_LOCAL_DEV"))
                or _truthy(os.getenv("TSL_REQUIRE_AUTH"))):
            expected = os.getenv("TSL_API_TOKEN", "").strip()
            supplied = request.headers.get("x-api-key", "")
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                supplied = auth[7:].strip()
            if len(expected) < 32:
                return JSONResponse(_error_payload(503, "api_auth_misconfigured", "API authentication is misconfigured",
                                                    request_id=_safe_request_id(request)), status_code=503)
            if not supplied or not hmac.compare_digest(supplied, expected):
                return JSONResponse(_error_payload(401, "unauthorized", "Authentication required",
                                                    request_id=_safe_request_id(request)), status_code=401,
                                    headers={"WWW-Authenticate": "Bearer"})

        max_bytes = _bounded_int("TSL_MAX_REQUEST_BYTES", 16777216, 1, 104857600)
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > max_bytes:
                    return JSONResponse(_error_payload(413, "payload_too_large", "Request body too large",
                                                    request_id=_safe_request_id(request)), status_code=413)
            except ValueError:
                return JSONResponse(_error_payload(400, "invalid_content_length", "Invalid Content-Length",
                                                    request_id=_safe_request_id(request)), status_code=400)

        limit = _bounded_int("TSL_RATE_LIMIT_PER_MINUTE", 120, 1, 100000)
        now = time.monotonic()
        client_host = request.client.host if request.client else "unknown"
        key = f"{client_host}:{path}"
        with _LOCK:
            bucket = _BUCKETS[key]
            while bucket and now - bucket[0] >= 60:
                bucket.popleft()
            if len(bucket) >= limit:
                return JSONResponse(_error_payload(429, "rate_limited", "Rate limit exceeded",
                                                    request_id=_safe_request_id(request)), status_code=429,
                                    headers={"Retry-After": "60"})
            bucket.append(now)
        return await call_next(request)

    app.add_middleware(_RequestBodyLimitMiddleware)



async def _handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail
    message = detail if isinstance(detail, str) else "Request could not be completed"
    return JSONResponse(
        _error_payload(exc.status_code, _http_error_code(exc.status_code), message,
                       request_id=_safe_request_id(request)),
        status_code=exc.status_code,
        headers=exc.headers,
    )


async def _handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    fields = []
    for item in exc.errors():
        fields.append({
            "location": [str(part) for part in item.get("loc", ())],
            "message": str(item.get("msg", "Invalid value"))[:200],
            "type": str(item.get("type", "value_error"))[:80],
        })
    return JSONResponse(
        _error_payload(422, "validation_error", "Request validation failed",
                       details=fields, request_id=_safe_request_id(request)),
        status_code=422,
    )



async def _handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
    # Do not serialize exception text: upstream clients may embed credentials in errors.
    return JSONResponse(
        _error_payload(500, "internal_error", "Internal server error",
                       request_id=_safe_request_id(request)),
        status_code=500,
    )
