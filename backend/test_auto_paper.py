from datetime import datetime, timezone
import auto_paper


def make_candles(n=70, start=1_700_000_000, step=60):
    rows=[]
    for i in range(n):
        p=1.1000+i*0.0001
        rows.append({"timestamp": start+i*step, "open": p, "high": p+0.0002,
                     "low": p-0.0002, "close": p+0.0001})
    return rows


def setup_db(monkeypatch, tmp_path):
    db = tmp_path / "auto-paper.sqlite3"
    if db.exists(): db.unlink()
    monkeypatch.setattr(auto_paper, "DB_PATH", db)


def test_auto_paper_opens_only_eligible_trend_signal(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    candles=make_candles()
    result=auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
        candles=candles, now_ts=candles[-1]["timestamp"]+60)
    assert result["decision"] == "PAPER_OPENED"
    assert result["execution"] == "paper_only"
    assert result["broker_orders_sent"] is False
    assert result["stop_loss"] < result["entry"] < result["take_profit"]


def test_auto_paper_deduplicates_same_candle(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    candles=make_candles()
    kwargs=dict(symbol="EURUSD", timeframe="1m", analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
                candles=candles, now_ts=candles[-1]["timestamp"]+60)
    assert auto_paper.run_step(**kwargs)["decision"] == "PAPER_OPENED"
    assert auto_paper.run_step(**kwargs)["decision"] == "DUPLICATE_SKIPPED"


def test_auto_paper_blocks_wait_low_score_and_nontrend(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    candles=make_candles()
    result=auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"WAIT","score":20,"quality":"caution","regime":"range"},
        candles=candles, now_ts=candles[-1]["timestamp"]+60)
    assert result["decision"] == "BLOCKED"
    assert "no_directional_signal" in result["reason"]
    assert result["broker_orders_sent"] is False


def test_auto_paper_rejects_unclosed_or_stale_candle(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    candles=make_candles()
    base=dict(symbol="EURUSD", timeframe="1m", analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"}, candles=candles)
    assert auto_paper.run_step(**base, now_ts=candles[-1]["timestamp"]+20)["reason"] == "latest_candle_not_confirmed_closed"
    assert auto_paper.run_step(**base, now_ts=candles[-1]["timestamp"]+180)["reason"] == "stale_market_data"


def test_auto_paper_closes_stop_conservatively_and_stops_after_daily_loss(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    candles=make_candles()
    first=auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
        candles=candles, now_ts=candles[-1]["timestamp"]+60)
    assert first["decision"] == "PAPER_OPENED"
    next_candles=make_candles()
    next_candles[-1]["timestamp"] += 60
    next_candles[-1]["low"] = first["stop_loss"] - 0.0001
    next_candles[-1]["high"] = first["take_profit"] + 0.0001
    closed=auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"WAIT","score":10,"quality":"caution","regime":"trend"},
        candles=next_candles, now_ts=next_candles[-1]["timestamp"]+60, daily_loss_limit_units=0.5)
    assert closed["closed_positions"][0]["outcome"] == "loss"
    assert closed["closed_positions"][0]["reason"] == "stop_loss_or_ambiguous_bar"
    assert closed["risk"]["pnl_today_units"] == -1.0
    next_candles[-1]["timestamp"] += 60
    blocked=auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
        candles=next_candles, now_ts=next_candles[-1]["timestamp"]+60, daily_loss_limit_units=0.5)
    assert blocked["decision"] == "BLOCKED"
    assert "daily_loss_limit_reached" in blocked["reason"]


def test_exness_auto_step_route_is_paper_only(monkeypatch, tmp_path):
    import time
    import main
    from fastapi.testclient import TestClient

    class FakeClient:
        @classmethod
        def from_env(cls):
            return cls()
        def read_candles(self, instrument, timeframe, start, count, price_type):
            base = int(time.time()) - 4260
            return {"candles": [
                {"timestamp": base + i * 60, "open": 1.1 + i*0.0001,
                 "high": 1.1003 + i*0.0001, "low": 1.0999 + i*0.0001,
                 "close": 1.1002 + i*0.0001, "volume": 10}
                for i in range(70)
            ]}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeClient)
    monkeypatch.setattr(auto_paper, "DB_PATH", tmp_path / "route-paper.sqlite3")
    response = TestClient(main.app).get("/exness/paper/auto-step?instrument=EURUSD&timeframe=1m")
    assert response.status_code == 200
    data = response.json()
    assert data["execution"] == "paper_only"
    assert data["broker_orders_sent"] is False
    assert "analysis" in data and "paper_execution" in data


