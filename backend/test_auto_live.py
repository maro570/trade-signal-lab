import pytest
from datetime import datetime, timezone
import auto_live as al

def _candles(n=60, start=1.1000, step=0.0002):
    return [{"open": start + i*step, "high": start + i*step + 0.0004, "low": start + i*step - 0.0004,
             "close": start + i*step + 0.0001} for i in range(n)]

def test_levels_buy_and_sell():
    b = al.compute_levels("BUY", _candles(), 5)
    assert float(b["stop_loss"]) < float(b["entry"]) < float(b["take_profit"])
    s = al.compute_levels("SELL", _candles(), 5)
    assert float(s["take_profit"]) < float(s["entry"]) < float(s["stop_loss"])
    assert len(b["stop_loss"].split(".")[1]) == 5

def test_levels_reject_bad_input():
    with pytest.raises(ValueError): al.compute_levels("WAIT", _candles(), 5)
    with pytest.raises(ValueError): al.compute_levels("BUY", _candles(), 99)

def test_signal_blockers():
    ok = {"direction": "BUY", "score": 95, "quality": "accepted", "regime": "trend"}
    assert al.signal_blockers(ok, 90) == []
    assert "score_below_threshold" in al.signal_blockers({**ok, "score": 50}, 90)
    assert "market_regime_not_trending" in al.signal_blockers({**ok, "regime": "range"}, 90)

def test_daily_loss_guard():
    now = datetime(2026, 11, 23, tzinfo=timezone.utc)
    hit, upd = al.daily_loss_breached({}, 1000.0, 2.0, now)
    assert not hit and upd["day_equity"] == "1000.0"
    st = {"day": "2026-11-23", "day_equity": "1000.0"}
    assert al.daily_loss_breached(st, 979.0, 2.0, now)[0] is True
    assert al.daily_loss_breached(st, 990.0, 2.0, now)[0] is False
    with pytest.raises(ValueError): al.daily_loss_breached(st, float("nan"), 2.0, now)

def test_state_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "a.db"))
    assert al.get_state()["armed"] == "0"
    al.set_state(armed="1", instrument="XAUUSD")
    assert al.get_state()["instrument"] == "XAUUSD"
    al.halt("kill_switch")
    s = al.get_state(); assert s["armed"] == "0" and s["halted_reason"] == "kill_switch"
