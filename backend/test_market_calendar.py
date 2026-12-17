"""A session break is the market's, not missing data; a dead feed is still a dead feed."""
from datetime import datetime, timezone

import main
import market_calendar

# Captured from the broker's own instrument conditions, shaped as the broker states them:
# metals shut 21:58-23:00 UTC every trading day and all weekend; majors shut only for the
# weekend.
def _week(break_start=None, break_end=None, friday_close="21:57:59", sunday_open="22:05:00"):
    days = ["Mon", "Tue", "Wed", "Thu"]
    rows = []
    for day in days:
        if break_start is None:
            rows.append({"trade_mode": "enabled", "week_start_time": f"{day}, 00:00:00",
                         "week_end_time": f"{day}, 23:59:59"})
        else:
            rows.append({"trade_mode": "enabled", "week_start_time": f"{day}, 00:00:00",
                         "week_end_time": f"{day}, {break_start}"})
            rows.append({"trade_mode": "trading_disabled", "week_start_time": f"{day}, {break_start}",
                         "week_end_time": f"{day}, {break_end}"})
            rows.append({"trade_mode": "enabled", "week_start_time": f"{day}, {break_end}",
                         "week_end_time": f"{day}, 23:59:59"})
    rows.append({"trade_mode": "enabled", "week_start_time": "Fri, 00:00:00",
                 "week_end_time": f"Fri, {friday_close}"})
    rows.append({"trade_mode": "trading_disabled", "week_start_time": f"Fri, {friday_close}",
                 "week_end_time": "Fri, 23:59:59"})
    rows.append({"trade_mode": "trading_disabled", "week_start_time": "Sat, 00:00:00",
                 "week_end_time": "Sat, 23:59:59"})
    rows.append({"trade_mode": "trading_disabled", "week_start_time": "Sun, 00:00:00",
                 "week_end_time": f"Sun, {sunday_open}"})
    rows.append({"trade_mode": "enabled", "week_start_time": f"Sun, {sunday_open}",
                 "week_end_time": "Sun, 23:59:59"})
    return rows


XAUUSD_SESSIONS = _week("21:58:00", "23:00:29")
EURUSD_SESSIONS = _week()


def _ts(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


def setup_function():
    market_calendar.clear_cache()


def test_the_metals_break_is_read_from_the_broker_calendar():
    spans = market_calendar.normalise(XAUUSD_SESSIONS)
    assert market_calendar.is_open(spans, _ts("2026-12-17T21:00:00")) is True
    assert market_calendar.is_open(spans, _ts("2026-12-17T22:30:00")) is False
    assert market_calendar.is_open(spans, _ts("2026-12-17T23:30:00")) is True
    assert market_calendar.is_open(spans, _ts("2026-12-17T12:00:00")) is True


def test_a_pair_without_a_daily_break_has_no_closed_seconds_midweek():
    spans = market_calendar.normalise(EURUSD_SESSIONS)
    assert market_calendar.closed_seconds(spans, _ts("2026-12-17T19:00:00"), _ts("2026-12-17T23:00:00")) == 0.0


def test_the_break_counts_as_closed_time():
    spans = market_calendar.normalise(XAUUSD_SESSIONS)
    closed = market_calendar.closed_seconds(spans, _ts("2026-12-17T21:00:00"), _ts("2026-12-17T23:30:00"))
    assert 3500 <= closed <= 7300          # the 21:58-23:00 hole, sampled


def test_no_calendar_means_no_allowance():
    assert market_calendar.closed_seconds(None, 0, 10_000) == 0.0
    assert market_calendar.sessions_from_conditions({}) is None


def test_an_unreadable_calendar_never_raises():
    class Client:
        def read_instrument_conditions(self, instrument):
            raise RuntimeError("broker said no")
    assert market_calendar.sessions_for(Client(), "XAUUSD") is None


class _PagedClient:
    """A candle feed that answers pages, plus the instrument's calendar when asked."""

    def __init__(self, candles, conditions=None):
        self._candles = candles
        self._conditions = conditions or {}

    def read_candles(self, instrument, timeframe, start, count, price_type="bid"):
        return {"candles": [c for c in self._candles if c["timestamp"] >= int(_ts(start))][:count]}

    def read_instrument_conditions(self, instrument):
        return self._conditions.get(instrument, {})


def _series(seconds, count, last_closed, *, gap_at=None, gap_seconds=0):
    rows = []
    for index in range(count):
        stamp = last_closed - seconds * (count - 1 - index)
        if gap_at is not None and stamp > gap_at:
            stamp += gap_seconds
        rows.append({"timestamp": stamp, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
                     "volume": 1.0})
    return rows


def _closure_at(moment_ts, *, closure_seconds):
    """A week that trades continuously except for one closure at this moment."""
    moment = datetime.fromtimestamp(float(moment_ts), timezone.utc)
    day = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][moment.weekday()]
    start = moment.strftime("%H:%M:%S")
    end = datetime.fromtimestamp(float(moment_ts) + closure_seconds, timezone.utc).strftime("%H:%M:%S")
    return [{"trade_mode": "enabled", "week_start_time": f"{day}, 00:00:00", "week_end_time": f"{day}, {start}"},
            {"trade_mode": "trading_disabled", "week_start_time": f"{day}, {start}",
             "week_end_time": f"{day}, {end}"},
            {"trade_mode": "enabled", "week_start_time": f"{day}, {end}", "week_end_time": f"{day}, 23:59:59"}]


