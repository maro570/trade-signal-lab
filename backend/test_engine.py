from fastapi.testclient import TestClient
import main
from main import AnalyzeRequest, Candle, analyze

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


def test_fixed_time_breakeven_math():
    from research import breakeven_fixed_time
    r = breakeven_fixed_time(0.80)
    assert abs(r["break_even_win_rate_pct"] - 55.5556) < 0.001


def test_fixed_time_fees_raise_breakeven():
    from research import breakeven_fixed_time
    no_fee = breakeven_fixed_time(0.80, 0.0)["break_even_win_rate_pct"]
    with_fee = breakeven_fixed_time(0.80, 0.02)["break_even_win_rate_pct"]
    assert with_fee > no_fee


def test_research_methods_are_transparent():
    from main import research_methods
    r = research_methods()
    assert r["execution"] == "paper_only"
    assert "guaranteed-profit strategy" in r["not_implemented_or_not_claimed"]

def test_backtest_is_chronological_and_reports_holdout():
    import math
    from research import run_backtest
    candles = []
    price = 1.1
    for i in range(125):
        previous = price
        price = 1.1 + i * 0.00003 + math.sin(i / 4) * 0.0005
        candles.append(Candle(timestamp=1700000000 + i * 60, open=previous,
                              high=max(previous, price) + 0.00012,
                              low=min(previous, price) - 0.00012,
                              close=price, volume=100 + i))
    report = run_backtest(candles, "fixed_time", 0.80, 1.0, 0.0)
    assert report["execution"] == "paper_only"
    assert report["holdout_period"]["start_index"] > report["in_sample_period"]["start_index"]
    assert report["out_of_sample_holdout"]["signals_taken"] >= 0
    assert report["all_periods"]["wins"] + report["all_periods"]["losses"] + report["all_periods"]["ties"] == report["all_periods"]["signals_taken"]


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


def test_analysis_request_rejects_unknown_mode_and_timeframe():
    import pytest
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        AnalyzeRequest(symbol="EUR/USD", timeframe="30m", mode="forex", candles=make_candles())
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
    assert body["execution"] == "paper_only"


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


def test_backtest_includes_walk_forward_and_monte_carlo_holdout():
    import math
    from research import run_backtest
    candles = []
    price = 1.1
    for i in range(180):
        previous = price
        price = 1.1 + i * 0.000015 + math.sin(i / 3.7) * 0.0007
        candles.append(Candle(timestamp=1700000000 + i * 60, open=previous,
                              high=max(previous, price) + 0.00015,
                              low=min(previous, price) - 0.00015,
                              close=price, volume=100 + (i % 17)))
    report = run_backtest(candles, "fixed_time", 0.80, 1.0, 0.0, 150)
    assert report["walk_forward"]["fold_count"] == 3
    assert all(f["end_index_exclusive"] > f["start_index"] for f in report["walk_forward"]["folds"])
    mc = report["monte_carlo_holdout"]
    assert mc["simulations"] == 150
    if mc["available"]:
        assert 0 <= mc["probability_of_net_loss_pct"] <= 100
        assert mc["ending_net_pnl_percentiles"]["p05"] <= mc["ending_net_pnl_percentiles"]["p95"]


def test_monte_carlo_is_reproducible_and_rejects_bad_simulation_count():
    import pytest
    from fastapi import HTTPException
    from research import monte_carlo_trade_bootstrap
    log = [
        {"outcome": "win", "net_pnl": 0.8},
        {"outcome": "loss", "net_pnl": -1.0},
        {"outcome": "win", "net_pnl": 0.8},
    ]
    a = monte_carlo_trade_bootstrap(log, 200, 123)
    b = monte_carlo_trade_bootstrap(log, 200, 123)
    assert a == b
    with pytest.raises(HTTPException):
        monte_carlo_trade_bootstrap(log, 20, 123)


def test_backtest_api_accepts_monte_carlo_setting():
    from fastapi.testclient import TestClient
    from main import app
    candles = [c.model_dump() for c in make_candles(110)]
    response = TestClient(app).post("/research/backtest", json={
        "symbol": "EUR/USD", "timeframe": "1m", "mode": "fixed_time",
        "candles": candles, "payout_rate": 0.8, "stake": 1.0,
        "fee_rate": 0.0, "monte_carlo_simulations": 100,
    })
    assert response.status_code == 200
    body = response.json()
    assert body["execution"] == "paper_only"
    assert "walk_forward" in body
    assert body["monte_carlo_holdout"]["simulations"] == 100


