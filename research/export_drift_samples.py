#!/usr/bin/env python3
"""Export one account- and model-scoped set of matured forecast errors for drift review."""
from __future__ import annotations
import argparse, csv, math, re
from pathlib import Path
from typing import Any, Iterable

FIELDS = ("account_mode", "symbol", "timeframe", "horizon_candles", "market_regime",
          "model", "target_timestamp", "absolute_error", "smape_pct", "direction_correct")

def _model_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")

def export_samples(rows: Iterable[dict[str, Any]], *, account_mode: str, symbol: str,
                   timeframe: str, horizon_candles: int, market_regime: str, model: str,
                   start_ts: int, end_ts: int) -> list[dict[str, Any]]:
    """Filter one exact Demo/Real cohort and a half-open target-time interval."""
    if account_mode not in {"demo", "real"}:
        raise ValueError("account_mode_must_be_demo_or_real")
    if timeframe not in {"1m", "5m", "15m", "30m", "1h", "4h"}:
        raise ValueError("unsupported_timeframe")
    if isinstance(horizon_candles, bool) or not isinstance(horizon_candles, int) or horizon_candles < 1:
        raise ValueError("horizon_candles_must_be_positive")
    if isinstance(start_ts, bool) or isinstance(end_ts, bool) or end_ts <= start_ts:
        raise ValueError("end_ts_must_follow_start_ts")
    symbol_key, regime_key, model_key = symbol.strip().upper(), market_regime.strip().lower(), _model_key(model)
    if not symbol_key or not regime_key or not model_key:
        raise ValueError("symbol_regime_and_model_are_required")
    output = []
    for row in rows:
        if row.get("ensemble_complete") not in (1, True) or row.get("account_mode") != account_mode:
            continue
        if str(row.get("symbol", "")).strip().upper() != symbol_key or str(row.get("timeframe", "")).strip() != timeframe:
            continue
        try:
            if int(row.get("horizon_candles")) != horizon_candles:
                continue
            target = int(row.get("target_timestamp") or row.get("resolved_at") or 0)
            origin, forecast, actual = float(row.get("origin_close")), float(row.get("forecast_close")), float(row.get("actual_close"))
        except (TypeError, ValueError):
            continue
        if str(row.get("market_regime", "unknown")).strip().lower() != regime_key:
            continue
        if _model_key(row.get("model")) != model_key or not start_ts <= target < end_ts:
            continue
        if not all(math.isfinite(value) and value > 0 for value in (origin, forecast, actual)):
            continue
        denominator = abs(actual) + abs(forecast)
        smape = 0.0 if denominator == 0 else 200.0 * abs(forecast - actual) / denominator
        forecast_move, actual_move = forecast - origin, actual - origin
        direction_correct = int(forecast_move != 0 and actual_move != 0 and
                                (forecast_move > 0) == (actual_move > 0))
        output.append({
            "account_mode": account_mode, "symbol": symbol_key, "timeframe": timeframe,
            "horizon_candles": horizon_candles, "market_regime": regime_key, "model": model_key,
            "target_timestamp": target, "absolute_error": abs(forecast - actual),
            "smape_pct": smape, "direction_correct": direction_correct,
        })
    output.sort(key=lambda item: item["target_timestamp"])
    if len(output) < 30:
        raise ValueError("at_least_30_matured_rows_required_for_this_exact_cohort_window")
    return output

def write_csv(rows: list[dict[str, Any]], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    with temporary.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(output)

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--account-mode", choices=("demo", "real"), required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--timeframe", choices=("1m", "5m", "15m", "30m", "1h", "4h"), required=True)
    parser.add_argument("--horizon-candles", type=int, required=True)
    parser.add_argument("--market-regime", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--start-ts", type=int, required=True, help="Inclusive UTC target timestamp")
    parser.add_argument("--end-ts", type=int, required=True, help="Exclusive UTC target timestamp")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if __package__:
        from .forecast_benchmark import _read_rows
    else:
        from forecast_benchmark import _read_rows
    selected = export_samples(_read_rows(args.db), account_mode=args.account_mode,
        symbol=args.symbol, timeframe=args.timeframe, horizon_candles=args.horizon_candles,
        market_regime=args.market_regime, model=args.model, start_ts=args.start_ts, end_ts=args.end_ts)
    write_csv(selected, args.output)
    print(f"Exported {len(selected)} matured {args.account_mode} forecast rows to {args.output}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
