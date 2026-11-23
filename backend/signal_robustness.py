"""Chronological, paper-only signal robustness diagnostics across expiry horizons."""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from fastapi import HTTPException


SUPPORTED_REGIMES = {"trend", "range", "high_volatility", "unstable"}


def _wilson_interval(wins: int, total: int, z: float = 1.96):
    if total <= 0:
        return None
    p = wins / total
    den = 1 + z * z / total
    center = (p + z * z / (2 * total)) / den
    radius = z * math.sqrt((p * (1 - p) / total) + z * z / (4 * total * total)) / den
    return {"lower_pct": round(max(0.0, center - radius) * 100, 2),
            "upper_pct": round(min(1.0, center + radius) * 100, 2)}


def _direction_sign(direction: str) -> int:
    if direction in {"CALL", "BUY"}:
        return 1
    if direction in {"PUT", "SELL"}:
        return -1
    return 0


def _metric_row(rows: list[dict[str, Any]], minimum_samples: int) -> dict[str, Any]:
    decided = [r for r in rows if r["side"] != 0 and r["actual_move"] != 0]
    wins = sum(r["correct"] for r in decided)
    losses = len(decided) - wins
    first_opposite = sum(r["first_step_opposite"] for r in decided)
    late_correct = sum(r["late_correct"] for r in decided)
    early_reversal = sum(r["early_reversal"] for r in decided)
    delays = [r["candles_to_first_favorable"] for r in decided if r["candles_to_first_favorable"] is not None]
    adverse = [r["max_adverse_pct"] for r in decided]
    n = len(decided)
    return {
        "observations": len(rows),
        "signals": sum(r["side"] != 0 for r in rows),
        "abstentions": sum(r["side"] == 0 for r in rows),
        "abstention_rate_pct": round(100 * sum(r["side"] == 0 for r in rows) / len(rows), 2) if rows else None,
        "decided_outcomes": n,
        "wins": wins,
        "losses": losses,
        "ties": sum(r["side"] != 0 and r["actual_move"] == 0 for r in rows),
        "directional_accuracy_pct": round(100 * wins / n, 2) if n else None,
        "directional_accuracy_wilson_95_pct": _wilson_interval(wins, n),
        "false_signal_rate_pct": round(100 * losses / n, 2) if n else None,
        "first_step_opposite_rate_pct": round(100 * first_opposite / n, 2) if n else None,
        "late_correct_rate_pct": round(100 * late_correct / n, 2) if n else None,
        "early_reversal_rate_pct": round(100 * early_reversal / n, 2) if n else None,
        "reached_favorable_close_count": len(delays),
        "never_reached_favorable_close_count": n - len(delays),
        "reached_favorable_close_rate_pct": round(100 * len(delays) / n, 2) if n else None,
        "mean_candles_to_first_favorable": round(sum(delays) / len(delays), 3) if delays else None,
        "mean_max_adverse_excursion_pct": round(sum(adverse) / len(adverse), 5) if adverse else None,
        "sample_sufficient_for_descriptive_read": n >= minimum_samples,
        "minimum_decided_samples": minimum_samples,
    }


