"""Fail-closed, account-scoped evidence gate for unattended execution.

This module only reads existing research, execution-journal, reconciliation, and
runtime evidence. It never changes flags, settings, strategies, or broker state.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ACTIVE_ENGINE_IDS = (
    "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
    "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m",
)
ACTIVE_STRATEGY_IDS = (
    "ema_directional_efficiency_trend", "donchian_atr_breakout",
    "bollinger_rsi_mean_reversion", "macd_roc_momentum",
    "volatility_expansion", "liquidity_sweep_reversal",
)
MIN_FORWARD_SAMPLES_PER_ENGINE = 30
MIN_FORWARD_SAMPLES_PER_STRATEGY = 30
MIN_MATCHED_COST_SAMPLES = 30
MIN_STABLE_UPTIME_SECONDS = 86_400
MAX_RECONCILIATION_AGE_SECONDS = 300


def _auto_live_db_path() -> Path:
    configured = os.getenv("TSL_AUTO_LIVE_DB_PATH", "").strip()
    if configured:
        return Path(configured)
    data_dir = Path(os.getenv("TSL_DATA_DIR", str(Path(__file__).resolve().parent / "data")))
    return data_dir / "auto_live.sqlite3"


def _read_oom_kill_count() -> int | None:
    for candidate in (Path("/sys/fs/cgroup/memory.events"), Path("/sys/fs/cgroup/memory/memory.oom_control")):
        try:
            if not candidate.is_file():
                continue
            values = {}
            for line in candidate.read_text(encoding="utf-8").splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1].isdigit():
                    values[parts[0]] = int(parts[1])
            if "oom_kill" in values:
                return values["oom_kill"]
        except OSError:
            continue
    return None


def _age_seconds(value: str) -> float | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def evaluate_live_execution_readiness(account_mode: str) -> dict[str, Any]:
    """Return evidence and blockers for one account profile; missing evidence is never success."""
    if account_mode not in {"demo", "real"}:
        return {
            "account_mode": account_mode,
            "ready": False,
            "blockers": ["account_mode_invalid"],
            "criteria": {},
            "policy": "read_only_fail_closed",
        }

    blockers: list[str] = []
    criteria: dict[str, Any] = {}

    # Eight-engine, complete-ensemble forecasts resolved against later market closes.
    try:
        import forecast_monitor

        forecast_path = forecast_monitor._db_path()
        if not forecast_path.is_file():
            by_model: dict[str, int] = {}
        else:
            report = forecast_monitor.performance_report(
                account_mode=account_mode, evidence_source="exness_live_market",
                minimum_samples=MIN_FORWARD_SAMPLES_PER_ENGINE, limit=2000
            )
            by_model = {
                str(row.get("group", "")).lower(): int((row.get("metrics") or {}).get("samples", 0))
                for row in (report.get("breakdowns") or {}).get("by_model", [])
            }
    except Exception as exc:
        by_model = {}
        criteria["live_market_validation_error"] = type(exc).__name__
    missing_engines = {
        engine: by_model.get(engine, 0)
        for engine in ACTIVE_ENGINE_IDS
        if by_model.get(engine, 0) < MIN_FORWARD_SAMPLES_PER_ENGINE
    }
    criteria["live_market_validation"] = {
        "evidence_source": "exness_live_market",
        "ready": not missing_engines,
        "required_resolved_samples_per_engine": MIN_FORWARD_SAMPLES_PER_ENGINE,
        "resolved_samples_by_engine": by_model,
        "missing_or_insufficient": missing_engines,
    }
    if missing_engines:
        blockers.append("live_market_validation_incomplete: " + ", ".join(
            f"{name}={count}/{MIN_FORWARD_SAMPLES_PER_ENGINE}" for name, count in missing_engines.items()
        ))

    # Six strategy families must each have chronological, account-tagged forward outcomes.
    try:
        import strategy_forward_monitor

        strategy_path = strategy_forward_monitor._path()
        if not strategy_path.is_file():
            strategy_rows: list[dict[str, Any]] = []
        else:
            strategy_report = strategy_forward_monitor.performance_report(
                account_mode=account_mode, evidence_source="exness_live_market",
                minimum_samples=MIN_FORWARD_SAMPLES_PER_STRATEGY
            )
            strategy_rows = strategy_report.get("results", [])
    except Exception as exc:
        strategy_rows = []
        criteria["out_of_sample_calibration_error"] = type(exc).__name__
    strategy_samples = {
        str(row.get("strategy_key", "")): int(row.get("resolved_samples", 0))
        for row in strategy_rows
    }
    missing_strategies = {
        strategy: strategy_samples.get(strategy, 0)
        for strategy in ACTIVE_STRATEGY_IDS
        if strategy_samples.get(strategy, 0) < MIN_FORWARD_SAMPLES_PER_STRATEGY
    }
    criteria["chronological_out_of_sample_calibration"] = {
        "evidence_source": "exness_live_market",
        "ready": not missing_strategies,
        "required_resolved_samples_per_strategy": MIN_FORWARD_SAMPLES_PER_STRATEGY,
        "resolved_samples_by_strategy": strategy_samples,
        "missing_or_insufficient": missing_strategies,
    }
    if missing_strategies:
        blockers.append("out_of_sample_calibration_incomplete: " + ", ".join(
            f"{name}={count}/{MIN_FORWARD_SAMPLES_PER_STRATEGY}" for name, count in missing_strategies.items()
        ))

    # Require real broker quote/fill pairs with recorded commission, not synthetic cost estimates.
    try:
        import live_execution_store

        journal_path = live_execution_store._db_path()
        if not journal_path.is_file():
            cost_rows: list[dict[str, Any]] = []
        else:
            cost_rows = live_execution_store.execution_cost_observations(account_mode)
    except Exception as exc:
        cost_rows = []
        criteria["transaction_cost_validation_error"] = type(exc).__name__
    matched_costs = [
        row for row in cost_rows
        if row.get("bid") is not None and row.get("ask") is not None
        and row.get("fill_price") is not None and row.get("commission") is not None
    ]
    criteria["transaction_cost_validation"] = {
        "ready": len(matched_costs) >= MIN_MATCHED_COST_SAMPLES,
        "required_matched_quote_fill_commission_samples": MIN_MATCHED_COST_SAMPLES,
        "matched_samples": len(matched_costs),
    }
    if len(matched_costs) < MIN_MATCHED_COST_SAMPLES:
        blockers.append(
            f"transaction_cost_validation_incomplete: {len(matched_costs)}/{MIN_MATCHED_COST_SAMPLES} matched quote/fill/commission samples"
        )

    # Reconciliation must be fresh, healthy, and free of a recorded lifecycle error.
    try:
        import auto_live

        if not _auto_live_db_path().is_file():
            lifecycle = {}
        else:
            lifecycle = auto_live.get_state(account_mode)
    except Exception as exc:
        lifecycle = {}
        criteria["broker_lifecycle_error"] = type(exc).__name__
    lifecycle_status = str(lifecycle.get("lifecycle_status", "not_checked"))
    lifecycle_age = _age_seconds(str(lifecycle.get("lifecycle_last_check_at", "")))
    lifecycle_error = bool(str(lifecycle.get("lifecycle_last_error", "")).strip())
    lifecycle_ready = (
        lifecycle_status == "healthy"
        and lifecycle_age is not None
        and lifecycle_age <= MAX_RECONCILIATION_AGE_SECONDS
        and not lifecycle_error
    )
    criteria["broker_lifecycle_reconciliation"] = {
        "ready": lifecycle_ready,
        "status": lifecycle_status,
        "last_check_age_seconds": round(lifecycle_age, 1) if lifecycle_age is not None else None,
        "maximum_age_seconds": MAX_RECONCILIATION_AGE_SECONDS,
        "last_error_present": lifecycle_error,
    }
    if not lifecycle_ready:
        blockers.append("broker_lifecycle_reconciliation_not_fresh_and_healthy")

    # Sustained process stability, durable journal writability, and observable OOM history.
    try:
        import health_routes

        uptime_seconds = max(0, int(time.monotonic() - health_routes._STARTED_MONOTONIC))
        journal_health = health_routes._journal_health()
        journal_writable = bool(journal_health.get("writable", False))
    except Exception as exc:
        uptime_seconds = 0
        journal_writable = False
        criteria["server_health_error"] = type(exc).__name__
    oom_kill_count = _read_oom_kill_count()
    stability_ready = (
        uptime_seconds >= MIN_STABLE_UPTIME_SECONDS
        and journal_writable
        and oom_kill_count == 0
    )
    criteria["server_stability"] = {
        "ready": stability_ready,
        "uptime_seconds": uptime_seconds,
        "required_uptime_seconds": MIN_STABLE_UPTIME_SECONDS,
        "journal_writable": journal_writable,
        "oom_kill_count": oom_kill_count,
    }
    if uptime_seconds < MIN_STABLE_UPTIME_SECONDS:
        blockers.append(f"server_stability_uptime_insufficient: {uptime_seconds}/{MIN_STABLE_UPTIME_SECONDS} seconds")
    if not journal_writable:
        blockers.append("durable_execution_journal_not_writable")
    if oom_kill_count is None:
        blockers.append("runtime_oom_history_unavailable")
    elif oom_kill_count > 0:
        blockers.append(f"runtime_oom_kill_count_nonzero: {oom_kill_count}")

    return {
        "account_mode": account_mode,
        "ready": not blockers,
        "blockers": blockers,
        "criteria": criteria,
        "policy": "read_only_fail_closed",
        "note": "Readiness is evidence, not authorization. Backend account flags, explicit user approval, and all risk controls remain independently required.",
    }
