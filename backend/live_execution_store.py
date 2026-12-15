"""Durable local journal for live request idempotency and async operation tracking."""
from __future__ import annotations
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _db_path() -> Path:
    configured = os.getenv("TSL_LIVE_JOURNAL_PATH", "").strip()
    if configured:
        return Path(configured)
    data_dir = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return data_dir / "live_execution.sqlite3"


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=10000")
    db.execute("""CREATE TABLE IF NOT EXISTS live_requests (
        idempotency_key TEXT PRIMARY KEY,
        request_hash TEXT NOT NULL,
        instrument TEXT NOT NULL,
        side TEXT NOT NULL,
        volume TEXT NOT NULL,
        status TEXT NOT NULL,
        operation_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        detail TEXT,
        action TEXT NOT NULL DEFAULT 'open'
    )""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(live_requests)")}
    if "action" not in columns:
        db.execute("ALTER TABLE live_requests ADD COLUMN action TEXT NOT NULL DEFAULT 'open'")
    db.execute("CREATE INDEX IF NOT EXISTS idx_live_requests_created ON live_requests(created_at)")
    db.execute("""CREATE TABLE IF NOT EXISTS execution_quotes (
        account_mode TEXT NOT NULL,
        client_request_id TEXT NOT NULL,
        instrument TEXT NOT NULL,
        action TEXT NOT NULL CHECK(action IN ('open','close')),
        bid REAL NOT NULL CHECK(bid > 0),
        ask REAL NOT NULL CHECK(ask >= bid),
        quote_timestamp TEXT NOT NULL,
        point_digits INTEGER NOT NULL CHECK(point_digits BETWEEN 0 AND 12),
        created_at TEXT NOT NULL,
        PRIMARY KEY(account_mode, client_request_id)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS execution_fills (
        account_mode TEXT NOT NULL,
        client_request_id TEXT NOT NULL,
        deal_id TEXT NOT NULL,
        position_id TEXT,
        instrument TEXT NOT NULL,
        direction TEXT NOT NULL CHECK(direction IN ('buy','sell')),
        fill_price REAL NOT NULL CHECK(fill_price > 0),
        fill_timestamp TEXT NOT NULL,
        volume TEXT,
        PRIMARY KEY(account_mode, deal_id)
    )""")
    fill_columns = {row[1] for row in db.execute("PRAGMA table_info(execution_fills)")}
    for column in ("commission", "swap", "fee"):
        if column not in fill_columns:
            db.execute(f"ALTER TABLE execution_fills ADD COLUMN {column} REAL")
    db.execute("CREATE INDEX IF NOT EXISTS idx_execution_fills_request ON execution_fills(account_mode,client_request_id)")
    return db


def reserve_request(idempotency_key: str, payload: dict[str, Any], max_daily_trades: int) -> dict[str, Any]:
    """Atomically reserve a unique request; a reservation is never silently reused."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    day = datetime.now(timezone.utc).date().isoformat()
    db = _connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT request_hash,status,operation_id FROM live_requests WHERE idempotency_key=?",
                              (idempotency_key,)).fetchone()
        if existing:
            db.execute("ROLLBACK")
            if existing[0] != digest:
                raise ValueError("Idempotency key already belongs to a different request")
            raise ValueError(f"Idempotency key has already been used (status={existing[1]}); reconcile, do not resend")
        action = str(payload.get("action", "open"))
        if action not in {"open", "close"}:
            db.execute("ROLLBACK")
            raise ValueError("Unsupported live request action")
        count = db.execute("SELECT COUNT(*) FROM live_requests WHERE substr(created_at,1,10)=? AND status!='rejected' AND action='open'",
                           (day,)).fetchone()[0]
        if action == "open" and max_daily_trades > 0 and count >= max_daily_trades:
            db.execute("ROLLBACK")
            raise ValueError("Daily live request limit reached")
        db.execute("INSERT INTO live_requests(idempotency_key,request_hash,instrument,side,volume,status,created_at,updated_at,action) VALUES(?,?,?,?,?,?,?,?,?)",
                   (idempotency_key, digest, payload["instrument"], payload["side"], payload["volume"], "reserved", now, now, action))
        db.execute("COMMIT")
        return {"reserved": True, "daily_requests_used": count + (1 if action == "open" else 0), "daily_limit": max_daily_trades if max_daily_trades > 0 else None}
    except Exception:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    finally:
        db.close()


def update_request(idempotency_key: str, status: str, operation_id: str | None = None, detail: str | None = None) -> None:
    allowed = {"reserved", "accepted", "pending", "confirmed", "rejected", "failed", "unknown", "closed"}
    if status not in allowed:
        raise ValueError("Unsupported live journal status")
    db = _connect()
    try:
        db.execute("UPDATE live_requests SET status=?,operation_id=COALESCE(?,operation_id),updated_at=?,detail=? WHERE idempotency_key=?",
                   (status, operation_id, datetime.now(timezone.utc).isoformat(), (detail or "")[:300], idempotency_key))
    finally:
        db.close()


def recent_requests(limit: int = 20, account_mode: str | None = None) -> list[dict[str, Any]]:
    if account_mode not in {None, "demo", "real"}:
        raise ValueError("account_mode must be demo or real")
    db = _connect()
    try:
        sql = "SELECT idempotency_key,instrument,side,volume,status,operation_id,created_at,updated_at,detail,action FROM live_requests"
        params: tuple[Any, ...] = ()
        if account_mode:
            sql += " WHERE idempotency_key LIKE ?"
            params = (account_mode + ":%",)
        sql += " ORDER BY created_at DESC LIMIT ?"
        rows = db.execute(sql, (*params, max(1, min(int(limit), 100)))).fetchall()
        keys = ("idempotency_key", "instrument", "side", "volume", "status", "operation_id", "created_at", "updated_at", "detail", "action")
        return [dict(zip(keys, row)) for row in rows]
    finally:
        db.close()



def unresolved_requests(limit: int = 100) -> list[dict[str, Any]]:
    """Return durable requests whose broker outcome still needs reconciliation."""
    db = _connect()
    try:
        rows = db.execute(
            "SELECT idempotency_key,instrument,side,volume,status,operation_id,created_at,updated_at,detail,action "
            "FROM live_requests WHERE status IN ('reserved','accepted','pending','unknown') "
            "ORDER BY created_at ASC LIMIT ?",
            (max(1, min(int(limit), 500)),),
        ).fetchall()
        keys = ("idempotency_key", "instrument", "side", "volume", "status",
                "operation_id", "created_at", "updated_at", "detail", "action")
        return [dict(zip(keys, row)) for row in rows]
    finally:
        db.close()


def record_execution_quote(*, account_mode: str, client_request_id: str,
                           instrument: str, action: str, bid: float, ask: float,
                           quote_timestamp: str, point_digits: int) -> bool:
    """Persist the executable decision-time quote before an order mutation."""
    from math import isfinite
    if account_mode not in {"demo", "real"} or action not in {"open", "close"}:
        raise ValueError("invalid_execution_quote_scope")
    if not client_request_id or len(client_request_id) > 128:
        raise ValueError("invalid_execution_quote_request_id")
    if not instrument or len(instrument) > 11:
        raise ValueError("invalid_execution_quote_instrument")
    if not all(isfinite(float(x)) for x in (bid, ask)) or bid <= 0 or ask < bid:
        raise ValueError("invalid_execution_quote_prices")
    if not isinstance(point_digits, int) or not 0 <= point_digits <= 12:
        raise ValueError("invalid_execution_quote_precision")
    try:
        parsed = datetime.fromisoformat(str(quote_timestamp).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("invalid_execution_quote_timestamp") from None
    db = _connect()
    try:
        cur = db.execute("""INSERT OR IGNORE INTO execution_quotes
            (account_mode,client_request_id,instrument,action,bid,ask,quote_timestamp,point_digits,created_at)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (account_mode, client_request_id, instrument.upper(), action, float(bid), float(ask),
             parsed.astimezone(timezone.utc).isoformat(), point_digits, datetime.now(timezone.utc).isoformat()))
        return cur.rowcount == 1
    finally:
        db.close()


def record_execution_fill(*, account_mode: str, client_request_id: str,
                          deal_id: str, position_id: str | None, instrument: str,
                          direction: str, fill_price: float, fill_timestamp: str,
                          volume: str | None = None, commission: float | None = None,
                          swap: float | None = None, fee: float | None = None) -> bool:
    """Persist only a broker-reported, correlated execution deal."""
    from math import isfinite
    if account_mode not in {"demo", "real"} or not client_request_id:
        raise ValueError("invalid_execution_fill_scope")
    if not deal_id or not str(deal_id).isdigit() or len(str(deal_id)) > 20:
        raise ValueError("invalid_execution_fill_deal_id")
    if direction not in {"buy", "sell"} or not isfinite(float(fill_price)) or fill_price <= 0:
        raise ValueError("invalid_execution_fill_price_or_direction")
    if any(value is not None and not isfinite(float(value))
           for value in (commission, swap, fee)):
        raise ValueError("invalid_execution_fill_cost")
    try:
        parsed = datetime.fromisoformat(str(fill_timestamp).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("invalid_execution_fill_timestamp") from None
    db = _connect()
    try:
        cur = db.execute("""INSERT OR IGNORE INTO execution_fills
            (account_mode,client_request_id,deal_id,position_id,instrument,direction,fill_price,fill_timestamp,volume,commission,swap,fee)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (account_mode, client_request_id, str(deal_id),
             str(position_id) if position_id is not None else None,
             instrument.upper(), direction, float(fill_price),
             parsed.astimezone(timezone.utc).isoformat(), str(volume) if volume is not None else None,
             float(commission) if commission is not None else None,
             float(swap) if swap is not None else None,
             float(fee) if fee is not None else None))
        return cur.rowcount == 1
    finally:
        db.close()


def execution_cost_observations(account_mode: str, instrument: str | None = None) -> list[dict[str, Any]]:
    """Return only fills correlated to a persisted decision-time executable quote."""
    if account_mode not in {"demo", "real"}:
        raise ValueError("account_mode must be demo or real")
    db = _connect()
    try:
        sql = """SELECT q.instrument,q.action,q.bid,q.ask,q.quote_timestamp,q.point_digits,
                        f.deal_id,f.position_id,f.direction,f.fill_price,f.fill_timestamp,f.volume,
                        f.commission,f.swap,f.fee
                 FROM execution_quotes q JOIN execution_fills f
                   ON f.account_mode=q.account_mode AND f.client_request_id=q.client_request_id
                 WHERE q.account_mode=? AND q.instrument=f.instrument"""
        params: list[Any] = [account_mode]
        if instrument:
            sql += " AND q.instrument=?"
            params.append(instrument.strip().upper())
        sql += " ORDER BY f.fill_timestamp ASC"
        rows = db.execute(sql, params).fetchall()
        keys = ("instrument","action","bid","ask","quote_timestamp","point_digits",
                "deal_id","position_id","direction","fill_price","fill_timestamp","volume",
                "commission","swap","fee")
        return [dict(zip(keys, row)) for row in rows]
    finally:
        db.close()


def execution_fill_for_position(account_mode: str, position_id: str) -> dict[str, Any] | None:
    """Find the original opening fill linked to a position; never return close fills."""
    if account_mode not in {"demo", "real"}:
        raise ValueError("account_mode must be demo or real")
    if not isinstance(position_id, str) or not position_id.strip() or len(position_id) > 100:
        raise ValueError("invalid_position_id")
    db = _connect()
    try:
        rows = db.execute(
            """SELECT f.client_request_id,f.deal_id,f.position_id,f.instrument,
                      f.direction,f.fill_price,f.fill_timestamp,f.volume,
                      f.commission,f.swap,f.fee
               FROM execution_fills f
               JOIN execution_quotes q
                 ON q.account_mode=f.account_mode
                AND q.client_request_id=f.client_request_id
               WHERE f.account_mode=? AND f.position_id=? AND q.action='open'
               ORDER BY f.fill_timestamp ASC LIMIT 2""",
            (account_mode, position_id)
        ).fetchall()
        if len(rows) != 1:
            return None
        keys = ("client_request_id","deal_id","position_id","instrument",
                "direction","fill_price","fill_timestamp","volume","commission","swap","fee")
        return dict(zip(keys, rows[0]))
    finally:
        db.close()
