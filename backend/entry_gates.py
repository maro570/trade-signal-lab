"""Five gates that can only remove a trade, never shape one.

Each of these has one job: say whether an entry that the decision layer already wants is
worth taking right now. None of them can flip a direction, move a stop, or change a size.
A gate that could do those things would be a second strategy layer, and the point of these
is the opposite - to subtract trades from a rule that is otherwise unchanged, so whatever
they do can be attributed to them and not to a reshaped signal.

The five rules, stated exactly as they are implemented:

1. Daily trend. Daily closes are aggregated from the entry frame by UTC day. The trend is
   up when the last close is above the 50-day simple average and that average has risen
   over the last 10 days; down when the mirror holds; flat otherwise. A BUY needs an up
   trend, a SELL needs a down trend, and a flat day blocks both. Fifty days is the
   conventional medium-term window and ten days is two trading weeks - a slope measured
   over a window shorter than that is mostly noise. These are stated, not searched.
2. Volatility tail. ATR(14) as a fraction of the close, ranked inside its own trailing 250
   bars. An entry is refused when the current value sits in the top or bottom tenth of that
   distribution: the top tenth is where stops are widest and gaps are largest, and the
   bottom tenth is where the move the trade needs is not there. Ten percent on each side is
   the smallest tail that still holds enough bars to be a tail rather than a handful.
3. Spread relative to its own distribution. An entry is refused when the quoted spread is
   above the 90th percentile of the instrument's own last 200 recorded spreads. Two
   hundred samples is ten times the count at which a single wide hour can decide the
   percentile. Where fewer samples exist the gate abstains and says so; it never assumes a
   spread is cheap.
4. Rollover. The daily settlement window (21:00-22:00 UTC by default, configurable) is
   excluded: spreads widen and liquidity thins while positions are rolled. The window is a
   configuration, not a constant, because the same study that motivated it must be able to
   move it.
5. Stop distance against the round-trip cost. An entry is refused when its stop sits closer
   than K times the instrument's measured round-trip cost in price terms. K is eight: at
   eight, the cost is an eighth of the risk, which is half the fifth the eligibility ceiling
   already allows on the observed quote. The cost comes from the app's own cost store - the
   measured spread of that instrument and frame - not from the single tick the candidate
   happened to be built on, so the floor does not move with one wide or one tight print. A
   stop whose distance is one spread is a trade that pays the whole spread to lose.

Abstaining is not blocking. A gate with too little history reports `measured: false` and
lets the entry through, because an unmeasured gate that refuses trades is a gate that
silently becomes the strategy. The absence is recorded so it can be seen.
"""
from __future__ import annotations

import os
from typing import Any, Iterable

ROLLOVER_ENV = "TSL_ROLLOVER_WINDOW_UTC"
DEFAULT_ROLLOVER = "21-22"

TREND_SMA_DAYS = 50
TREND_SLOPE_DAYS = 10
TREND_MIN_DAYS = 60

VOLATILITY_ATR_PERIOD = 14
VOLATILITY_WINDOW = 250
VOLATILITY_MIN_WINDOW = 60
VOLATILITY_TAIL = 0.10

SPREAD_QUANTILE = 0.90
SPREAD_MIN_SAMPLES = 200

STOP_FLOOR_K = 8.0
STOP_FLOOR_ENV = "TSL_STOP_FLOOR_K"


def _value(candle: Any, key: str) -> float | None:
    get = (lambda name: candle.get(name)) if isinstance(candle, dict) else (lambda name: getattr(candle, name, None))
    try:
        number = float(get(key))
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _timestamp(candle: Any) -> int:
    get = (lambda name: candle.get(name)) if isinstance(candle, dict) else (lambda name: getattr(candle, name, None))
    try:
        return int(get("timestamp") or 0)
    except (TypeError, ValueError):
        return 0


