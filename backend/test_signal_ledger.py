"""The signal ledger's arithmetic: what a row means, and how it is scored."""
from __future__ import annotations

import pytest

import signal_ledger


def _candles(closes, start=1000, step=60):
    return [{"timestamp": start + index * step, "open": close, "high": close,
             "low": close, "close": close} for index, close in enumerate(closes)]


def _bar(timestamp, high, low, close):
    return {"timestamp": timestamp, "open": close, "high": high, "low": low, "close": close}


def test_a_wait_is_not_a_signal(tmp_path):
    path = tmp_path / "signals.sqlite3"
    assert signal_ledger.record_signal(
        instrument="EURUSD", timeframe="5m", source="engine", source_id="chronos_3_mini",
        direction="WAIT", entry=1.1, atr=0.001, bar_timestamp=1000, path=path) is None


def test_geometry_is_the_same_stop_and_target_the_order_path_uses():
    levels = signal_ledger.levels("BUY", 1.1, 0.001)
    assert levels["stop_price"] == pytest.approx(1.0985)
    assert levels["target_price"] == pytest.approx(1.102)
    assert levels["risk_price"] == pytest.approx(0.0015)


def test_a_sell_mirrors_the_buy():
    levels = signal_ledger.levels("SELL", 1.1, 0.001)
    assert levels["stop_price"] == pytest.approx(1.1015)
    assert levels["target_price"] == pytest.approx(1.098)


def test_a_signal_without_a_usable_atr_is_not_written(tmp_path):
    path = tmp_path / "signals.sqlite3"
    assert signal_ledger.record_signal(
        instrument="EURUSD", timeframe="5m", source="engine", source_id="e",
        direction="BUY", entry=1.1, atr=0, bar_timestamp=1000, path=path) is None


def test_a_target_hit_scores_the_reward_less_cost(tmp_path):
    path = tmp_path / "signals.sqlite3"
    signal_ledger.record_signal(
        instrument="EURUSD", timeframe="5m", source="engine", source_id="chronos_3_mini",
        direction="BUY", entry=1.1, atr=0.001, bar_timestamp=1000, cost_per_r=0.05, path=path)
    candles = [_bar(1000, 1.1, 1.1, 1.1), _bar(1060, 1.1025, 1.0998, 1.1025)]
    assert signal_ledger.resolve_pending("EURUSD", "5m", candles, path=path) == 1
    row = signal_ledger.stats(path=path)["sources"][0]
    assert row["wins"] == 1
    # +1.333R gross at the 2.0 ATR target, minus the 0.05R the round trip costs.
    assert row["mean_net_r"] == pytest.approx(1.2833, abs=1e-3)


def test_a_stop_hit_scores_minus_one_r_less_cost(tmp_path):
    path = tmp_path / "signals.sqlite3"
    signal_ledger.record_signal(
        instrument="EURUSD", timeframe="5m", source="engine", source_id="chronos_3_mini",
        direction="BUY", entry=1.1, atr=0.001, bar_timestamp=1000, cost_per_r=0.05, path=path)
    candles = [_bar(1000, 1.1, 1.1, 1.1), _bar(1060, 1.1002, 1.0984, 1.0986)]
    signal_ledger.resolve_pending("EURUSD", "5m", candles, path=path)
    row = signal_ledger.stats(path=path)["sources"][0]
    assert row["losses"] == 1
    assert row["mean_net_r"] == pytest.approx(-1.05, abs=1e-3)


def test_both_levels_in_one_bar_is_read_as_the_loss(tmp_path):
    """The order inside a bar is unknown, so the reading that cannot flatter a source wins."""
    path = tmp_path / "signals.sqlite3"
    signal_ledger.record_signal(
        instrument="EURUSD", timeframe="5m", source="engine", source_id="e",
        direction="BUY", entry=1.1, atr=0.001, bar_timestamp=1000, cost_per_r=0.0, path=path)
    candles = [_bar(1000, 1.1, 1.1, 1.1), _bar(1060, 1.103, 1.098, 1.101)]
    signal_ledger.resolve_pending("EURUSD", "5m", candles, path=path)
    assert signal_ledger.stats(path=path)["sources"][0]["mean_net_r"] == pytest.approx(-1.0)


