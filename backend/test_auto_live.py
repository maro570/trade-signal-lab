import json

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

def test_backend_restart_disarms_engine_and_clears_pending_candidate(tmp_path, monkeypatch):
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "restart.db"))
    al.select_account("real")
    al.set_state(
        armed="1",
        pending_candidate="stale-candidate",
        pending_candidate_id="real-EURUSD-5m-123-BUY", pending_expires_at="9999999999",
    )
    main._fail_closed_after_backend_restart()
    state = al.get_state()
    assert state["armed"] == "0"
    assert state["halted_reason"] == "backend_restart_requires_manual_rearm"
    assert state["pending_candidate"] == ""
    assert state["pending_candidate_id"] == ""
    assert state["pending_expires_at"] == "0"


def test_notional_conversion_uses_contract_size_and_rounds_down():
    conditions = {
        "quote_currency": "USD", "contract_size": "100000",
        "volume_min": "0.01", "volume_max": "200", "volume_step": "0.01",
    }
    lots, notional = al.volume_for_notional("1100", "1.10000", conditions, "USD")
    assert lots == "0.01"
    assert notional == "1100.00"


def test_notional_conversion_still_fails_closed_on_the_currency_gate():
    conditions = {
        "quote_currency": "JPY", "contract_size": "100000",
        "volume_min": "0.01", "volume_max": "200", "volume_step": "0.01",
    }
    import pytest
    with pytest.raises(ValueError, match="currency_conversion"):
        al.volume_for_notional("1000", "150", conditions, "USD")


def _usd_conditions(volume_min="0.01", volume_max="200"):
    return {
        "quote_currency": "USD", "contract_size": "100000",
        "volume_min": volume_min, "volume_max": volume_max, "volume_step": "0.01",
    }


def test_position_value_below_the_minimum_is_clamped_up_and_reports_the_real_notional():
    sized = al.size_position("10", "1.1", _usd_conditions(), "USD", hard_cap="0.10")
    assert sized["volume"] == "0.01"
    assert sized["notional"] == "1100.00"
    assert sized["requested_notional"] == "10.00"
    assert sized["clamped"] == "minimum"


def test_position_value_inside_the_band_is_used_as_asked():
    sized = al.size_position("1100", "1.10000", _usd_conditions(), "USD", hard_cap="0.10")
    assert sized["volume"] == "0.01"
    assert sized["clamped"] == "none"


def test_position_value_above_the_cap_is_clamped_down_to_the_cap():
    sized = al.size_position("50000", "1.1", _usd_conditions(), "USD", hard_cap="0.10")
    assert sized["volume"] == "0.1"
    assert sized["clamped"] == "cap"
    assert sized["volume_cap"] == "0.1"


def test_one_global_value_reaches_every_usd_symbol_once_the_cap_allows_it():
    """The reason for the clamp: one target value has to work across the curated list."""
    symbols = {
        "EURUSD": ("1.1000", "100000"),
        "NZDUSD": ("0.5900", "100000"),
        "XAUUSD": ("4000", "100"),
        "XAGUSD": ("50", "5000"),
    }
    for name, (price, contract) in symbols.items():
        conditions = {"quote_currency": "USD", "contract_size": contract,
                      "volume_min": "0.01", "volume_max": "200", "volume_step": "0.01"}
        sized = al.size_position("5000", price, conditions, "USD", hard_cap="0.10")
        assert float(sized["volume"]) >= 0.01, name
        assert float(sized["volume"]) <= 0.10, name
        assert sized["clamped"] in {"none", "minimum", "cap"}, name


def test_a_symbol_whose_minimum_lot_exceeds_the_cap_is_still_refused():
    import pytest
    conditions = _usd_conditions(volume_min="0.50")
    with pytest.raises(ValueError, match="minimum_volume_exceeds_configured_cap"):
        al.size_position("5000", "1.1", conditions, "USD", hard_cap="0.10")


def test_trade_approval_defaults_to_on(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "approval.db"))
    assert al.get_state()["require_trade_approval"] == "1"
    al.set_state(require_trade_approval="0")
    assert al.get_state()["require_trade_approval"] == "0"

def test_demo_research_start_is_read_only_and_accepts_4h_without_live_gates(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "research.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "r" * 40)
    monkeypatch.delenv("LIVE_TRADING_DEMO_ENABLED", raising=False)
    monkeypatch.delenv("LIVE_AUTO_DEMO_ENABLED", raising=False)
    monkeypatch.delenv("LIVE_AUTO_ENGINE_ENSEMBLE_READY", raising=False)
    monkeypatch.setattr(main, "exness_profile_status",
                        lambda: {"demo": {"configured": True}, "real": {"configured": False}})
    response = TestClient(main.app).post(
        "/exness/live/auto/research/start",
        headers={"X-Admin-Token": "r" * 40},
        json={"account_mode": "demo", "instrument": "EURUSD", "timeframe": "1h", "confirm": True},
    )
    assert response.status_code == 200
    state = al.get_state()
    assert state["armed"] == "1"
    assert state["research_only"] == "1"
    assert state["account_mode"] == "demo"
    assert state["timeframe"] == "1h"
    assert state["orders_sent"] == "0"
    client = TestClient(main.app)
    pending = client.get("/exness/live/auto/pending")
    assert pending.status_code == 200
    assert pending.json()["pending"] is False
    assert pending.json()["research_only"] is True
    approval = client.post(
        "/exness/live/auto/approve",
        headers={"X-Live-Trade-Confirm": "r" * 40},
        json={"candidate_id": "research-candidate-0001", "account_mode": "demo", "confirm": True},
    )
    assert approval.status_code == 423
    assert "Research-only" in approval.json()["detail"]
    assert al.get_state()["orders_sent"] == "0"


def test_auto_live_start_demo_falls_back_to_read_only_when_ensemble_is_not_approved(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "start.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "z" * 40)
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}, "real": {"configured": False}})
    client = TestClient(main.app)
    response = client.post("/exness/live/auto/start", json={"account_mode": "demo", "confirm": True},
                           headers={"X-Live-Trade-Confirm": "z" * 40})
    assert response.status_code == 200
    assert response.json()["armed"] is True
    assert response.json()["research_only"] is True
    assert "read-only research" in response.json()["start_notice"]
    pending = client.get("/exness/live/auto/pending")
    assert pending.json()["pending"] is False
    approval = client.post("/exness/live/auto/approve",
        headers={"X-Live-Trade-Confirm": "z" * 40},
        json={"candidate_id": "demo-research-candidate", "account_mode": "demo", "confirm": True})
    assert approval.status_code == 423
    assert al.get_state()["orders_sent"] == "0"


