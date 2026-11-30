import time

import ai_provider_router as router


def test_openai_requires_explicit_free_tier_opt_in(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.delenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", raising=False)
    configured = {name: {"configured": True} for name in ("openai", "gemini", "groq", "cloudflare", "openrouter")}
    assert router.available_providers(configured) == []
    assert router.select_provider(["openai"]) is None
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "cloudflare,groq,gemini")
    assert router.available_providers(configured) == ["cloudflare", "groq", "gemini"]
    monkeypatch.setenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", "true")
    assert "openai" in router.available_providers(configured)


def test_provider_rotation_uses_persistent_usage_counts(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.delenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", raising=False)
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "cloudflare,groq,gemini")
    providers = ["cloudflare", "groq", "gemini"]
    first = router.select_provider(providers, now=1_800_000_000)
    assert first == "cloudflare"
    router.record_result(first, "ok", http_status=200, latency_ms=42, now=1_800_000_000)
    second = router.select_provider(providers, now=1_800_000_001)
    assert second == "groq"
    assert router.status(now=1_800_000_000)["cloudflare"]["requests_today"] == 1


def test_rate_limit_opens_circuit_and_falls_back(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.delenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", raising=False)
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "cloudflare,groq")
    now = 1_800_000_000
    router.record_result("cloudflare", "provider_error", http_status=429, now=now)
    assert router.select_provider(["cloudflare", "groq"], now=now + 1) == "groq"
    assert router.status(now=now + 1)["cloudflare"]["circuit_open"] is True
    assert router.select_provider(["cloudflare"], now=now + 901) == "cloudflare"


def test_server_error_uses_short_circuit_breaker(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "gemini")
    now = 1_800_000_000
    router.record_result("gemini", "provider_error", http_status=503, now=now)
    assert router.select_provider(["gemini"], now=now + 60) is None
    assert router.select_provider(["gemini"], now=now + 121) == "gemini"


def test_openai_manual_chat_and_api_test_are_blocked_without_free_opt_in(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app

    monkeypatch.setenv("APP_CONFIG_TOKEN", "a" * 40)
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key-not-real")
    monkeypatch.delenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", raising=False)
    client = TestClient(app)
    chat = client.post(
        "/ai/chat",
        headers={"X-Admin-Token": "a" * 40},
        json={"provider": "openai", "messages": [{"role": "user", "content": "hello"}]},
    )
    api_test = client.post("/ai/test", json={"provider": "openai"})
    assert chat.status_code == 503
    assert api_test.status_code == 503
    assert "free-tier-only status" in chat.json()["detail"]


def test_openai_free_quota_opt_in_is_explicit(monkeypatch):
    monkeypatch.delenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", raising=False)
    assert router.openai_api_allowed() is False
    monkeypatch.setenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", "true")
    assert router.openai_api_allowed() is True

 
def test_other_providers_require_explicit_free_tier_allowlist(monkeypatch):
    monkeypatch.delenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", raising=False)
    assert router.provider_api_allowed("cloudflare") is False
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "cloudflare,gemini")
    assert router.provider_api_allowed("cloudflare") is True
    assert router.provider_api_allowed("groq") is False


def test_provider_status_exposes_free_policy_and_router_without_secrets(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from main import app

    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-not-real")
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "gemini")
    response = TestClient(app).get("/ai/providers")
    assert response.status_code == 200
    data = response.json()
    assert data["free_tier_policy"]["eligible_providers"] == ["gemini"]
    assert data["free_tier_policy"]["paid_usage_allowed_by_default"] is False
    assert "api_key" not in response.text.lower()


def test_daily_request_cap_is_reserved_atomically_before_provider_call(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "groq")
    monkeypatch.setenv("TSL_AI_GROQ_DAILY_REQUEST_CAP", "1")
    monkeypatch.setenv("TSL_AI_GROQ_DAILY_TOKEN_CAP", "1000")
    assert router.reserve_request("groq", estimated_tokens=200, now=1_800_000_000)
    assert not router.reserve_request("groq", estimated_tokens=10, now=1_800_000_001)
    router.record_result("groq", "ok", http_status=200, latency_ms=50,
                         usage={"input_tokens": 80, "output_tokens": 20},
                         estimated_tokens=200, reserved=True, now=1_800_000_002)
    state = router.status(now=1_800_000_003)["groq"]
    assert state["requests_today"] == 1
    assert state["tokens_today"] == 100
    assert state["requests_remaining"] == 0
    assert state["quota_limited"] is True


def test_daily_token_cap_blocks_over_budget_estimate(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "gemini")
    monkeypatch.setenv("TSL_AI_GEMINI_DAILY_TOKEN_CAP", "150")
    assert router.reserve_request("gemini", estimated_tokens=100, now=1_800_000_000)
    assert not router.reserve_request("gemini", estimated_tokens=51, now=1_800_000_001)
    router.record_result("gemini", "ok", usage={"input_tokens": 90, "output_tokens": 20},
                         estimated_tokens=100, reserved=True, now=1_800_000_002)
    assert not router.reserve_request("gemini", estimated_tokens=41, now=1_800_000_003)
    assert router.status(now=1_800_000_003)["gemini"]["tokens_today"] == 110


