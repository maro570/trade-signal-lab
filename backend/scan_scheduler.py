"""Which slot to spend the next cycle on, and whether it needs the full ensemble.

The scan can serve about two slots a minute. Forty-three instruments across four frames is
172 slots, so a round robin looks at a 1m slot once every ~86 minutes: 86 times staler than
the candle it judges. Round robin spreads attention evenly, which is exactly wrong when the
frames demand it unevenly.

Two things fix that without pretending the machine got faster:

* priority by staleness ratio - the age of the last evaluated candle divided by the frame's
  own interval - so a 1m slot gets roughly twelve times the attention of a 1h slot;
* a strategy pre-filter, because the six strategy families cost about four milliseconds on
  a full window while the eight-engine ensemble costs about twenty seconds. Running the
  ensemble only where a strategy actually voted keeps the ensemble wherever there is a
  signal to confirm.

A slot that is skipped for cost is not the same as a slot that was evaluated and found
nothing. This module never hides that: a no-signal slot is a completed evaluation with its
own reason and its own counter, and the staleness report says per frame how stale the last
look was.
"""
from __future__ import annotations

import hashlib
from typing import Any, Callable, Iterable

from timeframe_catalog import TIMEFRAME_SECONDS
from scan_universe import slot_is_due

# A frame is fresh when its newest evaluated candle is within one interval plus this much.
FRESH_RATIO = 1.5
# A slot never evaluated is not infinitely stale: rank it, but bound the number.
NEVER_EVALUATED_INTERVALS = 100.0
# One constant: the share of WAIT slots that still get an ensemble pass, for the calibration
# journal only. Skipping the ensemble everywhere would thin that journal until we could no
# longer tell whether the ensemble was ever right on those slots.
WAIT_SAMPLE_RATE = 0.05


def slot_key(instrument: str, timeframe: str) -> str:
    return f"{str(instrument).strip().upper()}|{str(timeframe).strip()}"


def _interval(timeframe: str) -> int:
    return int(TIMEFRAME_SECONDS.get(timeframe, 0) or 0)


def staleness(instrument: str, timeframe: str, last_evaluated: int, now_ts: float) -> tuple[float, float]:
    """(age_seconds, ratio_to_interval). Never evaluated reads as the bounded maximum."""
    interval = _interval(timeframe)
    if interval <= 0:
        return 0.0, 0.0
    last = int(last_evaluated or 0)
    if last <= 0:
        return interval * NEVER_EVALUATED_INTERVALS, NEVER_EVALUATED_INTERVALS
    age = max(0.0, float(now_ts) - last)
    return age, age / interval


def next_slot(pairs: Iterable[tuple[str, str]], last_evaluated: dict[str, int], now_ts: float, *,
              is_open: Callable[[str], bool] | None = None,
              order_start: int = 0,
              last_looked: dict[str, int] | None = None) -> dict[str, Any]:
    """The most stale due slot, or a reason there is none to spend the cycle on.

    Two different questions, deliberately kept apart:

    * `last_evaluated` is the newest candle we have judged for the slot. It decides whether
      the slot is *due*, because a slot with no new closed candle has nothing to judge.
    * `last_looked` is when we last spent a cycle on the slot at all. It decides the *order*,
      because a slot that was looked at and returned WAIT has been served, and ranking by
      the candle instead froze the sweep: a WAIT never writes a candle timestamp, so the
      slot stayed the stalest and was picked again forever.
    """
    items = [(str(instrument).strip().upper(), str(timeframe).strip()) for instrument, timeframe in pairs]
    closed_skipped = 0
    candidates: list[tuple[float, int, int, str, str]] = []
    for position, (instrument, timeframe) in enumerate(items):
        if is_open is not None and not is_open(instrument):
            closed_skipped += 1
            continue
        key = slot_key(instrument, timeframe)
        last = int(last_evaluated.get(key, 0) or 0)
        if not slot_is_due(timeframe, last, now_ts):
            continue
        looked = int((last_looked or {}).get(key, 0) or 0)
        # A slot that has been looked at is ranked by when, not by which candle it saw.
        age, ratio = staleness(instrument, timeframe, looked or last, now_ts)
        # Position from the requested start keeps ties stable instead of random.
        relative = (position - int(order_start)) % max(1, len(items))
        candidates.append((-ratio, relative, position, instrument, timeframe))
    if not candidates:
        return {"due": False, "closed_skipped": closed_skipped}
    candidates.sort()
    neg_ratio, _relative, position, instrument, timeframe = candidates[0]
    key = slot_key(instrument, timeframe)
    looked = int((last_looked or {}).get(key, 0) or 0)
    age, ratio = staleness(instrument, timeframe,
                           looked or int(last_evaluated.get(key, 0) or 0), now_ts)
    return {"due": True, "instrument": instrument, "timeframe": timeframe,
            "cursor": position, "staleness_seconds": round(age, 1),
            "staleness_ratio": round(ratio, 3), "closed_skipped": closed_skipped}


