"""Versioned controls for the eight approved isolated forecasting engines.

Engine controls affect research inference only. They never authorize orders.
"""
from __future__ import annotations
import json, math, os, sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import contextvars
from contextlib import contextmanager

_ACCOUNT_MODE = contextvars.ContextVar("engine_config_account_mode", default="demo")

@contextmanager
def account_scope(mode: str):
    if mode not in {"demo", "real"}:
        raise ValueError("account_mode must be demo or real")
    token = _ACCOUNT_MODE.set(mode)
    try:
        yield
    finally:
        _ACCOUNT_MODE.reset(token)

from timeframe_catalog import TIMEFRAMES
from engine_capacity import CAPACITY_ENGINE_IDS

ENGINE_IDS = ("chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
              "toto_2_22m", "toto_2_4m", "tirex", "flowstate_r1")


def _path() -> Path:
    configured = os.getenv("TSL_ENGINE_CONFIG_DB_PATH", "").strip()
    if configured:
        path = Path(configured)
        if _ACCOUNT_MODE.get() == "real":
            path = path.with_name(path.stem + ".real" + path.suffix)
        return path
    base = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    suffix = ".real" if _ACCOUNT_MODE.get() == "real" else ""
    return base / ("engine_config" + suffix + ".sqlite3")


def _defaults() -> dict[str, Any]:
    return {"global": {"minimum_active_engines": len(CAPACITY_ENGINE_IDS),
                       "maximum_dispersion_pct": 2.0},
            "engines": {key: {"enabled": True, "weight": 1.0, "timeframes": list(TIMEFRAMES)}
                        for key in CAPACITY_ENGINE_IDS}}


def _connect():
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=10000")
    db.execute("""CREATE TABLE IF NOT EXISTS engine_config (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL,
        config_json TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS engine_config_history (
        revision INTEGER PRIMARY KEY, config_json TEXT NOT NULL, created_at TEXT NOT NULL, reason TEXT NOT NULL)""")
    return db


def _validate(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict) or set(payload) != {"global", "engines"}:
        raise ValueError("engine_config_requires_global_and_engines")
    g, engines = payload["global"], payload["engines"]
    if not isinstance(g, dict) or set(g) != {"minimum_active_engines", "maximum_dispersion_pct"}:
        raise ValueError("invalid_engine_global_config")
    minimum = g["minimum_active_engines"]
    dispersion = g["maximum_dispersion_pct"]
    from eight_engine_runtime import CAPACITY_ENGINE_IDS
    if isinstance(minimum, bool) or not isinstance(minimum, int) or minimum != len(CAPACITY_ENGINE_IDS):
        raise ValueError("minimum_active_engines_must_equal_capacity_set")
    if isinstance(dispersion, bool) or not isinstance(dispersion, (int, float)) or not math.isfinite(dispersion) or not 0.1 <= dispersion <= 20:
        raise ValueError("maximum_dispersion_pct_invalid")
    if not isinstance(engines, dict) or set(engines) != set(CAPACITY_ENGINE_IDS):
        raise ValueError("all_eight_known_engines_required")
    clean = {"global": {"minimum_active_engines": minimum, "maximum_dispersion_pct": float(dispersion)}, "engines": {}}
    for key in CAPACITY_ENGINE_IDS:
        row = engines[key]
        if not isinstance(row, dict) or set(row) != {"enabled", "weight", "timeframes"}:
            raise ValueError("invalid_engine_fields:" + key)
        weight = row["weight"]
        frames = row["timeframes"]
        if row["enabled"] is not True:
            raise ValueError("all_eight_engines_must_remain_enabled:" + key)
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight) or not 0 < weight <= 5:
            raise ValueError("invalid_engine_weight:" + key)
        if (not isinstance(frames, list) or not frames or any(not isinstance(x, str) for x in frames)
                or len(frames) != len(set(frames)) or any(x not in TIMEFRAMES for x in frames)):
            raise ValueError("invalid_engine_timeframes:" + key)
        clean["engines"][key] = {"enabled": row["enabled"], "weight": float(weight), "timeframes": list(frames)}
    return clean


