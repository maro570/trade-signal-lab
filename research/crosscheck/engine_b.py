"""Engine B: the same rules and the same trades, rebuilt in vectorbt.

Independence: this path shares no code with backend/strategy_engine.py or
backend/historical_validation.py. The rules are re-expressed as arrays in
rules_vector.py and the portfolio, fills, fees and trade records come from vectorbt.

Mapping of the accounting model:
  * A signal formed on bar i-1 is acted on at bar i.
  * The trade is entry at bar i's open and exit at bar i's close. vectorbt's bar model
    closes positions at bar close, so each bar is represented as two ticks: the bar's
    open and the bar's close. This reproduces the accounting convention exactly; it does
    not model intrabar fills and is not claimed to.
  * Market orders only, one unit per trade, no leverage, no pyramiding, no slippage.
  * Fees: the frozen round-trip cost is split evenly across the two fills, so a round
    trip pays the same number of basis points in both engines. vectorbt charges a
    percentage of notional at each fill, so its total cost differs from a fixed bps
    charge by the exit/entry price ratio; both quantities are exported so the difference
    is measured rather than assumed away.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import vectorbt as vbt

import rules_vector as rv

HERE = Path(__file__).resolve().parent


def build_index(stamps: np.ndarray) -> pd.DatetimeIndex:
    base = pd.to_datetime(stamps, unit="s", utc=True).to_numpy()
    return pd.DatetimeIndex(np.repeat(base, 2)) + pd.to_timedelta(np.tile([0, 1], len(stamps)), unit="s")


def run(symbol: str, market: str, timeframe: str, split_ratio: float, cost_levels: list[float],
        config_path: Path, data_path: Path) -> dict:
    frame = pd.read_csv(data_path)
    config = json.loads(config_path.read_text())
    signals = rv.compute_signals(frame, timeframe, market, config)
    n = len(frame)
    split = int(n * split_ratio)
    stamps = frame["timestamp"].to_numpy()
    open_prices = frame["open"].to_numpy(dtype=float)
    close_prices = frame["close"].to_numpy(dtype=float)

    prices = np.empty(2 * n)
    prices[0::2] = open_prices
    prices[1::2] = close_prices
    index = build_index(stamps)
    price_series = pd.Series(prices, index=index)

    per_level: dict[str, dict[str, list[dict]]] = {}
    for level in cost_levels:
        fee = (level / 2.0) / 10000.0
        per_level[str(level)] = {}
        for key in rv.STRATEGIES:
            codes = signals[key]
            long_entries = np.zeros(2 * n, dtype=bool)
            long_exits = np.zeros(2 * n, dtype=bool)
            short_entries = np.zeros(2 * n, dtype=bool)
            short_exits = np.zeros(2 * n, dtype=bool)
            for bar in range(split, n):
                code = int(codes[bar - 1])
                if code == rv.BUY:
                    long_entries[2 * bar] = True
                    long_exits[2 * bar + 1] = True
                elif code == rv.SELL:
                    short_entries[2 * bar] = True
                    short_exits[2 * bar + 1] = True
            trades: list[dict] = []
            if long_entries.any() or short_entries.any():
                portfolio = vbt.Portfolio.from_signals(
                    close=price_series, entries=long_entries, exits=long_exits,
                    short_entries=short_entries, short_exits=short_exits,
                    price=price_series, size=1.0, size_type="amount",
                    init_cash=1_000_000_000.0, fees=fee, slippage=0.0, freq=None,
                )
                records = portfolio.trades.records_readable
                for _, row in records.iterrows():
                    entry_tick = index.get_loc(row["Entry Timestamp"])
                    exit_tick = index.get_loc(row["Exit Timestamp"])
                    entry_bar = int(entry_tick // 2)
                    exit_bar = int(exit_tick // 2)
                    direction = 1 if str(row["Direction"]).lower().startswith("long") else -1
                    entry_price = float(row["Avg Entry Price"])
                    exit_price = float(row["Avg Exit Price"])
                    size = float(row["Size"])
                    entry_fee = float(row["Entry Fees"])
                    exit_fee = float(row["Exit Fees"])
                    gross = direction * (exit_price / entry_price - 1.0) * 10000.0
                    fee_bps = (entry_fee + exit_fee) / (entry_price * abs(size)) * 10000.0
                    trades.append({
                        "symbol": symbol, "strategy": key,
                        "entry_timestamp": int(stamps[entry_bar]),
                        "exit_timestamp": int(stamps[exit_bar]),
                        "direction": direction,
                        "entry_price": entry_price, "exit_price": exit_price,
                        "gross_bps": gross,
                        "fee_bps_vectorbt": fee_bps,
                        "net_bps_vectorbt": gross - fee_bps,
                        "vectorbt_return_bps": float(row["Return"]) * 10000.0,
                        "status": str(row["Status"]),
                    })
            per_level[str(level)][key] = trades

    return {
        "engine": "B_vectorbt",
        "vectorbt_version": vbt.__version__,
        "symbol": symbol, "market": market, "timeframe": timeframe,
        "split_ratio": split_ratio, "split_index": split, "bars": n,
        "data_path": str(data_path.relative_to(HERE)),
        "data_sha256": hashlib.sha256(data_path.read_bytes()).hexdigest(),
        "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
        "out_of_sample_bars": n - split,
        "signal_timestamps": [int(x) for x in stamps[split:]],
        "signals": {key: [int(x) for x in signals[key][split - 1: n - 1]] for key in rv.STRATEGIES},
        "cost_levels": [str(x) for x in cost_levels],
        "trades_by_cost": per_level,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--market", required=True)
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--split-ratio", type=float, default=0.6)
    parser.add_argument("--config", default=str(HERE / "frozen_config.json"))
    parser.add_argument("--data-dir", default=str(HERE / "data"))
    parser.add_argument("--cost-levels", required=True, help="comma separated bps levels")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    levels = [float(x) for x in args.cost_levels.split(",")]
    payload = run(args.symbol, args.market, args.timeframe, args.split_ratio, levels,
                  Path(args.config), Path(args.data_dir) / f"{args.symbol}_{args.timeframe}.csv")
    Path(args.out).write_text(json.dumps(payload) + "\n")
    counts = {level: sum(len(v) for v in per_level.values()) for level, per_level in payload["trades_by_cost"].items()}
    print(args.symbol, "vectorbt", payload["vectorbt_version"], "trades per cost level", counts)


if __name__ == "__main__":
    main()
