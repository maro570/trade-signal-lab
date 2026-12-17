"""Central AI control plane for the eight engines and six strategies.

Status is read-only. Research runs persist account-tagged forward evidence but
never apply settings or send broker orders; changes remain behind approval.
"""
from __future__ import annotations

from typing import Any

import engine_config_store
from engine_capacity import CAPACITY_ENGINE_IDS
import strategy_config_store
from timeframe_catalog import TIMEFRAMES


def status(account_mode: str = "demo") -> dict[str, Any]:
    if account_mode not in {"demo", "real"}:
        raise ValueError("account_mode must be demo or real")
    from contextlib import ExitStack
    with ExitStack() as stack:
        stack.enter_context(engine_config_store.account_scope(account_mode))
        stack.enter_context(strategy_config_store.account_scope(account_mode))
        return _status_for_account(account_mode)


def _status_for_account(account_mode: str) -> dict[str, Any]:
    import local_ai_tools

    engines = local_ai_tools._config_snapshot(
        engine_config_store._path(), "engine_config", engine_config_store._defaults()
    )
    strategies = local_ai_tools._config_snapshot(
        strategy_config_store._path(), "strategy_config", strategy_config_store._defaults()
    )
    # Initialize additive forecast/strategy journal schemas before the local AI
    # read-only evidence snapshot, so first-request status is not falsely degraded.
    import forecast_monitor
    forward_report = forecast_monitor.performance_report(
        limit=5000, minimum_samples=30, account_mode=account_mode)
    import strategy_forward_monitor
    strategy_forward_evidence = strategy_forward_monitor.performance_report(account_mode=account_mode)
    learning = local_ai_tools.dispatch_tool("get_learning_control_status", {})
    if not learning.get("ok"):
        learning = {"ok": False, "evidence_blockers": ["learning_control_status_unavailable"]}
    pending_proposals = learning.get("pending_proposals", []) if isinstance(learning, dict) else []
    pending_proposals = [row for row in pending_proposals if isinstance(row, dict)
                         and row.get("account_mode", account_mode) == account_mode][:20]
    forward_evidence = {
        "account_mode": account_mode,
        "samples": int((forward_report.get("metrics") or {}).get("samples", 0) or 0),
        "directional_samples": int((forward_report.get("metrics") or {}).get("directional_samples", 0) or 0),
        "non_directional_samples": int((forward_report.get("metrics") or {}).get("non_directional_samples", 0) or 0),
        "unverified_legacy_samples": int(forward_report.get("unverified_legacy_observations", 0) or 0),
        "pending_observations": int(forward_report.get("pending_observations", 0) or 0),
        "model_diagnostics": forward_report.get("model_diagnostics", {}),
        "source": "account_tagged_verified_complete_eight_engine_forecasts",
        "execution": "research_only_no_orders_sent",
    }

    engine_rows = engines.get("engines", {}) if isinstance(engines, dict) else {}
    strategy_rows = strategies.get("strategies", {}) if isinstance(strategies, dict) else {}
    if account_mode == "demo":
        account_evidence_blockers = learning.get("evidence_blockers", [])
    else:
        account_evidence_blockers = []
        if forward_evidence["directional_samples"] == 0:
            account_evidence_blockers.append("no_verified_complete_eight_engine_forecasts")
        if int(strategy_forward_evidence.get("resolved_samples", 0) or 0) == 0:
            account_evidence_blockers.append("no_directional_strategy_forward_evidence")

    return {
        "controller": "central_ai_supervisor",
        "account_mode": account_mode,
        "status": "active_read_only_coordinator" if learning.get("ok") else "degraded_read_only",
        "engine_count": len(engine_config_store.ENGINE_IDS),
        "strategy_count": len(strategy_config_store.STRATEGY_IDS),
        "engines": {
            "revision": engines.get("revision") if isinstance(engines, dict) else None,
            "configuration": engines,
            "all_required_enabled": (
                len(engine_rows) == len(CAPACITY_ENGINE_IDS)
                and all(isinstance(row, dict) and row.get("enabled") is True
                        for row in engine_rows.values())
            ),
        },
        "strategies": {
            "revision": strategies.get("revision") if isinstance(strategies, dict) else None,
            "configuration": strategies,
            "configured_strategy_count": len(strategy_rows),
        },
        "demo_learning": learning.get("demo_learning", {}) if account_mode == "demo" else {},
        "forward_engine_evidence": forward_evidence,
        "forward_strategy_evidence": strategy_forward_evidence,
        "account_scoped_configuration": True,
        "pending_proposals": pending_proposals,
        "pending_approval_count": len(pending_proposals),
        "evidence_blockers": account_evidence_blockers,
        "learning_policy": ("closed_cost_inclusive_demo_and_account_scoped_forward_forecasts" if account_mode == "demo" else "real_account_scoped_forward_engine_and_strategy_signal_evidence_only_until_trade_cost_and_attribution_verified"),
        "real_data_used_for_learning": account_mode == "real" and (
            forward_evidence["directional_samples"] > 0
            or strategy_forward_evidence["resolved_samples"] > 0),
        "real_trade_outcomes_used": False,
        "automatic_configuration_changes": False,
        "broker_execution": False,
        "real_trading_enabled": False,
        "read_only": True,
    }