def test_ocr_observation_requires_consent_and_never_claims_analysis_ready():
    from fastapi.testclient import TestClient
    from main import app
    client = TestClient(app)
    denied = client.post("/screen/ocr-observation", json={"capture_confirmed": False, "ocr_text": "EUR/USD 1m 1.08452"})
    assert denied.status_code == 403
    accepted = client.post("/screen/ocr-observation", json={"capture_confirmed": True, "ocr_text": "EUR/USD 1m 1.08452\nGBP/USD 5m 1.27100", "captured_at": 1700000000})
    assert accepted.status_code == 200
    body = accepted.json()
    assert body["analysis_ready"] is False
    assert body["execution"] == "paper_only"
    assert body["numeric_token_count"] >= 2
    assert "ocr_text" not in body


def test_payout_expectancy_and_break_even():
    from advanced import payout_economics
    r = payout_economics(.80, .60, 0, 1)
    assert abs(r['break_even_win_rate_pct'] - 55.5556) < .001
    assert r['edge_positive'] is True
    assert payout_economics(.80, .50)['edge_positive'] is False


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


def test_journal_roundtrip_and_otc_separation(tmp_path, monkeypatch):
    import advanced
    monkeypatch.setattr(advanced, 'DB_PATH', tmp_path / 'journal.sqlite3')
    saved = advanced.add_trade({'symbol':'EUR/USD','timeframe':'1m','mode':'fixed_time','direction':'CALL','otc':True,'outcome':'win','pnl':.8,'strategy':'EMA'})
    assert saved['status'] == 'saved'
    rows = advanced.list_trades(10, otc=True)
    assert len(rows) == 1 and rows[0]['otc'] is True
    assert advanced.journal_stats(rows)[0]['win_rate_pct'] == 100


def test_monte_carlo_risk_is_reproducible():
    from advanced import monte_carlo_risk
    a = monte_carlo_risk([1.0, -1.0], simulations=100, seed=7)
    b = monte_carlo_risk([1.0, -1.0], simulations=100, seed=7)
    assert a == b
    assert 'max_drawdown_pct_percentiles' in a


def test_journal_outcome_update_and_pdf_export(tmp_path, monkeypatch):
    import advanced
    monkeypatch.setattr(advanced, 'DB_PATH', tmp_path / 'journal.sqlite3')
    trade = advanced.add_trade({'symbol':'GBP/USD','timeframe':'5m','mode':'forex','direction':'BUY'})
    updated = advanced.update_trade_outcome(trade['id'], 'loss', -2.5)
    assert updated['status'] == 'updated'
    rows = advanced.list_trades(10)
    assert rows[0]['outcome'] == 'loss' and rows[0]['pnl'] == -2.5
    assert advanced.journal_pdf(rows).startswith(b'%PDF')


