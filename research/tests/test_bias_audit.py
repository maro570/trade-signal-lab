"""The bias audit's own checks: the detectors must fail on leaks, not only pass.

These tests are the reason a pass elsewhere means something. A lookahead test
that never fails is decoration, so each detector here is run against a model
that leaks on purpose, and the passing case is run next to it.
"""
import math

import pytest

from research.bias_audit import alpha158, lookahead, montecarlo, ohlc


ALIGNED_START = 1700000000 - (1700000000 % 300)


def _bars(count, start=100.0, step=0.0, wobble=0.0, volume=1.0):
    bars = []
    price = start
    for index in range(count):
        price = price + step + (wobble if index % 2 else -wobble)
        bars.append({
            "timestamp": ALIGNED_START + index * 60,
            "open": price,
            "high": price + 0.5,
            "low": price - 0.5,
            "close": price + 0.1,
            "volume": volume + index % 7,
        })
    return bars


def test_resample_aggregates_and_drops_incomplete_buckets():
    bars = _bars(10)
    bars = bars[:-1]  # nine bars: one 5-bar bucket complete, one short
    out, dropped = ohlc.resample(bars, 5)
    assert len(out) == 1
    assert dropped == 1
    assert out[0]["open"] == bars[0]["open"]
    assert out[0]["close"] == bars[4]["close"]
    assert out[0]["high"] == max(bar["high"] for bar in bars[:5])
    assert out[0]["volume"] == sum(bar["volume"] for bar in bars[:5])


def test_read_binance_csv_normalises_microsecond_timestamps(tmp_path):
    path = tmp_path / "BTCUSDT-1m-2026-08.csv"
    path.write_text(
        "open_time,open,high,low,close,volume,close_time\n"
        "1785542400000000,1.0,1.2,0.9,1.1,10,1785542459999999\n",
        encoding="utf-8",
    )
    bars = ohlc.read_binance_csv(str(path))
    assert len(bars) == 1
    assert bars[0]["timestamp"] == 1785542400
    assert bars[0]["close"] == 1.1


def test_prefix_invariance_catches_a_whole_sample_leak():
    bars = _bars(400, step=0.01, wobble=0.4)
    indices = list(range(60, len(bars), 20))
    leaky = lookahead.prefix_invariance(lookahead.leaking_model, bars, indices)
    honest = lookahead.prefix_invariance(lookahead.causal_model, bars, indices)
    assert leaky["mismatch_count"] > 0
    assert honest["mismatch_count"] == 0


def test_prefix_invariance_catches_a_repainting_pivot():
    bars = _bars(400, step=0.01, wobble=0.4)
    indices = list(range(60, len(bars), 20))
    result = lookahead.prefix_invariance(lookahead.repaint_control, bars, indices)
    assert result["mismatch_count"] > 0


def test_repaint_check_sees_a_stable_indicator_as_stable():
    bars = _bars(500, step=0.02, wobble=0.3)
    result = lookahead.repaint_check(bars, [200, 300], horizon=100)
    assert result["checked"] == 2
    assert result["repainted_indicators"] == {}


def test_factor_matrix_is_causal_on_truncated_history():
    bars = _bars(400, step=0.03, wobble=0.5)
    result = alpha158.causality_check(bars, [200, 300])
    assert result["factors"] >= 150
    assert result["passed"] is True


def test_factor_matrix_names_are_unique_and_finite_after_warmup():
    import numpy as np
    bars = _bars(200, step=0.02, wobble=0.3)
    names, matrix = alpha158.factor_matrix(bars)
    assert len(names) == len(set(names))
    assert matrix.shape == (len(bars), len(names))
    assert np.isfinite(matrix[100:]).all()


def test_bootstrap_of_a_constant_series_is_that_constant():
    result = montecarlo.iid_bootstrap([5.0] * 40, draws=200)
    assert math.isclose(result["observed_total_bps"], 200.0)
    assert math.isclose(result["p05_total_bps"], 200.0)
    assert result["share_positive"] == 1.0


def test_sign_flip_finds_a_mean_that_is_not_noise():
    strong = montecarlo.sign_flip_test([12.0] * 50, draws=2000)
    weak = montecarlo.sign_flip_test([12.0, -12.0] * 25, draws=2000)
    assert strong["p_value_two_sided"] < 0.01
    assert weak["p_value_two_sided"] > 0.5


def test_summarise_calls_a_cost_dominated_result_reliably_negative():
    returns = [3.0, -21.0] * 100  # gross near zero, minus a 10 bps cost
    summary = montecarlo.summarise(returns, draws=1000)
    assert summary["verdict"] == "reliably_negative"
    assert summary["mean_bps"] < 0


def test_order_permutation_keeps_the_total_and_moves_the_path():
    result = montecarlo.order_permutation([10.0] * 5 + [-30.0], draws=500)
    assert result["observed_max_drawdown_bps"] > 0
    assert result["p95_max_drawdown_bps"] >= result["p05_max_drawdown_bps"]


def test_trade_series_charges_the_cost_once_per_trade():
    pytest.importorskip("numpy")
    bars = _bars(400, step=0.02, wobble=0.6)
    free = lookahead.trade_series(bars, "5m", "crypto", cost_bps=0.0,
                                  config=_crypto_config())
    charged = lookahead.trade_series(bars, "5m", "crypto", cost_bps=7.0,
                                     config=_crypto_config())
    for key, values in free["trades"].items():
        paired = charged["trades"][key]
        assert len(paired) == len(values)
        for before, after in zip(values, paired):
            assert math.isclose(before - after, 7.0, abs_tol=1e-6)


def test_trade_series_matches_the_walk_forward_harness():
    """The audit's loop must reproduce backend/historical_validation, not a cousin of it."""
    pytest.importorskip("numpy")
    bars = _bars(500, step=0.02, wobble=0.6)
    config = _crypto_config()
    mine = lookahead.trade_series(bars, "1m", "crypto", cost_bps=7.0, config=config)
    lookahead._evaluate(bars[:120], "1m", "crypto", config)  # loads backend onto sys.path
    from historical_validation import walk_forward_evaluate
    theirs = walk_forward_evaluate(bars, "XRPUSDT", "1m", market="crypto",
                                   round_trip_cost_bps=7.0, strategy_config=config)
    by_key = {item["strategy_key"]: item for item in theirs["results"]}
    for key, values in mine["trades"].items():
        if key == "consensus":
            continue
        assert by_key[key]["closed_trades"] == len(values)
        assert math.isclose(by_key[key]["net_pnl_bps"], round(sum(values), 6), abs_tol=1e-4)


def _crypto_config():
    strategies = {}
    for key in ("ema_directional_efficiency_trend", "donchian_atr_breakout",
                "bollinger_rsi_mean_reversion", "macd_roc_momentum",
                "volatility_expansion", "liquidity_sweep_reversal"):
        strategies[key] = {"enabled": True, "weight": 1.0,
                           "markets": ["forex", "metals", "crypto"],
                           "regimes": ["trend", "range"],
                           "timeframes": ["1m", "5m", "15m", "1h"],
                           "minimum_strength": 1}
    return {"global": {"minimum_agreement": 0.67, "minimum_weighted_score": 3.0},
            "strategies": strategies}
