"""Demo-only single-engine switch.

Real automatic execution always needs the full integrated eight-engine
ensemble. Demo may run one approved engine, and only when the explicit
Demo-only switch names that engine.
"""
import main


def _demo_ready_env(monkeypatch):
    monkeypatch.setenv("LIVE_TRADING_DEMO_ENABLED", "true")
    monkeypatch.setenv("LIVE_AUTO_DEMO_ENABLED", "true")
    monkeypatch.setenv("TSL_JOURNAL_PERSISTENT", "true")


def _registry_not_ready(monkeypatch):
    monkeypatch.setattr(
        main, "model_registry",
        lambda: {"active_eight_engine_ensemble": {"ready_for_live_execution": False}})


def test_real_ignores_the_demo_single_engine_switch(monkeypatch):
    monkeypatch.setenv("LIVE_TRADING_REAL_ENABLED", "true")
    monkeypatch.setenv("LIVE_AUTO_REAL_ENABLED", "true")
    monkeypatch.setenv("LIVE_AUTO_ENGINE_ENSEMBLE_READY", "true")
    monkeypatch.setenv("TSL_JOURNAL_PERSISTENT", "true")
    monkeypatch.setenv("LIVE_AUTO_DEMO_SINGLE_ENGINE", "true")
    monkeypatch.setenv("LIVE_AUTO_DEMO_ENGINE", "chronos_2")
    _registry_not_ready(monkeypatch)
    assert main._demo_single_engine_allowed("real") is None
    reason = main._auto_live_flags("real")
    assert reason is not None
    assert "Eight-engine live ensemble" in reason


def test_demo_switch_passes_the_ensemble_gate_for_an_approved_engine(monkeypatch):
    _demo_ready_env(monkeypatch)
    monkeypatch.setenv("LIVE_AUTO_DEMO_SINGLE_ENGINE", "true")
    monkeypatch.setenv("LIVE_AUTO_DEMO_ENGINE", "chronos_2")
    _registry_not_ready(monkeypatch)
    assert main._demo_single_engine_allowed("demo") == "chronos_2"
    assert main._auto_live_flags("demo") is None


def test_demo_switch_with_unapproved_engine_still_needs_the_ensemble(monkeypatch):
    _demo_ready_env(monkeypatch)
    monkeypatch.setenv("LIVE_AUTO_DEMO_SINGLE_ENGINE", "true")
    monkeypatch.setenv("LIVE_AUTO_DEMO_ENGINE", "not_an_approved_engine")
    _registry_not_ready(monkeypatch)
    assert main._demo_single_engine_allowed("demo") is None
    reason = main._auto_live_flags("demo")
    assert reason is not None
    assert "Eight-engine live ensemble" in reason


def test_demo_without_the_switch_still_needs_the_ensemble(monkeypatch):
    _demo_ready_env(monkeypatch)
    monkeypatch.delenv("LIVE_AUTO_DEMO_SINGLE_ENGINE", raising=False)
    monkeypatch.setenv("LIVE_AUTO_DEMO_ENGINE", "chronos_2")
    _registry_not_ready(monkeypatch)
    reason = main._auto_live_flags("demo")
    assert reason is not None
    assert "Eight-engine live ensemble" in reason


def test_demo_switch_off_value_is_treated_as_off(monkeypatch):
    _demo_ready_env(monkeypatch)
    monkeypatch.setenv("LIVE_AUTO_DEMO_SINGLE_ENGINE", "false")
    monkeypatch.setenv("LIVE_AUTO_DEMO_ENGINE", "chronos_2")
    _registry_not_ready(monkeypatch)
    assert main._demo_single_engine_allowed("demo") is None


def test_single_engine_report_is_marked_as_one_engine(monkeypatch):
    import eight_engine_runtime
    monkeypatch.setattr(
        eight_engine_runtime, "run_engine_forecast",
        lambda engine_id, candles, timeframe, prediction_length=3: {
            "engine_id": engine_id, "return_pct": 0.42, "forecast_close": [1.1, 1.2, 1.3]})
    report = main._run_demo_single_engine("chronos_2", [], "5m", "EURUSD")
    assert report["complete"] is True
    assert report["engines_succeeded"] == 1
    assert report["demo_single_engine"] is True
    assert report["research_direction"] == "BUY"
    assert report["median_return_pct"] == 0.42


