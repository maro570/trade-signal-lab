"""Narrow, read-only API surface for an authenticated remote control client.

This router intentionally does not expose shell execution, arbitrary URLs, account
identifiers, broker credentials, trading endpoints, configuration mutations or
Real-account event details.
"""
from __future__ import annotations

import hmac
import logging
import os
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request

import ai_supervisor
from ai_advisors import provider_status as ai_provider_status
import local_ai_runtime

router = APIRouter(prefix="/__tsl/control", tags=["read-only-control"])
_LOG = logging.getLogger("tsl.control_bridge")

_LOCAL_FIELDS = (
    "enabled", "ready", "runtime", "location", "reason",
    "model_configured", "memory_guard_passed",
    "internet_search_enabled", "internet_search_status",
    "internet_search_provider", "probe_type", "inference_verified",
)
_PROVIDER_FIELDS = ("configured", "enabled", "ready", "model", "status", "reason")


def _authorize(token: str, request: Request, action: str) -> None:
    expected = os.getenv("TSL_CONTROL_TOKEN", "").strip()
    request_id = request.headers.get("x-tsl-request-id", "")[:100]
    app_token = os.getenv("TSL_API_TOKEN", "").strip()
    if len(expected) < 32 or len(expected) > 128 or expected == app_token:
        _LOG.warning("control_bridge_auth_rejected", extra={
            "event": "control_bridge_auth_rejected", "action": action,
            "request_id": request_id, "reason": "control_secret_missing_or_invalid",
        })
        raise HTTPException(status_code=503, detail="Read-only control bridge is not configured")
    try:
        supplied_bytes = token.encode("ascii")
        expected_bytes = expected.encode("ascii")
    except (AttributeError, UnicodeEncodeError):
        supplied_bytes = b""
        expected_bytes = b""
    if not supplied_bytes or not expected_bytes:
        matches = False
    else:
        supplied_fixed = supplied_bytes[:128].ljust(128, bytes(1))
        expected_fixed = expected_bytes.ljust(128, bytes(1))
        bytes_match = hmac.compare_digest(supplied_fixed, expected_fixed)
        same_length = len(supplied_bytes) == len(expected_bytes)
        matches = bool(bytes_match & same_length)
    if not matches:
        _LOG.warning("control_bridge_auth_rejected", extra={
            "event": "control_bridge_auth_rejected", "action": action,
            "request_id": request_id, "reason": "invalid_control_token",
        })
        raise HTTPException(status_code=401, detail="Control bridge authentication required")


def _audit(request: Request, action: str, **details: object) -> None:
    _LOG.info(
        "control_bridge_access",
        extra={
            "event": "control_bridge_access",
            "action": action,
            "request_id": request.headers.get("x-tsl-request-id", "")[:100],
            **details,
        },
    )


def _local_summary(state: dict) -> dict:
    return {key: state[key] for key in _LOCAL_FIELDS if key in state}


def _provider_summary() -> dict:
    source = ai_provider_status()
    result = {}
    if isinstance(source, dict):
        for name, value in source.items():
            if not isinstance(value, dict):
                continue
            result[str(name)[:40]] = {
                key: value[key] for key in _PROVIDER_FIELDS if key in value
            }
    return result


@router.get("/health")
def control_health(
    request: Request,
    x_control_token: str = Header(default="", alias="X-TSL-Control-Token"),
):
    _authorize(x_control_token, request, "health")
    _audit(request, "health")
    return {
        "status": "ok",
        "service": "trade-signal-lab-api",
        "execution": "analysis_only",
        "read_only": True,
    }


@router.get("/supervisor")
async def control_supervisor_status(
    request: Request,
    x_control_token: str = Header(default="", alias="X-TSL-Control-Token"),
):
    _authorize(x_control_token, request, "supervisor_status")
    local = await local_ai_runtime.readiness()
    _audit(request, "supervisor_status")
    return {
        "journal": ai_supervisor.status(),
        "providers": _provider_summary(),
        "local_ai": _local_summary(local),
        "permissions": {
            "read_only": True,
            "can_execute_orders": False,
            "can_change_settings": False,
            "can_enable_real_trading": False,
        },
    }


@router.get("/local-ai")
async def control_local_ai_status(
    request: Request,
    x_control_token: str = Header(default="", alias="X-TSL-Control-Token"),
):
    _authorize(x_control_token, request, "local_ai_status")
    state = await local_ai_runtime.readiness()
    _audit(request, "local_ai_status")
    return _local_summary(state)


@router.get("/events")
def control_recent_events(
    request: Request,
    account_mode: Literal["system", "demo"] = Query(default="system"),
    limit: int = Query(default=20, ge=1, le=50),
    x_control_token: str = Header(default="", alias="X-TSL-Control-Token"),
):
    _authorize(x_control_token, request, "recent_events")
    raw_items = ai_supervisor.recent_events(account_mode, limit)
    # Event payloads are intentionally omitted: their schemas vary and may contain
    # account or provider details that are not suitable for remote diagnostics.
    items = [
        {
            key: item[key]
            for key in ("event_id", "account_mode", "event_type", "occurred_at")
            if key in item
        }
        for item in raw_items
        if isinstance(item, dict)
    ]
    _audit(request, "recent_events", account_mode=account_mode, limit=limit)
    return {
        "items": items,
        "count": len(items),
        "account_mode": account_mode,
        "real_account_details_included": False,
    }
