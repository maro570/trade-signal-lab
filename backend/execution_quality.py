"""What a fill actually cost, per instrument and per hour, from our own order flow.

The ledger knows the spread at the moment a candidate was built. It does not know what the
fill cost: the price we asked for, the price we got, how long it took, or which hour of the
day it happened in. Without that, "this instrument is profitable" is a claim about the
signal and not about the trade.

This records each fill through the broker's normal interface and our own journal - no
scraping, no undocumented endpoints - and reports the three numbers that decide whether a
session is worth trading: the spread at request, the slippage between requested and filled,
and the time to fill.

Slippage is signed so that positive is always bad for us: for a BUY, filled above requested
is positive; for a SELL, filled below requested is positive. An unobserved value stays None
rather than becoming zero, because a zero we invented would flatter every average.
"""
from __future__ import annotations

import sqlite3
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS execution_quality (
    record_id TEXT PRIMARY KEY,
    account_mode TEXT NOT NULL,
    instrument TEXT NOT NULL,
    action TEXT NOT NULL,
    side TEXT,
    requested_price REAL,
    filled_price REAL,
    slippage REAL,
    spread_at_request REAL,
    requested_at REAL,
    filled_at REAL,
    time_to_fill_ms REAL,
    hour_utc INTEGER,
    order_id TEXT,
    source TEXT
)
"""


def _db(path: Path | None) -> sqlite3.Connection:
    target = Path(path) if path else Path(__file__).resolve().parent / "data" / "execution_quality.sqlite3"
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


def signed_slippage(side: str, requested: Any, filled: Any) -> float | None:
    """Positive means the fill was worse for us than the price we asked for."""
    want, got = _num(requested), _num(filled)
    if want is None or got is None or want <= 0:
        return None
    direction = str(side or "").strip().upper()
    if direction == "BUY":
        return round((got - want) / want * 10000.0, 6)      # in basis points
    if direction == "SELL":
        return round((want - got) / want * 10000.0, 6)
    return None


def record(*, record_id: str, account_mode: str, instrument: str, action: str,
           side: str | None = None, requested_price: Any = None, filled_price: Any = None,
           spread_at_request: Any = None, requested_at: Any = None, filled_at: Any = None,
           order_id: str = "", source: str = "", path: Path | None = None) -> dict[str, Any]:
    """Store one fill. Storing the same record id twice changes nothing."""
    rid = str(record_id or "").strip()
    if not rid:
        raise ValueError("record_id_required")
    kind = str(action or "").strip().lower()
    if kind not in {"entry", "exit"}:
        raise ValueError("action_must_be_entry_or_exit")
    asked, got = _num(requested_price), _num(filled_price)
    asked_at, got_at = _num(requested_at), _num(filled_at)
    fill_ms = round((got_at - asked_at) * 1000.0, 1) if (asked_at and got_at and got_at >= asked_at) else None
    moment = datetime.fromtimestamp(float(got_at or asked_at or time.time()), timezone.utc)
    db = _db(path)
    try:
        db.execute(
            "INSERT OR IGNORE INTO execution_quality (record_id, account_mode, instrument, action,"
            " side, requested_price, filled_price, slippage, spread_at_request, requested_at,"
            " filled_at, time_to_fill_ms, hour_utc, order_id, source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, str(account_mode or "demo"), str(instrument or "").upper(), kind,
             str(side or "").upper() or None, asked, got, signed_slippage(side or "", asked, got),
             _num(spread_at_request), asked_at, got_at, fill_ms, moment.hour,
             str(order_id or ""), str(source or "")))
        return dict(db.execute("SELECT * FROM execution_quality WHERE record_id = ?", (rid,)).fetchone())
    finally:
        db.close()


def _mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 6) if values else None


def summary(*, path: Path | None = None) -> dict[str, Any]:
    """Per instrument and hour of day: what the spread, the slippage and the fill time were.

    Grouped the way the question is asked - where a trade is profitable and where the cost
    eats it - so a session that only looks cheap on average is visible as expensive in the
    hours it actually trades.
    """
    db = _db(path)
    try:
        rows = [dict(row) for row in db.execute("SELECT * FROM execution_quality")]
    finally:
        db.close()
    buckets: dict[tuple[str, int], dict[str, Any]] = {}
    for row in rows:
        key = (row["instrument"], int(row["hour_utc"] if row["hour_utc"] is not None else -1))
        bucket = buckets.setdefault(key, {"instrument": key[0], "hour_utc": key[1],
                                          "fills": 0, "spread": [], "slippage": [],
                                          "fill_ms": [], "adverse": 0, "slippage_observed": 0})
        bucket["fills"] += 1
        if row["spread_at_request"] is not None:
            bucket["spread"].append(float(row["spread_at_request"]))
        if row["slippage"] is not None:
            bucket["slippage"].append(float(row["slippage"]))
            bucket["slippage_observed"] += 1
            if float(row["slippage"]) > 0:
                bucket["adverse"] += 1
        if row["time_to_fill_ms"] is not None:
            bucket["fill_ms"].append(float(row["time_to_fill_ms"]))
    out = []
    for bucket in buckets.values():
        observed = bucket["slippage_observed"]
        out.append({"instrument": bucket["instrument"], "hour_utc": bucket["hour_utc"],
                    "fills": bucket["fills"],
                    "average_spread_pct": _mean(bucket["spread"]),
                    "average_slippage_bps": _mean(bucket["slippage"]),
                    "worst_slippage_bps": round(max(bucket["slippage"]), 6) if bucket["slippage"] else None,
                    "adverse_fill_share": round(bucket["adverse"] / observed, 4) if observed else None,
                    "average_time_to_fill_ms": _mean(bucket["fill_ms"])})
    out.sort(key=lambda row: (row["instrument"], row["hour_utc"]))
    return {"fills": len(rows), "groups": len(out), "by_instrument_hour": out}
