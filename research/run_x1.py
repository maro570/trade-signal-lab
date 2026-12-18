#!/usr/bin/env python3
"""One command: check the inputs, fetch the public series, run the four arms.

    python3 research/run_x1.py                       # full run, defaults below
    python3 research/run_x1.py --preflight-only      # inputs only, seconds, no modelling
    python3 research/run_x1.py --skip-fetch          # reuse what is already on disk

Defaults assume the server layout: the bench panel at
/app/data/bench/table/panel.csv and the external files at /app/data/x1.

The preflight exists because a run that fails on the third try usually failed on an
input nobody checked: a shallow panel, a missing metal, empty engine cells, a stale
external file, or a frame string that does not match. It reports all of them before
any modelling starts and refuses to run on a FAIL.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import external_features_x1 as x1  # noqa: E402
import fetch_events_history  # noqa: E402
import fetch_external_x1  # noqa: E402

REQUIRED_COLUMNS = ["series", "frame", "origin_ts", "origin_close", "actual_close", "has_outcome"]
FRAMES = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400}


def _panel_rows(path: Path) -> list[dict]:
    return x1.read_rows(path)


def preflight(panel: Path, data: Path, series_list: list[str], frame: str,
              min_origins: int, events: Path | None = None) -> list[tuple[str, str, str]]:
    checks: list[tuple[str, str, str]] = []

    def add(level: str, name: str, detail: str) -> None:
        checks.append((level, name, detail))

    if not panel.is_file():
        add("FAIL", "panel", f"{panel} does not exist")
        return checks
    rows = _panel_rows(panel)
    if not rows:
        add("FAIL", "panel", "no rows")
        return checks
    header = list(rows[0].keys())
    missing = [name for name in REQUIRED_COLUMNS if name not in header]
    add("FAIL" if missing else "PASS", "columns",
        f"missing {missing}" if missing else f"{len(header)} columns")

    engines = [name[:-len("_forecast")] for name in header if name.endswith("_forecast")]
    add("PASS" if engines else "FAIL", "engines", f"{len(engines)} forecast columns")

    sample = str(rows[0]["origin_ts"])
    units = "milliseconds" if len(sample) >= 13 else "seconds"
    add("PASS" if units == "seconds" else "WARN", "origin_ts units",
        f"{units} (first value {sample})")

    frames = sorted({x1.normalise_frame(row.get("frame")) for row in rows})
    add("PASS" if x1.normalise_frame(frame) in frames else "FAIL", "frame",
        f"asked {frame}, panel has {frames}")

    for name in series_list:
        subset = [row for row in rows
                  if x1.series_matches(row.get("series"), name, frame)
                  and x1.normalise_frame(row.get("frame")) == x1.normalise_frame(frame)]
        if not subset:
            add("FAIL", f"series {name}", "absent at this frame")
            continue
        stamps = sorted(x1.parse_ts(row["origin_ts"]) for row in subset)
        span_days = round((stamps[-1] - stamps[0]) / 86400.0, 1)
        complete = sum(1 for row in subset
                       if all(row.get(f"{engine}_forecast") not in (None, "") for engine in engines))
        gaps = [b - a for a, b in zip(stamps, stamps[1:]) if b - a > 1.5 * FRAMES.get(frame, 14400)
                and (b - a) < 6 * 86400]
        duplicates = len(stamps) - len(set(stamps))
        level = "PASS" if len(subset) >= min_origins and complete >= min_origins else "FAIL"
        add(level, f"series {name}",
            f"{len(subset)} origins over {span_days}d, {complete} with all {len(engines)} engines, "
            f"{len(gaps)} mid-week gaps, {duplicates} duplicates")
        has_spread = "origin_spread" in header and any(row.get("origin_spread") for row in subset[:200])
        has_volume = "origin_volume" in header and any(row.get("origin_volume") for row in subset[:200])
        add("PASS" if has_spread and has_volume else "WARN", f"series {name} microstructure",
            f"spread={'yes' if has_spread else 'no'} volume={'yes' if has_volume else 'no'}")

    if events is not None:
        if not events.is_file():
            add("FAIL", "events (used)", f"{events} is missing - the event group would run flat")
        else:
            rows_events = x1.read_rows(events)
            stamps = [x1.parse_ts(row["ts"]) for row in rows_events if row.get("ts")]
            span = (f"{rows_events[0]['ts'][:10]} to {rows_events[-1]['ts'][:10]}"
                    if rows_events else "empty")
            add("PASS" if len(stamps) >= 20 else "WARN", "events (used)",
                f"{len(rows_events)} rows, {span}")

    for name in ("vix.csv", "us2y.csv", "ea2y.csv", "events.csv"):
        path = data / name
        if not path.is_file():
            add("WARN", name, "missing, that group runs flat")
            continue
        rows_series = x1.read_rows(path)
        last = str(rows_series[-1].get("date") or rows_series[-1].get("ts") or "")[:10] if rows_series else ""
        add("PASS" if rows_series else "WARN", name, f"{len(rows_series)} rows, last {last}")
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", type=Path,
                        default=Path("/app/data/bench/deep/table/panel.csv"))
    parser.add_argument("--data", type=Path, default=Path("/app/data/bench/deep/external"))
    parser.add_argument("--events", type=Path, default=HERE / "data" / "fomc_decisions.csv")
    parser.add_argument("--series", default="EURUSD,XAUUSD,XAGUSD")
    parser.add_argument("--frame", default="4h")
    parser.add_argument("--min-origins", type=int, default=3000)
    parser.add_argument("--train-months", type=int, default=12)
    parser.add_argument("--cost-bps", type=float, default=1.2)
    parser.add_argument("--fetch", action="store_true",
                        help="pull the public series again instead of using the files beside the panel")
    parser.add_argument("--print-json", action="store_true",
                        help="print the whole report as JSON so nothing is lost in a relay")
    parser.add_argument("--target", choices=["direction", "magnitude", "both"], default="both")
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--out", type=Path, default=Path("x1_report.json"))
    args = parser.parse_args()
    series_list = [name.strip() for name in args.series.split(",") if name.strip()]

    checks = preflight(args.panel, args.data, series_list, args.frame, args.min_origins,
                       args.events)
    width = max(len(name) for _, name, _ in checks)
    for level, name, detail in checks:
        print(f"{level:4s}  {name:<{width}s}  {detail}")
    failed = [name for level, name, _ in checks if level == "FAIL"]
    if failed:
        print(f"\nrefusing to run: {len(failed)} failing check(s): {', '.join(failed)}")
        return 2
    if args.preflight_only:
        return 0

    if args.fetch:
        args.data.mkdir(parents=True, exist_ok=True)
        print("\nfetching public series")
        steps = (
            ("vix   ", lambda: fetch_external_x1.fetch_vix(args.data)),
            ("us2y  ", lambda: fetch_external_x1.fetch_treasury(args.data, list(range(2015, 2027)))),
            ("ea2y  ", lambda: fetch_external_x1.fetch_ecb(args.data, "2015-01-01")),
            ("events", lambda: fetch_events_history.build(args.data, 2019)),
        )
        for label, step in steps:
            try:
                print(f"  {label} ", step(), "rows")
            except Exception as error:  # a slow publisher must not stop the run
                print(f"  {label}  failed: {type(error).__name__}: {error} (that group runs flat)")

    reports = {}
    for name in series_list:
        report = x1.run_pipeline(args.data, cost_bps=args.cost_bps, panel_path=args.panel,
                                 series=name, frame=args.frame,
                                 cross_series=["XAUUSD", "XAGUSD"],
                                 train_months=args.train_months, keep_bets=True,
                                 target_mode="direction" if args.target != "magnitude" else "magnitude",
                                 events_path=args.events)
        if args.target == "both":
            report["magnitude"] = x1.run_pipeline(
                args.data, cost_bps=args.cost_bps, panel_path=args.panel, series=name,
                frame=args.frame, cross_series=["XAUUSD", "XAGUSD"],
                train_months=args.train_months, target_mode="magnitude",
                events_path=args.events)
        reports[name] = report
        verdict = report["verdict"]
        d = report["arms"]["D_both"].get("accuracy_pct")
        a = report["arms"]["A_equal_weight_engines"].get("accuracy_pct")
        print(f"\n{name} {args.frame}: {report['bars']} origins, {report['engine_complete_rows']} complete, "
              f"{len(report['engines_used'])} engines, dropped {report['features_dropped'] or 'none'}")
        print(f"  direction: A {a}  D {d}  -> {verdict['decision']}")
        if "magnitude" in report:
            mag = report["magnitude"]["arms"].get("D_both", {})
            print(f"  magnitude: D rank IC {mag.get('rank_ic')} (t {mag.get('rank_ic_t')}), "
                  f"R2 vs constant {mag.get('r2_vs_constant')} -> {report['magnitude']['verdict']['decision']}")
        if verdict.get("reason"):
            print(f"  {verdict['reason']}")
    pooled = x1.pool_bets(list(reports.values()))
    if pooled.get("bars"):
        bets = pooled["bars"]
        se = 50.0 / max(1.0, bets ** 0.5)
        print(f"\npooled across {len(series_list)} series: {bets} bets, "
              f"{pooled['accuracy_pct']}% ({pooled['accuracy_ci95'][0]}-{pooled['accuracy_ci95'][1]}), "
              f"smallest gain this sample can see at 95%: {round(1.96 * se, 1)} points")
        print("  pooled series share calendar days, so the interval is optimistic")
    serialisable = {name: {key: value for key, value in report.items() if key != "bets"}
                    for name, report in reports.items()}
    payload = json.dumps(serialisable, indent=2)
    args.out.write_text(payload, encoding="utf-8")
    print(f"\nwrote {args.out}")
    if args.print_json:
        print("\n----8<---- report json ----8<----")
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
