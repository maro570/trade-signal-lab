"""Ask the broker for the bars we do not hold, not for 512 bars to learn one.

The broker's 429 on these fetches is the sweep's throughput ceiling: a full pass was 172
slots x 513 bars. The delta path must never be the reason a window is wrong, so every case
that makes it untrustworthy falls back to the whole window.
"""
import time
from datetime import datetime, timezone

import candle_cache
import main

INTERVAL = 300
COUNT = 512


def _stamps_ending_at(end_ts, count):
    return [end_ts - INTERVAL * (count - 1 - index) for index in range(count)]


def _bars(stamps):
    return [{"time": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
             "open": 1.1, "high": 1.1002, "low": 1.0998, "close": 1.1} for stamp in stamps]


class FakeClient:
    def __init__(self, stamps):
        self.stamps = list(stamps)
        self.calls = []

    def read_candles(self, instrument, timeframe, start, count, price_type):
        assert price_type == "bid"
        start_ts = int(datetime.fromisoformat(start.replace("Z", "+00:00")).timestamp())
        rows = [stamp for stamp in self.stamps if stamp >= start_ts][:count]
        self.calls.append({"start": start_ts, "count": count, "returned": len(rows)})
        return {"candles": _bars(rows)}


def _fresh():
    candle_cache.reset_shared()
    main._CANDLE_FETCH_STATS.update({key: 0 for key in main._CANDLE_FETCH_STATS})


def _last_closed():
    now = int(time.time())
    return (now // INTERVAL) * INTERVAL - INTERVAL


def test_a_cold_cache_asks_for_the_whole_window():
    _fresh()
    end = _last_closed() - INTERVAL          # one bar behind, so the delta has work to do
    client = FakeClient(_stamps_ending_at(end, COUNT))
    out = main._auto_live_candles(client, "EURUSD", "5m", COUNT)
    assert len(out) == COUNT
    assert len(client.calls) == 1
    assert client.calls[0]["count"] == COUNT + 1 and client.calls[0]["returned"] == COUNT
    assert client.calls[0]["start"] <= out[0].timestamp
    assert main.candle_fetch_stats()["full_series"] == 1


def test_a_warm_cache_asks_only_for_the_bars_it_does_not_hold():
    _fresh()
    end = _last_closed() - INTERVAL
    client = FakeClient(_stamps_ending_at(end, COUNT))
    main._auto_live_candles(client, "EURUSD", "5m", COUNT)
    # The bar that has since closed is now available.
    client.stamps.append(_last_closed())
    out = main._auto_live_candles(client, "EURUSD", "5m", COUNT)
    delta_call = client.calls[-1]
    assert delta_call["count"] <= 4                     # a couple of bars, not 513
    assert delta_call["start"] == end + INTERVAL        # exactly the bar after the last held
    assert len(out) == COUNT
    assert out[-1].timestamp >= end + INTERVAL
    stats = main.candle_fetch_stats()
    assert stats["delta_series"] == 1 and stats["full_series"] == 1


def test_an_empty_delta_falls_back_to_the_whole_window():
    _fresh()
    end = _last_closed() - INTERVAL
    client = FakeClient(_stamps_ending_at(end, COUNT))
    main._auto_live_candles(client, "EURUSD", "5m", COUNT)
    before = len(client.calls)
    out = main._auto_live_candles(client, "EURUSD", "5m", COUNT)   # nothing new is offered
    assert client.calls[before]["count"] <= 4            # the delta it could not use
    assert client.calls[before + 1]["count"] == COUNT + 1   # then the whole window
    assert len(out) == COUNT
    assert main.candle_fetch_stats()["delta_fallbacks"] == 1


def test_a_hole_at_the_seam_is_fetched_whole_and_then_refused_by_the_gap_guard():
    """The delta cannot paper over a hole: it falls back, and the full window refuses the pair."""
    import pytest
    _fresh()
    end = _last_closed() - INTERVAL * 2      # two bars behind, so both new bars are closed
    client = FakeClient(_stamps_ending_at(end, COUNT))
    main._auto_live_candles(client, "EURUSD", "5m", COUNT)
    # The bar right after the one we hold never arrives, and the next one does.
    client.stamps.append(end + INTERVAL * 2)
    before = len(client.calls)
    with pytest.raises(ValueError, match="exness_recent_candle_gap_detected"):
        main._auto_live_candles(client, "EURUSD", "5m", COUNT)
    assert client.calls[before]["count"] <= 4               # the delta it could not use
    assert client.calls[before + 1]["count"] == COUNT + 1   # then the whole window
    assert main.candle_fetch_stats()["delta_fallbacks"] == 1


def test_the_seam_is_judged_before_the_recent_bars_are():
    """A hole at the join is invisible to the last-three-bar check, so it is checked itself."""
    import pytest
    _fresh()
    end = _last_closed() - INTERVAL * 3
    held = [main.Candle(timestamp=stamp, open=1.1, high=1.1002, low=1.0998, close=1.1)
            for stamp in _stamps_ending_at(end, 5)]
    client = FakeClient([end + INTERVAL * 2])
    with pytest.raises(ValueError, match="candle_delta_seam_gap"):
        main._auto_live_candles_delta(client, "EURUSD", "5m", COUNT, held, "k")


def test_a_series_far_behind_is_fetched_whole_rather_than_chained():
    _fresh()
    end = _last_closed() - INTERVAL
    client = FakeClient(_stamps_ending_at(_last_closed(), COUNT))
    key = main._candle_history_key(client, "EURUSD", "5m")
    stale_end = _last_closed() - INTERVAL * 20
    candle_cache.series_put(key, [
        main.Candle(timestamp=stamp, open=1.1, high=1.1002, low=1.0998, close=1.1)
        for stamp in _stamps_ending_at(stale_end, COUNT)])
    main._auto_live_candles(client, "EURUSD", "5m", COUNT)
    assert client.calls[-1]["count"] == COUNT + 1
    assert main.candle_fetch_stats()["delta_fallbacks"] == 1


def test_the_series_store_is_cleared_with_the_fetch_cache():
    _fresh()
    client = FakeClient(_stamps_ending_at(_last_closed() - INTERVAL, COUNT))
    main._auto_live_candles(client, "EURUSD", "5m", COUNT)
    assert candle_cache.series_get(main._candle_history_key(client, "EURUSD", "5m"))
    candle_cache.reset_shared()
    assert candle_cache.series_get(main._candle_history_key(client, "EURUSD", "5m")) is None


def test_a_series_that_is_already_current_costs_no_request_at_all():
    _fresh()
    end = _last_closed()
    client = FakeClient(_stamps_ending_at(end, COUNT))
    main._auto_live_candles(client, "EURUSD", "5m", COUNT)
    before = len(client.calls)
    out = main._auto_live_candles(client, "EURUSD", "5m", COUNT)
    assert len(client.calls) == before          # nothing was asked for
    assert out[-1].timestamp == end
    assert len(out) == COUNT
    stats = main.candle_fetch_stats()
    assert stats["delta_series"] == 1 and stats["delta_fallbacks"] == 0
