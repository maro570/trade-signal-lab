import time

import ai_provider_router as router


def test_openai_requires_explicit_free_tier_opt_in(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.delenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", raising=False)
    configured = {name: {"configured": True} for name in ("openai", "gemini", "groq", "cloudflare")}
    assert router.available_providers(configured) == ["cloudflare", "groq", "gemini"]
    assert router.select_provider(["openai"]) is None
    monkeypatch.setenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", "true")
    assert "openai" in router.available_providers(configured)


def test_provider_rotation_uses_persistent_usage_counts(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.delenv("TSL_AI_OPENAI_FREE_TIER_CONFIRMED", raising=False)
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
    now = 1_800_000_000
    router.record_result("cloudflare", "provider_error", http_status=429, now=now)
    assert router.select_provider(["cloudflare", "groq"], now=now + 1) == "groq"
    assert router.status(now=now + 1)["cloudflare"]["circuit_open"] is True
    assert router.select_provider(["cloudflare"], now=now + 901) == "cloudflare"


def test_server_error_uses_short_circuit_breaker(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    now = 1_800_000_000
    router.record_result("gemini", "provider_error", http_status=503, now=now)
    assert router.select_provider(["gemini"], now=now + 60) is None
    assert router.select_provider(["gemini"], now=now + 121) == "gemini"
