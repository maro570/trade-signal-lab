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
    peak_rss_mb INTEGER,
    instrument TEXT,
    timeframe TEXT
);
CREATE TABLE IF NOT EXISTS costs (
    at TEXT NOT NULL,
    instrument TEXT NOT NULL,
    timeframe TEXT,
    spread_pct REAL NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (at, instrument)
);
CREATE TABLE IF NOT EXISTS engine_forecasts (
    forecast_id TEXT PRIMARY KEY,
    decision_id TEXT,
    at TEXT NOT NULL,
    instrument TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    engine_id TEXT NOT NULL,
    last_close REAL NOT NULL,
    forecast_close REAL NOT NULL,
    predicted_return_pct REAL NOT NULL,
    realized_return_pct REAL,
    resolved_at TEXT,
    bar_timestamp INTEGER
);
CREATE TABLE IF NOT EXISTS meta_decisions (
    decision_id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    instrument TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    direction TEXT NOT NULL,
    expected_return_pct REAL,
    confidence REAL,
    basis TEXT,
    engines_used TEXT,
    largest_influence TEXT,
    payload TEXT
);
CREATE TABLE IF NOT EXISTS engine_skill (
    engine_id TEXT PRIMARY KEY,
    samples INTEGER NOT NULL DEFAULT 0,
    mae REAL,
    direction_samples INTEGER NOT NULL DEFAULT 0,
    direction_hits INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_at ON decisions(at);
CREATE INDEX IF NOT EXISTS idx_forecasts_open ON engine_forecasts(instrument, timeframe, resolved_at);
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
    _migrate(db)
    return db


# Columns added after a table shipped. `CREATE TABLE IF NOT EXISTS` never alters an existing
# table, and the journal on the host is the one that matters: without this, adding a column to
# the schema works on a fresh machine and breaks every write on the live one.
_ADDED_COLUMNS = {
    "engine_runs": (("instrument", "TEXT"), ("timeframe", "TEXT")),
    # 2026-12-21: a forecast has to remember which bar it was made on. Without it the only price
    # available at the next cycle is the close of that same bar, and every resolution records a
    # realized return of exactly zero - a table of zeros that looks like measurement.
    "engine_forecasts": (("bar_timestamp", "INTEGER"),),
}


def _migrate(db: sqlite3.Connection) -> None:
    for table, columns in _ADDED_COLUMNS.items():
        have = {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, kind in columns:
            if name not in have:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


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
                       target: Path | None = None, instrument: str | None = None,
                       timeframe: str | None = None) -> int:
    """One row per engine per decision.

    The instrument and frame belong on the row, not only on the cycle: a cycle records a daily
    decision and an hourly one, and an engine can run on one and be skipped on the other. Without
    the frame on the row the journal can only say "granite was skipped", never "granite was
    skipped on 1h because the frame had 352 bars".
    """
    rows = []
    at = _now()
    for result in panel.get("results", []):
        rows.append((
            "run_" + uuid.uuid4().hex[:16], cycle_id, at, result.get("engine_id", ""),
            str(result.get("status", "unknown")),
            str(result.get("detail") or "; ".join(result.get("missing") or []))[:800],
            result.get("latency_seconds"), result.get("return_pct"), result.get("peak_rss_mb"),
            instrument, timeframe,
        ))
    if not rows:
        return 0
    db = connect(target)
    try:
        db.executemany(
            "INSERT INTO engine_runs (run_id, cycle_id, at, engine_id, status, detail,"
            " latency_seconds, return_pct, peak_rss_mb, instrument, timeframe)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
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


def record_forecasts(decision_id: str | None, instrument: str, timeframe: str,
                     results: list[dict[str, Any]], bar_timestamp: Any = None,
                     target: Path | None = None) -> int:
    """One row per engine forecast, so the combined number can be taken apart later.

    `bar_timestamp` is the open time of the candle the forecast was made on, and it is what makes
    the forecast resolvable later: without it the next cycle can only offer the close of the same
    bar, and resolving against that records a realized return of exactly zero for every forecast.
    """
    rows = []
    at = _now()
    try:
        stamp = int(bar_timestamp) if bar_timestamp is not None else None
    except (TypeError, ValueError):
        stamp = None
    for result in results:
        if result.get("status") != "running":
            continue
        try:
            last_close = float(result.get("last_close"))
            forecast_close = float(result.get("forecast_close")[-1])
            predicted = float(result.get("return_pct"))
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        rows.append(("fc_" + uuid.uuid4().hex[:16], decision_id, at, instrument, timeframe,
                     str(result.get("engine_id")), last_close, forecast_close, predicted, stamp))
    if not rows:
        return 0
    db = connect(target)
    try:
        db.executemany(
            "INSERT INTO engine_forecasts (forecast_id, decision_id, at, instrument, timeframe,"
            " engine_id, last_close, forecast_close, predicted_return_pct, bar_timestamp)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    finally:
        db.close()
    return len(rows)


def resolve_forecasts(instrument: str, timeframe: str, realized_close: Any,
                      bar_timestamp: Any = None,
                      target: Path | None = None) -> dict[str, Any]:
    """Score every forecast whose bar has closed, against the close of a later bar.

    This is what turns "the engines said" into measured skill, and it is only true when the price
    used comes from a later bar than the one the forecast was made on. Resolving against whatever
    the current close happens to be, on every cycle, resolved forecasts against their own bar -
    the same number they were made from - and recorded a realized return of exactly zero for all
    of them. A table of zeros is worse than an empty table: it looks like a measurement.

    So a forecast is resolved only when the bar closing now is strictly later than the bar it was
    made on, and rows with no recorded bar are left open rather than guessed at.
    """
    close = None
    try:
        close = float(realized_close)
    except (TypeError, ValueError):
        return {"resolved": 0, "reason": "realized_close_unavailable"}
    try:
        stamp = int(bar_timestamp) if bar_timestamp is not None else None
    except (TypeError, ValueError):
        stamp = None
    if stamp is None:
        return {"resolved": 0, "reason": "bar_timestamp_required"}
    db = connect(target)
    try:
        rows = db.execute(
            "SELECT forecast_id, engine_id, last_close, predicted_return_pct, bar_timestamp"
            " FROM engine_forecasts WHERE instrument=? AND timeframe=? AND resolved_at IS NULL"
            " AND bar_timestamp IS NOT NULL AND bar_timestamp < ?",
            (instrument, timeframe, stamp)
        ).fetchall()
        if not rows:
            return {"resolved": 0, "reason": "no_forecast_on_a_closed_bar",
                    "bar_timestamp": stamp}
        at = _now()
        resolved = 0
        for row in rows:
            last_close = float(row["last_close"]) or 0.0
            if last_close <= 0:
                continue
            realized = (close / last_close - 1.0) * 100.0
            predicted = float(row["predicted_return_pct"])
            error = abs(predicted - realized)
            db.execute("UPDATE engine_forecasts SET realized_return_pct=?, resolved_at=?"
                       " WHERE forecast_id=?", (round(realized, 6), at, row["forecast_id"]))
            skill = db.execute("SELECT samples, mae, direction_samples, direction_hits"
                               " FROM engine_skill WHERE engine_id=?",
                               (row["engine_id"],)).fetchone()
            samples = int(skill["samples"] or 0) if skill else 0
            mae = skill["mae"] if skill else None
            new_mae = error if mae is None else (float(mae) * samples + error) / (samples + 1)
            dir_samples = int(skill["direction_samples"] or 0) if skill else 0
            dir_hits = int(skill["direction_hits"] or 0) if skill else 0
            hit = 1 if (predicted > 0) == (realized > 0) else 0
            db.execute(
                "INSERT INTO engine_skill (engine_id, samples, mae, direction_samples,"
                " direction_hits, updated_at) VALUES (?,?,?,?,?,?)"
                " ON CONFLICT(engine_id) DO UPDATE SET samples=excluded.samples, mae=excluded.mae,"
                " direction_samples=excluded.direction_samples,"
                " direction_hits=excluded.direction_hits, updated_at=excluded.updated_at",
                (row["engine_id"], samples + 1, round(new_mae, 8), dir_samples + 1,
                 dir_hits + hit, at))
            resolved += 1
    finally:
        db.close()
    return {"resolved": resolved, "realized_close": close}


def skill_map(target: Path | None = None) -> dict[str, dict[str, Any]]:
    """Each engine's measured skill, as the meta engine weights it."""
    db = connect(target)
    try:
        rows = db.execute("SELECT engine_id, samples, mae, direction_samples, direction_hits"
                          " FROM engine_skill").fetchall()
    finally:
        db.close()
    out = {}
    for row in rows:
        hits = int(row["direction_hits"] or 0)
        samples = int(row["direction_samples"] or 0)
        out[row["engine_id"]] = {
            "samples": int(row["samples"] or 0),
            "mae": row["mae"],
            "direction_accuracy": round(hits / samples, 4) if samples else None,
        }
    return out


def resolved_pairs(instrument: str, timeframe: str, *, limit: int = 2000,
                   target: Path | None = None) -> list[dict[str, Any]]:
    """Every forecast that has been scored, as one row per engine per forecast.

    `engine_skill` keeps running averages, which is all the weighting needs. The skill gate
    needs the individual observations instead: its test is on the paired difference between the
    engine's error and the error of a forecast that never moves, and an average cannot be
    un-averaged back into that.
    """
    db = connect(target)
    try:
        rows = db.execute(
            "SELECT engine_id, predicted_return_pct, realized_return_pct FROM engine_forecasts"
            " WHERE instrument=? AND timeframe=? AND resolved_at IS NOT NULL"
            " AND realized_return_pct IS NOT NULL ORDER BY at DESC LIMIT ?",
            (instrument, timeframe, int(limit))).fetchall()
    finally:
        db.close()
    return [{"engine_id": row["engine_id"],
             "predicted_return_pct": row["predicted_return_pct"],
             "realized_return_pct": row["realized_return_pct"]} for row in rows]


def record_meta(decision_id: str | None, instrument: str, timeframe: str,
                meta: dict[str, Any], target: Path | None = None) -> None:
    """The combined number beside the per-engine rows it was built from."""
    if not meta or not meta.get("available"):
        return
    db = connect(target)
    try:
        db.execute(
            "INSERT OR REPLACE INTO meta_decisions (decision_id, at, instrument, timeframe,"
            " direction, expected_return_pct, confidence, basis, engines_used, largest_influence,"
            " payload) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (decision_id or "", _now(), instrument, timeframe, meta.get("direction"),
             meta.get("expected_return_pct"), meta.get("confidence"), meta.get("basis"),
             json.dumps(meta.get("engines_used") or []), meta.get("largest_influence"),
             json.dumps(meta, separators=(",", ":"), default=str)))
    finally:
        db.close()


def last_meta(target: Path | None = None) -> dict[str, Any] | None:
    db = connect(target)
    try:
        row = db.execute("SELECT * FROM meta_decisions ORDER BY at DESC LIMIT 1").fetchone()
    finally:
        db.close()
    if not row:
        return None
    data = dict(row)
    try:
        data["engines_used"] = json.loads(data.get("engines_used") or "[]")
        payload = json.loads(data.pop("payload", None) or "{}")
        if isinstance(payload, dict) and payload.get("skill_gate"):
            data["skill_gate"] = payload["skill_gate"]
    except (TypeError, ValueError):
        pass
    return data


def latest_engine_runs(cycle_id: str | None = None, target: Path | None = None) -> list[dict[str, Any]]:
    """The newest engine run per engine, optionally for one cycle."""
    db = connect(target)
    try:
        if cycle_id:
            rows = db.execute("SELECT engine_id, status, detail, at, instrument, timeframe"
                              " FROM engine_runs WHERE cycle_id=? ORDER BY at DESC",
                              (cycle_id,)).fetchall()
        else:
            rows = db.execute("SELECT engine_id, status, detail, at FROM engine_runs"
                              " ORDER BY at DESC LIMIT 20").fetchall()
    finally:
        db.close()
    return [dict(row) for row in rows]
