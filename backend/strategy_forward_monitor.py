"""Account-isolated forward outcomes for strategy signals; never represents trade PnL."""
from __future__ import annotations

import os
import math
import sqlite3
import time
from pathlib import Path
from typing import Any

from timeframe_catalog import TIMEFRAME_SECONDS

STRATEGIES = (
    "ema_directional_efficiency_trend", "donchian_atr_breakout",
    "bollinger_rsi_mean_reversion", "macd_roc_momentum",
    "volatility_expansion", "liquidity_sweep_reversal",
)


def _path() -> Path:
    root = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return root / "strategy_forward.sqlite3"


def _connect() -> sqlite3.Connection:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=15000")
    db.execute("""CREATE TABLE IF NOT EXISTS strategy_signal_observations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_mode TEXT NOT NULL CHECK(account_mode IN ('demo','real')),
        symbol TEXT NOT NULL,
        timeframe TEXT NOT NULL,
        strategy TEXT NOT NULL,
        direction TEXT NOT NULL CHECK(direction IN ('BUY','SELL')),
        origin_timestamp INTEGER NOT NULL,
        target_timestamp INTEGER NOT NULL,
        origin_close REAL NOT NULL,
        actual_close REAL,
        created_at INTEGER NOT NULL,
        resolved_at INTEGER,
        source_key TEXT NOT NULL UNIQUE,
        evidence_source TEXT NOT NULL DEFAULT 'unverified'
    )""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(strategy_signal_observations)")}
    if "evidence_source" not in columns:
        db.execute("ALTER TABLE strategy_signal_observations ADD COLUMN evidence_source TEXT NOT NULL DEFAULT 'unverified'")
    db.execute("""CREATE INDEX IF NOT EXISTS idx_strategy_forward_lookup
        ON strategy_signal_observations(account_mode,symbol,timeframe,target_timestamp)""")
    db.execute("""CREATE INDEX IF NOT EXISTS idx_strategy_forward_evidence
        ON strategy_signal_observations(account_mode,evidence_source,actual_close)""")
    return db


def _value(candle: Any, key: str) -> Any:
    return candle.get(key) if isinstance(candle, dict) else getattr(candle, key)


def record_and_resolve(*, account_mode: str, symbol: str, timeframe: str,
                       candles: list[Any], strategy_report: dict[str, Any],
                       horizon_candles: int = 3,
                       evidence_source: str = "unverified") -> dict[str, Any]:
    if account_mode not in {"demo", "real"}:
        raise ValueError("strategy_forward_account_mode_invalid")
    if timeframe not in TIMEFRAME_SECONDS or not isinstance(candles, list) or len(candles) < 1:
        raise ValueError("strategy_forward_market_window_invalid")
    if not isinstance(horizon_candles, int) or not 1 <= horizon_candles <= 12:
        raise ValueError("strategy_forward_horizon_invalid")
    interval = TIMEFRAME_SECONDS[timeframe]
    now = int(time.time())
    actuals: dict[int, float] = {}
    valid_candles: list[tuple[int, float]] = []
    skipped_missing_timestamps = 0
    for candle in candles:
        try:
            raw_stamp = _value(candle, "timestamp")
            if raw_stamp is None:
                skipped_missing_timestamps += 1
                continue
            stamp = int(raw_stamp)
            if stamp > 10**12:
                stamp //= 1000
            close = float(_value(candle, "close"))
        except (AttributeError, TypeError, ValueError, OverflowError):
            skipped_missing_timestamps += 1
            continue
        if stamp <= 0 or not math.isfinite(close) or close <= 0:
            skipped_missing_timestamps += 1
            continue
        valid_candles.append((stamp, close))
        if stamp + interval <= now:
            actuals[stamp] = close
    if not valid_candles:
        return {
            "account_mode": account_mode, "recorded": 0, "resolved": 0,
            "horizon_candles": horizon_candles,
            "skipped_missing_timestamps": skipped_missing_timestamps,
            "reason": "candle_timestamps_unavailable",
            "execution": "forward_research_only_no_orders",
        }
    symbol_key = symbol.strip().upper()
    origin_ts, origin_close = valid_candles[-1]

    db = _connect()
    try:
        resolved = 0
        for stamp, close in actuals.items():
            cur = db.execute("""UPDATE strategy_signal_observations
                SET actual_close=?,resolved_at=?
                WHERE account_mode=? AND symbol=? AND timeframe=? AND target_timestamp=?
                  AND actual_close IS NULL""",
                (close, now, account_mode, symbol_key, timeframe, stamp))
            resolved += max(0, cur.rowcount)
        recorded = 0
        if origin_ts + interval <= now:
            signals = strategy_report.get("strategy_signals", [])
            for item in (signals if isinstance(signals, list) else []):
                if not isinstance(item, dict):
                    continue
                strategy = str(item.get("strategy", "")).strip()
                direction = str(item.get("direction", "WAIT")).upper()
                if strategy not in STRATEGIES or direction not in {"BUY", "SELL"}:
                    continue
                if item.get("applicable") is False or item.get("enabled") is False:
                    continue
                target = origin_ts + interval * horizon_candles
                source_key = f"strategy-forward:{evidence_source}:{account_mode}:{symbol_key}:{timeframe}:{strategy}:{origin_ts}:{horizon_candles}"
                cur = db.execute("""INSERT OR IGNORE INTO strategy_signal_observations
                    (account_mode,symbol,timeframe,strategy,direction,origin_timestamp,
                     target_timestamp,origin_close,created_at,source_key,evidence_source)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (account_mode, symbol_key, timeframe, strategy, direction, origin_ts,
                     target, origin_close, now, source_key, (evidence_source or "unverified").strip().lower()[:48]))
                recorded += max(0, cur.rowcount)
        db.commit()
        return {"account_mode": account_mode, "recorded": recorded, "resolved": resolved,
                "horizon_candles": horizon_candles,
                "skipped_missing_timestamps": skipped_missing_timestamps,
                "execution": "forward_research_only_no_orders"}
    finally:
        db.close()


