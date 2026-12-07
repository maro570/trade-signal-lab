import time

import ai_provider_router as router


def test_primary_providers_and_separately_confirmed_freellmapi_chat_are_routable(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    configured = {name: {"configured": True} for name in ("gemini", "groq", "cloudflare", "zai", "freellmapi")}
    monkeypatch.delenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", raising=False)
    assert router.available_providers(configured) == []
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "cloudflare,groq,zai,gemini,freellmapi")
    assert router.available_providers(configured) == ["gemini", "groq", "cloudflare", "zai"]
    assert router.available_chat_providers(configured) == ["gemini", "groq", "cloudflare", "zai", "freellmapi"]
    assert router.provider_api_allowed("freellmapi") is True
    assert router.provider_api_allowed("gemini") is True
    assert router.provider_api_allowed("zai") is True


def test_freellmapi_is_excluded_from_sensitive_primary_review_pool(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "freellmapi")
    configured = {"freellmapi": {"configured": True}}
    assert router.available_providers(configured) == []
    assert router.available_chat_providers(configured) == ["freellmapi"]


def test_provider_rotation_uses_persistent_usage_counts(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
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


def test_zai_chat_and_api_test_are_blocked_until_allowlisted(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app

    monkeypatch.setenv("APP_CONFIG_TOKEN", "a" * 40)
    monkeypatch.setenv("ZAI_API_KEY", "test-zai-key-not-real")
    monkeypatch.delenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", raising=False)
    client = TestClient(app)
    chat = client.post(
        "/ai/chat",
        headers={"X-Admin-Token": "a" * 40},
        json={"provider": "zai", "messages": [{"role": "user", "content": "hello"}]},
    )
    api_test = client.post("/ai/test", json={"provider": "zai"})
    assert chat.status_code == 503
    assert api_test.status_code == 503
    assert "billing and data-handling policy" in chat.json()["detail"]


 
def test_other_providers_require_explicit_free_tier_allowlist(monkeypatch):
    monkeypatch.delenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", raising=False)
    assert router.provider_api_allowed("cloudflare") is False
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "cloudflare,gemini,zai")
    assert router.provider_api_allowed("cloudflare") is True
    assert router.provider_api_allowed("zai") is True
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
    assert data["provider_usage_policy"]["eligible_providers"] == ["gemini"]
    assert data["provider_usage_policy"]["paid_usage_allowed_by_default"] is False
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


def test_gemini_is_primary_and_groq_is_fallback_when_both_free_confirmed(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "gemini,groq")
    configured = {"gemini": {"configured": True}, "groq": {"configured": True}}
    providers = router.available_providers(configured)
    assert providers == ["gemini", "groq"]
    now = 1_800_000_000
    assert router.select_provider(providers, now=now) == "gemini"
    router.record_result("gemini", "provider_error", http_status=429, now=now)
    assert router.select_provider(providers, now=now + 1) == "groq"


def test_provider_roles_are_distinct_and_zai_leads_supervision():
    from ai_advisors import PROVIDER_ROLES, provider_system_prompt

    assert set(PROVIDER_ROLES) == {"gemini", "groq", "cloudflare", "zai", "freellmapi"}
    assert len(set(PROVIDER_ROLES.values())) == 5
    assert "lead technical market analyst" in provider_system_prompt("gemini")
    assert "rapid independent signal checker" in provider_system_prompt("groq")
    assert "second independent market reviewer" in provider_system_prompt("cloudflare")
    assert "senior critical reviewer" in provider_system_prompt("zai")
    assert "additional independent technical reviewer" in provider_system_prompt("freellmapi")
    assert "not authorized to review operational journals" in provider_system_prompt("freellmapi", operational=True)
    assert "lead read-only production supervisor" in provider_system_prompt("zai", operational=True)
    assert "backup operations auditor" in provider_system_prompt("gemini", operational=True)


def test_routed_review_prefers_gemini_for_market_and_zai_for_supervision(monkeypatch, tmp_path):
    import asyncio
    import main

    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    calls = []
    configured = {name: {"configured": True} for name in ("gemini", "groq", "cloudflare", "zai")}
    monkeypatch.setattr(main, "ai_provider_status", lambda: configured)
    monkeypatch.setattr(main.ai_provider_router, "available_providers",
                        lambda _configured: ["gemini", "groq", "cloudflare", "zai"])
    monkeypatch.setattr(main.ai_provider_router, "available_chat_providers",
                        lambda _configured: ["gemini", "groq", "cloudflare", "zai", "freellmapi"])
    monkeypatch.setattr(main.ai_provider_router, "select_provider",
                        lambda providers: providers[0] if providers else None)
    monkeypatch.setattr(main.ai_provider_router, "reserve_request", lambda *_args: True)
    monkeypatch.setattr(main.ai_provider_router, "record_result", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main.ai_provider_router, "status", lambda: {})

    async def fake_review(provider, snapshot, system_prompt=None):
        calls.append((provider, system_prompt))
        return {"provider": provider, "status": "ok", "review": {
            "bias": "neutral", "risk_level": "medium", "red_flags": [],
            "missing_data": [], "summary": "test"
        }, "usage": {"input_tokens": 1, "output_tokens": 1}}

    monkeypatch.setattr(main, "review_with_provider", fake_review)
    market = asyncio.run(main._run_routed_ai_review({}, preferred_provider="gemini"))
    supervisor = asyncio.run(main._run_routed_ai_review({}, operational=True, preferred_provider="zai"))

    assert market["selected_provider"] == "gemini"
    assert supervisor["selected_provider"] == "zai"
    assert calls[0][0] == "gemini"
    assert "lead technical market analyst" in calls[0][1]
    assert calls[1][0] == "zai"
    assert "lead read-only production supervisor" in calls[1][1]
    assert {provider for provider, _prompt in calls[1:]} == {"zai", "gemini", "groq", "cloudflare"}


def test_auto_chat_falls_back_after_rate_limit(monkeypatch, tmp_path):
    import asyncio
    import main

    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    configured = {name: {"configured": True} for name in ("gemini", "groq")}
    monkeypatch.setattr(main, "ai_provider_status", lambda: configured)
    monkeypatch.setattr(main.ai_provider_router, "available_providers",
                        lambda _configured: ["gemini", "groq"])
    monkeypatch.setattr(main.ai_provider_router, "select_provider",
                        lambda providers: providers[0] if providers else None)
    monkeypatch.setattr(main.ai_provider_router, "reserve_request", lambda *_args: True)
    monkeypatch.setattr(main.ai_provider_router, "record_result", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main.ai_provider_router, "status", lambda: {})
    calls = []

    async def fake_chat(provider, messages):
        calls.append(provider)
        if provider == "gemini":
            return {"provider": provider, "status": "provider_error", "http_status": 429,
                    "retry_after_seconds": 120}
        return {"provider": provider, "status": "ok", "model": "test-model",
                "reply": "fallback reply", "usage": {"input_tokens": 2, "output_tokens": 3}}

    monkeypatch.setattr(main, "chat_with_provider", fake_chat)
    routed = asyncio.run(main._run_routed_ai_chat(
        [{"role": "user", "content": "hello"}], requested_provider="auto"
    ))
    assert calls == ["gemini", "groq"]
    assert routed["selected_provider"] == "groq"
    assert routed["attempted_providers"] == ["gemini", "groq"]
    assert routed["result"]["reply"] == "fallback reply"
    assert routed["fallback_exhausted"] is False


def test_auto_chat_uses_only_the_four_approved_providers(monkeypatch, tmp_path):
    import asyncio
    import main

    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    configured = {name: {"configured": True} for name in ("gemini", "groq", "cloudflare", "zai")}
    monkeypatch.setattr(main, "ai_provider_status", lambda: configured)
    monkeypatch.setattr(main.ai_provider_router, "available_providers",
                        lambda _configured: ["gemini", "groq", "cloudflare", "zai"])
    monkeypatch.setattr(main.ai_provider_router, "select_provider",
                        lambda providers: providers[0] if providers else None)
    monkeypatch.setattr(main.ai_provider_router, "reserve_request", lambda *_args: True)
    monkeypatch.setattr(main.ai_provider_router, "record_result", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main.ai_provider_router, "status", lambda: {})
    calls = []

    async def fake_chat(provider, messages):
        calls.append(provider)
        return {"provider": provider, "status": "ok", "reply": "ok", "model": "test"}

    monkeypatch.setattr(main, "chat_with_provider", fake_chat)
    routed = asyncio.run(main._run_routed_ai_chat(
        [{"role": "user", "content": "hello"}], requested_provider="auto"
    ))
    assert routed["selected_provider"] == "gemini"
    assert calls == ["gemini"]


def test_primary_free_providers_have_no_app_imposed_default_caps(monkeypatch):
    import ai_provider_router as router

    for provider in ("gemini", "groq", "cloudflare", "zai"):
        monkeypatch.delenv(f"TSL_AI_{provider.upper()}_DAILY_REQUEST_CAP", raising=False)
        monkeypatch.delenv(f"TSL_AI_{provider.upper()}_DAILY_TOKEN_CAP", raising=False)
        assert router._cap(provider, "request") == 0
        assert router._cap(provider, "token") == 0
    monkeypatch.setenv("TSL_AI_GEMINI_DAILY_REQUEST_CAP", "0")
    assert router._cap("gemini", "request") == 0
    monkeypatch.setenv("TSL_AI_GEMINI_DAILY_REQUEST_CAP", "7")
    assert router._cap("gemini", "request") == 7



def test_freellmapi_chat_uses_openai_compatible_gateway(monkeypatch):
    import asyncio
    import ai_advisors
    captured = {}
    class FakeResponse:
        status_code = 200
        headers = {}
        def json(self):
            return {"choices": [{"message": {"content": "تم الرد من FreeLLMAPI"}}], "usage": {"prompt_tokens": 12, "completion_tokens": 8}}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def post(self, url, headers=None, json=None):
            captured.update({"url": url, "headers": headers, "json": json})
            return FakeResponse()
    monkeypatch.setenv("FREELLMAPI_API_KEY", "test-freellmapi-key-not-real")
    monkeypatch.setenv("FREELLMAPI_BASE_URL", "https://gateway.example/v1")
    monkeypatch.setenv("FREELLMAPI_MODEL", "auto")
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", FakeClient)
    result = asyncio.run(ai_advisors.chat_with_provider("freellmapi", [{"role": "user", "content": "مرحبا"}]))
    assert result["status"] == "ok" and result["provider"] == "freellmapi"
    assert result["usage"] == {"input_tokens": 12, "output_tokens": 8}
    assert captured["url"] == "https://gateway.example/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer test-freellmapi-key-not-real"
    assert captured["json"]["model"] == "auto"
    monkeypatch.setenv("FREELLMAPI_BASE_URL", "http://gateway.example/v1")
    assert ai_advisors.provider_status()["freellmapi"]["configured"] is False


def test_freellmapi_is_available_for_market_review_but_not_operational_review(monkeypatch, tmp_path):
    import asyncio
    import main
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    configured = {name: {"configured": True} for name in ("gemini", "groq", "cloudflare", "zai", "freellmapi")}
    monkeypatch.setattr(main, "ai_provider_status", lambda: configured)
    monkeypatch.setattr(main.ai_provider_router, "available_providers",
                        lambda _configured: ["gemini", "groq", "cloudflare", "zai"])
    monkeypatch.setattr(main.ai_provider_router, "available_chat_providers",
                        lambda _configured: ["gemini", "groq", "cloudflare", "zai", "freellmapi"])
    monkeypatch.setattr(main.ai_provider_router, "select_provider", lambda providers: providers[0] if providers else None)
    monkeypatch.setattr(main.ai_provider_router, "reserve_request", lambda *_args: True)
    monkeypatch.setattr(main.ai_provider_router, "record_result", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main.ai_provider_router, "status", lambda: {})
    calls = []
    async def fake_review(provider, snapshot, system_prompt=None):
        calls.append((provider, system_prompt))
        return {"provider": provider, "status": "ok", "review": {"bias": "neutral", "risk_level": "low", "red_flags": [], "missing_data": [], "summary": "ok"}}
    monkeypatch.setattr(main, "review_with_provider", fake_review)
    market = asyncio.run(main._run_routed_ai_review({}, preferred_provider="freellmapi"))
    operational = asyncio.run(main._run_routed_ai_review({}, operational=True, preferred_provider="zai"))
    assert market["selected_provider"] == "freellmapi"
    assert "additional independent technical reviewer" in calls[0][1]
    assert operational["selected_provider"] == "zai"
    assert all(provider != "freellmapi" for provider, _prompt in calls[1:])
