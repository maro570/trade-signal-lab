# Pre-registration: the second design, built from the properties of the engines we looked at

Status: written 2026-12-20, committed before any v2 training run and before any v2 IC or net
R existed. `docs/OWN_MODEL_RESULT.md` reports the first design and is not changed by this
one. The commit that adds this file contains no result.

## What is being asked

The first design was a plain ridge on engineered features, and it found a real hourly IC of
about 0.02 that does not clear the hourly cost. The instruction now is to take the best
property of every engine the project has looked at and build on that - the properties, not
the weights. Nothing is downloaded.

| Property borrowed | Where it comes from | How it is built here |
| --- | --- | --- |
| a probabilistic output, not a point estimate | Chronos (q10/median/q90) | three linear quantile models per fold, pinball loss, on the risk-normalised return; coverage of the q10-q90 band is measured, not assumed |
| cross-instrument awareness as an input | Moirai (multivariate) | each of the other four instruments' `ret_1`, `ret_5` and `vol_20` at the same timestamp, twelve inputs |
| small and fast on CPU | TTM | the whole thing is linear algebra in numpy; the runtime is measured and reported against a budget fixed below |
| a long lookback, not a short window | TimesFM | `ret_60`, `ret_250`, `vol_250`, `dist_sma250` added to the feature set |
| training that targets the rank correlation | Reverso | a second head fitted to the within-fold, within-instrument rank of the forward return rather than to its level |
| a representation built for the candle | Kronos | upper wick, lower wick and body as fractions of the bar's range, plus the last five bodies' signed pressure |

The guardrail, which is part of the specification: **the model is allowed to fail.** No
choice below is made because it raised a score, because no score exists yet. If the result is
that this design does not beat predicting zero, that is the finding and it gets reported.

## Frames and data (fixed)

Same source as the first design: Yahoo Finance's chart endpoint, the five instruments, one
provider, nothing stitched.

- **Hourly frame**: `interval=1h&range=730d`, 2024-03-04 (gold 2024-07-29) to 2026-12-18.
  Horizon 1 hour. This is the frame the first design showed to be internally consistent, and
  it is the primary measurement.
- **Aggregated daily frame (new)**: daily bars built from that same hourly series, by UTC
  date - open is the first hour's open, high and low are the day's extremes, close is the
  last hour's close. Horizons 1 day and 3 days. This frame exists because the first design
  showed the provider's own daily FX bars are not a day's trading (high and low over the day,
  open and close at its start), so they cannot be used. Aggregating the consistent series
  removes that defect by construction. It also costs history: about 717 days, of which the
  first 250 are the warmup for the longest lookback.
- One bar is dropped from the end of every series before any feature is built, as before: the
  feed's last bar can be the bar still forming.

## Frozen feature list (36 inputs)

Every input is computed at the decision bar `t` from bars up to and including `t`. ATR is
Wilder's ATR(14) on the frame in use.

Own-bar and calendar (16):
`ret_1`, `ret_5`, `ret_20`, `vol_20`, `vol_100`, `atr14_pct`, `range_atr`, `body_atr`,
`close_location`, `dist_sma20`, `dist_sma100`, `atr_percentile_250`, `trend_sign`,
`xs_corr_60`, and the frame's calendar pair (`tod_sin`/`tod_cos` hourly, `dow_sin`/`dow_cos`
daily).

Long lookback (4, the TimesFM property): `ret_60`, `ret_250`, `vol_250`, `dist_sma250`.

Cross-instrument (12, the Moirai property): for each of the four other instruments, that
instrument's `ret_1`, `ret_5` and `vol_20` at the same timestamp. When another instrument has
no bar at that timestamp its three inputs are zero and the row is kept, which is the same
convention the first design used for its cross-sectional mean.

Candle representation (3, the Kronos property): `upper_wick_frac`, `lower_wick_frac`,
`body_frac` - each divided by the bar's own range, with a zero range giving 0.0 - and
`pressure_5`, the sum of the last five bars' `body_atr`. Four inputs, and 16 + 4 + 12 + 4 =
36 in total. The first design's `xs_ret_5` is dropped: it is exactly the mean of the twelve
explicit cross-instrument inputs, and keeping it would enter the same thing twice.

