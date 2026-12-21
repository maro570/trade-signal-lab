"""The daily series for the journal: resampling, seeding and never rewriting a held day."""
import sqlite3
import time

import btc_trend_bars as module

DAY = 86400
START = 1704067200  # 2024-01-01T00:00:00Z


def _candles(day_start, hours=24, close=100.0):
    return [{"timestamp": day_start + hour * 3600, "close": close + hour} for hour in range(hours)]


def test_resampling_keeps_the_last_close_of_each_complete_day():
    now = START + 3 * DAY + 5 * 3600
    hourly = [(START + hour * 3600, 100.0 + hour) for hour in range(24)]
    hourly += [(START + DAY + hour * 3600, 200.0 + hour) for hour in range(24)]
    hourly += [(START + 3 * DAY + hour * 3600, 300.0) for hour in range(5)]  # today, incomplete
    daily = module.resample_daily(hourly, now=now)
    assert daily == [(START, 123.0), (START + DAY, 223.0)]


def test_a_day_already_held_is_not_rewritten(tmp_path):
    path = tmp_path / "bars.sqlite3"
    assert module._store([(START, 100.0)], "yahoo:BTC-USD", path=path, now=START) == 1
    assert module._store([(START, 999.0)], "exness:H1", path=path, now=START) == 0
    assert module.daily_bars(path=path) == [(START, 100.0)]
    assert module.sources(path=path) == {"yahoo:BTC-USD": 1}


class FakeClient:
    def __init__(self, candles):
        self.candles = candles
        self.calls = []

    def read_candles(self, instrument, timeframe, start, count, price_type="bid"):
        self.calls.append((instrument, timeframe, count))
        return {"candles": self.candles}


def test_the_broker_update_stores_completed_days_only(tmp_path):
    path = tmp_path / "bars.sqlite3"
    now = START + 2 * DAY
    client = FakeClient(_candles(START) + _candles(START + DAY, close=200.0))
    out = module.update_from_broker(client, path=path, now=now)
    assert out["days_stored"] == 2 and client.calls[0][1] == "H1"
    assert module.daily_bars(path=path) == [(START, 123.0), (START + DAY, 223.0)]


def test_ensure_seeds_only_while_the_series_is_short(tmp_path, monkeypatch):
    path = tmp_path / "bars.sqlite3"
    calls = {"seed": 0}

    def fake_seed(*, path=None, need=0, now=None, timeout=60.0):
        calls["seed"] += 1
        rows = [(START + index * DAY, 100.0 + index) for index in range(need)]
        module._store(rows, "yahoo:BTC-USD", path=path, now=now)
        return {"series_days": need, "days_stored": need, "source": "yahoo:BTC-USD"}

    monkeypatch.setattr(module, "seed_from_yahoo", fake_seed)
    now = START + 400 * DAY
    client = FakeClient([])
    first = module.ensure(client, path=path, need=10, now=now)
    assert first["enough"] is True and calls["seed"] == 1
    second = module.ensure(client, path=path, need=10, now=now)
    assert second["enough"] is True and calls["seed"] == 1, "the seed must not run twice"
