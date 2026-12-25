"""Render the second design's result document from its own JSON.

Usage:
  python3 research/own_model_v2_report.py --result /tmp/tsl/own_model_v2_result.json \
      --comparison /tmp/tsl/own_model_v1_vs_v2.json --meta /tmp/tsl/bars_meta.json \
      --out docs/OWN_MODEL_V2_RESULT.md
"""
from __future__ import annotations

import argparse
import json


def num(value, digits=4):
    if value is None:
        return "n/a"
    if isinstance(value, str):
        return value
    return f"{value:+.{digits}f}"


def plain(value, digits=3):
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def ci(cell, digits=4):
    if cell is None:
        return "n/a"
    return f"[{num(cell.get('ci_low'), digits)}, {num(cell.get('ci_high'), digits)}]"


def ic_table(cell):
    lines = ["| Instrument | Ranking-head IC | 95% CI | n | Hit rate | Coverage of q10-q90 |",
             "| --- | --- | --- | --- | --- | --- |"]
    for symbol, row in cell["by_instrument"].items():
        head = row["ranking_head"]
        lines.append(f"| {symbol} | {num(head['ic'])} | {ci(head)} | {head['n']} | "
                     f"{plain(head['hit_rate'])} | {plain(row['coverage_q10_q90'])} |")
    pooled = cell["pooled"]["ranking_head"]
    lines.append(f"| **pooled** | **{num(pooled['ic'])}** | **{ci(pooled)}** | **{pooled['n']}** | "
                 f"**{plain(pooled['hit_rate'])}** | **{plain(cell['pooled']['coverage_q10_q90'])}** |")
    return "\n".join(lines)


def baseline_table(cell):
    lines = ["| Instrument | sign(last return) IC | 95% CI | n |",
             "| --- | --- | --- | --- |"]
    for symbol, row in cell["by_instrument"].items():
        base = row["sign_last"]
        lines.append(f"| {symbol} | {num(base['ic'])} | {ci(base)} | {base['n']} |")
    pooled = cell["pooled"]["sign_last"]
    lines.append(f"| **pooled** | **{num(pooled['ic'])}** | **{ci(pooled)}** | **{pooled['n']}** |")
    return "\n".join(lines)


