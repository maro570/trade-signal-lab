"""The exercise journal counts trades with their cost, and ideas rather than receipts."""
from __future__ import annotations

import exercise_trades


def _open(db_path, *, instrument="BTCUSD", direction="buy", entry=100.0, stop=99.0,
          request_id="tsl-1", at=1_000_000, cost_per_r=0.1, spread=0.05):
    candidate = {"idempotency_key": request_id, "candidate_id": "c" + request_id,
                 "account_mode": "demo", "instrument": instrument, "timeframe": "15m",
                 "direction": direction}
    prepared = {"entry": entry, "stop_loss": stop, "take_profit": 102.0, "volume": "0.01"}
    return exercise_trades.record_open(candidate, prepared, {"operation_id": "op-1"},
                                       spread_pct=spread, cost_per_r=cost_per_r,
                                       now=at, path=db_path)


def test_a_win_is_recorded_net_of_the_cost(tmp_path):
    path = tmp_path / "trades.sqlite3"
    assert _open(path)
    exercise_trades.bind_position("pos-1", instrument="BTCUSD", direction="buy",
                                  now=1_000_010, path=path)
    result = exercise_trades.record_close("pos-1", exit_price=102.0, reason="target",
                                          now=1_000_100, path=path)
    assert result["result_r"] == 2.0
    assert result["cost_r"] == 0.1
    assert result["net_result_r"] == 1.9


def test_a_loss_is_negative_r_and_the_cost_is_still_charged(tmp_path):
    path = tmp_path / "trades.sqlite3"
    _open(path, request_id="tsl-2")
    exercise_trades.bind_position("pos-2", instrument="BTCUSD", direction="buy",
                                  now=1_000_010, path=path)
    result = exercise_trades.record_close("pos-2", exit_price=99.0, reason="stop",
                                          now=1_000_100, path=path)
    assert result["result_r"] == -1.0
    assert result["net_result_r"] == -1.1


def test_a_sell_uses_the_other_sign(tmp_path):
    path = tmp_path / "trades.sqlite3"
    _open(path, request_id="tsl-3", direction="sell")
    exercise_trades.bind_position("pos-3", instrument="BTCUSD", direction="sell",
                                  now=1_000_010, path=path)
    result = exercise_trades.record_close("pos-3", exit_price=99.0, reason="target",
                                          now=1_000_100, path=path)
    assert result["result_r"] == 1.0


def test_correlated_tickets_count_as_one_idea(tmp_path):
    path = tmp_path / "trades.sqlite3"
    for index, symbol in enumerate(("BTCUSD", "ETHUSD", "SOLUSD")):
        _open(path, instrument=symbol, request_id=f"tsl-idea-{index}", at=1_000_000 + index)
        exercise_trades.bind_position(f"pos-idea-{index}", instrument=symbol, direction="buy",
                                      now=1_000_010 + index, path=path)
        exercise_trades.record_close(f"pos-idea-{index}", exit_price=102.0, reason="target",
                                     now=1_000_100 + index, path=path)
    tally = exercise_trades.summary(path=path)
    assert tally["closed"] == 3
    assert tally["independent_ideas"] == 1
    assert tally["net_result_r"] == 5.7


def test_a_different_side_or_window_is_a_different_idea(tmp_path):
    path = tmp_path / "trades.sqlite3"
    _open(path, instrument="BTCUSD", request_id="a", at=1_000_000)
    _open(path, instrument="BTCUSD", direction="sell", request_id="b", at=1_000_000)
    _open(path, instrument="ETHUSD", request_id="c", at=1_000_000 + exercise_trades.IDEA_BUCKET_SECONDS)
    exercise_trades.bind_position("p-a", instrument="BTCUSD", direction="buy", now=1_000_010, path=path)
    exercise_trades.bind_position("p-b", instrument="BTCUSD", direction="sell", now=1_000_010, path=path)
    exercise_trades.bind_position("p-c", instrument="ETHUSD", direction="buy", now=1_000_010, path=path)
    for pid in ("p-a", "p-b", "p-c"):
        exercise_trades.record_close(pid, exit_price=99.5, reason="stop", now=1_000_200, path=path)
    tally = exercise_trades.summary(path=path)
    assert tally["closed"] == 3
    assert tally["independent_ideas"] == 3


def test_a_close_without_a_bound_position_changes_nothing(tmp_path):
    path = tmp_path / "trades.sqlite3"
    _open(path)
    assert exercise_trades.record_close("unknown-position", exit_price=101.0, reason="stop",
                                        now=1_000_200, path=path) is None
    assert exercise_trades.summary(path=path)["open"] == 1


def test_the_summary_says_when_receipts_are_not_independent(tmp_path):
    path = tmp_path / "trades.sqlite3"
    for index in range(2):
        _open(path, instrument="BTCUSD", request_id=f"r{index}", at=1_000_000 + index)
        exercise_trades.bind_position(f"pp{index}", instrument="BTCUSD", direction="buy",
                                      now=1_000_010 + index, path=path)
        exercise_trades.record_close(f"pp{index}", exit_price=101.0, reason="target",
                                     now=1_000_100 + index, path=path)
    tally = exercise_trades.summary(path=path)
    assert tally["closed"] == 2 and tally["independent_ideas"] == 1
    assert "count ideas" in tally["sample_note"]