def test_auto_live_start_demo_falls_back_to_research_when_ensemble_is_not_ready(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "demo-start.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "d" * 40)
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    monkeypatch.setenv("LIVE_AUTO_ENGINE_ENSEMBLE_READY", "false")
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}, "real": {"configured": False}})
    response = TestClient(main.app).post("/exness/live/auto/start",
        headers={"X-Live-Trade-Confirm": "d" * 40},
        json={"account_mode": "demo", "instrument": "EURUSD", "timeframe": "5m", "confirm": True})
    assert response.status_code == 200
    assert response.json()["research_only"] is True
    assert response.json()["armed"] is True
    assert al.get_state()["orders_sent"] == "0"
def test_auto_live_real_start_is_blocked_until_ensemble_is_approved(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "real-start.db"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "z" * 40)
    monkeypatch.setenv("LIVE_TRADING_REAL_ENABLED", "true")
    monkeypatch.setenv("LIVE_AUTO_REAL_ENABLED", "true")
    monkeypatch.setenv("LIVE_AUTO_ENGINE_ENSEMBLE_READY", "false")
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": False}, "real": {"configured": True}})
    response = TestClient(main.app).post("/exness/live/auto/start", json={"account_mode": "real", "confirm": True},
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
    al.select_account("real")
    al.set_state(armed="1", require_trade_approval="1",
                 pending_candidate='{"candidate_id":"real-EURUSD-5m-123-buy"}',
                 pending_candidate_id="real-EURUSD-5m-123-buy")
    response = TestClient(main.app).post("/exness/live/auto/approval-mode",
        headers={"X-Live-Trade-Confirm": "a" * 40},
        json={"require_trade_approval": False, "account_mode": "demo", "confirm": True})
    assert response.status_code == 423
    assert "healthy account lifecycle reconciliation first" in response.json()["detail"]
    state = al.get_state()
    assert state["require_trade_approval"] == "1"
    assert state["pending_candidate"] == '{"candidate_id":"real-EURUSD-5m-123-buy"}'


def _patch_auto_pipeline(monkeypatch, tmp_path, *, strategy_direction="BUY"):
    import candle_cache
    candle_cache.reset_shared()
    import time
    from types import SimpleNamespace
    import main
    import eight_engine_runtime
    import strategy_engine
    import decision_fusion

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "pipeline.db"))
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    # An unavailable veto now abstains, and these tests are about the pipeline, not the veto:
    # give them a provider that answers approve so the submission path is what is measured.
    import trade_veto
    monkeypatch.setattr(trade_veto, "evaluate_candidate", lambda *a, **k: {
        "verdict": "approve", "reason": "", "provider": "test", "status": "ok", "attempts": []})
    monkeypatch.setattr(eight_engine_runtime, "memory_headroom_mb", lambda: 2048)
    monkeypatch.setattr(main, "ExnessReadOnlyClient", type("FakeClient", (), {
        "from_profile": classmethod(lambda cls, mode: cls())
    }))
    now = int(time.time())
    candles = [SimpleNamespace(timestamp=now - 400 - (511-i)*300,
                               open=1.1, high=1.101, low=1.099, close=1.1)
               for i in range(512)]
    monkeypatch.setattr(main, "_auto_live_candles", lambda *a, **k: candles)
    engine_ids = (
        "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
        "toto_2_22m", "toto_2_4m", "tirex", "flowstate_r1",
    )
    engine_report = {"complete": True, "engines_expected": 8,
                     "engines_succeeded": 8, "minimum_active_engines": 8,
                     "active_engine_ids": list(engine_ids),
                     "engines": [{"engine_id": item} for item in engine_ids],
                     "failures": [], "research_direction": "BUY",
                     "median_return_pct": 0.1}
    calls = {"engine": 0}
    def run_engine(*args, **kwargs):
        calls["engine"] += 1
        calls["engine_config"] = kwargs.get("engine_config")
        calls["account_mode"] = kwargs.get("engine_config", {}).get("account_mode")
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


def test_auto_cycle_runs_the_ensemble_when_a_strategy_took_a_side(tmp_path, monkeypatch):
    main, calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    al.select_account("real")
    al.set_state(armed="1", instrument="EURUSD", timeframe="5m")
    result = main._auto_live_cycle()
    assert calls["engine"] == 1
    assert result["decision"] == "WAIT"


