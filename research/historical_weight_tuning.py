#!/usr/bin/env python3
"""Chronological replay that tunes engine and strategy weights on past candles.

The harness replays the app's own strategy engine and, when the model runtime is
present, the same eight engines over a training span, applies the weight rules the
live learner applies, then measures the tuned weights on a holdout span the tuning
never saw. It writes a proposal and a report. It never writes configuration, never
calls a broker, and never sends an order.

Candle input is a file, not a broker call, so the same harness runs on an Exness
export or on any other labelled source. The proposal always records where the
candles came from and states that a replay is not broker-verified forward evidence.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

WINDOW = 512
# One source of truth for the approved engines; the backend module is already on
# sys.path above, so a retired engine disappears from the harness with the rest.
from engine_config_store import ENGINE_IDS
# The weight learner weights only the engines the container can run, so the harness
# mirrors that set rather than the wider approved catalogue: a weight on an engine
# nothing runs is a weight production never uses.
from engine_capacity import CAPACITY_ENGINE_IDS
STRATEGY_IDS = ("ema_directional_efficiency_trend", "donchian_atr_breakout",
                "bollinger_rsi_mean_reversion", "macd_roc_momentum",
                "volatility_expansion", "liquidity_sweep_reversal")
# Mirrors backend/timeframe_catalog.py, which is the source of truth. 30m and 4h
# were cancelled by the owner on 16 December 2026, so the harness neither accepts
# them on the command line nor writes them into the default engine and strategy
# configs it replays.
TIMEFRAME_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}
MARKETS = ("forex", "metals", "indices", "energies", "crypto")
WEIGHT_STEP = 0.05
WEIGHT_FLOOR = 0.5
WEIGHT_CAP = 2.0


def strategy_defaults() -> dict[str, dict[str, Any]]:
    """Mirror strategy_config_store defaults so the replay uses the live rule set."""
    return {key: {"enabled": True, "weight": 1.0, "markets": list(MARKETS),
                  "regimes": ["trend", "range"], "timeframes": list(TIMEFRAME_SECONDS),
                  "minimum_strength": 1} for key in STRATEGY_IDS}


def engine_defaults() -> dict[str, Any]:
    """Mirror engine_config_store defaults for the current engine set."""
    return {"global": {"minimum_active_engines": 8, "maximum_dispersion_pct": 2.0},
            "engines": {key: {"enabled": True, "weight": 1.0,
                              "timeframes": list(TIMEFRAME_SECONDS)} for key in ENGINE_IDS}}


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def load_candles(path: str | Path) -> list[dict[str, Any]]:
    """Read strictly increasing OHLC candles from a JSON array or a CSV file."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"candle file not found: {source}")
    text = source.read_text(encoding="utf-8").strip()
    raw: list[dict[str, Any]]
    if text.startswith("["):
        raw = json.loads(text)
    else:
        header, _, body = text.partition("\n")
        columns = [name.strip().lower() for name in header.split(",")]
        if not {"timestamp", "open", "high", "low", "close"}.issubset(columns):
            raise ValueError("candle_csv_requires_timestamp_open_high_low_close")
        raw = []
        for line in body.splitlines():
            if not line.strip():
                continue
            cells = [cell.strip() for cell in line.split(",")]
            raw.append(dict(zip(columns, cells)))
    if not isinstance(raw, list) or len(raw) < WINDOW + 2:
        raise ValueError("candle_history_too_short_for_a_512_candle_replay")
    candles: list[dict[str, Any]] = []
    previous = None
    for row in raw:
        if not isinstance(row, dict):
            raise ValueError("candle_rows_must_be_objects")
        try:
            stamp = int(float(row["timestamp"]))
        except (KeyError, TypeError, ValueError):
            raise ValueError("candle_timestamp_invalid") from None
        values = {key: _number(row.get(key)) for key in ("open", "high", "low", "close")}
        if any(value is None or value <= 0 for value in values.values()):
            raise ValueError("candle_prices_must_be_positive_finite")
        if values["high"] < max(values["open"], values["close"], values["low"]):
            raise ValueError("candle_high_below_body")
        if values["low"] > min(values["open"], values["close"], values["high"]):
            raise ValueError("candle_low_above_body")
        if previous is not None and stamp <= previous:
            raise ValueError("candle_timestamps_not_strictly_increasing")
        previous = stamp
        candles.append({"timestamp": stamp, **{k: float(v) for k, v in values.items()}})
    return candles