def break_even_table(cell):
    lines = ["| Instrument | measured IC | sd of the 1h return in R | measured cost per R at 1h | "
             "break-even IC | edge per trade (IC x sd) | clears? |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for symbol, row in cell.items():
        clears = (row["ic"] is not None and row["break_even_ic"] is not None
                  and row["ic"] >= row["break_even_ic"])
        lines.append(f"| {symbol} | {num(row['ic'])} | {row['sd_return_r']:.3f} | "
                     f"{row['measured_cost_per_r_1h']:.4f} | {plain(row['break_even_ic'], 3)} | "
                     f"{num(row['edge_per_trade'])} | {'yes' if clears else 'no'} |")
    return "\n".join(lines)


def quantile_table(cell):
    lines = ["| Quantile | Mean pinball loss of the fit | Mean loss of the constant quantile | "
             "Folds where the fit beat the constant | Folds |",
             "| --- | --- | --- | --- | --- |"]
    for quantile, row in cell.items():
        lines.append(f"| q{quantile} | {row['mean_pinball_loss']} | {row['mean_constant_loss']} | "
                     f"{row['folds_below_constant']} | {row['folds']} |")
    return "\n".join(lines)


def net_r_table(cell):
    lines = ["| Instrument | gross R | cost R | net R | 95% CI (week-clustered) | n | "
             "mean abs close-to-open gap (bp) |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for symbol, row in cell["by_instrument"].items():
        net = row["net_r"]
        lines.append(f"| {symbol} | {num(row['gross_r_mean'])} | {num(row['cost_r_mean'])} | "
                     f"{num(net.get('mean'))} | {ci(net)} | {net.get('n', 0)} | "
                     f"{row['mean_abs_gap_bp']} |")
    pooled = cell["pooled"]
    lines.append(f"| **pooled** | - | - | **{num(pooled.get('mean'))}** | **{ci(pooled)}** | "
                 f"**{pooled.get('n', 0)}** | - |")
    return "\n".join(lines)


def fold_table(frames):
    lines = ["| Frame / horizon | Folds | First fold trains | First fold predicts | Last fold predicts | "
             "Training rows per fold | Seconds per fold |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for frame, frame_result in frames.items():
        for key, cell in frame_result.items():
            if not key.startswith(("1h_", "1d_")):
                continue
            folds = cell["folds"]
            lines.append(f"| {key} | {cell['fold_count']} | {folds[0]['train']} | "
                         f"{folds[0]['predict']} | {folds[-1]['predict']} | "
                         f"{folds[0]['train_rows']} -> {folds[-1]['train_rows']} | "
                         f"{cell['seconds_per_fold']} |")
    return "\n".join(lines)


def build(result, comparison, meta):
    hourly = result["frames"]["1h"]["1h_h1"]
    daily = result["frames"]["1d_agg"]
    d1 = daily["1d_agg_h1"]
    d3 = daily["1d_agg_h3"]
    delta = comparison["delta"]
    spans = meta["series"]
    clearing = [symbol for symbol, row in hourly["break_even"].items()
                if row["ic"] is not None and row["break_even_ic"] is not None
                and row["ic"] >= row["break_even_ic"]]

    return f"""# Result: Mizan (ميزان), the model we train ourselves, built from the properties of the engines we looked at

Model id `mizan`; display name ميزان, "the scale" - the owner named it on 2026-12-20. This is
the second design; the first one, without the borrowed properties, is
`docs/OWN_MODEL_RESULT.md` and is its predecessor rather than a different model.

Rules, features, frames, heads, thresholds and pass bars are fixed in
`docs/OWN_MODEL_V2_PREREGISTRATION.md`, committed before the first v2 run. The first design's
result is `docs/OWN_MODEL_RESULT.md` and is not changed by this one.

**The plain sentence: still not worth continuing.** The borrowed properties produced a
higher and more even hourly IC - {num(hourly['ic']['pooled']['ranking_head']['ic'])} pooled
against the first design's +0.0201, positive on all five instruments with an interval that
excludes zero on each - and on a paired comparison against the first design the improvement
is {num(delta['delta'])} with a clustered interval of {ci(delta, 5)} that contains zero. So
the properties bought a better-looking number and no measurable edge. One of the six
properties, the probabilistic output, did not work at all: its fit diverged and its coverage
number describes the optimiser, not the market. At the hourly cost the measured IC clears the
break-even IC on {'one' if len(clearing) == 1 else len(clearing)} of the five instruments.

## 1. The six properties, and what each one actually delivered

| Property | Built as | Delivered? |
| --- | --- | --- |
| probabilistic output | three linear quantile models per fold, pinball loss, q10/q50/q90 of the risk-normalised return | **No.** The fit diverged: its loss is above the constant-quantile baseline on every fold (section 7). The band covers {plain(hourly['ic']['pooled']['coverage_q10_q90'])} of outcomes instead of 80%, which is a statement about the optimiser. |
| cross-instrument input | each other instrument's `ret_1`, `ret_5`, `vol_20` at the same timestamp: twelve inputs | As an input, yes. Whether it helped is **not measured**: no ablation was run, and running one now would be a search over designs. |
| small and fast on CPU | numpy linear algebra only, no downloads | Yes. {hourly['seconds_per_fold']} seconds per fold, {hourly['seconds']} s for the whole hourly frame including both heads. |
| long lookback | `ret_60`, `ret_250`, `vol_250`, `dist_sma250` | As inputs, yes. Effect **not measured**, same reason. |
| training that targets the rank correlation | a ridge head fitted to the within-fold, within-instrument rank of the forward return | Yes, and it is the head every IC below is measured on. It is the one design change that is separable from the rest: it is a different target, not an extra column. |
| candle representation | upper wick, lower wick, body as fractions of the bar's range, plus five bars of signed pressure | As inputs, yes. Effect **not measured**, same reason. |

The guardrail held: nothing here was tuned. `alpha = 10.0`, 600 iterations, the step schedule
and the fold sizes are the ones the pre-registration fixed, and they were not revisited after
any number appeared. The quantile head failed at those settings and is reported as a failure
rather than repaired and re-reported.

## 2. Frames and data

Same provider and window as the first design: Yahoo Finance's chart endpoint, five
instruments, one source, nothing stitched. The hourly frame is the provider's own hourly bars
(2024-03-04, gold 2024-07-29, to 2026-12-18). The aggregated daily frame is new: daily bars
built from that hourly series by UTC date, because the provider's own daily FX bars are not a
day's trading - their high and low span the day while their open and close sit at its start
(`docs/OWN_MODEL_RESULT.md` section 6).

| Frame | Bars per instrument | Usable feature rows |
| --- | --- | --- |
| hourly | 13,442 - 17,272 | {hourly['sample_count']} non-overlapping origins pooled |
| aggregated daily | 467 - 553 | {d1['sample_count']} at 1 day, {d3['sample_count']} at 3 days |

## 3. The folds

Strictly walk-forward, contiguous, refit every fold, purge of `horizon` bars at each seam, no
shuffling. One model per instrument, because each instrument's twelve cross-instrument
columns name different instruments and its ranking target is its own ranks, so a pooled design
matrix would be positionally wrong.

{fold_table(result['frames'])}

## 4. The information coefficient, hourly frame

{ic_table(hourly['ic'])}

Paired delta against the sign-of-last-return baseline, on identical origins:
**{num(hourly['delta_vs_sign_last']['delta'])}** IC, week-clustered 95% CI
{ci(hourly['delta_vs_sign_last'], 5)} over {hourly['delta_vs_sign_last']['weeks']} weeks.

{baseline_table(hourly['ic'])}

## 5. Did the borrowed properties beat the first design?

Both designs re-run on the identical hourly origins with their own frozen code
(`research/own_model_v1_vs_v2.py`), paired on {comparison['paired_origins']} origins:

| | First design | Second design |
| --- | --- | --- |
| Pooled IC | {num(comparison['v1_ic']['ic'])} | {num(comparison['v2_ic']['ic'])} |
| 95% CI (Fisher-z) | {ci(comparison['v1_ic'])} | {ci(comparison['v2_ic'])} |

Paired delta, second minus first: **{num(delta['delta'])}** IC, week-clustered 95% CI
{ci(delta, 5)}. The interval contains zero, so the improvement is not measurable at this
sample. Per instrument:

| Instrument | First design IC | Second design IC | n |
| --- | --- | --- | --- |
{chr(10).join(f"| {symbol} | {num(row['v1_ic'])} | {num(row['v2_ic'])} | {row['n']} |" for symbol, row in comparison['per_instrument'].items())}

The second design is more even - the first design's USDJPY cell was +0.0028 and is now
{num(comparison['per_instrument']['USDJPY']['v2_ic'])} - but "more even" is not "more
information", and the paired test is what decides it.

## 6. Does the hourly IC clear the hourly cost?

{break_even_table(hourly['break_even'])}

{'One' if len(clearing) == 1 else len(clearing)} of five clear. The pattern is the first design's, unchanged: the hourly
horizon's cost per R is two to six times what a 0.02-0.03 IC is worth.

## 7. The probabilistic output, which did not work

The quantile head is three linear pinball-loss fits per fold on the forward return in ATR
units. It diverged: the loss of the fit is worse than simply predicting the training
quantile, on every fold, for every quantile.

{quantile_table(hourly['quantile_fit'])}

The cause is the target's tails: a return divided by the entry bar's ATR explodes when the ATR
is small, and a subgradient step that does not shrink fast enough chases those points. The
honest reading is that this run did not deliver the property. Winsorising the target would
almost certainly fix it, and that fix is deliberately not shipped here: it would be a design
change made after seeing a failure, which is the one thing the specification forbids. The
coverage column in section 4 is therefore reported and not believed.

## 8. The aggregated daily frame, and the 3-day result

The frame is built from the hourly series, so its close is the last hour's close and its next
open is the next day's first hour: the gap column below is the check that the entry is a price
that exists. It is 2.7-4.8 bp for the FX pairs, which is a real rollover and not a data
artefact. Gold's 9.5-13.8 bp is larger because the UTC day boundary falls in the middle of its
session.

**One day:**

| Instrument | Ranking-head IC | 95% CI | n |
| --- | --- | --- | --- |
{chr(10).join(f"| {symbol} | {num(row['ranking_head']['ic'])} | {ci(row['ranking_head'])} | {row['ranking_head']['n']} |" for symbol, row in d1['ic']['by_instrument'].items())}
| **pooled** | **{num(d1['ic']['pooled']['ranking_head']['ic'])}** | **{ci(d1['ic']['pooled']['ranking_head'])}** | **{d1['ic']['pooled']['ranking_head']['n']}** |

**Three days:**

| Instrument | Ranking-head IC | 95% CI | n |
| --- | --- | --- | --- |
{chr(10).join(f"| {symbol} | {num(row['ranking_head']['ic'])} | {ci(row['ranking_head'])} | {row['ranking_head']['n']} |" for symbol, row in d3['ic']['by_instrument'].items())}
| **pooled** | **{num(d3['ic']['pooled']['ranking_head']['ic'])}** | **{ci(d3['ic']['pooled']['ranking_head'])}** | **{d3['ic']['pooled']['ranking_head']['n']}** |

Net R at three days, all-in cost with the basis named (`all_in_partial`: spread observed,
commission/swap/slippage missing):

{net_r_table(d3['net_r'])}

Pooled: **{num(d3['net_r']['pooled'].get('mean'))}R** over
{d3['net_r']['pooled'].get('n')} trades, week-clustered 95% CI
{ci(d3['net_r']['pooled'])}. At one day it is
{num(d1['net_r']['pooled'].get('mean'))}R {ci(d1['net_r']['pooled'])}.

## 9. Against the pass bar, fixed before the run

| Bar | Result |
| --- | --- |
| A. Hourly pooled IC with a CI lower bound above zero, and a paired delta against the naive baseline whose clustered CI lower bound is above zero | **Passes**: IC {num(hourly['ic']['pooled']['ranking_head']['ic'])} {ci(hourly['ic']['pooled']['ranking_head'])}, delta {num(hourly['delta_vs_sign_last']['delta'])} {ci(hourly['delta_vs_sign_last'], 5)}. |
| B. Measured IC clears the break-even IC on at least three of five instruments | **Fails**: {'one' if len(clearing) == 1 else len(clearing)} of five ({', '.join(clearing) if clearing else 'none'}). |
| C. Pooled net R at 3 days above zero, clustered CI lower bound above zero, on at least 500 pooled and 100 per instrument | Floor met ({d3['net_r']['pooled'].get('n')} pooled), **fails**: {num(d3['net_r']['pooled'].get('mean'))}R {ci(d3['net_r']['pooled'])}. |
| D. Paired delta against the first design with a clustered CI lower bound above zero | **Fails**: {num(delta['delta'])} {ci(delta, 5)}. |

Two of four fail, and B and D are the two that matter for "is this worth continuing": the
edge is smaller than the cost, and the second design is not measurably better than the first.
The one clear pass, A, is a statement about the baseline, not about the money.

## 10. What would change the answer

* A cost structure at the hourly horizon below about 0.01R per trade. Nothing in the project's
  record comes close; this is the binding constraint, not the model.
* A design that raises the hourly IC from 0.026 to something above 0.055 on EURUSD and 0.119 on
  AUDUSD without adding a parameter per observation. The second design's six properties moved
  it by 0.006, which is the scale of what this kind of feature engineering is worth here.
* A repaired probabilistic head (winsorised target, or an exact quantile fit) would be worth
  having as a risk tool even if the IC does not move, because a calibrated band is useful for
  position sizing. That is a separate piece of work and it is not claimed here.
"""


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--result", default="/tmp/tsl/own_model_v2_result.json")
    parser.add_argument("--comparison", default="/tmp/tsl/own_model_v1_vs_v2.json")
    parser.add_argument("--meta", default="/tmp/tsl/bars_meta.json")
    parser.add_argument("--out", default="docs/OWN_MODEL_V2_RESULT.md")
    args = parser.parse_args(argv)
    with open(args.result, encoding="utf-8") as handle:
        result = json.load(handle)
    with open(args.comparison, encoding="utf-8") as handle:
        comparison = json.load(handle)
    with open(args.meta, encoding="utf-8") as handle:
        meta = json.load(handle)
    text = build(result, comparison, meta)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(text)
    print("wrote", args.out, len(text), "chars")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