def test_a_slot_with_no_strategy_direction_is_evaluated_without_the_ensemble(tmp_path, monkeypatch):
    """A WAIT direction blocks fusion, so the ensemble cannot produce a candidate here.

    The slot is still an evaluation: it advances the candle cursor and increments the
    no-signal counter, so "nothing was there" stays distinguishable from "we stopped
    looking".
    """
    main, calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="WAIT")
    # One WAIT slot in twenty is deliberately re-run through the ensemble so the
    # calibration journal keeps filling. Which slot falls in that share is decided by a
    # hash of the slot and the candle timestamp, and these fixtures stamp their candles
    # from the wall clock, so without pinning the sampler this test fails about one run
    # in twenty for a reason that has nothing to do with the pre-filter.
    import scan_scheduler
    monkeypatch.setattr(scan_scheduler, "wait_sample_decision",
                        lambda *a, **k: {"sample": False, "rate": 0.0, "fraction": None})
    al.select_account("real")
    al.set_state(armed="1", instrument="EURUSD", timeframe="5m")
    result = main._auto_live_cycle()
    assert calls["engine"] == 0
    assert result["decision"] == "WAIT"
    assert "evaluated_no_strategy_signal" in str(result.get("reason", ""))


def test_a_sampled_wait_slot_runs_the_ensemble_for_the_journal_only(tmp_path, monkeypatch):
    """The twentieth-of-the-cost pass records a forecast and never becomes a candidate."""
    main, calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="WAIT")
    import scan_scheduler
    monkeypatch.setattr(scan_scheduler, "wait_sample_decision",
                        lambda *a, **k: {"sample": True, "rate": 0.05, "fraction": 0.01})
    al.select_account("real")
    al.set_state(armed="1", instrument="EURUSD", timeframe="5m")
    result = main._auto_live_cycle()
    assert calls["engine"] == 1
    assert result["decision"] == "WAIT"
    assert not result.get("candidate")
    assert al.get_state().get("pending_candidate") in (None, "")
    assert int(al.get_state().get("scan_wait_forecast_sampled", "0")) == 1


def test_auto_cycle_passes_selected_account_engine_weights_to_ensemble(tmp_path, monkeypatch):
    main, calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    engine_ids = (
        "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
        "toto_2_22m", "toto_2_4m", "tirex", "flowstate_r1",
    )
    config = {"revision": 17, "account_mode": "real",
        "global": {"minimum_active_engines": 8, "maximum_dispersion_pct": 2.0},
        "engines": {key: {"enabled": True, "weight": 1.25, "timeframes": ["5m"]}
                    for key in engine_ids}}
    monkeypatch.setattr(main.engine_config_store, "get_config", lambda: config)
    al.select_account("real")
    al.set_state(armed="1", instrument="EURUSD", timeframe="5m")
    result = main._auto_live_cycle()
    assert calls["engine"] == 1
    assert calls.get("engine_config") is config
    assert calls["account_mode"] == "real"
    assert result["decision"] == "WAIT"


def test_auto_cycle_preserves_real_account_mode_in_pending_candidate(tmp_path, monkeypatch):
    main, calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    monkeypatch.setattr(main, "_auto_live_prepare_order", lambda *a, **k: {
        "entry": "1.10000", "stop_loss": "1.09850", "take_profit": "1.10200",
        "volume": "0.01", "notional": "1100.00", "account_currency": "USD",
        "risk_reward": 1.33, "status": "pretrade_checks_passed_waiting_for_explicit_approval",
    })
    al.select_account("real")
    al.set_state(armed="1", instrument="EURUSD", timeframe="5m",
                 position_value="1100")
    result = main._auto_live_cycle()
    assert calls["engine"] == 1
    assert result["decision"] == "AWAITING_APPROVAL"
    assert result["candidate"]["account_mode"] == "real"
    pending = al.get_state()["pending_candidate"]
    assert '"account_mode":"real"' in pending


def test_auto_cycle_submits_candidate_only_when_automatic_mode_is_armed_and_gates_pass(tmp_path, monkeypatch):
    import main
    monkeypatch.setenv("LIVE_AUTO_UNATTENDED_ORDERS_ENABLED", "true")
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
    monkeypatch.setenv("LIVE_AUTO_UNATTENDED_ORDERS_ENABLED", "true")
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
        json={"require_trade_approval": False, "account_mode": "demo", "confirm": True})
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


def test_opposite_signal_exit_is_disabled_by_default(monkeypatch):
    import main
    monkeypatch.delenv("LIVE_AUTO_EXIT_ON_OPPOSITE_SIGNAL", raising=False)
    class NoSnapshot:
        def read_snapshot(self):
            raise AssertionError("disabled exit policy must not query or mutate broker state")
    assert main._auto_live_close_opposite_position(
        NoSnapshot(), "demo", "EURUSD", "5m", 123,
        {"direction": "SELL", "live_eligible": True}) is None


def test_opposite_signal_exit_requires_live_eligible_calibrated_consensus(monkeypatch):
    import main
    monkeypatch.setenv("LIVE_AUTO_EXIT_ON_OPPOSITE_SIGNAL", "true")
    class NoSnapshot:
        def read_snapshot(self):
            raise AssertionError("ineligible consensus must not query broker positions")
    assert main._auto_live_close_opposite_position(
        NoSnapshot(), "demo", "EURUSD", "5m", 123,
        {"direction": "SELL", "live_eligible": False}) is None
    assert main._auto_live_close_opposite_position(
        NoSnapshot(), "demo", "EURUSD", "5m", 123,
        {"direction": "SELL", "live_eligible": True}, research_only=True) is None


