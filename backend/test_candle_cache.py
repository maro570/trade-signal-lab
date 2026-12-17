"""Each series is fetched once per interval, and a throttle is counted rather than spun on."""
import candle_cache


def test_the_same_series_is_fetched_once_inside_its_own_interval():
    clock = [1000.0]
    cache = candle_cache.CandleCache(clock=lambda: clock[0], intervals={"1m": 60, "1h": 3600})
    calls = []
    def fetch():
        calls.append(1)
        return ["bars"]
    assert cache.get("EURUSD", "1m", 513, fetch) == ["bars"]
    clock[0] += 30
    assert cache.get("EURUSD", "1m", 513, fetch) == ["bars"]
    assert len(calls) == 1
    clock[0] += 31                       # past the 1m interval
    cache.get("EURUSD", "1m", 513, fetch)
    assert len(calls) == 2
    stats = cache.stats()
    assert stats["fetches"] == 2 and stats["hits"] == 1


def test_an_hour_frame_is_not_refetched_after_a_minute():
    clock = [0.0]
    cache = candle_cache.CandleCache(clock=lambda: clock[0], intervals={"1h": 3600})
    calls = []
    cache.get("XAUUSD", "1h", 513, lambda: calls.append(1) or ["bars"])
    clock[0] += 120
    cache.get("XAUUSD", "1h", 513, lambda: calls.append(1) or ["bars"])
    assert len(calls) == 1


def test_different_counts_and_symbols_are_different_series():
    clock = [0.0]
    cache = candle_cache.CandleCache(clock=lambda: clock[0], intervals={"5m": 300})
    calls = []
    fetch = lambda: calls.append(1) or ["bars"]
    cache.get("EURUSD", "5m", 513, fetch)
    cache.get("EURUSD", "5m", 100, fetch)
    cache.get("GBPUSD", "5m", 513, fetch)
    assert len(calls) == 3


def test_the_brokers_wait_is_respected_and_floored():
    assert candle_cache.retry_after_seconds("HTTP 429 retry_after_seconds=5") == 60
    assert candle_cache.retry_after_seconds("HTTP 429 retry_after_seconds=120") == 120
    assert candle_cache.retry_after_seconds("HTTP 429 retry_after_seconds=99999") == 900
    assert candle_cache.retry_after_seconds("no window here") == 60


def test_throttles_are_counted_so_the_cache_can_be_judged():
    cache = candle_cache.CandleCache(clock=lambda: 1.0, intervals={"1m": 60})
    cache.note_throttle()
    cache.note_throttle()
    assert cache.stats()["throttles"] == 2


def test_the_fetch_rate_is_reported_per_minute():
    clock = [0.0]
    cache = candle_cache.CandleCache(clock=lambda: clock[0], intervals={"1m": 1})
    for index in range(3):
        clock[0] = index * 20.0
        cache.get(f"PAIR{index}", "1m", 513, lambda: ["bars"])
    clock[0] = 60.0
    stats = cache.stats()
    assert stats["fetches"] == 3
    assert stats["fetch_rate_per_minute"] == 3.0