def run_research_analysis(*, symbol: str, timeframe: str,
                          candles: list[dict[str, Any]], account_mode: str = "demo") -> dict[str, Any]:
    """Coordinate the production research path using account-isolated settings.

    Both ensembles receive the same closed-candle window and account-scoped settings.
    Forward outcomes are journaled by account. Fusion remains fail-closed and this
    function has no broker execution capability.
    """
    if timeframe not in TIMEFRAMES:
        raise ValueError("unsupported_timeframe")
    if account_mode not in {"demo", "real"}:
        raise ValueError("account_mode must be demo or real")
    if len(candles) < 512:
        raise ValueError("consensus_requires_512_candles")
    from contextlib import ExitStack
    with ExitStack() as stack:
        stack.enter_context(engine_config_store.account_scope(account_mode))
        stack.enter_context(strategy_config_store.account_scope(account_mode))
        return _run_research_analysis_for_account(symbol, timeframe, candles, account_mode)


def _run_research_analysis_for_account(symbol: str, timeframe: str,
                                       candles: list[dict[str, Any]],
                                       account_mode: str) -> dict[str, Any]:
    engine_config = engine_config_store.get_config()
    strategy_config = strategy_config_store.get_config()

    from eight_engine_runtime import run_eight_engine_ensemble
    from strategy_engine import evaluate_strategies
    from decision_fusion import fuse_research_decisions
    from forecast_monitor import record_engine_ensemble_forecasts
    from exness_universe import infer_category

    engine_report = run_eight_engine_ensemble(
        candles, timeframe, prediction_length=3, engine_config=engine_config,
        instrument=symbol,
    )
    ensemble_complete = (
        engine_report.get("complete") is True
        and int(engine_report.get("engines_succeeded", 0)) == len(CAPACITY_ENGINE_IDS)
    )
    if ensemble_complete:
        calibration_journal = record_engine_ensemble_forecasts(
            symbol=symbol, timeframe=timeframe, candles=candles, ensemble=engine_report,
            account_mode=account_mode
        )
    else:
        calibration_journal = {
            "recorded": 0,
            "resolved": 0,
            "skipped": 0,
            "reason": "incomplete_eight_engine_ensemble",
            "engines_expected": len(CAPACITY_ENGINE_IDS),
            "engines_succeeded": int(engine_report.get("engines_succeeded", 0) or 0),
        }
    category, _category_source = infer_category(
        symbol.upper().removesuffix("M").removesuffix("C")
    )
    strategy_market = {
        "forex_candidate": "forex", "commodities_candidate": "metals",
        "indices_candidate": "indices", "crypto_candidate": "crypto",
    }.get(category, "unknown")
    if strategy_market == "metals" and symbol.upper().startswith(
        ("USOIL", "UKOIL", "XNG", "NGAS")
    ):
        strategy_market = "energies"
    strategy_report = evaluate_strategies(
        candles[-512:], timeframe,
        config={"global": strategy_config["global"],
                "strategies": strategy_config["strategies"]},
        market=strategy_market,
    )
    from strategy_forward_monitor import record_and_resolve as record_strategy_forward
    strategy_report["forward_learning_journal"] = record_strategy_forward(
        account_mode=account_mode, symbol=symbol, timeframe=timeframe,
        candles=candles[-512:], strategy_report=strategy_report)
    strategy_report["strategy_config_revision"] = int(strategy_config["revision"])
    if ensemble_complete:
        consensus = fuse_research_decisions(engine_report, strategy_report)
    else:
        # Central control plane must fail closed even if a downstream fusion
        # implementation accidentally returns an actionable partial consensus.
        consensus = {
            "direction": "WAIT",
            "live_eligible": False,
            "blockers": ["eight_engine_ensemble_incomplete"],
            "reason": "Every engine in the capacity set must succeed on the same closed-candle window.",
            "engines_expected": len(CAPACITY_ENGINE_IDS),
            "engines_succeeded": int(engine_report.get("engines_succeeded", 0) or 0),
        }
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "account_mode": account_mode,
        "execution": "research_only_no_orders_sent",
        "consensus": consensus,
        # The response key keeps its historical name because the installed
        # Android build reads it; the inventory inside it is the eight engines.
        "eight_engine_ensemble": engine_report,
        "six_strategy_ensemble": strategy_report,
        "forward_calibration_journal": calibration_journal,
        "central_controller": {
            "controller": "central_ai_supervisor",
            "account_mode": account_mode,
            "engine_config_revision": int(engine_config["revision"]),
            "strategy_config_revision": int(strategy_config["revision"]),
            "engine_count": len(engine_config_store.ENGINE_IDS),
            "strategy_count": len(strategy_config_store.STRATEGY_IDS),
            "same_closed_candle_window": True,
            "fusion_fail_closed": True,
            "broker_execution": False,
            "real_trading_enabled": False,
        },
    }