def test_opposite_signal_exit_closes_only_opposite_position_after_healthy_reconciliation(monkeypatch, tmp_path):
    import main
    from live_execution_store import recent_requests
    monkeypatch.setenv("LIVE_AUTO_EXIT_ON_OPPOSITE_SIGNAL", "true")
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "exit.sqlite3"))
    monkeypatch.setenv("APP_CONFIG_TOKEN", "not-used-by-close-helper-" + "x" * 32)
    monkeypatch.setattr(main, "_reconcile_live_lifecycle", lambda mode: {
        "status": "healthy", "positions": 1, "account_mode": mode})
    class ReadClient:
        account_id = "123456"
        def read_snapshot(self):
            return {"positions": [{"position_id": "9001", "instrument": "EURUSD",
                "direction": "buy", "volume": "0.01"}]}
    class LiveClient:
        account_id = "123456"
        @classmethod
        def from_profile(cls, mode):
            assert mode == "demo"
            return cls()
        def read_account(self):
            return {"account_id": "123456", "settings": {"trade_mode": "enabled"}}
        def close_position(self, position_id, request_id):
            assert position_id == "9001"
            assert request_id == "tsl-exit-demo-9001-1700000000"
            return {"operation_id": "7654321", "status": "accepted"}
    monkeypatch.setattr(main, "ExnessLiveClient", LiveClient)
    result = main._auto_live_close_opposite_position(
        ReadClient(), "demo", "EURUSD", "5m", 1700000000,
        {"direction": "SELL", "live_eligible": True})
    assert result["decision"] == "EXIT_REQUEST_ACCEPTED"
    assert result["final_close_confirmed"] is False
    row = next(row for row in recent_requests(10)
               if row["idempotency_key"] == "demo:tsl-exit-demo-9001-1700000000")
    assert row["action"] == "close"
    assert row["status"] == "accepted"
    assert row["operation_id"] == "7654321"


def test_opposite_signal_exit_never_closes_same_direction_position(monkeypatch):
    import main
    monkeypatch.setenv("LIVE_AUTO_EXIT_ON_OPPOSITE_SIGNAL", "true")
    class ReadClient:
        def read_snapshot(self):
            return {"positions": [{"position_id": "9001", "instrument": "EURUSD",
                "direction": "sell", "volume": "0.01"}]}
    assert main._auto_live_close_opposite_position(
        ReadClient(), "demo", "EURUSD", "5m", 123,
        {"direction": "SELL", "live_eligible": True}) is None


def test_lifecycle_force_checks_unarmed_configured_account_and_keeps_account_states_separate(monkeypatch, tmp_path):
    import main
    import auto_live
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}, "real": {"configured": True}})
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
    demo_state = auto_live.get_state("demo")
    real_state = auto_live.get_state("real")
    assert demo_state["lifecycle_status"] == "healthy"
    assert demo_state["lifecycle_positions_count"] == "0"
    assert real_state["lifecycle_status"] == "not_checked"


def test_unarmed_account_lifecycle_failure_does_not_halt_other_selected_account(monkeypatch, tmp_path):
    import pytest
    import main
    import auto_live
    monkeypatch.setattr(main, "exness_profile_status", lambda: {"demo": {"configured": True}, "real": {"configured": True}})
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "separate-state.db"))
    monkeypatch.setenv("TSL_LIVE_JOURNAL_PATH", str(tmp_path / "separate-journal.db"))
    auto_live.select_account("real")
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
    demo_state = auto_live.get_state("demo")
    real_state = auto_live.get_state("real")
    assert demo_state["lifecycle_status"] == "degraded"
    assert real_state["lifecycle_status"] == "healthy"
    assert real_state["armed"] == "1"
    assert auto_live.active_account() == "real"


def test_market_data_cooldown_state_persists(tmp_path, monkeypatch):
    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "cooldown.db"))
    assert al.get_state()["market_data_cooldown_until"] == "0"
    al.set_state(market_data_cooldown_until="1790000120")
    assert al.get_state()["market_data_cooldown_until"] == "1790000120"


def test_auto_live_waits_without_requerying_exness_during_rate_limit_cooldown(tmp_path, monkeypatch):
    import main

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "rate-limit.db"))
    now = 1_800_000_000
    monkeypatch.setattr(main.time, "time", lambda: now)
    al.set_state(armed="1", account_mode="demo", market_data_cooldown_until=str(now + 120))

    def should_not_call_exness(*args, **kwargs):
        raise AssertionError("Exness must not be queried during cooldown")

    monkeypatch.setattr(main.ExnessReadOnlyClient, "from_profile", should_not_call_exness)
    result = main._auto_live_cycle()
    assert result["decision"] == "WAIT"
    assert result["reason"] == "exness_market_data_cooldown_active"
    assert result["retry_after_seconds"] == 120
    assert result["orders_sent"] is False


def test_incomplete_eight_engine_batch_does_not_advance_candle_cursor(tmp_path, monkeypatch):
    import eight_engine_runtime
    main, calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    monkeypatch.setattr(eight_engine_runtime, "run_eight_engine_ensemble", lambda *a, **k: {
        "complete": False, "engines_expected": 8, "engines_succeeded": 7,
        "engines": [{}] * 7,
        "failures": [{"engine_id": "chronos_2", "error": "memory_budget_blocked"}],
        "research_direction": "WAIT",
    })
    al.set_state(armed="1", account_mode="demo", instrument="EURUSD", timeframe="5m",
                 last_candle_ts="0", scan_all="0")
    result = main._auto_live_cycle()
    assert result["decision"] == "WAIT"
    assert "eight_engine_ensemble_incomplete" in result["reason"]
    assert al.get_state()["last_candle_ts"] == "0"
    assert al.get_state()["orders_sent"] == "0"


