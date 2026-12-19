"""Persistent forward-only forecast outcome journal and accuracy monitor.

SQLite is used locally by default. This module never reads market data, creates
signals, places orders, or promotes models. Callers must provide the observed
actual close when it becomes available.
"""
from __future__ import annotations

import os
import math
import sqlite3
import time
from pathlib import Path
from typing import Any
from timeframe_catalog import TIMEFRAME_SECONDS, TIMEFRAMES
from engine_config_store import ENGINE_IDS as APPROVED_ENGINE_IDS

# Built from the catalog so a query can never ask for a frame that no longer exists.
_TIMEFRAME_SQL_IN = ",".join("'%s'" % frame for frame in TIMEFRAMES)

DEFAULT_DB = Path(__file__).parent / "data" / "forecast_monitor.sqlite3"


def _db_path() -> Path:
    raw = os.getenv("TSL_RESEARCH_DB", "").strip()
    if raw:
        return Path(raw).expanduser()
    data_dir = os.getenv("TSL_DATA_DIR", "").strip()
    return Path(data_dir).expanduser() / "forecast_monitor.sqlite3" if data_dir else DEFAULT_DB


def research_snapshot(limit: int = 10000, max_age_days: int = 365) -> dict[str, Any]:
    """Export a bounded, read-only, identifier-free snapshot for the isolated research worker."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10000:
        raise ValueError("research_snapshot_limit_must_be_between_1_and_10000")
    if isinstance(max_age_days, bool) or not isinstance(max_age_days, int) or not 1 <= max_age_days <= 3650:
        raise ValueError("research_snapshot_max_age_days_must_be_between_1_and_3650")
    cutoff = int(time.time()) - max_age_days * 86400
    window_start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(cutoff))
    path = _db_path()
    if not path.is_file():
        return {
            "schema_version": 1, "source": "forecast_monitor_read_only",
            "status": "not_provided", "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "row_count": 0, "limit": limit, "max_age_days": max_age_days, "window_start_utc": window_start, "truncated": False, "rows": [],
        }
    uri = path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        tables = {row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "forecast_observations" not in tables:
            return {
                "schema_version": 1, "source": "forecast_monitor_read_only",
                "status": "not_provided", "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "row_count": 0, "limit": limit, "max_age_days": max_age_days, "window_start_utc": window_start, "truncated": False, "rows": [],
            }
        columns = {row["name"] for row in conn.execute(
            "PRAGMA table_info(forecast_observations)")}
        required = {
            "symbol", "timeframe", "model", "horizon_candles", "origin_close",
            "forecast_close", "actual_close", "created_at", "resolved_at",
            "account_mode", "ensemble_complete",
        }
        if not required.issubset(columns):
            raise RuntimeError("forecast_journal_schema_not_ready")
        regime_expr = "market_regime" if "market_regime" in columns else "'unknown' AS market_regime"
        target_expr = "target_timestamp" if "target_timestamp" in columns else "NULL AS target_timestamp"
        query = f"""SELECT symbol,timeframe,model,horizon_candles,origin_close,
                           forecast_close,actual_close,created_at,resolved_at,
                           account_mode,ensemble_complete,{target_expr},{regime_expr}
                    FROM forecast_observations
                    WHERE actual_close IS NOT NULL AND ensemble_complete=1
                      AND account_mode IN ('demo','real')
                      AND timeframe IN (""" + _TIMEFRAME_SQL_IN + """)
                      AND COALESCE(resolved_at,created_at) >= ?
                    ORDER BY COALESCE(target_timestamp,resolved_at,created_at) DESC
                    LIMIT ?"""
        rows = [dict(row) for row in conn.execute(query, (cutoff, limit + 1))]
        truncated = len(rows) > limit
        rows = rows[:limit]
        rows.reverse()
        return {
            "schema_version": 1,
            "source": "forecast_monitor_read_only",
            "status": "available" if rows else "no_verified_rows",
            "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "row_count": len(rows),
            "limit": limit,
            "max_age_days": max_age_days,
            "window_start_utc": window_start,
            "truncated": truncated,
            "rows": rows,
        }
    finally:
        conn.close()


def _migrate_legacy_database_if_needed(target: Path) -> None:
    """Copy the old backend-local journal into the configured durable data directory once."""
    if os.getenv("TSL_RESEARCH_DB", "").strip() or target.exists():
        return
    legacy = DEFAULT_DB
    try:
        if legacy.resolve() == target.resolve() or not legacy.is_file():
            return
    except OSError:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.with_name(target.name + ".migration.lock")
    with lock_path.open("a+b") as lock_file:
        try:
            import fcntl
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        except ImportError:
            pass
        if target.exists():
            return
        temporary = target.with_name(f".{target.name}.{os.getpid()}.migration")
        source = destination = None
        try:
            source = sqlite3.connect(f"file:{legacy.resolve().as_posix()}?mode=ro", uri=True, timeout=10)
            destination = sqlite3.connect(str(temporary), timeout=10)
            source.backup(destination)
            destination.close()
            destination = None
            os.replace(temporary, target)
        except (OSError, sqlite3.Error):
            raise RuntimeError("legacy_forecast_database_migration_failed") from None
        finally:
            if destination is not None:
                destination.close()
            if source is not None:
                source.close()
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _connect() -> sqlite3.Connection:
    path = _db_path()
    _migrate_legacy_database_if_needed(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def initialize_store() -> None:
    with _connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS forecast_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at INTEGER NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            model TEXT NOT NULL,
            horizon_candles INTEGER NOT NULL CHECK(horizon_candles BETWEEN 1 AND 12),
            origin_close REAL NOT NULL CHECK(origin_close > 0),
            forecast_close REAL NOT NULL CHECK(forecast_close > 0),
            target_timestamp INTEGER,
            actual_close REAL CHECK(actual_close IS NULL OR actual_close > 0),
            resolved_at INTEGER,
            source_key TEXT,
            ensemble_complete INTEGER NOT NULL DEFAULT 0 CHECK(ensemble_complete IN (0,1))
        )""")
        # Additive migration: preserve existing v1.16+ observations in place.
        columns = {row[1] for row in conn.execute("PRAGMA table_info(forecast_observations)")}
        if "market_regime" not in columns:
            conn.execute("ALTER TABLE forecast_observations ADD COLUMN market_regime TEXT NOT NULL DEFAULT 'unknown'")
        if "source_key" not in columns:
            conn.execute("ALTER TABLE forecast_observations ADD COLUMN source_key TEXT")
        if "account_mode" not in columns:
            conn.execute("ALTER TABLE forecast_observations ADD COLUMN account_mode TEXT NOT NULL DEFAULT 'unknown'")
        if "ensemble_complete" not in columns:
            # Historical rows were written before the all-eight gate was enforced.
            # Preserve them but exclude them from trusted directional learning.
            conn.execute("ALTER TABLE forecast_observations ADD COLUMN ensemble_complete INTEGER NOT NULL DEFAULT 0")
        if "record_kind" not in columns:
            # Which path wrote the row: the approved ensemble, or the Demo-only
            # single-engine path. Defaulted for rows already stored so nothing keeps a
            # meaning it did not have; the calibration gate reads the single-engine rows
            # and the research snapshot stays with the ensemble-verified ones.
            conn.execute("ALTER TABLE forecast_observations ADD COLUMN record_kind TEXT NOT NULL DEFAULT 'ensemble'")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_forecast_source_key ON forecast_observations(source_key) WHERE source_key IS NOT NULL")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_forecast_lookup ON forecast_observations(symbol, timeframe, model, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_forecast_pending ON forecast_observations(actual_close, target_timestamp)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_forecast_regime ON forecast_observations(market_regime, resolved_at)")


