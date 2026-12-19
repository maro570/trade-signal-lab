"""The three arms of the news experiment.

A: the rules alone.
B: the rules, minus any entry inside a fixed window around a high-importance release.
C: the rules, with a model that reads the same release data and argues both sides of the
   trade before it is allowed.

The point of running B at all is that a model compared only against A would get credit for
work a free calendar filter already did. C is therefore always reported against both.
"""
from __future__ import annotations

import datetime as dt

PAIR_CURRENCIES = {
    "EURUSD": {"EUR", "USD"},
    "GBPUSD": {"GBP", "USD"},
    "USDJPY": {"USD", "JPY"},
    "AUDUSD": {"AUD", "USD"},
}

COUNTRY_CURRENCY = {"US": "USD", "EU": "EUR", "GB": "GBP", "JP": "JPY", "AU": "AUD"}

BLACKOUT_BEFORE_MIN = 30
BLACKOUT_AFTER_MIN = 30


def _stamp(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def events_for(pair: str, events: list[dict]) -> list[dict]:
    wanted = PAIR_CURRENCIES[pair]
    return [event for event in events if event.get("currency") in wanted]


def in_blackout(entry_time: str, pair_events: list[dict],
                before_min: int = BLACKOUT_BEFORE_MIN,
                after_min: int = BLACKOUT_AFTER_MIN) -> dict | None:
    """The release that blocks this entry, or None."""
    moment = _stamp(entry_time)
    for event in pair_events:
        if not event.get("time_utc"):
            continue
        when = _stamp(event["time_utc"])
        if when - dt.timedelta(minutes=before_min) <= moment <= when + dt.timedelta(minutes=after_min):
            return event
    return None


def arm_b(trades: list[dict], events_by_pair: dict[str, list[dict]]) -> tuple[list[dict], list[dict]]:
    """Filter trades by the calendar. Returns (kept, blocked) with the blocking event recorded."""
    kept, blocked = [], []
    for trade in trades:
        event = in_blackout(trade["entry_time"], events_by_pair.get(trade["symbol"], []))
        if event is None:
            kept.append(trade)
        else:
            blocked.append({**trade, "blocked_by": event.get("title"), "blocked_at": event.get("time_utc")})
    return kept, blocked


def nearby_events(entry_time: str, pair_events: list[dict], window_min: int = 60,
                  limit: int = 3) -> list[dict]:
    """The releases the model is allowed to see: those already published, inside the window.

    Only releases at or before the entry time are returned. A release scheduled for later in
    the hour is known in advance as a calendar item, but its actual and its surprise are not
    known at the decision, so the model never sees them; that is what keeps arm C from
    reading the future.
    """
    moment = _stamp(entry_time)
    scored = []
    for event in pair_events:
        if not event.get("time_utc"):
            continue
        when = _stamp(event["time_utc"])
        if when > moment:
            continue
        delta = (moment - when).total_seconds() / 60.0
        if delta <= window_min:
            scored.append((delta, event))
    scored.sort(key=lambda item: item[0])
    return [event for _, event in scored[:limit]]


def arm_c(trades: list[dict], events_by_pair: dict[str, list[dict]], judge) -> tuple[list[dict], list[dict]]:
    """Filter trades by the two-call model judge.

    A trade with no release already published inside the window has no news for the model to
    read, so it is kept unchanged and costs nothing. Arm C therefore differs from arm A only
    where there is information to read, which is what the comparison is meant to isolate.
    """
    kept, vetoed = [], []
    for trade in trades:
        context = nearby_events(trade["entry_time"], events_by_pair.get(trade["symbol"], []))
        if not context:
            kept.append({**trade, "model": {"take": True, "skipped": "no_release_in_window"}})
            continue
        verdict = judge(trade, context)
        if verdict.get("take"):
            kept.append({**trade, "model": verdict})
        else:
            vetoed.append({**trade, "model": verdict})
    return kept, vetoed