def test_auto_live_candles_excludes_forming_bar_and_requires_fresh_closed_history(monkeypatch):
    import main, time
    from datetime import datetime, timezone
    interval = 300
    now = int(time.time())
    last_closed_open = (now // interval) * interval - interval
    first_open = last_closed_open - 511 * interval
    rows = []
    for index in range(513):
        stamp = first_open + index * interval
        price = 1.1 + index * 0.00001
        rows.append({"time": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
            "open": price, "high": price + 0.0001, "low": price - 0.0001,
            "close": price + 0.00002, "volume": 10})
    class FakeClient:
        def read_candles(self, instrument, timeframe, start, count, price_type):
            assert timeframe == "M5" and count == 513 and price_type == "bid"
            return {"candles": rows}
    result = main._auto_live_candles(FakeClient(), "EURUSD", "5m", 512)
    assert len(result) == 512
    assert result[-1].timestamp == last_closed_open
    assert result[-1].timestamp + interval <= now


def test_auto_live_candles_blocks_stale_or_recently_gapped_series():
    import main, time
    from datetime import datetime, timezone
    interval = 300
    now = int(time.time())
    last_closed_open = (now // interval) * interval - interval
    first_open = last_closed_open - 512 * interval
    rows = []
    for index in range(513):
        stamp = first_open + index * interval
        if index >= 511:
            stamp += interval
        price = 1.1 + index * 0.00001
        rows.append({"time": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
            "open": price, "high": price + 0.0001, "low": price - 0.0001,
            "close": price + 0.00002})
    class FakeClient:
        def read_candles(self, *args): return {"candles": rows}
    with pytest.raises(ValueError, match="recent_candle_gap"):
        main._auto_live_candles(FakeClient(), "EURUSD", "5m", 512)



def test_rearming_clears_stale_pending_candidate_but_preserves_learning_progress(tmp_path, monkeypatch):
    import main

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "rearm-candidate.db"))
    al.select_account("demo")
    al.set_state(
        account_mode="demo",
        instrument="EURUSD",
        timeframe="5m",
        scan_all="1",
        scan_cursor="23",
        scan_candle_cursors='{"EURUSD|5m":12345}',
        pending_candidate='{"candidate_id":"old-EURUSD-5m"}',
        pending_candidate_id="old-EURUSD-5m",
        pending_expires_at="9999999999",
        orders_sent="4",
    )

    resume = main._auto_live_resume_fields("demo", "GBPUSD", "15m", False)

    assert resume["pending_candidate"] == ""
    assert resume["pending_candidate_id"] == ""
    assert resume["pending_expires_at"] == "0"
    assert resume["scan_cursor"] == "0"
    # Durable progress/evidence counters are not reset by starting a new session.
    assert resume["orders_sent"] == "4"


def test_incomplete_eight_engine_batch_is_not_written_to_calibration_journal(tmp_path, monkeypatch):
    import main
    import eight_engine_runtime
    import forecast_monitor

    _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    incomplete = {
        "complete": False,
        "engines_expected": 8,
        "engines_succeeded": 7,
        "minimum_active_engines": 8,
        "active_engine_ids": ["chronos_2"],
        "engines": [{"engine_id": "chronos_2"}],
        "failures": [{"engine_id": "tirex", "error": "memory_guard"}],
        "research_direction": "BUY",
    }
    monkeypatch.setattr(eight_engine_runtime, "run_eight_engine_ensemble",
                        lambda *args, **kwargs: incomplete)
    journal_calls = []
    monkeypatch.setattr(forecast_monitor, "record_engine_ensemble_forecasts",
                        lambda **kwargs: journal_calls.append(kwargs) or {"recorded": 1})
    al.select_account("demo")
    al.set_state(armed="1", instrument="EURUSD", timeframe="5m")

    result = main._auto_live_cycle()

    assert result["decision"] == "WAIT"
    assert "eight_engine_ensemble_incomplete" in result["reason"]
    assert journal_calls == []

def test_configured_live_volume_cap_rejects_malformed_or_nonpositive_values(monkeypatch):
    import main
    import pytest

    for raw in ("abc", "NaN", "Infinity", "0", "-0.01"):
        monkeypatch.setenv("LIVE_TRADING_MAX_VOLUME", raw)
        with pytest.raises(ValueError, match="configured_volume_cap_invalid"):
            main._configured_live_volume_cap("demo")

    # A shared value can only lower a mode's cap, never raise it.
    monkeypatch.setenv("LIVE_TRADING_MAX_VOLUME", "0.02")
    assert str(main._configured_live_volume_cap("demo")) == "0.02"
    assert str(main._configured_live_volume_cap("real")) == "0.01"


def test_the_caps_are_separate_per_account(monkeypatch):
    import main

    monkeypatch.delenv("LIVE_TRADING_MAX_VOLUME", raising=False)
    monkeypatch.delenv("LIVE_TRADING_MAX_VOLUME_DEMO", raising=False)
    monkeypatch.delenv("LIVE_TRADING_MAX_VOLUME_REAL", raising=False)
    assert str(main._configured_live_volume_cap("demo")) == "0.10"
    assert str(main._configured_live_volume_cap("real")) == "0.01"

    # Raising the demo cap leaves the real cap where it was.
    monkeypatch.setenv("LIVE_TRADING_MAX_VOLUME_DEMO", "0.20")
    assert str(main._configured_live_volume_cap("demo")) == "0.20"
    assert str(main._configured_live_volume_cap("real")) == "0.01"

    # An unknown mode is treated as real.
    assert str(main._configured_live_volume_cap("nonsense")) == "0.01"

