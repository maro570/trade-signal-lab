import asyncio
import json

import ai_advisors


class _FakeResponse:
    status_code = 200
    headers = {}

    def json(self):
        return {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "bias": "neutral",
                        "risk_level": "medium",
                        "red_flags": [],
                        "missing_data": [],
                        "summary": "synthetic provider adapter test"
                    })
                }
            }],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10}
        }


class _FakeAsyncClient:
    calls = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def post(self, endpoint, headers=None, json=None):
        self.calls.append({"endpoint": endpoint, "headers": headers, "body": json})
        return _FakeResponse()


def test_fortytwo_review_sends_only_deidentified_technical_allowlist(monkeypatch):
    _FakeAsyncClient.calls = []
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setenv("FORTYTWO_API_KEY", "test-fortytwo-key-not-real")
    monkeypatch.setenv("FORTYTWO_MODEL", "deepseek/deepseek-v4.1-flash-1017:free")
    snapshot = {
        "symbol": "EURUSD",
        "account_mode": "real",
        "account_id": "private-account-id",
        "balance": 12345.67,
        "raw_candles": [{"open": 1.0, "close": 1.1}],
        "timeframe": "5m",
        "engine_direction": "WAIT",
        "engine_score": 42,
        "quality": "test",
        "regime": "range",
        "indicators": {"rsi": 51.2},
        "risk_notes": ["synthetic test only"],
        "data_source": "synthetic_test",
        "is_live_data": False,
    }
    result = asyncio.run(ai_advisors.review_with_provider("fortytwo", snapshot))
    assert result["status"] == "ok"
    call = _FakeAsyncClient.calls[-1]
    assert call["endpoint"] == "https://api.fortytwo.network/v1/chat/completions"
    assert call["body"]["model"] == "deepseek/deepseek-v4.1-flash-1017:free"
    assert call["body"]["response_format"] == {"type": "json_object"}
    user_content = call["body"]["messages"][1]["content"]
    sent = json.loads(user_content.split("\n", 1)[1])
    assert sent == {
        "timeframe": "5m",
        "engine_direction": "WAIT",
        "engine_score": 42,
        "quality": "test",
        "regime": "range",
        "indicators": {"rsi": 51.2},
        "risk_notes": ["synthetic test only"],
        "data_source": "synthetic_test",
        "is_live_data": False,
    }
    assert "private-account-id" not in user_content
    assert "EURUSD" not in user_content
    assert "12345.67" not in user_content


def test_deepseek_review_uses_official_paid_api_model(monkeypatch):
    _FakeAsyncClient.calls = []
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key-not-real")
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    result = asyncio.run(ai_advisors.review_with_provider(
        "deepseek",
        {"timeframe": "1m", "engine_direction": "WAIT", "indicators": {}}
    ))
    assert result["status"] == "ok"
    call = _FakeAsyncClient.calls[-1]
    assert call["endpoint"] == "https://api.deepseek.com/chat/completions"
    assert call["body"]["model"] == "deepseek-flash"
    assert call["body"]["response_format"] == {"type": "json_object"}


def test_fortytwo_rolling_limits_keep_headroom_below_published_free_tier(monkeypatch, tmp_path):
    import ai_provider_router as router

    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "fortytwo")
    monkeypatch.setenv("TSL_AI_FORTYTWO_FREE_DATA_SHARING_ACCEPTED", "true")
    monkeypatch.setenv("TSL_AI_FORTYTWO_MAX_REQUESTS_PER_MINUTE", "1")
    monkeypatch.setenv("TSL_AI_FORTYTWO_MAX_REQUESTS_PER_HOUR", "3")
    monkeypatch.setenv("TSL_AI_FORTYTWO_HOURLY_TOKEN_CAP", "500000")
    now = 1_800_000_000
    assert router.reserve_request("fortytwo", estimated_tokens=200_000, now=now)
    assert not router.reserve_request("fortytwo", estimated_tokens=10, now=now + 1)
    assert router.reserve_request("fortytwo", estimated_tokens=200_000, now=now + 61)
    assert not router.reserve_request("fortytwo", estimated_tokens=150_001, now=now + 122)
    state = router.status(now=now + 122)["fortytwo"]
    assert state["rolling_limits"]["requests_last_hour"] == 2
    assert state["rolling_limits"]["estimated_tokens_last_hour"] == 400_000


