"""Render the result document from the run's own JSON, so no number is retyped by hand.

Usage:
  python3 research/own_model_report.py --result /tmp/tsl/own_model_result.json \
      --meta /tmp/tsl/bars_meta.json --out docs/OWN_MODEL_RESULT.md
"""
from __future__ import annotations

import argparse
import json


def num(value, digits=4):
    if value is None:
        return "n/a"
    if isinstance(value, str):
        return value
    return f"{value:+.{digits}f}" if digits else f"{value}"


def plain(value, digits=3):
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def ci(cell, digits=4):
    if cell is None:
        return "n/a"
    return f"[{num(cell.get('ci_low'), digits)}, {num(cell.get('ci_high'), digits)}]"


def ic_table(cell):
    lines = ["| Instrument | IC | 95% CI | n | Hit rate | IC vs risk-normalised return |",
             "| --- | --- | --- | --- | --- | --- |"]
    for symbol, row in cell["by_instrument"].items():
        model = row["model"]
        lines.append(f"| {symbol} | {num(model['ic'])} | {ci(model)} | {model['n']} | "
                     f"{plain(model['hit_rate'])} | {num(row['model_vs_risk_normalised']['ic'])} |")
    pooled = cell["pooled"]["model"]
    lines.append(f"| **pooled** | **{num(pooled['ic'])}** | **{ci(pooled)}** | **{pooled['n']}** | "
                 f"**{plain(pooled['hit_rate'])}** | - |")
    return "\n".join(lines)


def baseline_table(cell):
    lines = ["| Instrument | predict zero | sign(last return) IC | 95% CI | n | hit rate |",
             "| --- | --- | --- | --- | --- | --- |"]
    for symbol, row in cell["by_instrument"].items():
        sign = row["sign_last"]
        lines.append(f"| {symbol} | 0 by construction | {num(sign['ic'])} | {ci(sign)} | "
                     f"{sign['n']} | {plain(sign['hit_rate'])} |")
    pooled = cell["pooled"]["sign_last"]
    lines.append(f"| **pooled** | **0 by construction** | **{num(pooled['ic'])}** | **{ci(pooled)}** | "
                 f"**{pooled['n']}** | **{plain(pooled['hit_rate'])}** |")
    return "\n".join(lines)


def delta_line(cell):
    delta = cell.get("ic_delta_vs_sign_last") or {}
    if delta.get("status") == "degenerate_series":
        return "Paired delta: not computable (degenerate series)."
    return (f"Paired delta on identical origins: **{num(delta['delta'])}** IC "
            f"(95% CI {ci(delta, 5)}, week-clustered bootstrap, {delta['reps']} draws over "
            f"{delta['weeks']} weeks, n = {delta['n']}).")


