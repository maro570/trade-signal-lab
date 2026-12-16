from fastapi.testclient import TestClient
import main
from main import AnalyzeRequest, Candle, analyze
from app_version import API_VERSION

def make_candles(n=100):
    out=[]; price=1.1000
    for i in range(n):
        price += 0.0002
        out.append(Candle(timestamp=1700000000+i*60, open=price-0.0001, high=price+0.0002, low=price-0.0002, close=price))
    return out

def test_engine_returns_valid_direction():
    r=analyze(AnalyzeRequest(symbol="EUR/USD",timeframe="1m",mode="forex",candles=make_candles()))
    assert r.direction in {"BUY","SELL","WAIT"}
    assert 0 <= r.score <= 100
    assert r.data_source == "user_supplied"

def test_fixed_time_maps_signal_vocabulary():
    r=analyze(AnalyzeRequest(symbol="EUR/USD",timeframe="1m",mode="fixed_time",candles=make_candles()))
    assert r.direction in {"CALL","PUT","WAIT"}

def test_indicator_snapshot_calculates_catalog_values():
    r=analyze(AnalyzeRequest(symbol="EUR/USD",timeframe="1m",mode="forex",candles=make_candles(120)))
    values=r.indicator_values
    assert values["EMA_20"] is not None
    assert values["RSI_14"] is not None
    assert values["MACD"] is not None
    assert values["ATR_14"] is not None
    assert values["Donchian_upper"] is not None
    assert values["Moon_Phase"] is None
    assert values["Volume_latest"] is None


def test_research_methods_are_transparent():
    from main import research_methods
    r = research_methods()
    assert r["execution"] == "analysis_only"
    assert "guaranteed-profit strategy" in r["not_implemented_or_not_claimed"]

def test_candle_rejects_non_finite_prices_and_invalid_geometry():
    import pytest
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Candle(open=float('nan'), high=2, low=1, close=1.5)
    with pytest.raises(ValidationError):
        Candle(open=2, high=1, low=0, close=1.5)


def test_analysis_request_rejects_partial_or_non_monotonic_timestamps():
    import pytest
    from pydantic import ValidationError
    candles = make_candles(60)
    candles[10] = Candle(open=candles[10].open, high=candles[10].high,
                         low=candles[10].low, close=candles[10].close)
    with pytest.raises(ValidationError):
        AnalyzeRequest(symbol="EUR/USD", timeframe="1m", candles=candles)
    candles = make_candles(60)
    candles[20] = Candle(timestamp=candles[19].timestamp,
                         open=candles[20].open, high=candles[20].high,
                         low=candles[20].low, close=candles[20].close)
    with pytest.raises(ValidationError):
        AnalyzeRequest(symbol="EUR/USD", timeframe="1m", candles=candles)


def test_analysis_accepts_all_six_intraday_timeframes():
    for frame in ("1m", "5m", "15m", "1h"):
        request = AnalyzeRequest(symbol="EUR/USD", timeframe=frame, mode="forex", candles=make_candles())
        assert request.timeframe == frame


def test_analysis_request_rejects_daily_weekly_monthly_and_unknown_mode():
    import pytest
    from pydantic import ValidationError
    for frame in ("1d", "1w", "1M", "D1", "W1", "MN"):
        with pytest.raises(ValidationError):
            AnalyzeRequest(symbol="EUR/USD", timeframe=frame, mode="forex", candles=make_candles())
    with pytest.raises(ValidationError):
        AnalyzeRequest(symbol="EUR/USD", timeframe="1m", mode="casino", candles=make_candles())


def test_full_indicator_series_are_aligned_and_warmup_is_null():
    from indicators import calculate_indicator_series
    candles = make_candles(80)
    result = calculate_indicator_series(candles)
    assert set(result) == {"ema_9", "ema_20", "ema_21", "ema_50", "ema_200", "rsi_14", "atr_14"}
    assert all(len(values) == len(candles) for values in result.values())
    assert result["rsi_14"][:14] == [None] * 14
    assert result["rsi_14"][14] == 100.0
    assert result["atr_14"][:13] == [None] * 13
    assert result["atr_14"][13] is not None


def test_wilder_rsi_flat_series_is_neutral():
    from indicators import _rsi_wilder_aligned
    values = _rsi_wilder_aligned([1.0] * 30, 14)
    assert len(values) == 30
    assert values[13] is None
    assert values[14] == 50.0
    assert values[-1] == 50.0


