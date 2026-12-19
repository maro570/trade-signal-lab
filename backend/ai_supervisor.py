"""Persistent AI supervision event journal.

The journal is deliberately evidence-first: it stores sanitized operational events,
and only fully closed, cost-inclusive Demo outcomes can contribute to strategy metrics.
Real-account outcomes are never admitted into the learning evidence table.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from timeframe_catalog import TIMEFRAMES


def _db_path() -> Path:
    configured = os.getenv("TSL_AI_LEARNING_DB_PATH", "").strip()
    if configured:
        return Path(configured)
    data_dir = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return data_dir / "ai_learning.sqlite3"


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=10000")
    db.execute("""CREATE TABLE IF NOT EXISTS supervisor_events (
        event_id TEXT PRIMARY KEY,
        account_mode TEXT NOT NULL CHECK(account_mode IN ('system','demo','real')),
        event_type TEXT NOT NULL,
        occurred_at TEXT NOT NULL,
        payload_json TEXT NOT NULL
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_supervisor_events_time ON supervisor_events(occurred_at)")
    return db


def _iso(value: str | None = None) -> str:
    raw = value or datetime.now(timezone.utc).isoformat()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        raise ValueError("timestamp_must_be_timezone_aware_iso8601") from None


def _safe_payload(value: dict[str, Any]) -> dict[str, Any]:
    # Allowlisted keys prevent credentials, raw candles, account identifiers and
    # arbitrary request bodies from entering the long-lived learning journal.
    allowed = {
        "symbol", "instrument", "timeframe", "direction", "score", "quality",
        "regime", "decision", "status", "reason", "component", "latency_ms",
        "http_status", "request_method", "request_path", "engine_count", "strategy_count", "error_type",
        "source", "data_is_live", "event_count", "stack_signature", "diagnostic_summary", "edge_request_id", "details"
    }
    result: dict[str, Any] = {}
    for key, item in value.items():
        if key not in allowed:
            continue
        if isinstance(item, (str, int, float, bool)) or item is None:
            if isinstance(item, float) and not math.isfinite(item):
                continue
            result[key] = item if not isinstance(item, str) else item[:500 if key == "stack_signature" else 360 if key == "diagnostic_summary" else 240]
        elif isinstance(item, list):
            result[key] = [str(x)[:120] for x in item[:12] if isinstance(x, (str, int, float, bool))]
        elif isinstance(item, dict) and key == "details":
            safe_details = {}
            for detail_key, detail_value in list(item.items())[:12]:
                normalized_key = str(detail_key).lower()
                if normalized_key in {"api_key", "private_key", "token", "secret", "password", "authorization"}:
                    continue
                if isinstance(detail_value, str):
                    safe_details[str(detail_key)[:60]] = detail_value[:1400 if normalized_key == "summary" else 240]
                elif isinstance(detail_value, list):
                    safe_details[str(detail_key)[:60]] = [
                        str(value)[:180] for value in detail_value[:12]
                        if isinstance(value, (str, int, float, bool))
                    ]
                elif isinstance(detail_value, (int, float, bool)) or detail_value is None:
                    if not isinstance(detail_value, float) or math.isfinite(detail_value):
                        safe_details[str(detail_key)[:60]] = detail_value
            result[key] = safe_details
    return result


def record_event(event_id: str, account_mode: str, event_type: str,
                 payload: dict[str, Any], occurred_at: str | None = None) -> bool:
    if not isinstance(event_id, str) or not 1 <= len(event_id) <= 180:
        raise ValueError("invalid_event_id")
    if account_mode not in {"system", "demo", "real"}:
        raise ValueError("invalid_account_mode")
    if event_type not in {
        "analysis", "ai_review", "server_health", "engine_health",
        "execution_status", "risk_gate", "reconciliation", "exception"
    }:
        raise ValueError("unsupported_event_type")
    if not isinstance(payload, dict):
        raise ValueError("payload_must_be_object")
    safe = _safe_payload(payload)
    db = _connect()
    try:
        cur = db.execute(
            "INSERT OR IGNORE INTO supervisor_events(event_id,account_mode,event_type,occurred_at,payload_json) VALUES(?,?,?,?,?)",
            (event_id, account_mode, event_type, _iso(occurred_at),
             json.dumps(safe, ensure_ascii=False, sort_keys=True, allow_nan=False))
        )
        return cur.rowcount == 1
    finally:
        db.close()




def recent_events(account_mode: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    db = _connect()
    try:
        if account_mode is not None and account_mode not in {"system", "demo", "real"}:
            raise ValueError("invalid_account_mode")
        cap = max(1, min(int(limit), 200))
        if account_mode:
            rows = db.execute(
                "SELECT event_id,account_mode,event_type,occurred_at,payload_json FROM supervisor_events WHERE account_mode=? ORDER BY occurred_at DESC LIMIT ?",
                (account_mode, cap)
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT event_id,account_mode,event_type,occurred_at,payload_json FROM supervisor_events ORDER BY occurred_at DESC LIMIT ?",
                (cap,)
            ).fetchall()
        return [{"event_id": r["event_id"], "account_mode": r["account_mode"],
                 "event_type": r["event_type"], "occurred_at": r["occurred_at"],
                 "payload": json.loads(r["payload_json"])} for r in rows]
    finally:
        db.close()


def status() -> dict[str, Any]:
    """Journal health: how many events are stored and whether the store is durable."""
    db = _connect()
    try:
        events = int(db.execute("SELECT COUNT(*) FROM supervisor_events").fetchone()[0])
    finally:
        db.close()
    durable = os.getenv("TSL_AI_LEARNING_PERSISTENT", "false").strip().lower() in {"1", "true", "yes", "on"}
    return {
        "enabled": True, "journal": "sqlite_wal",
        "durability_confirmed": durable,
        "durability_warning": None if durable else "Configure TSL_AI_LEARNING_PERSISTENT=true only after confirming the configured database path is on a durable mounted volume.",
        "events_recorded": events,
        "real_account_data_used_for_learning": False,
        "automatic_strategy_promotion": False,
        "real_trading_enabled_by_this_module": False,
    }