def split_spans(candles: list[dict[str, Any]], train_fraction: float,
                horizon: int, minimum_samples: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split chronologically, refusing a holdout too small to judge anything."""
    if not 0.5 <= train_fraction <= 0.9:
        raise ValueError("train_fraction_must_be_between_0_5_and_0_9")
    needed = WINDOW + horizon + max(1, minimum_samples)
    cut = int(len(candles) * train_fraction)
    train, holdout = candles[:cut], candles[cut:]
    if len(train) < needed or len(holdout) < needed:
        raise ValueError("both_spans_need_512_candles_plus_horizon_plus_minimum_samples")
    return train, holdout


def _window(candles: list[dict[str, Any]], index: int) -> list[dict[str, Any]]:
    return candles[index - WINDOW + 1:index + 1]


def replay_strategies(candles: list[dict[str, Any]], *, timeframe: str, market: str,
                      config: dict[str, Any], horizon: int, stride: int = 1) -> list[dict[str, Any]]:
    """Replay the six strategy families and resolve each signal inside the same span."""
    from strategy_engine import evaluate_strategies

    observations = []
    last = len(candles) - 1 - horizon
    for index in range(WINDOW - 1, last + 1, max(1, stride)):
        report = evaluate_strategies(_window(candles, index), timeframe,
                                     config=config, market=market)
        origin_close = candles[index]["close"]
        target_close = candles[index + horizon]["close"]
        for signal in report.get("strategy_signals", []):
            key = signal.get("strategy")
            direction = str(signal.get("direction", "WAIT")).upper()
            if key not in STRATEGY_IDS or direction not in {"BUY", "SELL"}:
                continue
            observations.append({
                "strategy": key, "direction": direction, "index": index,
                "origin_close": origin_close, "target_close": target_close,
                "correct": (target_close > origin_close) == (direction == "BUY"),
            })
    return observations


def replay_portfolio(candles: list[dict[str, Any]], *, timeframe: str, market: str,
                     config: dict[str, Any], horizon: int,
                     round_trip_cost_bps: float = 0.0) -> dict[str, Any]:
    """Fuse the weighted strategy decision per non-overlapping origin and score it with costs."""
    from strategy_engine import evaluate_strategies
    if __package__:
        from .vectorized_backtest import evaluate_position_series
    else:
        from vectorized_backtest import evaluate_position_series

    returns, positions = [], []
    for index in range(WINDOW - 1, len(candles) - horizon, horizon):
        report = evaluate_strategies(_window(candles, index), timeframe,
                                     config=config, market=market)
        direction = str(report.get("direction", "WAIT")).upper()
        returns.append(candles[index + horizon]["close"] / candles[index]["close"] - 1.0)
        positions.append(1.0 if direction == "BUY" else -1.0 if direction == "SELL" else 0.0)
    if not returns:
        return {"bars": 0, "signal_bars": 0, "hit_rate_pct": None}
    scored = evaluate_position_series(returns, positions,
                                      round_trip_cost_bps=round_trip_cost_bps)
    taken = [(ret, position) for ret, position in zip(returns, positions) if position]
    hits = sum(1 for ret, position in taken if (ret > 0) == (position > 0))
    return {"bars": len(returns), "signal_bars": len(taken),
            "hit_rate_pct": round(100.0 * hits / len(taken), 3) if taken else None,
            "round_trip_cost_bps": float(round_trip_cost_bps),
            "net_total_return_pct": scored["total_return_pct"],
            "max_drawdown_pct": scored["max_drawdown_pct"],
            "position_changes": scored["position_changes"]}


def strategy_metrics(observations: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {key: [] for key in STRATEGY_IDS}
    for row in observations:
        grouped[row["strategy"]].append(row)
    metrics = {}
    for key, rows in grouped.items():
        correct = sum(1 for row in rows if row["correct"])
        metrics[key] = {"samples": len(rows),
                        "directional_accuracy_pct": round(100.0 * correct / len(rows), 3) if rows else None}
    return metrics


def strategy_weight_rule(metrics: dict[str, dict[str, Any]], current: dict[str, Any],
                         minimum_samples: int = 30) -> list[dict[str, Any]]:
    """Mirror strategy_forward_monitor.suggest_weights for in-memory replay metrics."""
    eligible = [row for row in metrics.values()
                if row["samples"] >= minimum_samples and row["directional_accuracy_pct"] is not None]
    peer = (sum(row["directional_accuracy_pct"] for row in eligible) / len(eligible)
            if eligible else None)
    suggestions = []
    for key in STRATEGY_IDS:
        weight = float(current[key]["weight"])
        row = metrics[key]
        accuracy = row["directional_accuracy_pct"]
        if row["samples"] < minimum_samples or peer is None or accuracy is None:
            suggested, action = weight, "hold_insufficient_forward_signal_samples"
        elif accuracy >= peer + 5 and accuracy >= 55:
            suggested = min(WEIGHT_CAP, round(weight + WEIGHT_STEP, 2))
            action = "suggest_small_increase" if suggested > weight else "hold_at_cap"
        elif accuracy <= peer - 5 and accuracy < 45:
            suggested = max(WEIGHT_FLOOR, round(weight - WEIGHT_STEP, 2))
            action = "suggest_small_decrease" if suggested < weight else "hold_at_floor"
        else:
            suggested, action = weight, "hold_mixed_forward_signal_evidence"
        suggestions.append({"strategy_key": key, "current_weight": weight,
                            "suggested_weight": suggested, "action": action,
                            "resolved_samples": row["samples"],
                            "directional_accuracy_pct": accuracy,
                            "peer_directional_accuracy_pct": round(peer, 3) if peer is not None else None})
    return suggestions


def replay_engines(candles: list[dict[str, Any]], *, symbol: str, timeframe: str,
                   horizon: int, stride: int, runner: Callable[..., dict[str, Any]],
                   engine_ids: Iterable[str], limit: int = 0) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Replay selected engines over a span and resolve each horizon inside the same span.

    The engine set is a parameter, not the full eight: a host that cannot fit every
    model still produces an honest per-engine result for the models it can run.
    Returns the resolved rows and a map of engine id to the error that stopped it.
    """
    selected = [engine for engine in engine_ids if engine in ENGINE_IDS]
    if not selected:
        raise ValueError("engine_ids_must_name_at_least_one_known_engine")
    rows: list[dict[str, Any]] = []
    failures: dict[str, str] = {}
    last = len(candles) - 1 - horizon
    origins = list(range(WINDOW - 1, last + 1, max(1, stride)))
    if limit:
        origins = origins[:limit]
    for index in origins:
        window = _window(candles, index)
        origin_close = candles[index]["close"]
        for engine_id in selected:
            if engine_id in failures:
                continue
            try:
                result = runner(engine_id, window, timeframe, horizon)
            except Exception as exc:
                failures[engine_id] = f"{type(exc).__name__}: {str(exc)[:200]}"
                continue
            values = result.get("forecast_close") if isinstance(result, dict) else None
            if not isinstance(values, list):
                failures[engine_id] = "runner_returned_no_forecast_list"
                continue
            for step in range(1, min(horizon, len(values)) + 1):
                forecast = _number(values[step - 1])
                if forecast is None or forecast <= 0:
                    continue
                rows.append({"model": engine_id, "symbol": symbol.upper(),
                             "timeframe": timeframe, "horizon_candles": step,
                             "origin_close": origin_close, "forecast_close": forecast,
                             "actual_close": candles[index + step]["close"]})
    return rows, failures


def engine_metrics(rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {key: [] for key in ENGINE_IDS}
    for row in rows:
        grouped.setdefault(row["model"], []).append(row)
    metrics = {}
    for key, items in grouped.items():
        if not items:
            metrics[key] = {"samples": 0, "directional_samples": 0, "smape_pct": None,
                            "directional_accuracy_pct": None}
            continue
        smapes, directional, correct = [], 0, 0
        for row in items:
            origin, forecast, actual = row["origin_close"], row["forecast_close"], row["actual_close"]
            denominator = abs(forecast) + abs(actual)
            if denominator > 1e-15:
                smapes.append(200.0 * abs(forecast - actual) / denominator)
            if abs(actual - origin) > 1e-12:
                directional += 1
                correct += (forecast > origin) == (actual > origin)
        metrics[key] = {"samples": len(items), "directional_samples": directional,
                        "smape_pct": round(sum(smapes) / len(smapes), 6) if smapes else None,
                        "directional_accuracy_pct": (round(100.0 * correct / directional, 3)
                                                     if directional else None)}
    return metrics


def engine_weight_rule(metrics: dict[str, dict[str, Any]], current: dict[str, Any],
                       minimum_samples: int = 30) -> list[dict[str, Any]]:
    """Mirror engine_weight_learning.suggest_engine_weights for one comparable cohort.

    Only CAPACITY_ENGINE_IDS get a row, as in the live learner: an engine the container
    cannot run cannot be weighted, and emitting a hold row for it would mean the harness
    tuned on a rule production does not use.
    """
    eligible = {key: row for key, row in metrics.items()
                if row["directional_samples"] >= minimum_samples and row["smape_pct"] is not None}
    peer_smape = (sum(row["smape_pct"] for row in eligible.values()) / len(eligible)
                  if len(eligible) >= 2 else None)
    suggestions = []
    for key in CAPACITY_ENGINE_IDS:
        weight = float(current["engines"][key]["weight"])
        row = metrics[key]
        if key not in eligible or peer_smape is None:
            suggested, action = weight, "hold_insufficient_comparable_forward_samples"
        elif (row["smape_pct"] <= peer_smape * 0.95
              and (row["directional_accuracy_pct"] or 0) >= 55):
            suggested = min(WEIGHT_CAP, round(weight + WEIGHT_STEP, 2))
            action = "suggest_small_increase" if suggested > weight else "hold_at_cap"
        elif (row["smape_pct"] >= peer_smape * 1.05
              and (row["directional_accuracy_pct"] or 100) < 45):
            suggested = max(WEIGHT_FLOOR, round(weight - WEIGHT_STEP, 2))
            action = "suggest_small_decrease" if suggested < weight else "hold_at_floor"
        else:
            suggested, action = weight, "hold_mixed_forward_evidence"
        suggestions.append({"engine": key, "current_weight": weight,
                            "suggested_weight": suggested, "action": action,
                            "resolved_samples": row["samples"],
                            "directional_samples": row["directional_samples"],
                            "mean_smape_pct": row["smape_pct"],
                            "mean_directional_accuracy_pct": row["directional_accuracy_pct"],
                            "peer_mean_smape_pct": round(peer_smape, 6) if peer_smape else None})
    return suggestions


def _apply_strategy_weights(config: dict[str, Any], suggestions: Iterable[dict[str, Any]]) -> dict[str, Any]:
    tuned = {key: dict(value) for key, value in config.items()}
    for row in suggestions:
        tuned[row["strategy_key"]]["weight"] = row["suggested_weight"]
    return tuned


def _verdict(baseline: dict[str, Any], tuned: dict[str, Any], samples: int,
             minimum_samples: int) -> str:
    if samples < minimum_samples:
        return "inconclusive"
    base = baseline.get("hit_rate_pct")
    after = tuned.get("hit_rate_pct")
    if base is None or after is None:
        return "inconclusive"
    holds = (after >= base + 1.0
             and tuned.get("net_total_return_pct", 0.0) >= baseline.get("net_total_return_pct", 0.0))
    return "holds_out_of_sample" if holds else "does_not_hold_out_of_sample"


def _iso(stamp: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp))


def _accuracy(observations: Iterable[dict[str, Any]]) -> float | None:
    rows = list(observations)
    if not rows:
        return None
    return round(100.0 * sum(1 for row in rows if row["correct"]) / len(rows), 3)


def tune(*, candles: list[dict[str, Any]], symbol: str, timeframe: str, market: str,
         horizon: int, train_fraction: float, minimum_samples: int, stride: int,
         source_label: str, engine_runner: Callable[..., dict[str, Any]] | None = None,
         engine_ids: Iterable[str] = ENGINE_IDS, engine_stride: int = 1,
         max_engine_origins: int = 0, round_trip_cost_bps: float = 0.0) -> dict[str, Any]:
    """Run the whole replay and return a proposal object; nothing is written to configuration."""
    train, holdout = split_spans(candles, train_fraction, horizon, minimum_samples)
    defaults = strategy_defaults()

    train_observations = replay_strategies(train, timeframe=timeframe, market=market,
                                           config={"global": {"minimum_agreement": 0.67,
                                                              "minimum_weighted_score": 3.0},
                                                   "strategies": defaults},
                                           horizon=horizon, stride=stride)
    train_metrics = strategy_metrics(train_observations)
    strategy_suggestions = strategy_weight_rule(train_metrics, defaults, minimum_samples)
    tuned_config = _apply_strategy_weights(defaults, strategy_suggestions)

    baseline_observations = replay_strategies(holdout, timeframe=timeframe, market=market,
                                              config={"global": {"minimum_agreement": 0.67,
                                                                 "minimum_weighted_score": 3.0},
                                                      "strategies": defaults},
                                              horizon=horizon, stride=stride)
    tuned_observations = replay_strategies(holdout, timeframe=timeframe, market=market,
                                           config={"global": {"minimum_agreement": 0.67,
                                                              "minimum_weighted_score": 3.0},
                                                   "strategies": tuned_config},
                                           horizon=horizon, stride=stride)

    baseline_portfolio = replay_portfolio(holdout, timeframe=timeframe, market=market,
                                          config={"global": {"minimum_agreement": 0.67,
                                                             "minimum_weighted_score": 3.0},
                                                  "strategies": defaults}, horizon=horizon,
                                          round_trip_cost_bps=round_trip_cost_bps)
    tuned_portfolio = replay_portfolio(holdout, timeframe=timeframe, market=market,
                                       config={"global": {"minimum_agreement": 0.67,
                                                          "minimum_weighted_score": 3.0},
                                               "strategies": tuned_config}, horizon=horizon,
                                       round_trip_cost_bps=round_trip_cost_bps)
    baseline_holdout = {**baseline_portfolio, "signal_accuracy_pct": _accuracy(baseline_observations)}
    tuned_holdout = {**tuned_portfolio, "signal_accuracy_pct": _accuracy(tuned_observations)}

    engine_block: dict[str, Any] = {"status": "not_requested", "suggestions": [], "proposed": {}}
    if engine_runner is not None:
        engine_rows, engine_failures = replay_engines(
            train, symbol=symbol, timeframe=timeframe, horizon=horizon,
            stride=engine_stride, runner=engine_runner, engine_ids=engine_ids,
            limit=max_engine_origins)
        metrics = engine_metrics(engine_rows)
        current_engines = engine_defaults()
        suggestions = engine_weight_rule(metrics, current_engines, minimum_samples)
        proposed = {row["engine"]: row["suggested_weight"] for row in suggestions}
        comparable = sum(1 for row in metrics.values()
                         if row["directional_samples"] >= minimum_samples)
        engine_block = {
            "status": "available" if engine_rows else "no_resolved_engine_forecasts",
            "engine_ids_requested": list(engine_ids),
            "engine_failures": engine_failures,
            "comparable_engines": comparable,
            "replay_origins": len(engine_rows) // max(1, len(engine_ids) * horizon),
            "suggestions": suggestions, "proposed": proposed,
            "evidence_basis": "historical_replay_not_broker_forward_evidence",
            "note": ("The engine weight rule compares engines against each other, so fewer than two "
                     "engines with enough resolved forecasts cannot justify any weight change."),
        }

    strategy_changed = [row for row in strategy_suggestions if row["action"].startswith("suggest_")]
    verdict = _verdict(baseline_holdout, tuned_holdout,
                       len(baseline_observations), minimum_samples) if strategy_changed else "no_weight_changed"
    return {
        "kind": "historical_weight_tuning_proposal",
        "generated_at_utc": _iso(int(time.time())),
        "source_label": source_label,
        "provenance": {
            "candles": "file_supplied_by_operator",
            "broker_verified": False,
            "note": ("A replay is not broker-verified forward evidence. The candles carry no spread, "
                     "commission or swap, so the portfolio return is net only of the round trip cost "
                     "assumption recorded below."),
            "round_trip_cost_bps_assumption": float(round_trip_cost_bps),
        },
        "symbol": symbol.upper(), "timeframe": timeframe, "market": market,
        "horizon_candles": horizon, "window_candles": WINDOW,
        "bars": {"total": len(candles), "train": len(train), "holdout": len(holdout)},
        "windows": {
            "train": {"start": _iso(train[0]["timestamp"]), "end": _iso(train[-1]["timestamp"])},
            "holdout": {"start": _iso(holdout[0]["timestamp"]), "end": _iso(holdout[-1]["timestamp"])},
        },
        "strategy_weights": {"minimum_samples": minimum_samples,
                             "train_metrics": train_metrics,
                             "suggestions": strategy_suggestions,
                             "proposed": {row["strategy_key"]: row["suggested_weight"]
                                          for row in strategy_suggestions}},
        "engine_weights": engine_block,
        "out_of_sample": {"baseline": baseline_holdout, "tuned": tuned_holdout, "verdict": verdict,
                          "rule": ("the verdict uses the fused portfolio, not per-strategy signal counts: "
                                   "weights do not change which signals fire, only how they are fused, so "
                                   "tuned hit rate must be at least one point better and net return not "
                                   "worse than baseline, otherwise it does not hold")},
        "approval_required": True, "applied": False, "writes_no_configuration": True,
        "orders_sent": False,
    }


def render_report(proposal: dict[str, Any]) -> str:
    """Render the proposal as a short human report."""
    lines = [f"# Historical weight tuning: {proposal['symbol']} {proposal['timeframe']}", ""]
    lines.append(f"Source: {proposal['source_label']}. Not broker-verified. Portfolio return is net "
                 f"of a {proposal['provenance']['round_trip_cost_bps_assumption']} bps round trip.")
    lines.append("")
    lines.append(f"Bars: {proposal['bars']['total']} total, {proposal['bars']['train']} train, "
                 f"{proposal['bars']['holdout']} holdout.")
    lines.append(f"Train window: {proposal['windows']['train']['start']} to "
                 f"{proposal['windows']['train']['end']}.")
    lines.append(f"Holdout window: {proposal['windows']['holdout']['start']} to "
                 f"{proposal['windows']['holdout']['end']}.")
    lines.append("")
    lines.append("## Strategy weights")
    for row in proposal["strategy_weights"]["suggestions"]:
        lines.append(f"- {row['strategy_key']}: {row['current_weight']} -> {row['suggested_weight']} "
                     f"({row['action']}, {row['resolved_samples']} samples, accuracy "
                     f"{row['directional_accuracy_pct']})")
    lines.append("")
    lines.append("## Engine weights")
    engines = proposal["engine_weights"]
    lines.append(f"Status: {engines['status']}.")
    for row in engines.get("suggestions", []):
        lines.append(f"- {row['engine']}: {row['current_weight']} -> {row['suggested_weight']} "
                     f"({row['action']}, {row['resolved_samples']} samples, sMAPE {row['mean_smape_pct']}, "
                     f"direction {row['mean_directional_accuracy_pct']})")
    lines.append("")
    lines.append("## Out of sample")
    for label in ("baseline", "tuned"):
        block = proposal["out_of_sample"][label]
        lines.append(f"- {label}: hit rate {block.get('hit_rate_pct')}, "
                     f"net return {block.get('net_total_return_pct')}%, "
                     f"max drawdown {block.get('max_drawdown_pct')}%, "
                     f"{block.get('signal_bars')} signal bars")
    lines.append(f"- verdict: {proposal['out_of_sample']['verdict']}")
    lines.append("")
    lines.append("Nothing was applied. These weights need explicit approval through the app's own "
                 "proposal path, and a replay is not a substitute for forward evidence.")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candles", required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--timeframe", required=True, choices=sorted(TIMEFRAME_SECONDS))
    parser.add_argument("--market", default="forex", choices=list(MARKETS))
    parser.add_argument("--horizon", type=int, default=3)
    parser.add_argument("--train-fraction", type=float, default=0.6)
    parser.add_argument("--minimum-samples", type=int, default=30)
    parser.add_argument("--stride", type=int, default=1)
    parser.add_argument("--source-label", default="unspecified candle file")
    parser.add_argument("--engines", default="",
                        help="comma separated engine ids to replay; needs the model runtime")
    parser.add_argument("--engine-stride", type=int, default=4)
    parser.add_argument("--max-engine-origins", type=int, default=0)
    parser.add_argument("--round-trip-cost-bps", type=float, default=0.0)
    parser.add_argument("--out", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)

    candles = load_candles(args.candles)
    runner = None
    engine_ids = [item.strip().lower() for item in args.engines.split(",") if item.strip()]
    if engine_ids:
        try:
            from eight_engine_runtime import run_engine_forecast
        except Exception as exc:
            raise SystemExit(f"engine runtime unavailable: {type(exc).__name__}") from None
        runner = lambda engine_id, window, timeframe, horizon: run_engine_forecast(
            engine_id, window, timeframe, prediction_length=horizon)

    proposal = tune(candles=candles, symbol=args.symbol, timeframe=args.timeframe,
                    market=args.market, horizon=args.horizon,
                    train_fraction=args.train_fraction,
                    minimum_samples=args.minimum_samples, stride=args.stride,
                    source_label=args.source_label, engine_runner=runner,
                    engine_ids=engine_ids or ENGINE_IDS, engine_stride=args.engine_stride,
                    max_engine_origins=args.max_engine_origins,
                    round_trip_cost_bps=args.round_trip_cost_bps)
    if args.out:
        Path(args.out).write_text(json.dumps(proposal, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.report:
        Path(args.report).write_text(render_report(proposal), encoding="utf-8")
    if not args.out and not args.report:
        print(json.dumps(proposal, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
