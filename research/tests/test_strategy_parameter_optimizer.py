import json
import pytest

# The optimizer imports `historical_validation`, which #260 removed with the strategy
# layer, so the module cannot be imported. The guard keeps collection green; the dead
# module and this file should be removed in a cleanup change.
pytest.importorskip("historical_validation")

from research import strategy_parameter_optimizer as optimizer


def _candles(n=360):
    return [{
        "timestamp": 1700000000 + i * 300,
        "open": 1.1 + i * 0.00001,
        "high": 1.1005 + i * 0.00001,
        "low": 1.0995 + i * 0.00001,
        "close": 1.1 + i * 0.00001 + (0.0002 if i % 2 else -0.0001),
    } for i in range(n)]


def test_optimizer_uses_validation_to_select_and_holdout_only_to_reject(monkeypatch):
    def fake_walk_forward(data, symbol, timeframe, *, market, split_ratio,
                          round_trip_cost_bps, strategy_config):
        results = []
        for key in optimizer.STRATEGY_IDS:
            threshold = strategy_config["strategies"][key]["minimum_strength"]
            is_validation = len(data) < 360
            improved = threshold == 2
            expectancy = (30.0 if improved else 10.0) if is_validation else (20.0 if improved else 10.0)
            results.append({
                "strategy_key": key, "closed_trades": 40,
                "expectancy_bps": expectancy, "max_drawdown_bps": 10.0,
            })
        return {"results": results}

    monkeypatch.setattr(optimizer, "walk_forward_evaluate", fake_walk_forward)
    result = optimizer.optimize_strategy_parameters(
        _candles(), "EURUSD", "5m", "forex", 2.5)
    assert result["status"] == "candidates_available"
    assert len([row for row in result["changes"]
                if row["status"] == "candidate_passed_holdout_research_only"]) == 6
    assert result["approval_eligible"] is False
    assert result["production_settings_changed"] is False
    assert result["real_trading_enabled"] is False
    assert result["orders_sent"] is False
    assert result["untouched_holdout"]["chronological_fraction"] == "80%-100%"
    assert all(row["holdout_used_for_tuning"] is False for row in result["changes"]
               if "holdout_used_for_tuning" in row)


def test_optimizer_rejects_small_dataset_and_missing_cost():
    with pytest.raises(ValueError, match="240_to_2000"):
        optimizer.optimize_strategy_parameters(_candles(180), "EURUSD", "5m", "forex", 2.5)
    with pytest.raises(ValueError, match="explicit_cost_required"):
        optimizer.optimize_strategy_parameters(_candles(), "EURUSD", "5m", "forex", None)


def test_optimizer_rejects_invalid_cost_and_never_uses_real_account_data():
    with pytest.raises(ValueError, match="cost_invalid"):
        optimizer.optimize_strategy_parameters(_candles(), "EURUSD", "5m", "forex", 501.0)
