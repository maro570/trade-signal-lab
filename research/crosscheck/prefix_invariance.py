"""Causality check on the vectorbt path: no decision may depend on a bar after it.

For sampled out-of-sample bars, every OHLC value from that bar onward is replaced three
ways - randomised, scaled by three, and reversed in order - and the strategy codes at the
decision bar are recomputed. A code that changes means the array path can see the future.

Engine A needs no equivalent mutation test: it is called as evaluate_strategies(rows[:i]),
so bars from i onward are not in its input at all. That is a property of the call, and it
is why the trade can enter at bar i's open without lookahead.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import numpy as np
import pandas as pd

import rules_vector as rv

HERE = Path(__file__).resolve().parent
UNIVERSE = json.loads((HERE / "universe.json").read_text())
SAMPLES = 25


def mutate(frame: pd.DataFrame, start: int, mode: str, rng: random.Random) -> pd.DataFrame:
    out = frame.copy()
    tail = out.iloc[start:].copy()
    if mode == "randomise":
        for column in ("open", "high", "low", "close"):
            scale = np.array([rng.uniform(0.5, 1.5) for _ in range(len(tail))])
            tail[column] = tail[column].to_numpy() * scale
        tail["high"] = tail[["open", "high", "low", "close"]].max(axis=1)
        tail["low"] = tail[["open", "high", "low", "close"]].min(axis=1)
    elif mode == "scale3":
        for column in ("open", "high", "low", "close"):
            tail[column] = tail[column].to_numpy() * 3.0
    elif mode == "reverse":
        tail = tail.iloc[::-1].reset_index(drop=True)
        tail["timestamp"] = out.iloc[start:]["timestamp"].to_numpy()
    out.iloc[start:] = tail
    return out


def main() -> None:
    rng = random.Random(20261219)
    checks = 0
    changes = 0
    per_instrument = {}
    for item in UNIVERSE["instruments"]:
        symbol = item["symbol"]
        frame = pd.read_csv(HERE / "data" / f"{symbol}_{item['market']}_1h.csv") if False else pd.read_csv(HERE / "data" / f"{symbol}_1h.csv")
        config = rv.load_config(HERE / "frozen_config.json")
        split = int(len(frame) * UNIVERSE["split_ratio"])
        baseline = rv.compute_signals(frame, "1h", item["market"], config)
        positions = [int(split + (len(frame) - split) * (k + 1) / (SAMPLES + 1)) for k in range(SAMPLES)]
        local_changes = 0
        local_checks = 0
        for position in positions:
            for mode in ("randomise", "scale3", "reverse"):
                mutated = rv.compute_signals(mutate(frame, position, mode, rng), "1h", item["market"], config)
                for key in rv.STRATEGIES:
                    local_checks += 1
                    checks += 1
                    if int(baseline[key][position - 1]) != int(mutated[key][position - 1]):
                        local_changes += 1
                        changes += 1
        per_instrument[symbol] = {"bars_sampled": len(positions), "checks": local_checks, "changes": local_changes}
        print(symbol, "checks", local_checks, "changes", local_changes)
    payload = {
        "test": "prefix invariance of the vectorbt signal path",
        "mutations": ["randomise every OHLC value from the decision bar onward", "multiply them by 3", "reverse their order"],
        "checks": checks, "changes": changes,
        "per_instrument": per_instrument,
        "engine_a_note": "Engine A is invoked with rows[:i] and cannot see bar i or later by construction; this is a property of the call, not a tested behaviour.",
        "verdict": "PASS" if changes == 0 else "FAIL",
    }
    (HERE / "results" / "prefix_invariance.json").write_text(json.dumps(payload, indent=2) + "\n")
    print("verdict", payload["verdict"], checks, "checks", changes, "changes")


if __name__ == "__main__":
    main()