def test_ai_provider_status_never_exposes_keys(monkeypatch):
    from ai_advisors import provider_status
    monkeypatch.setenv("OPENAI_API_KEY", "secret-test-value")
    status = provider_status()
    assert status["openai"]["configured"] is True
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
    for key in ("OPENAI_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "AI_COMPAT_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    req = AIReviewRequest(analysis=AnalyzeRequest(symbol="EUR/USD", timeframe="1m", mode="forex", candles=make_candles(80)))
    result = asyncio.run(ai_review_endpoint(req))
    assert result["raw_candles_sent_to_ai"] is False
    assert result["execution"] == "paper_only"
    assert result["ai_consensus"]["available_reviews"] == 0
    assert all(x["status"] == "skipped_no_api_key" for x in result["ai_reviews"])


def test_ml_ensemble_uses_chronological_holdout_and_no_trade_execution():
    import math
    from ml_research import run_ml_research
    candles=[]; price=1.1
    for i in range(380):
        prev=price
        price *= 1 + 0.00003 + math.sin(i/7)*0.00015
        candles.append(Candle(timestamp=1700000000+i*60,open=prev,high=max(prev,price)+0.0001,
                              low=min(prev,price)-0.0001,close=price))
    result=run_ml_research(candles)
    assert result["split"] == "strict_chronological_no_shuffle"
    assert result["holdout_samples"] > 0
    assert len(result["models"]) == 5
    assert result["baseline_models_included"] == 2
    assert result["comparison_note"].startswith("The ensemble contains only")
    assert {x["model_kind"] for x in result["models"]} == {"learned", "naive_baseline"}
    assert "not a probability of profit" in result["warning"]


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


def test_ai_review_defaults_to_both_advisors():
    from main import AIReviewRequest
    req = AIReviewRequest(analysis={"symbol":"EUR/USD","timeframe":"1m","candles":[
        {"timestamp":1700000000+i*60,"open":1.1+i*0.0001,"high":1.1003+i*0.0001,
         "low":1.0998+i*0.0001,"close":1.1001+i*0.0001} for i in range(60)
    ]})
    assert req.providers == ["gemini", "openai"]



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
    assert AIProviderConfigRequest(provider="anthropic", api_key="a" * 40).provider == "anthropic"
    with pytest.raises(ValidationError):
        AIProviderConfigRequest(provider="openai", api_key="api key with spaces and long enough")


def test_ai_review_defaults_to_both_advisors_and_blocks_duplicates():
    import pytest
    from pydantic import ValidationError
    from main import AIReviewRequest
    request = AIReviewRequest(analysis={"symbol": "EUR/USD", "timeframe": "1m", "mode": "forex", "candles": [c.model_dump() for c in make_candles(60)]})
    assert request.providers == ["gemini", "openai"]
    with pytest.raises(ValidationError):
        AIReviewRequest(analysis={"symbol": "EUR/USD", "timeframe": "1m", "mode": "forex", "candles": [c.model_dump() for c in make_candles(60)]}, providers=["gemini", "gemini"])


def test_ai_test_endpoint_reports_missing_key_without_claiming_connection(monkeypatch):
    from fastapi.testclient import TestClient
    from main import app
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    response = TestClient(app).post("/ai/test", json={"provider": "gemini"})
    assert response.status_code == 200
    assert response.json()["connected"] is False
    assert response.json()["status"] == "skipped_no_api_key"



def test_openai_responses_adapter_uses_server_side_bearer_and_parses_text(monkeypatch):
    import asyncio
    import ai_advisors
    calls = {}
    class FakeResponse:
        status_code = 200
        def json(self):
            return {"output": [{"content": [{"type": "output_text", "text":
                '{"bias":"bullish","risk_level":"low","red_flags":[],"missing_data":[],"summary":"Cautious bullish"}'
            }]}]}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def post(self, endpoint, headers, json):
            calls.update(endpoint=endpoint, headers=headers, body=json)
            return FakeResponse()
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", FakeClient)
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key-not-real")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-6.2-astra")
    result = asyncio.run(ai_advisors.review_with_provider("openai", {"symbol": "EUR/USD"}))
    assert result["status"] == "ok"
    assert calls["endpoint"] == "https://api.openai.com/v1/responses"
    assert calls["headers"]["Authorization"] == "Bearer test-openai-key-not-real"
    assert calls["body"]["model"] == "gpt-6.2-astra"
    assert calls["body"]["instructions"]
    assert result["review"]["bias"] == "bullish"



def test_persist_provider_key_writes_restrictive_env_file_and_preserves_other_values(tmp_path, monkeypatch):
    import main
    env_path = tmp_path / ".env"
    env_path.write_text("APP_CONFIG_TOKEN=" + "x" * 40 + "\nGEMINI_MODEL=gemini-2.5-flash\n", encoding="utf-8")
    monkeypatch.setattr(main, "__file__", str(tmp_path / "main.py"))
    monkeypatch.setenv("OPENAI_API_KEY", "")
    main._persist_provider_key("openai", "sk-test-value-that-is-not-real-123456", "gpt-6.2-astra")
    saved = env_path.read_text(encoding="utf-8")
    assert "OPENAI_API_KEY=sk-test-value-that-is-not-real-123456" in saved
    assert "APP_CONFIG_TOKEN=" + "x" * 40 in saved
    assert "GEMINI_MODEL=gemini-2.5-flash" in saved
    assert "OPENAI_MODEL=gpt-6.2-astra" in saved
    assert __import__("os").environ["OPENAI_API_KEY"] == "sk-test-value-that-is-not-real-123456"
    if __import__("os").name == "posix":
        assert (env_path.stat().st_mode & 0o777) == 0o600