def test_new_provider_request_models_allow_review_but_not_fortytwo_chat():
    import pytest
    from pydantic import ValidationError
    from main import AIProviderTestRequest, AIReviewRequest, AIChatRequest

    assert AIProviderTestRequest(provider="deepseek").provider == "deepseek"
    assert AIProviderTestRequest(provider="fortytwo").provider == "fortytwo"
    assert AIReviewRequest.model_validate({
        "analysis": {
            "symbol": "EURUSD",
            "timeframe": "1m",
            "mode": "forex",
            "candles": [{"open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0}] * 60
        },
        "providers": ["fortytwo", "deepseek"]
    }).providers == ["fortytwo", "deepseek"]
    with pytest.raises(ValidationError):
        AIChatRequest(provider="deepseek", messages=[{"role": "user", "content": "test"}])
    with pytest.raises(ValidationError):
        AIChatRequest(provider="fortytwo", messages=[{"role": "user", "content": "test"}])


def test_operational_reviews_exclude_deepseek_and_fortytwo(monkeypatch):
    import main

    monkeypatch.setattr(main, "ai_provider_status", lambda: {
        "deepseek": {"configured": True}, "fortytwo": {"configured": True}
    })
    monkeypatch.setattr(main.ai_provider_router, "available_providers",
                        lambda _configured: ["deepseek", "fortytwo"])
    result = asyncio.run(main._run_routed_ai_review({}, operational=True))
    assert result["attempts"] == {}
    assert result["selected_provider"] is None


def test_market_review_can_route_to_fortytwo_when_explicitly_selected(monkeypatch):
    import main

    monkeypatch.setattr(main, "ai_provider_status", lambda: {"fortytwo": {"configured": True}})
    monkeypatch.setattr(main.ai_provider_router, "available_providers",
                        lambda _configured: ["fortytwo"])
    monkeypatch.setattr(main.ai_provider_router, "select_provider",
                        lambda providers: providers[0] if providers else None)
    monkeypatch.setattr(main.ai_provider_router, "reserve_request", lambda *_args: True)
    monkeypatch.setattr(main.ai_provider_router, "record_result", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main.ai_provider_router, "status", lambda: {})

    async def fake_review(provider, snapshot, system_prompt=None):
        return {"provider": provider, "status": "ok", "review": {
            "bias": "neutral", "risk_level": "medium", "red_flags": [],
            "missing_data": [], "summary": "synthetic"
        }}

    monkeypatch.setattr(main, "review_with_provider", fake_review)
    result = asyncio.run(main._run_routed_ai_review(
        {"timeframe": "5m"}, requested=["fortytwo"], preferred_provider="fortytwo"
    ))
    assert result["selected_provider"] == "fortytwo"


def test_new_providers_reject_unapproved_model_variants(monkeypatch):
    monkeypatch.setenv("FORTYTWO_API_KEY", "test-fortytwo-key-not-real")
    monkeypatch.setenv("FORTYTWO_MODEL", "deepseek/deepseek-v4.1-flash-1017")
    fortytwo = ai_advisors.provider_status()["fortytwo"]
    assert fortytwo["configured"] is False
    result = asyncio.run(ai_advisors.review_with_provider("fortytwo", {"timeframe": "1m"}))
    assert result["status"] == "blocked_non_free_model"

    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key-not-real")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-v4-pro")
    deepseek = ai_advisors.provider_status()["deepseek"]
    assert deepseek["configured"] is False
    result = asyncio.run(ai_advisors.review_with_provider("deepseek", {"timeframe": "1m"}))
    assert result["status"] == "blocked_unapproved_model"


def test_deepseek_demo_snapshot_removes_identifiers_and_raw_records():
    from main import _deepseek_demo_evidence_snapshot

    source = {
        "account_mode": "demo",
        "demo_history_evidence": {
            "account_fingerprint": "hashed-fingerprint",
            "deals_total": 42,
            "instrument_activity_counts": {"EURUSD": 20},
            "raw_deals": [{"deal_id": "12345"}],
            "position_lifecycle_summary": {"positions_seen": 12, "position_id": "98765"},
        },
        "configuration_snapshot": {"strategy_revision": 3},
        "review_constraints": {"advisory_only": True},
    }
    sanitized = _deepseek_demo_evidence_snapshot(source)
    evidence = sanitized["demo_history_evidence"]
    assert "account_fingerprint" not in evidence
    assert "raw_deals" not in evidence
    assert "position_id" not in evidence["position_lifecycle_summary"]
    assert evidence["deals_total"] == 42
    assert evidence["instrument_activity_counts"] == {"EURUSD": 20}
    assert sanitized["configuration_snapshot"]["strategy_revision"] == 3
