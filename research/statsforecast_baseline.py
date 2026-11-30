#!/usr/bin/env python3
"""Rolling-origin Naive baseline from StatsForecast; research-only, no live engine."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any


def score_series(actual: list[float], predicted: list[float], origins: list[float]) -> dict[str, Any]:
    if not actual or len(actual) != len(predicted) or len(actual) != len(origins):
        raise ValueError("baseline metric arrays must be non-empty and equal length")
    errors = []
    smapes = []
    correct = 0
    for y, forecast, origin in zip(actual, predicted, origins):
        if not all(math.isfinite(v) and v > 0 for v in (y, forecast, origin)):
            raise ValueError("baseline prices must be finite and positive")
        errors.append(abs(forecast - y))
        denominator = abs(forecast) + abs(y)
        if denominator > 1e-15:
            smapes.append(200.0 * abs(forecast - y) / denominator)
        correct += int((forecast >= origin) == (y >= origin))
    return {
        "samples": len(actual),
        "mae": round(sum(errors) / len(errors), 10),
        "smape_pct": round(sum(smapes) / len(smapes), 6) if smapes else None,
        "directional_accuracy_pct": round(100.0 * correct / len(actual), 4),
    }


def run_cross_validation(input_csv: Path, output_json: Path, freq: str,
                         horizon: int, windows: int) -> dict[str, Any]:
    import pandas as pd
    from statsforecast import StatsForecast
    from statsforecast.models import Naive

    frame = pd.read_csv(input_csv)
    required = {"unique_id", "ds", "y"}
    if not required.issubset(frame.columns):
        raise ValueError("CSV must contain unique_id,ds,y columns")
    frame = frame.loc[:, ["unique_id", "ds", "y"]].copy()
    frame["unique_id"] = frame["unique_id"].astype(str).str.strip()
    frame["ds"] = pd.to_datetime(frame["ds"], utc=True, errors="coerce")
    frame["y"] = pd.to_numeric(frame["y"], errors="coerce")
    if frame[["unique_id", "ds", "y"]].isna().any().any() or (frame["y"] <= 0).any():
        raise ValueError("input contains missing timestamps/series IDs or non-positive prices")
    if frame["unique_id"].eq("").any() or frame.duplicated(["unique_id", "ds"]).any():
        raise ValueError("empty series IDs or duplicate timestamps are not allowed")
    frame = frame.sort_values(["unique_id", "ds"]).reset_index(drop=True)
    counts = frame.groupby("unique_id").size()
    minimum = 30 + horizon * windows
    if (counts < minimum).any():
        raise ValueError(f"each series requires at least {minimum} rows for this CV configuration")

    sf = StatsForecast(models=[Naive()], freq=freq, n_jobs=1)
    cv = sf.cross_validation(df=frame, h=horizon, n_windows=windows, step_size=horizon)
    origins = {
        (str(row.unique_id), pd.Timestamp(row.ds)): float(row.y)
        for row in frame.itertuples(index=False)
    }
    series_reports = []
    for unique_id, group in cv.groupby("unique_id"):
        actuals = [float(value) for value in group["y"].tolist()]
        predictions = [float(value) for value in group["Naive"].tolist()]
        origin_values = []
        for row in group.itertuples(index=False):
            cutoff = pd.Timestamp(row.cutoff)
            key = (str(unique_id), cutoff)
            if key not in origins:
                raise ValueError("StatsForecast cutoff does not match a source candle")
            origin_values.append(origins[key])
        series_reports.append({
            "unique_id": str(unique_id),
            "metrics": score_series(actuals, predictions, origin_values),
        })
    report = {
        "schema_version": 1,
        "baseline": "StatsForecast.Naive",
        "frequency": freq,
        "horizon": horizon,
        "rolling_windows": windows,
        "series": series_reports,
        "production_engine_added": False,
        "production_weights_changed": False,
        "orders_sent": False,
        "warning": "Use only as a matched baseline with the same instrument, timeframe, data source, forecast horizon and costs. This is not a ninth production engine.",
    }
    output_json.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_json.with_suffix(output_json.suffix + ".tmp")
    temporary.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(output_json)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--freq", required=True, help="Pandas frequency, e.g. 1min, 5min, 15min, h")
    parser.add_argument("--horizon", type=int, default=1)
    parser.add_argument("--windows", type=int, default=5)
    args = parser.parse_args()
    if not 1 <= args.horizon <= 12 or not 2 <= args.windows <= 20:
        parser.error("horizon must be 1..12 and windows must be 2..20")
    report = run_cross_validation(args.input, args.output, args.freq, args.horizon, args.windows)
    print(json.dumps({"baseline": report["baseline"], "series_count": len(report["series"])}, sort_keys=True))
    print(f"Report written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
