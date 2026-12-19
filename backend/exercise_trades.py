"""What the exercise run actually did, in a form that can be judged.

A trade is only evidence if it carries its cost: the gross move, the spread paid on the way
in, and the result in R after that cost. This module keeps one row per order, filled in at
submission and completed at the close, so the sample can be counted without trusting a
narrative.

Two numbers it exists to keep honest:

* `independent_ideas` - tickets are not trades. Five crypto pairs going long on the same move
  is one idea with five receipts, so each row carries an idea key (asset class, direction,
  four-hour bucket) and the summary counts distinct keys, not rows.
* `net_result_r` - the result in R after the measured round-trip cost, never the gross move.

Nothing here places, sizes or changes an order. It records what the execution path did.
"""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Any

CRYPTO = {"BTCUSD", "ETHUSD", "BCHUSD", "LTCUSD", "XRPUSD", "SOLUSD", "ADAUSD", "DOGEUSD"}
METALS = {"XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD"}
IDEA_BUCKET_SECONDS = 4 * 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS exercise_trades (
    client_request_id TEXT PRIMARY KEY,
    candidate_id TEXT,
    account_mode TEXT,
    instrument TEXT,
    timeframe TEXT,
    direction TEXT,
    opened_at INTEGER,
    entry_price REAL,
    stop_loss REAL,
    take_profit REAL,
    volume REAL,
    spread_pct REAL,
    cost_pct REAL,
    cost_per_r REAL,
    position_id TEXT,
    operation_id TEXT,
    idea_key TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    closed_at INTEGER,
    exit_price REAL,
    close_reason TEXT,
    result_r REAL,
    cost_r REAL,
    net_result_r REAL,
    detail TEXT
)
"""


def _path() -> Path:
    root = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return root / "exercise_trades.sqlite3"


def _connect(path: Path | None = None) -> sqlite3.Connection:
    db = sqlite3.connect(path or _path(), timeout=5.0)
    db.execute(SCHEMA)
    return db


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def asset_class(instrument: str) -> str:
    name = str(instrument or "").strip().upper()
    if name in CRYPTO:
        return "crypto"
    if name in METALS:
        return "metals"
    return "fx"


def idea_key(instrument: str, direction: str, opened_at: float) -> str:
    """The idea a trade belongs to: same asset class, same side, same four-hour window."""
    bucket = int(float(opened_at) // IDEA_BUCKET_SECONDS)
    return f"{asset_class(instrument)}:{str(direction or '').lower()}:{bucket}"


def record_open(candidate: dict, prepared: dict, ack: dict, *, spread_pct: Any = None,
                cost_per_r: Any = None, now: float | None = None,
                path: Path | None = None) -> bool:
    """One row at submission, with the cost measured on the way in."""
    request_id = str(candidate.get("idempotency_key") or "")
    if not request_id:
        return False
    moment = int(now if now is not None else time.time())
    db = _connect(path)
    try:
        db.execute(
            "INSERT OR IGNORE INTO exercise_trades (client_request_id, candidate_id, account_mode,"
            " instrument, timeframe, direction, opened_at, entry_price, stop_loss, take_profit,"
            " volume, spread_pct, cost_pct, cost_per_r, operation_id, idea_key, status)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'open')",
            (request_id, str(candidate.get("candidate_id", "")), str(candidate.get("account_mode", "")),
             str(candidate.get("instrument", "")).upper(), str(candidate.get("timeframe", "")),
             str(candidate.get("direction", "")).lower(), moment,
             _number(prepared.get("entry")), _number(prepared.get("stop_loss")),
             _number(prepared.get("take_profit")), _number(prepared.get("volume")),
             _number(spread_pct), _number(spread_pct), _number(cost_per_r),
             str((ack or {}).get("operation_id", "")),
             idea_key(candidate.get("instrument", ""), candidate.get("direction", ""), moment)))
        db.commit()
        return True
    finally:
        db.close()


def bind_position(position_id: str, *, instrument: str, direction: str,
                  now: float | None = None, window_seconds: int = 900,
                  path: Path | None = None) -> str | None:
    """Attach the broker's position id to the most recent matching unbound order."""
    pid = str(position_id or "").strip()
    if not pid:
        return None
    moment = float(now if now is not None else time.time())
    db = _connect(path)
    try:
        row = db.execute(
            "SELECT client_request_id FROM exercise_trades WHERE position_id IS NULL"
            " AND status = 'open' AND instrument = ? AND direction = ?"
            " AND opened_at >= ? ORDER BY opened_at DESC LIMIT 1",
            (str(instrument or "").upper(), str(direction or "").lower(),
             int(moment - window_seconds))).fetchone()
        if not row:
            return None
        db.execute("UPDATE exercise_trades SET position_id = ? WHERE client_request_id = ?",
                   (pid, row[0]))
        db.commit()
        return str(row[0])
    finally:
        db.close()


