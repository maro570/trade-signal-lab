"""The feed record: one row per bar, once, and a backfill that says how far it reached.

The question these hold is the one the store exists for: does the recorder write what the
broker said, exactly once, and can that be read back? A second poll must not duplicate the
bar, a restart must not lose it, an unreadable quote must not become a cheap one, and the
backfill must report the depth the broker gave rather than the depth it asked for.
"""
from datetime import datetime

import pytest

import cost_probe
import feed_recorder


class Candle:
    def __init__(self, timestamp, open=100.0, high=100.5, low=99.5, close=100.0, volume=10.0):
        self.timestamp, self.open, self.high = timestamp, open, high
        self.low, self.close, self.volume = low, close, volume


def _series(newest_ts, count=30, seconds=300):
    return [Candle(newest_ts - (count - 1 - index) * seconds) for index in range(count)]


class Ticks:
    def __init__(self, quotes):
        self.quotes = list(quotes)
        self.reads = 0

    def read_tick(self, instrument):
        quote = self.quotes[min(self.reads, len(self.quotes) - 1)]
        self.reads += 1
        if isinstance(quote, Exception):
            raise quote
        return quote


class Broker:
    """The candle endpoint, forward from the start it is given, clipped to what it still holds."""

    def __init__(self, newest_ts, *, seconds=300, held_bars=9):
        self.newest = int(newest_ts)
        self.seconds = int(seconds)
        self.oldest = self.newest - (int(held_bars) - 1) * self.seconds
        self.pages = []

    def read_candles(self, instrument, timeframe, start, count, price_type="bid"):
        start_ts = int(datetime.fromisoformat(start).timestamp())
        begin = max(start_ts, self.oldest)
        end = min(start_ts + int(count) * self.seconds, self.newest + self.seconds)
        rows, stamp = [], begin
        while stamp < end:
            rows.append({"timestamp": stamp, "open": 100.0, "high": 100.5,
                         "low": 99.5, "close": 100.0, "volume": 1.0})
            stamp += self.seconds
        self.pages.append((start_ts, len(rows)))
        return {"candles": rows}


NOW = 1_800_000_000            # divisible by 300, so the newest closed 5m bar is NOW - 300
NEWEST_CLOSED = NOW - 300


def test_the_bar_is_written_once_however_often_it_is_polled(tmp_path):
    path = tmp_path / "feed.sqlite3"
    client = Ticks([{"bid": "100", "ask": "100.02"}])
    candles = _series(NEWEST_CLOSED)
    first = feed_recorder.record_slot(client, "EURUSD", "5m", candles, account_mode="demo",
                                      path=path, now=NOW, samples=1)
    assert first["recorded"] is True and first["bar_ts"] == NEWEST_CLOSED
    second = feed_recorder.record_slot(client, "EURUSD", "5m", candles, account_mode="demo",
                                       path=path, now=NOW + 60, samples=1)
    assert second["recorded"] is False and second["reason"] == "already_recorded"
    status = cost_probe.feed_status(path=path)
    assert status["rows"] == 1 and status["bars"] == 1
    assert status["newest_bar_ts"] == NEWEST_CLOSED


def test_the_row_carries_the_bar_the_quote_and_the_account(tmp_path):
    path = tmp_path / "feed.sqlite3"
    client = Ticks([{"bid": "1.1000", "ask": "1.1002"}])
    feed_recorder.record_slot(client, "EURUSD", "5m", _series(NEWEST_CLOSED),
                              account_mode="demo", path=path, now=NOW, samples=1)
    depths = cost_probe.slot_depths(path=path)
    assert depths == [{"instrument": "EURUSD", "timeframe": "5m", "bars": 1, "measured": 1,
                       "oldest_bar_ts": NEWEST_CLOSED, "newest_bar_ts": NEWEST_CLOSED}]
    status = cost_probe.feed_status(path=path)
    assert status["by_account"]["demo"]["rows"] == 1
    assert status["by_source"]["live"] == 1
    assert status["by_frame"]["5m"]["newest_bar_ts"] == NEWEST_CLOSED


