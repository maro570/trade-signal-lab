"""The pass the cycle runs so open positions are actually watched.

position_manager knows what to do with one position and one candle. This is what makes the
cycle do it: for every open position, fetch the candles for that position's own symbol and
frame, evaluate the newest closed one, and hand any closure to the caller's exit path.

Two things it deliberately does not do:

* it does not submit orders. The exit is injected, so the same pass can be tested without a
  broker and the cycle keeps its single exit path;
* it does not swallow an exit failure. A denied exit is worse than a denied entry, so a
  failing close is raised with the position id rather than logged and forgotten.

A fetch failure for one position is recorded and the pass continues, because one unreachable
symbol must not stop the other positions being watched.
"""
from __future__ import annotations

import time
from typing import Any, Callable

import position_manager


def _latest(candles: Any) -> Any | None:
    rows = candles if isinstance(candles, (list, tuple)) else []
    return rows[-1] if rows else None


def run_pass(*, fetch_candles: Callable[[str, str], Any],
             close_position: Callable[[dict[str, Any], str], Any],
             now: int | None = None,
             path: Any = None,
             rollover_check: Callable[[dict[str, Any]], dict[str, Any]] | None = None
             ) -> dict[str, Any]:
    """Evaluate every managed position once. Returns what happened to each.

    `close_position(position_row, reason)` is the cycle's own exit path. If it raises, the
    pass stops with that error attached to the position, because a silently failed exit is
    the one outcome nobody can afford.

    `rollover_check(position_row)` is optional and off unless the caller passes it: it answers
    whether to flatten this position before the daily rollover, and it is asked before the
    candle is looked at. A caller that does not pass it gets exactly the pass it got before.
    """
    moment = int(now or time.time())
    report: dict[str, Any] = {"evaluated": [], "closed": [], "held": [], "errors": {},
                              "at": moment}
    for position in position_manager.open_positions(path):
        pid = position["position_id"]
        if rollover_check is not None:
            try:
                verdict = rollover_check(position) or {}
            except Exception as exc:  # noqa: BLE001 - a failed check must not skip the exit
                report["errors"][pid] = f"rollover_check_failed:{type(exc).__name__}:{str(exc)[:120]}"
                verdict = {}
            if verdict.get("flatten"):
                reason = str(verdict.get("reason") or "rollover_swap_avoidance")
                try:
                    close_position(position, reason)
                except Exception as exc:  # noqa: BLE001
                    report["errors"][pid] = f"close_failed:{type(exc).__name__}:{str(exc)[:120]}"
                    raise
                position_manager.close(pid, reason=reason, now=moment, path=path)
                report["closed"].append({"position_id": pid, "reason": reason})
                report.setdefault("rollover_flat", []).append(
                    {"position_id": pid, "saving_usd": verdict.get("saving_usd"),
                     "swap_usd": verdict.get("swap_usd"),
                     "round_trip_usd": verdict.get("round_trip_usd")})
                continue
        try:
            candles = fetch_candles(position["symbol"], position["timeframe"])
        except Exception as exc:
            report["errors"][pid] = f"fetch_failed:{type(exc).__name__}:{str(exc)[:120]}"
            continue
        candle = _latest(candles)
        if candle is None:
            report["errors"][pid] = "no_candles"
            continue
        try:
            outcome = position_manager.evaluate(pid, candle, now=moment, path=path)
        except Exception as exc:
            report["errors"][pid] = f"evaluate_failed:{type(exc).__name__}:{str(exc)[:120]}"
            continue
        report["evaluated"].append(pid)
        if outcome.get("action") != position_manager.CLOSE:
            report["held"].append(pid)
            continue
        try:
            close_position(position, outcome.get("reason", ""))
        except Exception as exc:
            # The exit did not happen, so the position stays open and the next pass retries
            # it rather than being recorded as closed while the broker still holds it.
            report["errors"][pid] = f"close_failed:{type(exc).__name__}:{str(exc)[:120]}"
            raise
        position_manager.close(pid, reason=outcome.get("reason", ""), now=moment, path=path)
        report["closed"].append({"position_id": pid, "reason": outcome.get("reason", "")})
    return report
