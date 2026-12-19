"""Is a daily bar in this feed a day's trading? Compare it with the same feed's hourly bars.

The own-model test found its daily-frame IC collapsed once the entry moved from the decision
bar's close to the next bar's open, which pointed at the bars rather than at the model. This
script is the check that decides it: for one instrument, how far the daily bar's close sits
from the hourly close at each offset inside and around the bar, and whether the daily
high/low match the hourly range over the day that starts at the bar's stamp or the day that
ends at it.

Usage:
  python3 research/own_model_bar_check.py --data /tmp/tsl --instrument EURUSD
"""
from __future__ import annotations

import argparse
import bisect
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from research import own_model_data as data  # noqa: E402

OFFSETS = (-2, -1, 0, 1, 6, 12, 18, 21, 22, 23, 24)
SAMPLE = 800


def _at(hourly_stamps, hourly, stamp):
    position = bisect.bisect_left(hourly_stamps, stamp)
    return hourly[position] if position < len(hourly) else None


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="/tmp/tsl")
    parser.add_argument("--instrument", default="EURUSD")
    args = parser.parse_args(argv)

    daily = data.load_bars(args.data, args.instrument, "1d")[:-1]
    hourly = data.load_bars(args.data, args.instrument, "1h")
    hourly_stamps = [bar["t"] for bar in hourly]
    window = daily[-SAMPLE:-3] if len(daily) > SAMPLE else daily

    print(f"{args.instrument}: daily bar's close against the hourly close at each offset")
    for offset in OFFSETS:
        differences = []
        for bar in window:
            other = _at(hourly_stamps, hourly, bar["t"] + offset * 3600)
            if other:
                differences.append(abs(other["c"] - bar["c"]) / bar["c"] * 10000)
        print(f"  offset {offset:>3}h   mean abs difference {sum(differences) / len(differences):6.1f} bp"
              f"   n={len(differences)}")

    print(f"\n{args.instrument}: daily high/low against the hourly range over each day")
    for label, low, high in (("[t, t+24h)", 0, 86400), ("[t-24h, t)", -86400, 0)):
        differences = []
        for bar in window:
            bars = [hourly[position] for position in
                    range(bisect.bisect_left(hourly_stamps, bar["t"] + low),
                          bisect.bisect_left(hourly_stamps, bar["t"] + high))]
            if not bars:
                continue
            differences.append((abs(max(item["h"] for item in bars) - bar["h"])
                                + abs(min(item["l"] for item in bars) - bar["l"])) / bar["c"] * 10000)
        print(f"  {label:<12} mean absolute difference {sum(differences) / len(differences):6.1f} bp"
              f"   n={len(differences)}")

    print(f"\n{args.instrument}: the close-to-open transition, by decile of close location")
    rows = data.build_rows(daily, "1d")
    position_of = {bar["t"]: position for position, bar in enumerate(daily)}
    sample = [(row["features"]["close_location"],
               daily[position_of[row["t"]] + 1]["o"] / row["close"] - 1.0)
              for row in rows
              if position_of.get(row["t"]) is not None
              and position_of[row["t"]] + 1 < len(daily)
              and (datetime.datetime.fromtimestamp(daily[position_of[row["t"]] + 1]["t"],
                                                   datetime.timezone.utc)
                   - datetime.datetime.fromtimestamp(daily[position_of[row["t"]]]["t"],
                                                     datetime.timezone.utc)).days <= 1]
    ordered = sorted(range(len(sample)), key=lambda index: sample[index][0])
    print(f"  weekday transitions only, n={len(sample)}")
    for decile in range(10):
        chunk = ordered[decile * len(ordered) // 10:(decile + 1) * len(ordered) // 10]
        mean = sum(sample[index][1] for index in chunk) / len(chunk) * 10000
        print(f"    decile {decile + 1:>2}: mean close-to-open move {mean:+6.1f} bp")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
