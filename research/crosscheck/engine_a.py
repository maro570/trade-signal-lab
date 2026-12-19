"""Engine A: the project's own backtester, run through its own code path.

This script adds nothing to the strategy logic. It calls backend/strategy_engine.py's
evaluate_strategies exactly as backend/historical_validation.py's walk_forward_evaluate
does (expanding history, one trade per signal on the next bar, open to close), records a
canonical trade ledger and a per-bar signal record, and then runs walk_forward_evaluate
itself so the ledger can be checked against the project's published function.

The point of exporting signals as well as trades is that a disagreement can then be
attributed: a signal difference is a rules/transcription difference, while identical
signals with different trades is an execution/accounting difference.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from historical_validation import walk_forward_evaluate  # noqa: E402
from strategy_engine import STRATEGIES, evaluate_strategies  # noqa: E402


def load_rows(path: Path) -> list[dict]:
    import csv
    rows = []
    with path.open(encoding="utf-8") as stream:
        for record in csv.DictReader(stream):
            rows.append({
                "timestamp": int(record["timestamp"]),
                "open": float(record["open"]), "high": float(record["high"]),
                "low": float(record["low"]), "close": float(record["close"]),
                "volume": float(record["volume"]),
            })
    return rows


def run(symbol: str, market: str, timeframe: str, split_ratio: float,
        config_path: Path, data_path: Path, cost_bps: float) -> dict:
    rows = load_rows(data_path)
    config = json.loads(config_path.read_text())
    stamps = [row["timestamp"] for row in rows]
    split = int(len(rows) * split_ratio)

    signals: dict[str, list[int]] = {key: [] for key in STRATEGIES}
    trades: list[dict] = []
    for index in range(split, len(rows)):
        report = evaluate_strategies(rows[:index], timeframe, config=config, market=market)
        bar = rows[index]
        for signal in report["strategy_signals"]:
            key = signal["strategy"]
            direction = signal["direction"]
            code = 1 if direction == "BUY" else -1 if direction == "SELL" else 0
            signals[key].append(code)
            if code == 0:
                continue
            gross = (bar["close"] / bar["open"] - 1.0) * 10000.0
            if code == -1:
                gross = -gross
            trades.append({
                "symbol": symbol, "strategy": key, "entry_timestamp": bar["timestamp"],
                "direction": code, "entry_price": bar["open"], "exit_price": bar["close"],
                "gross_bps": gross,
            })

    check = walk_forward_evaluate(rows, symbol, timeframe, market=market, split_ratio=split_ratio,
                                  round_trip_cost_bps=cost_bps, strategy_config=config)
    published = {row["strategy_key"]: {"closed_trades": row["closed_trades"],
                                       "expectancy_bps": row["expectancy_bps"],
                                       "net_pnl_bps": row["net_pnl_bps"]} for row in check["results"]}
    ledger = {}
    for key in STRATEGIES:
        values = [t["gross_bps"] - cost_bps for t in trades if t["strategy"] == key]
        ledger[key] = {"closed_trades": len(values),
                       "expectancy_bps": round(sum(values) / len(values), 6) if values else None,
                       "net_pnl_bps": round(sum(values), 6)}
    disagreement = {key: {"ledger": ledger[key], "published": published[key]}
                    for key in STRATEGIES if ledger[key] != published[key]}

    return {
        "engine": "A_project_historical_validation",
        "symbol": symbol, "market": market, "timeframe": timeframe,
        "split_ratio": split_ratio, "split_index": split, "bars": len(rows),
        "data_path": str(data_path.relative_to(HERE)),
        "data_sha256": hashlib.sha256(data_path.read_bytes()).hexdigest(),
        "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
        "cost_bps_used_for_published_check": cost_bps,
        "out_of_sample_bars": len(rows) - split,
        "signal_timestamps": stamps[split:],
        "signals": signals,
        "trades": trades,
        "published_function_check": {
            "walk_forward_validation": check["validation"],
            "agrees_with_ledger": not disagreement,
            "disagreements": disagreement,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--market", required=True)
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--split-ratio", type=float, default=0.6)
    parser.add_argument("--config", default=str(HERE / "frozen_config.json"))
    parser.add_argument("--data-dir", default=str(HERE / "data"))
    parser.add_argument("--cost-bps", type=float, required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    payload = run(args.symbol, args.market, args.timeframe, args.split_ratio,
                  Path(args.config), Path(args.data_dir) / f"{args.symbol}_{args.timeframe}.csv",
                  args.cost_bps)
    Path(args.out).write_text(json.dumps(payload) + "\n")
    print(args.symbol, "trades", len(payload["trades"]),
          "published_check_agrees", payload["published_function_check"]["agrees_with_ledger"])


if __name__ == "__main__":
    main()