def staleness_report(pairs: Iterable[tuple[str, str]], last_evaluated: dict[str, int],
                     now_ts: float) -> dict[str, Any]:
    """Per frame: the worst staleness in the set, and whether that frame is still fresh."""
    frames: dict[str, dict[str, Any]] = {}
    for instrument, timeframe in pairs:
        instrument, timeframe = str(instrument).strip().upper(), str(timeframe).strip()
        age, ratio = staleness(instrument, timeframe,
                               int(last_evaluated.get(slot_key(instrument, timeframe), 0) or 0), now_ts)
        entry = frames.setdefault(timeframe, {"worst_seconds": 0.0, "worst_ratio": 0.0,
                                              "worst_instrument": "", "interval_seconds": _interval(timeframe),
                                              "slots": 0})
        entry["slots"] += 1
        if ratio > entry["worst_ratio"]:
            entry.update({"worst_seconds": round(age, 1), "worst_ratio": round(ratio, 3),
                          "worst_instrument": instrument})
    for timeframe, entry in frames.items():
        entry["fresh"] = entry["worst_ratio"] <= FRESH_RATIO
        entry["worse_than_interval"] = not entry["fresh"]
    return frames


def strategy_votes(strategy_report: dict[str, Any] | None) -> int:
    """How many strategy families took a side on this candle."""
    report = strategy_report if isinstance(strategy_report, dict) else {}
    votes = 0
    for signal in report.get("strategy_signals") or []:
        if not isinstance(signal, dict):
            continue
        if str(signal.get("direction", "")).strip().upper() in {"BUY", "SELL"}:
            votes += 1
    return votes


def prefilter(strategy_report: dict[str, Any] | None) -> dict[str, Any]:
    """Whether this slot needs the eight-engine ensemble at all.

    The gate is the strategy report's own aggregate direction, because that is exactly what
    decision_fusion checks: it requires an actionable strategy direction that agrees with
    the engines, and blocks with strategy_direction_not_actionable otherwise. When that
    direction is WAIT - no votes, a score under the floor, too little agreement, or a
    transition regime - no candidate is possible whatever the ensemble says, so the slot is
    recorded as evaluated with no signal instead of spending twenty seconds on it.

    An unreadable strategy report fails open toward the ensemble, because a missing report
    is not evidence of no signal.
    """
    if not isinstance(strategy_report, dict) or "strategy_signals" not in strategy_report:
        return {"run_ensemble": True, "reason": "strategy_report_unreadable", "votes": 0}
    votes = strategy_votes(strategy_report)
    direction = str(strategy_report.get("direction", "")).strip().upper()
    if direction in {"BUY", "SELL"}:
        return {"run_ensemble": True, "reason": "strategy_direction_" + direction.lower(),
                "votes": votes}
    if direction == "WAIT":
        return {"run_ensemble": False, "reason": "strategy_direction_wait", "votes": votes}
    # No usable direction in the report: fail open toward the ensemble.
    return {"run_ensemble": True, "reason": "strategy_direction_unreadable", "votes": votes}


def wait_sample_decision(instrument: str, timeframe: str, candle_ts: int, *,
                         rate: float | None = None) -> dict[str, Any]:
    """Whether this WAIT slot gets a recording-only ensemble pass.

    Deterministic on the slot and candle, not random per call: the same slot is sampled the
    same way if it is seen again, and the sample is reproducible from the record. The pass
    exists to keep the calibration journal filling at about a twentieth of the cost, never
    to produce a candidate.
    """
    share = WAIT_SAMPLE_RATE if rate is None else max(0.0, min(1.0, float(rate)))
    if share <= 0.0:
        return {"sample": False, "rate": 0.0, "fraction": None}
    key = f"{slot_key(instrument, timeframe)}|{int(candle_ts)}"
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    fraction = int.from_bytes(digest[:8], "big") / float(2 ** 64)
    return {"sample": fraction < share, "rate": share, "fraction": round(fraction, 6)}
