import time

import ai_provider_router as router


def test_openai_requires_explicit_free_tier_opt_in(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.delenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", raising=False)
    configured = {name: {"configured": True} for name in ("openai", "gemini", "groq", "cloudflare")}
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