def record_forecast(*, symbol: str, timeframe: str, model: str,
                    horizon_candles: int, origin_close: float,
                    forecast_close: float, target_timestamp: int | None = None,
                    market_regime: str = "unknown", source_key: str | None = None,
                    account_mode: str = "unknown",
                    ensemble_complete: bool = False,
                    record_kind: str = "ensemble") -> dict[str, Any]:
    if not isinstance(ensemble_complete, bool):
        raise ValueError("ensemble_complete_must_be_boolean")
    if record_kind not in {"ensemble", "demo_single_engine"}:
        raise ValueError("unsupported_record_kind")
    if ensemble_complete and account_mode not in {"demo", "real"}:
        raise ValueError("verified_forecast_requires_explicit_account_mode")
    initialize_store()
    with _connect() as conn:
        cur = conn.execute("""INSERT OR IGNORE INTO forecast_observations
            (created_at,symbol,timeframe,model,horizon_candles,origin_close,forecast_close,target_timestamp,market_regime,source_key,account_mode,ensemble_complete,record_kind)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (int(time.time()), symbol.strip().upper(), timeframe, model.strip().lower(),
             horizon_candles, origin_close, forecast_close, target_timestamp,
             (market_regime or "unknown").strip().lower()[:32], source_key,
             account_mode.strip().lower() if account_mode in {"demo", "real"} else "unknown",
             1 if ensemble_complete else 0, record_kind))
        row = (conn.execute("SELECT * FROM forecast_observations WHERE source_key=?", (source_key,)).fetchone()
               if source_key and cur.rowcount == 0 else
               conn.execute("SELECT * FROM forecast_observations WHERE id=?", (cur.lastrowid,)).fetchone())
        return dict(row)


def resolve_forecast(forecast_id: int, actual_close: float) -> dict[str, Any]:
    initialize_store()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM forecast_observations WHERE id=?", (forecast_id,)).fetchone()
        if row is None:
            raise KeyError("Forecast observation not found")
        if row["actual_close"] is not None:
            raise ValueError("Forecast observation already has an actual close")
        conn.execute("UPDATE forecast_observations SET actual_close=?, resolved_at=? WHERE id=? AND actual_close IS NULL",
                     (actual_close, int(time.time()), forecast_id))
        updated = conn.execute("SELECT * FROM forecast_observations WHERE id=?", (forecast_id,)).fetchone()
        return dict(updated)


def observation(forecast_id: int) -> dict[str, Any]:
    """Return one stored forecast observation so a caller can check its provenance first."""
    initialize_store()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM forecast_observations WHERE id=?", (forecast_id,)).fetchone()
    if row is None:
        raise KeyError("Forecast observation not found")
    return dict(row)


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"samples": 0, "directional_samples": 0, "non_directional_samples": 0,
                "mae": None, "smape_pct": None, "directional_accuracy_pct": None}
    errors = [abs(r["forecast_close"] - r["actual_close"]) for r in rows]
    smape = [200 * e / (abs(r["forecast_close"]) + abs(r["actual_close"]))
             for e, r in zip(errors, rows)
             if abs(r["forecast_close"]) + abs(r["actual_close"]) > 1e-15]
    directional_rows = [r for r in rows
                        if abs(float(r["actual_close"]) - float(r["origin_close"])) > 1e-12]
    correct = [((r["forecast_close"] > r["origin_close"]) ==
                (r["actual_close"] > r["origin_close"])) for r in directional_rows]
    return {"samples": len(rows), "directional_samples": len(directional_rows),
            "non_directional_samples": len(rows) - len(directional_rows),
            "mae": round(sum(errors) / len(errors), 10),
            "smape_pct": round(sum(smape) / len(smape), 6) if smape else 0.0,
            "directional_accuracy_pct": round(100 * sum(correct) / len(correct), 4) if correct else None}


def _model_diagnostics(rows: list[dict[str, Any]], *, minimum_samples: int,
                       recent_window: int) -> dict[str, Any]:
    """Conservative leaderboard and drift checks; never promotes a model."""
    by_model: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_model.setdefault(str(row["model"]), []).append(row)

    leaderboard = []
    health = []
    for model_name, model_rows in by_model.items():
        metrics = _metrics(model_rows)
        eligible = metrics["directional_samples"] >= minimum_samples
        leaderboard.append({"model": model_name, "eligible": eligible,
                            "metrics": metrics,
                            "reason": None if eligible else "insufficient_samples"})
        ordered = sorted(model_rows, key=lambda r: (r.get("resolved_at") or r.get("created_at") or 0, r.get("id") or 0))
        if len(ordered) < recent_window * 2:
            health.append({"model": model_name, "status": "insufficient_history",
                           "required_samples": recent_window * 2,
                           "available_samples": len(ordered), "recent": None, "previous": None})
            continue
        previous = _metrics(ordered[-2 * recent_window:-recent_window])
        recent = _metrics(ordered[-recent_window:])
        mae_prev, mae_now = previous["mae"], recent["mae"]
        direction_prev = previous["directional_accuracy_pct"]
        direction_now = recent["directional_accuracy_pct"]
        mae_ratio = (mae_now / mae_prev) if mae_prev and mae_prev > 1e-12 else None
        direction_delta = (
            direction_now - direction_prev
            if direction_now is not None and direction_prev is not None else None
        )
        degraded = (
            (mae_ratio is not None and mae_ratio >= 1.25
             and direction_delta is not None and direction_delta <= -5.0)
            or (direction_delta is not None and direction_delta <= -10.0)
        )
        watch = not degraded and (
            (mae_ratio is not None and mae_ratio >= 1.25)
            or (direction_delta is not None and direction_delta <= -5.0)
        )
        health.append({"model": model_name,
                       "status": "degraded" if degraded else "watch" if watch else "no_clear_deterioration",
                       "window_samples": recent_window, "recent": recent,
                       "previous": previous,
                       "mae_ratio_recent_vs_previous": round(mae_ratio, 4) if mae_ratio is not None else None,
                       "directional_accuracy_change_pp": (
                           round(direction_delta, 4) if direction_delta is not None else None
                       ),
                       "note": "Research alert only; does not disable, promote, or switch models."})

    eligible = [item for item in leaderboard if item["eligible"]]
    eligible.sort(key=lambda item: (
        item["metrics"]["smape_pct"],
        -(item["metrics"]["directional_accuracy_pct"]
          if item["metrics"]["directional_accuracy_pct"] is not None else -1.0),
        item["model"],
    ))
    for rank, item in enumerate(eligible, 1):
        item["rank"] = rank
    for item in leaderboard:
        item.setdefault("rank", None)
    leaderboard.sort(key=lambda item: (not item["eligible"],
                                       item["rank"] if item["rank"] is not None else 10**9,
                                       item["model"]))
    return {"minimum_samples_for_ranking": minimum_samples,
            "ranking_metric": "sMAPE ascending; directional accuracy used as tie-breaker",
            "leaderboard": leaderboard, "model_health": health,
            "ranking_scope_warning": "Compare only within the same symbol, timeframe, horizon, and data source. This report does not normalize away differences in forecast setup."}


def _overdue_pending(conn: sqlite3.Connection, pending_sql: str,
                     pending_params: list[Any], now: int) -> tuple[int, int | None]:
    """Count verified forecasts whose target candle passed long ago and never resolved."""
    rows = conn.execute(
        f"SELECT timeframe,target_timestamp FROM forecast_observations "
        f"WHERE {pending_sql} AND target_timestamp IS NOT NULL", pending_params).fetchall()
    overdue = 0
    oldest = None
    for row in rows:
        try:
            target = int(row["target_timestamp"])
        except (TypeError, ValueError):
            continue
        grace = 3 * _TIMEFRAME_SECONDS.get(str(row["timeframe"]), 3600)
        if target + grace <= now:
            overdue += 1
            oldest = max(oldest or 0, now - target)
    return overdue, oldest


def _learning_health(*, resolved_total: int, pending: int, overdue_pending: int,
                     oldest_overdue_age_seconds: int | None,
                     last_resolved_at: int | None) -> dict[str, Any]:
    """State the forward-learning pipeline plainly: stalled is not the same as collecting."""
    if overdue_pending:
        status = "stalled"
        note = ("Verified forecasts passed their target candle without resolving, so learning "
                "has stopped for these markets; resume scanning the same symbol and timeframe.")
    elif resolved_total:
        status = "learning"
        note = "Verified forward outcomes are resolving and can support engine comparison."
    elif pending:
        status = "collecting"
        note = "Verified forecasts are journaled and waiting for their target candles."
    else:
        status = "no_evidence"
        note = ("No verified forward outcome has ever been journaled; engine weights cannot "
                "learn until complete eight-engine batches run on new closed candles.")
    return {"status": status, "resolved_samples": int(resolved_total),
            "pending_samples": int(pending),
            "overdue_pending_samples": int(overdue_pending),
            "oldest_overdue_age_seconds": oldest_overdue_age_seconds,
            "last_resolved_at": last_resolved_at, "note": note}


def performance_report(*, symbol: str | None = None, timeframe: str | None = None,
                       model: str | None = None, market_regime: str | None = None,
                       horizon_candles: int | None = None, limit: int = 500, minimum_samples: int = 30,
                       recent_window: int = 20, account_mode: str | None = None) -> dict[str, Any]:
    """Accuracy report, conservative model ranking, drift checks and UTC buckets."""
    initialize_store()
    clauses, params = ["actual_close IS NOT NULL", "ensemble_complete=1"], []
    if account_mode is not None:
        if account_mode not in {"demo", "real"}:
            raise ValueError("account_mode must be demo or real")
        clauses.append("account_mode=?")
        params.append(account_mode)
    for field, value in (("symbol", symbol), ("timeframe", timeframe),
                         ("model", model), ("market_regime", market_regime),
                         ("horizon_candles", horizon_candles)):
        if value is not None:
            clauses.append(f"{field}=?")
            params.append(value if field == "horizon_candles" else value.strip().upper() if field == "symbol" else value.strip().lower() if field in ("model", "market_regime") else value.strip())
    params.append(limit)
    where = " AND ".join(clauses)
    with _connect() as conn:
        rows = conn.execute(f"SELECT * FROM forecast_observations WHERE {where} ORDER BY resolved_at DESC LIMIT ?", params).fetchall()
        pending_clauses = [c for c in clauses if c != "actual_close IS NOT NULL"]
        pending_params = params[:-1]
        pending_sql = " AND ".join(["actual_close IS NULL", *pending_clauses])
        pending = conn.execute(f"SELECT COUNT(*) FROM forecast_observations WHERE {pending_sql}", pending_params).fetchone()[0]
        legacy_clauses = [clause for clause in clauses
                          if clause not in {"actual_close IS NOT NULL", "ensemble_complete=1"}]
        legacy_sql = " AND ".join(["ensemble_complete=0", *legacy_clauses])
        unverified_legacy = conn.execute(
            f"SELECT COUNT(*) FROM forecast_observations WHERE {legacy_sql}", params[:-1]
        ).fetchone()[0]
        now = int(time.time())
        resolved_total = conn.execute(
            f"SELECT COUNT(*) FROM forecast_observations WHERE {where}", params[:-1]).fetchone()[0]
        last_resolved_at = conn.execute(
            f"SELECT MAX(resolved_at) FROM forecast_observations WHERE {where}", params[:-1]).fetchone()[0]
        overdue_pending, oldest_overdue_age = _overdue_pending(conn, pending_sql, pending_params, now)
    completed = [dict(r) for r in rows]

    def grouped(key_fn):
        buckets: dict[str, list[dict[str, Any]]] = {}
        for row in completed:
            key = key_fn(row)
            buckets.setdefault(key, []).append(row)
        return [{"group": key, "metrics": _metrics(bucket)}
                for key, bucket in sorted(buckets.items(), key=lambda item: item[0], reverse=True)]

    return {
        "filters": {"symbol": symbol, "timeframe": timeframe, "model": model,
                    "market_regime": market_regime, "horizon_candles": horizon_candles},
        "metrics": _metrics(completed),
        "breakdowns": {
            "by_symbol": grouped(lambda r: r["symbol"]),
            "by_timeframe": grouped(lambda r: r["timeframe"]),
            "by_model": grouped(lambda r: r["model"]),
            "by_horizon_candles": grouped(lambda r: str(r["horizon_candles"])),
            "by_market_regime": grouped(lambda r: r.get("market_regime") or "unknown"),
            "daily_utc": grouped(lambda r: time.strftime("%Y-%m-%d", time.gmtime(r["resolved_at"] or r["created_at"]))),
            "weekly_utc": grouped(lambda r: time.strftime("%G-W%V", time.gmtime(r["resolved_at"] or r["created_at"]))),
        },
        "model_diagnostics": _model_diagnostics(completed, minimum_samples=minimum_samples,
                                                recent_window=recent_window),
        "pending_observations": pending,
        "learning_health": _learning_health(
            resolved_total=resolved_total, pending=int(pending),
            overdue_pending=overdue_pending,
            oldest_overdue_age_seconds=oldest_overdue_age,
            last_resolved_at=last_resolved_at),
        "unverified_legacy_observations": int(unverified_legacy),
        "records": completed,
        "execution": "forward_calibration_only",
        "warning": "Metrics describe only verified complete eight-engine observations and are not proof of future performance or profitability. Legacy observations without complete-ensemble provenance are preserved but excluded from learning. Daily/weekly buckets use UTC and may be statistically weak when sample counts are small."
    }


_TIMEFRAME_SECONDS = TIMEFRAME_SECONDS

def _candle_value(candle: Any, key: str) -> Any:
    return candle.get(key) if isinstance(candle, dict) else getattr(candle, key)

def resolve_due_engine_forecasts(*, symbol: str, timeframe: str, candles: list[Any]) -> int:
    """Resolve only forecasts whose exact target candle has subsequently arrived."""
    if timeframe not in _TIMEFRAME_SECONDS:
        raise ValueError("Unsupported timeframe")
    actuals = {}
    now = int(time.time())
    interval = _TIMEFRAME_SECONDS[timeframe]
    for candle in candles:
        stamp = int(_candle_value(candle, "timestamp"))
        if stamp > 10**12:
            stamp //= 1000
        close = float(_candle_value(candle, "close"))
        # Never score against a candle that may still be forming.
        if stamp > 0 and stamp + interval <= now and math.isfinite(close) and close > 0:
            actuals[stamp] = close
    if not actuals:
        return 0
    initialize_store()
    resolved = 0
    with _connect() as conn:
        placeholders = ",".join("?" for _ in actuals)
        rows = conn.execute(
            f"SELECT id,target_timestamp FROM forecast_observations "
            f"WHERE symbol=? AND timeframe=? AND actual_close IS NULL "
            f"AND (ensemble_complete=1 OR record_kind='demo_single_engine') "
            f"AND target_timestamp IN ({placeholders})",
            [symbol.strip().upper(), timeframe, *actuals.keys()]).fetchall()
        now = int(time.time())
        for row in rows:
            cur = conn.execute(
                "UPDATE forecast_observations SET actual_close=?,resolved_at=? "
                "WHERE id=? AND actual_close IS NULL",
                (actuals[int(row["target_timestamp"])], now, int(row["id"])))
            resolved += max(0, cur.rowcount)
    return resolved

def record_engine_ensemble_forecasts(*, symbol: str, timeframe: str,
                                     candles: list[Any], ensemble: dict[str, Any],
                                     account_mode: str = "unknown") -> dict[str, int]:
    """Journal each successful engine's horizon forecast once and resolve matured rows."""
    if account_mode not in {"demo", "real"}:
        raise ValueError("complete_engine_forecasts_require_explicit_account_mode")
    if timeframe not in _TIMEFRAME_SECONDS:
        raise ValueError("Unsupported timeframe")
    if len(candles) < 512:
        raise ValueError("Engine forecast journal requires 512 candles")
    origin = candles[-1]
    origin_timestamp = int(_candle_value(origin, "timestamp"))
    if origin_timestamp > 10**12:
        origin_timestamp //= 1000
    origin_close = float(_candle_value(origin, "close"))
    if origin_timestamp <= 0 or not math.isfinite(origin_close) or origin_close <= 0:
        raise ValueError("Invalid forecast origin candle")
    resolved = resolve_due_engine_forecasts(symbol=symbol, timeframe=timeframe, candles=candles)
    rows = ensemble.get("engines", []) if isinstance(ensemble, dict) else []
    if not isinstance(rows, list):
        rows = []
    if origin_timestamp + _TIMEFRAME_SECONDS[timeframe] > int(time.time()):
        return {"recorded": 0, "duplicates_or_existing": 0, "resolved": resolved,
                "engines_seen": len(rows), "skipped_open_origin_candle": 1}
    # The approved inventory is the contract: a batch is journaled only when every
    # approved engine reported, so a retired engine cannot keep the journal empty.
    expected_engines = set(APPROVED_ENGINE_IDS)
    required_engines = len(expected_engines)
    engine_ids = [
        str(item.get("engine_id", "")).strip().lower()
        for item in rows if isinstance(item, dict)
    ]
    forecast_lists = [
        item.get("forecast_close") for item in rows if isinstance(item, dict)
    ]
    lengths = {len(values) for values in forecast_lists if isinstance(values, list)}
    try:
        engines_succeeded = int(ensemble.get("engines_succeeded", 0) or 0) if isinstance(ensemble, dict) else 0
    except (TypeError, ValueError):
        engines_succeeded = 0
    complete_batch = (
        isinstance(ensemble, dict)
        and ensemble.get("complete") is True
        and engines_succeeded == required_engines
        and len(rows) == required_engines
        and set(engine_ids) == expected_engines
        and len(engine_ids) == required_engines
        and len(forecast_lists) == required_engines
        and len(lengths) == 1
        and bool(lengths)
        and 1 <= next(iter(lengths)) <= 12
        and all(isinstance(values, list) and values
                and all(not isinstance(value, bool) and isinstance(value, (int, float))
                        and math.isfinite(float(value)) and float(value) > 0 for value in values)
                for values in forecast_lists)
    )
    if not complete_batch:
        return {"recorded": 0, "duplicates_or_existing": 0, "resolved": resolved,
                "engines_seen": len(rows), "skipped_incomplete_ensemble": 1}
    recorded = duplicates = 0
    for engine in rows:
        if not isinstance(engine, dict):
            continue
        engine_id = str(engine.get("engine_id", "")).strip().lower()
        values = engine.get("forecast_close")
        if not engine_id or not isinstance(values, list) or not values:
            continue
        for horizon, raw_forecast in enumerate(values[:12], start=1):
            try:
                forecast_close = float(raw_forecast)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(forecast_close) or forecast_close <= 0:
                continue
            # Version the source key so previously stored partial/legacy rows
            # cannot block a verified complete-batch observation for the same candle.
            # The prefix is a stored schema key, not a count claim: renaming it
            # would orphan every journaled forecast row written under it.
            source_key = f"eight-engine-complete-v1:{account_mode}:{symbol.strip().upper()}:{timeframe}:{engine_id}:{origin_timestamp}:{horizon}"
            initialize_store()
            with _connect() as conn:
                exists = conn.execute("SELECT 1 FROM forecast_observations WHERE source_key=?", (source_key,)).fetchone()
            if exists:
                duplicates += 1
                continue
            record_forecast(symbol=symbol, timeframe=timeframe, model=engine_id,
                horizon_candles=horizon, origin_close=origin_close, forecast_close=forecast_close,
                target_timestamp=origin_timestamp + _TIMEFRAME_SECONDS[timeframe] * horizon,
                market_regime="unknown", source_key=source_key, account_mode=account_mode,
                ensemble_complete=True)
            recorded += 1
    return {"recorded": recorded, "duplicates_or_existing": duplicates,
            "resolved": resolved, "engines_seen": len(rows)}


def record_single_engine_forecasts(*, symbol: str, timeframe: str, candles: list[Any],
                                   engine: dict[str, Any],
                                   account_mode: str = "unknown") -> dict[str, int]:
    """Journal one engine's horizon forecasts, for the Demo-only single-engine path.

    record_engine_ensemble_forecasts refuses anything that is not the approved eight, which
    is the right rule for the ensemble and the wrong one for a path that deliberately runs
    one engine. The rows here carry the same shape and their own source-key prefix, and are
    marked record_kind='demo_single_engine' so the calibration gate can score them while the
    research snapshot stays with the ensemble-verified rows.
    """
    if account_mode not in {"demo", "real"}:
        raise ValueError("single_engine_forecasts_require_explicit_account_mode")
    if timeframe not in _TIMEFRAME_SECONDS:
        raise ValueError("Unsupported timeframe")
    if len(candles) < 512:
        raise ValueError("Engine forecast journal requires 512 candles")
    engine_id = str(engine.get("engine_id", "")).strip().lower() if isinstance(engine, dict) else ""
    values = engine.get("forecast_close") if isinstance(engine, dict) else None
    if not engine_id or not isinstance(values, list) or not values:
        return {"recorded": 0, "duplicates_or_existing": 0, "resolved": 0, "engines_seen": 0}
    origin = candles[-1]
    origin_timestamp = int(_candle_value(origin, "timestamp"))
    if origin_timestamp > 10**12:
        origin_timestamp //= 1000
    origin_close = float(_candle_value(origin, "close"))
    if origin_timestamp <= 0 or not math.isfinite(origin_close) or origin_close <= 0:
        raise ValueError("Invalid forecast origin candle")
    resolved = resolve_due_engine_forecasts(symbol=symbol, timeframe=timeframe, candles=candles)
    if origin_timestamp + _TIMEFRAME_SECONDS[timeframe] > int(time.time()):
        return {"recorded": 0, "duplicates_or_existing": 0, "resolved": resolved,
                "engines_seen": 1, "skipped_open_origin_candle": 1}
    recorded = duplicates = 0
    for horizon, raw_forecast in enumerate(values[:12], start=1):
        try:
            forecast_close = float(raw_forecast)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(forecast_close) or forecast_close <= 0:
            continue
        source_key = (f"demo-single-engine-v1:{account_mode}:{symbol.strip().upper()}:"
                      f"{timeframe}:{engine_id}:{origin_timestamp}:{horizon}")
        if _source_key_exists(source_key):
            duplicates += 1
            continue
        record_forecast(symbol=symbol, timeframe=timeframe, model=engine_id,
            horizon_candles=horizon, origin_close=origin_close, forecast_close=forecast_close,
            target_timestamp=origin_timestamp + _TIMEFRAME_SECONDS[timeframe] * horizon,
            market_regime="unknown", source_key=source_key, account_mode=account_mode,
            ensemble_complete=False, record_kind="demo_single_engine")
        recorded += 1
    return {"recorded": recorded, "duplicates_or_existing": duplicates,
            "resolved": resolved, "engines_seen": 1}


def _source_key_exists(source_key: str) -> bool:
    initialize_store()
    with _connect() as conn:
        return conn.execute("SELECT 1 FROM forecast_observations WHERE source_key=?",
                            (source_key,)).fetchone() is not None


def resolved_engine_observations(model: str, symbol: str, timeframe: str, *,
                                 horizon: int, since: int) -> list[dict[str, Any]]:
    """Resolved rows for one engine on one cell, oldest first, ready to be scored.

    Only rows whose target candle has closed and been recorded come back, so nothing can
    score a forecast against a candle that was still forming. Both the ensemble rows and
    the Demo single-engine rows are returned: the gate asks what this engine did, not which
    path happened to run it.
    """
    initialize_store()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id,origin_close,forecast_close,actual_close,target_timestamp,"
            "horizon_candles,record_kind FROM forecast_observations "
            "WHERE model=? AND symbol=? AND timeframe=? AND horizon_candles=? "
            "AND actual_close IS NOT NULL AND target_timestamp IS NOT NULL "
            "AND created_at >= ? AND (ensemble_complete=1 OR record_kind='demo_single_engine') "
            "ORDER BY target_timestamp ASC",
            (str(model).strip().lower(), str(symbol).strip().upper(), timeframe,
             int(horizon), int(since))).fetchall()
    return [dict(row) for row in rows]
