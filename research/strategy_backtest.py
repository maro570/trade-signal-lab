"""Score the six strategy families the way the engine was scored.

Why this exists: the calibration gate can only say whether the engine has earned the right
to trade. It says nothing about the strategy layer, which is the other half of every
decision. This harness applies the same discipline to both so the two numbers are
comparable - same candles, same non-overlapping three-bar windows, same measured cost per
slot, and the same question: does this clear the cost of trading, by more than chance?

How to reproduce:

    # one file per cell, produced by engine_backtest.py / this script from Exness candles
    export TSL_BT_DIR=/path/to/data          # holds bars_<INSTRUMENT>_<TF>.csv and costs.json
    python research/strategy_backtest.py EURUSD M5 5m forex 3
    python research/score_strategies.py EURUSD:M5:5m

`bars_<INSTRUMENT>_<TF>.csv` is `timestamp,open,high,low,close`, one candle per line, in the
broker's own order. `costs.json` maps `<INSTRUMENT>|<timeframe>` to
`{"median_cost_per_r": ...}`, read from the app's feed cost store.

Nothing here tunes a parameter, chooses a window, or selects the best cell. Every origin in
the series is scored in order, and a strategy's own rules decide whether it has a direction.
"""
import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
from strategy_engine import evaluate_strategies  # noqa: E402

DATA_DIR = os.getenv("TSL_BT_DIR", "/tmp/tsl")


def load_bars(instrument: str, exness_tf: str) -> list[dict]:
    bars = []
    with open(os.path.join(DATA_DIR, f"bars_{instrument}_{exness_tf}.csv"), encoding="utf-8") as handle:
        for line in handle:
            parts = line.strip().split(",")
            if len(parts) != 5:
                continue  # a truncated tail from a capped transfer, not a candle
            try:
                bars.append({"t": int(parts[0]), "o": float(parts[1]), "h": float(parts[2]),
                             "l": float(parts[3]), "c": float(parts[4])})
            except ValueError:
                continue
    bars.sort(key=lambda row: row["t"])
    return bars


def main(argv: list[str]) -> int:
    instrument, exness_tf, frame, market = argv[1], argv[2], argv[3], argv[4]
    step = int(argv[5]) if len(argv) > 5 else 3
    bars = load_bars(instrument, exness_tf)
    out_path = os.path.join(DATA_DIR, f"st_{instrument}_{exness_tf}.jsonl")
    origins = list(range(512, len(bars) - 3, step))
    written = 0
    with open(out_path, "w", encoding="utf-8") as out:
        for origin in origins:
            window = bars[origin - 512:origin]
            candles = [SimpleNamespace(timestamp=bar["t"], open=bar["o"], high=bar["h"],
                                       low=bar["l"], close=bar["c"], volume=0.0)
                       for bar in window]
            try:
                result = evaluate_strategies(candles, frame, market=market)
            except Exception:  # noqa: BLE001 - a slot the engine refuses is not a trade
                continue
            out.write(json.dumps({
                "origin": origin, "ts": bars[origin]["t"], "entry": window[-1]["c"],
                "realised": bars[origin + 2]["c"], "atr": result["atr"],
                "regime": result["market_regime"], "consensus": result["direction"],
                "signals": {item["strategy"]: item["direction"]
                            for item in result["strategy_signals"]},
            }) + "\n")
            written += 1
    print(f"{instrument} {exness_tf}: {len(bars)} bars, {written} scored origins")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
