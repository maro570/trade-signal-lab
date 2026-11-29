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

def test_auto_live_start_demo_is_blocked_until_ensemble_is_approved(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "start.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "z" * 40)
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    client = TestClient(main.app)
    response = client.post("/exness/live/auto/start", json={"account_mode": "demo"},
                           headers={"X-Live-Trade-Confirm": "z" * 40})
    assert response.status_code == 423
    assert "Eight-engine" in response.json()["detail"]
    assert al.get_state()["armed"] == "0"
def test_auto_live_start_stays_blocked_even_when_demo_flag_is_enabled(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "demo-start.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "d" * 40)
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    monkeypatch.setenv("LIVE_AUTO_ENGINE_ENSEMBLE_READY", "false")
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}, "real": {"configured": False}})
    response = TestClient(main.app).post("/exness/live/auto/start",
        headers={"X-Live-Trade-Confirm": "d" * 40},
        json={"account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m"})
    assert response.status_code == 423
    assert "Eight-engine" in response.json()["detail"]
    assert al.get_state()["armed"] == "0"
def test_auto_live_real_start_is_blocked_until_ensemble_is_approved(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "real-start.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "z" * 40)
    monkeypatch.setenv("LIVE_TRADING_REAL_ENABLED", "true")
    monkeypatch.setenv("LIVE_AUTO_REAL_ENABLED", "true")
    monkeypatch.setenv("LIVE_AUTO_ENGINE_ENSEMBLE_READY", "false")
    response = TestClient(main.app).post("/exness/live/auto/start", json={"account_mode": "real"},
                           headers={"X-Live-Trade-Confirm": "z" * 40})
    assert response.status_code == 423
    assert "Eight-engine" in response.json()["detail"]
    assert al.get_state()["armed"] == "0"
def test_auto_live_cycle_is_blocked_until_ensemble_is_approved(tmp_path, monkeypatch):
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "demo-cycle.db"))
    monkeypatch.setenv("LIVE_AUTO_ENGINE_ENSEMBLE_READY", "false")
    al.set_state(armed="1", account_mode="demo")
    result = main._auto_live_cycle()
    assert result["decision"] == "HALTED"
    assert "LIVE_TRADING_DEMO_ENABLED" in result["reason"]

def test_environment_flag_cannot_fake_eight_engine_readiness(monkeypatch):
    import main
    monkeypatch.setenv("LIVE_AUTO_ENGINE_ENSEMBLE_READY", "true")
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    reason = main._auto_live_flags("demo")
    assert reason is not None
    assert "Eight-engine" in reason


def test_auto_live_cycle_never_falls_back_to_traditional_analyzer(tmp_path, monkeypatch):
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "no-fallback.db"))
    monkeypatch.setenv("LIVE_AUTO_ENGINE_ENSEMBLE_READY", "true")
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    monkeypatch.setattr(main, "analyze", lambda *a, **k: (_ for _ in ()).throw(AssertionError("traditional analyzer called")))
    al.set_state(armed="1", account_mode="demo")
    result = main._auto_live_cycle()
    assert result["decision"] == "HALTED"
    assert "Eight-engine" in result["reason"]
