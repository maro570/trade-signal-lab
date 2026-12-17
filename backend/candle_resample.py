"""Aggregate served candles into a coarser research frame.

A resampled bar is not the same object as one the broker would have served: it is built
from the source bars, so open/high/low/close come from the first, the highest, the lowest
and the last of them, volume is the sum of the source tick counts, and spread is a
source-close quantity. The widest spread inside the bucket is not knowable from the source
bars at all, and whether a broker's own bar would count the same ticks is not something
these bars can answer.

Buckets that do not hold a full set of source bars are dropped rather than passed off as a
full bar, and the count of dropped buckets travels with the result.
"""
from __future__ import annotations

from timeframe_catalog import RESEARCH_RESAMPLE, RESEARCH_TIMEFRAME_SECONDS, TIMEFRAME_SECONDS


def _field(candle, name):
    if isinstance(candle, dict):
        return candle.get(name)
    return getattr(candle, name, None)


def _stamp(candle) -> int:
    return int(_field(candle, "timestamp"))


def resample_candles(candles, frame: str):
    """Return (bars, stats): `frame` bars aggregated from its source frame."""
    if frame not in RESEARCH_RESAMPLE:
        raise ValueError("no_resample_rule_for_frame:" + str(frame))
    source_frame, factor = RESEARCH_RESAMPLE[frame]
    source_seconds = TIMEFRAME_SECONDS[source_frame]
    bucket_seconds = RESEARCH_TIMEFRAME_SECONDS[frame]
    if bucket_seconds != source_seconds * factor:
        raise ValueError("resample_factor_does_not_match_frame:" + frame)

    buckets: dict[int, list] = {}
    for candle in candles:
        stamp = _stamp(candle)
        buckets.setdefault(stamp - stamp % bucket_seconds, []).append(candle)

    bars = []
    dropped = 0
    for start in sorted(buckets):
        group = sorted(buckets[start], key=_stamp)
        if len(group) != factor:
            dropped += 1
            continue
        bar = {
            "timestamp": start,
            "open": float(_field(group[0], "open")),
            "high": max(float(_field(c, "high")) for c in group),
            "low": min(float(_field(c, "low")) for c in group),
            "close": float(_field(group[-1], "close")),
        }
        volumes = [_field(c, "volume") for c in group]
        if all(v is not None for v in volumes):
            bar["volume"] = float(sum(float(v) for v in volumes))
        spreads = [_field(c, "spread") for c in group]
        if all(s is not None for s in spreads):
            spreads = [float(s) for s in spreads]
            bar["spread"] = spreads[-1]
            bar["spread_mean"] = sum(spreads) / len(spreads)
        bars.append(bar)

    stats = {
        "frame": frame,
        "source_frame": source_frame,
        "source_bars_per_bucket": factor,
        "bars": len(bars),
        "dropped_incomplete_buckets": dropped,
        "volume": "sum of the source bars' tick counts",
        "spread": "close spread of the last source bar in the bucket",
        "spread_mean": "mean of the source bars' close spreads",
        "not_knowable_from_resampling": "intrabar (widest) spread, and whether a broker's "
                                        "own bar would count the same ticks",
    }
    return bars, stats