def test_a_horizon_that_touches_nothing_is_scored_at_its_close(tmp_path):
    path = tmp_path / "signals.sqlite3"
    signal_ledger.record_signal(
        instrument="EURUSD", timeframe="5m", source="engine", source_id="e",
        direction="BUY", entry=1.1, atr=0.001, bar_timestamp=1000, cost_per_r=0.0, path=path)
    candles = [_bar(1000, 1.1, 1.1, 1.1),
               _bar(1060, 1.1002, 1.0998, 1.1),
               _bar(1120, 1.1002, 1.0998, 1.1),
               _bar(1180, 1.1002, 1.0998, 1.1),
               _bar(1240, 1.1004, 1.1000, 1.1003)]
    signal_ledger.resolve_pending("EURUSD", "5m", candles, path=path)
    row = signal_ledger.stats(path=path)["sources"][0]
    assert row["resolved"] == 1
    # The horizon is three bars, so the fourth bar is not part of the outcome: the row is
    # scored at the close of the third, which is the entry price, and the cost is all it paid.
    assert row["mean_net_r"] == pytest.approx(0.0, abs=1e-6)


def test_a_signal_is_only_scored_on_candles_after_its_own_bar(tmp_path):
    path = tmp_path / "signals.sqlite3"
    signal_ledger.record_signal(
        instrument="EURUSD", timeframe="5m", source="engine", source_id="e",
        direction="BUY", entry=1.1, atr=0.001, bar_timestamp=1000, path=path)
    # The same bar the signal was made on must not score it, however far it moved.
    assert signal_ledger.resolve_pending(
        "EURUSD", "5m", [_bar(1000, 1.2, 1.0, 1.2)], path=path) == 0
    assert signal_ledger.stats(path=path)["resolved"] == 0


def test_sources_are_counted_separately(tmp_path):
    path = tmp_path / "signals.sqlite3"
    for source, source_id, direction in (("engine", "chronos_3_mini", "BUY"),
                                         ("strategy", "donchian_atr_breakout", "SELL"),
                                         ("strategy", "macd_roc_momentum", "BUY")):
        signal_ledger.record_signal(
            instrument="EURUSD", timeframe="5m", source=source, source_id=source_id,
            direction=direction, entry=1.1, atr=0.001, bar_timestamp=1000, path=path)
    stats = signal_ledger.stats(path=path)
    assert stats["signals"] == 3
    assert len(stats["sources"]) == 3
    assert {row["source_id"] for row in stats["sources"]} == {
        "chronos_3_mini", "donchian_atr_breakout", "macd_roc_momentum"}


def test_a_trade_with_no_broker_close_is_scored_from_its_linked_signal(tmp_path):
    signals = tmp_path / "signals.sqlite3"
    trades = tmp_path / "exercise_trades.sqlite3"
    import exercise_trades
    candidate = {"idempotency_key": "tsl-abc", "candidate_id": "abc", "account_mode": "demo",
                 "instrument": "EURUSD", "timeframe": "5m", "direction": "BUY",
                 "engine_id": "chronos_3_mini"}
    prepared = {"entry": 1.1, "stop_loss": 1.0985, "take_profit": 1.102, "volume": "0.01"}
    exercise_trades.record_open(candidate, prepared, {"operation_id": "op-1"},
                               spread_pct=0.001, cost_per_r=0.05, now=1000, path=trades)
    signal_id = signal_ledger.record_signal(
        instrument="EURUSD", timeframe="5m", source="engine", source_id="chronos_3_mini",
        direction="BUY", entry=1.1, atr=0.001, bar_timestamp=1000, cost_per_r=0.05, path=signals)
    assert signal_id
    assert signal_ledger.attach_trade("tsl-abc", instrument="EURUSD", timeframe="5m",
                                      source="engine", source_id="chronos_3_mini",
                                      bar_timestamp=1000, path=signals) is True
    signal_ledger.resolve_pending(
        "EURUSD", "5m", [_bar(1000, 1.1, 1.1, 1.1), _bar(1060, 1.1025, 1.0998, 1.1025)],
        path=signals)
    performance = signal_ledger.performance(path=signals, trades_path=trades)
    engine = performance["trades"]["by_engine"][0]
    assert engine["engine_id"] == "chronos_3_mini"
    assert engine["tickets"] == 1
    assert engine["scored"] == 1
    assert engine["scored_from_linked_signal"] == 1
    assert engine["mean_net_r"] == pytest.approx(1.2833, abs=1e-3)
    assert performance["signals"]["sources"][0]["taken"] == 1