def test_approval_mode_cannot_disable_confirmation_before_live_lifecycle_is_ready(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "approval-mode.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "a" * 40)
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    al.set_state(armed="1", account_mode="real", require_trade_approval="1",
                 pending_candidate='{"candidate_id":"real-EURUSD-5m-123-buy"}',
                 pending_candidate_id="real-EURUSD-5m-123-buy")
    response = TestClient(main.app).post("/exness/live/auto/approval-mode",
        headers={"X-Live-Trade-Confirm": "a" * 40},
        json={"require_trade_approval": False})
    assert response.status_code == 423
    assert "healthy account lifecycle reconciliation first" in response.json()["detail"]
    state = al.get_state()
    assert state["require_trade_approval"] == "1"
    assert state["pending_candidate"] == '{"candidate_id":"real-EURUSD-5m-123-buy"}'


def _patch_auto_pipeline(monkeypatch, tmp_path, *, strategy_direction="WAIT"):
    import time
    from types import SimpleNamespace
    import main
    import eight_engine_runtime
    import strategy_engine
    import decision_fusion

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "pipeline.db"))
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    monkeypatch.setattr(eight_engine_runtime, "memory_headroom_mb", lambda: 2048)
    monkeypatch.setattr(main, "ExnessReadOnlyClient", type("FakeClient", (), {
        "from_profile": classmethod(lambda cls, mode: cls())
    }))
    now = int(time.time())
    candles = [SimpleNamespace(timestamp=now - 400 - (511-i)*300,
                               open=1.1, high=1.101, low=1.099, close=1.1)
               for i in range(512)]
    monkeypatch.setattr(main, "_auto_live_candles", lambda *a, **k: candles)
    engine_report = {"complete": True, "engines_expected": 8,
                     "engines_succeeded": 8, "engines": [{}] * 8,
                     "failures": [], "research_direction": "BUY",
                     "median_return_pct": 0.1}
    calls = {"engine": 0}
    def run_engine(*args, **kwargs):
        calls["engine"] += 1
        return engine_report
    monkeypatch.setattr(eight_engine_runtime, "run_eight_engine_ensemble", run_engine)
    strategy_report = {"direction": strategy_direction, "market_regime": "trend",
                       "atr": 0.001, "votes": {"BUY": 4, "SELL": 0},
                       "strategy_signals": [], "agreement_ratio": 1.0, "score": 4}
    monkeypatch.setattr(strategy_engine, "evaluate_strategies", lambda *a, **k: strategy_report)
    consensus = {"direction": strategy_direction, "live_eligible": False,
                 "strategy_agreement_ratio": 1.0, "strategy_score": 4,
                 "blockers": [] if strategy_direction == "BUY" else ["strategy_direction_not_actionable"]}
    monkeypatch.setattr(decision_fusion, "fuse_research_decisions",
                        lambda *a, **k: consensus)
    return main, calls


def test_auto_cycle_runs_all_eight_engines_even_when_strategy_direction_is_wait(tmp_path, monkeypatch):
    main, calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="WAIT")
    al.set_state(armed="1", account_mode="real", instrument="EURUSD", timeframe="5m")
    result = main._auto_live_cycle()
    assert calls["engine"] == 1
    assert result["decision"] == "WAIT"


def test_auto_cycle_preserves_real_account_mode_in_pending_candidate(tmp_path, monkeypatch):
    main, calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    monkeypatch.setattr(main, "_auto_live_prepare_order", lambda *a, **k: {
        "entry": "1.10000", "stop_loss": "1.09850", "take_profit": "1.10200",
        "volume": "0.01", "notional": "1100.00", "account_currency": "USD",
        "risk_reward": 1.33, "status": "pretrade_checks_passed_waiting_for_explicit_approval",
    })
    al.set_state(armed="1", account_mode="real", instrument="EURUSD", timeframe="5m",
                 position_value="1100")
    result = main._auto_live_cycle()
    assert calls["engine"] == 1
    assert result["decision"] == "AWAITING_APPROVAL"
    assert result["candidate"]["account_mode"] == "real"
    pending = al.get_state()["pending_candidate"]
    assert '"account_mode":"real"' in pending


