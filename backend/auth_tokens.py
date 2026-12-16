"""Backward-compatible separation of admin and live confirmation secrets."""
from __future__ import annotations
import hmac
import os

from app_config import app_admin_delegation_enabled, demo_arming_requires_confirmation_token

def _tokens(primary_name: str) -> tuple[str, ...]:
    primary = os.getenv(primary_name, "").strip()
    if len(primary) >= 32:
        # Once the dedicated secret is configured, do not accept the shared legacy token.
        return (primary,)
    legacy = os.getenv("APP_CONFIG_TOKEN", "").strip()
    return (legacy,) if len(legacy) >= 32 else ()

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


def admin_authorized(supplied: str, *, allow_delegation: bool = True) -> bool:
    """Whether a caller may act with admin authority.

    A matching admin token always passes. When the operator explicitly turns on
    app-key delegation the server performs the privileged call with its own admin
    token, so the app never holds one. Delegation needs an admin token to exist on
    the server: with none configured there is nothing to delegate and the answer
    stays false.

    ``allow_delegation=False`` keeps a route token-only. Credential writes, provider
    key writes and approval state changes use it, because the app key ships in every
    APK and must not become admin over them.
    """
    if admin_token_matches(supplied):
        return True
    if not allow_delegation:
        return False
    return app_admin_delegation_enabled() and admin_token_configured()


def admin_token_value() -> str:
    """Return the preferred admin token, falling back to the legacy mobile token."""
    return next(iter(_tokens("TSL_ADMIN_TOKEN")), "")


def live_confirmation_value() -> str:
    """Return the preferred confirmation token, falling back to the legacy token."""
    return next(iter(_tokens("TSL_LIVE_CONFIRMATION_TOKEN")), "")


def live_arming_authorized(account_mode: str, supplied: str, confirmed: bool,
                           explicit_mode: bool = True) -> bool:
    """Whether arming or approving may proceed for this account.

    Real always needs the live-confirmation token. Demo needs it only when the operator
    turns that requirement back on, and then only with an explicit confirm from the app
    and a mode of exactly "demo": an unknown, missing or differently-cased mode is
    refused rather than treated as demo.
    """
    if live_confirmation_matches(supplied):
        return True
    if not explicit_mode:
        return False
    if account_mode != "demo" or confirmed is not True:
        return False
    return not demo_arming_requires_confirmation_token()
