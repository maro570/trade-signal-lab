"""Persistent, explicit-approval workflow for Demo-derived configuration proposals."""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any


def _path() -> Path:
    raw = os.getenv("TSL_AI_LEARNING_DB_PATH", "").strip()
    if raw:
        return Path(raw)
    data = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return data / "ai_learning.sqlite3"


def _connect() -> sqlite3.Connection:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=10000")
    db.execute("""CREATE TABLE IF NOT EXISTS learning_proposals (
        proposal_id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','stale')),
        base_strategy_revision INTEGER NOT NULL,
        base_engine_revision INTEGER NOT NULL,
        strategy_config_json TEXT NOT NULL,
        engine_config_json TEXT NOT NULL,
        evidence_json TEXT NOT NULL,
        decision_at TEXT,
        decision_note TEXT
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_learning_proposals_created ON learning_proposals(created_at)")
    return db


def create_proposal(*, strategy_revision: int, engine_revision: int,
                    strategy_config: dict[str, Any], engine_config: dict[str, Any],
                    evidence: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(strategy_revision, int) or strategy_revision < 0:
        raise ValueError("invalid_strategy_revision")
    if not isinstance(engine_revision, int) or engine_revision < 0:
        raise ValueError("invalid_engine_revision")
    if not all(isinstance(x, dict) for x in (strategy_config, engine_config, evidence)):
        raise ValueError("proposal_payloads_must_be_objects")
    proposal_id = uuid.uuid4().hex
    now = datetime.now(timezone.utc).isoformat()
    encoded = [json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False)
               for x in (strategy_config, engine_config, evidence)]
    db = _connect()
    try:
        db.execute("INSERT INTO learning_proposals VALUES(?,?,?,?,?,?,?,?,NULL,NULL)",
                   (proposal_id, now, "pending", strategy_revision, engine_revision, *encoded))
    finally:
        db.close()
    return get_proposal(proposal_id)



def has_recent_proposal(strategy_revision: int, engine_revision: int,
                        cooldown_hours: int = 24) -> bool:
    """Avoid duplicate approval prompts for the same config revisions.

    Pending proposals always block another proposal. A decided proposal also
    starts a cooldown so rejecting an unchanged candidate does not trigger
    another notification every supervisor cycle.
    """
    if not isinstance(strategy_revision, int) or strategy_revision < 0:
        raise ValueError("invalid_strategy_revision")
    if not isinstance(engine_revision, int) or engine_revision < 0:
        raise ValueError("invalid_engine_revision")
    hours = max(1, min(int(cooldown_hours), 168))
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    db = _connect()
    try:
        row = db.execute(
            """SELECT 1 FROM learning_proposals
               WHERE base_strategy_revision=? AND base_engine_revision=?
                 AND (status='pending' OR created_at>=?)
               ORDER BY created_at DESC LIMIT 1""",
            (strategy_revision, engine_revision, cutoff),
        ).fetchone()
        return row is not None
    finally:
        db.close()

def get_proposal(proposal_id: str) -> dict[str, Any]:
    if not isinstance(proposal_id, str) or len(proposal_id) != 32:
        raise ValueError("invalid_proposal_id")
    db = _connect()
    try:
        row = db.execute("SELECT * FROM learning_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
        if row is None:
            raise KeyError("learning_proposal_not_found")
        item = dict(row)
    finally:
        db.close()
    for field in ("strategy_config_json", "engine_config_json", "evidence_json"):
        item[field.removesuffix("_json")] = json.loads(item.pop(field))
    return item


def decide(proposal_id: str, decision: str, note: str = "") -> dict[str, Any]:
    if decision not in {"approved", "rejected", "stale"}:
        raise ValueError("invalid_proposal_decision")
    if not isinstance(note, str) or len(note) > 240:
        raise ValueError("invalid_decision_note")
    db = _connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT status FROM learning_proposals WHERE proposal_id=?", (proposal_id,)).fetchone()
        if row is None:
            db.rollback()
            raise KeyError("learning_proposal_not_found")
        if row["status"] != "pending":
            db.rollback()
            raise ValueError("learning_proposal_already_decided")
        db.execute("UPDATE learning_proposals SET status=?,decision_at=?,decision_note=? WHERE proposal_id=? AND status='pending'",
                   (decision, datetime.now(timezone.utc).isoformat(), note, proposal_id))
        db.commit()
    finally:
        db.close()
    return get_proposal(proposal_id)


def list_proposals(limit: int = 20) -> list[dict[str, Any]]:
    cap = max(1, min(int(limit), 50))
    db = _connect()
    try:
        rows = db.execute("SELECT proposal_id,created_at,status,base_strategy_revision,base_engine_revision,decision_at,decision_note,evidence_json,strategy_config_json,engine_config_json FROM learning_proposals WHERE status='pending' ORDER BY created_at DESC LIMIT ?", (cap,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["evidence"] = json.loads(item.pop("evidence_json"))
            item["strategy_config"] = json.loads(item.pop("strategy_config_json"))
            item["engine_config"] = json.loads(item.pop("engine_config_json"))
            result.append(item)
        return result
    finally:
        db.close()
