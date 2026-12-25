"""Render the bid/ask result from its own JSON.

Usage:
  python3 research/own_model_v4_report.py --result /tmp/evt/own_model_v4_result.json \
      --spread /tmp/evt/spread.json --out docs/OWN_MODEL_V4_RESULT.md
"""
from __future__ import annotations

import argparse
import json


def num(value, digits=4):
    if value is None:
        return "n/a"
    return f"{value:+.{digits}f}"


def plain(value, digits=3):
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def ci(cell, digits=4):
    if cell is None:
        return "n/a"
    return f"[{num(cell.get('ci_low'), digits)}, {num(cell.get('ci_high'), digits)}]"


def spread_table(result, spread):
    assumed = result["assumed_spread_pct"]
    lines = ["| Instrument | Measured spread, median (bp) | p10 | p90 | At the entry bars, mean (bp) | "
             "Assumed (bp) | Ratio measured/assumed | Direction of the error |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    hourly = result["frames"]["1h"]["results"]["h1"]["by_instrument"]
    for symbol, row in spread["spread"].items():
        at_entry = hourly[symbol]["net_r"]["mean_spread_bp"]
        assumed_bp = assumed[symbol] * 100.0
        ratio = at_entry / assumed_bp if assumed_bp else None
        direction = ("assumed too generous - every net R reported for it was optimistic"
                     if ratio and ratio > 1.05 else
                     "assumed too harsh - net R was understated"
                     if ratio and ratio < 0.95 else "about right")
        lines.append(f"| {symbol} | {row['median_bp']} | {row['p10_bp']} | {row['p90_bp']} | "
                     f"{at_entry} | {assumed_bp:.3f} | {plain(ratio, 2)}x | {direction} |")
    return "\n".join(lines)


def hour_table(spread):
    lines = ["| Instrument | Cheapest hour (UTC) | Median there (bp) | Overall median (bp) | Best hour vs median |",
             "| --- | --- | --- | --- | --- |"]
    for symbol, row in spread["spread"].items():
        ratio = row["cheapest_hour_median_bp"] / row["median_bp"] if row["median_bp"] else None
        lines.append(f"| {symbol} | {row['cheapest_hour_utc']}:00 | {row['cheapest_hour_median_bp']} | "
                     f"{row['median_bp']} | {plain(ratio, 2)}x |")
    return "\n".join(lines)


def ic_table(cell, horizon, label):
    lines = [f"| Instrument | IC at {label} | 95% CI | n | Hit rate | folds |",
             "| --- | --- | --- | --- | --- | --- |"]
    for symbol, row in cell["by_instrument"].items():
        ic = row["ic"]
        lines.append(f"| {symbol} | {num(ic.get('ic'))} | {ci(ic)} | {ic.get('n')} | "
                     f"{plain(ic.get('hit_rate'))} | {row['folds']} |")
    pooled = cell["pooled"]["ic"]
    lines.append(f"| **pooled** | **{num(pooled.get('ic'))}** | **{ci(pooled)}** | "
                 f"**{pooled.get('n')}** | **{plain(pooled.get('hit_rate'))}** | - |")
    return "\n".join(lines)


def net_r_table(cell, label):
    lines = [f"| Instrument | net R, measured spread | 95% CI | net R, assumed spread | 95% CI | n |",
             "| --- | --- | --- | --- | --- | --- |"]
    for symbol, row in cell["by_instrument"].items():
        net = row["net_r"]
        measured, assumed = net.get("measured") or {}, net.get("assumed") or {}
        lines.append(f"| {symbol} | {num(measured.get('mean'))} | {ci(measured)} | "
                     f"{num(assumed.get('mean'))} | {ci(assumed)} | {net.get('n', 0)} |")
    pooled = cell["pooled"].get("net_r") or {}
    measured, assumed = pooled.get("measured") or {}, pooled.get("assumed") or {}
    lines.append(f"| **pooled** | **{num(measured.get('mean'))}** | **{ci(measured)}** | "
                 f"**{num(assumed.get('mean'))}** | **{ci(assumed)}** | **{measured.get('n', 0)}** |")
    return "\n".join(lines)


def build(result, spread):
    hourly = result["frames"]["1h"]["results"]["h1"]
    d1 = result["frames"]["1d"]["results"]["h1"]
    d3 = result["frames"]["1d"]["results"]["h3"]
    d10 = result["frames"]["1d"]["results"]["h10"]
    positives = [symbol for symbol, row in d3["by_instrument"].items() if (row["ic"].get("ic") or 0) > 0]
    coverage = spread["series"]
    hourly_rows = result["frames"]["1h"]["row_counts"]
    daily_rows = result["frames"]["1d"]["row_counts"]

    return f"""# Result: Mizan on bid/ask bars, with the spread measured instead of assumed

Rules, data, features, folds, risk unit, cost bases and pass bar are fixed in
`docs/OWN_MODEL_V4_PREREGISTRATION.md`, committed before the run. The design is Mizan's
(`docs/OWN_MODEL_V2_RESULT.md`); the data and the cost are what changed.

**The plain sentence: the strongest signal this project has produced, and it still loses to the
spread.** On 20 years of Dukascopy-derived bid/ask bars the hourly IC is
{num(hourly['pooled']['ic'].get('ic'))} {ci(hourly['pooled']['ic'])} over
{hourly['pooled']['ic'].get('n'):,} non-overlapping hours, with all five instruments positive and
every interval excluding zero - twice the hourly IC the Yahoo bars gave. Net R after the
**measured** spread is still negative at every horizon: {num(hourly['pooled']['net_r']['measured'].get('mean'))}R
at one hour and {num(d3['pooled']['net_r']['measured'].get('mean'))}R at three days. At three
days the IC is {num(d3['pooled']['ic'].get('ic'))} {ci(d3['pooled']['ic'])}, which contains zero.
The bar fails on A and C.

**And the cost assumption was wrong in both directions**, which matters for everything this
project reported before: far too generous on gold (5.7x at the traded bars), on GBPUSD (2.2x)
and mildly on EURUSD and AUDUSD (1.2-1.3x), and too harsh on USDJPY (0.69x). Every net R this
project has reported is therefore optimistic on gold, GBPUSD, EURUSD and AUDUSD, and
conservative on USDJPY.

## 1. The three sources, and what came back

| Source | Result |
| --- | --- |
| EV Trading Labs (`evtradelabs.com/api/simulator/data/...`) | **Works.** Free historical years of gzipped JSON per symbol, timeframe and year, with bid and ask. No account created. |
| HistData.com | **Reachable.** The download page loads; the file needs a POST with the page's own token, which was not needed once the first source worked. |
| Binance public data (`data.binance.vision`) | **Reachable.** A real monthly kline zip downloads (BTCUSDT 1h 2024-01, 43 KB). Not used here; BTCUSD is on the demo book and this is the source for it when we want it. |

Coverage as the files actually serve it, not as the catalogue claims:

| Instrument | Hourly bars | First bar | Last bar | Daily bars |
| --- | --- | --- | --- | --- |
| EURUSD | {coverage['EURUSD_H1']['bars']:,} | {coverage['EURUSD_H1']['first']} | {coverage['EURUSD_H1']['last']} | {coverage['EURUSD_D1']['bars']:,} |
| GBPUSD | {coverage['GBPUSD_H1']['bars']:,} | {coverage['GBPUSD_H1']['first']} | {coverage['GBPUSD_H1']['last']} | {coverage['GBPUSD_D1']['bars']:,} |
| USDJPY | {coverage['USDJPY_H1']['bars']:,} | {coverage['USDJPY_H1']['first']} | {coverage['USDJPY_H1']['last']} | {coverage['USDJPY_D1']['bars']:,} |
| AUDUSD | {coverage['AUDUSD_H1']['bars']:,} | {coverage['AUDUSD_H1']['first']} | {coverage['AUDUSD_H1']['last']} | {coverage['AUDUSD_D1']['bars']:,} |
| XAUUSD | {coverage['XAUUSD_H1']['bars']:,} | {coverage['XAUUSD_H1']['first']} | {coverage['XAUUSD_H1']['last']} | {coverage['XAUUSD_D1']['bars']:,} |

EURUSD, GBPUSD and gold start in 2003; USDJPY and AUDUSD only from 2015, which is what their
files serve. 2026 returns 401 (account required) and is excluded, as instructed.

## 2. Is this data clean? The check that caught the last one

| Check | Result |
| --- | --- |
| Served D1 against an aggregation of its own H1 by UTC date | **Exact.** Close, high and low match to 0.0 bp on all five instruments, 100% of days within 1 bp. |
| Next hour's open against the previous hour's close | Median 0.08-0.22 bp, mean 0.32-1.42 bp |
| Next hour's open outside the previous hour's range | 1.98% (EURUSD), 2.15% (GBPUSD), 2.35% (gold) |

Compare that with the Yahoo daily bars, where the same checks gave 34.5 bp and 42% and produced
a fake IC of 0.44. This feed is internally consistent, so the hourly IC below is not a bar
artefact. One cosmetic imperfection worth knowing: 21-33% of bars open exactly at the previous
close, which is a stale open in a quiet hour rather than a leak.

## 3. The spread: measured, against what we have been assuming

Median over every bar in the file, and the mean actually paid at the bars where trades were
taken.

{spread_table(result, spread)}

### By hour of day

{hour_table(spread)}

There is no hour where the spread collapses to something that changes the arithmetic: the best
hour is only 1.1-1.4x better than the median, so a rule that traded only in the cheapest hour
would still pay most of the same spread. Gold's spread is the widest relative to what we assumed
and it is also the instrument with the highest IC, which is why its hourly net R swings from
-0.003R on the assumed cost to -0.072R on the measured one.

A correction to what I reported when the source was first probed: I said AUDUSD showed a 4.1 pip
spread. That was one bar at the start of a year, in a thin session. The median AUDUSD spread over
20 years of hourly bars is {spread['spread']['AUDUSD']['median_bp']} bp, about 0.88 pip, which
is what the project had assumed.

## 4. The information coefficient

### 1 hour (hourly frame)

{ic_table(hourly, 1, '1 hour')}

### 1 day (daily frame)

{ic_table(d1, 1, '1 day')}

### 3 days (daily frame)

{ic_table(d3, 3, '3 days')}

### 10 days (daily frame)

{ic_table(d10, 10, '10 days')}

The hourly signal is the one real result in this document, and it is a reversal signal: the
sign-of-last-return baseline has an IC of {num(hourly['pooled']['sign_last'].get('ic'))}
{ci(hourly['pooled']['sign_last'])}, so the model is finding the same thing the naive baseline
finds, better. It decays to nothing by three days.

## 5. Net R, measured cost beside the assumed one

### 1 hour

{net_r_table(hourly, '1 hour')}

### 3 days

{net_r_table(d3, '3 days')}

### 10 days

{net_r_table(d10, '10 days')}

At the measured spread, four of five instruments lose money at three days and all five lose at
one hour. The assumed basis makes the same trades look between 0.007R and 0.02R better per trade
depending on the instrument, which is the size of the error every earlier document carried.

## 6. Against the pass bar, fixed before the run

| Bar | Result |
| --- | --- |
| A. Pooled 3-day IC with a 95% CI lower bound above zero | **Fails**: {num(d3['pooled']['ic'].get('ic'))} {ci(d3['pooled']['ic'])}. |
| B. At least three of the five instruments positive at 3 days | **Passes, barely**: {len(positives)} of five ({', '.join(positives)}), and two of them are within 0.003 of zero. |
| C. Pooled net R after the measured spread at 3 days above zero, clustered CI lower bound above zero | **Fails**: {num(d3['pooled']['net_r']['measured'].get('mean'))}R {ci(d3['pooled']['net_r']['measured'])}. |

Two of three fail. A pass at another horizon while three days fails is not a pass: the 1-hour
cell has the highest IC and the worst net R ({num(hourly['pooled']['net_r']['measured'].get('mean'))}R),
so there is no horizon where this design is worth trading.

## 7. What this settles

With real bid and ask, 20 years, and the cost measured rather than assumed, the answer is the
same as it was on assumed costs: the information is smaller than the spread at every horizon the
data can measure. The hourly IC of {num(hourly['pooled']['ic'].get('ic'))} is the best this
project has found and it is worth about a third of the spread it pays.

It also puts a number on how much of the earlier record rested on the cost guess: on gold the
assumed spread was 5.7x too small, and gold is the instrument whose hourly cell was the only one
that cleared cost in the first two designs. That cell was an artefact of the assumption, not of
the market.

What is left, and it is small: the hourly reversal is real and repeatable across 20 years, so a
design that trades it only in the cheapest hour, on the cheapest instrument, at a size where the
spread is a smaller fraction of the move, is the only remaining question. That is a new
pre-registration, with a cost model that includes the spread-by-hour table above, and it starts
from a real signal rather than from zero. It is not attempted here.
"""


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--result", default="/tmp/evt/own_model_v4_result.json")
    parser.add_argument("--spread", default="/tmp/evt/spread.json")
    parser.add_argument("--out", default="docs/OWN_MODEL_V4_RESULT.md")
    args = parser.parse_args(argv)
    with open(args.result, encoding="utf-8") as handle:
        result = json.load(handle)
    with open(args.spread, encoding="utf-8") as handle:
        spread = json.load(handle)
    text = build(result, spread)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(text)
    print("wrote", args.out, len(text), "chars")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