def test_multiple_positions_refusal_does_not_pin_all_assets_scanner(tmp_path, monkeypatch):
    import main
    import forecast_monitor
    import strategy_forward_monitor

    main, _ = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    import time
    from types import SimpleNamespace
    now = int(time.time())
    last_closed = (now // 300) * 300 - 300
    fresh_candles = [
        SimpleNamespace(timestamp=last_closed - 511 * 300 + index * 300,
                        open=1.1, high=1.101, low=1.099, close=1.1)
        for index in range(512)
    ]
    monkeypatch.setattr(main, "_auto_live_candles", lambda *a, **k: fresh_candles)
    monkeypatch.setattr(main, "_auto_scan_universe", lambda *a, **k: ["EURUSD", "GBPUSD"])
    monkeypatch.setattr(main, "_auto_scan_pairs", lambda universe: [("EURUSD", "5m"), ("GBPUSD", "5m")])
    monkeypatch.setattr(forecast_monitor, "record_engine_ensemble_forecasts",
                        lambda **kwargs: {"recorded": 0})
    monkeypatch.setattr(strategy_forward_monitor, "record_and_resolve",
                        lambda **kwargs: {"recorded": 0})
    def refuse_ambiguous_close(*args, **kwargs):
        raise ValueError("exit_refused_multiple_positions_for_instrument")
    monkeypatch.setattr(main, "_auto_live_close_opposite_position", refuse_ambiguous_close)

    al.select_account("demo")
    al.set_state(armed="1", account_mode="demo", instrument="EURUSD",
                 timeframe="5m", scan_all="1", scan_cursor="0",
                 scan_processed="0", orders_sent="0")

    result = main._auto_live_cycle()
    state = al.get_state()

    assert result["decision"] == "WAIT"
    assert result["reason"] == "opposite_signal_exit_refused_multiple_positions"
    assert state["scan_cursor"] == "1"
    assert state["scan_processed"] == "1"
    assert state["orders_sent"] == "0"


def test_live_status_reports_account_scoped_execution_blockers(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: f"{mode}-readiness-blocker")
    payload = TestClient(main.app).get("/exness/live/status").json()
    assert payload["automatic_execution_blocker_by_account"] == {
        "demo": "demo-readiness-blocker",
        "real": "real-readiness-blocker",
    }
    # The status is a measurement now: nothing has run yet on a fresh install, so it
    # says so and names no reason instead of publishing a fixed placeholder string.
    assert payload["daily_loss_guard_verified"] is False
    assert payload["daily_loss_guard_status"] == "never_run"
    assert payload["daily_loss_guard_detail"]["last_success_at"] == ""


def _cycle_candles(last_open, interval, count=512):
    from types import SimpleNamespace
    return [SimpleNamespace(timestamp=last_open - (count - 1 - i) * interval,
                            open=1.1, high=1.101, low=1.099, close=1.1)
            for i in range(count)]


def test_auto_cycle_accepts_a_feed_the_fetch_just_accepted(tmp_path, monkeypatch):
    import time
    main, calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    # 5m: the newest closed bar opened 1195 seconds ago, which is 895 seconds after
    # its close, just inside the fetch's three-interval lag allowance. The gate sits
    # behind the fetch, so it must not refuse what the fetch has just accepted.
    candles = _cycle_candles(int(time.time()) - 1195, 300)
    monkeypatch.setattr(main, "_auto_live_candles", lambda *a, **k: candles)
    al.select_account("real")
    al.set_state(armed="1", instrument="EURUSD", timeframe="5m")

    result = main._auto_live_cycle()

    assert result.get("reason") != "market_data_stale"
    assert calls["engine"] == 1


def test_auto_cycle_still_refuses_a_dead_feed(tmp_path, monkeypatch):
    import time
    import candle_cache
    candle_cache.reset_shared()
    main, calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    # The newest closed bar opened four intervals ago: the feed has stopped. The candle
    # cache can mask a dead feed for at most one interval, so this starts from a cold cache.
    candles = _cycle_candles(int(time.time()) - 1201, 300)
    monkeypatch.setattr(main, "_auto_live_candles", lambda *a, **k: candles)
    al.select_account("real")
    al.set_state(armed="1", instrument="EURUSD", timeframe="5m")

    result = main._auto_live_cycle()

    assert result["decision"] == "WAIT"
    assert result["reason"] == "market_data_stale"
    assert calls["engine"] == 0


def _patch_scan_slot_cycle(monkeypatch, tmp_path):
    """Just enough of the cycle to reach the scan slot decision."""
    # These tests walk the sweep's cursor arithmetic, which was written against four frames.
    # They pin the frame set explicitly so the default set can change without moving them;
    # the frame set itself is covered in test_scan_timeframes.py.
    monkeypatch.setenv("LIVE_AUTO_SCAN_TIMEFRAMES", "1m,5m,15m,1h")
    import main
    import eight_engine_runtime

    monkeypatch.setenv("TSL_AUTO_LIVE_DB_PATH", str(tmp_path / "scan-slot.db"))
    monkeypatch.setattr(main, "_auto_live_flags", lambda mode: None)
    monkeypatch.setattr(main, "_verify_daily_loss_when_due", lambda client, mode: None)
    monkeypatch.setattr(main, "ExnessReadOnlyClient", type("FakeClient", (), {
        "from_profile": classmethod(lambda cls, mode: cls())}))
    monkeypatch.setattr(main, "_auto_scan_universe", lambda client, mode: ["EURUSD"])
    monkeypatch.setattr(eight_engine_runtime, "memory_headroom_mb", lambda: 2048)
    fetches = []
    monkeypatch.setattr(main, "_auto_live_candles", lambda *a, **k: fetches.append((a, k)) or [])
    return main, fetches


def test_a_scan_slot_that_cannot_have_a_new_candle_skips_before_the_fetch(tmp_path, monkeypatch):
    import time
    from scan_universe import newest_closed_candle_ts

    main, fetches = _patch_scan_slot_cycle(monkeypatch, tmp_path)
    now = int(time.time())
    # Every frame of this instrument has already been looked at since its last close, so
    # there is nothing to fetch anywhere in the set.
    seen = {f"EURUSD|{frame}": newest_closed_candle_ts(frame, now)
            for frame in ("1m", "5m", "15m", "1h")}
    al.set_state(armed="1", account_mode="demo", instrument="EURUSD", timeframe="1h",
                 scan_all="1", scan_cursor="3", scan_total="4",
                 scan_candle_cursors=json.dumps(seen))
    result = main._auto_live_cycle()
    assert result["reason"] == "no_due_slot_this_cycle"
    assert fetches == []


def test_a_scan_slot_that_is_due_fetches_its_candles(tmp_path, monkeypatch):
    import time
    from scan_universe import newest_closed_candle_ts

    main, fetches = _patch_scan_slot_cycle(monkeypatch, tmp_path)
    stale = newest_closed_candle_ts("1h", int(time.time())) - 3600
    al.set_state(armed="1", account_mode="demo", instrument="EURUSD", timeframe="1h",
                 scan_all="1", scan_cursor="3", scan_total="4",
                 scan_candle_cursors='{"EURUSD|1h": %d}' % stale)
    result = main._auto_live_cycle()
    assert len(fetches) == 1
    assert result["reason"] == "insufficient_closed_candles_for_eight_engine_pipeline"


def _patch_veto_cycle(monkeypatch, tmp_path, verdict, reason="too stretched"):
    # These tests walk the queue mechanics, so demo auto-approval is off here: a candidate
    # that places itself never reaches the queue. The auto-approval path is covered in
    # test_demo_auto_approval.py.
    monkeypatch.setenv("LIVE_AUTO_DEMO_AUTO_APPROVE", "false")
    main, _calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "_auto_live_prepare_order", lambda *a, **k: {
        "entry": "1.10000", "stop_loss": "1.09850", "take_profit": "1.10200",
        "volume": "0.04", "notional": "4266.60", "account_currency": "USD",
        "requested_notional": "5000.00", "volume_clamped": "none",
        "volume_min": "0.01", "volume_cap": "0.10", "leverage": "2000",
        "margin": "2.13", "risk_reward": 1.33,
        "status": "pretrade_checks_passed_waiting_for_explicit_approval",
    })
    import trade_veto
    monkeypatch.setattr(trade_veto, "evaluate_candidate", lambda *a, **k: {
        "verdict": verdict, "reason": reason, "provider": "groq", "status": "ok", "attempts": []})
    al.set_state(armed="1", account_mode="demo", instrument="EURUSD", timeframe="5m",
                 position_value="1100")
    return main