def record_close(position_id: str, *, exit_price: Any, reason: str,
                 now: float | None = None, path: Path | None = None) -> dict | None:
    """Complete a row: result in R, the cost it paid, and the net after that cost."""
    pid = str(position_id or "").strip()
    if not pid:
        return None
    moment = int(now if now is not None else time.time())
    db = _connect(path)
    try:
        row = db.execute(
            "SELECT client_request_id, entry_price, stop_loss, direction, cost_per_r"
            " FROM exercise_trades WHERE position_id = ? AND status = 'open'", (pid,)).fetchone()
        if not row:
            return None
        request_id, entry, stop, direction, cost_per_r = row
        entry_v, stop_v, exit_v = _number(entry), _number(stop), _number(exit_price)
        risk = abs(entry_v - stop_v) if entry_v is not None and stop_v is not None else None
        result_r = None
        if risk and exit_v is not None:
            move = exit_v - entry_v if str(direction).lower() == "buy" else entry_v - exit_v
            result_r = round(move / risk, 4)
        cost_r = _number(cost_per_r)
        net_r = round(result_r - cost_r, 4) if result_r is not None and cost_r is not None else None
        db.execute(
            "UPDATE exercise_trades SET status = 'closed', closed_at = ?, exit_price = ?,"
            " close_reason = ?, result_r = ?, cost_r = ?, net_result_r = ?"
            " WHERE client_request_id = ?",
            (moment, exit_v, str(reason or "")[:80], result_r, cost_r, net_r, request_id))
        db.commit()
        return {"client_request_id": request_id, "result_r": result_r, "cost_r": cost_r,
                "net_result_r": net_r}
    finally:
        db.close()


def summary(path: Path | None = None) -> dict[str, Any]:
    """The tally a decision can be made on: tickets, independent ideas, net R after cost."""
    db = _connect(path)
    try:
        rows = [dict(zip(("status", "idea_key", "net_result_r", "result_r", "cost_r"), row))
                for row in db.execute(
                    "SELECT status, idea_key, net_result_r, result_r, cost_r FROM exercise_trades")]
    finally:
        db.close()
    closed = [row for row in rows if row["status"] == "closed"]
    net = [row["net_result_r"] for row in closed if row["net_result_r"] is not None]
    wins = [value for value in net if value > 0]
    ideas = {row["idea_key"] for row in closed if row["idea_key"]}
    return {
        "tickets": len(rows),
        "open": len(rows) - len(closed),
        "closed": len(closed),
        "independent_ideas": len(ideas),
        "closed_with_cost": len(net),
        "wins": len(wins),
        "losses": len(net) - len(wins),
        "net_result_r": round(sum(net), 4) if net else None,
        "average_net_r": round(sum(net) / len(net), 4) if net else None,
        "sample_note": ("tickets are not independent trades; count ideas, not receipts"
                        if len(ideas) != len(closed) else "every closed ticket was its own idea"),
    }
