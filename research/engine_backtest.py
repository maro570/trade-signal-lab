"""Score the forecast engine on real candles, the same way the strategies are scored.

512 bars of history, a three-bar horizon, non-overlapping windows, and the realised close
at the end of the horizon. One JSONL row per scored forecast so a long run can be chunked
and resumed, and so every number in a report can be traced back to the rows behind it.

    export TSL_BT_DIR=/path/to/data
    export TSL_ENGINE_CHECKPOINT=/path/to/chronos-3-mini
    python research/engine_backtest.py EURUSD M5 5m 3 0 200   # instrument tf frame step start limit

`score_engine.py` turns the JSONL into the per-cell table.
"""
import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
DATA_DIR = os.getenv("TSL_BT_DIR", "/tmp/tsl")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import torch  # noqa: E402
torch.set_num_threads(1)
import chronos3_research  # noqa: E402


def atr(rows: list[dict], period: int = 14) -> float | None:
    """The same 1.5-ATR stop the strategy layer places, as a price distance."""
    true_ranges = []
    for index in range(1, len(rows)):
        high, low, previous_close = rows[index]["h"], rows[index]["l"], rows[index - 1]["c"]
        true_ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
    if len(true_ranges) < period:
        return None
    return sum(true_ranges[-period:]) / period


def load_bars(instrument: str, exness_tf: str) -> list[dict]:
    bars = []
    with open(os.path.join(DATA_DIR, f"bars_{instrument}_{exness_tf}.csv"), encoding="utf-8") as handle:
        for line in handle:
            parts = line.strip().split(",")
            if len(parts) != 5:
                continue
            try:
                bars.append({"t": int(parts[0]), "o": float(parts[1]), "h": float(parts[2]),
                             "l": float(parts[3]), "c": float(parts[4])})
            except ValueError:
                continue
    bars.sort(key=lambda row: row["t"])
    return bars


def main(argv: list[str]) -> int:
    instrument, exness_tf, frame, step = argv[1], argv[2], argv[3], int(argv[4])
    start = int(argv[5]) if len(argv) > 5 else 0
    limit = int(argv[6]) if len(argv) > 6 else 10_000
    out_path = os.path.join(DATA_DIR, f"bt_{instrument}_{exness_tf}.jsonl")
    done = set()
    if os.path.exists(out_path):
        for line in open(out_path, encoding="utf-8"):
            try:
                done.add(json.loads(line)["origin"])
            except Exception:  # noqa: BLE001 - a partial last line is not a scored row
                continue
    bars = load_bars(instrument, exness_tf)
    origins = [origin for origin in range(512, len(bars) - 3, step)][start:start + limit]
    todo = [origin for origin in origins if origin not in done]
    print(f"{instrument} {exness_tf}: {len(bars)} bars, doing {len(todo)} origins")
    written = 0
    for origin in todo:
        window = bars[origin - 512:origin]
        candles = [SimpleNamespace(timestamp=bar["t"], open=bar["o"], high=bar["h"],
                                   low=bar["l"], close=bar["c"], volume=0.0) for bar in window]
        try:
            result = chronos3_research.run_chronos3_forecast(candles, frame, 3)
        except Exception as exc:  # noqa: BLE001 - a refused forecast is not a scored row
            print("skip", origin, type(exc).__name__)
            continue
        with open(out_path, "a", encoding="utf-8") as out:
            out.write(json.dumps({
                "origin": origin, "ts": bars[origin]["t"], "entry": window[-1]["c"],
                "forecast": result["forecast"][-1]["median"],
                "realised": bars[origin + 2]["c"], "stop_distance": atr(window),
            }) + "\n")
        written += 1
    print("chunk done", written)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
