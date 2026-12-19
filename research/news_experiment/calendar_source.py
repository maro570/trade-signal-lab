"""Scheduled-event history for the news experiment.

Source: TradingView's public economic-calendar endpoint, which carries each release's
actual, the forecast recorded for it, the previous value, the currency and an importance
flag. It needs no key and serves history back to at least 2015.

This is a declared deviation from the FXMacroData event-history endpoint named in the
brief: that endpoint answers 401 api_key_required without a paid key. What this source
does NOT give us, and what the pre-registration therefore states as a limitation:

* it does not carry a point-in-time vintage stamp, so we cannot prove a forecast was not
  revised after the release;
* it carries no measured post-release move, so the "surprise" is computed here as
  (actual - forecast) normalised by the indicator's own scale, not by a price reaction;
* coverage of forecasts is partial: low-importance releases usually have none.

The filter below therefore keeps only releases where a forecast and an actual both exist,
and the caller reports how many events were dropped and why.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
import urllib.error
import urllib.request
from typing import Iterable

ENDPOINT = "https://economic-calendar.tradingview.com/events"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
    "Origin": "https://www.tradingview.com",
    "Referer": "https://www.tradingview.com/",
}
COUNTRIES = ("US", "EU", "GB", "JP", "AU")
HIGH_IMPORTANCE = 1


def _month_windows(start: dt.date, end: dt.date) -> Iterable[tuple[dt.date, dt.date]]:
    cursor = start.replace(day=1)
    while cursor <= end:
        nxt = (cursor.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        yield max(cursor, start), min(nxt - dt.timedelta(days=1), end)
        cursor = nxt


def _fetch_window(start: dt.date, end: dt.date, countries: str, retries: int = 3) -> list[dict]:
    query = (f"?from={start:%Y-%m-%d}T00:00:00.000Z&to={end:%Y-%m-%d}T23:59:59.000Z"
             f"&countries={countries}")
    url = ENDPOINT + query
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if payload.get("status") != "ok":
                raise RuntimeError(f"calendar_status_{payload.get('status')}")
            return payload.get("result") or []
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError):
            if attempt == retries - 1:
                raise
            time.sleep(1.0 * (attempt + 1))
    return []


def fetch(start: dt.date, end: dt.date, cache_dir: str) -> list[str]:
    """Fetch every country-month in range, one cache file per calendar year.

    Per-year files keep a slow fetch resumable: a year already on disk is never requested
    again, so the whole range can be collected across several runs.
    """
    os.makedirs(cache_dir, exist_ok=True)
    paths = []
    for year in range(start.year, end.year + 1):
        first = max(start, dt.date(year, 1, 1))
        last = min(end, dt.date(year, 12, 31))
        path = os.path.join(cache_dir, f"calendar_{year}.json")
        paths.append(path)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            continue
        rows: list[dict] = []
        for window_first, window_last in _month_windows(first, last):
            # the endpoint caps a response at 2000 rows, so one country at a time per month
            for country in COUNTRIES:
                for event in _fetch_window(window_first, window_last, country):
                    rows.append(_normalise(event))
        rows.sort(key=lambda row: row["time_utc"])
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(rows, handle)
        os.replace(tmp, path)
    return paths


def _number(value):
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalise(event: dict) -> dict:
    return {
        "id": event.get("id"),
        "time_utc": event.get("date"),
        "country": event.get("country"),
        "currency": event.get("currency"),
        "title": event.get("title") or event.get("indicator"),
        "indicator": event.get("indicator"),
        "importance": event.get("importance"),
        "actual": _number(event.get("actual")),
        "forecast": _number(event.get("forecast")),
        "previous": _number(event.get("previous")),
        "unit": event.get("unit"),
        "scale": event.get("scale"),
        "period": event.get("period"),
        "source": event.get("source"),
    }


def load(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def point_in_time(events: list[dict]) -> tuple[list[dict], dict]:
    """Keep only releases the experiment can use, and account for every drop.

    A release is usable when it has an exact timestamp, a forecast, an actual, and is
    flagged high-importance. The exact-equality rate between forecast and actual is
    returned as the backfill signal: a source that reconstructed forecasts after the fact
    tends to reproduce the actual exactly far more often than a real consensus does.
    """
    kept, dropped = [], {"no_time": 0, "no_forecast": 0, "no_actual": 0, "low_importance": 0}
    exact = 0
    for event in events:
        if not event.get("time_utc"):
            dropped["no_time"] += 1
            continue
        if event.get("importance") != HIGH_IMPORTANCE:
            dropped["low_importance"] += 1
            continue
        if event.get("forecast") is None:
            dropped["no_forecast"] += 1
            continue
        if event.get("actual") is None:
            dropped["no_actual"] += 1
            continue
        kept.append(event)
        if event["forecast"] == event["actual"]:
            exact += 1
    audit = {
        "input": len(events),
        "kept": len(kept),
        "dropped": dropped,
        "exact_forecast_equals_actual": exact,
        "exact_match_rate": round(exact / len(kept), 4) if kept else None,
    }
    return kept, audit


def surprise(event: dict) -> float | None:
    """actual minus forecast, in the indicator's own units. Not a price reaction."""
    actual, forecast = event.get("actual"), event.get("forecast")
    if actual is None or forecast is None:
        return None
    return round(actual - forecast, 6)


def release_schedule(events: list[dict]) -> tuple[list[dict], dict]:
    """Every high-importance release with a scheduled time, forecast or not.

    Arm B needs only the schedule: the release time is public and known in advance, so a
    missing forecast does not weaken the filter. The forecast-bearing subset is used only
    for the data audit and would be needed by arm C.
    """
    kept, dropped = [], {"no_time": 0, "low_importance": 0}
    for event in events:
        if not event.get("time_utc"):
            dropped["no_time"] += 1
            continue
        if event.get("importance") != HIGH_IMPORTANCE:
            dropped["low_importance"] += 1
            continue
        kept.append(event)
    return kept, {"input": len(events), "kept": len(kept), "dropped": dropped}
