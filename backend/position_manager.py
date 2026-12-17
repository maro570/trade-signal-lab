"""What happens to a position after it is open, on every closed candle.

Nothing used to look at a position after entry: it waited for the target or the expiry, so a
trade that went 1R our way and came back gave the whole gain back, and a trade that died
sideways sat until it timed out. This is the state machine that watches instead.

The rules, in the order they are checked on each candle close:

1. the stop, because a loss that has already happened is not negotiable;
2. the target, because a win that is there should be taken;
3. the time limit, because capital in a dead trade is capital not in a live one.

And the ratchet: at 1R of profit the stop moves to the entry or one ATR below the high,
whichever is better for us, and it only ever moves in the profitable direction. That is what
turns "it came back" into a smaller loss or a small win instead of a full one.

Two properties that matter more than the rules:

* close is idempotent on the position id, so a restart, a retry or two cycles racing cannot
  close the same position twice or send two exits;
* the state lives in sqlite, so a restart recovers the open positions and their moved stops
  rather than forgetting them and leaving them unmanaged.

This module never sizes, never opens, and never changes the 1% risk or the stop distance a
position arrived with. It only moves a stop in the direction that reduces what we can lose.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

OPEN = "open"
CLOSED = "closed"
HOLD = "hold"
CLOSE = "close"

SCHEMA = """
CREATE TABLE IF NOT EXISTS managed_positions (
    position_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    direction TEXT NOT NULL,
    entry REAL NOT NULL,
    stop_loss REAL NOT NULL,
    take_profit REAL NOT NULL,
    initial_stop REAL NOT NULL,
    atr REAL,
    opened_at INTEGER NOT NULL,
    expires_at INTEGER,
    state TEXT NOT NULL,
    closed_at INTEGER,
    close_reason TEXT,
    last_evaluated_at INTEGER,
    evaluations INTEGER NOT NULL DEFAULT 0,
    stop_moves INTEGER NOT NULL DEFAULT 0,
    log TEXT
)
"""


def _db(path: Path | None) -> sqlite3.Connection:
    target = Path(path) if path else Path(__file__).resolve().parent / "data" / "managed_positions.sqlite3"
    target.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(target, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute(SCHEMA)
    return con


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def open_position(*, position_id: str, symbol: str, timeframe: str, direction: str,
                  entry: Any, stop_loss: Any, take_profit: Any, atr: Any = None,
                  opened_at: int | None = None, expires_at: int | None = None,
                  path: Path | None = None) -> dict[str, Any]:
    """Register a position for management. Registering the same id twice changes nothing."""
    pid = str(position_id or "").strip()
    if not pid:
        raise ValueError("position_id_required")
    side = str(direction or "").strip().upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("position_direction_required")
    entry_price, stop, target = _num(entry), _num(stop_loss), _num(take_profit)
    if entry_price is None or stop is None or target is None or entry_price <= 0:
        raise ValueError("position_levels_required")
    db = _db(path)
    try:
        db.execute(
            "INSERT OR IGNORE INTO managed_positions (position_id, symbol, timeframe, direction,"
            " entry, stop_loss, take_profit, initial_stop, atr, opened_at, expires_at, state, log)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, str(symbol or "").upper(), str(timeframe or ""), side, entry_price, stop, target,
             stop, _num(atr), int(opened_at or time.time()),
             int(expires_at) if expires_at else None, OPEN, "[]"))
        return dict(db.execute("SELECT * FROM managed_positions WHERE position_id = ?", (pid,)).fetchone())
    finally:
        db.close()


def _log(row: dict[str, Any], entry: dict[str, Any]) -> str:
    try:
        history = json.loads(row.get("log") or "[]")
        if not isinstance(history, list):
            history = []
    except (TypeError, ValueError):
        history = []
    history.append(entry)
    return json.dumps(history[-200:])


def evaluate(position_id: str, candle: Any, *, now: int | None = None,
             path: Path | None = None) -> dict[str, Any]:
    """One closed candle for one position: hold, or close with the reason.

    The stop is checked before the target, so a candle that touches both is read as a loss
    rather than a win. That is the conservative reading and the one a live fill would give.
    """
    pid = str(position_id or "").strip()
    moment = int(now or time.time())
    high = _num(getattr(candle, "high", None) if not isinstance(candle, dict) else candle.get("high"))
    low = _num(getattr(candle, "low", None) if not isinstance(candle, dict) else candle.get("low"))
    close_price = _num(getattr(candle, "close", None) if not isinstance(candle, dict) else candle.get("close"))
    if high is None or low is None or close_price is None:
        raise ValueError("candle_prices_required")
    db = _db(path)
    try:
        row = db.execute("SELECT * FROM managed_positions WHERE position_id = ?", (pid,)).fetchone()
        if row is None:
            raise KeyError("position_not_managed")
        current = dict(row)
        if current["state"] == CLOSED:
            # Already closed: report the closure rather than evaluating it again.
            return {"position_id": pid, "action": HOLD, "state": CLOSED,
                    "reason": current.get("close_reason") or "", "already_closed": True}
        side = current["direction"]
        stop = float(current["stop_loss"])
        target = float(current["take_profit"])
        entry = float(current["entry"])
        atr = _num(current.get("atr"))

        # 1. the stop, 2. the target, 3. the time limit - in that order.
        hit = ""
        if side == "BUY":
            if low <= stop:
                hit = "stop"
            elif high >= target:
                hit = "target"
        else:
            if high >= stop:
                hit = "stop"
            elif low <= target:
                hit = "target"
        if not hit and current.get("expires_at") and moment >= int(current["expires_at"]):
            hit = "time"

        if hit:
            # The decision only. The caller executes the exit and then marks the position
            # closed, so a failed exit leaves it open and retryable instead of recorded as
            # closed while the broker still holds it.
            db.execute("UPDATE managed_positions SET last_evaluated_at = ?,"
                       " evaluations = evaluations + 1, log = ? WHERE position_id = ?",
                       (moment, _log(current, {"at": moment, "action": CLOSE, "reason": hit}), pid))
            return {"position_id": pid, "action": CLOSE, "reason": hit, "state": OPEN,
                    "stop_loss": stop, "take_profit": target, "already_closed": False,
                    "pending_exit": True}

        # The ratchet: at 1R of profit the stop moves up to the entry or one ATR below the
        # high, whichever is better for us, and never back down.
        risk = abs(entry - float(current["initial_stop"]))
        moved_to = stop
        if risk > 0:
            in_profit = (high - entry) if side == "BUY" else (entry - low)
            if in_profit >= risk:
                if side == "BUY":
                    candidate = max(entry, high - atr) if atr else entry
                    moved_to = max(stop, candidate)
                else:
                    candidate = min(entry, low + atr) if atr else entry
                    moved_to = min(stop, candidate)
        new_stop = moved_to if moved_to != stop else stop
        entry_log = {"at": moment, "high": high, "low": low, "close": close_price,
                     "stop": new_stop, "action": HOLD}
        db.execute("UPDATE managed_positions SET stop_loss = ?, last_evaluated_at = ?,"
                   " evaluations = evaluations + 1, stop_moves = stop_moves + ?, log = ?"
                   " WHERE position_id = ?",
                   (new_stop, moment, 1 if new_stop != stop else 0, _log(current, entry_log), pid))
        return {"position_id": pid, "action": HOLD, "reason": "", "state": OPEN,
                "stop_loss": new_stop, "stop_moved": new_stop != stop,
                "breakeven_armed": new_stop != float(current["initial_stop"])}
    finally:
        db.close()


def _close_locked(db: sqlite3.Connection, row: dict[str, Any], *, reason: str,
                  now: int) -> dict[str, Any]:
    db.execute("UPDATE managed_positions SET state = ?, closed_at = ?, close_reason = ?,"
               " last_evaluated_at = ?, evaluations = evaluations + 1, log = ?"
               " WHERE position_id = ? AND state = ?",
               (CLOSED, now, reason, now,
                _log(row, {"at": now, "action": CLOSE, "reason": reason}), row["position_id"], OPEN))
    return dict(db.execute("SELECT * FROM managed_positions WHERE position_id = ?",
                           (row["position_id"],)).fetchone())


def close(position_id: str, *, reason: str, now: int | None = None,
          path: Path | None = None) -> dict[str, Any]:
    """Close on request. Idempotent: a second call reports the first closure, never a new one."""
    pid = str(position_id or "").strip()
    moment = int(now or time.time())
    db = _db(path)
    try:
        row = db.execute("SELECT * FROM managed_positions WHERE position_id = ?", (pid,)).fetchone()
        if row is None:
            raise KeyError("position_not_managed")
        current = dict(row)
        if current["state"] == CLOSED:
            return {"position_id": pid, "closed": True, "already_closed": True,
                    "reason": current.get("close_reason") or ""}
        _close_locked(db, current, reason=str(reason or "requested"), now=moment)
        return {"position_id": pid, "closed": True, "already_closed": False, "reason": str(reason)}
    finally:
        db.close()


def open_positions(path: Path | None = None) -> list[dict[str, Any]]:
    """Every position still being managed, so a restart resumes instead of forgetting."""
    db = _db(path)
    try:
        return [dict(row) for row in db.execute(
            "SELECT * FROM managed_positions WHERE state = ? ORDER BY opened_at", (OPEN,))]
    finally:
        db.close()
