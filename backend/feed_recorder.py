"""Record the broker's own feed, so cost is measured instead of estimated.

Every cost figure this project has used came from published spreads: an estimate of what the
broker charges, applied to a stop derived from candles. The number that decides everything -
cost per R, spread divided by the stop - has never been measured against the spread the
account actually pays. The broker's own feed carries it, and nothing else free does.

So this module writes down what the feed says, bar by bar, and keeps it:

* the bar itself - open, high, low, close, volume, its own timestamp and its timeframe;
* the quote beside it - bid and ask when the feed gives them, the spread, and the moment of
  the observation;
* which account profile it came from, demo or real, because the two books are different
  accounts with different conditions.

Three rules make the record worth having:

* one row per bar per account. The bar's own timestamp and the account are the identity, so
  polling again writes nothing and a restart cannot duplicate the sequence or lose it: the
  window is re-read and the rows that already exist are left alone;
* an unreadable quote is stored as missing, never as a cheap one. A row without a spread is
  a bar with no measurement, which is what happened;
* the poll is budgeted. The broker throttles candle requests (HTTP 429), so a pass touches a
  bounded number of slots, stalest first, and stops when the broker asks it to.

The history the broker still holds is backfilled once per slot - a few hundred bars is what
the account keeps - and the depth reached is reported rather than a depth requested.

The store is cost_probe's: the same file, the same table, the same rows the cost-per-R rule
already reads. This module only fills it.
"""
from __future__ import annotations

import math
import os
import time
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

import cost_probe
from timeframe_catalog import EXNESS_CANDLE_TIMEFRAMES, TIMEFRAME_SECONDS

# The frames the sweep trades, from the catalog's own default. 1m stays reachable through the
# environment but is off by default: its stop sits inside the spread, so recording it spends
# requests and space on the slot the cost rule already rejects.
DEFAULT_FRAMES = ("5m", "15m", "1h")
# Enough bars for a 1.5 x ATR stop, small enough that a poll is a cheap request.
BARS_PER_POLL = 120
# How many slots one pass may touch. The broker throttles, and a pass that is refused
# records nothing, so a smaller pass that lands is worth more than a larger one that does not.
REQUESTS_PER_PASS = 6
BACKFILL_BARS = 500
BACKFILL_PAGES = 6
SPREAD_SAMPLES = 3


def frames() -> tuple[str, ...]:
    """The frames this deployment records, validated against the supported ones."""
    raw = os.getenv("FEED_RECORDER_TIMEFRAMES", "").strip()
    if not raw:
        return DEFAULT_FRAMES
    chosen = tuple(part.strip() for part in raw.split(",") if part.strip())
    usable = tuple(frame for frame in chosen if frame in TIMEFRAME_SECONDS)
    return usable or DEFAULT_FRAMES