Cut, with the reason: nothing else from the first design's list changes, so the first
design's cuts stand - no spread input (no bid/ask in a free feed), no per-pair correlation
block (collinear, twenty parameters), no 24 hour-of-day dummies.

## Frozen model

Two heads per (frame, horizon), both linear, both refit per fold, both fixed here:

- **Ranking head**: ridge regression on the target "within-fold, within-instrument rank of the
  forward return", mapped to (-1, 1) as `2 * (rank - 0.5) / n`. Ranks are computed inside each
  fold's training rows only, per instrument, so no fold sees another fold's distribution. This
  is the head the IC is measured on: fitting a linear model to ranks maximises rank agreement
  on the training window, which is the statistic being reported.
- **Quantile head**: three linear quantile regressions (q = 0.10, 0.50, 0.90) by pinball-loss
  subgradient descent, on the forward return in units of the entry bar's own ATR - the same
  target the first design used. Fixed schedule: 600 iterations, step `0.5 / sqrt(t + 1)`,
  ridge penalty `alpha = 10.0` scaled by `1/n` to match the ranking head's penalty. No early
  stopping, no learning-rate search. The median is reported as a second IC estimate; the
  q10-q90 band's coverage is measured against the realised return.

`alpha = 10.0` for both heads, the same value the first design fixed. Nothing is tuned.

## Validation (fixed)

Strictly walk-forward, contiguous, refit every fold, purge of `horizon` bars at each seam, no
shuffling. Fold calendar from one reference instrument's own bars.

| Frame | Train | Predict | Reference |
| --- | --- | --- | --- |
| hourly | 8,000 bars | 1,000 bars | EURUSD |
| aggregated daily | 250 bars | 50 bars | USDJPY |

## Measurements (fixed)

1. **IC** of the ranking head, per instrument and per horizon, on non-overlapping samples,
   with `n` and a Fisher-z 95% interval, using the project's `research/forecast_ic.py`.
2. **Paired delta** against the sign-of-last-return baseline on identical origins, with a
   week-clustered bootstrap (1,000 draws), the same instrument the first design used.
3. **Paired delta against the first design** on the identical hourly origins, same clustered
   bootstrap: did the borrowed properties buy anything measurable?
4. **Coverage** of the q10-q90 band against the realised risk-normalised return, per
   instrument and pooled. 80% is the honest target; a band that covers 40% or 95% is a wrong
   distribution and is reported as such.
5. **Net R at 3 days** on the aggregated daily frame: entry at the decision bar's close, exit
   three bars later, stop 1.5 x ATR14 of the 3-day frame, cost from
   `backend/all_in_cost.cost_per_r` with the project's measured spreads and the basis named.
   Week-clustered 95% interval. The frame is continuous, so the close-to-next-open gap is
   reported beside it as the check that the entry is a price that exists.
6. **Runtime**: seconds per fold and total, against a budget of 60 seconds per fold on two
   cores. The TTM property is a claim about cost, so it is measured.

## Pass bar, fixed now

- **A. Information (hourly).** Pooled IC with 95% CI lower bound above zero, and a paired
  delta against the sign-of-last-return baseline whose clustered CI lower bound is above zero.
- **B. Cost (hourly).** The measured IC clears the break-even IC (measured cost per R divided
  by the sd of the return in R) on at least three of the five instruments. The first design
  managed one.
- **C. Cost (3 days).** Pooled net R above zero with a week-clustered CI lower bound above
  zero, on at least 500 pooled and 100 per instrument non-overlapping trades; below that
  floor the cell is reported as underpowered, not as a pass or a fail.
- **D. Better than the first design.** The paired delta against the first design's hourly
  prediction has a clustered CI lower bound above zero.

"Worth continuing" requires A and B, plus either C or an explicit underpowered note, plus D.
Anything else is a no, and the sentence says so.

## Prohibited, fixed now

No tuning of alpha, of the iteration count, of the step schedule, of the feature set, or of
the fold sizes after a result exists. No dropping an instrument. No second target. No using
the quantile spread as a trade filter (that would be a threshold search). No re-run with a
different frame if the first one disappoints. If a step cannot be done honestly it is left out
and named.
