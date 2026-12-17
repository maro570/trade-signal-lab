"""The spread is measurable without a candidate, so measure it that way.

The ledger needed eight scored rows per instrument, which is days of waiting for a number the
feed can give in one sweep. These tests hold the feed measurement: a sample rather than one
tick, the stop the strategy would actually place, and a decision that needs several session
hours behind it.
"""
import pytest

import cost_probe


class FakeTicks:
    def __init__(self, quotes):
        self.quotes = list(quotes)
        self.reads = 0

    def read_tick(self, instrument):
        quote = self.quotes[min(self.reads, len(self.quotes) - 1)]
        self.reads += 1
        if isinstance(quote, Exception):
            raise quote
        return quote


def _candles(count=30, price=100.0, high=100.5, low=99.5):
    class C:
        pass

    rows = []
    for _ in range(count):
        row = C()
        row.open, row.high, row.low, row.close = price, high, low, price
        rows.append(row)
    return rows


def test_the_spread_is_a_sample_not_one_tick():
    client = FakeTicks([{"bid": "100", "ask": "100.02"},          # 0.02%
                        {"bid": "100", "ask": "100.50"},          # an illiquid moment
                        {"bid": "100", "ask": "100.03"}])
    reading = cost_probe.sample_spread(client, "EURUSD", samples=3, sleep=lambda _s: None)
    assert reading["samples"] == 3
    assert reading["spread_pct"] == pytest.approx(0.03)   # the median, not the 0.5 outlier
    assert client.reads == 3


def test_a_failed_tick_is_skipped_rather_than_counted_as_zero():
    client = FakeTicks([{"bid": "100", "ask": "100.02"}, RuntimeError("boom")])
    reading = cost_probe.sample_spread(client, "EURUSD", samples=2, sleep=lambda _s: None)
    assert reading["samples"] == 1
    assert reading["spread_pct"] == pytest.approx(0.02)


def test_no_readable_quote_leaves_the_spread_unmeasured():
    client = FakeTicks([RuntimeError("boom")])
    reading = cost_probe.sample_spread(client, "EURUSD", samples=1, sleep=lambda _s: None)
    assert reading["samples"] == 0 and reading["spread_pct"] is None
    assert cost_probe.record("EURUSD", "5m", spread_pct=None, stop_pct=0.1, samples=0,
                             path=None) is None


def test_the_stop_is_the_one_the_strategy_places():
    # ATR is 1.0 on these candles, entry 100, so the stop is 1.5% of price.
    stop = cost_probe.stop_pct_from_candles(_candles())
    assert stop == 1.5


def test_cost_per_r_divides_the_spread_by_the_stop():
    assert cost_probe.cost_per_r(0.30, 1.5) == 0.2
    assert cost_probe.cost_per_r(0.30, 0.0) is None
    assert cost_probe.cost_per_r(None, 1.5) is None


def test_a_single_pass_does_not_make_a_decision(tmp_path):
    path = tmp_path / "feed.sqlite3"
    for _ in range(4):
        cost_probe.record("PLNJPY", "5m", spread_pct=0.77, stop_pct=0.02, samples=3,
                          sampled_at=1_800_000_000, path=path)
    row = cost_probe.feed_profile(path=path)["PLNJPY"]
    assert row["samples"] == 4
    assert row["session_hours"] == 1
    assert row["enough_hours"] is False


def test_several_session_hours_make_the_measurement_usable(tmp_path):
    path = tmp_path / "feed.sqlite3"
    for hour in (3, 9, 15):
        cost_probe.record("PLNJPY", "5m", spread_pct=0.77, stop_pct=0.02, samples=3,
                          sampled_at=1_800_000_000 + hour * 3600, path=path)
    row = cost_probe.feed_profile(path=path)["PLNJPY"]
    assert row["session_hours"] == 3 and row["enough_hours"] is True
    assert row["median_cost_per_r"] == 38.5


def test_measuring_a_slot_stores_the_spread_against_the_strategy_stop(tmp_path):
    path = tmp_path / "feed.sqlite3"
    client = FakeTicks([{"bid": "100", "ask": "100.02"}])
    stored = cost_probe.measure_slot(client, "EURUSD", "5m", _candles(), samples=1, path=path)
    assert stored["spread_pct"] == pytest.approx(0.02)
    assert stored["stop_pct"] == 1.5
    assert stored["cost_per_r"] == 0.0133


def test_a_seeded_pass_counts_as_its_own_session_hour(tmp_path):
    path = tmp_path / "feed.sqlite3"
    rows = [{"instrument": "EURUSD", "timeframe": "5m", "spread_pct": 0.3, "stop_pct": 1.0,
             "samples": 3, "sampled_at": 1_800_000_000},
            {"instrument": "PLNJPY", "timeframe": "1h", "spread_pct": None, "stop_pct": 1.0,
             "samples": 0, "sampled_at": 1_800_000_000}]
    assert cost_probe.seed(rows, path=path) == {"stored": 1, "skipped": 1}
    profile = cost_probe.feed_profile(path=path)
    assert list(profile) == ["EURUSD"]
    assert profile["EURUSD"]["session_hours"] == 1


def test_a_slot_is_probed_at_most_once_an_hour(tmp_path):
    path = tmp_path / "feed.sqlite3"
    client = FakeTicks([{"bid": "100", "ask": "100.02"}])
    first = cost_probe.measure_slot(client, "EURUSD", "5m", _candles(), samples=1,
                                    path=path, now=1_800_000_100)
    assert first is not None
    reads_after_first = client.reads
    again = cost_probe.measure_slot(client, "EURUSD", "5m", _candles(), samples=1,
                                    path=path, now=1_800_000_200)
    assert again is None                       # same hour: no work, no requests
    assert client.reads == reads_after_first
    later = cost_probe.measure_slot(client, "EURUSD", "5m", _candles(), samples=1,
                                    path=path, now=1_800_003_700)
    assert later is not None                   # next hour: measured again
    assert client.reads > reads_after_first


def test_the_hourly_gate_can_be_forced_for_a_deliberate_re_measure(tmp_path):
    path = tmp_path / "feed.sqlite3"
    client = FakeTicks([{"bid": "100", "ask": "100.02"}])
    cost_probe.measure_slot(client, "EURUSD", "5m", _candles(), samples=1, path=path,
                            now=1_800_000_100)
    forced = cost_probe.measure_slot(client, "EURUSD", "5m", _candles(), samples=1,
                                     path=path, now=1_800_000_200, force=True)
    assert forced is not None
