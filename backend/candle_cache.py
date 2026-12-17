"""Fetch each candle series once per interval instead of once per slot that touches it.

A sweep touches the same instrument at four frames, and every touch re-fetched the series.
Most of the twenty seconds a slot costs is that fetch, and the broker answered with HTTP 429
because of it. The fix is not a smaller universe: it is asking for the same series once.

The TTL is the frame's own interval, because that is when the series can actually change. A
1m series is refetched at most once a minute no matter how many slots look at it, and a 1h
series once an hour.

Two things this deliberately does not do:

* it does not batch. The broker's candle endpoint takes one instrument per request - the
  path is /instruments/{symbol}/candles - so there is no multi-instrument form to use here,
  and pretending otherwise would hide the rate rather than reduce it;
* it does not retry inside the fetch. A throttle is reported to the caller with the wait the
  broker asked for, so the cycle backs off once instead of spinning per slot.

Every fetch, hit and throttle is counted, so the fetch rate per minute can be reported next
to the slot rate and the next fight between the universe and the API shows up in numbers.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable

DEFAULT_MIN_RETRY_SECONDS = 60
MAX_RETRY_SECONDS = 900


class CandleCache:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 ttl_for: Callable[[str], float] | None = None,
                 intervals: dict[str, int] | None = None) -> None:
        self._clock = clock
        self._ttl_for = ttl_for
        self._intervals = intervals or {}
        self._rows: dict[tuple[str, str, int], tuple[float, Any]] = {}
        self._lock = threading.Lock()
        self.fetches = 0
        self.hits = 0
        self.throttles = 0
        self.started = clock()

    def ttl(self, timeframe: str) -> float:
        if self._ttl_for is not None:
            return float(self._ttl_for(timeframe))
        return float(self._intervals.get(timeframe, 0) or 60)

    def get(self, instrument: str, timeframe: str, count: int,
            fetch: Callable[[], Any]) -> Any:
        """The series, from the cache when it is still inside its own interval."""
        key = (str(instrument).strip().upper(), str(timeframe).strip(), int(count))
        now = self._clock()
        with self._lock:
            cached = self._rows.get(key)
            if cached and now - cached[0] < self.ttl(key[1]):
                self.hits += 1
                return cached[1]
        value = fetch()
        with self._lock:
            self.fetches += 1
            self._rows[key] = (now, value)
        return value

    def note_throttle(self) -> None:
        with self._lock:
            self.throttles += 1

    def invalidate(self, instrument: str | None = None) -> None:
        with self._lock:
            if instrument is None:
                self._rows.clear()
                return
            name = str(instrument).strip().upper()
            for key in [key for key in self._rows if key[0] == name]:
                self._rows.pop(key, None)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            elapsed = max(1.0, self._clock() - self.started)
            minutes = elapsed / 60.0
            return {"fetches": self.fetches, "hits": self.hits, "throttles": self.throttles,
                    "cached_series": len(self._rows),
                    "fetch_rate_per_minute": round(self.fetches / minutes, 2),
                    "hit_rate": round(self.hits / (self.hits + self.fetches), 4)
                    if (self.hits + self.fetches) else None}


def retry_after_seconds(message: Any, *, default: int = DEFAULT_MIN_RETRY_SECONDS) -> int:
    """The wait the broker asked for, floored so we never spin and capped so we never sleep all day."""
    match = re.search(r"retry_after_seconds=(\d+)", str(message or ""))
    seconds = int(match.group(1)) if match else int(default)
    return max(DEFAULT_MIN_RETRY_SECONDS, min(MAX_RETRY_SECONDS, seconds))


_SHARED: CandleCache | None = None


def shared(intervals: dict[str, int] | None = None) -> CandleCache:
    global _SHARED
    if _SHARED is None:
        _SHARED = CandleCache(clock=time.monotonic, intervals=intervals or {})
    return _SHARED


def reset_shared() -> None:
    global _SHARED
    _SHARED = None
    series_clear()


# The last validated window per series, kept beside the fetch cache so a new cycle can ask
# for the delta instead of the whole window. It lives here rather than in the caller so that
# resetting the cache resets the history with it: a test or a recovery path that clears one
# must not be left chaining from the other.
_SERIES: dict[str, list] = {}


def series_get(key: str) -> list | None:
    return _SERIES.get(key)


def series_put(key: str, bars: list) -> None:
    _SERIES[key] = list(bars)


def series_clear() -> None:
    _SERIES.clear()
