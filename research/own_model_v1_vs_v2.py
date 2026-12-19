"""Did the borrowed properties buy anything? The first design and the second, same origins.

Both designs are re-run here on the identical hourly frame with their own frozen code, so the
comparison is paired: same instruments, same dates, same fold boundaries, same non-overlapping
sample. The statistic is the IC delta with a week-clustered bootstrap, imported from the
second design's module so there is one implementation of it.

This answers the fourth part of the pass bar in `docs/OWN_MODEL_V2_PREREGISTRATION.md`. It
measures the two designs; it does not change either of them.

Usage:
  python3 research/own_model_v1_vs_v2.py --data /tmp/tsl --out /tmp/tsl/own_model_v1_vs_v2.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from research import own_model_data as data  # noqa: E402
from research import own_model_v2 as v2  # noqa: E402
from research import own_model_walkforward as v1  # noqa: E402
from research.forecast_ic import information_coefficient  # noqa: E402

HORIZON = 1


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/tsl")
    parser.add_argument("--out", default="/tmp/tsl/own_model_v1_vs_v2.json")
    args = parser.parse_args(argv)

    # First design, hourly frame, its own frozen feature list and folds.
    v1_bars, v1_rows = v1.load_frame(args.data, "1h")
    v1_features = data.frame_features("1h")
    v1_run = v1.run_frame(v1_bars, {symbol: data.add_targets(series, HORIZON)
                                    for symbol, series in v1_rows.items()},
                          "1h", HORIZON, v1_features)
    v1_sampled = v1.stride_sample(v1_run["predictions"], HORIZON)

    # Second design, same frame, its own frozen feature list and folds.
    v2_bars = v2.load_frame(args.data, v2.FRAME_HOURLY)
    v2_rows = v2.build_features(v2_bars, v2.FRAME_HOURLY)
    v2_run = v2.run_frame(v2_bars, {symbol: v2.add_forward(series, HORIZON)
                                    for symbol, series in v2_rows.items()},
                          v2.FRAME_HOURLY, HORIZON)
    v2_sampled = v2.stride_sample(v2_run["predictions"], HORIZON)

    first = {(row["symbol"], row["t"]): row["prediction"]
             for series in v1_sampled.values() for row in series}
    paired = []
    for series in v2_sampled.values():
        for row in series:
            other = first.get((row["symbol"], row["t"]))
            if other is None:
                continue
            paired.append({**row, "v1_prediction": other})
    by_symbol = {}
    for row in paired:
        by_symbol.setdefault(row["symbol"], []).append(row)

    result = {"paired_origins": len(paired),
              "v1_ic": information_coefficient([(row["v1_prediction"], row["fwd_ret"]) for row in paired]),
              "v2_ic": information_coefficient([(row["prediction"], row["fwd_ret"]) for row in paired]),
              "delta": v2.paired_ic_delta({symbol: rows for symbol, rows in by_symbol.items()},
                                          "v1_prediction"),
              "per_instrument": {}}
    for symbol, rows in sorted(by_symbol.items()):
        result["per_instrument"][symbol] = {
            "v1_ic": information_coefficient([(row["v1_prediction"], row["fwd_ret"]) for row in rows])["ic"],
            "v2_ic": information_coefficient([(row["prediction"], row["fwd_ret"]) for row in rows])["ic"],
            "n": len(rows),
        }
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