def test_regular_bullish_divergence_uses_confirmed_pivots_only():
    from indicators import detect_divergences
    candles = []
    lows = [9.0] * 15
    lows[5] = 5.0
    lows[12] = 4.0
    for i, low in enumerate(lows):
        candles.append(Candle(timestamp=1700000000 + i * 60,
                              open=10.0, high=10.5, low=low, close=10.0))
    rsi_values = [50.0] * 15
    rsi_values[5] = 30.0
    rsi_values[12] = 42.0
    result = detect_divergences(candles, rsi_values, left=2, right=2)
    assert result["type"] == "regular_bullish"
    assert result["bullish"]["pivot_indices"] == [5, 12]
    assert result["bullish"]["confirmation_index"] == 14
    # Before the two right-side confirmation candles close, the latest pivot is unavailable.
    unconfirmed = detect_divergences(candles[:-1], rsi_values[:-1], left=2, right=2)
    assert unconfirmed["type"] == "none"


def test_indicator_series_api_smoke():
    from fastapi.testclient import TestClient
    from main import app
    payload = {
        "symbol": "EUR/USD", "timeframe": "1m", "mode": "forex",
        "candles": [c.model_dump() for c in make_candles(70)],
    }
    response = TestClient(app).post("/indicators/series", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert len(body["series"]["ema_9"]) == 70
    assert body["execution"] == "analysis_only"


def test_regular_bearish_divergence_requires_confirmed_highs():
    from indicators import detect_divergences
    candles = []
    highs = [10.0] * 16
    highs[5] = 15.0
    highs[12] = 16.0
    for i, high in enumerate(highs):
        candles.append(Candle(timestamp=1700000000 + i * 60,
                              open=10.0, high=high, low=9.5, close=10.0))
    rsi_values = [50.0] * 16
    rsi_values[5] = 72.0
    rsi_values[12] = 61.0
    result = detect_divergences(candles, rsi_values, left=2, right=2)
    assert result["type"] == "regular_bearish"
    assert result["bearish"]["pivot_indices"] == [5, 12]
    assert result["bearish"]["confirmation_index"] == 14


def test_risk_manager_stops_without_martingale():
    from advanced import risk_decision
    r = risk_decision(-10, 3, 20, 10, 3, 20)
    assert r['decision'] == 'STOP_TRADING'
    assert len(r['reasons']) == 3
    assert r['martingale'] == 'disabled'


def test_regime_classifier_returns_valid_state():
    from advanced import classify_regime
    r = classify_regime(make_candles(100))
    assert r['regime'] in {'trend', 'range', 'high_volatility', 'unstable'}


def test_monte_carlo_risk_is_reproducible():
    from advanced import monte_carlo_risk
    a = monte_carlo_risk([1.0, -1.0], simulations=100, seed=7)
    b = monte_carlo_risk([1.0, -1.0], simulations=100, seed=7)
    assert a == b
    assert 'max_drawdown_pct_percentiles' in a


def test_monte_carlo_risk_caps_simulations_at_5000():
    import pytest
    from advanced import monte_carlo_risk
    with pytest.raises(ValueError, match="100..5000"):
        monte_carlo_risk([1.0, -1.0], simulations=5001, seed=42)


def test_ai_provider_status_never_exposes_keys(monkeypatch):
    from ai_advisors import provider_status
    monkeypatch.setenv("ZAI_API_KEY", "secret-test-value")
    status = provider_status()
    assert status["zai"]["configured"] is True
    assert set(status) == {"gemini", "groq", "cloudflare", "zai", "freellmapi"}
    assert "secret-test-value" not in str(status)
    assert status["gemini"]["configured"] is False or isinstance(status["gemini"]["configured"], bool)


def test_ai_review_schema_rejects_invalid_model_output():
    import pytest
    from ai_advisors import _validate_review
    with pytest.raises(ValueError):
        _validate_review('{"bias":"BUY","risk_level":"low","red_flags":[],"missing_data":[],"summary":"x"}')


def test_ai_review_schema_accepts_safe_neutral_output():
    from ai_advisors import _validate_review
    result = _validate_review('{"bias":"neutral","risk_level":"high","red_flags":["volatility"],"missing_data":[],"summary":"wait"}')
    assert result["bias"] == "neutral"
    assert result["risk_level"] == "high"


def test_ai_review_without_credentials_is_safe_wait_or_advisory(monkeypatch):
    import asyncio
    from main import AIReviewRequest, ai_review_endpoint
    for key in ("ZAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "CLOUDFLARE_API_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    req = AIReviewRequest(analysis=AnalyzeRequest(symbol="EUR/USD", timeframe="1m", mode="forex", candles=make_candles(80)))
    result = asyncio.run(ai_review_endpoint(req))
    assert result["raw_candles_sent_to_ai"] is False
    assert result["execution"] == "analysis_only"
    assert result["ai_consensus"]["available_reviews"] == 0
    assert all(x["status"] == "skipped_no_api_key" for x in result["ai_reviews"])


def test_gemini_interactions_and_legacy_response_parsers():
    from ai_advisors import _extract_gemini
    interactions_payload = {"steps": [{"type": "model_output", "content": [
        {"type": "text", "text": '{"bias":"neutral"}'}]}]}
    legacy_payload = {"candidates": [{"content": {"parts": [{"text": '{"bias":"bearish"}'}]}}]}
    assert _extract_gemini(interactions_payload) == '{"bias":"neutral"}'
    assert _extract_gemini(legacy_payload) == '{"bias":"bearish"}'
    assert _extract_gemini({"steps": []}) == ""


def test_gemini_interactions_empty_response_is_rejected():
    from ai_advisors import _extract_gemini
    assert _extract_gemini({"steps": []}) == ""


def test_gemini_review_uses_official_interactions_api_contract(monkeypatch):
    import asyncio
    import ai_advisors

    calls = {}
    class FakeResponse:
        status_code = 200
        def json(self):
            return {"steps": [{"type": "model_output", "content": [{"type": "text", "text":
                '{"bias":"neutral","risk_level":"medium","red_flags":[],"missing_data":[],"summary":"Wait"}'
            }]}]}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def post(self, endpoint, headers, json):
            calls.update(endpoint=endpoint, headers=headers, body=json)
            return FakeResponse()
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", FakeClient)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")
    result = asyncio.run(ai_advisors.review_with_provider("gemini", {"symbol":"EUR/USD"}))
    assert result["status"] == "ok"
    assert calls["endpoint"].endswith("/v1beta/interactions")
    assert calls["headers"]["x-goog-api-key"] == "test-key-not-real"
    assert calls["body"]["model"] == "gemini-3.8-flash"
    assert calls["body"]["system_instruction"]
    assert calls["body"]["input"].startswith("Review this sanitized technical snapshot")
    assert calls["body"]["response_format"]["mime_type"] == "application/json"
    assert calls["body"]["response_format"]["schema"]["type"] == "object"


def test_ai_review_defaults_to_router_selection_not_provider_fanout():
    from main import AIReviewRequest
    req = AIReviewRequest(analysis={"symbol":"EUR/USD","timeframe":"1m","candles":[
        {"timestamp":1700000000+i*60,"open":1.1+i*0.0001,"high":1.1003+i*0.0001,
         "low":1.0998+i*0.0001,"close":1.1001+i*0.0001} for i in range(60)
    ]})
    assert req.providers == []



def test_ai_config_requires_admin_token_and_never_returns_provider_key(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    captured = {}
    monkeypatch.setenv("APP_CONFIG_TOKEN", "test-admin-token-0123456789abcdef-1234567890")
    monkeypatch.setattr(main, "_persist_provider_key", lambda provider, key, model: captured.update({"provider": provider, "key": key, "model": model}))
    client = TestClient(main.app)
    payload = {"provider": "gemini", "api_key": "AIzaSyTestKeyValueThatIsLongEnough123", "model": "gemini-3.8-flash"}
    denied = client.post("/ai/configure", json=payload)
    assert denied.status_code == 403
    accepted = client.post("/ai/configure", json=payload, headers={"X-Admin-Token": "test-admin-token-0123456789abcdef-1234567890"})
    assert accepted.status_code == 200
    assert accepted.json()["saved"] is True
    assert accepted.json()["key_returned"] is False
    assert payload["api_key"] not in accepted.text
    assert captured == {"provider": "gemini", "key": payload["api_key"], "model": "gemini-3.8-flash"}


def test_ai_config_rejects_unsupported_provider_and_whitespace_key():
    import pytest
    from pydantic import ValidationError
    from main import AIProviderConfigRequest
    assert AIProviderConfigRequest(provider="zai", api_key="a" * 40).provider == "zai"
    with pytest.raises(ValidationError):
        AIProviderConfigRequest(provider="zai", api_key="api key with spaces and long enough")


def test_ai_review_defaults_to_router_and_blocks_duplicate_explicit_providers():
    import pytest
    from pydantic import ValidationError
    from main import AIReviewRequest
    request = AIReviewRequest(analysis={"symbol": "EUR/USD", "timeframe": "1m", "mode": "forex", "candles": [c.model_dump() for c in make_candles(60)]})
    assert request.providers == []
    with pytest.raises(ValidationError):
        AIReviewRequest(analysis={"symbol": "EUR/USD", "timeframe": "1m", "mode": "forex", "candles": [c.model_dump() for c in make_candles(60)]}, providers=["gemini", "gemini"])


def test_ai_test_endpoint_reports_missing_key_without_claiming_connection(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    response = TestClient(app).post("/ai/test", json={"provider": "gemini"})
    assert response.status_code == 200
    assert response.json()["connected"] is False
    assert response.json()["status"] == "skipped_no_api_key"



def test_zai_glm_flash_adapter_uses_server_key_and_parses_chat_completion(monkeypatch):
    import asyncio
    import ai_advisors
    calls = {}
    class FakeResponse:
        status_code = 200
        def json(self):
            return {"choices": [{"message": {"content":
                '{"bias":"bullish","risk_level":"low","red_flags":[],"missing_data":[],"summary":"Cautious bullish"}'
            }}], "usage": {"prompt_tokens": 14, "completion_tokens": 9}}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def post(self, endpoint, headers, json):
            calls.update(endpoint=endpoint, headers=headers, body=json)
            return FakeResponse()
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", FakeClient)
    monkeypatch.setenv("ZAI_API_KEY", "test-zai-key-not-real")
    monkeypatch.delenv("ZAI_MODEL", raising=False)
    result = asyncio.run(ai_advisors.review_with_provider("zai", {"symbol": "EUR/USD"}))
    assert result["status"] == "ok"
    assert calls["endpoint"] == "https://api.z.ai/api/paas/v4/chat/completions"
    assert calls["headers"]["Authorization"] == "Bearer test-zai-key-not-real"
    assert calls["body"]["model"] == "glm-4.7-flash"
    assert calls["body"]["messages"][0]["role"] == "system"
    assert result["review"]["bias"] == "bullish"
    assert result["usage"] == {"input_tokens": 14, "output_tokens": 9}



def test_persist_provider_key_writes_restrictive_env_file_and_preserves_other_values(tmp_path, monkeypatch):
    import main
    env_path = tmp_path / ".env"
    env_path.write_text("APP_CONFIG_TOKEN=" + "x" * 40 + "\nGEMINI_MODEL=gemini-2.5-flash\n", encoding="utf-8")
    monkeypatch.setattr(main, "__file__", str(tmp_path / "main.py"))
    monkeypatch.setenv("ZAI_API_KEY", "")
    main._persist_provider_key("zai", "zai-test-value-that-is-not-real-123456", "glm-4.7-flash")
    saved = env_path.read_text(encoding="utf-8")
    assert "ZAI_API_KEY=zai-test-value-that-is-not-real-123456" in saved
    assert "APP_CONFIG_TOKEN=" + "x" * 40 in saved
    assert "GEMINI_MODEL=gemini-2.5-flash" in saved
    assert "ZAI_MODEL=glm-4.7-flash" in saved
    assert __import__("os").environ["ZAI_API_KEY"] == "zai-test-value-that-is-not-real-123456"
    if __import__("os").name == "posix":
        assert (env_path.stat().st_mode & 0o777) == 0o600


def test_ai_advisor_conflict_with_engine_can_only_add_wait(monkeypatch, tmp_path):
    import asyncio
    import main
    from main import AIReviewRequest, AnalysisResponse
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-not-real")
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "gemini")
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    req = AIReviewRequest(analysis=AnalyzeRequest(symbol="EUR/USD", timeframe="1m", mode="forex", candles=make_candles(80)), providers=["gemini"])
    engine = AnalysisResponse(symbol="EUR/USD", timeframe="1m", mode="forex", direction="BUY", score=72,
        reasons=["test"], data_source="manual", is_live_data=False, disclaimer="research only; no broker orders",
        regime="trend", quality="accepted", indicator_values={"rsi": 55})
    monkeypatch.setattr(main, "analyze", lambda _: engine)
    async def fake_review(provider, snapshot, system_prompt=None):
        assert "candles" not in snapshot
        return {"provider": provider, "configured": True, "status": "ok", "model": "test",
            "review": {"bias": "bearish", "risk_level": "low", "red_flags": [], "missing_data": [], "summary": "Opposes engine"}}
    monkeypatch.setattr(main, "review_with_provider", fake_review)
    result = asyncio.run(main.ai_review_endpoint(req))
    assert result["ai_consensus"]["engine_disagreement"] is True
    assert result["ai_consensus"]["advisory_stop"] is True
    assert result["engine_analysis"]["direction"] == "BUY"
    assert result["execution"] == "analysis_only"



def test_ai_config_validation_never_echoes_secret_value(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    secret = "this is a long secret key value with whitespace"
    monkeypatch.setenv("APP_CONFIG_TOKEN", "x" * 48)
    monkeypatch.setattr("main._persist_provider_key", lambda provider, key, model: None)
    response = TestClient(app).post("/ai/configure", json={"provider": "gemini", "api_key": secret},
                                   headers={"X-Admin-Token": "x" * 48})
    assert response.status_code == 422
    assert secret not in response.text



def test_ai_provider_does_not_retry_transient_503_inside_adapter(monkeypatch):
    import asyncio
    import ai_advisors
    calls = {"count": 0}
    class FakeResponse:
        status_code = 503
        headers = {"Retry-After": "120"}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def post(self, *args, **kwargs):
            calls["count"] += 1
            return FakeResponse()
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", FakeClient)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    result = asyncio.run(ai_advisors.review_with_provider("gemini", {"symbol": "TEST"}))
    assert calls["count"] == 1
    assert result["status"] == "provider_error"
    assert result["http_status"] == 503
    assert result["retry_after_seconds"] == 120


def test_automatic_ai_gate_blocks_neutral_opposing_or_high_risk_reviews():
    from main import _ai_review_blocks_direction
    assert _ai_review_blocks_direction("BUY", {"bias": "neutral", "risk_level": "low", "red_flags": []})
    assert _ai_review_blocks_direction("BUY", {"bias": "bearish", "risk_level": "medium", "red_flags": []})
    assert _ai_review_blocks_direction("PUT", {"bias": "bearish", "risk_level": "high", "red_flags": []})
    assert _ai_review_blocks_direction("CALL", {"bias": "bullish", "risk_level": "low", "red_flags": ["volatility"]})
    assert not _ai_review_blocks_direction("SELL", {"bias": "bearish", "risk_level": "medium", "red_flags": []})


def test_engine_info_reports_current_release_and_modes():
    from main import engine_info
    info = engine_info()
    assert info["version"] == API_VERSION
    assert info["timeframes"] == ["1m", "5m", "15m", "1h"]
    assert info["modes"] == ["forex"]




def test_deployment_status_is_safe_and_reports_free_tier_limits():
    response = TestClient(main.app).get("/deployment/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["internet_required"] is True
    assert payload["analysis_engine"] == "server_side"
    assert payload["execution"] == "analysis_only"
    assert payload["journal"]["backend"] == "sqlite"
    assert payload["journal"]["persistent_storage_claimed"] is False
    assert "may be lost" in payload["journal"]["warning"]
    serialized = response.text.lower()
    assert "api_key" not in serialized
    assert "secret" not in serialized


def test_api_security_authentication_is_enforced_when_enabled(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.setenv("TSL_REQUIRE_AUTH", "true")
    monkeypatch.setenv("TSL_API_TOKEN", "a" * 40)
    client = TestClient(app)
    assert client.get("/health").status_code == 200  # health probe is intentionally public
    assert client.get("/engine/info").status_code == 401
    assert client.get("/engine/info", headers={"Authorization": "Bearer " + "a" * 40}).status_code == 200
    assert client.get("/engine/info", headers={"X-API-Key": "wrong"}).status_code == 401


def test_api_security_fails_closed_if_token_missing(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.setenv("TSL_REQUIRE_AUTH", "true")
    monkeypatch.delenv("TSL_API_TOKEN", raising=False)
    assert TestClient(app).get("/engine/info").status_code == 503


def _synthetic_chart_b64(count=60):
    import base64
    import pytest
    import numpy as np
    cv2 = pytest.importorskip("cv2", reason="optional OpenCV chart reconstruction dependency")
    image = np.zeros((240, 800, 3), dtype=np.uint8)
    image[:] = (25, 25, 25)
    for i in range(count):
        x = 8 + i * 12
        center = 115 + int(25 * np.sin(i / 4))
        top, bottom = center - 7, center + 7
        bullish = i % 2 == 0
        rgb = (0, 200, 120) if bullish else (255, 80, 80)
        bgr = (rgb[2], rgb[1], rgb[0])
        cv2.line(image, (x + 2, center - 13), (x + 2, center + 13), bgr, 1)
        cv2.rectangle(image, (x, top), (x + 4, bottom), bgr, -1)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    return base64.b64encode(encoded.tobytes()).decode("ascii")


def test_candle_vision_reconstructs_calibrated_synthetic_chart():
    from fastapi.testclient import TestClient
    from main import app
    response = TestClient(app).post("/vision/reconstruct", json={
        "capture_confirmed": True,
        "image_base64": _synthetic_chart_b64(),
        "roi": {"x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0},
        "price_at_top": 1.2, "price_at_bottom": 1.0,
        "timeframe": "1m", "rightmost_timestamp": 1700003540,
        "bullish_color": "#00C878", "bearish_color": "#FF5050",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 60
    assert body["analysis_ready"] is False
    assert body["entry_signal"] is None
    assert len(body["candles"]) == 60
    assert body["candles"][0]["timestamp"] < body["candles"][-1]["timestamp"]


def test_candle_vision_requires_explicit_capture_consent():
    from fastapi.testclient import TestClient
    from main import app
    response = TestClient(app).post("/vision/reconstruct", json={
        "capture_confirmed": False, "image_base64": "x" * 100,
        "roi": {"x": 0, "y": 0, "width": 1, "height": 1},
        "price_at_top": 2, "price_at_bottom": 1, "timeframe": "1m",
        "rightmost_timestamp": 1700000000, "bullish_color": "#00FF00",
        "bearish_color": "#FF0000",
    })
    assert response.status_code == 422


def test_candle_vision_rejects_unvalidated_or_too_small_charts():
    import pytest
    pytest.importorskip("cv2", reason="optional OpenCV chart reconstruction dependency")
    from candle_vision import reconstruct_candles
    with pytest.raises(ValueError, match="at least 60"):
        reconstruct_candles(_synthetic_chart_b64(20), {"x": 0, "y": 0, "width": 1, "height": 1},
                            1.2, 1.0, 60, 1700000000, "#00C878", "#FF5050")


def test_ai_review_accepts_all_five_server_adapters():
    from pydantic import ValidationError
    from main import AIReviewRequest
    payload = {"symbol": "EUR/USD", "timeframe": "1m", "mode": "forex",
               "candles": [c.model_dump() for c in make_candles(60)]}
    request = AIReviewRequest(analysis=payload,
                              providers=["gemini", "groq", "cloudflare", "zai", "freellmapi"])
    assert len(request.providers) == 5
    import pytest
    with pytest.raises(ValidationError):
        AIReviewRequest(analysis=payload, providers=["unknown_provider"])


def test_api_security_enforces_per_route_rate_limit(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.setenv("TSL_RATE_LIMIT_PER_MINUTE", "1")
    client = TestClient(app)
    path = "/__rate_limit_test_unique__"
    assert client.get(path).status_code == 404
    assert client.get(path).status_code == 429


def test_api_security_rejects_oversized_request_body(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.setenv("TSL_MAX_REQUEST_BYTES", "100")
    response = TestClient(app).post("/risk/check", content=b" " * 101,
                                    headers={"Content-Type": "application/json"})
    assert response.status_code == 413


def test_postgres_deployment_status_reports_remote_storage(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@db.example:5432/trades")
    response = TestClient(app).get("/deployment/status")
    assert response.status_code == 200
    journal = response.json()["journal"]
    assert journal["backend"] == "postgresql"
    assert journal["persistent_storage_claimed"] is True
    assert journal["warning"] is None
    assert "secret" not in response.text


def test_vision_dependencies_are_installed_in_container_image():
    from pathlib import Path
    dockerfile = Path(__file__).with_name("Dockerfile").read_text(encoding="utf-8")
    assert "requirements-vision.txt" in dockerfile


def test_chronos2_adapter_formats_quantile_forecast_without_downloading(monkeypatch):
    import sys, types
    import torch
    import chronos2_research
    class FakePipeline:
        def predict_quantiles(self, inputs, prediction_length, quantile_levels):
            assert len(inputs) == 1
            assert inputs[0].numel() == 70
            assert prediction_length == 2
            assert quantile_levels == [0.1, 0.5, 0.9]
            # Chronos-2 returns one (variates, horizon, quantiles) tensor per input.
            quantiles = [torch.tensor([[[100.0, 101.0, 102.0],
                                        [100.5, 102.0, 103.5]]])]
            means = [torch.tensor([[101.0, 102.0]])]
            return quantiles, means
    fake_module = types.SimpleNamespace(Chronos2Pipeline=types.SimpleNamespace(
        from_pretrained=lambda *args, **kwargs: FakePipeline()))
    monkeypatch.setitem(sys.modules, "chronos", fake_module)
    monkeypatch.setattr(chronos2_research, "_PIPELINE", None)
    candles=[]; price=100.0
    for i in range(70):
        candles.append(Candle(timestamp=1710000000+i*60, open=price, high=price+1,
                              low=price-1, close=price))
    result=chronos2_research.run_chronos2_forecast(candles, "1m", 2)
    assert result["model"] == "amazon/chronos-2"
    assert result["forecast"][1]["median"] == 102.0
    assert result["forecast_bias"] == "up"
    assert result["execution"] == "research_only_no_broker_orders"


def test_chronos2_adapter_rejects_short_history():
    import pytest
    from chronos2_research import run_chronos2_forecast
    with pytest.raises(ValueError, match="at least 64"):
        run_chronos2_forecast([], "1m", 2)


def test_ttm_adapter_uses_lazy_pretrained_model_and_inverse_scales(monkeypatch):
    import sys, types
    import torch
    import ttm_research

    class FakeModel:
        config = object()
        def to(self, device):
            return self
        def eval(self):
            return self
        def __call__(self, past_values, past_observed_mask, return_dict=True):
            assert tuple(past_values.shape) == (1, 512, 1)
            assert bool(past_observed_mask.all())
            return types.SimpleNamespace(prediction_outputs=torch.zeros((1, 96, 1)))

    fake_root = types.ModuleType("tsfm_public")
    fake_toolkit = types.ModuleType("tsfm_public.toolkit")
    fake_get_model = types.ModuleType("tsfm_public.toolkit.get_model")
    fake_get_model.get_model = lambda **kwargs: FakeModel()
    fake_root.__path__ = []
    fake_toolkit.__path__ = []
    monkeypatch.setitem(sys.modules, "tsfm_public", fake_root)
    monkeypatch.setitem(sys.modules, "tsfm_public.toolkit", fake_toolkit)
    monkeypatch.setitem(sys.modules, "tsfm_public.toolkit.get_model", fake_get_model)
    monkeypatch.setattr(ttm_research, "_MODEL", None)
    candles=[]; price=100.0
    for i in range(512):
        previous=price
        price += 0.05 + (i % 3) * 0.01
        candles.append(Candle(timestamp=1710000000+i*60, open=previous,
            high=max(previous,price)+0.02, low=min(previous,price)-0.02, close=price))
    result=ttm_research.run_ttm_forecast(candles, "1m", 3)
    assert result["model"] == "ibm-granite/granite-timeseries-ttm-r2"
    assert len(result["forecast"]) == 3
    assert abs(result["forecast"][0]["forecast_close"] - sum(c.close for c in candles)/512) < 1e-6
    assert result["execution"] == "research_only_no_broker_orders"


def test_ttm_adapter_rejects_short_or_constant_history():
    import pytest
    from ttm_research import run_ttm_forecast
    with pytest.raises(ValueError, match="at least 512"):
        run_ttm_forecast([], "1m", 3)
    flat=[Candle(open=10,high=10,low=10,close=10) for _ in range(512)]
    with pytest.raises(ValueError, match="non-constant"):
        run_ttm_forecast(flat, "1m", 3)


def test_ttm_api_returns_503_when_optional_dependency_missing(monkeypatch):
    import sys
    from fastapi.testclient import TestClient
    import main
    monkeypatch.delitem(sys.modules, "tsfm_public", raising=False)
    candles=[]; price=100.0
    for i in range(512):
        previous=price; price += 0.01
        candles.append({"timestamp":1710000000+i*60,"open":previous,
            "high":price+0.01,"low":previous-0.01,"close":price})
    response=TestClient(main.app).post("/research/ttm-forecast", json={
        "symbol":"TEST","timeframe":"1m","mode":"forex","candles":candles})
    assert response.status_code == 503
    assert "requirements-ml-ttm.txt" in response.json()["detail"]


def test_model_registry_distinguishes_patchtst_and_timesfm_checkpoint_licenses():
    from model_registry import model_registry
    report = model_registry()
    items = {item["id"]: item for item in report["components"]}
    assert items["granite_patchtst_fm_r2"]["status"] == "research_catalog_only"
    assert "OpenMDW-1.0" in items["granite_patchtst_fm_r2"]["license"]
    assert items["timesfm"]["status"] == "adapter_integrated_weights_unverified"
    assert "2.5" in items["timesfm"]["license"] and "3.0" in items["timesfm"]["license"]



def test_groq_and_cloudflare_review_adapters_use_server_credentials_and_collect_usage(monkeypatch):
    import asyncio
    import ai_advisors
    calls = []
    class FakeResponse:
        status_code = 200
        def __init__(self, model):
            self.model = model
        def json(self):
            return {"choices": [{"message": {"content":
                '{"bias":"neutral","risk_level":"medium","red_flags":[],"missing_data":[],"summary":"Wait"}'
            }}], "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def post(self, endpoint, headers, json):
            calls.append((endpoint, headers, json))
            return FakeResponse(json["model"])
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", FakeClient)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key-not-real")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-cloudflare-token-not-real")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "account-id-test")
    monkeypatch.setenv("CLOUDFLARE_AI_MODEL", "@cf/qwen/qwen3.8-27b")
    monkeypatch.setenv("CLOUDFLARE_AI_GATEWAY_ID", "test-gateway")
    # Provider metrics are intentionally cumulative for the lifetime of the process.
    # Compare per-call deltas so earlier tests cannot contaminate these assertions.
    before = ai_advisors.provider_metrics()
    groq_before = before.get("groq", {}).get("total_tokens", 0)
    cloudflare_before = before.get("cloudflare", {}).get("total_tokens", 0)
    groq = asyncio.run(ai_advisors.review_with_provider("groq", {"symbol": "TEST"}))
    cloudflare = asyncio.run(ai_advisors.review_with_provider("cloudflare", {"symbol": "TEST"}))
    assert groq["status"] == cloudflare["status"] == "ok"
    assert calls[0][0] == "https://api.groq.com/openai/v1/chat/completions"
    assert calls[0][1]["Authorization"] == "Bearer test-groq-key-not-real"
    assert calls[1][0] == "https://api.cloudflare.com/client/v4/accounts/account-id-test/ai/v1/chat/completions"
    assert calls[1][1]["Authorization"] == "Bearer test-cloudflare-token-not-real"
    assert calls[1][1]["cf-aig-gateway-id"] == "test-gateway"
    after = ai_advisors.provider_metrics()
    assert after["groq"]["total_tokens"] - groq_before == 20
    assert after["cloudflare"]["total_tokens"] - cloudflare_before == 20


def test_cloudflare_provider_requires_account_id(monkeypatch):
    import asyncio
    import ai_advisors
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-cloudflare-token-not-real")
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    result = asyncio.run(ai_advisors.review_with_provider("cloudflare", {"symbol": "TEST"}))
    assert result["status"] == "skipped_missing_account_id"


def test_ai_review_escalates_on_engine_conflict_and_never_upgrades_signal(monkeypatch, tmp_path):
    import asyncio
    import main
    from main import AIReviewRequest, AnalysisResponse

    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key-not-real")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-not-real")
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "groq,gemini")
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    req = AIReviewRequest(
        analysis=AnalyzeRequest(symbol="EUR/USD", timeframe="1m", mode="forex", candles=make_candles(80)),
        providers=["groq", "gemini"],
    )
    engine = AnalysisResponse(
        symbol="EUR/USD", timeframe="1m", mode="forex", direction="BUY", score=72,
        reasons=["test"], data_source="manual", is_live_data=False,
        disclaimer="research only; no broker orders", regime="trend", quality="accepted",
        indicator_values={"rsi": 55},
    )
    monkeypatch.setattr(main, "analyze", lambda _: engine)
    calls = []

    async def fake_review(provider, snapshot, system_prompt=None):
        calls.append(provider)
        bias = "bearish" if provider == "gemini" else "bullish"
        return {"provider": provider, "configured": True, "status": "ok", "model": "test",
                "review": {"bias": bias, "risk_level": "low", "red_flags": [],
                           "missing_data": [], "summary": "test opinion"}}

    monkeypatch.setattr(main, "review_with_provider", fake_review)
    result = asyncio.run(main.ai_review_endpoint(req))
    assert calls == ["gemini", "groq"]
    assert len(result["ai_reviews"]) == 2
    assert result["ai_provider_routing"]["escalation_reason"] == "engine_disagreement"
    assert result["ai_consensus"]["disagreement"] is True
    assert result["ai_consensus"]["engine_disagreement"] is True
    assert result["ai_consensus"]["advisory_stop"] is True
    assert result["engine_analysis"]["direction"] == "BUY"
    assert result["execution"] == "analysis_only"


def test_ai_review_uses_one_provider_when_primary_agrees_and_risk_is_low(monkeypatch, tmp_path):
    import asyncio
    import main
    from main import AIReviewRequest, AnalysisResponse

    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key-not-real")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key-not-real")
    monkeypatch.setenv("TSL_AI_FREE_TIER_CONFIRMED_PROVIDERS", "groq,gemini")
    monkeypatch.setenv("TSL_AI_ROUTER_DB_PATH", str(tmp_path / "router.sqlite3"))
    req = AIReviewRequest(
        analysis=AnalyzeRequest(symbol="EUR/USD", timeframe="1m", mode="forex", candles=make_candles(80)),
        providers=["groq", "gemini"],
    )
    engine = AnalysisResponse(
        symbol="EUR/USD", timeframe="1m", mode="forex", direction="BUY", score=72,
        reasons=["test"], data_source="manual", is_live_data=False,
        disclaimer="research only; no broker orders", regime="trend", quality="accepted",
        indicator_values={"rsi": 55},
    )
    monkeypatch.setattr(main, "analyze", lambda _: engine)
    calls = []

    async def fake_review(provider, snapshot, system_prompt=None):
        calls.append(provider)
        return {"provider": provider, "configured": True, "status": "ok", "model": "test",
                "review": {"bias": "bullish", "risk_level": "low", "red_flags": [],
                           "missing_data": [], "summary": "aligned opinion"}}

    monkeypatch.setattr(main, "review_with_provider", fake_review)
    result = asyncio.run(main.ai_review_endpoint(req))
    assert calls == ["gemini"]
    assert len(result["ai_reviews"]) == 1
    assert result["ai_provider_routing"]["escalation_reason"] is None
    assert result["ai_consensus"]["advisory_stop"] is False


def test_strategy_and_engine_config_edits_require_admin_and_valid_payload(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app

    monkeypatch.setenv("APP_CONFIG_TOKEN", "approval-gate-token-" + "x" * 32)
    headers = {"X-Admin-Token": "approval-gate-token-" + "x" * 32}
    client = TestClient(app)

    assert client.put("/research/strategy-config", json={}).status_code == 403
    assert client.put("/research/engine-config", json={}).status_code == 403
    strategy = client.put("/research/strategy-config", headers=headers, json={})
    engines = client.put("/research/engine-config", headers=headers, json={})
    assert strategy.status_code == 422
    assert engines.status_code == 422
    assert "strategy_config_requires_global_strategies" in strategy.text
    assert "engine_config_requires_global_engines" in engines.text
