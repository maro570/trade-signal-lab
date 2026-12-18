"""The live strategy set: two strategies, the rest disabled behind a switch, none deleted.

The owner's decision (2026-12-18): keep a Donchian breakout and a Bollinger/RSI mean
reversion, disable the other four behind a switch rather than deleting them, and keep the
EMA trend as a benchmark whose evidence is still recorded.
"""
import pytest

import strategy_config_store as store


def test_the_live_set_is_two_opposite_hypotheses():
    assert store.active_strategy_ids() == ("donchian_atr_breakout", "bollinger_rsi_mean_reversion")


def test_the_disabled_and_benchmark_strategies_still_exist():
    for key in store.BENCHMARK_STRATEGY_IDS + store.DISABLED_STRATEGY_IDS:
        assert key in store.STRATEGY_IDS
    assert len(store.STRATEGY_IDS) == 6


def test_the_legacy_switch_restores_every_strategy(monkeypatch):
    monkeypatch.setenv(store.STRATEGY_SET_ENV, "legacy")
    assert store.active_strategy_ids() == store.STRATEGY_IDS


def test_a_malformed_set_raises_rather_than_widening_the_book(monkeypatch):
    with pytest.raises(ValueError, match="strategy_set_unknown:not_a_strategy"):
        store.active_strategy_ids("donchian_atr_breakout,not_a_strategy")
    with pytest.raises(ValueError, match="strategy_set_empty"):
        store.active_strategy_ids(" , ")


def test_a_candidate_from_a_disabled_strategy_is_not_a_live_candidate():
    import main
    allowed, why = main.candidate_strategy_allowed("macd_roc_momentum")
    assert allowed is False and why == "strategy_disabled:macd_roc_momentum"
    allowed, why = main.candidate_strategy_allowed("donchian_atr_breakout")
    assert allowed is True and why == ""


def test_a_candidate_from_the_benchmark_strategy_is_not_a_live_candidate():
    import main
    assert main.candidate_strategy_allowed("ema_directional_efficiency_trend")[0] is False


def test_an_unattributed_candidate_is_not_refused_on_attribution():
    import main
    assert main.candidate_strategy_allowed("") == (True, "")