def test_the_same_bar_on_another_account_is_its_own_row(tmp_path):
    path = tmp_path / "feed.sqlite3"
    client = Ticks([{"bid": "100", "ask": "100.02"}])
    candles = _series(NEWEST_CLOSED)
    feed_recorder.record_slot(client, "EURUSD", "5m", candles, account_mode="demo",
                              path=path, now=NOW, samples=1)
    feed_recorder.record_slot(client, "EURUSD", "5m", candles, account_mode="real",
                              path=path, now=NOW, samples=1)
    assert cost_probe.feed_status(path=path)["rows"] == 2


def test_an_unreadable_quote_is_stored_as_missing_not_as_cheap(tmp_path):
    path = tmp_path / "feed.sqlite3"
    client = Ticks([RuntimeError("no tick")])
    outcome = feed_recorder.record_slot(client, "EURUSD", "5m", _series(NEWEST_CLOSED),
                                        account_mode="demo", path=path, now=NOW, samples=1)
    assert outcome["recorded"] is True          # the bar happened; only the quote is missing
    assert outcome["spread_pct"] is None and outcome["cost_per_r"] is None
    status = cost_probe.feed_status(path=path)
    assert status["bars"] == 1 and status["measured"] == 0
    # A bar with no measurement must not become a cost-per-R row for the pruning rule.
    assert cost_probe.feed_profile(path=path) == {}


def test_a_restart_re_reads_the_window_and_writes_nothing_new(tmp_path):
    path = tmp_path / "feed.sqlite3"
    client = Ticks([{"bid": "100", "ask": "100.02"}])
    candles = _series(NEWEST_CLOSED)
    feed_recorder.record_slot(client, "EURUSD", "5m", candles, account_mode="demo",
                              path=path, now=NOW, samples=1)
    held = cost_probe.newest_bar_by_slot(path=path)
    # The same window after a restart is not due: the bar it holds is the newest closed one.
    assert feed_recorder.due_slots([("EURUSD", "5m")], held, NOW, budget=5) == []
    # One interval later the next bar is due, and the sequence continues from where it was.
    assert feed_recorder.due_slots([("EURUSD", "5m")], held, NOW + 300, budget=5) == [
        ("EURUSD", "5m")]


def test_a_pass_records_only_what_the_budget_allows(tmp_path):
    path = tmp_path / "feed.sqlite3"
    client = Ticks([{"bid": "100", "ask": "100.02"}])
    pairs = [("EURUSD", "5m"), ("GBPUSD", "5m"), ("USDJPY", "5m")]
    outcome = feed_recorder.run_pass(
        client, ["EURUSD", "GBPUSD", "USDJPY"], account_mode="demo", path=path, now=NOW,
        budget=2, backfill_slots_allowed=0,
        fetch_candles=lambda instrument, timeframe: _series(NEWEST_CLOSED),
        sleep=lambda _s: None)
    # Three instruments across the three recorded frames: nine slots, two of them served.
    assert outcome["slots_considered"] == 9 and outcome["slots_due"] == 2
    assert len(outcome["recorded"]) == 2
    assert cost_probe.feed_status(path=path)["rows"] == 2


def test_a_closed_instrument_is_not_recorded(tmp_path):
    path = tmp_path / "feed.sqlite3"
    outcome = feed_recorder.run_pass(
        Ticks([{"bid": "100", "ask": "100.02"}]), ["EURUSD"], account_mode="demo",
        path=path, now=NOW, budget=2, backfill_slots_allowed=0,
        fetch_candles=lambda instrument, timeframe: _series(NEWEST_CLOSED),
        is_open=lambda name: False, sleep=lambda _s: None)
    assert outcome["slots_due"] == 0
    assert cost_probe.feed_status(path=path)["rows"] == 0


def test_a_throttle_ends_the_pass_instead_of_hammering_it(tmp_path):
    path = tmp_path / "feed.sqlite3"

    def fetch(instrument, timeframe):
        raise RuntimeError("HTTP 429 retry_after_seconds=60")

    outcome = feed_recorder.run_pass(
        Ticks([{"bid": "100", "ask": "100.02"}]), ["EURUSD", "GBPUSD"], account_mode="demo",
        path=path, now=NOW, budget=2, backfill_slots_allowed=0, fetch_candles=fetch,
        sleep=lambda _s: None)
    assert outcome["throttled"] is True
    assert len(outcome["skipped"]) == 1        # stopped at the first refusal
    assert cost_probe.feed_status(path=path)["rows"] == 0