def test_auto_cycle_submits_candidate_only_when_automatic_mode_is_armed_and_gates_pass(tmp_path, monkeypatch):
    import main
    main, calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    submitted = []
    monkeypatch.setattr(main, "_auto_live_prepare_order", lambda *a, **k: {
        "entry": "1.10000", "stop_loss": "1.09850", "take_profit": "1.10200",
        "volume": "0.01", "notional": "1100.00", "account_currency": "USD",
        "risk_reward": 1.33, "status": "pretrade_checks_passed_waiting_for_explicit_approval",
    })
    monkeypatch.setattr(main, "_auto_live_execute_candidate",
                        lambda candidate: submitted.append(candidate.copy()) or {
                            "request_accepted": True, "final_execution_confirmed": False})
    al.set_state(armed="1", account_mode="demo", instrument="EURUSD", timeframe="5m",
                 position_value="1100", require_trade_approval="0")
    result = main._auto_live_cycle()
    assert calls["engine"] == 1
    assert result["decision"] == "ORDER_ACCEPTED"
    assert result["orders_sent"] is True
    assert submitted and submitted[0]["account_mode"] == "demo"
    assert al.get_state()["pending_candidate"] == ""
    assert al.get_state()["orders_sent"] == "1"


def test_automatic_mode_can_be_enabled_after_fresh_healthy_demo_lifecycle(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto-demo-mode.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "m" * 40)
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    al.set_state(armed="1", account_mode="demo", lifecycle_status="healthy",
                 lifecycle_last_check_at=datetime.now(timezone.utc).isoformat(),
                 require_trade_approval="1")
    response = TestClient(main.app).post("/exness/live/auto/approval-mode",
        headers={"X-Live-Trade-Confirm": "m" * 40},
        json={"require_trade_approval": False})
    assert response.status_code == 200, response.text
    assert response.json()["next_opportunity_policy"] == "automatic_execution"
    assert al.get_state()["require_trade_approval"] == "0"


def test_auto_execute_helper_revalidates_and_uses_selected_demo_profile(monkeypatch, tmp_path):
    import main
    from types import SimpleNamespace
    monkeypatch.setenv("APP_CONFIG_TOKEN", "d" * 40)
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "helper.db"))
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    al.set_state(armed="1", account_mode="demo", lifecycle_status="healthy")
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    stamp = int(__import__("time").time()) - 310
    monkeypatch.setattr(main, "_auto_live_candles", lambda *a, **k: [
        SimpleNamespace(timestamp=stamp, open=1.1, high=1.101, low=1.099, close=1.1)
    ])
    monkeypatch.setattr(main, "_auto_live_prepare_order", lambda *a, **k: {
        "volume": "0.01", "stop_loss": "1.09850", "take_profit": "1.10200"})
    captured = {}
    monkeypatch.setattr(main, "exness_live_open_position",
                        lambda order, mode, token: captured.update(mode=mode, token=token,
                            instrument=order.instrument, side=order.side) or {"request_accepted": True})
    candidate = {"account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m",
                 "candle_timestamp": stamp, "direction": "BUY", "idempotency_key": "tsl-auto-demo-001"}
    result = main._auto_live_execute_candidate(candidate)
    assert result["request_accepted"] is True
    assert captured == {"mode": "demo", "token": "d" * 40, "instrument": "EURUSD", "side": "buy"}


def test_strategy_exit_is_disabled_by_default(monkeypatch):
    import main
    monkeypatch.delenv("LIVE_AUTO_STRATEGY_EXITS_ENABLED", raising=False)
    result = main._auto_live_strategy_exit_cycle("demo", {"armed": "1", "research_only": "0"})
    assert result == {"status": "disabled"}


