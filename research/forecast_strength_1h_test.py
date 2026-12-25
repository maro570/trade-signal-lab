"""Run the frozen forecast-strength test: one JSONL row per scored origin.

Spec: research/FORECAST_STRENGTH_1H_PREREGISTRATION.md, committed before this ran.
Nothing here chooses an instrument, a window, a threshold or a horizon.

  python3 research/forecast_strength_1h_test.py --inst EURUSD --start 0 --end 2000 --out X.jsonl
"""
import argparse, json, os, sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend"))
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import torch
torch.set_num_threads(1)
import chronos3_research

WINDOW = 512
HORIZON = 3
STEP = 3


def atr(rows, period=14):
    trs = []
    for i in range(1, len(rows)):
        h, l, pc = rows[i]["h"], rows[i]["l"], rows[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if len(trs) < period:
        return None
    return sum(trs[-period:]) / period


def load(path):
    seen, bars = set(), []
    for line in open(path):
        p = line.strip().split(",")
        if len(p) != 5:
            continue
        try:
            t = int(p[0])
            if t in seen:
                continue
            seen.add(t)
            bars.append({"t": t, "o": float(p[1]), "h": float(p[2]),
                         "l": float(p[3]), "c": float(p[4])})
        except ValueError:
            continue
    bars.sort(key=lambda r: r["t"])
    return bars


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="/tmp/tsl/data")
    ap.add_argument("--inst", required=True)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--end", type=int, default=10**9)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    bars = load(os.path.join(args.data, f"yh_{args.inst}_H1.csv"))
    origins = list(range(WINDOW, len(bars) - HORIZON, STEP))[args.start:args.end]
    done = set()
    if os.path.exists(args.out):
        for line in open(args.out):
            try:
                done.add(json.loads(line)["origin"])
            except Exception:
                continue
    todo = [o for o in origins if o not in done]
    print(f"{args.inst}: {len(bars)} bars, {len(todo)} origins to score", flush=True)
    written = 0
    for origin in todo:
        w = bars[origin - WINDOW:origin]
        candles = [SimpleNamespace(timestamp=b["t"], open=b["o"], high=b["h"],
                                   low=b["l"], close=b["c"], volume=0.0) for b in w]
        try:
            res = chronos3_research.run_chronos3_forecast(candles, "1h", HORIZON)
        except Exception as exc:
            print("skip", origin, type(exc).__name__, exc, flush=True)
            continue
        stop = atr(w)
        if not stop or stop <= 0:
            continue
        with open(args.out, "a") as fh:
            fh.write(json.dumps({
                "inst": args.inst, "origin": origin, "ts": bars[origin]["t"],
                "entry": w[-1]["c"], "forecast": res["forecast"][-1]["median"],
                "realised": bars[origin + HORIZON - 1]["c"], "atr14": stop,
            }) + "\n")
        written += 1
        if written % 250 == 0:
            print(f"  {args.inst} {written}/{len(todo)}", flush=True)
    print(f"{args.inst} done {written}", flush=True)


if __name__ == "__main__":
    main()