def test_auto_paper_configurable_score_threshold_blocks_below_and_accepts_at_threshold(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    candles = make_candles()
    base = dict(symbol="EURUSD", timeframe="1m", candles=candles,
                now_ts=candles[-1]["timestamp"] + 60, min_score=90,
                session_started_at=candles[0]["timestamp"], session_duration_minutes=240)
    low = auto_paper.run_step(**base, analysis={"direction":"BUY","score":89,"quality":"accepted","regime":"trend"})
    assert low["decision"] == "BLOCKED"
    assert "score_below_threshold" in low["reason"]
    # A separate instrument avoids the same-candle idempotency guard.
    high = auto_paper.run_step(**{**base, "symbol":"GBPUSD"},
        analysis={"direction":"BUY","score":90,"quality":"accepted","regime":"trend"})
    assert high["decision"] == "PAPER_OPENED"
    assert high["limits"]["min_score"] == 90


def test_auto_paper_session_expiry_and_trade_count_limit(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    candles = make_candles()
    args = dict(symbol="EURUSD", timeframe="1m", analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
                candles=candles, now_ts=candles[-1]["timestamp"]+60, min_score=100,
                session_started_at=candles[0]["timestamp"], session_duration_minutes=1,
                max_trades_per_day=1)
    expired = auto_paper.run_step(**args)
    assert expired["decision"] == "BLOCKED"
    assert "session_time_expired" in expired["reason"]

    setup_db(monkeypatch, tmp_path)
    args["session_duration_minutes"] = 240
    opened = auto_paper.run_step(**args)
    assert opened["decision"] == "PAPER_OPENED"
    next_candles = make_candles()
    next_candles[-1]["timestamp"] += 60
    capped = auto_paper.run_step(**{**args, "candles":next_candles, "now_ts":next_candles[-1]["timestamp"]+60,
                                    "symbol":"GBPUSD"})
    assert "max_trades_per_session_reached" in capped["reason"]


def test_auto_paper_loss_action_stops_session(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    candles = make_candles()
    session_start = candles[0]["timestamp"]
    first = auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
        candles=candles, now_ts=candles[-1]["timestamp"]+60, min_score=100,
        session_started_at=session_start, loss_action="stop_session")
    next_candles = make_candles()
    next_candles[-1]["timestamp"] += 60
    next_candles[-1]["low"] = first["stop_loss"] - 0.0001
    auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"WAIT","score":0,"quality":"rejected","regime":"trend"},
        candles=next_candles, now_ts=next_candles[-1]["timestamp"]+60,
        session_started_at=session_start, loss_action="stop_session")
    third = make_candles()
    third[-1]["timestamp"] += 120
    blocked = auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
        candles=third, now_ts=third[-1]["timestamp"]+60, min_score=100,
        session_started_at=session_start, loss_action="stop_session")
    assert "session_stopped_after_loss" in blocked["reason"]


def test_auto_paper_pause_one_candle_after_loss(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    candles = make_candles()
    session_start = candles[0]["timestamp"]
    first = auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
        candles=candles, now_ts=candles[-1]["timestamp"]+60, min_score=100,
        session_started_at=session_start, loss_action="pause_one_candle")
    losing = make_candles(); losing[-1]["timestamp"] += 60
    losing[-1]["low"] = first["stop_loss"] - 0.0001
    auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"WAIT","score":0,"quality":"rejected","regime":"trend"},
        candles=losing, now_ts=losing[-1]["timestamp"]+60,
        session_started_at=session_start, loss_action="pause_one_candle")
    paused = make_candles(); paused[-1]["timestamp"] += 120
    result = auto_paper.run_step(symbol="GBPUSD", timeframe="1m",
        analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
        candles=paused, now_ts=paused[-1]["timestamp"]+60, min_score=100,
        session_started_at=session_start, loss_action="pause_one_candle")
    assert "cooldown_after_loss" in result["reason"]


def test_auto_paper_half_stake_after_loss(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    candles = make_candles()
    session_start = candles[0]["timestamp"]
    first = auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
        candles=candles, now_ts=candles[-1]["timestamp"]+60, min_score=100,
        session_started_at=session_start, loss_action="half_stake")
    losing = make_candles(); losing[-1]["timestamp"] += 60
    losing[-1]["low"] = first["stop_loss"] - 0.0001
    auto_paper.run_step(symbol="EURUSD", timeframe="1m",
        analysis={"direction":"WAIT","score":0,"quality":"rejected","regime":"trend"},
        candles=losing, now_ts=losing[-1]["timestamp"]+60,
        session_started_at=session_start, loss_action="half_stake")
    next_candles = make_candles(); next_candles[-1]["timestamp"] += 120
    next_trade = auto_paper.run_step(symbol="GBPUSD", timeframe="1m",
        analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
        candles=next_candles, now_ts=next_candles[-1]["timestamp"]+60, min_score=100,
        session_started_at=session_start, loss_action="half_stake", stake_units=1.0)
    assert next_trade["decision"] == "PAPER_OPENED"
    assert next_trade["limits"]["stake_units"] == 0.5


def test_auto_paper_rejects_score_threshold_outside_safe_range(monkeypatch, tmp_path):
    setup_db(monkeypatch, tmp_path)
    candles = make_candles()
    import pytest
    with pytest.raises(ValueError, match="invalid paper execution settings"):
        auto_paper.run_step(symbol="EURUSD", timeframe="1m",
            analysis={"direction":"BUY","score":100,"quality":"accepted","regime":"trend"},
            candles=candles, now_ts=candles[-1]["timestamp"]+60, min_score=49)
