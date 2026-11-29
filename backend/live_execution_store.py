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
        if action == "open" and count >= max_daily_trades:
            db.execute("ROLLBACK")
            raise ValueError("Daily live request limit reached")
        db.execute("INSERT INTO live_requests(idempotency_key,request_hash,instrument,side,volume,status,created_at,updated_at,action) VALUES(?,?,?,?,?,?,?,?,?)",
                   (idempotency_key, digest, payload["instrument"], payload["side"], payload["volume"], "reserved", now, now, action))
        db.execute("COMMIT")
        return {"reserved": True, "daily_requests_used": count + (1 if action == "open" else 0), "daily_limit": max_daily_trades}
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


def recent_requests(limit: int = 20) -> list[dict[str, Any]]:
    db = _connect()
    try:
        rows = db.execute("SELECT idempotency_key,instrument,side,volume,status,operation_id,created_at,updated_at,detail,action FROM live_requests ORDER BY created_at DESC LIMIT ?",
                          (max(1, min(int(limit), 100)),)).fetchall()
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