def test_a_hole_the_calendar_explains_is_not_a_gap():
    """A two-hour hole in a one-hour series is the session when the broker says it is."""
    seconds, now = 3600, int(datetime.now(timezone.utc).timestamp())
    last_closed = (now // seconds) * seconds - seconds
    break_start = last_closed - seconds * 2
    rows = _series(seconds, 600, last_closed, gap_at=break_start, gap_seconds=seconds)
    conditions = {"XAUUSD": {"trade_sessions": _closure_at(break_start, closure_seconds=seconds)}}
    client = _PagedClient(rows, conditions)
    out = main._auto_live_candles(client, "XAUUSD", "1h", count=513)
    assert len(out) == 513
    assert out[-1].timestamp == last_closed


def test_the_same_hole_is_still_refused_without_a_closure_behind_it():
    seconds, now = 3600, int(datetime.now(timezone.utc).timestamp())
    last_closed = (now // seconds) * seconds - seconds
    break_start = last_closed - seconds * 2
    rows = _series(seconds, 600, last_closed, gap_at=break_start, gap_seconds=seconds)
    client = _PagedClient(rows, {"EURUSD": {"trade_sessions": _week()}})
    try:
        main._auto_live_candles(client, "EURUSD", "1h", count=513)
    except ValueError as exc:
        assert "exness_recent_candle_gap_detected" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a hole with no closure behind it must still fail")


def test_a_dead_feed_is_refused_even_with_a_calendar_loaded():
    seconds, now = 3600, int(datetime.now(timezone.utc).timestamp())
    last_closed = (now // seconds) * seconds - seconds * 9
    rows = _series(seconds, 600, last_closed)
    client = _PagedClient(rows, {"XAUUSD": {"trade_sessions": _week()}})
    try:
        main._auto_live_candles(client, "XAUUSD", "1h", count=513)
    except ValueError as exc:
        assert "exness_latest_closed_candle_is_stale" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a feed that has stopped must still fail")


def test_an_old_newest_candle_is_accepted_when_the_closure_covers_the_wait():
    """After a break the newest closed candle is old by exactly the break."""
    seconds, now = 300, int(datetime.now(timezone.utc).timestamp())
    last_closed = (now // seconds) * seconds - seconds * 13     # 12 intervals past the close
    rows = _series(seconds, 700, last_closed)
    conditions = {"XAUUSD": {"trade_sessions": _closure_at(last_closed + seconds, closure_seconds=3600)}}
    client = _PagedClient(rows, conditions)
    out = main._auto_live_candles(client, "XAUUSD", "5m", count=513)
    assert out[-1].timestamp == last_closed
