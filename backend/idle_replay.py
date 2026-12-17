"""Replay history when the cycle has nothing to trade, inside a budget it cannot overrun.

The scan must never stop because nothing is tradeable: a closed market or an empty
instrument set is a state, and the time is better spent replaying history than idling.
This module owns the bounds on that work, not the replay itself:

* it only runs when there is no tradeable slot to serve, so the scan can never queue
  behind it;
* it stops before starting an instrument when the clock budget is spent or the memory
  headroom has fallen below the floor, and it says which of the two stopped it;
* a pass that overruns its own budget disables itself for the rest of the process rather
  than being tuned. The scan wins, and the reason is recorded;
* it never raises: a replay that fails is a reported failure, not a broken cycle.

The replay itself is injected, so this stays testable without candles or an engine.
"""
from __future__ import annotations

import os
import time
from typing import Any, Callable, Iterable

ENABLED_ENV = "TSL_IDLE_REPLAY_ENABLED"
MAX_SECONDS_ENV = "TSL_IDLE_REPLAY_MAX_SECONDS"
MIN_HEADROOM_ENV = "TSL_IDLE_REPLAY_MIN_HEADROOM_MB"
LIMIT_ENV = "TSL_IDLE_REPLAY_INSTRUMENTS"

DEFAULT_MAX_SECONDS = 45.0
DEFAULT_MIN_HEADROOM_MB = 450
DEFAULT_LIMIT = 2
MAX_LIMIT = 6

_DISABLED_REASON: str | None = None


def _env_number(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def max_seconds() -> float:
    return _env_number(MAX_SECONDS_ENV, DEFAULT_MAX_SECONDS)


def min_headroom_mb() -> int:
    return int(_env_number(MIN_HEADROOM_ENV, DEFAULT_MIN_HEADROOM_MB))


def instrument_limit() -> int:
    return max(1, min(MAX_LIMIT, int(_env_number(LIMIT_ENV, DEFAULT_LIMIT))))


def enabled() -> bool:
    """On unless switched off, and off for good once a pass overran its budget."""
    if _DISABLED_REASON:
        return False
    return str(os.environ.get(ENABLED_ENV, "1")).strip().lower() not in {"0", "false", "no", "off"}


def disable(reason: str) -> None:
    global _DISABLED_REASON
    _DISABLED_REASON = str(reason or "disabled")


def reset() -> None:
    global _DISABLED_REASON
    _DISABLED_REASON = None


def status() -> dict[str, Any]:
    return {"enabled": enabled(), "disabled_reason": _DISABLED_REASON,
            "max_seconds": max_seconds(), "min_headroom_mb": min_headroom_mb(),
            "instrument_limit": instrument_limit()}


def should_replay(*, tradeable_instruments: int, market_open: bool) -> bool:
    """Idle means there is no slot to serve: a closed market, or nothing tradeable."""
    if not enabled():
        return False
    if tradeable_instruments <= 0:
        return True
    return not market_open


def plan(instruments: Iterable[str], *, limit: int | None = None) -> list[str]:
    """The bounded list of instruments one pass may touch, in the order given."""
    cap = instrument_limit() if limit is None else max(1, min(MAX_LIMIT, int(limit)))
    chosen: list[str] = []
    for item in instruments:
        name = str(item or "").strip().upper()
        if not name or name in chosen:
            continue
        chosen.append(name)
        if len(chosen) >= cap:
            break
    return chosen


def run(instruments: Iterable[str], evaluate: Callable[[str], Any], *,
        memory_probe: Callable[[], int | None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        max_seconds_budget: float | None = None,
        min_headroom_mb_floor: int | None = None,
        limit: int | None = None) -> dict[str, Any]:
    """Replay up to `limit` instruments inside the time and memory budgets.

    Returns a report either way. `stopped_reason` says why it stopped early: `budget`,
    `memory_low`, `no_instruments`, `disabled` or `done`.
    """
    budget = max_seconds() if max_seconds_budget is None else float(max_seconds_budget)
    floor = min_headroom_mb() if min_headroom_mb_floor is None else int(min_headroom_mb_floor)
    items = plan(instruments, limit=limit)
    report: dict[str, Any] = {
        "ran": [], "failed": {}, "stopped_reason": "done", "skipped_instruments": [],
        "seconds": 0.0, "budget_seconds": budget, "min_headroom_mb": floor,
        "headroom_mb": None, "self_disabled": False,
    }
    if not enabled():
        report["stopped_reason"] = "disabled"
        report["disabled_reason"] = _DISABLED_REASON
        report["skipped_instruments"] = items
        return report
    if not items:
        report["stopped_reason"] = "no_instruments"
        return report

    started = clock()
    for index, name in enumerate(items):
        elapsed = clock() - started
        if elapsed >= budget:
            report["stopped_reason"] = "budget"
            report["skipped_instruments"] = items[index:]
            break
        if memory_probe is not None:
            try:
                headroom = memory_probe()
            except Exception:
                headroom = None
            report["headroom_mb"] = headroom
            if headroom is None or int(headroom) < floor:
                report["stopped_reason"] = "memory_low"
                report["skipped_instruments"] = items[index:]
                break
        try:
            report["ran"].append({"instrument": name, "result": evaluate(name)})
        except Exception as exc:                      # a failed replay is a finding, not a crash
            report["failed"][name] = f"{type(exc).__name__}: {str(exc)[:160]}"

    report["seconds"] = round(clock() - started, 2)
    if report["seconds"] > budget:
        # The scan wins. One overrun turns this off instead of being tuned.
        disable("overran_budget")
        report["self_disabled"] = True
        report["stopped_reason"] = "overran_budget"
    return report