def test_the_backfill_reaches_the_end_of_what_the_broker_holds(tmp_path):
    path = tmp_path / "feed.sqlite3"
    broker = Broker(NEWEST_CLOSED, held_bars=9)
    result = feed_recorder.backfill_slot(broker, "EURUSD", "5m", account_mode="demo",
                                         path=path, now=NOW, bars=4, pages=6)
    assert result["bars_written"] == 9
    assert result["oldest_bar_ts"] == NEWEST_CLOSED - 8 * 300
    assert result["newest_bar_ts"] == NEWEST_CLOSED
    assert result["pages"] == 3
    assert result["reached_broker_limit"] is True     # it stopped where the broker ran out
    depths = cost_probe.slot_depths(path=path)
    assert depths[0]["bars"] == 9
    # Backfilled bars carry no quote, so they are history, not measurement.
    assert depths[0]["measured"] == 0
    assert cost_probe.feed_status(path=path)["by_source"]["backfill"] == 9


def test_the_backfill_stops_at_a_short_page_and_says_so(tmp_path):
    path = tmp_path / "feed.sqlite3"
    broker = Broker(NEWEST_CLOSED, held_bars=5)
    result = feed_recorder.backfill_slot(broker, "EURUSD", "5m", account_mode="demo",
                                         path=path, now=NOW, bars=4, pages=6)
    assert result["reached_broker_limit"] is True
    assert result["pages"] == 2
    assert result["oldest_bar_ts"] == NEWEST_CLOSED - 4 * 300


def test_a_backfill_does_not_duplicate_what_the_recorder_already_holds(tmp_path):
    path = tmp_path / "feed.sqlite3"
    client = Ticks([{"bid": "100", "ask": "100.02"}])
    feed_recorder.record_slot(client, "EURUSD", "5m", _series(NEWEST_CLOSED),
                              account_mode="demo", path=path, now=NOW, samples=1)
    result = feed_recorder.backfill_slot(Broker(NEWEST_CLOSED, held_bars=3), "EURUSD", "5m",
                                         account_mode="demo", path=path, now=NOW,
                                         bars=4, pages=3)
    assert result["bars_written"] == 2          # the three held bars, one already recorded
    assert cost_probe.feed_status(path=path)["rows"] == 3


def test_a_broker_fault_on_the_backfill_is_reported_not_raised(tmp_path):
    class Broken:
        def read_candles(self, *args, **kwargs):
            raise RuntimeError("boom")

    result = feed_recorder.backfill_slot(Broken(), "EURUSD", "5m", account_mode="demo",
                                         path=tmp_path / "feed.sqlite3", now=NOW)
    assert result["bars_written"] == 0
    assert result["reason"] == "broker_error:RuntimeError"


def test_the_recorder_walks_the_frames_the_sweep_trades(monkeypatch):
    monkeypatch.delenv("FEED_RECORDER_TIMEFRAMES", raising=False)
    assert feed_recorder.frames() == ("5m", "15m", "1h")
    monkeypatch.setenv("FEED_RECORDER_TIMEFRAMES", "1h, nonsense")
    assert feed_recorder.frames() == ("1h",)


def test_the_oldest_slot_is_served_first(tmp_path):
    path = tmp_path / "feed.sqlite3"
    client = Ticks([{"bid": "100", "ask": "100.02"}])
    feed_recorder.record_slot(client, "EURUSD", "5m", _series(NEWEST_CLOSED),
                              account_mode="demo", path=path, now=NOW - 3600, samples=1)
    feed_recorder.record_slot(client, "GBPUSD", "5m", _series(NEWEST_CLOSED),
                              account_mode="demo", path=path, now=NOW - 600, samples=1)
    held = cost_probe.newest_bar_by_slot(path=path)
    due = feed_recorder.due_slots([("GBPUSD", "5m"), ("EURUSD", "5m")], held, NOW, budget=1)
    assert due == [("EURUSD", "5m")]        # twelve intervals behind against two
