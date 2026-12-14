"""Backward-compatible separation of admin and live confirmation secrets."""
from __future__ import annotations
import hmac
import os

def _tokens(primary_name: str) -> tuple[str, ...]:
    values = (os.getenv(primary_name, "").strip(), os.getenv("APP_CONFIG_TOKEN", "").strip())
    return tuple(dict.fromkeys(v for v in values if len(v) >= 32))

def _matches(supplied: str, primary_name: str) -> bool:
    candidate = (supplied or "").strip()
    return bool(candidate) and any(hmac.compare_digest(candidate, v) for v in _tokens(primary_name))

def admin_token_matches(supplied: str) -> bool:
    return _matches(supplied, "TSL_ADMIN_TOKEN")

def live_confirmation_matches(supplied: str) -> bool:
    return _matches(supplied, "TSL_LIVE_CONFIRMATION_TOKEN")

def admin_token_configured() -> bool:
    return bool(_tokens("TSL_ADMIN_TOKEN"))

def live_confirmation_configured() -> bool:
    return bool(_tokens("TSL_LIVE_CONFIRMATION_TOKEN"))


def admin_token_value() -> str:
    """Return the preferred admin token, falling back to the legacy mobile token."""
    return next(iter(_tokens("TSL_ADMIN_TOKEN")), "")


def live_confirmation_value() -> str:
    """Return the preferred confirmation token, falling back to the legacy token."""
    return next(iter(_tokens("TSL_LIVE_CONFIRMATION_TOKEN")), "")
