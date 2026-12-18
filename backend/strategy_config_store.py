"""Versioned, fail-closed strategy configuration store.

Settings are research controls only. They cannot enable broker execution.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import contextvars
from contextlib import contextmanager

_ACCOUNT_MODE = contextvars.ContextVar("strategy_config_account_mode", default="demo")

@contextmanager
def account_scope(mode: str):
    if mode not in {"demo", "real"}:
        raise ValueError("account_mode must be demo or real")
    token = _ACCOUNT_MODE.set(mode)
    try:
        yield
    finally:
        _ACCOUNT_MODE.reset(token)

from timeframe_catalog import TIMEFRAMES as SUPPORTED_TIMEFRAMES

STRATEGY_IDS = (
    "ema_directional_efficiency_trend",
    "donchian_atr_breakout",
    "bollinger_rsi_mean_reversion",
    "macd_roc_momentum",
    "volatility_expansion",
    "liquidity_sweep_reversal",
)

# The live strategy set (owner's decision, 2026-12-18). Two strategies that are opposite
# hypotheses rather than four spellings of momentum, so a good week cannot come from one of
# them happening to fit. The rest stay defined and computed, disabled behind this switch
# instead of deleted, so they can come back if the two disappoint.
#
# ema_directional_efficiency_trend is the benchmark: it is the only strategy with attributed
# candidates in the shadow ledger, so its evidence keeps being recorded while it is not a live
# rule. It is not in the live set and it is not deleted either.
STRATEGY_SET_ENV = "LIVE_AUTO_STRATEGY_SET"
LIVE_STRATEGY_IDS = ("donchian_atr_breakout", "bollinger_rsi_mean_reversion")
BENCHMARK_STRATEGY_IDS = ("ema_directional_efficiency_trend",)
DISABLED_STRATEGY_IDS = ("macd_roc_momentum", "volatility_expansion", "liquidity_sweep_reversal")


def active_strategy_ids(raw: str | None = None) -> tuple[str, ...]:
    """The strategies allowed to produce a live signal.

    LIVE_AUTO_STRATEGY_SET=legacy restores all six, which is the way back if the two
    survivors disappoint. A malformed value raises rather than falling back: a typo that
    silently re-enabled four strategies would change what the book trades without saying so.
    """
    value = os.getenv(STRATEGY_SET_ENV) if raw is None else raw
    if value is None or not str(value).strip():
        return LIVE_STRATEGY_IDS
    text = str(value).strip().lower()
    if text == "legacy":
        return STRATEGY_IDS
    chosen: list[str] = []
    for item in text.replace(";", ",").split(","):
        key = item.strip()
        if not key:
            continue
        if key not in STRATEGY_IDS:
            raise ValueError("strategy_set_unknown:" + key)
        if key not in chosen:
            chosen.append(key)
    if not chosen:
        raise ValueError("strategy_set_empty")
    return tuple(chosen)
TIMEFRAMES = SUPPORTED_TIMEFRAMES
MARKETS = ("forex", "metals", "indices", "energies", "crypto")
REGIMES = ("trend", "range", "transition", "high_volatility")


def _path() -> Path:
    configured = os.getenv("TSL_STRATEGY_CONFIG_DB_PATH", "").strip()
    if configured:
        path = Path(configured)
        if _ACCOUNT_MODE.get() == "real":
            path = path.with_name(path.stem + ".real" + path.suffix)
        return path
    base = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    suffix = ".real" if _ACCOUNT_MODE.get() == "real" else ""
    return base / ("strategy_config" + suffix + ".sqlite3")


def _defaults() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "revision": 0,
        "global": {"minimum_agreement": 0.67, "minimum_weighted_score": 3.0},
        "strategies": {
            key: {"enabled": True, "weight": 1.0, "markets": list(MARKETS),
                  "regimes": ["trend", "range"],
                  "timeframes": list(TIMEFRAMES), "minimum_strength": 1}
            for key in STRATEGY_IDS
        },
        "execution": "research_only",
        "live_eligible": False,
    }


def _connect() -> sqlite3.Connection:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=10000")
    db.execute("""CREATE TABLE IF NOT EXISTS strategy_config (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        revision INTEGER NOT NULL,
        config_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS strategy_config_history (
        revision INTEGER PRIMARY KEY,
        config_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        reason TEXT NOT NULL
    )""")
    return db


def _validate(config: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(config, dict) or set(config) != {"global", "strategies"}:
        raise ValueError("config_must_contain_global_and_strategies_only")
    defaults = _defaults()
    global_cfg = config["global"]
    strategies = config["strategies"]
    if not isinstance(global_cfg, dict) or set(global_cfg) != set(defaults["global"]):
        raise ValueError("invalid_global_strategy_config")
    for key, low, high in (("minimum_agreement", 0.5, 1.0), ("minimum_weighted_score", 1.0, 20.0)):
        value = global_cfg.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError("invalid_" + key)
    if not isinstance(strategies, dict) or set(strategies) != set(STRATEGY_IDS):
        raise ValueError("all_six_known_strategies_required")
    clean = {"global": {k: float(v) for k, v in global_cfg.items()}, "strategies": {}}
    for key in STRATEGY_IDS:
        item = strategies[key]
        expected = {"enabled", "weight", "markets", "regimes", "timeframes", "minimum_strength"}
        if not isinstance(item, dict) or set(item) != expected:
            raise ValueError("invalid_strategy_fields:" + key)
        if not isinstance(item["enabled"], bool):
            raise ValueError("invalid_enabled:" + key)
        weight = item["weight"]
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight) or not 0 <= weight <= 5:
            raise ValueError("invalid_weight:" + key)
        strength = item["minimum_strength"]
        if isinstance(strength, bool) or not isinstance(strength, int) or not 0 <= strength <= 5:
            raise ValueError("invalid_minimum_strength:" + key)
        for field, allowed in (("markets", MARKETS), ("regimes", REGIMES), ("timeframes", TIMEFRAMES)):
            values = item[field]
            if (not isinstance(values, list) or not values
                    or any(not isinstance(v, str) for v in values)
                    or len(values) != len(set(values))
                    or any(v not in allowed for v in values)):
                raise ValueError("invalid_" + field + ":" + key)
        clean["strategies"][key] = {
            "enabled": item["enabled"], "weight": float(weight),
            "markets": list(item["markets"]), "regimes": list(item["regimes"]),
            "timeframes": list(item["timeframes"]), "minimum_strength": strength,
        }
    return clean


def get_config() -> dict[str, Any]:
    db = _connect()
    try:
        row = db.execute("SELECT revision,config_json,updated_at FROM strategy_config WHERE singleton=1").fetchone()
        if row is None:
            config = _defaults()
            now = datetime.now(timezone.utc).isoformat()
            db.execute("INSERT INTO strategy_config VALUES(1,?,?,?)",
                       (0, json.dumps({"global": config["global"], "strategies": config["strategies"]}, sort_keys=True), now))
            db.execute("INSERT INTO strategy_config_history VALUES(?,?,?,?)",
                       (0, json.dumps({"global": config["global"], "strategies": config["strategies"]}, sort_keys=True), now, "initial_defaults"))
            return {**config, "updated_at": now}
        raw = json.loads(row["config_json"])
        changed = False
        for strategy in raw.get("strategies", {}).values():
            frames = strategy.get("timeframes", [])
            for frame in TIMEFRAMES:
                if frame not in frames:
                    frames.append(frame)
                    changed = True
            retained = [frame for frame in frames if frame in TIMEFRAMES]
            if len(retained) != len(frames):
                frames[:] = retained
                changed = True
        if changed:
            revision = int(row["revision"]) + 1
            now = datetime.now(timezone.utc).isoformat()
            encoded = json.dumps({"global": raw["global"], "strategies": raw["strategies"]},
                                 ensure_ascii=False, sort_keys=True, allow_nan=False)
            db.execute("INSERT INTO strategy_config_history VALUES(?,?,?,?)",
                       (revision, encoded, now, "timeframe_scope_sync_to_catalog"))
            db.execute("UPDATE strategy_config SET revision=?,config_json=?,updated_at=? WHERE singleton=1",
                       (revision, encoded, now))
            db.commit()
        else:
            revision, now = int(row["revision"]), row["updated_at"]
        return {**raw, "schema_version": 1, "revision": revision,
                "updated_at": now, "execution": "research_only", "live_eligible": False}
    finally:
        db.close()


def save_config(payload: dict[str, Any], expected_revision: int, reason: str = "user_update") -> dict[str, Any]:
    clean = _validate(payload)
    if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 0:
        raise ValueError("expected_revision_invalid")
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 160:
        raise ValueError("change_reason_invalid")
    db = _connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT revision FROM strategy_config WHERE singleton=1").fetchone()
        current = int(row["revision"]) if row else 0
        if row is None:
            initial = _defaults()
            initial_json = json.dumps({"global": initial["global"], "strategies": initial["strategies"]}, sort_keys=True)
            now = datetime.now(timezone.utc).isoformat()
            db.execute("INSERT INTO strategy_config VALUES(1,0,?,?)", (initial_json, now))
            db.execute("INSERT OR IGNORE INTO strategy_config_history VALUES(0,?,?,?)", (initial_json, now, "initial_defaults"))
        if expected_revision != current:
            db.rollback()
            raise ValueError("strategy_config_revision_conflict")
        revision = current + 1
        now = datetime.now(timezone.utc).isoformat()
        encoded = json.dumps(clean, ensure_ascii=False, sort_keys=True, allow_nan=False)
        db.execute("INSERT INTO strategy_config_history VALUES(?,?,?,?)",
                   (revision, encoded, now, reason.strip()))
        db.execute("INSERT INTO strategy_config(singleton,revision,config_json,updated_at) VALUES(1,?,?,?) "
                   "ON CONFLICT(singleton) DO UPDATE SET revision=excluded.revision,config_json=excluded.config_json,updated_at=excluded.updated_at",
                   (revision, encoded, now))
        db.commit()
        return {**clean, "schema_version": 1, "revision": revision, "updated_at": now,
                "execution": "research_only", "live_eligible": False}
    except Exception:
        if db.in_transaction:
            db.rollback()
        raise
    finally:
        db.close()


def history(limit: int = 30) -> list[dict[str, Any]]:
    if not 1 <= limit <= 100:
        raise ValueError("history_limit_invalid")
    db = _connect()
    try:
        rows = db.execute("SELECT revision,created_at,reason FROM strategy_config_history ORDER BY revision DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]
    finally:
        db.close()


def rollback(revision: int, *, expected_revision: int) -> dict[str, Any]:
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValueError("rollback_revision_invalid")
    db = _connect()
    try:
        row = db.execute("SELECT config_json FROM strategy_config_history WHERE revision=?", (revision,)).fetchone()
        if row is None:
            raise ValueError("strategy_config_revision_not_found")
        payload = json.loads(row["config_json"])
    finally:
        db.close()
    return save_config(payload, expected_revision=expected_revision, reason="rollback_to_revision_" + str(revision))
