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

def test_notional_conversion_uses_contract_size_and_rounds_down():
    conditions = {
        "quote_currency": "USD", "contract_size": "100000",
        "volume_min": "0.01", "volume_max": "200", "volume_step": "0.01",
    }
    lots, notional = al.volume_for_notional("1100", "1.10000", conditions, "USD")
    assert lots == "0.01"
    assert notional == "1100.00"


def test_notional_conversion_fails_closed_for_currency_or_minimum():
    conditions = {
        "quote_currency": "JPY", "contract_size": "100000",
        "volume_min": "0.01", "volume_max": "200", "volume_step": "0.01",
    }
    import pytest
    with pytest.raises(ValueError, match="currency_conversion"):
        al.volume_for_notional("1000", "150", conditions, "USD")
    conditions["quote_currency"] = "USD"
    with pytest.raises(ValueError, match="below_instrument_minimum"):
        al.volume_for_notional("10", "1.1", conditions, "USD")
    with pytest.raises(ValueError, match="safety_cap"):
        al.volume_for_notional("1200", "1.1", conditions, "USD")


def test_trade_approval_defaults_to_on(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "approval.db"))
    assert al.get_state()["require_trade_approval"] == "1"
    al.set_state(require_trade_approval="0")
    assert al.get_state()["require_trade_approval"] == "0"

def test_auto_live_start_demo_is_independently_gated(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "start.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "z" * 40)
    client = TestClient(main.app)
    response = client.post("/exness/live/auto/start", json={"account_mode": "demo"},
                           headers={"X-Live-Trade-Confirm": "z" * 40})
    assert response.status_code == 423
    assert "LIVE_TRADING_DEMO_ENABLED" in response.json()["detail"]


def test_auto_live_start_accepts_demo_only_when_demo_gate_is_enabled(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "demo-start.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "d" * 40)
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    monkeypatch.setenv("LIVE_TRADING_REAL_ENABLED", "false")
    monkeypatch.setenv("LIVE_AUTO_REAL_ENABLED", "false")
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}, "real": {"configured": False}})
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    response = TestClient(main.app).post("/exness/live/auto/start",
        headers={"X-Live-Trade-Confirm": "d" * 40},
        json={"account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m"})
    assert response.status_code == 200
    assert response.json()["armed"] is True
    assert response.json()["account_mode"] == "demo"


def test_auto_live_start_keeps_real_server_flags_as_hard_gate(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "real-start.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "z" * 40)
    monkeypatch.setenv("LIVE_TRADING_REAL_ENABLED", "false")
    monkeypatch.setenv("LIVE_AUTO_REAL_ENABLED", "false")
    client = TestClient(main.app)
    response = client.post("/exness/live/auto/start", json={"account_mode": "real"},
                           headers={"X-Live-Trade-Confirm": "z" * 40})
    assert response.status_code == 423
    assert "LIVE_TRADING_REAL_ENABLED" in response.json()["detail"]

def test_auto_live_cycle_demo_is_blocked_when_demo_gate_is_off(tmp_path, monkeypatch):
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "demo-cycle.db"))
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "false")
    al.set_state(armed="1", account_mode="demo")
    result = main._auto_live_cycle()
    assert result["decision"] == "HALTED"
    assert "LIVE_TRADING_DEMO_ENABLED" in result["reason"]

def test_real_account_cannot_disable_per_trade_approval_while_armed(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv(
        "TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "approval-mode.db")
    )
    monkeypatch.setenv("APP_CONFIG_TOKEN", "a" * 40)

    pending = (
        '{"candidate_id":"real-EURUSD-5m-123-buy",'
        '"account_mode":"real"}'
    )
    al.set_state(
        armed="1",
        account_mode="real",
        require_trade_approval="1",
        pending_candidate=pending,
        pending_candidate_id="real-EURUSD-5m-123-buy",
        orders_sent="0",
    )

    response = TestClient(main.app).post(
        "/exness/live/auto/approval-mode",
        headers={"X-Live-Trade-Confirm": "a" * 40},
        json={"require_trade_approval": False},
    )

    assert response.status_code == 423
    assert "Real account requires explicit approval" in response.json()["detail"]

    state = al.get_state()
    assert state["armed"] == "1"
    assert state["account_mode"] == "real"
    assert state["require_trade_approval"] == "1"
    assert state["pending_candidate"] == pending
    assert state["orders_sent"] == "0"