def test_an_ai_veto_blocks_the_candidate_and_is_recorded(tmp_path, monkeypatch):
    import sqlite3
    main = _patch_veto_cycle(monkeypatch, tmp_path, "veto")
    result = main._auto_live_cycle()
    assert result["decision"] == "VETOED"
    assert al.get_state()["pending_candidate"] == ""
    db = sqlite3.connect(tmp_path / "candidate_shadow.sqlite3")
    db.row_factory = sqlite3.Row
    rows = [dict(row) for row in db.execute("SELECT * FROM shadow_candidates")]
    db.close()
    assert len(rows) == 1
    assert rows[0]["veto_verdict"] == "veto"
    assert rows[0]["veto_provider"] == "groq"
    assert rows[0]["veto_reason"] == "too stretched"
    assert rows[0]["direction"] == "BUY"


def test_an_ai_approve_leaves_the_candidate_on_the_queue(tmp_path, monkeypatch):
    import json
    main = _patch_veto_cycle(monkeypatch, tmp_path, "approve")
    result = main._auto_live_cycle()
    assert result["decision"] == "AWAITING_APPROVAL"
    pending = json.loads(al.get_state()["pending_candidate"])
    assert pending["ai_veto"]["verdict"] == "approve"
    assert pending["volume"] == "0.04"


def _with_tick(monkeypatch, main, bid, ask):
    monkeypatch.setattr(main, "ExnessReadOnlyClient", type("FakeClient", (), {
        "from_profile": classmethod(lambda cls, mode: cls()),
        "read_tick": lambda self, instrument: {"bid": bid, "ask": ask}}))
    return main


def test_a_candidate_whose_cost_eats_a_fifth_of_its_risk_is_recorded_but_never_queued(
        tmp_path, monkeypatch):
    """A 0.0004 spread on a 0.0015 stop is 0.27 R: a fifth of the edge is gone before the
    market moves. It is not offered as a trade, but it is not deleted either."""
    import sqlite3
    import trade_veto

    main = _patch_veto_cycle(monkeypatch, tmp_path, "approve")
    _with_tick(monkeypatch, main, "1.10000", "1.10040")
    def _never(*args, **kwargs):
        raise AssertionError("the veto must not be spent on an ineligible candidate")
    monkeypatch.setattr(trade_veto, "evaluate_candidate", _never)
    result = main._auto_live_cycle()
    assert result["decision"] == "WAIT"
    assert result["reason"].startswith("candidate_ineligible:cost_per_r_")
    assert al.get_state()["pending_candidate"] == ""
    db = sqlite3.connect(tmp_path / "candidate_shadow.sqlite3")
    db.row_factory = sqlite3.Row
    rows = [dict(row) for row in db.execute("SELECT * FROM shadow_candidates")]
    db.close()
    assert len(rows) == 1
    assert rows[0]["eligible"] == 0
    assert rows[0]["cost_per_r"] == 0.2667        # 0.0004 / 0.0015, the arithmetic check
    assert "above" in rows[0]["ineligible_reason"]


def test_a_candidate_inside_the_ceiling_is_queued_with_its_cost_per_r(tmp_path, monkeypatch):
    import json
    import sqlite3

    main = _patch_veto_cycle(monkeypatch, tmp_path, "approve")
    _with_tick(monkeypatch, main, "1.10000", "1.10005")
    result = main._auto_live_cycle()
    assert result["decision"] == "AWAITING_APPROVAL"
    pending = json.loads(al.get_state()["pending_candidate"])
    assert pending["eligible"] is True
    assert pending["cost_per_r"] == 0.0333
    db = sqlite3.connect(tmp_path / "candidate_shadow.sqlite3")
    row = db.execute("SELECT eligible, cost_per_r FROM shadow_candidates").fetchone()
    db.close()
    assert row == (1, 0.0333)


