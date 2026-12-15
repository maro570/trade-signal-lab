"""Lightweight durable workflow graph for analysis progress.

This is a deliberately small LangGraph-inspired state machine: it persists workflow
state in the existing AI journal database, emits AG-UI-shaped events, and never
executes broker actions. Existing analysis/approval code remains authoritative.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from timeframe_catalog import TIMEFRAMES

_ALLOWED_TIMEFRAMES = set(TIMEFRAMES)
_ALLOWED_MODES = {"demo", "real"}
_STAGES = (
    "data_fetch",
    "candle_validation",
    "engine_inference",
    "strategy_evaluation",
    "signal_fusion",
    "risk_gate",
    "awaiting_approval",
    "completed",
)
_NEXT = {left: right for left, right in zip(_STAGES, _STAGES[1:])}
_TERMINAL = {"completed", "failed", "blocked"}


def _db_path() -> Path:
    configured = os.getenv("TSL_AI_LEARNING_DB_PATH", "").strip()
    if configured:
        return Path(configured)
    data_dir = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return data_dir / "ai_learning.sqlite3"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=5000")
    db.execute("""CREATE TABLE IF NOT EXISTS agent_workflow_runs (
        run_id TEXT PRIMARY KEY,
        account_mode TEXT NOT NULL CHECK(account_mode IN ('demo','real')),
        instrument TEXT NOT NULL,
        timeframe TEXT NOT NULL,
        status TEXT NOT NULL,
        current_stage TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 0
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS agent_workflow_events (
        event_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        event_type TEXT NOT NULL,
        stage TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY(run_id) REFERENCES agent_workflow_runs(run_id)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_agent_workflow_events_run ON agent_workflow_events(run_id, created_at)")
    return db


def _event(row: dict[str, Any], event_type: str) -> dict[str, Any]:
    # AG-UI-shaped, privacy-minimized event. No credentials or account IDs.
    return {
        "type": event_type,
        "runId": row["run_id"],
        "accountMode": row["account_mode"],
        "stage": row["current_stage"],
        "status": row["status"],
        "revision": row["revision"],
        "createdAt": row["updated_at"],
    }


def start_run(*, account_mode: str, instrument: str, timeframe: str) -> dict[str, Any]:
    mode = str(account_mode).strip().lower()
    symbol = str(instrument).strip().upper()
    frame = str(timeframe).strip().lower()
    if mode not in _ALLOWED_MODES:
        raise ValueError("invalid_account_mode")
    if not re.fullmatch(r"[A-Z0-9._-]{3,20}", symbol):
        raise ValueError("invalid_instrument")
    if frame not in _ALLOWED_TIMEFRAMES:
        raise ValueError("unsupported_timeframe")
    run_id = uuid.uuid4().hex
    now = _now()
    db = _connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "INSERT INTO agent_workflow_runs VALUES(?,?,?,?,?,?,?,?,0)",
            (run_id, mode, symbol, frame, "running", _STAGES[0], now, now),
        )
        db.execute(
            "INSERT INTO agent_workflow_events VALUES(?,?,?,?,?,?)",
            (uuid.uuid4().hex, run_id, "RUN_STARTED", _STAGES[0], "running", now),
        )
        db.commit()
        row = dict(db.execute("SELECT * FROM agent_workflow_runs WHERE run_id=?", (run_id,)).fetchone())
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return {"run": row, "event": _event(row, "RUN_STARTED"),
            "graph": list(_STAGES), "broker_execution": False}


def advance_run(run_id: str, *, outcome: str = "completed") -> dict[str, Any]:
    if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise ValueError("invalid_run_id")
    if outcome not in {"completed", "failed", "blocked"}:
        raise ValueError("invalid_workflow_outcome")
    db = _connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        found = db.execute("SELECT * FROM agent_workflow_runs WHERE run_id=?", (run_id,)).fetchone()
        if found is None:
            db.rollback()
            raise KeyError("workflow_run_not_found")
        row = dict(found)
        if row["status"] in _TERMINAL:
            db.rollback()
            raise ValueError("workflow_run_already_terminal")
        current = row["current_stage"]
        if current == "awaiting_approval" and outcome == "completed":
            db.rollback()
            raise ValueError("explicit_approval_required")
        if outcome == "completed":
            next_stage = _NEXT.get(current)
            if next_stage is None:
                db.rollback()
                raise ValueError("workflow_graph_terminal")
            next_status = "awaiting_approval" if next_stage == "awaiting_approval" else (
                "completed" if next_stage == "completed" else "running")
            # Real-account runs are research-only and can never advance past approval.
            if row["account_mode"] == "real" and current == "awaiting_approval":
                db.rollback()
                raise ValueError("real_account_execution_disabled")
        else:
            next_stage = current
            next_status = outcome
        now = _now()
        revision = int(row["revision"]) + 1
        changed = db.execute(
            "UPDATE agent_workflow_runs SET current_stage=?,status=?,updated_at=?,revision=? WHERE run_id=? AND revision=?",
            (next_stage, next_status, now, revision, run_id, row["revision"]),
        )
        if changed.rowcount != 1:
            db.rollback()
            raise RuntimeError("workflow_revision_conflict")
        event_type = "RUN_FINISHED" if next_status == "completed" else (
            "RUN_ERROR" if next_status == "failed" else "RUN_BLOCKED" if next_status == "blocked" else "STEP_FINISHED")
        db.execute(
            "INSERT INTO agent_workflow_events VALUES(?,?,?,?,?,?)",
            (uuid.uuid4().hex, run_id, event_type, next_stage, next_status, now),
        )
        db.commit()
        updated = dict(db.execute("SELECT * FROM agent_workflow_runs WHERE run_id=?", (run_id,)).fetchone())
    except Exception:
        if db.in_transaction:
            db.rollback()
        raise
    finally:
        db.close()
    return {"run": updated, "event": _event(updated, event_type),
            "broker_execution": False, "approval_required": updated["status"] == "awaiting_approval"}


def get_run(run_id: str) -> dict[str, Any] | None:
    if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise ValueError("invalid_run_id")
    db = _connect()
    try:
        row = db.execute("SELECT * FROM agent_workflow_runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        events = db.execute(
            "SELECT event_type,stage,status,created_at FROM agent_workflow_events WHERE run_id=? ORDER BY created_at",
            (run_id,),
        ).fetchall()
        return {"run": dict(row), "events": [dict(item) for item in events],
                "broker_execution": False, "real_trading_enabled": False}
    finally:
        db.close()


def list_recent_runs(limit: int = 10) -> dict[str, Any]:
    cap = max(1, min(int(limit), 25))
    db = _connect()
    try:
        rows = db.execute(
            "SELECT run_id,account_mode,instrument,timeframe,status,current_stage,created_at,updated_at,revision "
            "FROM agent_workflow_runs ORDER BY updated_at DESC LIMIT ?", (cap,),
        ).fetchall()
        return {"runs": [dict(row) for row in rows], "count": len(rows),
                "persistence": "sqlite_existing_ai_learning_store",
                "read_only": True, "broker_execution": False}
    finally:
        db.close()


def decide_approval(run_id: str, decision: str) -> dict[str, Any]:
    """Record an explicit Demo workflow approval; this never authorizes an order."""
    if decision not in {"approved", "rejected"}:
        raise ValueError("invalid_approval_decision")
    if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise ValueError("invalid_run_id")
    db = _connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        found = db.execute("SELECT * FROM agent_workflow_runs WHERE run_id=?", (run_id,)).fetchone()
        if found is None:
            db.rollback()
            raise KeyError("workflow_run_not_found")
        row = dict(found)
        if row["account_mode"] != "demo":
            db.rollback()
            raise ValueError("real_account_execution_disabled")
        if row["status"] != "awaiting_approval" or row["current_stage"] != "awaiting_approval":
            db.rollback()
            raise ValueError("workflow_not_awaiting_approval")
        status = "completed" if decision == "approved" else "blocked"
        now = _now()
        revision = int(row["revision"]) + 1
        changed = db.execute(
            "UPDATE agent_workflow_runs SET status=?,updated_at=?,revision=? WHERE run_id=? AND revision=?",
            (status, now, revision, run_id, row["revision"]),
        )
        if changed.rowcount != 1:
            db.rollback()
            raise RuntimeError("workflow_revision_conflict")
        event_type = "APPROVAL_GRANTED" if decision == "approved" else "APPROVAL_REJECTED"
        db.execute(
            "INSERT INTO agent_workflow_events VALUES(?,?,?,?,?,?)",
            (uuid.uuid4().hex, run_id, event_type, "awaiting_approval", status, now),
        )
        db.commit()
        updated = dict(db.execute("SELECT * FROM agent_workflow_runs WHERE run_id=?", (run_id,)).fetchone())
    except Exception:
        if db.in_transaction:
            db.rollback()
        raise
    finally:
        db.close()
    return {"run": updated, "event": _event(updated, event_type),
            "broker_execution": False, "approval_decision": decision}
