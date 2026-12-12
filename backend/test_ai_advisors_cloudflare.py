import asyncio

import ai_advisors


class _FakeResponse:
    status_code = 200
    headers = {}

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class _FakeAsyncClient:
    requests = []

    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, endpoint, headers=None, json=None):
        self.requests.append({"endpoint": endpoint, "headers": headers, "body": json})
        if "/interactions" in endpoint:
            return _FakeResponse({
                "output_text": (
                    '{"bias":"neutral","risk_level":"medium","red_flags":[],'
                    '"missing_data":[],"summary":"synthetic test"}'
                )
            })
        is_review = any(
            str(message.get("content", "")).startswith("Review this sanitized")
            for message in (json or {}).get("messages", [])
        )
        content = (
            '{"bias":"neutral","risk_level":"medium","red_flags":[],'
            '"missing_data":[],"summary":"synthetic test"}'
            if is_review else "synthetic assistant reply"
        )
        if "/ai/run/" in endpoint:
            return _FakeResponse({
                "success": True,
                "result": {
                    "response": content,
                    "usage": {"prompt_tokens": 2, "completion_tokens": 3},
                },
            })
        return _FakeResponse({
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 3},
        })


def test_cloudflare_supervisor_review_omits_model_specific_max_tokens(monkeypatch):
    _FakeAsyncClient.requests = []
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-account")
    monkeypatch.setenv("CLOUDFLARE_AI_MODEL", "@cf/zai-org/glm-4.7-flash")
    monkeypatch.setenv("CLOUDFLARE_AI_GATEWAY_ID", "trade-signal-lab-ai")
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", _FakeAsyncClient)

    result = asyncio.run(ai_advisors.review_with_provider(
        "cloudflare",
        {"account_mode": "system", "summary": "sanitized synthetic snapshot"},
    ))

    assert result["status"] == "ok"
    body = _FakeAsyncClient.requests[-1]["body"]
    assert body["model"] == "@cf/zai-org/glm-4.7-flash"
    assert _FakeAsyncClient.requests[-1]["headers"]["cf-aig-gateway-id"] == "trade-signal-lab-ai"
    assert "max_tokens" not in body


def test_cloudflare_chat_omits_model_specific_max_tokens(monkeypatch):
    _FakeAsyncClient.requests = []
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-account")
    monkeypatch.setenv("CLOUDFLARE_AI_MODEL", "@cf/zai-org/glm-4.7-flash")
    monkeypatch.setenv("CLOUDFLARE_AI_GATEWAY_ID", "trade-signal-lab-ai")
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", _FakeAsyncClient)

    result = asyncio.run(ai_advisors.chat_with_provider(
        "cloudflare", [{"role": "user", "content": "synthetic test"}]
    ))

    assert result["status"] == "ok"
    body = _FakeAsyncClient.requests[-1]["body"]
    assert body["model"] == "@cf/zai-org/glm-4.7-flash"
    assert _FakeAsyncClient.requests[-1]["headers"]["cf-aig-gateway-id"] == "trade-signal-lab-ai"
    assert "max_tokens" not in body


def test_cloudflare_gateway_is_optional_and_validated(monkeypatch):
    headers = {"Content-Type": "application/json"}
    monkeypatch.delenv("CLOUDFLARE_AI_GATEWAY_ID", raising=False)
    assert ai_advisors._apply_cloudflare_gateway(headers) is False
    assert "cf-aig-gateway-id" not in headers

    monkeypatch.setenv("CLOUDFLARE_AI_GATEWAY_ID", "INVALID gateway")
    try:
        ai_advisors._apply_cloudflare_gateway(headers)
    except ValueError as exc:
        assert str(exc) == "invalid_cloudflare_ai_gateway_id"
    else:
        raise AssertionError("invalid gateway IDs must fail closed")


def test_cloudflare_direct_review_uses_workers_ai_run_without_gateway(monkeypatch):
    _FakeAsyncClient.requests = []
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-account")
    monkeypatch.setenv("CLOUDFLARE_AI_MODEL", "@cf/zai-org/glm-4.7-flash")
    monkeypatch.delenv("CLOUDFLARE_AI_GATEWAY_ID", raising=False)
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", _FakeAsyncClient)

    result = asyncio.run(ai_advisors.review_with_provider(
        "cloudflare",
        {"account_mode": "system", "summary": "sanitized synthetic snapshot"},
    ))

    request = _FakeAsyncClient.requests[-1]
    assert result["status"] == "ok"
    assert result["review"]["summary"] == "synthetic test"
    assert request["endpoint"].endswith("/ai/run/@cf/zai-org/glm-4.7-flash")
    assert "cf-aig-gateway-id" not in request["headers"]
    assert "model" not in request["body"]


def test_cloudflare_direct_chat_uses_workers_ai_run_without_gateway(monkeypatch):
    _FakeAsyncClient.requests = []
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-account")
    monkeypatch.setenv("CLOUDFLARE_AI_MODEL", "@cf/zai-org/glm-4.7-flash")
    monkeypatch.delenv("CLOUDFLARE_AI_GATEWAY_ID", raising=False)
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", _FakeAsyncClient)

    result = asyncio.run(ai_advisors.chat_with_provider(
        "cloudflare", [{"role": "user", "content": "synthetic test"}]
    ))

    request = _FakeAsyncClient.requests[-1]
    assert result["status"] == "ok"
    assert result["reply"] == "synthetic assistant reply"
    assert request["endpoint"].endswith("/ai/run/@cf/zai-org/glm-4.7-flash")
    assert "cf-aig-gateway-id" not in request["headers"]
    assert "model" not in request["body"]
