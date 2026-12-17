"""Stop trading after the kind of loss that repeats.

Six instruments can each take a full stop the same day and nothing notices, because every
candidate is judged on its own. These are the three brakes that look at the book instead:

* three stop-outs across everything within 24 hours locks the whole book for six candles of
  the frame being considered - a run of losses is evidence about the market, not about the
  next signal;
* a 5% drawdown from the day's opening equity locks until the next day, because a bad day
  has a way of continuing;
* one candle of cooldown per symbol after any close, so a position that just ended is not
  immediately re-entered on the same bar.

It is a brake on entries only. Exits are never checked here and never blocked: a denied exit
is worse than a denied entry, and this module has no way to deny one.

Every block is recorded with the rule that caused it, because that record is how the
thresholds get tuned later - a brake nobody can measure is a brake nobody can trust.
"""
from __future__ import annotations

from typing import Any, Iterable

MAX_STOP_OUTS = 3
STOP_OUT_WINDOW_SECONDS = 24 * 3600
LOCK_CANDLES = 6
DRAWDOWN_LOCK_PCT = 5.0
SYMBOL_COOLDOWN_CANDLES = 1


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _is_stop_out(row: dict[str, Any]) -> bool:
    for field in ("status", "close_reason", "reason", "result"):
        if str(row.get(field, "")).strip().lower() in {"stop", "stop_loss", "stopped"}:
            return True
    result = _number(row.get("result_pct"))
    return result is not None and result < 0


def check(*, symbol: str, timeframe: str, now: float, closes: Iterable[dict[str, Any]] | None,
          equity: dict[str, Any] | None = None,
          interval_seconds: int = 300) -> dict[str, Any]:
    """Whether a new entry is allowed, and if not, which rule stopped it.

    `closes` are the book's recent closed trades, each with a symbol, a close time and either
    a stop-out marker or a negative result. `equity` carries the day's opening and current
    equity when it is known; an unknown equity cannot trip the drawdown rule, and that is
    stated rather than assumed to be zero drawdown.
    """
    rows = [row for row in (closes or []) if isinstance(row, dict)]
    name = str(symbol or "").strip().upper()
    moment = float(now)
    candle = max(1, int(interval_seconds))

    stop_outs = [row for row in rows
                 if _is_stop_out(row)
                 and 0 <= moment - float(row.get("closed_at") or 0) <= STOP_OUT_WINDOW_SECONDS]
    if len(stop_outs) >= MAX_STOP_OUTS:
        latest = max(float(row.get("closed_at") or 0) for row in stop_outs)
        until = latest + LOCK_CANDLES * candle
        if moment < until:
            return {"allowed": False, "rule": "stop_out_run",
                    "detail": f"{len(stop_outs)} stop-outs in {STOP_OUT_WINDOW_SECONDS // 3600}h; "
                              f"locked for {LOCK_CANDLES} candles",
                    "stop_outs": len(stop_outs), "locked_until": until}

    day_open = _number((equity or {}).get("day_open"))
    current = _number((equity or {}).get("current"))
    if day_open and current is not None and day_open > 0:
        drawdown = (day_open - current) / day_open * 100.0
        if drawdown >= DRAWDOWN_LOCK_PCT:
            return {"allowed": False, "rule": "daily_drawdown",
                    "detail": f"{round(drawdown, 2)}% down from the day open",
                    "drawdown_pct": round(drawdown, 2), "locked_until": None}

    for row in rows:
        if str(row.get("symbol", "")).strip().upper() != name:
            continue
        closed_at = float(row.get("closed_at") or 0)
        if 0 <= moment - closed_at < SYMBOL_COOLDOWN_CANDLES * candle:
            return {"allowed": False, "rule": "symbol_cooldown",
                    "detail": f"{name} closed {int(moment - closed_at)}s ago",
                    "cooldown_until": closed_at + SYMBOL_COOLDOWN_CANDLES * candle}

    return {"allowed": True, "rule": "", "detail": ""}
