"""A run of losses stops new entries, and never stops an exit."""
import loss_lockouts as ll

NOW = 1_700_000_000.0


def _stop(symbol, ago):
    return {"symbol": symbol, "status": "stop", "closed_at": NOW - ago}


def test_three_stop_outs_within_a_day_lock_the_book():
    closes = [_stop("EURUSD", 100), _stop("GBPUSD", 5000), _stop("XAUUSD", 9000)]
    decision = ll.check(symbol="USDJPY", timeframe="5m", now=NOW, closes=closes,
                        interval_seconds=300)
    assert decision["allowed"] is False
    assert decision["rule"] == "stop_out_run"
    assert decision["stop_outs"] == 3


def test_two_stop_outs_do_not_lock_it():
    closes = [_stop("EURUSD", 100), _stop("GBPUSD", 5000)]
    assert ll.check(symbol="USDJPY", timeframe="5m", now=NOW, closes=closes)["allowed"] is True


def test_a_stop_older_than_a_day_does_not_count():
    closes = [_stop("EURUSD", 100), _stop("GBPUSD", 5000), _stop("XAUUSD", 90_000)]
    assert ll.check(symbol="USDJPY", timeframe="5m", now=NOW, closes=closes)["allowed"] is True


def test_the_lock_expires_after_its_candles():
    closes = [_stop("EURUSD", 100), _stop("GBPUSD", 200), _stop("XAUUSD", 300)]
    locked = ll.check(symbol="USDJPY", timeframe="5m", now=NOW, closes=closes, interval_seconds=300)
    assert locked["allowed"] is False
    after = ll.check(symbol="USDJPY", timeframe="5m", now=locked["locked_until"] + 1,
                     closes=closes, interval_seconds=300)
    assert after["allowed"] is True


def test_five_percent_down_from_the_day_open_locks_until_tomorrow():
    decision = ll.check(symbol="EURUSD", timeframe="5m", now=NOW, closes=[],
                        equity={"day_open": 5000.0, "current": 4740.0})
    assert decision["allowed"] is False
    assert decision["rule"] == "daily_drawdown"
    assert decision["drawdown_pct"] == 5.2


def test_an_unknown_equity_cannot_trip_the_drawdown_rule():
    assert ll.check(symbol="EURUSD", timeframe="5m", now=NOW, closes=[],
                    equity={})["allowed"] is True


def test_a_symbol_rests_one_candle_after_its_own_close():
    closes = [{"symbol": "EURUSD", "status": "target", "closed_at": NOW - 60}]
    blocked = ll.check(symbol="EURUSD", timeframe="5m", now=NOW, closes=closes, interval_seconds=300)
    assert blocked["rule"] == "symbol_cooldown"
    other = ll.check(symbol="GBPUSD", timeframe="5m", now=NOW, closes=closes, interval_seconds=300)
    assert other["allowed"] is True


def test_a_negative_result_counts_as_a_stop_out_even_without_the_word():
    closes = [{"symbol": "EURUSD", "result_pct": -0.4, "closed_at": NOW - 10},
              {"symbol": "GBPUSD", "result_pct": -0.2, "closed_at": NOW - 20},
              {"symbol": "XAUUSD", "result_pct": -0.3, "closed_at": NOW - 30}]
    assert ll.check(symbol="USDJPY", timeframe="5m", now=NOW, closes=closes)["rule"] == "stop_out_run"


def test_the_module_has_no_way_to_block_an_exit():
    """An exit is never checked here: there is no exit function to deny one with."""
    assert not hasattr(ll, "check_exit")
    assert not hasattr(ll, "block_exit")