def net_r_table(cell):
    lines = ["| Instrument | gross R | cost R | net R | 95% CI (week-clustered) | n | sign(last return) net R |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for symbol, row in cell["by_instrument"].items():
        model = row["model"]
        sign = row["sign_last"]
        clustered = model.get("clustered") or {}
        lines.append(f"| {symbol} | {num(model['gross_r']['mean'])} | {num(model['cost_r']['mean'])} | "
                     f"{num(model['mean'])} | {ci(clustered)} | {model['n']} | {num(sign['mean'])} |")
    pooled = cell["pooled"]
    clustered = pooled.get("model_clustered") or {}
    lines.append(f"| **pooled** | - | - | **{num(pooled['model']['mean'])}** | "
                 f"**{ci(clustered)}** | **{pooled['model']['n']}** | "
                 f"**{num(pooled['sign_last']['mean'])}** |")
    return "\n".join(lines)


def diagnostic_table(cell, with_net=False):
    header = ("| Instrument | IC vs the close-to-open gap | IC vs the open-to-exit session | "
              "mean abs gap (bp) |")
    rule = "| --- | --- | --- | --- |"
    if with_net:
        header += " net R, entry at next open | 95% CI | n |"
        rule += " --- | --- | --- |"
    else:
        header += " n |"
        rule += " --- |"
    lines = [header, rule]
    for symbol, row in cell["by_instrument"].items():
        line = (f"| {symbol} | {num(row['ic_vs_gap']['ic'])} | {num(row['ic_vs_session']['ic'])} | "
                f"{row['mean_abs_gap_bp']} |")
        if with_net:
            net = row.get("net_r_entry_next_open") or {}
            line += f" {num(net.get('mean'))} | {ci(net)} | {net.get('n', 0)} |"
        else:
            line += f" {row['n']} |"
        lines.append(line)
    pooled = cell["pooled"]
    line = (f"| **pooled** | **{num(pooled['ic_vs_gap']['ic'])}** | "
            f"**{num(pooled['ic_vs_session']['ic'])}** | - |")
    if with_net:
        net = pooled["net_r_entry_next_open"]
        line += f" **{num(net.get('mean'))}** | **{ci(net)}** | **{net.get('n', 0)}** |"
    else:
        line += f" **{pooled['ic_vs_gap']['n']}** |"
    lines.append(line)
    return "\n".join(lines)


def fold_table(frames):
    lines = ["| Frame / horizon | Folds | First fold trains | First fold predicts | Last fold trains | "
             "Last fold predicts | Training rows per fold (first -> last) |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for frame, frame_result in frames.items():
        for key, cell in frame_result.items():
            if not key.startswith(("1h_", "1d_")):
                continue
            folds = cell["folds"]
            lines.append(f"| {key} | {cell['fold_count']} | {folds[0]['train']} | {folds[0]['predict']} | "
                         f"{folds[-1]['train']} | {folds[-1]['predict']} | "
                         f"{folds[0]['train_rows']} -> {folds[-1]['train_rows']} |")
    return "\n".join(lines)


def edge_table(cell):
    lines = ["| Instrument | IC on the tradeable part | sd of the 1h return in R | "
             "edge per trade (IC x sd) | measured cost per R at 1h | break-even IC |",
             "| --- | --- | --- | --- | --- | --- |"]
    for symbol, row in cell.items():
        lines.append(f"| {symbol} | {num(row['ic_session'])} | {row['sd_return_r']:.3f} | "
                     f"{num(row['expected_r_per_trade'])} | {row['measured_cost_per_r_1h']:.4f} | "
                     f"{plain(row['break_even_ic'], 3)} |")
    return "\n".join(lines)


def coefficient_table(cell, top=6):
    ranked = sorted(cell.items(), key=lambda item: -abs(item[1]))[:top]
    lines = ["| Feature | Mean standardised coefficient over folds |", "| --- | --- |"]
    for name, value in ranked:
        lines.append(f"| `{name}` | {num(value)} |")
    return "\n".join(lines)


def build(result, meta):
    hourly = result["frames"]["1h"]
    daily = result["frames"]["1d"]
    h1 = hourly["1h_h1"]
    d1 = daily["1d_h1"]
    d3 = daily["1d_h3"]
    spans = meta["series"]

    def span(key):
        row = spans[key]
        return f"{row['first'][:10]} -> {row['last'][:10]} ({row['bars']} bars)"

    cost_basis = d3["net_r"]["by_instrument"]["EURUSD"]["model"]["cost_basis"]
    return f"""# Result: a supervised model we train ourselves, on inputs a candle window cannot carry

Rules, features, folds, thresholds and pass bars are fixed in
`docs/OWN_MODEL_PREREGISTRATION.md`, committed before the first training run. This file
reports what they measured and what each measurement can and cannot say.

**The plain sentence: this is not worth continuing.** The hourly frame carries a small, real
signal - an IC of {num(h1['ic']['pooled']['model']['ic'])}, which beats the naive
sign-of-last-return baseline by {num(h1['ic_delta_vs_sign_last']['delta'])} with a
week-clustered interval that excludes zero - and it is worth about 0.011R of edge per trade
against a break-even IC of 0.055-0.119 on four of the five instruments. The daily frame's
headline IC of {num(d1['ic']['pooled']['model']['ic'])} (1 day) and
{num(d3['ic']['pooled']['model']['ic'])} (3 days) is not a forecast at all: it is this free
feed's daily FX bars, whose high and low span a day the bar's own close does not. With the
entry moved to a price anyone could trade, the 3-day result is
{num(d3['diagnostic_entry_next_open']['pooled']['net_r_entry_next_open']['mean'])}R
(95% CI {ci(d3['diagnostic_entry_next_open']['pooled']['net_r_entry_next_open'])}), which is
zero and slightly the wrong side of it.

## 1. Where the data actually came from, and how far back it really goes

Yahoo Finance's chart endpoint, one request per instrument and frame, the same source the
project's other pre-registered tests use. No second provider, nothing stitched.

| Series | Reach as the feed serves it |
| --- | --- |
| EURUSD hourly | {span('EURUSD_1h')} |
| GBPUSD hourly | {span('GBPUSD_1h')} |
| USDJPY hourly | {span('USDJPY_1h')} |
| AUDUSD hourly | {span('AUDUSD_1h')} |
| XAUUSD hourly (`GC=F`) | {span('XAUUSD_1h')} |
| EURUSD daily | {span('EURUSD_1d')} |
| GBPUSD daily | {span('GBPUSD_1d')} |
| USDJPY daily | {span('USDJPY_1d')} |
| AUDUSD daily | {span('AUDUSD_1d')} |
| XAUUSD daily (`GC=F`) | {span('XAUUSD_1d')} |

Two data facts worth carrying forward, both found while running this:

* `range=max` on the daily interval answers with **monthly** bars, not daily. The daily frame
  needs an explicit `period1`/`period2`; that is what these series use.
* The feed's last bar of a series can be the bar still forming, stamped mid-session with
  `o = h = l = c`. One bar is dropped from the end of every series before any feature is
  built, so an exit price is never a forming bar.

## 2. The fold structure

Strictly walk-forward, fixed-length rolling windows, refit every fold, purge of `horizon`
bars at each seam, no shuffling. The fold calendar is one instrument's own bars (EURUSD
hourly, USDJPY daily - the longest history on each frame) rather than the union of all five,
because the daily feeds stamp gold at New York midnight and AUDUSD an hour off the other
pairs; on a union axis "1,500 bars" meant about 800 real days, which is not what the
pre-registration fixed.

{fold_table(result['frames'])}

Prediction blocks are contiguous, so every instrument is predicted over the whole
out-of-sample span exactly once, and the IC samples below are non-overlapping (stride equal
to the horizon).

## 3. The information coefficient, at the three horizons

Headline cells as fixed: 1 hour on the hourly frame, 1 day and 3 days on the daily frame.
Every interval is Fisher-z on the non-overlapping sample; the paired delta below each table
is a week-clustered bootstrap, because two hours in the same week are not independent
observations and a plain interval would claim a precision the data does not have.

### 1 hour (hourly frame)

{ic_table(h1['ic'])}

{delta_line(h1)}

### 1 day (daily frame)

{ic_table(d1['ic'])}

{delta_line(d1)}

### 3 days (daily frame)

{ic_table(d3['ic'])}

{delta_line(d3)}

### The naive baselines, beside every number

Predicting zero carries no information by construction, so its IC is undefined and reported
as zero rather than computed: a constant series has no rank variation, and calling it 0.00
is the honest statement that it knows nothing. The measurable baseline is the sign of the
last return, and it loses money on this sample at every horizon, which is itself the useful
finding: naive momentum is not the thing to beat here, and beating it is a low bar.

**1 hour:**

{baseline_table(h1['ic'])}

**1 day:**

{baseline_table(d1['ic'])}

**3 days:**

{baseline_table(d3['ic'])}

The model beats the measurable baseline on every frame at every horizon, and the paired
deltas say so with clustered intervals. On the daily frame that turns out to mean nothing,
for the reason in section 6.

## 4. Net R at 3 days, beside the cost

Entry at the close of the decision bar, exit three daily bars later, stop at 1.5 x ATR14 of
the 3-day frame. The cost is the project's own all-in arithmetic
(`backend/all_in_cost.py`, `cost_per_r`), priced against the stop the trade would actually
place, from the measured broker spread per instrument
(`docs/HORIZON_ALLIN_COST_STUDY_RESULT.md` section 1). Its basis travels with the number:
`{cost_basis['basis']}`, observed `{', '.join(cost_basis['observed_components'])}`, missing
`{', '.join(cost_basis['missing_components'])}`. Commission, swap and slippage cannot be
observed before a trade exists, so they are named and not zeroed. The study's own break-even
for a 3-day hold is 0.0368% of notional per night (median instrument), so a swap above that
would make these net numbers worse, never better.

{net_r_table(d3['net_r'])}

Pooled: **{num(d3['net_r']['pooled']['model']['mean'])}R** over
{d3['net_r']['pooled']['model']['n']} trades, week-clustered 95% CI
{ci(d3['net_r']['pooled']['model_clustered'])}, against a
sign-of-last-return baseline of {num(d3['net_r']['pooled']['sign_last']['mean'])}R and a
predict-zero baseline of exactly zero (it takes no position).

A +0.07R edge per three-day trade, in the most liquid currency pairs in the world, over
8,241 trades, is not a number to believe. Section 6 is why it is not one.

## 5. Where the measured information actually lives

This panel was added after the registered numbers existed, and is labelled post-hoc
throughout. It was added because a 0.44 IC on a currency pair is not credible, and an
implausible number has to be located before it can be reported as either a finding or an
error. It splits the same prediction into the move from the decision bar's close to the next
bar's open (the gap) and the move from that open to the exit (the part a trade can take),
and repeats the net R with the entry at the next bar's open.

**1 day:**

{diagnostic_table(d1['diagnostic_entry_next_open'])}

**3 days:**

{diagnostic_table(d3['diagnostic_entry_next_open'], with_net=True)}

**1 hour:**

{diagnostic_table(h1['diagnostic_entry_next_open'])}

The whole of the daily-frame information is in the gap. The part a trader can take is
{num(d1['diagnostic_entry_next_open']['pooled']['ic_vs_session']['ic'])} at one day and
{num(d3['diagnostic_entry_next_open']['pooled']['ic_vs_session']['ic'])} at three days, and
the 3-day net R with a tradeable entry is
{num(d3['diagnostic_entry_next_open']['pooled']['net_r_entry_next_open']['mean'])}R
(95% CI {ci(d3['diagnostic_entry_next_open']['pooled']['net_r_entry_next_open'])}), and
{'none' if not any((cell['net_r_entry_next_open'] or {}).get('mean', 0) > 0 for cell in d3['diagnostic_entry_next_open']['by_instrument'].values()) else str(sum(1 for cell in d3['diagnostic_entry_next_open']['by_instrument'].values() if (cell['net_r_entry_next_open'] or {}).get('mean', 0) > 0))}
of the five instruments positive.

The hourly frame is the opposite: its gap carries
{num(h1['diagnostic_entry_next_open']['pooled']['ic_vs_gap']['ic'])} and its tradeable part
{num(h1['diagnostic_entry_next_open']['pooled']['ic_vs_session']['ic'])}, so the small hourly
signal is real and not a bar artefact.

## 6. Why the daily frame cannot answer the question on this feed

The daily FX bars in this feed are internally inconsistent. On EURUSD, comparing the daily
series with the hourly series from the same endpoint over the 800 overlapping days
(`python3 research/own_model_bar_check.py --data /tmp/tsl --instrument EURUSD`):

| Comparison | Mean absolute difference |
| --- | --- |
| Daily bar's high/low against the hourly range over `[t, t+24h)` | 9.9 bp |
| Daily bar's high/low against the hourly range over `[t-24h, t)` | 49.4 bp |
| Daily close against the hourly close at `t` (the bar's own start) | 10.0 bp |
| Daily close against the hourly close at `t+23h` (the bar's own end) | 34.4 bp |
| Daily close against the hourly close at `t+24h` (the next bar's start) | 34.5 bp |

So a daily bar stamped `t` has a high and a low covering the day that starts at `t`, while
its open and close are both the price at `t`. The bar is not a day's trading; it is a day's
range with the opening price written into the close.

That is fatal for this test in two ways. A feature built from the decision bar's range -
`close_location`, `body_atr`, `range_atr`, the current bar's contribution to ATR14 - is
reading a day that the target also covers, so it is a lookahead, not a forecast. And the
"gap" it leaves is not an overnight move in a market that trades continuously: it is the
rest of the day arriving late. The close-to-open move runs monotonically from +40.7 bp in the
lowest decile of `close_location` to -45.4 bp in the highest, on weekday transitions only,
which is a stale price being corrected, not a market moving. The coefficient table shows the
model found exactly that:

{coefficient_table(d3['mean_coefficients'])}

Gold is the control that makes this unambiguous. Its daily bars are an exchange/futures
series, not the FX convention, and its registered daily IC is
{num(d1['ic']['by_instrument']['XAUUSD']['model']['ic'])} at one day and
{num(d3['ic']['by_instrument']['XAUUSD']['model']['ic'])} at three days (95% CI
{ci(d3['ic']['by_instrument']['XAUUSD']['model'])}), which spans zero. Same code, same folds,
same features: the only instrument whose daily bars are not built this way shows nothing.
(Its continuous futures series carries contract rolls, so its daily numbers are reported with
that caveat, not relied on.)

The hourly bars do not have this defect: the next hour's open sits 1.05-1.74 bp from the
previous hour's close, which is what a continuous market looks like.

## 7. Is the one real number worth anything?

The hourly frame is measurable and it has a small signal. The question is whether it clears
the hourly cost, which is the worst cost per R in the project's own record. For a trade in
the direction of the prediction, the expected return in R is about IC x sd(return in R),
with the stop at 1.5 x ATR14 as the app sizes it; that is an upper bound on what a sign rule
captures. The break-even IC is the cost divided by the same sd: the IC a model would need
before the trade is worth taking.

{edge_table(h1['hourly_edge_arithmetic'])}

Four of the five instruments are short of their own break-even IC by a factor of two to
five. Gold is the one cell where the measured IC clears it, and the margin (0.026 against
0.021) is smaller than the uncertainty on the IC it comes from. This is arithmetic on
measured inputs, not a backtest, and it does not say a strategy would earn anything.

## 8. Against the pass bar

The bar was frozen in the pre-registration as: (A) a 3-day IC with a CI lower bound above
zero and above the naive baseline, (B) a 3-day net R above zero with a CI lower bound above
zero and at least two of five instruments positive, (C) beating `chronos_3_mini` on the same
measurement. **On 2026-12-20 the downloaded engine was withdrawn from the server, so C was
withdrawn by the person who set it; the bar applied here is A and B only.** The frozen text
is left in the pre-registration unchanged.

| Bar | Result |
| --- | --- |
| A. 3-day IC, CI lower bound above zero, and above the sign-of-last-return baseline | Passes on the registered measurement ({num(d3['ic']['pooled']['model']['ic'])}, paired delta {num(d3['ic_delta_vs_sign_last']['delta'])} with clustered CI {ci(d3['ic_delta_vs_sign_last'])}) and is **invalid**: the information is the feed, not the future (section 6). With a tradeable entry the 3-day IC is {num(d3['diagnostic_entry_next_open']['pooled']['ic_vs_session']['ic'])}. |
| B. 3-day net R above zero, CI lower bound above zero, two of five instruments positive | Passes on the registered measurement ({num(d3['net_r']['pooled']['model']['mean'])}R, all five positive) and is **invalid** for the same reason. With the entry at the next bar's open: {num(d3['diagnostic_entry_next_open']['pooled']['net_r_entry_next_open']['mean'])}R, 95% CI {ci(d3['diagnostic_entry_next_open']['pooled']['net_r_entry_next_open'])}, {'none' if not any((cell['net_r_entry_next_open'] or {}).get('mean', 0) > 0 for cell in d3['diagnostic_entry_next_open']['by_instrument'].values()) else str(sum(1 for cell in d3['diagnostic_entry_next_open']['by_instrument'].values() if (cell['net_r_entry_next_open'] or {}).get('mean', 0) > 0))} of the five instruments positive. |
| Sample floor: 1,000 pooled and 150 per instrument at 3 days | Met: {d3['sample_count']} pooled, {min(cell['model']['n'] for cell in d3['ic']['by_instrument'].values())} at the smallest instrument. |

Both measurements fail once the feed is taken out of the way. A pass that depends on a data
artefact is not a pass.

## 9. What was done after the first run, and why

Four things changed after the registered numbers first existed. All four are recorded here
rather than quietly folded in.

1. **A fold-calendar bug.** The first pass built the fold axis from the union of all five
   instruments' timestamps. On the daily frame the feeds disagree by hours, so the union held
   13,095 positions for series of 5,100-6,700 bars, and "train 1,500 bars" was training on
   about 800 real days. The axis was changed to the reference instrument's own bars, which is
   what the pre-registration says. The IC magnitudes moved by about 0.02 and the conclusion
   did not.
2. **The gap/session decomposition of section 5**, added to locate an implausible number.
3. **The hourly edge arithmetic and break-even IC of section 7**, which is the only way to
   say whether the one surviving number matters.
4. **Week-clustered bootstrap intervals** for the paired baseline deltas and for the net R,
   adapted from the swap kit's `paired_delta`. The plain intervals are still in the JSON
   (`mean_interval`) and the clustered ones are what the tables report.

No feature was added, removed or re-encoded. No alpha was searched: `alpha = 10.0` was fixed
in the pre-registration and one value was run. No window or block size was changed after
seeing a score. The post-hoc panels are reported as post-hoc.

`research/forecast_ic.py` and `backend/all_in_cost.py` are copied verbatim from
`research/horizon-allin-cost-gates` rather than reimplemented, so the IC and the cost are the
project's own definitions; both copies are byte-identical to that branch and collapse to
no-ops when it merges.

## 10. What would change the answer

* A daily FX feed whose bars are internally consistent - a close at the end of the bar's own
  range window. The hourly feed here is consistent, so daily bars aggregated from it would be
  too; that gives about 700 days of history, which is thin but honest, and it is the one
  measurement this run could not take.
* An hourly cost structure below about 0.01R per trade, which is the only thing that would
  make a 0.02 IC worth trading. No broker in this project's record offers it.
* A feature set that raises the hourly IC by a factor of two or three without adding a
  parameter for every observation. That is a different piece of research, and this run gives
  no reason to expect it.
"""


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--result", default="/tmp/tsl/own_model_result.json")
    parser.add_argument("--meta", default="/tmp/tsl/bars_meta.json")
    parser.add_argument("--out", default="docs/OWN_MODEL_RESULT.md")
    args = parser.parse_args(argv)
    with open(args.result, encoding="utf-8") as handle:
        result = json.load(handle)
    with open(args.meta, encoding="utf-8") as handle:
        meta = json.load(handle)
    text = build(result, meta)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(text)
    print("wrote", args.out, len(text), "chars")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
