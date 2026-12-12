"""Conservative engine-weight suggestions from comparable forward-only forecasts."""
from __future__ import annotations
from collections import defaultdict
from typing import Any

ENGINE_IDS = (
    "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
    "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m",
)


def suggest_engine_weights(records: list[dict[str, Any]], current: dict[str, Any],
                           minimum_samples: int = 30, account_mode: str = "demo") -> tuple[dict[str, Any], list[dict[str, Any]]]:
    proposed = {"global": current["global"], "engines": {
        key: dict(value) for key, value in current["engines"].items()
    }}
    comparable: dict[tuple[str, str, int], dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    if account_mode not in {"demo", "real"}:
        raise ValueError("engine weight learning requires explicit Demo or Real forward evidence")
    for row in records:
        if row.get("account_mode", "unknown") != account_mode:
            continue
        if row.get("actual_close") is None:
            continue
        model = str(row.get("model", "")).strip().lower()
        if model not in ENGINE_IDS:
            continue
        key = (str(row.get("symbol", "")).upper(), str(row.get("timeframe", "")),
               int(row.get("horizon_candles", 0)))
        comparable[key][model].append(row)

    samples: dict[str, list[tuple[float, float | None, int, int]]] = defaultdict(list)
    qualified_groups = 0
    for group in comparable.values():
        eligible = {model: rows for model, rows in group.items() if len(rows) >= minimum_samples}
        if len(eligible) < 2:
            continue
        qualified_groups += 1
        metrics = {}
        for model, rows in eligible.items():
            errors = [abs(float(r["forecast_close"]) - float(r["actual_close"])) for r in rows]
            smape_values = [
                200.0 * abs(float(r["forecast_close"]) - float(r["actual_close"])) /
                (abs(float(r["forecast_close"])) + abs(float(r["actual_close"])))
                for r in rows if abs(float(r["forecast_close"])) + abs(float(r["actual_close"])) > 1e-12
            ]
            correct = [
                (float(r["forecast_close"]) >= float(r["origin_close"])) ==
                (float(r["actual_close"]) >= float(r["origin_close"])) for r in rows
            ]
            smape = sum(smape_values) / len(smape_values) if smape_values else 100.0
            directional = 100.0 * sum(correct) / len(correct)
            metrics[model] = (smape, directional, len(rows))
            samples[model].append((smape, directional, len(rows)))
    suggestions = []
    for engine in ENGINE_IDS:
        rows = samples.get(engine, [])
        weight = float(current["engines"][engine]["weight"])
        if not rows:
            action, suggested, reason = "hold_insufficient_comparable_forward_samples", weight, "At least two engines need 30 resolved forecasts each for the same symbol, timeframe and horizon, with explicit matching account provenance within the selected account."
        else:
            smape = sum(x[0] for x in rows) / len(rows)
            directional_rows = [x for x in rows if x[1] is not None and x[3] > 0]
            directional_samples = sum(x[3] for x in directional_rows)
            direction = (sum(float(x[1]) * x[3] for x in directional_rows) / directional_samples
                         if directional_samples else None)
            total = sum(x[2] for x in rows)
            peers = [(name, vals) for name, vals in samples.items() if name != engine]
            peer_smape = sum(sum(x[0] for x in vals) / len(vals) for _, vals in peers) / len(peers) if peers else None
            if peer_smape is not None and smape <= peer_smape * 0.95 and direction is not None and direction >= 55:
                suggested = min(2.0, round(weight + 0.05, 2))
                action = "suggest_small_increase" if suggested > weight else "hold_at_cap"
                reason = "Better comparable forward sMAPE by at least 5% and directional accuracy at least 55%."
            elif peer_smape is not None and smape >= peer_smape * 1.05 and direction is not None and direction < 45:
                suggested = max(0.5, round(weight - 0.05, 2))
                action = "suggest_small_decrease" if suggested < weight else "hold_at_floor"
                reason = "Worse comparable forward sMAPE by at least 5% and directional accuracy below 45%."
            else:
                suggested, action = weight, "hold_mixed_forward_evidence"
                reason = "Comparable forward evidence does not justify changing this engine weight."
            suggestions.append({"engine": engine, "current_weight": weight,
                "suggested_weight": suggested, "action": action, "reason": reason,
                "resolved_samples": total, "directional_samples": directional_samples,
                "comparable_groups": len(rows), "mean_smape_pct": round(smape, 6),
                "mean_directional_accuracy_pct": round(direction, 4) if direction is not None else None})
            proposed["engines"][engine]["weight"] = suggested
            continue
        suggestions.append({"engine": engine, "current_weight": weight,
            "suggested_weight": suggested, "action": action, "reason": reason,
            "resolved_samples": sum(x[2] for x in rows), "comparable_groups": len(rows)})
    return proposed, suggestions