def test_ai_advisor_conflict_with_engine_can_only_add_wait(monkeypatch):
    import asyncio
    import main
    from main import AIReviewRequest, AnalysisResponse
    req = AIReviewRequest(analysis=AnalyzeRequest(symbol="EUR/USD", timeframe="1m", mode="forex", candles=make_candles(80)), providers=["gemini"])
    engine = AnalysisResponse(symbol="EUR/USD", timeframe="1m", mode="forex", direction="BUY", score=72,
        reasons=["test"], data_source="manual", is_live_data=False, disclaimer="paper only",
        regime="trend", quality="accepted", indicator_values={"rsi": 55})
    monkeypatch.setattr(main, "analyze", lambda _: engine)
    async def fake_review(provider, snapshot):
        assert "candles" not in snapshot
        return {"provider": provider, "configured": True, "status": "ok", "model": "test",
            "review": {"bias": "bearish", "risk_level": "low", "red_flags": [], "missing_data": [], "summary": "Opposes engine"}}
    monkeypatch.setattr(main, "review_with_provider", fake_review)
    result = asyncio.run(main.ai_review_endpoint(req))
    assert result["ai_consensus"]["engine_disagreement"] is True
    assert result["ai_consensus"]["advisory_stop"] is True
    assert result["engine_analysis"]["direction"] == "BUY"
    assert result["execution"] == "paper_only"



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