def performance_report(*, account_mode: str, minimum_samples: int = 30,
                       evidence_source: str | None = None) -> dict[str, Any]:
    if account_mode not in {"demo", "real"}:
        raise ValueError("strategy_forward_account_mode_invalid")
    db = _connect()
    try:
        source_clause = " AND evidence_source=?" if evidence_source is not None else ""
        query_params = (account_mode, evidence_source) if evidence_source is not None else (account_mode,)
        all_resolved = int(db.execute("""SELECT COUNT(*) FROM strategy_signal_observations
            WHERE account_mode=? AND actual_close IS NOT NULL""" + source_clause, query_params).fetchone()[0])
        # A flat outcome has no directional information. Exclude it from both
        # accuracy and the minimum-sample gate instead of counting every SELL
        # as correct when price did not move.
        rows = db.execute("""SELECT strategy,direction,origin_close,actual_close
            FROM strategy_signal_observations
            WHERE account_mode=? AND actual_close IS NOT NULL
              AND ABS(actual_close - origin_close) > 1e-12""" + source_clause + " ORDER BY resolved_at DESC", query_params).fetchall()
        pending = db.execute("""SELECT COUNT(*) FROM strategy_signal_observations
            WHERE account_mode=? AND actual_close IS NULL""" + source_clause, query_params).fetchone()[0]
    finally:
        db.close()
    grouped: dict[str, list[sqlite3.Row]] = {key: [] for key in STRATEGIES}
    for row in rows:
        grouped[row["strategy"]].append(row)
    results = []
    for key in STRATEGIES:
        sample = grouped[key]
        correct = sum(
            (float(row["actual_close"]) > float(row["origin_close"])) ==
            (row["direction"] == "BUY") for row in sample
        )
        results.append({"strategy_key": key, "resolved_samples": len(sample),
                        "directional_accuracy_pct": round(100 * correct / len(sample), 3) if sample else None,
                        "eligible_for_adjustment": len(sample) >= minimum_samples})
    return {"account_mode": account_mode, "minimum_samples": minimum_samples,
            "evidence_source": evidence_source,
            "resolved_samples": len(rows),
            "non_directional_samples": max(0, all_resolved - len(rows)),
            "pending_samples": int(pending),
            "results": results, "basis": "forward_directional_accuracy_not_trade_pnl",
            "execution": "research_only_no_orders_sent"}


def suggest_weights(*, account_mode: str, current_config: dict[str, Any],
                    minimum_samples: int = 30) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    report = performance_report(account_mode=account_mode, minimum_samples=minimum_samples)
    proposed = {"global": current_config["global"], "strategies": {
        key: dict(value) for key, value in current_config["strategies"].items()
    }}
    eligible = [row for row in report["results"] if row["eligible_for_adjustment"]]
    peer_accuracy = (sum(float(row["directional_accuracy_pct"]) for row in eligible) / len(eligible)
                     if eligible else None)
    suggestions = []
    for row in report["results"]:
        key = row["strategy_key"]
        weight = float(current_config["strategies"][key]["weight"])
        accuracy = row["directional_accuracy_pct"]
        if not row["eligible_for_adjustment"] or peer_accuracy is None:
            suggested, action = weight, "hold_insufficient_forward_signal_samples"
            reason = "At least 30 resolved, account-tagged forward signals per strategy are required."
        elif accuracy >= peer_accuracy + 5 and accuracy >= 55:
            suggested = min(2.0, round(weight + 0.05, 2))
            action = "suggest_small_increase" if suggested > weight else "hold_at_cap"
            reason = "Forward directional accuracy is at least five percentage points above eligible strategy peers."
        elif accuracy <= peer_accuracy - 5 and accuracy < 45:
            suggested = max(0.5, round(weight - 0.05, 2))
            action = "suggest_small_decrease" if suggested < weight else "hold_at_floor"
            reason = "Forward directional accuracy is at least five percentage points below peers and below 45%."
        else:
            suggested, action = weight, "hold_mixed_forward_signal_evidence"
            reason = "Forward signal evidence does not justify a configuration change."
        proposed["strategies"][key]["weight"] = suggested
        suggestions.append({"strategy_key": key, "current_weight": weight,
            "suggested_weight": suggested, "action": action, "reason": reason,
            "resolved_samples": row["resolved_samples"],
            "directional_accuracy_pct": accuracy,
            "peer_directional_accuracy_pct": round(peer_accuracy, 3) if peer_accuracy is not None else None})
    return proposed, suggestions
