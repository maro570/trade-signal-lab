"""One journal for every decision the system makes.

The rule this file exists to keep: a decision is stored with the cost that was measured for
it at the moment it was made. A cost that could not be measured is stored as NULL with the
reason beside it, never as zero, because a zero cost is the one number that makes every
strategy look profitable.

Three tables, and each answers one question:

    cycles     did the system run, when, and on what data
    decisions  what it decided, what it would have risked, and what that cost
    engine_runs what each engine actually did on that cycle, including the ones that could not run

The journal is append-only in normal use. Nothing here deletes a decision: a wrong decision
that was recorded is evidence, and a wrong decision that was deleted is a claim.
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS cycles (
    cycle_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    data_source TEXT NOT NULL,
    pairs INTEGER NOT NULL DEFAULT 0,
    decisions INTEGER NOT NULL DEFAULT 0,
    note TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    decision_id TEXT PRIMARY KEY,
    cycle_id TEXT,
    at TEXT NOT NULL,
    instrument TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    direction TEXT NOT NULL,
    entry REAL,
    atr_pct REAL,
    stop_pct REAL,
    cost_pct REAL,
    cost_basis TEXT NOT NULL,
    cost_source TEXT NOT NULL,
    cost_per_r REAL,
    risk_allowed INTEGER NOT NULL,
    risk_blocked TEXT NOT NULL,
    risk_detail TEXT,
    size_units REAL,
    notional REAL,
    votes TEXT,
    engines TEXT,
    data_source TEXT NOT NULL,
    note TEXT
);
CREATE TABLE IF NOT EXISTS engine_runs (
    run_id TEXT PRIMARY KEY,
    cycle_id TEXT,
    at TEXT NOT NULL,
    engine_id TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT,
    latency_seconds REAL,
    return_pct REAL,
    peak_rss_mb INTEGER
);
CREATE TABLE IF NOT EXISTS costs (
    at TEXT NOT NULL,
    instrument TEXT NOT NULL,
    timeframe TEXT,
    spread_pct REAL NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (at, instrument)
);
CREATE INDEX IF NOT EXISTS idx_decisions_at ON decisions(at);
CREATE INDEX IF NOT EXISTS idx_engine_runs_at ON engine_runs(at);
"""


def _data_dir() -> Path:
    return Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent.parent / "data")))


def path() -> Path:
    override = os.getenv("TSL_SYSTEM_JOURNAL_PATH", "").strip()
    return Path(override) if override else _data_dir() / "system_journal.sqlite3"


def connect(target: Path | None = None) -> sqlite3.Connection:
    target = target or path()
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=10000")
    db.executescript(SCHEMA)
    return db


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def start_cycle(data_source: str, *, note: str = "", target: Path | None = None) -> str:
    cycle_id = "cyc_" + uuid.uuid4().hex[:16]
    db = connect(target)
    try:
        db.execute("INSERT INTO cycles (cycle_id, started_at, data_source, note) VALUES (?,?,?,?)",
                   (cycle_id, _now(), data_source, note))
    finally:
        db.close()
    return cycle_id


def finish_cycle(cycle_id: str, *, pairs: int, decisions: int, note: str = "",
                 target: Path | None = None) -> None:
    db = connect(target)
    try:
        db.execute("UPDATE cycles SET finished_at=?, pairs=?, decisions=?, note=? WHERE cycle_id=?",
                   (_now(), pairs, decisions, note, cycle_id))
    finally:
        db.close()


def record_decision(*, cycle_id: str | None, instrument: str, timeframe: str, direction: str,
                    entry: float | None, atr_pct: float | None, stop_pct: float | None,
                    cost: dict[str, Any], risk: dict[str, Any], sizing: dict[str, Any],
                    votes: dict[str, Any] | None, engines: dict[str, Any] | None,
                    data_source: str, note: str = "",
                    target: Path | None = None) -> dict[str, Any]:
    """Store one decision with its measured cost and the risk verdict that applied to it."""
    decision_id = "dec_" + uuid.uuid4().hex[:16]
    row = {
        "decision_id": decision_id,
        "cycle_id": cycle_id,
        "at": _now(),
        "instrument": instrument,
        "timeframe": timeframe,
        "direction": direction,
        "entry": entry,
        "atr_pct": atr_pct,
        "stop_pct": stop_pct,
        "cost_pct": cost.get("cost_pct"),
        "cost_basis": str(cost.get("basis", "unobserved")),
        "cost_source": str(cost.get("source", "none")),
        "cost_per_r": risk.get("cost_per_r"),
        "risk_allowed": 1 if risk.get("allowed") else 0,
        "risk_blocked": ",".join(risk.get("blocked") or []),
        "risk_detail": json.dumps(risk.get("gates", {}), separators=(",", ":"), default=str),
        "size_units": sizing.get("units"),
        "notional": sizing.get("notional"),
        "votes": json.dumps(votes or {}, separators=(",", ":"), default=str),
        "engines": json.dumps(engines or {}, separators=(",", ":"), default=str),
        "data_source": data_source,
        "note": note,
    }
    db = connect(target)
    try:
        db.execute(
            "INSERT INTO decisions (decision_id, cycle_id, at, instrument, timeframe, direction,"
            " entry, atr_pct, stop_pct, cost_pct, cost_basis, cost_source, cost_per_r,"
            " risk_allowed, risk_blocked, risk_detail, size_units, notional, votes, engines,"
            " data_source, note) VALUES (:decision_id,:cycle_id,:at,:instrument,:timeframe,"
            ":direction,:entry,:atr_pct,:stop_pct,:cost_pct,:cost_basis,:cost_source,"
            ":cost_per_r,:risk_allowed,:risk_blocked,:risk_detail,:size_units,:notional,"
            ":votes,:engines,:data_source,:note)", row)
    finally:
        db.close()
    return row