def test_strategy_exit_closes_only_on_fresh_opposite_full_consensus(monkeypatch, tmp_path):
    import time
    from types import SimpleNamespace
    import main
    import eight_engine_runtime
    import strategy_engine
    import decision_fusion

    monkeypatch.setenv("LIVE_AUTO_STRATEGY_EXITS_ENABLED", "true")
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "auto-exit.db"))
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "live-exit.db"))
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    monkeypatch.setattr(eight_engine_runtime, "memory_headroom_mb", lambda: 2048)
    monkeypatch.setattr(eight_engine_runtime, "run_eight_engine_ensemble",
                        lambda *a, **k: {"complete": True, "engines_expected": 8, "engines_succeeded": 8, "engines": [{}] * 8, "failures": []})
    monkeypatch.setattr(strategy_engine, "evaluate_strategies", lambda *a, **k: {"direction": "SELL"})
    monkeypatch.setattr(decision_fusion, "fuse_research_decisions",
                        lambda *a, **k: {"direction": "SELL"})
    now = int(time.time())
    candles = [SimpleNamespace(timestamp=now - 310 - (511-i)*300,
                               open=1.1, high=1.101, low=1.099, close=1.1)
               for i in range(512)]
    monkeypatch.setattr(main, "_auto_live_candles", lambda *a, **k: candles)
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
        def read_snapshot(self):
            return {"positions": [{"position_id": "777", "instrument": "EURUSD",
                                   "direction": "buy", "volume": "0.01"}]}
    closed = []
    class FakeLiveClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
        def close_position(self, position_id, request_id):
            closed.append((position_id, request_id))
            return {"operation_id": "9001", "status": "accepted"}
    monkeypatch.setattr(main, "ExnessReadOnlyClient", FakeReadClient)
    monkeypatch.setattr(main, "ExnessLiveClient", FakeLiveClient)
    state = {"armed": "1", "research_only": "0", "account_mode": "demo",
             "timeframe": "5m", "lifecycle_status": "healthy",
             "exit_candle_cursors": "{}"}
    result = main._auto_live_strategy_exit_cycle("demo", state)
    assert result["status"] == "accepted"
    assert result["reason"] == "opposite_eight_engine_strategy_consensus"
    assert closed == [("777", f"autoexit-777-{candles[-1].timestamp}")]
    from live_execution_store import recent_requests
    row = next(x for x in recent_requests(10) if x["action"] == "close")
    assert row["status"] == "accepted"
    assert row["operation_id"] == "9001"


def test_lifecycle_force_checks_unarmed_configured_account_and_keeps_account_states_separate(monkeypatch, tmp_path):
    import main
    import auto_live
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "lifecycle-state.db"))
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "lifecycle-journal.db"))
    auto_live.set_state(account_mode="real", lifecycle_status="not_checked")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=200: [])
    class FakeReadClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
        def read_snapshot(self):
            return {"positions": [], "orders": []}
    monkeypatch.setattr(main.ExnessReadOnlyClient, "from_profile", FakeReadClient.from_profile)
    result = main._reconcile_live_lifecycle("demo", force=True)
    assert result["status"] == "healthy"
    state = auto_live.get_state()
    assert state["lifecycle_demo_status"] == "healthy"
    assert state["lifecycle_demo_positions_count"] == "0"
    assert state["lifecycle_status"] == "not_checked"


def test_unarmed_account_lifecycle_failure_does_not_halt_other_selected_account(monkeypatch, tmp_path):
    import pytest
    import main
    import auto_live
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "separate-state.db"))
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "separate-journal.db"))
    auto_live.set_state(armed="1", account_mode="real", lifecycle_status="healthy")
    monkeypatch.setattr(main, "unresolved_requests", lambda limit=200: [])
    halted = []
    monkeypatch.setattr(auto_live, "halt", lambda reason: halted.append(reason))
    class FakeDemoClient:
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
        def read_snapshot(self):
            return {"positions": [{"position_id": "123", "open_price": "1.1",
                                   "direction": "buy", "instrument": "EURUSD",
                                   "volume": "0.01"}], "orders": []}
    monkeypatch.setattr(main.ExnessReadOnlyClient, "from_profile", FakeDemoClient.from_profile)
    with pytest.raises(ValueError, match="open_position_missing_broker_side_sl_tp"):
        main._reconcile_live_lifecycle("demo", force=True)
    assert halted == []
    state = auto_live.get_state()
    assert state["lifecycle_demo_status"] == "degraded"
    assert state["lifecycle_status"] == "healthy"
    assert state["armed"] == "1"
    assert state["account_mode"] == "real"
