from execution_safety import evaluate_signal_safety


def candles(n=70, start=1_700_000_000, step=60):
    out=[]
    for i in range(n):
        p=1.1+i*0.0001
        out.append({"timestamp":start+i*step,"open":p,"high":p+0.0002,"low":p-0.0002,"close":p+0.0001})
    return out


def base(**overrides):
    args=dict(symbol="EURUSD",timeframe="1m",direction="CALL",market_class="real_market",
              candles=candles(),now_ts=1_700_004_140,last_candle_closed=True)
    args.update(overrides)
    return evaluate_signal_safety(**args)


def test_valid_candidate_is_research_only():
    result=base()
    assert result["decision"]=="RESEARCH_CANDIDATE"
    assert result["execution"]=="research_only_no_orders_sent"


def test_unverified_market_is_blocked():
    result=base(market_class="unverified")
    assert result["decision"]=="NO_TRADE"
    assert "market_class_unverified" in result["reasons"]


def test_otc_requires_separate_validation():
    result=base(market_class="otc")
    assert "otc_requires_separate_validation" in result["reasons"]
    assert base(market_class="otc",otc_validation_confirmed=True)["decision"]=="RESEARCH_CANDIDATE"


def test_open_candle_and_stale_data_are_blocked():
    assert "last_candle_not_confirmed_closed" in base(last_candle_closed=False)["reasons"]
    assert "stale_candle_data" in base(now_ts=1_700_005_000)["reasons"]


def test_high_impact_calendar_event_blackout():
    result=base(events=[{"timestamp":1_700_004_200,"impact":"high","name":"CPI"}])
    assert "high_impact_event_blackout" in result["reasons"]
    assert result["high_impact_events_in_blackout"][0]["name"]=="CPI"


def test_duplicate_fingerprint_and_expired_signal_are_blocked():
    fingerprint=base()["signal_fingerprint"]
    assert "duplicate_signal_fingerprint" in base(previous_fingerprint=fingerprint)["reasons"]
    assert "signal_expired" in base(signal_created_at=1_700_000_000,max_signal_age_seconds=10)["reasons"]


def test_invalid_ohlc_is_blocked():
    bad=candles(); bad[-1]["high"]=0.5
    assert any(x.startswith("invalid_candle") for x in base(candles=bad)["reasons"])


def test_api_smoke():
    from fastapi.testclient import TestClient
    from main import app
    response=TestClient(app).post("/safety/evaluate-signal",json={
        "symbol":"EURUSD","timeframe":"1m","direction":"CALL","market_class":"real_market",
        "candles":candles(),"now_ts":1_700_004_140,"last_candle_closed":True})
    assert response.status_code==200
    assert response.json()["execution"]=="research_only_no_orders_sent"