def record_engine_runs(cycle_id: str | None, panel: dict[str, Any],
                       target: Path | None = None) -> int:
    rows = []
    at = _now()
    for result in panel.get("results", []):
        rows.append((
            "run_" + uuid.uuid4().hex[:16], cycle_id, at, result.get("engine_id", ""),
            str(result.get("status", "unknown")),
            str(result.get("detail") or "; ".join(result.get("missing") or []))[:800],
            result.get("latency_seconds"), result.get("return_pct"), result.get("peak_rss_mb"),
        ))
    if not rows:
        return 0
    db = connect(target)
    try:
        db.executemany(
            "INSERT INTO engine_runs (run_id, cycle_id, at, engine_id, status, detail,"
            " latency_seconds, return_pct, peak_rss_mb) VALUES (?,?,?,?,?,?,?,?,?)", rows)
    finally:
        db.close()
    return len(rows)


def record_cost(instrument: str, timeframe: str | None, spread_pct: float, source: str,
                *, target: Path | None = None) -> None:
    db = connect(target)
    try:
        db.execute("INSERT OR REPLACE INTO costs (at, instrument, timeframe, spread_pct, source)"
                   " VALUES (?,?,?,?,?)", (_now(), instrument, timeframe, float(spread_pct), source))
    finally:
        db.close()


def latest_cost(instrument: str, timeframe: str | None = None,
                target: Path | None = None) -> dict[str, Any] | None:
    db = connect(target)
    try:
        row = db.execute("SELECT at, spread_pct, source FROM costs WHERE instrument=?"
                         " ORDER BY at DESC LIMIT 1", (instrument,)).fetchone()
    finally:
        db.close()
    return dict(row) if row else None


def last_cycle(target: Path | None = None) -> dict[str, Any] | None:
    db = connect(target)
    try:
        row = db.execute("SELECT * FROM cycles ORDER BY started_at DESC LIMIT 1").fetchone()
    finally:
        db.close()
    return dict(row) if row else None


def recent_decisions(limit: int = 10, target: Path | None = None) -> list[dict[str, Any]]:
    db = connect(target)
    try:
        rows = db.execute("SELECT * FROM decisions ORDER BY at DESC LIMIT ?", (int(limit),)).fetchall()
    finally:
        db.close()
    return [dict(row) for row in rows]


def summary(target: Path | None = None) -> dict[str, Any]:
    """The numbers the screen shows: how many decisions, what they cost, what was refused."""
    db = connect(target)
    try:
        totals = db.execute(
            "SELECT COUNT(*) AS decisions,"
            " SUM(CASE WHEN risk_allowed=1 THEN 1 ELSE 0 END) AS allowed,"
            " SUM(CASE WHEN risk_allowed=0 THEN 1 ELSE 0 END) AS blocked,"
            " SUM(CASE WHEN cost_pct IS NULL THEN 1 ELSE 0 END) AS unmeasured_cost,"
            " SUM(CASE WHEN data_source='synthetic' THEN 1 ELSE 0 END) AS synthetic,"
            " AVG(cost_pct) AS mean_cost_pct,"
            " AVG(cost_per_r) AS mean_cost_per_r,"
            " MIN(at) AS first_at, MAX(at) AS last_at FROM decisions").fetchone()
        cycles = db.execute("SELECT COUNT(*) AS n, MAX(started_at) AS last_started,"
                            " MAX(finished_at) AS last_finished FROM cycles").fetchone()
        engines = db.execute(
            "SELECT engine_id, status, MAX(at) AS at FROM engine_runs GROUP BY engine_id"
        ).fetchall()
    finally:
        db.close()
    return {
        "path": str(target or path()),
        "decisions": int(totals["decisions"] or 0),
        "allowed": int(totals["allowed"] or 0),
        "blocked": int(totals["blocked"] or 0),
        "unmeasured_cost": int(totals["unmeasured_cost"] or 0),
        "synthetic_decisions": int(totals["synthetic"] or 0),
        "mean_cost_pct": totals["mean_cost_pct"],
        "mean_cost_per_r": totals["mean_cost_per_r"],
        "first_at": totals["first_at"],
        "last_at": totals["last_at"],
        "cycles": int(cycles["n"] or 0),
        "last_cycle_started": cycles["last_started"],
        "last_cycle_finished": cycles["last_finished"],
        "engines_seen": [dict(row) for row in engines],
    }
