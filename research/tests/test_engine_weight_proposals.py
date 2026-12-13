from research.engine_weight_proposals import build_proposals, canonical_engine


def test_only_approved_engines_and_matched_validation_cohorts_are_compared():
    report = {"groups": [
        {"cohort": {"account_mode": "demo", "symbol": "EURUSD", "timeframe": "5m", "horizon_candles": 1,
                    "market_regime": "trend", "model": "Chronos-2"},
         "validation": {"samples": 20, "directional_samples": 20, "mae": 0.1, "smape_pct": 0.2, "directional_accuracy_pct": 60},
         "holdout": {"samples": 5, "mae": 0.5}},
        {"cohort": {"account_mode": "demo", "symbol": "EURUSD", "timeframe": "5m", "horizon_candles": 1,
                    "market_regime": "trend", "model": "Granite TTM R2"},
         "validation": {"samples": 20, "directional_samples": 20, "mae": 0.2, "smape_pct": 0.4, "directional_accuracy_pct": 55},
         "holdout": {"samples": 5, "mae": 0.01}},
        {"cohort": {"account_mode": "demo", "symbol": "GBPUSD", "timeframe": "5m", "horizon_candles": 1,
                    "market_regime": "trend", "model": "Chronos-2"},
         "validation": {"samples": 20, "directional_samples": 20, "mae": 0.1, "smape_pct": 0.2, "directional_accuracy_pct": 60},
         "holdout": {"samples": 5}},
        {"cohort": {"account_mode": "demo", "symbol": "EURUSD", "timeframe": "5m", "horizon_candles": 1,
                    "market_regime": "trend", "model": "unapproved-model"},
         "validation": {"samples": 20, "directional_samples": 20, "mae": 0.01, "smape_pct": 0.01, "directional_accuracy_pct": 99},
         "holdout": {"samples": 5}},
    ]}
    result = build_proposals(report)
    assert result["status"] == "available"
    assert result["cohort_count"] == 1
    proposal = result["proposals"][0]
    assert proposal["engines_compared"] == 2
    assert proposal["holdout_used_for_proposal"] is False
    assert proposal["configuration_changed"] is False
    assert all(0.9 <= item["proposed_weight_multiplier"] <= 1.1 for item in proposal["candidates"])
    assert canonical_engine("Toto 2.0 22M") == "toto_2_22m"


def test_no_proposal_when_validation_samples_are_insufficient_or_only_one_engine():
    report = {"groups": [
        {"cohort": {"account_mode": "demo", "symbol": "EURUSD", "timeframe": "1m", "horizon_candles": 1,
                    "market_regime": "range", "model": "Chronos-2"},
         "validation": {"samples": 20, "directional_samples": 9, "mae": 1, "smape_pct": 1, "directional_accuracy_pct": 50},
         "holdout": {"samples": 20}},
    ]}
    result = build_proposals(report)
    assert result["status"] == "insufficient_matched_validation_evidence"
    assert result["proposals"] == []
    assert result["production_weights_changed"] is False



def test_demo_and_real_validation_cohorts_are_never_compared_together():
    report = {"groups": [
        {"cohort": {"account_mode": "demo", "symbol": "EURUSD", "timeframe": "5m",
                    "horizon_candles": 1, "market_regime": "trend", "model": "Chronos-2"},
         "validation": {"samples": 20, "directional_samples": 20, "mae": 0.1,
                        "smape_pct": 0.2, "directional_accuracy_pct": 60},
         "holdout": {"samples": 5, "directional_samples": 5}},
        {"cohort": {"account_mode": "real", "symbol": "EURUSD", "timeframe": "5m",
                    "horizon_candles": 1, "market_regime": "trend", "model": "Granite TTM R2"},
         "validation": {"samples": 20, "directional_samples": 20, "mae": 0.2,
                        "smape_pct": 0.4, "directional_accuracy_pct": 55},
         "holdout": {"samples": 5, "directional_samples": 5}},
    ]}

    result = build_proposals(report)

    assert result["status"] == "insufficient_matched_validation_evidence"
    assert result["cohort_count"] == 0
    assert result["proposals"] == []


def test_flat_validation_outcomes_do_not_satisfy_research_sample_gate():
    report = {"groups": [
        {"cohort": {"account_mode": "demo", "symbol": "EURUSD", "timeframe": "5m",
                    "horizon_candles": 1, "market_regime": "trend", "model": "Chronos-2"},
         "validation": {"samples": 100, "directional_samples": 2, "mae": 0.1,
                        "smape_pct": 0.2, "directional_accuracy_pct": 100},
         "holdout": {"samples": 20, "directional_samples": 1}},
        {"cohort": {"account_mode": "demo", "symbol": "EURUSD", "timeframe": "5m",
                    "horizon_candles": 1, "market_regime": "trend", "model": "Granite TTM R2"},
         "validation": {"samples": 100, "directional_samples": 2, "mae": 0.2,
                        "smape_pct": 0.4, "directional_accuracy_pct": 50},
         "holdout": {"samples": 20, "directional_samples": 1}},
    ]}

    result = build_proposals(report)

    assert result["status"] == "insufficient_matched_validation_evidence"
    assert result["proposals"] == []
