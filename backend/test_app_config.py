"""The app configuration payload carries no credentials and states where each input comes from."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

import app_config
from app_config import (
    APP_INPUT_SOURCES,
    SCHEMA_VERSION,
    build_app_config,
    find_secret_keys,
)

INPUT_SOURCES = {
    "build_config", "user", "user_once", "server_only", "server_only_once",
}
ENGINES = ("chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
           "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m")
STRATEGIES = ("ema_directional_efficiency_trend", "donchian_atr_breakout",
              "bollinger_rsi_mean_reversion", "macd_roc_momentum",
              "volatility_expansion", "liquidity_sweep_reversal")


def sample_payload() -> dict:
    return build_app_config(
        profiles={
            "demo": {"configured": True, "account_id_suffix": "8412",
                     "gateway_valid": True, "gateway_requires_update": False},
            "real": {"configured": False, "account_id_suffix": None,
                     "gateway_valid": False, "gateway_requires_update": False},
        },
        engines=ENGINES,
        strategies=STRATEGIES,
        providers=["gemini", "groq"],
        now=datetime(2026, 12, 16, 9, 30, tzinfo=timezone.utc),
    )


def test_payload_is_stable_and_marks_itself_secret_free():
    payload = sample_payload()
    assert payload["schema"] == SCHEMA_VERSION
    assert payload["secrets_included"] is False
    assert payload["server_time_utc"] == "2026-12-16T09:30:00Z"
    assert payload["market"]["timeframes"] == ["1m", "5m", "15m", "30m", "1h", "4h"]
    assert payload["research"]["engines"] == list(ENGINES)
    assert payload["research"]["strategies"] == list(STRATEGIES)
    assert payload["ai"]["providers"] == [
        {"name": "gemini", "configured": True},
        {"name": "groq", "configured": True},
    ]


def test_no_credential_shaped_keys_anywhere_in_the_payload():
    assert find_secret_keys(sample_payload()) == []


def test_the_scanner_still_catches_a_leaked_credential():
    payload = sample_payload()
    payload["ai"]["gemini_api_key"] = "x"
    assert find_secret_keys(payload) == ["ai.gemini_api_key"]
    payload = sample_payload()
    payload["accounts"]["demo"]["nested"] = {"admin_token": "x"}
    assert find_secret_keys(payload) == ["accounts.demo.nested.admin_token"]


def test_input_source_block_uses_the_fixed_vocabulary():
    payload = sample_payload()
    assert payload["app_inputs"] == APP_INPUT_SOURCES
    assert set(payload["app_inputs"].values()) <= INPUT_SOURCES
    assert payload["app_inputs"]["admin_token"] == "server_only"
    assert payload["app_inputs"]["live_confirmation_token"] == "server_only"
    assert payload["app_inputs"]["server_address"] == "build_config"
    assert payload["app_inputs"]["account_number"] == "user"
    assert payload["app_inputs"]["account_api_key"] == "user"


def test_account_block_reports_presence_without_identifiers():
    accounts = sample_payload()["accounts"]
    assert accounts["demo"]["configured"] is True
    assert accounts["demo"]["account_id_suffix"] == "8412"
    assert accounts["real"]["configured"] is False
    assert "account_id" not in accounts["demo"]


def test_missing_profiles_default_to_not_configured():
    payload = build_app_config()
    assert payload["accounts"]["demo"]["configured"] is False
    assert payload["accounts"]["real"]["configured"] is False
    assert payload["research"]["engines"] == []
    assert payload["ai"]["providers"] == []


def test_admin_delegation_is_off_by_default_and_never_covers_live_approval(monkeypatch):
    monkeypatch.delenv("TSL_APP_DELEGATED_ADMIN", raising=False)
    capabilities = sample_payload()["capabilities"]
    assert capabilities["server_admin_delegation"] is False
    assert capabilities["server_admin_delegation_env"] == "TSL_APP_DELEGATED_ADMIN"
    assert capabilities["live_approval"] == "app_confirmation_required"


@pytest.mark.parametrize("value,expected", [
    ("1", True), ("true", True), ("on", True), ("yes", True),
    ("0", False), ("false", False), ("", False), ("off", False),
])
def test_delegation_flag_parsing(monkeypatch, value, expected):
    monkeypatch.setenv("TSL_APP_DELEGATED_ADMIN", value)
    assert app_config.app_admin_delegation_enabled() is expected


def test_config_route_returns_the_payload_without_credentials():
    from fastapi.testclient import TestClient
    from main import app

    response = TestClient(app).get("/app/config")
    assert response.status_code == 200
    body = response.json()
    assert body["secrets_included"] is False
    assert body["market"]["timeframes"] == ["1m", "5m", "15m", "30m", "1h", "4h"]
    assert set(body["accounts"]) == {"demo", "real"}
    body_without_inputs = dict(body)
    body_without_inputs.pop("app_inputs")
    assert find_secret_keys(body_without_inputs) == []