def evaluate_signal_robustness(candles, symbol: str, timeframe: str, mode: str,
                               horizons: list[int], max_origins: int = 120,
                               minimum_samples: int = 20) -> dict[str, Any]:
    """Replays past-only signals and scores them at several future close horizons."""
    if len(candles) < 100:
        raise HTTPException(422, "At least 100 chronological candles are required")
    if len(candles) > 2000:
        raise HTTPException(422, "Maximum 2000 candles per robustness run")
    if mode not in {"fixed_time", "forex"}:
        raise HTTPException(422, "mode must be fixed_time or forex")
    if not horizons or len(horizons) > 6 or any(type(h) is not int or not 1 <= h <= 12 for h in horizons):
        raise HTTPException(422, "horizons must contain 1..6 unique integers from 1 to 12")
    if len(set(horizons)) != len(horizons):
        raise HTTPException(422, "horizons must be unique")
    if not 10 <= max_origins <= 400:
        raise HTTPException(422, "max_origins must be between 10 and 400")
    if not 5 <= minimum_samples <= 200:
        raise HTTPException(422, "minimum_samples must be between 5 and 200")

    from main import AnalyzeRequest, analyze
    from advanced import classify_regime

    max_horizon = max(horizons)
    possible = list(range(60, len(candles) - max_horizon + 1))
    if not possible:
        raise HTTPException(422, "Not enough candles for the selected maximum horizon")
    stride = max(1, math.ceil(len(possible) / max_origins))
    origins = possible[::stride]
    if origins[-1] != possible[-1] and len(origins) < max_origins:
        origins.append(possible[-1])

    rows_by_horizon: dict[int, list[dict[str, Any]]] = {h: [] for h in horizons}
    by_regime: dict[str, dict[int, list[dict[str, Any]]]] = defaultdict(lambda: {h: [] for h in horizons})
    origin_records = []
    for idx in origins:
        history = candles[:idx]
        regime_info = classify_regime(history)
        regime = regime_info.get("regime", "unknown")
        if regime not in SUPPORTED_REGIMES:
            regime = "unstable"
        result = analyze(AnalyzeRequest(symbol=symbol, timeframe=timeframe, mode=mode, candles=history),
                         source="historical_signal_robustness", live=False)
        side = _direction_sign(result.direction)
        entry = float(candles[idx - 1].close)
        first_close = float(candles[idx].close)
        origin_records.append({"index": idx, "direction": result.direction, "score": result.score,
                               "quality": result.quality, "market_regime": regime})
        for horizon in horizons:
            target_close = float(candles[idx + horizon - 1].close)
            move = target_close - entry
            actual = 1 if move > 0 else (-1 if move < 0 else 0)
            path = [float(candles[idx + j].close) for j in range(horizon)]
            favorable_delay = next((j + 1 for j, close in enumerate(path)
                                    if (side == 1 and close > entry) or (side == -1 and close < entry)), None) if side else None
            adverse_values = [max(0.0, (entry - close) / max(abs(entry), 1e-12) * 100) if side == 1
                              else max(0.0, (close - entry) / max(abs(entry), 1e-12) * 100) if side == -1 else 0.0
                              for close in path]
            row = {
                "side": side,
                "actual_move": actual,
                "correct": bool(side and actual and side == actual),
                "first_step_opposite": bool(side and ((side == 1 and first_close < entry) or (side == -1 and first_close > entry))),
                "late_correct": bool(side and actual and side == actual and ((side == 1 and first_close < entry) or (side == -1 and first_close > entry))),
                "early_reversal": bool(side and actual and side != actual and ((side == 1 and first_close > entry) or (side == -1 and first_close < entry))),
                "candles_to_first_favorable": favorable_delay,
                "max_adverse_pct": max(adverse_values) if adverse_values else 0.0,
            }
            rows_by_horizon[horizon].append(row)
            by_regime[regime][horizon].append(row)

    horizon_reports = {}
    regime_reports = {}
    for h in horizons:
        horizon_reports[str(h)] = _metric_row(rows_by_horizon[h], minimum_samples)
    for regime, groups in sorted(by_regime.items()):
        regime_reports[regime] = {str(h): _metric_row(groups[h], minimum_samples) for h in horizons}

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "mode": mode,
        "method": "chronological rolling-origin replay; signal uses candles strictly before origin; outcome uses subsequent close at selected horizon",
        "origins_tested": len(origins),
        "origin_indices": origins,
        "horizons_in_candles": horizon_reports,
        "by_market_regime": regime_reports,
        "signal_abstention": {
            "signals_emitted": sum(r["direction"] != "WAIT" for r in origin_records),
            "waits": sum(r["direction"] == "WAIT" for r in origin_records),
            "wait_rate_pct": round(100 * sum(r["direction"] == "WAIT" for r in origin_records) / len(origin_records), 2),
        },
        "signal_samples": origin_records,
        "interpretation": {
            "false_signal": "decided signal whose horizon close moved opposite to its direction; ties excluded",
            "late_correct": "first close moved against the signal but the selected horizon close finished in its direction",
            "early_reversal": "first close moved in the signal direction but selected horizon close finished against it",
            "confidence_interval": "Wilson 95% interval is descriptive and does not correct dependence between overlapping origins",
            "minimum_sample_rule": "metrics below minimum_decided_samples are marked insufficient; no strategy is promoted",
        },
        "limitations": [
            "No real market profitability or execution quality is inferred from directional close comparisons.",
            "Overlapping horizons and origins are dependent; confidence intervals are descriptive, not independent-sample guarantees.",
            "Intracandle path, bid/ask, payout changes, spread, slippage, latency and rejected orders are not modeled.",
            "OTC validation requires exact platform-originated OTC candles; third-party prices are not substitutes.",
            "No strategy, model, threshold or signal is automatically changed based on this report.",
        ],
        "execution": "paper_only",
        "research_only": True,
    }
