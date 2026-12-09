"""Persistent AI supervision and Demo-only strategy evidence journal.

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
    db.execute("""CREATE TABLE IF NOT EXISTS demo_trade_outcomes (
        deal_id TEXT PRIMARY KEY,
        strategy_key TEXT NOT NULL,
        instrument TEXT NOT NULL,
        timeframe TEXT NOT NULL,
        direction TEXT NOT NULL CHECK(direction IN ('buy','sell')),
        net_pnl REAL NOT NULL,
        currency TEXT NOT NULL,
        closed_at TEXT NOT NULL,
        execution_costs_included INTEGER NOT NULL CHECK(execution_costs_included=1),
        evidence_json TEXT NOT NULL
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_demo_strategy_time ON demo_trade_outcomes(strategy_key,closed_at)")
    db.execute("""CREATE TABLE IF NOT EXISTS demo_candidate_attributions (
        candidate_id TEXT PRIMARY KEY,
        client_request_id TEXT NOT NULL UNIQUE,
        strategy_key TEXT NOT NULL,
        instrument TEXT NOT NULL,
        timeframe TEXT NOT NULL,
        direction TEXT NOT NULL CHECK(direction IN ('buy','sell')),
        candle_timestamp INTEGER NOT NULL,
        strategy_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )""")
    attribution_columns = {row[1] for row in db.execute("PRAGMA table_info(demo_candidate_attributions)")}
    if "strategy_json" not in attribution_columns:
        db.execute("ALTER TABLE demo_candidate_attributions ADD COLUMN strategy_json TEXT NOT NULL DEFAULT '{}'")
    db.execute("CREATE INDEX IF NOT EXISTS idx_demo_attribution_request ON demo_candidate_attributions(client_request_id)")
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




def record_candidate_attribution(candidate_id: str, client_request_id: str,
                                 strategy_key: str, instrument: str,
                                 timeframe: str, direction: str,
                                 candle_timestamp: int,
                                 strategy_signature: dict[str, Any] | None = None) -> bool:
    """Bind a Demo signal recipe to its broker idempotency key before execution."""
    for value, label, limit in (
        (candidate_id, "candidate_id", 160),
        (client_request_id, "client_request_id", 180),
        (strategy_key, "strategy_key", 120),
        (instrument, "instrument", 20),
    ):
        if not isinstance(value, str) or not 1 <= len(value) <= limit:
            raise ValueError("invalid_" + label)
    if timeframe not in TIMEFRAMES:
        raise ValueError("invalid_timeframe")
    if direction not in {"buy", "sell"}:
        raise ValueError("invalid_direction")
    if not isinstance(candle_timestamp, int) or candle_timestamp <= 0:
        raise ValueError("invalid_candle_timestamp")
    if strategy_signature is not None and not isinstance(strategy_signature, dict):
        raise ValueError("strategy_signature_must_be_object")
    signature_json = json.dumps(strategy_signature or {}, ensure_ascii=False,
                                 sort_keys=True, separators=(",", ":"), allow_nan=False)
    db = _connect()
    try:
        cur = db.execute(
            """INSERT OR IGNORE INTO demo_candidate_attributions
            (candidate_id,client_request_id,strategy_key,instrument,timeframe,direction,candle_timestamp,strategy_json,created_at)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (candidate_id, client_request_id, strategy_key, instrument.upper(),
             timeframe, direction, candle_timestamp, signature_json,
             datetime.now(timezone.utc).isoformat())
        )
        return cur.rowcount == 1
    finally:
        db.close()


def strategy_attribution_for_request(client_request_id: str) -> dict[str, Any] | None:
    db = _connect()
    try:
        row = db.execute(
            """SELECT candidate_id,client_request_id,strategy_key,instrument,timeframe,direction,candle_timestamp,strategy_json
            FROM demo_candidate_attributions WHERE client_request_id=?""",
            (client_request_id,)
        ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["strategy_signature"] = json.loads(result.pop("strategy_json") or "{}")
        return result
    finally:
        db.close()


def record_demo_trade(deal_id: str, strategy_key: str, instrument: str,
                      timeframe: str, direction: str, net_pnl: float,
                      currency: str, closed_at: str,
                      execution_costs_included: bool,
                      evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    """Record a fully closed Demo deal; Real account evidence is not accepted."""
    if not isinstance(deal_id, str) or not 1 <= len(deal_id) <= 100:
        raise ValueError("invalid_deal_id")
    if not isinstance(strategy_key, str) or not 1 <= len(strategy_key) <= 120:
        raise ValueError("invalid_strategy_key")
    if not isinstance(instrument, str) or not 1 <= len(instrument) <= 20:
        raise ValueError("invalid_instrument")
    if timeframe not in TIMEFRAMES:
        raise ValueError("invalid_timeframe")
    if direction not in {"buy", "sell"}:
        raise ValueError("invalid_direction")
    pnl = float(net_pnl)
    if not math.isfinite(pnl):
        raise ValueError("net_pnl_must_be_finite")
    if not isinstance(currency, str) or not 1 <= len(currency) <= 12:
        raise ValueError("invalid_currency")
    if execution_costs_included is not True:
        raise ValueError("execution_costs_must_be_included_before_learning")
    safe_evidence = _safe_payload(evidence or {})
    stamp = _iso(closed_at)
    db = _connect()
    try:
        cur = db.execute(
            """INSERT OR IGNORE INTO demo_trade_outcomes
            (deal_id,strategy_key,instrument,timeframe,direction,net_pnl,currency,closed_at,execution_costs_included,evidence_json)
            VALUES(?,?,?,?,?,?,?,?,1,?)""",
            (deal_id, strategy_key, instrument.upper(), timeframe, direction,
             pnl, currency.upper(), stamp,
             json.dumps(safe_evidence, ensure_ascii=False, sort_keys=True, allow_nan=False))
        )
        inserted = cur.rowcount == 1
    finally:
        db.close()
    return {"recorded": inserted, "account_mode": "demo", "recorded_for_demo_journal": True,
            "strategy": strategy_metrics(strategy_key)}


def strategy_metrics(strategy_key: str) -> dict[str, Any]:
    db = _connect()
    try:
        rows = db.execute(
            """SELECT net_pnl,currency,closed_at FROM demo_trade_outcomes
            WHERE strategy_key=? ORDER BY closed_at ASC""", (strategy_key,)
        ).fetchall()
    finally:
        db.close()
    count = len(rows)
    if not count:
        return {"strategy_key": strategy_key, "closed_demo_trades": 0, "status": "insufficient_evidence",
                "eligible_for_real_review": False}
    db = _connect()
    try:
        signature_rows = db.execute(
            """SELECT strategy_json FROM demo_candidate_attributions
            WHERE strategy_key=? ORDER BY created_at DESC LIMIT 5""", (strategy_key,)
        ).fetchall()
    finally:
        db.close()
    strategy_signatures = []
    for signature_row in signature_rows:
        try:
            signature = json.loads(signature_row["strategy_json"] or "{}")
            if signature and signature not in strategy_signatures:
                strategy_signatures.append(signature)
        except (TypeError, ValueError):
            continue
    currencies = sorted({r["currency"] for r in rows})
    if len(currencies) != 1:
        return {"strategy_key": strategy_key, "closed_demo_trades": count, "status": "mixed_currency_blocked",
                "eligible_for_real_review": False}
    pnls = [float(r["net_pnl"]) for r in rows]
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    equity = peak = drawdown = 0.0
    for pnl in pnls:
        equity += pnl
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    first = datetime.fromisoformat(rows[0]["closed_at"])
    last = datetime.fromisoformat(rows[-1]["closed_at"])
    observed_days = max(0, (last - first).total_seconds() / 86400)
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else (None if gross_profit == 0 else 999.0)
    win_rate = len(wins) / count
    expectancy = sum(pnls) / count
    min_trades = max(30, int(os.getenv("TSL_AI_MIN_DEMO_TRADES", "30")))
    min_days = max(7, int(os.getenv("TSL_AI_MIN_DEMO_DAYS", "7")))
    eligible = (
        count >= min_trades and observed_days >= min_days and expectancy > 0
        and profit_factor is not None and profit_factor >= 1.2
        and win_rate >= 0.52
    )
    return {
        "strategy_key": strategy_key, "account_mode": "demo", "currency": currencies[0],
        "strategy_signatures": strategy_signatures,
        "closed_demo_trades": count, "observed_days": round(observed_days, 2),
        "win_rate": round(win_rate, 4), "net_profit": round(sum(pnls), 6),
        "expectancy_per_trade": round(expectancy, 6),
        "profit_factor": round(profit_factor, 4) if profit_factor is not None else None,
        "max_drawdown_currency": round(drawdown, 6),
        "execution_costs_included": True,
        "status": "eligible_for_real_review" if eligible else "insufficient_or_weak_evidence",
        "eligible_for_real_review": eligible,
        "approval_note": "Evidence only; not authorization to enable Real trading."
    }


def strategy_family_metrics() -> dict[str, Any]:
    """Aggregate only broker-verified, cost-inclusive Demo closes by matched signal family.

    This is cohort attribution, not proof that a strategy caused an outcome.
    """
    db = _connect()
    try:
        outcomes = db.execute(
            """SELECT deal_id,instrument,timeframe,direction,net_pnl,currency,closed_at,evidence_json
               FROM demo_trade_outcomes
               WHERE execution_costs_included=1 ORDER BY closed_at ASC"""
        ).fetchall()
        attributions = {
            row["client_request_id"]: row["strategy_json"]
            for row in db.execute("SELECT client_request_id,strategy_json FROM demo_candidate_attributions")
        }
    finally:
        db.close()
    grouped: dict[str, list[dict[str, Any]]] = {key: [] for key in (
        "ema_directional_efficiency_trend", "donchian_atr_breakout",
        "bollinger_rsi_mean_reversion", "macd_roc_momentum",
        "volatility_expansion", "liquidity_sweep_reversal")}
    for row in outcomes:
        try:
            evidence = json.loads(row["evidence_json"] or "{}")
            details = evidence.get("details", {}) if isinstance(evidence, dict) else {}
            request_id = details.get("client_request_id")
            signature = json.loads(attributions.get(request_id, "{}") or "{}")
            signals = signature.get("strategy_signals", [])
            if not isinstance(signals, list):
                continue
            for signal in signals:
                if not isinstance(signal, dict):
                    continue
                key = signal.get("strategy")
                if key not in grouped or str(signal.get("direction", "")).lower() != row["direction"]:
                    continue
                if (signal.get("enabled", True) is not True
                        or signal.get("applicable", True) is not True
                        or float(signal.get("weight", 1.0)) <= 0):
                    continue
                grouped[key].append({
                    "deal_id": row["deal_id"], "instrument": row["instrument"],
                    "timeframe": row["timeframe"], "net_pnl": float(row["net_pnl"]),
                    "currency": row["currency"], "closed_at": row["closed_at"],
                })
        except (TypeError, ValueError, KeyError):
            continue

    def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        count = len(rows)
        if not count:
            return {"closed_demo_trades": 0, "status": "insufficient_evidence",
                    "eligible_for_adjustment": False}
        currencies = sorted({item["currency"] for item in rows})
        if len(currencies) != 1:
            return {"closed_demo_trades": count, "status": "mixed_currency_blocked",
                    "eligible_for_adjustment": False}
        pnls = [float(item["net_pnl"]) for item in rows]
        wins = [value for value in pnls if value > 0]
        losses = [value for value in pnls if value < 0]
        gross_profit, gross_loss = sum(wins), abs(sum(losses))
        equity = peak = drawdown = 0.0
        for value in pnls:
            equity += value
            peak = max(peak, equity)
            drawdown = max(drawdown, peak - equity)
        first = datetime.fromisoformat(rows[0]["closed_at"])
        last = datetime.fromisoformat(rows[-1]["closed_at"])
        days = max(0.0, (last - first).total_seconds() / 86400.0)
        pf = gross_profit / gross_loss if gross_loss else (999.0 if gross_profit else None)
        win_rate = len(wins) / count
        expectancy = sum(pnls) / count
        eligible = (count >= 30 and days >= 7 and expectancy > 0
                    and pf is not None and pf >= 1.2 and win_rate >= 0.52)
        return {
            "closed_demo_trades": count, "currency": currencies[0],
            "observed_days": round(days, 2), "win_rate": round(win_rate, 4),
            "net_profit": round(sum(pnls), 6), "expectancy_per_trade": round(expectancy, 6),
            "profit_factor": round(pf, 4) if pf is not None else None,
            "max_drawdown_currency": round(drawdown, 6),
            "execution_costs_included": True,
            "status": "eligible_for_adjustment_review" if eligible else "insufficient_or_weak_evidence",
            "eligible_for_adjustment": eligible,
        }

    results = []
    for key, rows in grouped.items():
        by_market: dict[str, list[dict[str, Any]]] = {}
        for item in rows:
            label = item["instrument"] + "|" + item["timeframe"]
            by_market.setdefault(label, []).append(item)
        results.append({"strategy_key": key, **summarize(rows),
                        "by_instrument_timeframe": [
                            {"instrument_timeframe": label, **summarize(items)}
                            for label, items in sorted(by_market.items())
                        ]})
    return {
        "account_mode": "demo",
        "source": "broker_verified_cost_inclusive_closed_demo_deals",
        "attribution_basis": "candidate_signal_direction_match_not_causal_proof",
        "real_account_data_used": False,
        "results": results,
        "automatic_changes_applied": False,
        "real_approval_granted": False,
    }


def strategy_strength_parameter_suggestions(current_config: dict[str, Any],
                                                   minimum_trades: int = 30,
                                                   minimum_days: int = 7) -> list[dict[str, Any]]:
    """Suggest only higher signal-strength thresholds from cost-inclusive Demo closes.

    Candidate signatures are captured at decision time. Real outcomes are absent
    from demo_trade_outcomes by construction. This is cohort evidence, not causal proof.
    """
    if not isinstance(current_config, dict) or not isinstance(current_config.get("strategies"), dict):
        raise ValueError("strategy_config_required")
    minimum_trades = max(30, int(minimum_trades))
    minimum_days = max(7, int(minimum_days))
    db = _connect()
    try:
        outcomes = db.execute(
            """SELECT instrument,timeframe,direction,net_pnl,currency,closed_at,evidence_json
               FROM demo_trade_outcomes WHERE execution_costs_included=1 ORDER BY closed_at ASC"""
        ).fetchall()
        attributions = {
            row["client_request_id"]: row["strategy_json"]
            for row in db.execute("SELECT client_request_id,strategy_json FROM demo_candidate_attributions")
        }
    finally:
        db.close()

    strategy_ids = (
        "ema_directional_efficiency_trend", "donchian_atr_breakout",
        "bollinger_rsi_mean_reversion", "macd_roc_momentum",
        "volatility_expansion", "liquidity_sweep_reversal",
    )
    grouped: dict[str, list[dict[str, Any]]] = {key: [] for key in strategy_ids}
    for outcome in outcomes:
        try:
            evidence = json.loads(outcome["evidence_json"] or "{}")
            details = evidence.get("details", {}) if isinstance(evidence, dict) else {}
            request_id = details.get("client_request_id")
            signature = json.loads(attributions.get(request_id, "{}") or "{}")
            signals = signature.get("strategy_signals", [])
            if not isinstance(signals, list):
                continue
            for signal in signals:
                if not isinstance(signal, dict):
                    continue
                key = signal.get("strategy")
                strength = signal.get("strength")
                if (key not in grouped or str(signal.get("direction", "")).lower() != outcome["direction"]
                        or signal.get("enabled", True) is not True
                        or signal.get("applicable", True) is not True
                        or not isinstance(strength, int) or isinstance(strength, bool)
                        or not 1 <= strength <= 5
                        or float(signal.get("weight", 1.0)) <= 0):
                    continue
                grouped[key].append({
                    "strength": strength, "instrument": outcome["instrument"],
                    "timeframe": outcome["timeframe"], "net_pnl": float(outcome["net_pnl"]),
                    "currency": outcome["currency"], "closed_at": outcome["closed_at"],
                })
        except (TypeError, ValueError, KeyError):
            continue

    def metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
        count = len(rows)
        currencies = sorted({row["currency"] for row in rows})
        if not count or len(currencies) != 1:
            return {"closed_demo_trades": count, "status": "mixed_currency_or_empty"}
        pnls = [float(row["net_pnl"]) for row in rows]
        wins = [value for value in pnls if value > 0]
        losses = [value for value in pnls if value < 0]
        gross_profit, gross_loss = sum(wins), abs(sum(losses))
        equity = peak = drawdown = 0.0
        for value in pnls:
            equity += value
            peak = max(peak, equity)
            drawdown = max(drawdown, peak - equity)
        first = datetime.fromisoformat(rows[0]["closed_at"])
        last = datetime.fromisoformat(rows[-1]["closed_at"])
        days = max(0.0, (last - first).total_seconds() / 86400.0)
        pf = gross_profit / gross_loss if gross_loss else (999.0 if gross_profit else None)
        return {
            "closed_demo_trades": count, "currency": currencies[0],
            "observed_days": round(days, 2),
            "win_rate": round(len(wins) / count, 4),
            "expectancy_per_trade": round(sum(pnls) / count, 6),
            "profit_factor": round(pf, 4) if pf is not None else None,
            "max_drawdown_currency": round(drawdown, 6),
        }

    suggestions = []
    for key in strategy_ids:
        settings = current_config["strategies"].get(key, {})
        current_threshold = int(settings.get("minimum_strength", 1))
        rows = grouped[key]
        baseline_rows = [row for row in rows if row["strength"] >= current_threshold]
        baseline = metrics(baseline_rows)
        candidates = []
        if (baseline.get("closed_demo_trades", 0) < minimum_trades
                or baseline.get("observed_days", 0) < minimum_days
                or not baseline.get("currency")):
            suggestions.append({
                "strategy_key": key, "action": "hold_insufficient_or_mixed_strength_evidence",
                "current_minimum_strength": current_threshold,
                "suggested_minimum_strength": current_threshold,
                "reason": "The baseline cohort lacks the minimum duration, sample count or a single comparable currency.",
                "baseline": baseline, "qualified_instrument_timeframe_segments": 0,
                "search_direction": "increase_only_from_observed_signals",
                "account_mode": "demo", "real_data_used": False,
            })
            continue
        for threshold in range(current_threshold + 1, 6):
            selected = [row for row in rows if row["strength"] >= threshold]
            summary = metrics(selected)
            if summary.get("currency") != baseline.get("currency"):
                continue
            if summary.get("closed_demo_trades", 0) < minimum_trades:
                continue
            if summary.get("observed_days", 0) < minimum_days:
                continue
            if (summary.get("expectancy_per_trade", 0) <= 0
                    or (summary.get("profit_factor") or 0) < 1.2
                    or summary.get("win_rate", 0) < 0.52):
                continue
            baseline_expectancy = float(baseline.get("expectancy_per_trade", 0) or 0)
            material_gain = summary["expectancy_per_trade"] >= baseline_expectancy + max(
                0.01, abs(baseline_expectancy) * 0.10)
            if not material_gain:
                continue
            if summary["max_drawdown_currency"] > max(0.0, baseline.get("max_drawdown_currency", 0)) * 1.10:
                continue
            segments: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for row in selected:
                segments.setdefault((row["instrument"], row["timeframe"]), []).append(row)
            qualified_segments = 0
            for segment_rows in segments.values():
                segment = metrics(segment_rows)
                if (segment.get("closed_demo_trades", 0) >= 10
                        and segment.get("observed_days", 0) >= minimum_days
                        and segment.get("expectancy_per_trade", 0) > 0
                        and (segment.get("profit_factor") or 0) >= 1.1):
                    qualified_segments += 1
            if qualified_segments >= 2:
                candidates.append((summary["expectancy_per_trade"], threshold, summary, qualified_segments))
        if candidates:
            _, threshold, selected_metrics, qualified_segments = max(
                candidates, key=lambda item: (item[0], -item[1]))
            suggestions.append({
                "strategy_key": key, "action": "suggest_minimum_strength_increase",
                "current_minimum_strength": current_threshold,
                "suggested_minimum_strength": threshold,
                "reason": "Higher-strength signals improved net Demo expectancy on at least two instrument/timeframe cohorts with sufficient cost-inclusive samples.",
                "baseline": baseline, "candidate": selected_metrics,
                "qualified_instrument_timeframe_segments": qualified_segments,
                "search_direction": "increase_only_from_observed_signals",
                "account_mode": "demo", "real_data_used": False,
            })
        else:
            suggestions.append({
                "strategy_key": key, "action": "hold_insufficient_or_mixed_strength_evidence",
                "current_minimum_strength": current_threshold,
                "suggested_minimum_strength": current_threshold,
                "reason": "No higher threshold passed minimum samples, duration, net expectancy, profit factor, win rate, drawdown and two-cohort checks.",
                "baseline": baseline, "qualified_instrument_timeframe_segments": 0,
                "search_direction": "increase_only_from_observed_signals",
                "account_mode": "demo", "real_data_used": False,
            })
    return suggestions


def list_strategies(limit: int = 100) -> list[dict[str, Any]]:
    db = _connect()
    try:
        keys = [r[0] for r in db.execute(
            "SELECT DISTINCT strategy_key FROM demo_trade_outcomes ORDER BY strategy_key LIMIT ?",
            (max(1, min(int(limit), 200)),)
        ).fetchall()]
    finally:
        db.close()
    return [strategy_metrics(key) for key in keys]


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
    db = _connect()
    try:
        events = int(db.execute("SELECT COUNT(*) FROM supervisor_events").fetchone()[0])
        demo_trades = int(db.execute("SELECT COUNT(*) FROM demo_trade_outcomes").fetchone()[0])
        strategies = int(db.execute("SELECT COUNT(DISTINCT strategy_key) FROM demo_trade_outcomes").fetchone()[0])
        attributions = int(db.execute("SELECT COUNT(*) FROM demo_candidate_attributions").fetchone()[0])
    finally:
        db.close()
    durable = os.getenv("TSL_AI_LEARNING_PERSISTENT", "false").strip().lower() in {"1", "true", "yes", "on"}
    return {
        "enabled": True, "journal": "sqlite_wal",
        "durability_confirmed": durable,
        "durability_warning": None if durable else "Configure TSL_AI_LEARNING_PERSISTENT=true only after confirming the configured database path is on a durable mounted volume.",
        "events_recorded": events, "demo_closed_trades_recorded": demo_trades,
        "demo_candidate_attributions_recorded": attributions,
        "strategies_tracked": strategies,
        "learning_policy": "demo_only_cost_inclusive_closed_deals",
        "real_account_data_used_for_learning": False,
        "automatic_strategy_promotion": False,
        "real_trading_enabled_by_this_module": False
    }