def _patch_pending_cycle(monkeypatch, tmp_path, *, pending_expires_in=600):
    # These tests walk the queue mechanics, so demo auto-approval is off here: a candidate
    # that places itself never reaches the queue. The auto-approval path is covered in
    # test_demo_auto_approval.py.
    monkeypatch.setenv("LIVE_AUTO_DEMO_AUTO_APPROVE", "false")
    import json as _json
    # These tests walk the sweep's cursor arithmetic, which was written against four frames.
    # They pin the frame set explicitly so the default set can change without moving them;
    # the frame set itself is covered in test_scan_timeframes.py.
    monkeypatch.setenv("LIVE_AUTO_SCAN_TIMEFRAMES", "1m,5m,15m,1h")
    import time as _time

    main, _calls = _patch_auto_pipeline(monkeypatch, tmp_path, strategy_direction="BUY")
    monkeypatch.setenv("TSL_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "_auto_scan_universe", lambda client, mode: ["EURUSD"])
    monkeypatch.setattr(main, "_auto_live_prepare_order", lambda *a, **k: {
        "entry": "1.10000", "stop_loss": "1.09850", "take_profit": "1.10200",
        "volume": "0.04", "notional": "4266.60", "account_currency": "USD",
        "requested_notional": "5000.00", "volume_clamped": "none",
        "volume_min": "0.01", "volume_cap": "0.10", "leverage": "2000",
        "margin": "2.13", "risk_reward": 1.33,
        "status": "pretrade_checks_passed_waiting_for_explicit_approval"})
    import trade_veto
    monkeypatch.setattr(trade_veto, "evaluate_candidate", lambda *a, **k: {
        "verdict": "approve", "reason": "ok", "provider": "groq", "status": "ok",
        "attempts": [], "local": {"verdict": "approve", "reason": "ok", "status": "ok",
                                  "model": "m", "view": "clean trend continuation"}})
    held = {"candidate_id": "held-1", "account_mode": "demo", "instrument": "EURUSD",
            "timeframe": "5m", "direction": "SELL", "entry": "1.10000",
            "stop_loss": "1.10100", "take_profit": "1.09800", "volume": "0.04",
            "expires_at": int(_time.time()) + pending_expires_in}
    al.set_state(armed="1", account_mode="demo", instrument="EURUSD", timeframe="5m",
                 position_value="1100", scan_all="1", scan_cursor="1", scan_total="4",
                 pending_candidate=_json.dumps(held),
                 pending_expires_at=str(held["expires_at"]), pending_candidate_id="held-1")
    return main, held


def test_a_pending_candidate_no_longer_freezes_the_scan(tmp_path, monkeypatch):
    import json as _json
    import sqlite3

    main, held = _patch_pending_cycle(monkeypatch, tmp_path)
    result = main._auto_live_cycle()
    assert result["decision"] == "SIGNAL_CANDIDATE"
    assert result["reason"] == "candidate_recorded_pending_one_exists"
    # What he is looking at does not change, and the sweep keeps moving.
    state = al.get_state()
    assert _json.loads(state["pending_candidate"])["candidate_id"] == held["candidate_id"]
    assert state["scan_cursor"] == "2"
    # The extra signal is still evidence, so it lands in the ledger.
    db = sqlite3.connect(tmp_path / "candidate_shadow.sqlite3")
    db.row_factory = sqlite3.Row
    rows = [dict(row) for row in db.execute("SELECT * FROM shadow_candidates")]
    db.close()
    assert len(rows) == 1
    assert rows[0]["local_view"] == "clean trend continuation"


def test_an_expired_pending_candidate_is_replaced_by_the_new_one(tmp_path, monkeypatch):
    import json as _json

    main, _held = _patch_pending_cycle(monkeypatch, tmp_path, pending_expires_in=-60)
    result = main._auto_live_cycle()
    assert result["decision"] == "AWAITING_APPROVAL"
    pending = _json.loads(al.get_state()["pending_candidate"])
    assert pending["candidate_id"] != "held-1"
    assert pending["volume"] == "0.04"


def test_a_cross_is_sized_through_the_rate_between_the_currencies():
    """EURJPY on a USD account: the notional is stated in the account currency and the
    volume comes out of the quote leg converted at the rate."""
    conditions = {"contract_size": 100000, "volume_min": 0.01, "volume_max": 100,
                  "volume_step": 0.01, "quote_currency": "JPY"}
    # 5000 USD at 160.00 with USDJPY at 150.00 -> 5000 / (100000 * 160 * (1/150)) = 0.046875
    sized = al.size_position("5000", "160.00", conditions, "USD",
                                    hard_cap="0.10", quote_rate_to_account=str(1 / 150.0))
    assert sized["volume"] == "0.04"
    assert sized["conversion"] == "converted_quote_currency"
    assert sized["quote_currency"] == "JPY"
    # The reported notional is back in the account currency, so the margin maths holds.
    assert abs(float(sized["notional"]) - 0.04 * 100000 * 160.0 / 150.0) < 0.01


def test_a_cross_without_a_rate_still_fails_closed():
    conditions = {"contract_size": 100000, "volume_min": 0.01, "volume_max": 100,
                  "volume_step": 0.01, "quote_currency": "JPY"}
    with pytest.raises(ValueError, match="notional_currency_conversion_not_supported"):
        al.size_position("5000", "160.00", conditions, "USD", hard_cap="0.10")
