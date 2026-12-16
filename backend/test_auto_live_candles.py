"""Candle paging and freshness tolerance for the auto-live scanner.

Exness returns candles forward from the requested start and only with the history
the account still holds. A 513-bar window of 15m spans about eight calendar days,
so a weekend inside it leaves the account short by a couple of hundred bars and
the old code failed the pair. These tests pin the paging and the lag tolerance.
"""
import time

import main


def _candle(ts, close=1.1):
    return {"time": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(ts)),
            "open": close, "high": close, "low": close, "close": close, "volume": 1}


class _PagedClient:
    """Returns whatever history it is given, page by page, newest window first."""

    def __init__(self, history):
        self.history = sorted(history)
        self.calls = []

    def read_candles(self, instrument, timeframe, start, count, price_type):
        self.calls.append(start)
        start_ts = int(time.mktime(time.strptime(start[:19], "%Y-%m-%dT%H:%M:%S"))) - time.timezone
        window = [ts for ts in self.history if ts >= start_ts][:count]
        return {"candles": [_candle(ts) for ts in window]}


def _series(seconds, bars, end_ts):
    return [end_ts - seconds * index for index in range(bars)][::-1]


def test_short_window_pages_back_until_the_count_is_met():
    seconds = 900
    now = int(time.time())
    last_closed = (now // seconds) * seconds - seconds
    # A weekend gap of 192 bars sits between the recent 200 bars and 500 older
    # ones, so the first 513-bar window cannot reach far enough back on its own.
    older_end = last_closed - seconds * (200 + 192)
    history = _series(seconds, 200, last_closed) + _series(seconds, 500, older_end)
    client = _PagedClient(history)

    out = main._auto_live_candles(client, "EURUSD", "15m", count=513)

    assert len(out) == 513
    assert len(client.calls) >= 2, "it should have walked back for a second window"
    stamps = [candle.timestamp for candle in out]
    assert stamps == sorted(stamps)
    assert len(set(stamps)) == len(stamps)


def test_history_that_cannot_supply_the_count_still_fails_closed():
    seconds = 900
    now = int(time.time())
    last_closed = (now // seconds) * seconds - seconds
    client = _PagedClient(_series(seconds, 120, last_closed))

    try:
        main._auto_live_candles(client, "EURUSD", "15m", count=513)
    except ValueError as exc:
        assert "insufficient_completed_exness_candles" in str(exc)
    else:  # pragma: no cover - the pair must never pass on thin history
        raise AssertionError("a pair with too little history must fail")


def test_a_lagging_feed_within_one_extra_interval_is_accepted():
    seconds = 300
    now = int(time.time())
    # Newest closed candle is two intervals old: 631 seconds was measured live on
    # the 5m feed, against the old limit of 600.
    last_closed = (now // seconds) * seconds - seconds * 2
    client = _PagedClient(_series(seconds, 600, last_closed))

    out = main._auto_live_candles(client, "EURUSD", "5m", count=513)

    assert len(out) == 513
    assert out[-1].timestamp == last_closed


def test_a_dead_feed_is_still_refused():
    seconds = 300
    now = int(time.time())
    last_closed = (now // seconds) * seconds - seconds * 5
    client = _PagedClient(_series(seconds, 600, last_closed))

    try:
        main._auto_live_candles(client, "EURUSD", "5m", count=513)
    except ValueError as exc:
        assert "exness_latest_closed_candle_is_stale" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a stale feed must still fail")
