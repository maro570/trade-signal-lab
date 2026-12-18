"""Per-class no-change comparison, pooled across instruments, with a Holm correction.

The question is the one the 20-instrument table asked, asked of the classes it never touched: does
any engine beat assuming the price does not move? Pooled per class, so the rate rests on every
origin in the class rather than on one instrument, and corrected across the number of classes
tested, so a class that happens to look good is judged against how many chances it had.

Honest about what is in it: the report names the engines present and says which are outstanding, so
a six-engine rate is never read as the final seven-engine one.

Usage:
    python3 research/class_table_report.py [--engines a,b,c] [--horizon 3]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics
from pathlib import Path

BENCH = Path("/app/data/bench")
SERIES = BENCH / "classes_series"
TABLE = BENCH / "classes_table"


def load_bars(path: Path) -> dict[int, dict]:
    bars = {}
    with path.open(newline="") as sink:
        for row in csv.DictReader(sink):
            bars[int(row["timestamp"])] = {"close": float(row["close"])}
    return bars


def load_cells(path: Path) -> dict[str, dict[int, float]]:
    """{series: {origin_ts: forecast}} for one engine's file."""
    out: dict[str, dict[int, float]] = {}
    if not path.exists():
        return out
    with path.open() as sink:
        for line in sink:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("kind") != "cell":
                continue
            series = str(row.get("series") or "")
            if not series:
                continue
            try:
                out.setdefault(series, {})[int(row["origin_ts"])] = float(row["forecast"])
            except (KeyError, TypeError, ValueError):
                continue
    return out


def class_symbols(summary: dict, klass: str) -> list[str]:
    return sorted(s for s, info in summary.get("instruments", {}).items()
                  if info.get("class") == klass)


def paired_stats(diffs: list[float], base: list[float]) -> dict:
    """Scale-free paired comparison of forecast error against no-change error.

    Raw price-unit differences cannot be pooled across instruments: BTC moves in thousands and
    EURUSD in hundredths, so the pooled mean would be a statement about BTC. Each cell contributes
    the log ratio of its own error to the no-change error, which is scale-free, and the mean of
    those is the log of the geometric mean error ratio: 0 means no difference, positive means the
    forecast is worse.
    """
    logs = []
    for diff, baseline in zip(diffs, base):
        forecast_error = baseline + diff
        if forecast_error > 0 and baseline > 0:
            logs.append(math.log(forecast_error / baseline))
    n = len(logs)
    if n < 2:
        return {"n": n}
    mean = statistics.mean(logs)
    se = statistics.pstdev(logs) / math.sqrt(n)
    return {"n": n, "mean_log_ratio": round(mean, 6), "se": round(se, 6),
            "t": round(mean / se, 2) if se else None,
            "error_ratio_vs_nochange": round(math.exp(mean), 4),
            "pct_worse_than_nochange": round(100 * (math.exp(mean) - 1), 3)}


def holm(pvalues: list[tuple[str, float]]) -> dict[str, float]:
    """Holm-adjusted p-values over the classes tested."""
    ordered = sorted(pvalues, key=lambda item: item[1])
    m = len(ordered)
    adjusted: dict[str, float] = {}
    running = 0.0
    for index, (name, p) in enumerate(ordered):
        value = min(1.0, (m - index) * p)
        running = max(running, value)
        adjusted[name] = round(running, 6)
    return adjusted