def get_config() -> dict[str, Any]:
    db = _connect()
    try:
        row = db.execute("SELECT revision,config_json,updated_at FROM engine_config WHERE singleton=1").fetchone()
        if row is None:
            now = datetime.now(timezone.utc).isoformat()
            raw = json.dumps(_defaults(), sort_keys=True)
            db.execute("INSERT INTO engine_config VALUES(1,0,?,?)", (raw, now))
            db.execute("INSERT INTO engine_config_history VALUES(0,?,?,?)", (raw, now, "initial_defaults"))
            return {**_defaults(), "revision": 0, "updated_at": now,
                    "execution": "research_only", "live_eligible": False}
        raw = json.loads(row["config_json"])
        changed = False
        migrated_minimum = False
        retired_engines = False
        seeded_engines = False
        global_rules = raw.get("global")
        if isinstance(global_rules, dict) and global_rules.get("minimum_active_engines") != len(CAPACITY_ENGINE_IDS):
            # A row written when fewer engines existed can carry a lower gate. The
            # runtime and decision_fusion both require every engine to take part, and
            # save_config refuses anything but that count, so a legacy row can never be
            # saved again until it is migrated here.
            global_rules["minimum_active_engines"] = len(CAPACITY_ENGINE_IDS)
            changed = True
            migrated_minimum = True
        stored_engines = raw.get("engines")
        if isinstance(stored_engines, dict):
            # A stored row can still list an engine that is no longer approved
            # (sundial_base_128m was excluded). Drop it here so the row stays
            # readable and the next save passes the inventory check instead of
            # failing on a mismatch no caller can fix from the API.
            for retired in [key for key in stored_engines if key not in CAPACITY_ENGINE_IDS]:
                stored_engines.pop(retired, None)
                changed = True
                retired_engines = True
            # The mirror case: an engine approved after this row was written is
            # absent from it. Seed it with defaults here, because the validator
            # requires the full inventory, so without this the row can never be
            # saved again and the app cannot show or edit the new engine.
            for engine_id in CAPACITY_ENGINE_IDS:
                if engine_id not in stored_engines:
                    stored_engines[engine_id] = {
                        "enabled": True, "weight": 1.0,
                        "timeframes": list(TIMEFRAMES),
                    }
                    changed = True
                    seeded_engines = True
        for engine in raw.get("engines", {}).values():
            frames = engine.get("timeframes", [])
            for frame in TIMEFRAMES:
                if frame not in frames:
                    frames.append(frame)
                    changed = True
            # A stored config can still list a frame the catalog no longer supports;
            # keep it in sync instead of handing a stale frame to the validators.
            retained = [frame for frame in frames if frame in TIMEFRAMES]
            if len(retained) != len(frames):
                frames[:] = retained
                changed = True
        if changed:
            revision = int(row["revision"]) + 1
            now = datetime.now(timezone.utc).isoformat()
            encoded = json.dumps(raw, sort_keys=True, allow_nan=False)
            reasons = [name for name, happened in (
                ("minimum_active_engines_migrated_to_capacity_set", migrated_minimum),
                ("retired_engines_removed_from_config", retired_engines),
                ("approved_engine_seeded_into_config", seeded_engines),
            ) if happened] or ["timeframe_scope_sync_to_catalog"]
            db.execute("INSERT INTO engine_config_history VALUES(?,?,?,?)",
                       (revision, encoded, now, ",".join(reasons)))
            db.execute("UPDATE engine_config SET revision=?,config_json=?,updated_at=? WHERE singleton=1",
                       (revision, encoded, now))
            db.commit()
        else:
            revision, now = int(row["revision"]), row["updated_at"]
        return {**raw, "revision": revision, "updated_at": now,
                "execution": "research_only", "live_eligible": False}
    finally:
        db.close()


def save_config(payload: dict[str, Any], expected_revision: int, reason: str = "user_update") -> dict[str, Any]:
    clean = _validate(payload)
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
        raise ValueError("engine_expected_revision_invalid")
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 160:
        raise ValueError("engine_change_reason_invalid")
    db = _connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT revision FROM engine_config WHERE singleton=1").fetchone()
        current = int(row["revision"]) if row else 0
        if row is None:
            now = datetime.now(timezone.utc).isoformat()
            raw = json.dumps(_defaults(), sort_keys=True)
            db.execute("INSERT INTO engine_config VALUES(1,0,?,?)", (raw, now))
            db.execute("INSERT OR IGNORE INTO engine_config_history VALUES(0,?,?,?)", (raw, now, "initial_defaults"))
        if expected_revision != current:
            db.rollback()
            raise ValueError("engine_config_revision_conflict")
        revision = current + 1
        now = datetime.now(timezone.utc).isoformat()
        encoded = json.dumps(clean, sort_keys=True, allow_nan=False)
        db.execute("INSERT INTO engine_config_history VALUES(?,?,?,?)", (revision, encoded, now, reason.strip()))
        db.execute("INSERT INTO engine_config VALUES(1,?,?,?) ON CONFLICT(singleton) DO UPDATE SET revision=excluded.revision,config_json=excluded.config_json,updated_at=excluded.updated_at",
                   (revision, encoded, now))
        db.commit()
        return {**clean, "revision": revision, "updated_at": now,
                "execution": "research_only", "live_eligible": False}
    except Exception:
        if db.in_transaction: db.rollback()
        raise
    finally:
        db.close()


def history(limit: int = 30) -> list[dict[str, Any]]:
    if not 1 <= limit <= 100:
        raise ValueError("engine_history_limit_invalid")
    db = _connect()
    try:
        return [dict(row) for row in db.execute(
            "SELECT revision,created_at,reason FROM engine_config_history ORDER BY revision DESC LIMIT ?", (limit,))]
    finally:
        db.close()


def rollback(revision: int, expected_revision: int) -> dict[str, Any]:
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValueError("engine_rollback_revision_invalid")
    db = _connect()
    try:
        row = db.execute("SELECT config_json FROM engine_config_history WHERE revision=?", (revision,)).fetchone()
        if row is None: raise ValueError("engine_config_revision_not_found")
        payload = json.loads(row["config_json"])
    finally:
        db.close()
    return save_config(payload, expected_revision, "rollback_to_revision_" + str(revision))