def test_retry_after_controls_circuit_cooldown(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "cloudflare")
    now = 1_800_000_000
    router.record_result("cloudflare", "provider_error", http_status=429,
                         retry_after_seconds=2400, now=now)
    state = router.status(now=now + 1)["cloudflare"]
    assert state["circuit_open"] is True
    assert state["cooldown_until"] == now + 2400


def test_daily_counters_reset_on_utc_day_rollover(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "groq")
    day_one = 1_800_000_000
    day_two = day_one + 86400
    router.record_result("groq", "ok", usage={"input_tokens": 20, "output_tokens": 10}, now=day_one)
    assert router.reserve_request("groq", estimated_tokens=50, now=day_two)
    state = router.status(now=day_two)["groq"]
    assert state["requests_today"] == 0
    assert state["reserved_requests_today"] == 1
    router.record_result("groq", "ok", usage={"input_tokens": 15, "output_tokens": 5},
                         estimated_tokens=50, reserved=True, now=day_two + 1)
    state = router.status(now=day_two + 1)["groq"]
    assert state["requests_today"] == 1
    assert state["tokens_today"] == 20


def test_cooldown_prevents_manual_reservation(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "groq")
    now = 1_800_000_000
    router.record_result("groq", "provider_error", http_status=429, now=now)
    assert not router.reserve_request("groq", estimated_tokens=10, now=now + 1)
    assert router.reserve_request("groq", estimated_tokens=10, now=now + 901)


def test_chat_endpoint_records_provider_usage_and_enforces_daily_budget(monkeypatch, tmp_path):
    import asyncio
    import main
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "c" * 40)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key-not-real")
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "groq")
    monkeypatch.setenv("TSL_AI_GROQ_DAILY_REQUEST_CAP", "1")
    async def fake_chat(provider, messages):
        return {"provider": provider, "status": "ok", "model": "test-model",
                "reply": "تم", "usage": {"input_tokens": 30, "output_tokens": 10}}
    monkeypatch.setattr(main, "chat_with_provider", fake_chat)
    client = TestClient(main.app)
    headers = {"X-Admin-Token": "c" * 40}
    payload = {"provider": "groq", "messages": [{"role": "user", "content": "مرحبا"}]}
    first = client.post("/ai/chat", headers=headers, json=payload)
    second = client.post("/ai/chat", headers=headers, json=payload)
    assert first.status_code == 200
    assert first.json()["usage"] == {"input_tokens": 30, "output_tokens": 10}
    assert second.status_code == 429
    state = router.status()["groq"]
    assert state["requests_today"] == 1
    assert state["tokens_today"] == 40


def test_chat_context_compaction_keeps_latest_user_message(monkeypatch):
    from ai_advisors import compact_chat_messages
    monkeypatch.setenv("TSL_AI_CHAT_CONTEXT_CHAR_BUDGET", "2000")
    messages = [
        {"role": "user", "content": "A" * 4000},
        {"role": "assistant", "content": "B" * 4000},
        {"role": "user", "content": "C" * 4000},
        {"role": "assistant", "content": "D" * 4000},
        {"role": "user", "content": "LATEST QUESTION"},
    ]
    compacted = compact_chat_messages(messages)
    assert compacted[-1] == {"role": "user", "content": "LATEST QUESTION"}
    assert sum(len(item["content"]) for item in compacted) <= 2000
    assert len(compacted) < len(messages)

def test_openrouter_requires_explicit_free_allowlist_and_hard_daily_cap(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.delenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", raising=False)
    monkeypatch.delenv("TSL_AI_OPENROUTER_DAILY_REQUEST_CAP", raising=False)
    assert router.provider_api_allowed("openrouter") is False
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "openrouter")
    assert router.provider_api_allowed("openrouter") is True
    assert router._cap("openrouter", "request") == 45
    monkeypatch.setenv("TSL_AI_OPENROUTER_DAILY_REQUEST_CAP", "1000")
    assert router._cap("openrouter", "request") == 45
    monkeypatch.setenv("TSL_AI_OPENROUTER_DAILY_REQUEST_CAP", "0")
    assert router._cap("openrouter", "request") == 45


def test_openrouter_minute_cap_is_reserved_atomically(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "openrouter")
    monkeypatch.setenv("TSL_AI_OPENROUTER_RPM_CAP", "2")
    now = 1_800_000_000
    assert router.reserve_request("openrouter", estimated_tokens=10, now=now)
    assert router.reserve_request("openrouter", estimated_tokens=10, now=now + 1)
    assert not router.reserve_request("openrouter", estimated_tokens=10, now=now + 2)
    assert router.reserve_request("openrouter", estimated_tokens=10, now=now + 60)


def test_openrouter_rpm_cap_cannot_exceed_free_tier_ceiling(monkeypatch):
    monkeypatch.setenv("TSL_AI_OPENROUTER_RPM_CAP", "100")
    assert router._openrouter_rpm_cap() == 15
    monkeypatch.setenv("TSL_AI_OPENROUTER_RPM_CAP", "0")
    assert router._openrouter_rpm_cap() == 15


def test_openrouter_rejects_non_free_model_override():
    from ai_advisors import _openrouter_model_is_free
    assert _openrouter_model_is_free("openrouter/free")
    assert _openrouter_model_is_free("meta-llama/llama-3.3-70b-instruct:free")
    assert not _openrouter_model_is_free("openai/gpt-4.1")
    assert not _openrouter_model_is_free("openrouter/auto")

