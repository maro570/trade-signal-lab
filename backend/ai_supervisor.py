"""Persistent AI-supervisor event and strategy-learning journal.

Client-submitted observations are always unverified. Only trusted broker-sync code
may call record_broker_verified_observation(); no API request can self-assert proof.
The module never places, modifies, or closes broker orders.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _path() -> Path:
    configured = os.getenv("TSL_AI_JOURNAL_PATH", "").strip()
    if configured:
        return Path(configured)
    root = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return root / "ai_supervisor.sqlite3"


def _connect() -> sqlite3.Connection:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=10000")
    db.execute("""CREATE TABLE IF NOT EXISTS supervisor_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_type TEXT NOT NULL,
        severity TEXT NOT NULL,
        summary TEXT NOT NULL,
        details_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_supervisor_events_created ON supervisor_events(created_at)")
    db.execute("""CREATE TABLE IF NOT EXISTS strategy_observations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_mode TEXT NOT NULL CHECK(account_mode IN ('demo','real')),
        strategy_key TEXT NOT NULL,
        symbol TEXT NOT NULL,
        timeframe TEXT NOT NULL,
        direction TEXT NOT NULL CHECK(direction IN ('buy','sell')),
        net_pnl REAL NOT NULL,
        fees REAL NOT NULL DEFAULT 0,
        broker_verified INTEGER NOT NULL DEFAULT 0 CHECK(broker_verified IN (0,1)),
        broker_deal_id TEXT,
        context_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE(account_mode, broker_deal_id)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_strategy_observations_lookup ON strategy_observations(account_mode,strategy_key,created_at)")
    return db


def record_event(event_type: str, severity: str, summary: str,
                 details: dict[str, Any] | None = None) -> dict[str, Any]:
    if severity not in {"info", "warning", "error", "critical"}:
        raise ValueError("invalid_event_severity")
    if not event_type or len(event_type) > 80 or not summary or len(summary) > 600:
        raise ValueError("invalid_event_fields")
    payload = json.dumps(details or {}, ensure_ascii=False, sort_keys=True, allow_nan=False)
    now = datetime.now(timezone.utc).isoformat()
    db = _connect()
    try:
        cur = db.execute(
            "INSERT INTO supervisor_events(event_type,severity,summary,details_json,created_at) VALUES(?,?,?,?,?)",
            (event_type, severity, summary, payload, now))
        return {"id": cur.lastrowid, "event_type": event_type, "severity": severity, "created_at": now}
    finally:
        db.close()


def recent_events(limit: int = 50) -> list[dict[str, Any]]:
    db = _connect()
    try:
        rows = db.execute(
            "SELECT id,event_type,severity,summary,details_json,created_at FROM supervisor_events ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 200)),)).fetchall()
        return [{"id": r["id"], "event_type": r["event_type"], "severity": r["severity"],
                 "summary": r["summary"], "details": json.loads(r["details_json"]),
                 "created_at": r["created_at"]} for r in rows]
    finally:
        db.close()


def record_unverified_observation(*, account_mode: str, strategy_key: str, symbol: str,
                                  timeframe: str, direction: str, net_pnl: float,
                                  fees: float = 0, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Store a candidate only; caller-provided data can never become verified evidence."""
    import math
    if account_mode not in {"demo", "real"}:
        raise ValueError("account_mode_must_be_demo_or_real")
    if not strategy_key or len(strategy_key) > 120 or not symbol or len(symbol) > 32:
        raise ValueError("invalid_strategy_identity")
    if timeframe not in {"1m", "5m", "15m", "1h"} or direction not in {"buy", "sell"}:
        raise ValueError("invalid_strategy_context")
    if not math.isfinite(float(net_pnl)) or not math.isfinite(float(fees)):
        raise ValueError("invalid_pnl_or_fees")
    safe_context = context or {}
    encoded = json.dumps(safe_context, ensure_ascii=False, sort_keys=True, allow_nan=False)
    now = datetime.now(timezone.utc).isoformat()
    db = _connect()
    try:
        cur = db.execute("""INSERT INTO strategy_observations
            (account_mode,strategy_key,symbol,timeframe,direction,net_pnl,fees,broker_verified,context_json,created_at)
            VALUES(?,?,?,?,?,?,?,0,?,?)""",
            (account_mode, strategy_key, symbol.upper(), timeframe, direction,
             float(net_pnl), abs(float(fees)), encoded, now))
        return {"id": cur.lastrowid, "broker_verified": False, "eligible_for_promotion": False,
                "created_at": now}
    finally:
        db.close()


def record_broker_verified_observation(*, account_mode: str, strategy_key: str, symbol: str,
                                       timeframe: str, direction: str, net_pnl: float,
                                       fees: float, broker_deal_id: str,
                                       context: dict[str, Any] | None = None) -> bool:
    """Internal-only ingestion hook; caller must first verify the deal against Exness."""
    import math
    if account_mode not in {"demo", "real"} or not broker_deal_id or not str(broker_deal_id).isdigit():
        raise ValueError("invalid_broker_evidence")
    if not strategy_key or timeframe not in {"1m", "5m", "15m", "1h"} or direction not in {"buy", "sell"}:
        raise ValueError("invalid_strategy_context")
    if not math.isfinite(float(net_pnl)) or not math.isfinite(float(fees)):
        raise ValueError("invalid_pnl_or_fees")
    encoded = json.dumps(context or {}, ensure_ascii=False, sort_keys=True, allow_nan=False)
    db = _connect()
    try:
        cur = db.execute("""INSERT OR IGNORE INTO strategy_observations
            (account_mode,strategy_key,symbol,timeframe,direction,net_pnl,fees,broker_verified,broker_deal_id,context_json,created_at)
            VALUES(?,?,?,?,?,?,?,1,?,?,?)""",
            (account_mode, strategy_key, symbol.upper(), timeframe, direction,
             float(net_pnl), abs(float(fees)), str(broker_deal_id), encoded,
             datetime.now(timezone.utc).isoformat()))
        return cur.rowcount == 1
    finally:
        db.close()


def learning_summary(account_mode: str = "demo") -> dict[str, Any]:
    if account_mode not in {"demo", "real"}:
        raise ValueError("account_mode_must_be_demo_or_real")
    db = _connect()
    try:
        total = db.execute("SELECT COUNT(*) FROM strategy_observations WHERE account_mode=?", (account_mode,)).fetchone()[0]
        verified = db.execute("SELECT COUNT(*) FROM strategy_observations WHERE account_mode=? AND broker_verified=1", (account_mode,)).fetchone()[0]
        rows = db.execute("""SELECT strategy_key,COUNT(*) AS n,
            SUM(CASE WHEN net_pnl>0 THEN 1 ELSE 0 END) AS wins,
            SUM(net_pnl) AS pnl,
            SUM(CASE WHEN net_pnl>0 THEN net_pnl ELSE 0 END) AS gross_profit,
            SUM(CASE WHEN net_pnl<0 THEN -net_pnl ELSE 0 END) AS gross_loss
            FROM strategy_observations WHERE account_mode=? AND broker_verified=1
            GROUP BY strategy_key ORDER BY pnl DESC""", (account_mode,)).fetchall()
        strategies = []
        for r in rows:
            n = int(r["n"])
            gp, gl = float(r["gross_profit"] or 0), float(r["gross_loss"] or 0)
            win_rate = float(r["wins"] or 0) / n if n else 0
            profit_factor = gp / gl if gl > 0 else (None if gp == 0 else 999.0)
            eligible = n >= 30 and float(r["pnl"] or 0) > 0 and win_rate >= 0.50 and (profit_factor is None or profit_factor >= 1.20)
            strategies.append({"strategy_key": r["strategy_key"], "verified_trades": n,
                "win_rate": round(win_rate, 4), "net_pnl": round(float(r["pnl"] or 0), 8),
                "profit_factor": round(profit_factor, 4) if profit_factor is not None else None,
                "candidate_for_forward_validation": eligible,
                "approved_for_real": False})
        return {"account_mode": account_mode, "observations_total": int(total),
                "broker_verified_observations": int(verified),
                "unverified_observations": int(total - verified), "strategies": strategies,
                "promotion_policy": "No automatic Demo-to-Real promotion. Minimum 30 broker-verified closed trades, positive net PnL, win rate >=50%, profit factor >=1.20; then separate out-of-sample, cost and risk validation plus explicit approval.",
                "execution": "learning_only_no_broker_orders"}
    finally:
        db.close()


def journal_status() -> dict[str, Any]:
    persistent_claim = os.getenv("TSL_JOURNAL_PERSISTENT", "false").strip().lower() in {"1", "true", "yes", "on"}
    try:
        db = _connect()
        try:
            db.execute("SELECT 1").fetchone()
        finally:
            db.close()
        writable = True
    except (OSError, sqlite3.Error):
        writable = False
    warning = None
    if not writable:
        warning = "AI learning journal is not writable; verify its configured storage path and permissions."
    elif not persistent_claim:
        warning = "Journal writes work, but cloud history is not guaranteed across container replacement until a durable mounted volume is confirmed."
    return {"storage": "sqlite", "ready": writable, "persistent_storage_claimed": persistent_claim,
            "warning": warning}