def normal_two_sided_p(t: float | None) -> float:
    if t is None:
        return 1.0
    # Normal approximation: exact enough at these sample sizes, and stated as such.
    return math.erfc(abs(t) / math.sqrt(2))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--horizon", type=int, default=3)
    parser.add_argument("--engines", default="", help="comma list; default every file present")
    args = parser.parse_args()

    summary = json.load(open(SERIES / "class_export_summary.json"))
    present = sorted({p.name.split("__", 1)[1][:-6] for p in TABLE.glob("*__*.jsonl")})
    engines = [e for e in (args.engines.split(",") if args.engines else present) if e]

    classes = {}
    for klass in sorted(summary.get("classes", {})):
        symbols = [s for s in class_symbols(summary, klass) if (SERIES / f"{s}_4h.csv").exists()]
        if not symbols:
            continue
        per_engine: dict[str, dict[str, list[float]]] = {}
        instruments_used = 0
        for symbol in symbols:
            bars = load_bars(SERIES / f"{symbol}_4h.csv")
            stamps = sorted(bars)
            index_of = {ts: i for i, ts in enumerate(stamps)}
            used = False
            for engine in engines:
                cells = load_cells(TABLE / f"{klass}__{engine}.jsonl").get(f"{symbol}_4h", {})
                for ts, forecast in cells.items():
                    i = index_of.get(ts)
                    if i is None or i + args.horizon >= len(stamps):
                        continue
                    origin = bars[ts]["close"]
                    actual = bars[stamps[i + args.horizon]]["close"]
                    diff = abs(forecast - actual) - abs(origin - actual)
                    store = per_engine.setdefault(engine, {"diff": [], "base": []})
                    store["diff"].append(diff)
                    store["base"].append(abs(origin - actual))
                    used = True
            instruments_used += 1 if used else 0
        if not per_engine:
            continue
        classes[klass] = {
            "instruments": instruments_used,
            "engines": {engine: paired_stats(v["diff"], v["base"])
                        for engine, v in sorted(per_engine.items())},
        }

    # Pool every engine's cells in a class into one class-level test, and correct across classes.
    pooled = {}
    for klass, info in classes.items():
        diffs, base = [], []
        for engine in engines:
            cells = load_cells(TABLE / f"{klass}__{engine}.jsonl")
            for series, forecasts in cells.items():
                symbol = series.split("_")[0]
                path = SERIES / f"{symbol}_4h.csv"
                if not path.exists():
                    continue
                bars = load_bars(path)
                stamps = sorted(bars)
                index_of = {ts: i for i, ts in enumerate(stamps)}
                for ts, forecast in forecasts.items():
                    i = index_of.get(ts)
                    if i is None or i + args.horizon >= len(stamps):
                        continue
                    origin = bars[ts]["close"]
                    actual = bars[stamps[i + args.horizon]]["close"]
                    diffs.append(abs(forecast - actual) - abs(origin - actual))
                    base.append(abs(origin - actual))
        stats = paired_stats(diffs, base)
        stats["tests"] = len(diffs)
        stats["p"] = normal_two_sided_p(stats.get("t"))
        pooled[klass] = stats

    adjusted = holm([(k, v.get("p", 1.0)) for k, v in pooled.items() if v.get("n", 0) >= 2])
    for klass, value in adjusted.items():
        pooled[klass]["p_holm"] = value

    report = {
        "engines_included": engines,
        "engines_outstanding": [e for e in ("granite_ttm_r2", "toto_2_4m", "toto_2_22m",
                                            "chronos_bolt_tiny", "chronos_2", "tirex",
                                            "flowstate_r1") if e not in engines],
        "horizon_bars": args.horizon,
        "classes_tested": len(pooled),
        "correction": "Holm across the classes tested",
        "share_cfds": ("untestable on this broker's history route: every candle read returns 404"),
        "daily_breaks": ("described from the preflight gap analysis, not from the broker's "
                         "metadata: the conditions block carries only week start and week end"),
        "per_class": pooled,
        "per_class_per_engine": {k: v["engines"] for k, v in classes.items()},
        "instruments_per_class": {k: v["instruments"] for k, v in classes.items()},
        "note": ("mean_diff is how much worse each forecast's absolute error is than assuming no "
                 "change, in price units; pct_of_nochange_mae expresses it as a share of the "
                 "no-change error. Positive means worse than no change."),
    }
    print(json.dumps(report, indent=1))
    out = TABLE / "class_report.json"
    out.write_text(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