def daily_closes(candles: Iterable[Any]) -> list[float]:
    """One close per UTC day, in order, from candles of any intraday frame.

    The daily trend is read from days, so a 15m series has to be reduced to its last close
    per day first. A day with no bar is simply absent: a holiday is not a flat day.
    """
    by_day: dict[int, float] = {}
    for candle in candles:
        stamp = _timestamp(candle)
        close = _value(candle, "close")
        if stamp <= 0 or close is None or close <= 0:
            continue
        by_day[stamp // 86400] = close
    return [by_day[day] for day in sorted(by_day)]


def _sma(values: list[float], window: int) -> float | None:
    if len(values) < window:
        return None
    return sum(values[-window:]) / window


def trend_state(closes: list[float]) -> dict[str, Any]:
    """Up, down or flat, from the 50-day average and its ten-day change."""
    if len(closes) < TREND_MIN_DAYS:
        return {"trend": "unknown", "measured": False,
                "reason": "daily_history_short:%d_of_%d" % (len(closes), TREND_MIN_DAYS),
                "sma": None, "sma_ten_days_ago": None}
    sma_now = _sma(closes, TREND_SMA_DAYS)
    sma_then = _sma(closes[:-TREND_SLOPE_DAYS], TREND_SMA_DAYS)
    if sma_now is None or sma_then is None:
        return {"trend": "unknown", "measured": False, "reason": "daily_average_unavailable",
                "sma": None, "sma_ten_days_ago": None}
    last = closes[-1]
    if last > sma_now and sma_now > sma_then:
        trend = "up"
    elif last < sma_now and sma_now < sma_then:
        trend = "down"
    else:
        trend = "flat"
    return {"trend": trend, "measured": True, "reason": "", "sma": round(sma_now, 8),
            "sma_ten_days_ago": round(sma_then, 8)}


def trend_gate(direction: str, closes: list[float]) -> dict[str, Any]:
    """Allow a BUY only in an up trend and a SELL only in a down trend."""
    state = trend_state(closes)
    side = str(direction or "").upper()
    if not state["measured"]:
        return {**state, "allowed": True, "blocked": False, "gate": "daily_trend"}
    wanted = "up" if side == "BUY" else "down" if side == "SELL" else ""
    allowed = bool(wanted) and state["trend"] == wanted
    return {**state, "gate": "daily_trend", "allowed": allowed, "blocked": not allowed,
            "reason": "" if allowed else "daily_trend_is_" + state["trend"]}


def atr_percent_series(candles: Iterable[Any], period: int = VOLATILITY_ATR_PERIOD) -> list[float]:
    """ATR as a fraction of the close, one value per bar once enough bars exist."""
    rows = []
    for candle in candles:
        high, low, close = _value(candle, "high"), _value(candle, "low"), _value(candle, "close")
        if high is None or low is None or close is None or close <= 0 or high < low:
            continue
        rows.append((high, low, close))
    out: list[float] = []
    true_ranges: list[float] = []
    for index, (high, low, close) in enumerate(rows):
        previous = rows[index - 1][2] if index else close
        true_ranges.append(max(high - low, abs(high - previous), abs(low - previous)))
        if len(true_ranges) < period:
            continue
        window = true_ranges[-period:]
        out.append(sum(window) / period / close)
    return out


def _percentile_rank(window: list[float], value: float) -> float:
    if not window:
        return 0.5
    below = sum(1 for item in window if item < value)
    equal = sum(1 for item in window if item == value)
    return (below + 0.5 * equal) / len(window)


def volatility_tail_gate(series: list[float], tail: float = VOLATILITY_TAIL,
                         window: int = VOLATILITY_WINDOW) -> dict[str, Any]:
    """Refuse an entry in the top or bottom tail of the instrument's own volatility."""
    if len(series) < VOLATILITY_MIN_WINDOW:
        return {"gate": "volatility_tail", "measured": False, "allowed": True, "blocked": False,
                "reason": "volatility_history_short:%d_of_%d" % (len(series), VOLATILITY_MIN_WINDOW),
                "rank": None, "value": None}
    recent = series[-window:]
    value = series[-1]
    rank = _percentile_rank(recent, value)
    blocked = rank >= 1.0 - tail or rank <= tail
    return {"gate": "volatility_tail", "measured": True, "allowed": not blocked,
            "blocked": blocked, "rank": round(rank, 4), "value": round(value, 8),
            "tail": tail, "window": len(recent),
            "reason": "" if not blocked else ("volatility_top_tail" if rank >= 1.0 - tail
                                              else "volatility_bottom_tail")}


def spread_gate(spread_pct: Any, recent_spreads: Iterable[Any] | None,
                quantile: float = SPREAD_QUANTILE,
                min_samples: int = SPREAD_MIN_SAMPLES) -> dict[str, Any]:
    """Refuse an entry when the quoted spread is wide against its own recent distribution."""
    try:
        current = float(spread_pct)
    except (TypeError, ValueError):
        return {"gate": "spread", "measured": False, "allowed": True, "blocked": False,
                "reason": "spread_unobserved", "quantile_value": None, "samples": 0}
    samples = []
    for item in recent_spreads or []:
        try:
            number = float(item)
        except (TypeError, ValueError):
            continue
        if number == number and number > 0:
            samples.append(number)
    if len(samples) < min_samples:
        return {"gate": "spread", "measured": False, "allowed": True, "blocked": False,
                "reason": "spread_history_short:%d_of_%d" % (len(samples), min_samples),
                "quantile_value": None, "samples": len(samples), "current": round(current, 6)}
    ordered = sorted(samples)
    index = min(len(ordered) - 1, max(0, int(round(quantile * (len(ordered) - 1)))))
    limit = ordered[index]
    blocked = current > limit
    return {"gate": "spread", "measured": True, "allowed": not blocked, "blocked": blocked,
            "quantile": quantile, "quantile_value": round(limit, 6),
            "current": round(current, 6), "samples": len(samples),
            "reason": "" if not blocked else "spread_above_own_%.0fth_percentile" % (quantile * 100)}


def stop_floor_k() -> float:
    """How many round-trip costs a stop has to be away from the entry, as configured.

    Eight is the default the study started from. It is read from the environment so the
    same code can be re-run at another multiple without editing the rule, and a malformed
    or non-positive value raises instead of quietly falling back to a number nobody chose.
    """
    raw = (os.getenv(STOP_FLOOR_ENV) or "").strip()
    if not raw:
        return STOP_FLOOR_K
    try:
        value = float(raw)
    except ValueError:
        raise ValueError("stop_floor_k_malformed:" + raw[:16]) from None
    if value != value or value <= 0 or value == float("inf"):
        raise ValueError("stop_floor_k_out_of_range:" + raw[:16])
    return value


def stop_distance_pct(entry: Any, stop_loss: Any) -> float | None:
    """How far the stop is from the entry, as a percent of the entry price."""
    try:
        entry_value, stop_value = float(entry), float(stop_loss)
    except (TypeError, ValueError):
        return None
    if entry_value != entry_value or stop_value != stop_value or entry_value <= 0:
        return None
    distance = abs(entry_value - stop_value) / abs(entry_value) * 100.0
    return round(distance, 6) if distance > 0 else None


def stop_distance_floor(stop_pct: Any, round_trip_cost_pct: Any,
                        k: float | None = None) -> dict[str, Any]:
    """Refuse a stop that sits closer than K round-trip costs from the entry.

    The rule is stated in price terms because that is what the cost store measures: the
    spread of the instrument as a percent of its price. A stop at the same distance as the
    spread hands the whole spread to the broker before the market has done anything, and
    the ratio of stop to cost is the same number as cost per R inverted - at K = 8 the
    floor refuses exactly the trades whose cost per R is above 0.125.

    Either side missing is an abstention, not a refusal: an unmeasured cost is not a cheap
    one, but neither is it evidence that this stop is too close. The current quote is
    already refused elsewhere when it cannot be observed; this gate only adds the rule the
    store can answer.
    """
    multiple = stop_floor_k() if k is None else float(k)
    if multiple != multiple or multiple <= 0:
        raise ValueError("stop_floor_k_out_of_range")
    try:
        stop = float(stop_pct)
        cost = float(round_trip_cost_pct)
    except (TypeError, ValueError):
        return {"gate": "stop_distance_floor", "measured": False, "allowed": True,
                "blocked": False, "reason": "stop_distance_or_cost_unobserved",
                "k": multiple, "stop_distance_pct": None, "round_trip_cost_pct": None,
                "required_stop_pct": None, "multiple_of_cost": None}
    if not (stop > 0) or not (cost > 0):
        return {"gate": "stop_distance_floor", "measured": False, "allowed": True,
                "blocked": False, "reason": "stop_distance_or_cost_unobserved",
                "k": multiple, "stop_distance_pct": None, "round_trip_cost_pct": None,
                "required_stop_pct": None, "multiple_of_cost": None}
    required = multiple * cost
    blocked = stop < required
    return {"gate": "stop_distance_floor", "measured": True, "allowed": not blocked,
            "blocked": blocked, "k": multiple,
            "stop_distance_pct": round(stop, 6),
            "round_trip_cost_pct": round(cost, 6),
            "required_stop_pct": round(required, 6),
            "multiple_of_cost": round(stop / cost, 4),
            "reason": "" if not blocked else "stop_distance_below_%gx_round_trip_cost" % multiple}


def rollover_window(raw: str | None = None) -> tuple[int, int]:
    """The excluded settlement window in UTC hours, as [start, end)."""
    value = os.getenv(ROLLOVER_ENV) if raw is None else raw
    text = (value or DEFAULT_ROLLOVER).strip()
    parts = text.replace(",", "-").split("-")
    if len(parts) != 2:
        raise ValueError("rollover_window_malformed:" + text[:16])
    try:
        start, end = int(parts[0]), int(parts[1])
    except ValueError:
        raise ValueError("rollover_window_malformed:" + text[:16]) from None
    if not (0 <= start < 24 and 0 <= end <= 24) or start == end:
        raise ValueError("rollover_window_out_of_range:" + text[:16])
    return start, end


def rollover_gate(timestamp: int, window: tuple[int, int] | None = None) -> dict[str, Any]:
    """Refuse an entry whose bar falls inside the daily settlement window."""
    start, end = window or rollover_window()
    if not isinstance(timestamp, int) or timestamp <= 0:
        return {"gate": "rollover", "measured": False, "allowed": True, "blocked": False,
                "reason": "bar_timestamp_unknown", "window_utc": [start, end]}
    hour = (timestamp // 3600) % 24
    blocked = start <= hour < end if start < end else (hour >= start or hour < end)
    return {"gate": "rollover", "measured": True, "allowed": not blocked, "blocked": blocked,
            "window_utc": [start, end], "hour_utc": hour,
            "reason": "" if not blocked else "rollover_window"}


def evaluate(direction: str, candles: Iterable[Any], *, spread_pct: Any = None,
             recent_spreads: Iterable[Any] | None = None,
             timestamp: int | None = None,
             stop_pct: Any = None, round_trip_cost_pct: Any = None) -> dict[str, Any]:
    """Every gate for one candidate, with the blocked reasons gathered.

    The caller gets one verdict and the detail behind each gate, so a refusal can be read
    as "the trend was flat" rather than as an unexplained skip.
    """
    bars = list(candles)
    gates = {
        "daily_trend": trend_gate(direction, daily_closes(bars)),
        "volatility_tail": volatility_tail_gate(atr_percent_series(bars)),
        "spread": spread_gate(spread_pct, recent_spreads),
        "rollover": rollover_gate(int(timestamp) if timestamp else _timestamp(bars[-1]) if bars else 0),
        "stop_distance_floor": stop_distance_floor(stop_pct, round_trip_cost_pct),
    }
    blocked = [name for name, gate in gates.items() if gate.get("blocked")]
    unmeasured = [name for name, gate in gates.items() if not gate.get("measured", True)]
    return {
        "allowed": not blocked,
        "blocked": blocked,
        "unmeasured": unmeasured,
        "reasons": [gates[name].get("reason", "") for name in blocked],
        "gates": gates,
        "affects": "entry_only",
    }