def newest_closed_bar(timeframe: str, now: float) -> int:
    """The newest bar of this frame that has finished, in epoch seconds."""
    seconds = int(TIMEFRAME_SECONDS.get(timeframe, 0) or 0)
    if seconds <= 0:
        return 0
    return int(float(now) // seconds) * seconds - seconds


def due_slots(pairs: Iterable[tuple[str, str]], last_bar: dict[str, int], now: float, *,
              budget: int, is_open: Callable[[str], bool] | None = None
              ) -> list[tuple[str, str]]:
    """The slots holding a bar nobody has recorded yet, the most overdue first.

    A slot whose newest bar is already stored is not due: asking again would write nothing
    and spend a request. A slot that has never been recorded is ranked above everything, so
    a fresh deployment starts covering the universe instead of re-reading one instrument.
    """
    overdue: list[tuple[float, int, str, str]] = []
    for position, (instrument, timeframe) in enumerate(pairs):
        name = str(instrument).strip().upper()
        frame = str(timeframe).strip()
        interval = int(TIMEFRAME_SECONDS.get(frame, 0) or 0)
        if interval <= 0:
            continue
        if is_open is not None and not is_open(name):
            continue
        target = newest_closed_bar(frame, now)
        if not target:
            continue
        held = int(last_bar.get(f"{name}|{frame}", 0) or 0)
        if held >= target:
            continue
        # Intervals behind, so a 5m slot that missed an hour outranks a 1h slot that missed one.
        behind = (target - held) / float(interval) if held else float(10 ** 6)
        overdue.append((-behind, position, name, frame))
    overdue.sort()
    return [(name, frame) for _, _, name, frame in overdue[:max(0, int(budget))]]


def _closed(candles: Iterable[Any], *, seconds: int, now: float) -> list[Any]:
    out = []
    for candle in candles or []:
        try:
            stamp = int(getattr(candle, "timestamp", 0) or 0)
        except (TypeError, ValueError):
            continue
        if stamp > 0 and stamp + seconds <= int(now):
            out.append(candle)
    return out


def record_slot(client, instrument: str, timeframe: str, candles: Iterable[Any], *,
                account_mode: str, path=None, now: float | None = None,
                samples: int = SPREAD_SAMPLES,
                sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Record the newest closed bar and the quote beside it, once.

    The bar comes from the window the caller already fetched; only the quote costs a request.
    A slot with no closed bar, or no readable quote, is still recorded when the bar exists:
    the missing measurement is the fact, and the next bar will carry the next reading.
    """
    stamp = float(now if now is not None else time.time())
    seconds = int(TIMEFRAME_SECONDS.get(timeframe, 0) or 0)
    name = str(instrument).strip().upper()
    frame = str(timeframe).strip()
    if seconds <= 0:
        return {"instrument": name, "timeframe": frame, "recorded": False,
                "reason": "unsupported_timeframe"}
    closed = _closed(candles, seconds=seconds, now=stamp)
    if not closed:
        return {"instrument": name, "timeframe": frame, "recorded": False,
                "reason": "no_closed_bar"}
    bar = closed[-1]
    bar_ts = int(bar.timestamp)
    stop = cost_probe.stop_pct_from_candles(closed[-512:])
    reading = cost_probe.sample_spread(client, name, samples=samples, sleep=sleep)
    row = cost_probe.record_bar(
        name, frame, bar_ts=bar_ts,
        bar_open=getattr(bar, "open", None), bar_high=getattr(bar, "high", None),
        bar_low=getattr(bar, "low", None), bar_close=getattr(bar, "close", None),
        bar_volume=getattr(bar, "volume", None),
        bid=reading.get("bid"), ask=reading.get("ask"),
        spread_pct=reading.get("spread_pct"), stop_pct=stop,
        samples=reading.get("samples", 0), account_mode=account_mode,
        source="live", sampled_at=int(stamp), path=path)
    if row is None:
        return {"instrument": name, "timeframe": frame, "recorded": False,
                "reason": "not_storable"}
    return {"instrument": name, "timeframe": frame, "bar_ts": bar_ts,
            "recorded": bool(row.get("inserted")),
            "reason": "" if row.get("inserted") else "already_recorded",
            "spread_pct": row.get("spread_pct"), "stop_pct": row.get("stop_pct"),
            "cost_per_r": row.get("cost_per_r"), "samples": int(reading.get("samples") or 0),
            "account_mode": str(account_mode or "unknown")}


def _parse_candles(items: Any, *, now_ts: int, seconds: int) -> list[dict[str, Any]]:
    """Broker candles as plain rows, with the forming bar and the unreadable ones dropped."""
    rows: list[dict[str, Any]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        stamp = item.get("timestamp", item.get("time", item.get("datetime")))
        if isinstance(stamp, str):
            try:
                parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            except ValueError:
                continue
            if parsed.tzinfo is None:
                continue
            stamp = int(parsed.timestamp())
        elif isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
            if not math.isfinite(stamp) or stamp <= 0:
                continue
            stamp = int(stamp / 1000) if stamp > 10_000_000_000 else int(stamp)
        else:
            continue
        if stamp > now_ts + 5 or stamp + seconds > now_ts:
            continue
        prices = item.get("bid") if isinstance(item.get("bid"), dict) else item
        try:
            values = {key: float(prices[key]) for key in ("open", "high", "low", "close")}
            volume = float(item["volume"]) if item.get("volume") is not None else None
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(value) for value in values.values()):
            continue
        rows.append({"timestamp": int(stamp), **values, "volume": volume})
    return rows


def backfill_slot(client, instrument: str, timeframe: str, *, account_mode: str, path=None,
                  now: float | None = None, bars: int = BACKFILL_BARS,
                  pages: int = BACKFILL_PAGES) -> dict[str, Any]:
    """Walk back through the history the broker still holds, and report how far that was.

    The account keeps a bounded window per instrument, so the honest answer is the depth the
    broker gave rather than the depth asked for. Pages stop at the first empty or short
    answer, or when a page adds nothing older than what is already held.
    """
    stamp = int(now if now is not None else time.time())
    name = str(instrument).strip().upper()
    frame = str(timeframe).strip()
    exchange_frame = EXNESS_CANDLE_TIMEFRAMES.get(frame)
    seconds = int(TIMEFRAME_SECONDS.get(frame, 0) or 0)
    result: dict[str, Any] = {"instrument": name, "timeframe": frame, "bars_written": 0,
                              "oldest_bar_ts": 0, "newest_bar_ts": 0, "pages": 0,
                              "reached_broker_limit": False, "reason": ""}
    if not exchange_frame or seconds <= 0:
        result["reason"] = "unsupported_timeframe"
        return result
    oldest: int | None = None
    newest = 0
    for _ in range(max(1, int(pages))):
        # The broker answers forward from the start it is given, so a page is asked for the
        # window that ends just before the oldest bar already held: no overlap, no gap.
        if oldest is None:
            start_ts = newest_closed_bar(frame, stamp) - seconds * (int(bars) - 1)
        else:
            start_ts = oldest - int(bars) * seconds
        start = datetime.fromtimestamp(start_ts, timezone.utc).isoformat()
        try:
            payload = client.read_candles(name, exchange_frame, start, int(bars), "bid")
        except Exception as exc:  # noqa: BLE001 - a broker fault is reported, not raised
            result["reason"] = f"broker_error:{type(exc).__name__}"
            break
        items = payload.get("candles") if isinstance(payload, dict) else None
        rows = _parse_candles(items, now_ts=stamp, seconds=seconds)
        if not rows:
            break
        result["pages"] += 1
        for row in rows:
            stored = cost_probe.record_bar(
                name, frame, bar_ts=row["timestamp"], bar_open=row["open"],
                bar_high=row["high"], bar_low=row["low"], bar_close=row["close"],
                bar_volume=row["volume"], account_mode=account_mode, source="backfill",
                sampled_at=stamp, path=path)
            if stored and stored.get("inserted"):
                result["bars_written"] += 1
        page_oldest = min(row["timestamp"] for row in rows)
        newest = max(newest, max(row["timestamp"] for row in rows))
        if oldest is not None and page_oldest >= oldest:
            break
        oldest = page_oldest
        if len(rows) < int(bars):
            # The broker had less to give than was asked for: this is the end of its history.
            result["reached_broker_limit"] = True
            break
    result["oldest_bar_ts"] = int(oldest or 0)
    result["newest_bar_ts"] = int(newest or 0)
    return result


def unseen_slots(pairs: Iterable[tuple[str, str]], last_bar: dict[str, int], *,
                 limit: int) -> list[tuple[str, str]]:
    """Slots with no row at all, so the backfill reaches each instrument once."""
    out = []
    for instrument, timeframe in pairs:
        if f"{instrument}|{timeframe}" not in last_bar:
            out.append((instrument, timeframe))
        if len(out) >= max(0, int(limit)):
            break
    return out


def run_pass(client, universe: Iterable[str], *, account_mode: str,
             fetch_candles: Callable[[str, str], Iterable[Any]], is_open=None, path=None,
             now: float | None = None, budget: int | None = None,
             backfill_slots_allowed: int = 1,
             sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """One bounded recording pass: the bars that turned, then one slot's history.

    The pass never raises for a single slot: a broker fault on one instrument is reported
    beside the ones that landed, and a throttle ends the pass so the next one resumes where
    this one stopped instead of hammering a rate limit.
    """
    stamp = float(now if now is not None else time.time())
    limit = REQUESTS_PER_PASS if budget is None else int(budget)
    pairs = [(str(instrument).strip().upper(), frame)
             for instrument in universe for frame in frames()]
    held = cost_probe.newest_bar_by_slot(path=path)
    chosen = due_slots(pairs, held, stamp, budget=limit, is_open=is_open)
    recorded: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    throttled = False
    for instrument, timeframe in chosen:
        try:
            candles = fetch_candles(instrument, timeframe)
        except Exception as exc:  # noqa: BLE001 - one slot's fetch must not stop the pass
            message = str(exc)
            skipped.append({"instrument": instrument, "timeframe": timeframe,
                            "reason": f"fetch_failed:{type(exc).__name__}"})
            if "429" in message or "cooldown" in message.lower():
                throttled = True
                break
            continue
        outcome = record_slot(client, instrument, timeframe, candles,
                              account_mode=account_mode, path=path, now=stamp, sleep=sleep)
        if outcome.get("recorded"):
            recorded.append(outcome)
        else:
            skipped.append(outcome)
    backfilled = [backfill_slot(client, instrument, timeframe, account_mode=account_mode,
                                path=path, now=stamp)
                  for instrument, timeframe in unseen_slots(
                      pairs, cost_probe.newest_bar_by_slot(path=path),
                      limit=backfill_slots_allowed)]
    return {"account_mode": str(account_mode or "unknown"),
            "slots_considered": len(pairs), "slots_due": len(chosen),
            "recorded": recorded, "skipped": skipped, "backfilled": backfilled,
            "throttled": throttled, "observed_at": int(stamp)}


# The last pass this process ran, kept so the store's numbers come with the pulse that
# produced them: the app's logger prints warnings only, so an INFO line is not a record.
_LAST_PASS: dict[str, Any] = {}


def note_pass(outcome: dict[str, Any], *, at: int | None = None) -> None:
    """Remember the newest pass in this process, for the status route to report."""
    accounts = outcome.get("accounts") or []
    _LAST_PASS.clear()
    _LAST_PASS.update({
        "at": int(at if at is not None else time.time()),
        "accounts": [{"account_mode": row.get("account_mode"),
                      "recorded": len(row.get("recorded") or []),
                      "due": row.get("slots_due"),
                      "backfilled": sum(int(item.get("bars_written") or 0)
                                        for item in row.get("backfilled") or []),
                      "throttled": bool(row.get("throttled")),
                      "error": row.get("error", "")} for row in accounts],
    })


def status(*, path=None) -> dict[str, Any]:
    """The store's own numbers, plus what this deployment is configured to record."""
    store = cost_probe.feed_status(path=path)
    return {"recorder": {
        "enabled": os.getenv("LIVE_AUTO_FEED_RECORDER_ENABLED", "true").strip().lower()
        in {"1", "true", "yes", "on"},
        "frames": list(frames()),
        "bars_per_poll": BARS_PER_POLL,
        "requests_per_pass": int(os.getenv("FEED_RECORDER_REQUESTS_PER_PASS",
                                          str(REQUESTS_PER_PASS)) or REQUESTS_PER_PASS),
        "poll_seconds": int(os.getenv("FEED_RECORDER_POLL_SECONDS", "60") or 60),
        "backfill_bars": BACKFILL_BARS,
        "backfill_pages": BACKFILL_PAGES,
    }, "last_pass": dict(_LAST_PASS) or None, "store": store}
