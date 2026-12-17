"""Conservative engine-weight suggestions from comparable forward-only forecasts."""
from __future__ import annotations
from collections import defaultdict
from typing import Any

# One source of truth: a retired engine must disappear from the learner at the
# same moment it disappears from the ensemble, or a journaled sundial row would
# raise KeyError here instead of being skipped.
from engine_config_store import ENGINE_IDS
from engine_capacity import CAPACITY_ENGINE_IDS


def suggest_engine_weights(records: list[dict[str, Any]], current: dict[str, Any],
                           minimum_samples: int = 30, account_mode: str = "demo") -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if account_mode not in {"demo", "real"}:
        raise ValueError("engine weight learning requires explicit Demo or Real forward evidence")
    if isinstance(minimum_samples, bool) or not isinstance(minimum_samples, int) or minimum_samples < 2:
        raise ValueError("minimum_samples_must_be_at_least_two")
    proposed = {"global": current["global"], "engines": {
        key: dict(value) for key, value in current["engines"].items()
    }}
    comparable: dict[tuple[str, str, int], dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    observed_counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for row in records:
        if not isinstance(row, dict) or row.get("account_mode", "unknown") != account_mode:
            continue
        if row.get("actual_close") is None:
            continue
        model = str(row.get("model", "")).strip().lower()
        if model not in ENGINE_IDS:
            continue
        origin = float(row["origin_close"])
        actual = float(row["actual_close"])
        observed_counts[model][0] += 1
        if abs(actual - origin) > 1e-12:
            observed_counts[model][1] += 1
        key = (str(row.get("symbol", "")).upper(), str(row.get("timeframe", "")),
               int(row.get("horizon_candles", 0)))
        comparable[key][model].append(row)

    # Keep only apples-to-apples market/timeframe/horizon groups with enough
    # resolved forecasts from at least two distinct engines.
    samples: dict[str, list[tuple[float, float | None, int, int]]] = defaultdict(list)
    for group in comparable.values():
        eligible = {
            model: rows for model, rows in group.items()
            if sum(abs(float(row["actual_close"]) - float(row["origin_close"])) > 1e-12
                   for row in rows) >= minimum_samples
        }
        if len(eligible) < 2:
            continue
        for model, rows in eligible.items():
            smape_values = []
            directional_rows = []
            for row in rows:
                forecast = float(row["forecast_close"])
                actual = float(row["actual_close"])
                origin = float(row["origin_close"])
                denominator = abs(forecast) + abs(actual)
                if denominator > 1e-12:
                    smape_values.append(200.0 * abs(forecast - actual) / denominator)
                # A flat realized outcome contains no directional information.
                if abs(actual - origin) > 1e-12:
                    directional_rows.append((forecast - origin) * (actual - origin) > 0)
            smape = sum(smape_values) / len(smape_values) if smape_values else 100.0
            directional = (100.0 * sum(directional_rows) / len(directional_rows)
                           if directional_rows else None)
            samples[model].append((smape, directional, len(rows), len(directional_rows)))

    suggestions = []
    # Only the engines the container can run appear in the saved config, so suggestions
    # are made for those. The approved catalogue is wider than the runnable set.
    for engine in CAPACITY_ENGINE_IDS:
        groups = samples.get(engine, [])
        weight = float(current["engines"][engine]["weight"])
        if not groups:
            action, suggested = "hold_insufficient_comparable_forward_samples", weight
            reason = ("At least two engines need the minimum number of directional forward outcomes "
                      "for the same symbol, timeframe and horizon, with matching account provenance.")
            observed = observed_counts.get(engine, [0, 0])
            suggestions.append({"engine": engine, "current_weight": weight,
                "suggested_weight": suggested, "action": action, "reason": reason,
                "resolved_samples": observed[0], "directional_samples": observed[1], "comparable_groups": 0,
                "mean_smape_pct": None, "mean_directional_accuracy_pct": None})
            continue

        smape = sum(item[0] for item in groups) / len(groups)
        directional_groups = [item for item in groups if item[1] is not None and item[3] > 0]
        directional_samples = sum(item[3] for item in directional_groups)
        direction = (sum(float(item[1]) * item[3] for item in directional_groups) / directional_samples
                     if directional_samples else None)
        total = sum(item[2] for item in groups)
        peers = [values for name, values in samples.items() if name != engine]
        peer_smape = (sum(sum(item[0] for item in values) / len(values) for values in peers) / len(peers)
                      if peers else None)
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
            reason = ("Comparable forward evidence does not justify changing this engine weight; "
                      "flat outcomes are excluded from directional accuracy.")
        suggestions.append({"engine": engine, "current_weight": weight,
            "suggested_weight": suggested, "action": action, "reason": reason,
            "resolved_samples": total, "directional_samples": directional_samples,
            "comparable_groups": len(groups), "mean_smape_pct": round(smape, 6),
            "mean_directional_accuracy_pct": round(direction, 4) if direction is not None else None})
        proposed["engines"][engine]["weight"] = suggested
    return proposed, suggestions
