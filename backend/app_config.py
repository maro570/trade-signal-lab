"""Non-secret server configuration the mobile app loads instead of asking the user to type it.

The app should ask the user for two things only: the Exness account number and
that account's API key. Everything else either already lives on the server or is
derived from the code, so the server publishes it here.

This module never returns secret material. Admin, live-confirmation, provider and
broker credentials stay on the server, and the privileged calls that need them are
performed there. ``secrets_included`` is asserted to stay false by the tests.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from app_version import ANDROID_VERSION_CODE, ANDROID_VERSION_NAME, API_VERSION
from timeframe_catalog import TIMEFRAME_SECONDS, TIMEFRAMES

SCHEMA_VERSION = 1

# Minimum closed-candle window the engine pipeline will evaluate. This is a request-size floor,
# not a model requirement: chronos-3-mini's context window is 32,768 steps. It used to exist as
# 512, 256 and 257 in four different files, so lowering it in one place left the next one
# refusing - three deploys to find three copies. One constant, overridable, imported everywhere.
MINIMUM_ENGINE_CANDLES = max(64, int(os.getenv("TSL_MIN_ENGINE_CANDLES", "200") or 200))

# Where each value the app needs comes from. The app renders this block in the
# settings screen so the answer to "what do I still have to type?" is visible in
# the product and not only in the docs.
APP_INPUT_SOURCES: dict[str, str] = {
    "server_address": "build_config",
    "app_key": "user_once",
    "account_number": "user",
    "account_api_key": "user",
    "admin_token": "server_only",
    "live_confirmation_token": "server_only",
    "exness_private_key": "server_only_once",
    "ai_provider_keys": "server_only",
    "exness_gateway": "server_only",
}

_SECRET_MARKERS = (
    "token", "secret", "password", "private_key", "api_key", "apikey",
    "credential", "authorization", "cookie",
)

# Keys that name a secret-shaped word on purpose: the attestation flag itself and
# the input-source map, whose values are vocabulary words rather than values.
_SECRET_KEY_EXEMPT = {"secrets_included"}
_SECRET_KEY_EXEMPT_BRANCHES = {"app_inputs"}


# Routes that app-key delegation must never reach: they write broker credentials, write
# provider keys, rewrite the engine or strategy weights behind every signal, or change
# approval state. They keep requiring the server's own admin token even when
# TSL_APP_DELEGATED_ADMIN is on.
DELEGATION_EXCLUDED_ROUTES = (
    "POST /exness/api/configure",
    "POST /exness/accounts/{account_mode}/configure",
    "POST /ai/configure",
    "POST /ai/supervisor/workflows/{run_id}/approval",
    "POST /ai/supervisor/optimization/decision",
)


def _truthy(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def app_admin_delegation_enabled() -> bool:
    """Whether the operator lets app-key callers use the server's admin token.

    Off by default: turning it on is a deployment decision that widens what the
    app key can do. It never covers live execution approval.
    """
    return _truthy("TSL_APP_DELEGATED_ADMIN")


def demo_arming_requires_confirmation_token() -> bool:
    """Whether arming the Demo account still needs the live-confirmation token.

    Off by default: a Demo session runs on its own encrypted profile and cannot reach
    a real account, so the app key plus an explicit confirm is enough. Set it to true
    to restore the old behaviour where every arming needed the token.
    """
    return _truthy("TSL_DEMO_ARMING_REQUIRES_CONFIRMATION_TOKEN")


def capabilities() -> dict[str, Any]:
    """What the app may do without holding a privileged secret."""
    return {
        "server_admin_delegation": app_admin_delegation_enabled(),
        "server_admin_delegation_env": "TSL_APP_DELEGATED_ADMIN",
        "server_admin_delegation_excludes": list(DELEGATION_EXCLUDED_ROUTES),
        "live_approval": "app_confirmation_required",
        "live_approval_note": (
            "Live actions still require an explicit confirmation in the app for each "
            "candidate; no server flag makes an approval automatic."
        ),
    }


def _account_block(profiles: Mapping[str, Any] | None) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for mode in ("demo", "real"):
        row = dict((profiles or {}).get(mode) or {})
        result[mode] = {
            "configured": bool(row.get("configured")),
            "account_id_suffix": row.get("account_id_suffix"),
            "gateway_valid": bool(row.get("gateway_valid")),
            "gateway_requires_update": bool(row.get("gateway_requires_update")),
        }
    return result


def _provider_block(providers: Iterable[str] | None) -> list[dict[str, Any]]:
    """Provider names only. Keys are never part of this payload."""
    return [{"name": str(name), "configured": True} for name in (providers or [])]


def build_app_config(
    *,
    profiles: Mapping[str, Any] | None = None,
    engines: Iterable[str] | None = None,
    providers: Iterable[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compose the app configuration payload from values the server already owns."""
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    payload: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "version": {
            "api": API_VERSION,
            "android_version_name": ANDROID_VERSION_NAME,
            "android_version_code": ANDROID_VERSION_CODE,
        },
        "server_time_utc": moment.isoformat().replace("+00:00", "Z"),
        "market": {
            "timeframes": list(TIMEFRAMES),
            "timeframe_seconds": dict(TIMEFRAME_SECONDS),
            "minimum_engine_candles": MINIMUM_ENGINE_CANDLES,
        },
        "research": {
            "engines": [str(name) for name in (engines or [])],
        },
        "accounts": _account_block(profiles),
        "ai": {"providers": _provider_block(providers)},
        "app_inputs": dict(APP_INPUT_SOURCES),
        "capabilities": capabilities(),
        "secrets_included": False,
    }
    return payload


def find_secret_keys(value: Any, path: str = "") -> list[str]:
    """Return dotted paths whose key name looks like secret material.

    Used by the tests to prove the payload stays free of credentials even as the
    block grows.
    """
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, child in value.items():
            key_text = str(key)
            child_path = f"{path}.{key_text}" if path else key_text
            if key_text in _SECRET_KEY_EXEMPT or key_text in _SECRET_KEY_EXEMPT_BRANCHES:
                continue
            if any(marker in key_text.lower() for marker in _SECRET_MARKERS):
                found.append(child_path)
            found.extend(find_secret_keys(child, child_path))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            found.extend(find_secret_keys(child, f"{path}[{index}]"))
    return found