def test_ai_provider_retries_transient_503_before_success(monkeypatch):
    import asyncio
    import ai_advisors
    calls = {"count": 0}
    class FakeResponse:
        def __init__(self, status_code): self.status_code = status_code
        def json(self):
            return {"steps": [{"type": "model_output", "content": [{"type": "text", "text":
                '{"bias":"neutral","risk_level":"medium","red_flags":[],"missing_data":[],"summary":"Wait"}'
            }]}]}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def post(self, *args, **kwargs):
            calls["count"] += 1
            return FakeResponse(503 if calls["count"] < 3 else 200)
    async def no_wait(_): return None
    monkeypatch.setattr(ai_advisors.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(ai_advisors.asyncio, "sleep", no_wait)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    result = asyncio.run(ai_advisors.review_with_provider("gemini", {"symbol": "TEST"}))
    assert result["status"] == "ok"
    assert calls["count"] == 3


def test_screen_ocr_never_generates_entry_signal_and_marks_otc():
    from fastapi.testclient import TestClient
    from main import app
    response = TestClient(app).post("/screen/ocr-observation", json={
        "capture_confirmed": True,
        "ocr_text": "EUR/USD (OTC) 1m 1.08342 1.08350",
        "captured_at": 1700000000,
    })
    assert response.status_code == 200
    body = response.json()
    assert body["analysis_ready"] is False
    assert body["entry_signal"] is None
    assert body["market_classification"] == "otc"
    assert "No entry alert" in body["required_next_step"]


def test_screen_ocr_classifies_composite_text_without_signal():
    from fastapi.testclient import TestClient
    from main import app
    response = TestClient(app).post("/screen/ocr-observation", json={
        "capture_confirmed": True,
        "ocr_text": "Asia Composite Index 12345.6",
    })
    assert response.status_code == 200
    body = response.json()
    assert body["market_classification"] == "composite_or_synthetic"
    assert body["entry_signal"] is None


def test_monitor_endpoint_refuses_otc_and_composite_without_quote_source():
    from fastapi.testclient import TestClient
    from main import app
    client = TestClient(app)
    for market_class in ("otc", "composite"):
        response = client.post("/monitor/analyze", json={
            "symbol": "EUR/USD (OTC)", "timeframe": "1m", "mode": "fixed_time",
            "market_class": market_class,
        })
        assert response.status_code == 422
        assert "OTC" in response.text or "المركبة" in response.text




def test_monitor_request_rejects_unknown_market_class():
    import pytest
    from pydantic import ValidationError
    from main import MonitorRequest
    with pytest.raises(ValidationError):
        MonitorRequest(symbol="EUR/USD", timeframe="1m", mode="forex", market_class="unknown")


def test_monitor_endpoint_refuses_otc_even_if_client_claims_real_market():
    from fastapi.testclient import TestClient
    from main import app
    response = TestClient(app).post("/monitor/analyze", json={
        "symbol": "EUR/USD (OTC)", "timeframe": "1m", "mode": "fixed_time",
        "market_class": "real_market",
    })
    assert response.status_code == 422
    assert "OTC" in response.text


def test_automatic_ai_gate_blocks_neutral_opposing_or_high_risk_reviews():
    from main import _ai_review_blocks_direction
    assert _ai_review_blocks_direction("BUY", {"bias": "neutral", "risk_level": "low", "red_flags": []})
    assert _ai_review_blocks_direction("BUY", {"bias": "bearish", "risk_level": "medium", "red_flags": []})
    assert _ai_review_blocks_direction("PUT", {"bias": "bearish", "risk_level": "high", "red_flags": []})
    assert _ai_review_blocks_direction("CALL", {"bias": "bullish", "risk_level": "low", "red_flags": ["volatility"]})
    assert not _ai_review_blocks_direction("SELL", {"bias": "bearish", "risk_level": "medium", "red_flags": []})


def test_monitor_cycle_returns_labeled_paper_candidate_for_fresh_real_market_data(monkeypatch):
    import time
    from fastapi.testclient import TestClient
    import main
    now = int(time.time()) - 5
    candles = []
    for i in range(60):
        price = 1.1 + i * 0.00001
        candles.append({"timestamp": now - (59 - i) * 60, "open": price,
                        "high": price + 0.0001, "low": price - 0.0001,
                        "close": price + 0.00002})
    main.MT5_LAST_CANDLES[:] = candles
    main.MT5_LAST_INGEST.clear()
    main.MT5_LAST_INGEST.update({"symbol": "EUR/USD", "timeframe": "1m", "account_mode": "demo", "received_at": int(time.time())})
    monkeypatch.setattr(main, "analyze", lambda req, source, live: main.AnalysisResponse(
        symbol=req.symbol, timeframe=req.timeframe, mode=req.mode, direction="BUY", score=78,
        reasons=["test confluence"], data_source=source, is_live_data=live,
        disclaimer="paper only", regime="trend", quality="accepted", strategies=["trend"],
        risk_notes=[], indicator_values={"EMA_20": 1.1, "EMA_50": 1.09}))
    response = TestClient(main.app).post("/monitor/analyze", json={
        "symbol": "EUR/USD", "timeframe": "1m", "mode": "forex", "market_class": "real_market"
    })
    assert response.status_code == 200
    body = response.json()
    assert body["notify_candidate"] is True
    assert body["platform_quote_verified"] is True
    assert body["execution"] == "paper_only"
    assert "Exness MT5" in body["data_source"]


def test_monitor_auto_ai_review_vetoes_candidate_when_review_is_neutral(monkeypatch):
    import time
    from fastapi.testclient import TestClient
    import main
    now = int(time.time()) - 5
    candles = []
    for i in range(60):
        price = 1.1 + i * 0.00001
        candles.append({"timestamp": now - (59 - i) * 60, "open": price,
                        "high": price + 0.0001, "low": price - 0.0001,
                        "close": price + 0.00002})
    main.MT5_LAST_CANDLES[:] = candles
    main.MT5_LAST_INGEST.clear()
    main.MT5_LAST_INGEST.update({"symbol": "GBP/USD", "timeframe": "1m", "account_mode": "demo", "received_at": int(time.time())})
    async def fake_review(provider, snapshot):
        return {"provider": provider, "configured": True, "status": "ok", "review": {
            "bias": "neutral", "risk_level": "low", "red_flags": [], "missing_data": [], "summary": "neutral"}}
    monkeypatch.setattr(main, "analyze", lambda req, source, live: main.AnalysisResponse(
        symbol=req.symbol, timeframe=req.timeframe, mode=req.mode, direction="BUY", score=78,
        reasons=["test confluence"], data_source=source, is_live_data=live,
        disclaimer="paper only", regime="trend", quality="accepted", strategies=["trend"],
        risk_notes=[], indicator_values={}))
    monkeypatch.setattr(main, "ai_provider_status", lambda: {
        "openai": {"configured": True}, "gemini": {"configured": False}})
    monkeypatch.setattr(main, "review_with_provider", fake_review)
    main.MONITOR_AI_CACHE.clear()
    response = TestClient(main.app).post("/monitor/analyze", json={
        "symbol": "GBP/USD", "timeframe": "1m", "mode": "forex",
        "market_class": "real_market", "ai_review": True
    })
    assert response.status_code == 200
    body = response.json()
    assert body["notify_candidate"] is False
    assert body["ai_gate"]["status"] == "blocked"


def test_engine_info_reports_current_release_and_modes():
    from main import engine_info
    info = engine_info()
    assert info["version"] == "1.34.14"
    assert info["timeframes"] == ["1m", "5m", "15m", "1h"]
    assert info["modes"] == ["forex"]




def test_deployment_status_is_safe_and_reports_free_tier_limits():
    response = TestClient(main.app).get("/deployment/status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["internet_required"] is True
    assert payload["analysis_engine"] == "server_side"
    assert payload["execution"] == "paper_only"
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
    import cv2
    import numpy as np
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
    from candle_vision import reconstruct_candles
    with pytest.raises(ValueError, match="at least 60"):
        reconstruct_candles(_synthetic_chart_b64(20), {"x": 0, "y": 0, "width": 1, "height": 1},
                            1.2, 1.0, 60, 1700000000, "#00C878", "#FF5050")


def test_ai_review_accepts_all_four_server_adapters():
    from pydantic import ValidationError
    from main import AIReviewRequest
    payload = {"symbol": "EUR/USD", "timeframe": "1m", "mode": "forex",
               "candles": [c.model_dump() for c in make_candles(60)]}
    request = AIReviewRequest(analysis=payload,
                              providers=["openai", "gemini", "anthropic", "openai_compatible"])
    assert len(request.providers) == 4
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


def test_postgresql_sql_adapter_uses_native_placeholders(monkeypatch):
    import advanced
    class FakeConnection:
        def __init__(self): self.seen = None
        def execute(self, sql, args):
            self.seen = (sql, args)
            return "ok"
    monkeypatch.setattr(advanced, "_is_postgres", lambda: True)
    fake = FakeConnection()
    result = advanced._execute(fake, "SELECT * FROM trades WHERE symbol=? AND id=?", ("EUR/USD", 7))
    assert result == "ok"
    assert fake.seen == ("SELECT * FROM trades WHERE symbol=%s AND id=%s", ("EUR/USD", 7))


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


def test_journal_reads_database_url_from_runtime_environment(monkeypatch):
    import advanced
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@db.example:5432/trades")
    assert advanced._is_postgres() is True
    monkeypatch.delenv("DATABASE_URL")
    assert advanced._is_postgres() is False


def test_journal_sqlite_path_reads_runtime_environment(monkeypatch, tmp_path):
    import advanced
    custom_path = tmp_path / "journal" / "paper.sqlite3"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("TSL_JOURNAL_DB_PATH", str(custom_path))
    result = advanced.add_trade({"symbol":"EUR/USD", "timeframe":"1m", "mode":"forex", "direction":"WAIT"})
    assert result["storage"] == "local_sqlite"
    assert custom_path.exists()


def test_vision_dependencies_are_installed_in_container_image():
    from pathlib import Path
    dockerfile = Path(__file__).with_name("Dockerfile").read_text(encoding="utf-8")
    assert "requirements-vision.txt" in dockerfile


def test_journal_sqlite_full_crud_and_filter_isolation(tmp_path, monkeypatch):
    import advanced
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("TSL_JOURNAL_DB_PATH", str(tmp_path / "journal.sqlite3"))
    first = advanced.add_trade({"symbol": "EUR/USD", "timeframe": "1m", "mode": "forex",
                                "direction": "BUY", "otc": False, "metadata": {"source": "test"}})
    second = advanced.add_trade({"symbol": "EUR/USD OTC", "timeframe": "1m", "mode": "fixed_time",
                                 "direction": "CALL", "otc": True})
    assert advanced.list_trades(10, otc=False)[0]["id"] == first["id"]
    assert advanced.list_trades(10, otc=True)[0]["id"] == second["id"]
    updated = advanced.update_trade_outcome(first["id"], "win", 0.75)
    assert updated["status"] == "updated"
    saved = advanced.list_trades(10, symbol="EUR/USD", otc=False)[0]
    assert saved["metadata"] == {"source": "test"}
    assert saved["outcome"] == "win" and saved["pnl"] == 0.75


def test_postgres_placeholder_translation_is_scoped_to_postgres(monkeypatch):
    import advanced
    class FakeConnection:
        def execute(self, sql, args):
            self.sql, self.args = sql, args
            return self
    connection = FakeConnection()
    monkeypatch.setattr(advanced, "_is_postgres", lambda: True)
    advanced._execute(connection, "SELECT * FROM trades WHERE id=? AND symbol=?", (7, "EUR/USD"))
    assert connection.sql == "SELECT * FROM trades WHERE id=%s AND symbol=%s"
    assert connection.args == (7, "EUR/USD")


def test_model_registry_separates_integrated_from_research_only():
    from model_registry import model_registry
    result = model_registry({"gemini": {"configured": False}})
    by_id = {item["id"]: item for item in result["components"]}
    assert by_id["scikit_learn_ensemble"]["status"] == "integrated_optional"
    assert by_id["naive_forecast_baselines"]["status"] == "integrated_builtin"
    assert by_id["chronos2"]["status"] == "adapter_integrated_weights_unverified"
    assert by_id["optuna_nested_tuning"]["status"] == "integrated_optional"
    assert result["counts"]["integrated"] == 16
    assert result["ai_review_providers"]["gemini"]["configured"] is False


def test_models_registry_api_does_not_claim_catalog_models_integrated():
    from fastapi.testclient import TestClient
    from main import app
    response = TestClient(app).get("/models/registry")
    assert response.status_code == 200
    data = response.json()
    assert data["execution"] == "paper_only"
    assert data["counts"]["integrated"] == 16
    assert any(x["id"] == "timesfm" and x["status"] == "adapter_integrated_weights_unverified" for x in data["components"])


def test_walk_forward_benchmark_uses_sequential_folds_and_reports_baselines():
    import math
    from ml_research import run_walk_forward_research
    candles=[]; price=1.2
    for i in range(480):
        previous=price
        price *= 1 + 0.00002 + math.sin(i/8)*0.00012
        candles.append(Candle(timestamp=1710000000+i*60,open=previous,
            high=max(previous,price)+0.00008,low=min(previous,price)-0.00008,close=price))
    result=run_walk_forward_research(candles, folds=3)
    assert result["method"] == "expanding_window_walk_forward"
    assert result["train_test_order"] == "strict_chronological_no_shuffle"
    assert result["execution"] == "paper_only"
    assert len(result["aggregates"]) == 5
    assert all(item["folds"] == 3 for item in result["aggregates"])
    assert {item["model_kind"] for item in result["aggregates"]} == {"learned", "naive_baseline"}


def test_walk_forward_rejects_invalid_fold_count():
    import pytest
    from ml_research import run_walk_forward_research
    with pytest.raises(ValueError, match="folds must be"):
        run_walk_forward_research([], folds=1)


def test_optuna_tuning_uses_nested_chronological_training_and_untouched_holdout():
    import math
    import pytest
    pytest.importorskip("optuna")
    from ml_research import run_optuna_tuning
    candles=[]; price=1.1
    for i in range(540):
        previous=price
        price *= 1 + 0.00001 + math.sin(i/9)*0.00015
        candles.append(Candle(timestamp=1710000000+i*60,open=previous,
            high=max(previous,price)+0.00009,low=min(previous,price)-0.00009,close=price))
    result=run_optuna_tuning(candles,trials=5)
    assert result["optimizer"] == "Optuna TPE sampler"
    assert result["trials_completed"] == 5
    assert result["inner_validation_folds"] == 3
    assert result["inner_validation"].startswith("expanding-window")
    assert result["outer_split"] == "strict_chronological_80_20_no_shuffle"
    assert [x["model"] for x in result["holdout_comparison"]] == [
        "optuna_tuned_random_forest", "default_random_forest"]
    assert result["execution"] == "paper_only"


def test_optuna_tuning_rejects_excessive_trial_count():
    import pytest
    from ml_research import run_optuna_tuning
    with pytest.raises(ValueError, match="trials must be"):
        run_optuna_tuning([], trials=31)


def test_chronos2_adapter_formats_quantile_forecast_without_downloading(monkeypatch):
    import sys, types
    import pandas as pd
    import chronos2_research
    class FakePipeline:
        def predict_df(self, context, prediction_length, quantile_levels, id_column, timestamp_column, target):
            assert len(context) == 70
            assert prediction_length == 2
            assert quantile_levels == [0.1, 0.5, 0.9]
            return pd.DataFrame({"target/0.1": [100.0, 100.5],
                                 "target/0.5": [101.0, 102.0],
                                 "target/0.9": [102.0, 103.5]})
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
    assert result["execution"] == "paper_only"


def test_chronos2_adapter_rejects_short_history():
    import pytest
    from chronos2_research import run_chronos2_forecast
    with pytest.raises(ValueError, match="at least 64"):
        run_chronos2_forecast([], "1m", 2)


def test_anthropic_provider_can_be_configured_without_exposing_key(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    captured = {}
    monkeypatch.setenv("APP_CONFIG_TOKEN", "test-admin-token-0123456789abcdef-1234567890")
    monkeypatch.setattr(main, "_persist_provider_key", lambda provider, key, model: captured.update(
        {"provider": provider, "key": key, "model": model}))
    secret = "sk-ant-test-key-value-long-enough-123456789"
    response = TestClient(main.app).post("/ai/configure",
        json={"provider": "anthropic", "api_key": secret},
        headers={"X-Admin-Token": "test-admin-token-0123456789abcdef-1234567890"})
    assert response.status_code == 200
    assert response.json()["model"] == "claude-sonnet-4-6"
    assert secret not in response.text
    assert captured == {"provider": "anthropic", "key": secret, "model": "claude-sonnet-4-6"}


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
    assert result["execution"] == "paper_only"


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


def test_model_registry_marks_ttm_as_optional_integrated():
    from model_registry import model_registry
    result=model_registry()
    ttm=next(item for item in result["components"] if item["id"] == "granite_ttm")
    comparison=next(item for item in result["components"] if item["id"] == "unified_model_comparison")
    assert ttm["status"] == "adapter_integrated_weights_unverified"
    assert ttm["endpoint"] == "POST /research/ttm-forecast"
    assert comparison["status"] == "integrated_builtin"


def test_unified_model_comparison_keeps_forecast_and_classification_metrics_separate(monkeypatch):
    import types
    import sys
    from fastapi.testclient import TestClient
    import ml_research
    monkeypatch.setattr(ml_research, "run_ml_research", lambda candles: {"models":[{"model":"rf","accuracy_pct":51}]})
    monkeypatch.setattr(ml_research, "run_walk_forward_research", lambda candles: {"aggregates":[{"model":"rf"}]})
    monkeypatch.setattr(ml_research, "run_optuna_tuning", lambda candles, trials: {"holdout_comparison":[{"model":"optuna_rf"}]})
    ttm = types.ModuleType("ttm_research")
    ttm.run_ttm_forecast = lambda candles, timeframe, length: {"forecast":[{"step":1,"forecast_close":101}],"execution":"paper_only"}
    chronos = types.ModuleType("chronos2_research")
    chronos.run_chronos2_forecast = lambda candles, timeframe, length: {"forecast":[{"step":1,"median":102}],"execution":"paper_only"}
    monkeypatch.setitem(sys.modules, "ttm_research", ttm)
    monkeypatch.setitem(sys.modules, "chronos2_research", chronos)
    candles=[]; price=100.0
    for i in range(540):
        previous=price; price += 0.01 + (i % 4)*0.002
        candles.append({"timestamp":1710000000+i*60,"open":previous,
            "high":price+0.02,"low":previous-0.02,"close":price})
    response=TestClient(__import__("main").app).post("/research/model-comparison", json={
        "symbol":"TEST","timeframe":"1m","mode":"forex","candles":candles,"trials":5})
    assert response.status_code == 200
    body=response.json()
    assert body["classification_track"]["holdout"]["availability"] == "available"
    assert body["price_forecast_track"]["ttm"]["availability"] == "available"
    assert body["price_forecast_track"]["chronos2"]["availability"] == "available"
    assert "MAE/sMAPE" in body["price_forecast_track"]["evaluation_note"]
    assert body["execution"] == "paper_only"


def test_rolling_origin_forecast_evaluation_scores_only_future_targets():
    from forecast_evaluation import run_forecast_evaluation
    candles = make_candles(120)
    report = run_forecast_evaluation(candles, "1m", horizon=1, max_origins=5)
    assert report["execution"] == "paper_only"
    assert report["origin_count"] == 5
    assert report["metrics"]["last_value"]["samples"] == 5
    assert report["metrics"]["last_value"]["mae"] is not None
    assert "mae" in report["metrics"]["recent_drift"]
    assert report["mae_ranking"]


def test_rolling_origin_forecast_evaluation_rejects_short_history():
    import pytest
    from forecast_evaluation import run_forecast_evaluation
    with pytest.raises(ValueError):
        run_forecast_evaluation(make_candles(40), "1m", horizon=2)


def test_forecast_evaluation_endpoint_returns_paper_only_metrics():
    client = TestClient(main.app)
    payload = {"symbol":"TEST", "timeframe":"1m", "mode":"forex",
               "candles":[c.model_dump() for c in make_candles(120)],
               "horizon":1, "max_origins":4}
    response = client.post("/research/forecast-evaluation", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["execution"] == "paper_only"
    assert body["research"]["metrics"]["last_value"]["samples"] == 4


def test_registry_discloses_unverified_foundation_model_weights():
    from model_registry import model_registry
    registry = model_registry()
    rows = {item["id"]: item for item in registry["components"]}
    assert rows["granite_ttm"]["status"] == "adapter_integrated_weights_unverified"
    assert rows["chronos2"]["status"] == "adapter_integrated_weights_unverified"
    assert rows["rolling_origin_forecast_evaluation"]["status"] == "integrated_builtin"


def test_model_registry_distinguishes_patchtst_and_timesfm_checkpoint_licenses():
    from model_registry import model_registry
    report = model_registry()
    items = {item["id"]: item for item in report["components"]}
    assert items["granite_patchtst_fm_r2"]["status"] == "research_catalog_only"
    assert "OpenMDW-1.0" in items["granite_patchtst_fm_r2"]["license"]
    assert items["timesfm"]["status"] == "adapter_integrated_weights_unverified"
    assert "2.5" in items["timesfm"]["license"] and "3.0" in items["timesfm"]["license"]
