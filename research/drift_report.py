#!/usr/bin/env python3
"""Compare sanitized forecast-error samples with Evidently in an isolated worker."""
from __future__ import annotations

import argparse
from pathlib import Path

REQUIRED = ("absolute_error", "smape_pct", "direction_correct")


def _load(path: Path):
    import pandas as pd

    frame = pd.read_csv(path)
    missing = sorted(set(REQUIRED) - set(frame.columns))
    if missing:
        raise ValueError("missing drift columns: " + ",".join(missing))
    if len(frame) < 30:
        raise ValueError("each reference/current sample must contain at least 30 matured forecasts")
    frame = frame.loc[:, list(REQUIRED)].copy()
    for column in ("absolute_error", "smape_pct", "direction_correct"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna()
    if len(frame) < 30:
        raise ValueError("fewer than 30 valid rows remain after cleaning")
    if (frame["absolute_error"] < 0).any() or (frame["smape_pct"] < 0).any():
        raise ValueError("error metrics cannot be negative")
    if not frame["direction_correct"].isin([0, 1]).all():
        raise ValueError("direction_correct must contain only 0 or 1")
    return frame


def create_report(reference_path: Path, current_path: Path, output_path: Path) -> None:
    from evidently import Report
    from evidently.presets import DataDriftPreset

    reference = _load(reference_path)
    current = _load(current_path)
    report = Report(metrics=[DataDriftPreset()])
    result = report.run(reference_data=reference, current_data=current)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result.save_html(str(output_path))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--current", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    create_report(args.reference, args.current, args.output)
    print(f"Drift report written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
