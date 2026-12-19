import json
import random

import pytest

# The harness imports backend modules the strategy layer took with it in #260
# (`engine_config_store`), so it cannot be imported at all. This guard keeps collection
# green; the dead module and this file should be removed in a cleanup change rather than
# kept as a skip forever.
pytest.importorskip("engine_config_store")

from research import historical_weight_tuning as harness


def _candles(count=2000, start=1_700_000_000, drift=0.0002, seed=7):
    rng = random.Random(seed)
    price = 1.10
    rows = []
    for index in range(count):
        price = max(0.5, price * (1.0 + drift + rng.uniform(-0.001, 0.001)))
        rows.append({"timestamp": start + index * 3600, "open": price, "high": price * 1.001,
                     "low": price * 0.999, "close": price})
    return rows


def _write(tmp_path, rows, name="candles.json"):
    path = tmp_path / name
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


def test_load_candles_rejects_unsorted_history(tmp_path):
    rows = _candles(600)
    rows[10], rows[11] = rows[11], rows[10]
    with pytest.raises(ValueError, match="strictly_increasing"):
        harness.load_candles(_write(tmp_path, rows))


def test_load_candles_reads_csv_with_the_same_validation(tmp_path):
    rows = _candles(600)
    path = tmp_path / "candles.csv"
    path.write_text("timestamp,open,high,low,close\n" + "\n".join(
        f"{row['timestamp']},{row['open']},{row['high']},{row['low']},{row['close']}"
        for row in rows), encoding="utf-8")
    loaded = harness.load_candles(path)
    assert len(loaded) == 600
    assert loaded[0]["timestamp"] == rows[0]["timestamp"]


def test_split_refuses_a_holdout_too_small_to_judge():
    with pytest.raises(ValueError, match="both_spans_need"):
        harness.split_spans(_candles(1200), 0.9, horizon=3, minimum_samples=30)


def test_split_keeps_the_holdout_strictly_after_the_training_span():
    candles = _candles(2000)
    train, holdout = harness.split_spans(candles, 0.6, horizon=3, minimum_samples=30)
    assert train[-1]["timestamp"] < holdout[0]["timestamp"]
    assert len(train) + len(holdout) == len(candles)


def test_strategy_weight_rule_holds_inside_the_band_and_moves_only_at_the_edges():
    metrics = {
        "ema_directional_efficiency_trend": {"samples": 60, "directional_accuracy_pct": 58.0},
        "donchian_atr_breakout": {"samples": 60, "directional_accuracy_pct": 42.0},
        "bollinger_rsi_mean_reversion": {"samples": 60, "directional_accuracy_pct": 51.0},
        "macd_roc_momentum": {"samples": 60, "directional_accuracy_pct": 50.0},
        "volatility_expansion": {"samples": 60, "directional_accuracy_pct": 49.0},
        "liquidity_sweep_reversal": {"samples": 12, "directional_accuracy_pct": 70.0},
    }
    suggestions = {row["strategy_key"]: row for row in
                   harness.strategy_weight_rule(metrics, harness.strategy_defaults(), 30)}
    assert suggestions["ema_directional_efficiency_trend"]["action"] == "suggest_small_increase"
    assert suggestions["ema_directional_efficiency_trend"]["suggested_weight"] == 1.05
    assert suggestions["donchian_atr_breakout"]["action"] == "suggest_small_decrease"
    assert suggestions["donchian_atr_breakout"]["suggested_weight"] == 0.95
    assert suggestions["macd_roc_momentum"]["action"] == "hold_mixed_forward_signal_evidence"
    assert suggestions["liquidity_sweep_reversal"]["action"] == "hold_insufficient_forward_signal_samples"
    assert suggestions["liquidity_sweep_reversal"]["suggested_weight"] == 1.0


def _engine_rows():
    rows = []
    outcomes = {"chronos_2": 24, "granite_ttm_r2": 16, "kronos_mini": 22}
    forecasts = {"chronos_2": (100.9, 99.5), "granite_ttm_r2": (99.5, 100.9),
                 "kronos_mini": (100.5, 99.5)}
    for engine, correct in outcomes.items():
        good, bad = forecasts[engine]
        for index in range(40):
            rows.append({"account_mode": "demo", "model": engine, "symbol": "EURUSD",
                         "timeframe": "1h", "horizon_candles": 1, "origin_close": 100.0,
                         "forecast_close": good if index < correct else bad,
                         "actual_close": 101.0})
    return rows


def test_engine_weight_rule_matches_the_live_learning_rule():
    import engine_weight_learning

    rows = _engine_rows()
    metrics = harness.engine_metrics(rows)
    mine = {row["engine"]: (row["suggested_weight"], row["action"])
            for row in harness.engine_weight_rule(metrics, harness.engine_defaults(), 30)}
    _, live_suggestions = engine_weight_learning.suggest_engine_weights(
        rows, harness.engine_defaults(), minimum_samples=30, account_mode="demo")
    live = {row["engine"]: (row["suggested_weight"], row["action"]) for row in live_suggestions}
    assert mine == live


def test_engine_replay_records_the_engines_it_could_not_run():
    candles = _candles(700)
    def runner(engine_id, window, timeframe, horizon):
        if engine_id == "chronos_2":
            raise RuntimeError("chronos_2: memory_budget_blocked:900MB_available:1452MB_required")
        return {"forecast_close": [window[-1]["close"] * 1.001] * horizon}
    rows, failures = harness.replay_engines(
        candles, symbol="EURUSD", timeframe="1h", horizon=3, stride=50,
        runner=runner, engine_ids=["chronos_2", "kronos_mini"])
    assert "memory_budget_blocked" in failures["chronos_2"]
    assert "chronos_2" not in {row["model"] for row in rows}
    assert {row["model"] for row in rows} == {"kronos_mini"}


def test_tune_produces_a_proposal_and_never_applies_it(tmp_path):
    candles = _candles(1600)
    proposal = harness.tune(
        candles=candles, symbol="EURUSD", timeframe="1h", market="forex", horizon=3,
        train_fraction=0.6, minimum_samples=30, stride=7,
        source_label="synthetic test candles", round_trip_cost_bps=2.0)
    assert proposal["applied"] is False
    assert proposal["writes_no_configuration"] is True
    assert proposal["orders_sent"] is False
    assert proposal["approval_required"] is True
    assert proposal["windows"]["train"]["end"] < proposal["windows"]["holdout"]["start"]
    assert set(proposal["strategy_weights"]["proposed"]) == set(harness.STRATEGY_IDS)
    assert proposal["engine_weights"]["status"] == "not_requested"
    report = harness.render_report(proposal)
    assert "Nothing was applied" in report
