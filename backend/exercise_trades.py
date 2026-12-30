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
    detail TEXT,
    engine_id TEXT,
    engine_return_pct REAL,
    market_regime TEXT,
    strategy_votes TEXT,
    data_mode TEXT
)
"""

# Columns added after the table shipped. The journal on the host is the one that matters, so
# an existing database has to gain them rather than fail every insert.
_ADDED_COLUMNS = (
    ("notional", "REAL"),
    ("engine_id", "TEXT"),
    ("engine_return_pct", "REAL"),
    ("market_regime", "TEXT"),
    ("strategy_votes", "TEXT"),
    ("data_mode", "TEXT"),
)


def _path() -> Path:
    root = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return root / "exercise_trades.sqlite3"


def _connect(path: Path | None = None) -> sqlite3.Connection:
    db = sqlite3.connect(path or _path(), timeout=5.0)
    db.execute(SCHEMA)
    have = {row[1] for row in db.execute("PRAGMA table_info(exercise_trades)")}
    for name, kind in _ADDED_COLUMNS:
        if name not in have:
            db.execute(f"ALTER TABLE exercise_trades ADD COLUMN {name} {kind}")
    return db


def _strategy_votes(votes: Any) -> str | None:
    """The six family votes as one compact string, or nothing when they were not passed."""
    if votes is None:
        return None
    try:
        import json
        return json.dumps(votes, separators=(",", ":"), ensure_ascii=False)[:2000]
    except (TypeError, ValueError):
        return None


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
            " volume, notional, spread_pct, cost_pct, cost_per_r, operation_id, idea_key, status,"
            " engine_id, engine_return_pct, market_regime, strategy_votes, data_mode)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'open',?,?,?,?,?)",
            (request_id, str(candidate.get("candidate_id", "")), str(candidate.get("account_mode", "")),
             str(candidate.get("instrument", "")).upper(), str(candidate.get("timeframe", "")),
             str(candidate.get("direction", "")).lower(), moment,
             _number(prepared.get("entry")), _number(prepared.get("stop_loss")),
             _number(prepared.get("take_profit")), _number(prepared.get("volume")),
             _number(prepared.get("notional")),
             _number(spread_pct), _number(spread_pct), _number(cost_per_r),
             str((ack or {}).get("operation_id", "")),
             idea_key(candidate.get("instrument", ""), candidate.get("direction", ""), moment),
             str(candidate.get("engine_id") or "")[:60],
             _number(candidate.get("engine_return_pct")),
             str(candidate.get("market_regime") or "")[:60],
             _strategy_votes(candidate.get("strategy_votes")),
             str(candidate.get("data_mode") or "")[:60]))
        db.commit()
        return True
    finally:
        db.close()


def bind_position(position_id: str, *, instrument: str, direction: str,
                  now: float | None = None, window_seconds: int = 900,
                  path: Path | None = None) -> str | None:
    """Attach the broker's position id to the most recent matching unbound order.

    A position id is claimed once and never again. The pass that binds runs on every cycle for
    every open position, so without this check each cycle handed the same position another
    unbound ticket of the same instrument and side: 398 tickets ended up pointing at 146 broker
    positions, and every ticket-based statistic counted one trade two or three times.
    """
    pid = str(position_id or "").strip()
    if not pid:
        return None
    moment = float(now if now is not None else time.time())
    db = _connect(path)
    try:
        claimed = db.execute(
            "SELECT 1 FROM exercise_trades WHERE position_id = ? LIMIT 1", (pid,)).fetchone()
        if claimed:
            return None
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


def has_position(position_id: str, path: Path | None = None) -> bool:
    """Whether any ticket already carries this broker position id."""
    pid = str(position_id or "").strip()
    if not pid:
        return False
    db = _connect(path)
    try:
        return db.execute("SELECT 1 FROM exercise_trades WHERE position_id = ? LIMIT 1",
                          (pid,)).fetchone() is not None
    finally:
        db.close()


def adopt_position(position_id: str, *, instrument: str, direction: str,
                   entry: Any = None, stop_loss: Any = None, take_profit: Any = None,
                   volume: Any = None, opened_at: Any = None,
                   path: Path | None = None) -> bool:
    """Write a ticket for a broker position this journal never recorded.

    A position the account holds and the journal does not know is money with no record: it
    closes with no deal matched to it, so the project's own figure leaves it out and every
    statistic built on tickets ignores it. The row is marked `adopted` so a ticket written
    after the fact is never mistaken for one written at submission, and a missing stop is left
    missing rather than invented - the money still counts, the R does not pretend.
    """
    pid = str(position_id or "").strip()
    if not pid or has_position(pid, path=path):
        return False
    moment = int(opened_at or time.time())
    db = _connect(path)
    try:
        db.execute(
            "INSERT OR IGNORE INTO exercise_trades (client_request_id, candidate_id, account_mode,"
            " instrument, timeframe, direction, opened_at, entry_price, stop_loss, take_profit,"
            " volume, position_id, idea_key, status, data_mode)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'open','adopted')",
            (f"adopted-{pid}", "adopted", "demo", str(instrument or "").upper(), "",
             str(direction or "").lower(), moment, _number(entry), _number(stop_loss),
             _number(take_profit), _number(volume), pid,
             idea_key(instrument, direction, moment)))
        db.commit()
        return True
    finally:
        db.close()


def bound_position_ids(path: Path | None = None) -> set[str]:
    """Every broker position id this journal has ever claimed.

    It is what separates the project's own realized money from the account's: a deal whose
    position id is in this set belongs to a ticket the project opened.
    """
    db = _connect(path)
    try:
        rows = db.execute(
            "SELECT position_id FROM exercise_trades"
            " WHERE position_id IS NOT NULL AND position_id != ''").fetchall()
    finally:
        db.close()
    return {str(row[0]).strip() for row in rows if str(row[0] or "").strip()}


def closed_samples(limit: int = 5, path: Path | None = None) -> list[dict[str, Any]]:
    """The most recent closed tickets, with the numbers R is computed from.

    R and the broker's money disagreed by a wide margin, and the only way to settle it is to
    look at individual tickets: the entry the journal assumed, the stop, the exit the broker
    reported, and the result that came out of them.
    """
    db = _connect(path)
    try:
        rows = db.execute(
            "SELECT instrument, direction, entry_price, stop_loss, exit_price, result_r,"
            " cost_r, net_result_r, position_id, close_reason, opened_at, closed_at,"
            " volume, notional, spread_pct, cost_pct, take_profit, engine_id"
            " FROM exercise_trades WHERE status = 'closed'"
            " ORDER BY closed_at DESC LIMIT ?", (max(1, int(limit)),)).fetchall()
    finally:
        db.close()
    return [{"instrument": str(row[0] or ""), "direction": str(row[1] or ""),
             "entry": row[2], "stop": row[3], "exit": row[4], "result_r": row[5],
             "cost_r": row[6], "net_result_r": row[7],
             "position_id": str(row[8] or ""), "reason": str(row[9] or ""),
             "opened_at": row[10], "closed_at": row[11],
             "volume": row[12], "notional": row[13],
             "spread_pct": row[14], "cost_pct": row[15],
             "take_profit": row[16], "engine_id": str(row[17] or "")} for row in rows]


def open_risk(path: Path | None = None) -> dict[str, Any]:
    """What the open tickets would lose if every one of them hit its stop, in account currency.

    Risk per ticket is the notional it was sized at times the stop distance over the entry, so
    it is the money at stake rather than a count of positions: the same 0.5% is not what a
    hundred-dollar FX ticket and a minimum-lot metal ticket actually put on the line. A ticket
    opened before the notional was journalled cannot be priced and is counted, not assumed.
    """
    db = _connect(path)
    try:
        rows = db.execute(
            "SELECT instrument, entry_price, stop_loss, notional FROM exercise_trades"
            " WHERE status = 'open'").fetchall()
    finally:
        db.close()
    total = 0.0
    priced = 0
    unpriced = 0
    by_instrument: dict[str, float] = {}
    for instrument, entry, stop, notional in rows:
        entry_v, stop_v, notional_v = _number(entry), _number(stop), _number(notional)
        if not entry_v or not stop_v or not notional_v or entry_v == 0:
            unpriced += 1
            continue
        risk = abs(entry_v - stop_v) / entry_v * notional_v
        total += risk
        priced += 1
        key = str(instrument or "")
        by_instrument[key] = round(by_instrument.get(key, 0.0) + risk, 2)
    return {"open_tickets": len(rows), "priced": priced, "unpriced": unpriced,
            "risk_total": round(total, 2),
            "by_instrument": dict(sorted(by_instrument.items(), key=lambda kv: -kv[1])[:15])}


def binding_report(path: Path | None = None) -> dict[str, Any]:
    """How many tickets carry the broker's position id, which a broker close needs to match.

    A ticket with no position id can never be closed from the broker's deal history, so this
    count is the difference between "no trades closed" and "nothing to close them against".
    """
    db = _connect(path)
    try:
        rows = db.execute("SELECT status, position_id FROM exercise_trades").fetchall()
    finally:
        db.close()
    opened = [row for row in rows if str(row[0]) == "open"]
    sample: dict[str, Any] = {}
    try:
        db = _connect(path)
        try:
            row = db.execute(
                "SELECT instrument, direction, opened_at FROM exercise_trades"
                " WHERE status = 'open' AND (position_id IS NULL OR position_id = '')"
                " ORDER BY opened_at DESC LIMIT 1").fetchone()
        finally:
            db.close()
        if row:
            # The strings a bind has to match on, so a mismatch with the broker's own words is
            # visible instead of inferred.
            sample = {"instrument": str(row[0] or ""), "direction": str(row[1] or ""),
                      "opened_at": int(row[2] or 0)}
    except Exception:  # noqa: BLE001 - a sample must not fail the counts
        sample = {}
    bound_ids = {str(row[1]).strip() for row in rows if str(row[1] or "").strip()}
    try:
        db = _connect(path)
        try:
            oldest = db.execute(
                "SELECT MIN(opened_at) FROM exercise_trades").fetchone()
        finally:
            db.close()
        oldest_at = int(oldest[0]) if oldest and oldest[0] else None
    except Exception:  # noqa: BLE001 - a diagnostic must not fail the counts
        oldest_at = None
    return {
        "tickets": len(rows),
        "open": len(opened),
        # Tickets and the broker positions behind them are not the same count: two tickets can
        # carry one position id, and a position can close with no ticket at all. Both numbers
        # travel together so the difference is visible instead of inferred.
        "bound": sum(1 for row in rows if str(row[1] or "").strip()),
        "unique_bound": len(bound_ids),
        "open_bound": sum(1 for row in opened if str(row[1] or "").strip()),
        "oldest_opened_at": oldest_at,
        "sample_open": sample,
    }


def close_from_deal(position_id: str, *, instrument: str, closing_side: str,
                    exit_price: Any, reason: str, closed_at: float | None = None,
                    path: Path | None = None) -> dict | None:
    """Close the ticket a broker deal belongs to, binding it first when it has no broker id.

    A position opened and closed between two supervisor passes never appears in a snapshot, so
    its ticket never receives a position id and its close could never be matched. The deal is
    the record of that position: it carries the position id, the instrument, and the side that
    closed it - the opposite of the position's own side. Without that side there is nothing to
    match on and nothing is invented.
    """
    pid = str(position_id or "").strip()
    side = str(closing_side or "").strip().lower()
    if not pid or side not in {"buy", "sell"}:
        return None
    direction = "sell" if side == "buy" else "buy"
    moment = int(closed_at or time.time())
    db = _connect(path)
    try:
        # A position this journal already holds is not a second trade. Binding it again is how
        # one broker close became two closed tickets with two R results.
        if db.execute("SELECT 1 FROM exercise_trades WHERE position_id = ? LIMIT 1",
                      (pid,)).fetchone():
            return None
        row = db.execute(
            "SELECT client_request_id FROM exercise_trades WHERE status = 'open'"
            " AND (position_id IS NULL OR position_id = '')"
            " AND instrument = ? AND direction = ? AND opened_at <= ?"
            " ORDER BY opened_at DESC LIMIT 1",
            (str(instrument or "").upper(), direction, moment)).fetchone()
        if not row:
            return None
        db.execute("UPDATE exercise_trades SET position_id = ? WHERE client_request_id = ?",
                   (pid, row[0]))
        db.commit()
    finally:
        db.close()
    return record_close(pid, exit_price=exit_price, reason=reason, now=moment, path=path)


def record_close(position_id: str, *, exit_price: Any, reason: str,
                 fallback_level: str | None = None,
                 now: float | None = None, path: Path | None = None) -> dict | None:
    """Complete a row: result in R, the cost it paid, and the net after that cost."""
    pid = str(position_id or "").strip()
    if not pid:
        return None
    moment = int(now if now is not None else time.time())
    db = _connect(path)
    try:
        row = db.execute(
            "SELECT client_request_id, entry_price, stop_loss, direction, cost_per_r, take_profit"
            " FROM exercise_trades WHERE position_id = ? AND status = 'open'", (pid,)).fetchone()
        if not row:
            return None
        request_id, entry, stop, direction, cost_per_r, target = row
        entry_v, stop_v, exit_v = _number(entry), _number(stop), _number(exit_price)
        if exit_v is None and fallback_level in {"stop", "target"}:
            # The broker closes a position at its protective level and does not always report
            # the fill price in the deal. The level it was closed at is then the honest exit:
            # the reason recorded beside it says the price is the level, not a measured fill.
            exit_v = _number(stop if fallback_level == "stop" else target)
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


def attribution(*, since: float | None = None, path: Path | None = None) -> dict[str, Any]:
    """Closed tickets grouped by the engine that produced them, net of the measured cost.

    The stack has more than one engine and more than one strategy family, so a single result
    for the whole book says nothing about which part of it earned. This splits the settled
    sample by the engine recorded on the way in, and reports the same three numbers per
    engine that the whole-book summary reports: how many, how often right, and the average
    result in R after cost.

    A ticket with no engine recorded is reported as `unattributed` rather than dropped:
    quietly excluding the rows that cannot be split is how an attribution table ends up
    describing a different sample than the one it sits next to.
    """
    db = _connect(path)
    try:
        query = ("SELECT engine_id, status, net_result_r, result_r, cost_r, idea_key"
                 + (" FROM exercise_trades WHERE opened_at >= ?" if since is not None else
                    " FROM exercise_trades"))
        params = (int(since),) if since is not None else ()
        rows = [dict(zip(("engine_id", "status", "net_result_r", "result_r", "cost_r", "idea_key"),
                         row)) for row in db.execute(query, params).fetchall()]
    finally:
        db.close()
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(str(row.get("engine_id") or "unattributed"), []).append(row)
    engines = []
    for engine_id in sorted(groups):
        group = groups[engine_id]
        closed = [row for row in group if row["status"] == "closed"]
        net = [row["net_result_r"] for row in closed if row["net_result_r"] is not None]
        wins = [value for value in net if value > 0]
        engines.append({
            "engine_id": engine_id,
            "tickets": len(group),
            "closed": len(closed),
            "open": len(group) - len(closed),
            "closed_with_cost": len(net),
            "wins": len(wins),
            "losses": sum(1 for value in net if value < 0),
            "win_rate": round(len(wins) / len(net), 4) if net else None,
            "mean_net_r": round(sum(net) / len(net), 4) if net else None,
            "sum_net_r": round(sum(net), 4) if net else None,
        })
    all_net = [row["net_result_r"] for row in rows
               if row["status"] == "closed" and row["net_result_r"] is not None]
    all_wins = [value for value in all_net if value > 0]
    return {
        "tickets": len(rows),
        "closed": sum(1 for row in rows if row["status"] == "closed"),
        "closed_with_cost": len(all_net),
        "wins": len(all_wins),
        "losses": sum(1 for value in all_net if value < 0),
        "win_rate": round(len(all_wins) / len(all_net), 4) if all_net else None,
        "mean_net_r": round(sum(all_net) / len(all_net), 4) if all_net else None,
        "sum_net_r": round(sum(all_net), 4) if all_net else None,
        "by_engine": engines,
    }