def test_single_engine_report_failure_is_incomplete(monkeypatch):
    import eight_engine_runtime

    def boom(*args, **kwargs):
        raise RuntimeError("chronos_2: memory_budget_blocked")

    monkeypatch.setattr(eight_engine_runtime, "run_engine_forecast", boom)
    report = main._run_demo_single_engine("chronos_2", [], "5m", "EURUSD")
    assert report["complete"] is False
    assert "memory_budget_blocked" in report["error"]


def test_single_engine_consensus_needs_engine_and_strategy_agreement():
    engine = {"complete": True, "research_direction": "BUY", "median_return_pct": 0.42}
    aligned = main._demo_single_engine_consensus(
        engine, {"direction": "BUY", "market_regime": "trend"}, "chronos_2")
    assert aligned["direction"] == "BUY"
    assert aligned["engine_count"] == 1
    assert aligned["demo_single_engine"] is True
    assert aligned["live_eligible"] is False
    assert aligned["blockers"] == []

    against = main._demo_single_engine_consensus(
        engine, {"direction": "SELL", "market_regime": "trend"}, "chronos_2")
    assert against["direction"] == "WAIT"
    assert "engine_strategy_direction_disagreement" in against["blockers"]

    unapproved_regime = main._demo_single_engine_consensus(
        engine, {"direction": "BUY", "market_regime": "volatile"}, "chronos_2")
    assert unapproved_regime["direction"] == "WAIT"


def test_demo_switch_accepts_a_demo_only_engine_for_demo_and_never_for_real(monkeypatch):
    """An engine that cannot fit the ensemble pass may still drive Demo alone."""
    import eight_engine_runtime

    assert eight_engine_runtime.DEMO_ONLY_ENGINE_IDS, "no demo-only engine is registered"
    engine_id = eight_engine_runtime.DEMO_ONLY_ENGINE_IDS[0]
    _demo_ready_env(monkeypatch)
    monkeypatch.setenv("LIVE_AUTO_DEMO_SINGLE_ENGINE", "true")
    monkeypatch.setenv("LIVE_AUTO_DEMO_ENGINE", engine_id)
    _registry_not_ready(monkeypatch)
    assert main._demo_single_engine_allowed("demo") == engine_id
    assert main._auto_live_flags("demo") is None
    assert main._demo_single_engine_allowed("real") is None


def test_a_demo_only_engine_cannot_enter_the_ensemble_by_any_route():
    """The approved eight, the capacity set and the fusion inventory stay one invariant."""
    import decision_fusion
    import eight_engine_runtime
    from engine_capacity import CAPACITY_ENGINE_IDS, capacity_subset

    for engine_id in eight_engine_runtime.DEMO_ONLY_ENGINE_IDS:
        assert engine_id not in eight_engine_runtime.ENGINE_IDS
        assert engine_id not in decision_fusion.APPROVED_ENGINE_IDS
        assert engine_id not in CAPACITY_ENGINE_IDS
        assert engine_id not in capacity_subset([engine_id, *CAPACITY_ENGINE_IDS])
        assert eight_engine_runtime.engine_peak_rss_mb(engine_id) > 0


def test_the_calibration_gate_blocks_demo_entries_and_never_touches_real():
    """Fail closed: no journal history means no trade, and the reason says which state."""
    import main

    blocked = main._calibration_gate_block("demo", "EURUSD", "5m", {"engine_id": "chronos_3_mini"})
    assert blocked is not None
    assert blocked.startswith("calibration_gate_blocked:")
    assert main._calibration_gate_block("real", "EURUSD", "5m",
                                        {"engine_id": "chronos_3_mini"}) is None
    assert main._calibration_gate_block("demo", "EURUSD", "5m", {}) == (
        "calibration_gate_blocked:no_engine_identified")
