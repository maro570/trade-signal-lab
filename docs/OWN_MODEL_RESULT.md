# Result: a supervised model we train ourselves, on inputs a candle window cannot carry

Rules, features, folds, thresholds and pass bars are fixed in
`docs/OWN_MODEL_PREREGISTRATION.md`, committed before the first training run. This file
reports what they measured and what each measurement can and cannot say.

**The plain sentence: this is not worth continuing.** The hourly frame carries a small, real
signal - an IC of +0.0201, which beats the naive
sign-of-last-return baseline by +0.0439 with a
week-clustered interval that excludes zero - and it is worth about 0.011R of edge per trade
against a break-even IC of 0.055-0.119 on four of the five instruments. The daily frame's
headline IC of +0.4410 (1 day) and
+0.2134 (3 days) is not a forecast at all: it is this free
feed's daily FX bars, whose high and low span a day the bar's own close does not. With the
entry moved to a price anyone could trade, the 3-day result is
-0.0068R
(95% CI [-0.0154, +0.0017]), which is
zero and slightly the wrong side of it.

## 1. Where the data actually came from, and how far back it really goes

Yahoo Finance's chart endpoint, one request per instrument and frame, the same source the
project's other pre-registered tests use. No second provider, nothing stitched.

| Series | Reach as the feed serves it |
| --- | --- |
| EURUSD hourly | 2024-03-04 -> 2026-12-18 (17201 bars) |
| GBPUSD hourly | 2024-03-04 -> 2026-12-18 (17204 bars) |
| USDJPY hourly | 2024-03-04 -> 2026-12-18 (17105 bars) |
| AUDUSD hourly | 2024-03-04 -> 2026-12-18 (17272 bars) |
| XAUUSD hourly (`GC=F`) | 2024-07-29 -> 2026-12-18 (13705 bars) |
| EURUSD daily | 2003-12-01 -> 2026-12-19 (5982 bars) |
| GBPUSD daily | 2003-12-01 -> 2026-12-19 (5994 bars) |
| USDJPY daily | 2000-01-03 -> 2026-12-18 (7001 bars) |
| AUDUSD daily | 2006-05-15 -> 2026-12-19 (5358 bars) |
| XAUUSD daily (`GC=F`) | 2000-08-30 -> 2026-12-18 (6602 bars) |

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

| Frame / horizon | Folds | First fold trains | First fold predicts | Last fold trains | Last fold predicts | Training rows per fold (first -> last) |
| --- | --- | --- | --- | --- | --- | --- |
| 1d_h1 | 20 | 2001-01-03 00:00 -> 2006-10-04 23:00 | 2006-10-05 23:00 -> 2007-09-20 23:00 | 2019-04-28 23:00 -> 2025-01-28 00:00 | 2025-01-29 00:00 -> 2026-01-19 00:00 | 3714 -> 7444 |
| 1d_h3 | 20 | 2001-01-03 00:00 -> 2006-10-04 23:00 | 2006-10-05 23:00 -> 2007-09-20 23:00 | 2019-04-28 23:00 -> 2025-01-28 00:00 | 2025-01-29 00:00 -> 2026-01-19 00:00 | 3706 -> 7434 |
| 1h_h1 | 8 | 2024-03-19 00:00 -> 2025-07-03 13:00 | 2025-07-03 14:00 -> 2025-09-01 14:00 | 2025-05-06 14:00 -> 2026-08-27 09:00 | 2026-08-27 10:00 -> 2026-10-26 11:00 | 37116 -> 39433 |

Prediction blocks are contiguous, so every instrument is predicted over the whole
out-of-sample span exactly once, and the IC samples below are non-overlapping (stride equal
to the horizon).

## 3. The information coefficient, at the three horizons

Headline cells as fixed: 1 hour on the hourly frame, 1 day and 3 days on the daily frame.
Every interval is Fisher-z on the non-overlapping sample; the paired delta below each table
is a week-clustered bootstrap, because two hours in the same week are not independent
observations and a plain interval would claim a precision the data does not have.

### 1 hour (hourly frame)

| Instrument | IC | 95% CI | n | Hit rate | IC vs risk-normalised return |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.0217 | [-0.0001, +0.0436] | 8030 | 0.507 | +0.0179 |
| EURUSD | +0.0242 | [+0.0023, +0.0461] | 8000 | 0.509 | +0.0222 |
| GBPUSD | +0.0243 | [+0.0024, +0.0462] | 8003 | 0.504 | +0.0256 |
| USDJPY | +0.0028 | [-0.0192, +0.0248] | 7953 | 0.512 | +0.0025 |
| XAUUSD | +0.0249 | [+0.0022, +0.0476] | 7442 | 0.511 | +0.0189 |
| **pooled** | **+0.0201** | **[+0.0102, +0.0300]** | **39428** | **0.509** | - |

Paired delta on identical origins: **+0.0439** IC (95% CI [+0.02321, +0.06396], week-clustered bootstrap, 1000 draws over 69 weeks, n = 39428).

### 1 day (daily frame)

| Instrument | IC | 95% CI | n | Hit rate | IC vs risk-normalised return |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.5320 | [+0.5115, +0.5519] | 4856 | 0.707 | +0.5571 |
| EURUSD | +0.5382 | [+0.5182, +0.5575] | 5000 | 0.709 | +0.5655 |
| GBPUSD | +0.5580 | [+0.5387, +0.5768] | 5012 | 0.706 | +0.5650 |
| USDJPY | +0.5597 | [+0.5404, +0.5784] | 5000 | 0.721 | +0.5823 |
| XAUUSD | +0.0624 | [+0.0343, +0.0904] | 4850 | 0.526 | +0.0598 |
| **pooled** | **+0.4410** | **[+0.4309, +0.4510]** | **24718** | **0.675** | - |

Paired delta on identical origins: **+0.4693** IC (95% CI [+0.44396, +0.49380], week-clustered bootstrap, 1000 draws over 1007 weeks, n = 24718).

### 3 days (daily frame)

| Instrument | IC | 95% CI | n | Hit rate | IC vs risk-normalised return |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.2645 | [+0.2185, +0.3092] | 1619 | 0.590 | +0.2800 |
| EURUSD | +0.2557 | [+0.2103, +0.3000] | 1667 | 0.592 | +0.2702 |
| GBPUSD | +0.2686 | [+0.2235, +0.3125] | 1671 | 0.585 | +0.2748 |
| USDJPY | +0.2988 | [+0.2545, +0.3419] | 1667 | 0.600 | +0.3015 |
| XAUUSD | +0.0137 | [-0.0351, +0.0624] | 1617 | 0.489 | +0.0165 |
| **pooled** | **+0.2134** | **[+0.1927, +0.2340]** | **8241** | **0.572** | - |

Paired delta on identical origins: **+0.2172** IC (95% CI [+0.18147, +0.25304], week-clustered bootstrap, 1000 draws over 1007 weeks, n = 8241).

### The naive baselines, beside every number

Predicting zero carries no information by construction, so its IC is undefined and reported
as zero rather than computed: a constant series has no rank variation, and calling it 0.00
is the honest statement that it knows nothing. The measurable baseline is the sign of the
last return, and it loses money on this sample at every horizon, which is itself the useful
finding: naive momentum is not the thing to beat here, and beating it is a low bar.

**1 hour:**

| Instrument | predict zero | sign(last return) IC | 95% CI | n | hit rate |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | 0 by construction | -0.0413 | [-0.0631, -0.0194] | 8030 | 0.481 |
| EURUSD | 0 by construction | -0.0260 | [-0.0478, -0.0040] | 8000 | 0.484 |
| GBPUSD | 0 by construction | -0.0371 | [-0.0589, -0.0152] | 8003 | 0.483 |
| USDJPY | 0 by construction | -0.0137 | [-0.0356, +0.0083] | 7953 | 0.493 |
| XAUUSD | 0 by construction | -0.0123 | [-0.0350, +0.0104] | 7442 | 0.495 |
| **pooled** | **0 by construction** | **-0.0238** | **[-0.0336, -0.0139]** | **39428** | **0.487** |

**1 day:**

| Instrument | predict zero | sign(last return) IC | 95% CI | n | hit rate |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | 0 by construction | -0.0372 | [-0.0652, -0.0091] | 4856 | 0.481 |
| EURUSD | 0 by construction | -0.0281 | [-0.0558, -0.0004] | 5000 | 0.488 |
| GBPUSD | 0 by construction | +0.0051 | [-0.0226, +0.0328] | 5012 | 0.509 |
| USDJPY | 0 by construction | -0.0493 | [-0.0769, -0.0216] | 5000 | 0.466 |
| XAUUSD | 0 by construction | -0.0314 | [-0.0595, -0.0033] | 4850 | 0.481 |
| **pooled** | **0 by construction** | **-0.0282** | **[-0.0407, -0.0158]** | **24718** | **0.485** |

**3 days:**

| Instrument | predict zero | sign(last return) IC | 95% CI | n | hit rate |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | 0 by construction | -0.0196 | [-0.0683, +0.0291] | 1619 | 0.494 |
| EURUSD | 0 by construction | -0.0062 | [-0.0542, +0.0418] | 1667 | 0.489 |
| GBPUSD | 0 by construction | +0.0271 | [-0.0209, +0.0750] | 1671 | 0.514 |
| USDJPY | 0 by construction | +0.0020 | [-0.0460, +0.0500] | 1667 | 0.489 |
| XAUUSD | 0 by construction | -0.0234 | [-0.0721, +0.0254] | 1617 | 0.487 |
| **pooled** | **0 by construction** | **-0.0038** | **[-0.0254, +0.0178]** | **8241** | **0.495** |

The model beats the measurable baseline on every frame at every horizon, and the paired
deltas say so with clustered intervals. On the daily frame that turns out to mean nothing,
for the reason in section 6.

## 4. Net R at 3 days, beside the cost

Entry at the close of the decision bar, exit three daily bars later, stop at 1.5 x ATR14 of
the 3-day frame. The cost is the project's own all-in arithmetic
(`backend/all_in_cost.py`, `cost_per_r`), priced against the stop the trade would actually
place, from the measured broker spread per instrument
(`docs/HORIZON_ALLIN_COST_STUDY_RESULT.md` section 1). Its basis travels with the number:
`all_in_partial`, observed `spread`, missing
`commission, swap, slippage`. Commission, swap and slippage cannot be
observed before a trade exists, so they are named and not zeroed. The study's own break-even
for a 3-day hold is 0.0368% of notional per night (median instrument), so a swap above that
would make these net numbers worse, never better.

| Instrument | gross R | cost R | net R | 95% CI (week-clustered) | n | sign(last return) net R |
| --- | --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.0961 | +0.0055 | +0.0906 | [+0.0702, +0.1105] | 1619 | -0.0062 |
| EURUSD | +0.0894 | +0.0024 | +0.0869 | [+0.0676, +0.1072] | 1667 | -0.0012 |
| GBPUSD | +0.0858 | +0.0023 | +0.0836 | [+0.0626, +0.1038] | 1671 | +0.0102 |
| USDJPY | +0.0943 | +0.0037 | +0.0905 | [+0.0710, +0.1110] | 1667 | +0.0005 |
| XAUUSD | +0.0127 | +0.0019 | +0.0109 | [-0.0157, +0.0349] | 1617 | -0.0036 |
| **pooled** | - | - | **+0.0728** | **[+0.0605, +0.0837]** | **8241** | **+0.0000** |

Pooled: **+0.0728R** over
8241 trades, week-clustered 95% CI
[+0.0605, +0.0837], against a
sign-of-last-return baseline of +0.0000R and a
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

| Instrument | IC vs the close-to-open gap | IC vs the open-to-exit session | mean abs gap (bp) | n |
| --- | --- | --- | --- | --- |
| AUDUSD | +0.5995 | +0.0065 | 43.08 | 4856 |
| EURUSD | +0.6093 | +0.0163 | 34.7 | 5000 |
| GBPUSD | +0.6261 | +0.0244 | 33.54 | 5012 |
| USDJPY | +0.6326 | +0.0353 | 36.45 | 5000 |
| XAUUSD | +0.0909 | +0.0206 | 34.78 | 4850 |
| **pooled** | **+0.5305** | **+0.0151** | - | **24718** |

**3 days:**

| Instrument | IC vs the close-to-open gap | IC vs the open-to-exit session | mean abs gap (bp) | net R, entry at next open | 95% CI | n |
| --- | --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.5366 | -0.0087 | 42.56 | -0.0011 | [-0.0184, +0.0161] | 1619 |
| EURUSD | +0.5531 | -0.0180 | 34.6 | -0.0042 | [-0.0221, +0.0136] | 1667 |
| GBPUSD | +0.5836 | -0.0238 | 33.22 | -0.0144 | [-0.0317, +0.0030] | 1671 |
| USDJPY | +0.5921 | -0.0145 | 38.05 | -0.0128 | [-0.0313, +0.0057] | 1667 |
| XAUUSD | +0.0788 | -0.0128 | 33.03 | -0.0013 | [-0.0250, +0.0224] | 1617 |
| **pooled** | **+0.4835** | **-0.0143** | - | **-0.0068** | **[-0.0154, +0.0017]** | **8241** |

**1 hour:**

| Instrument | IC vs the close-to-open gap | IC vs the open-to-exit session | mean abs gap (bp) | n |
| --- | --- | --- | --- | --- |
| AUDUSD | -0.0002 | +0.0213 | 1.74 | 8030 |
| EURUSD | +0.0032 | +0.0217 | 1.05 | 8000 |
| GBPUSD | +0.0122 | +0.0206 | 1.14 | 8003 |
| USDJPY | +0.0277 | +0.0010 | 0.44 | 7953 |
| XAUUSD | -0.0367 | +0.0255 | 1.48 | 7442 |
| **pooled** | **+0.0014** | **+0.0194** | - | **39428** |

The whole of the daily-frame information is in the gap. The part a trader can take is
+0.0151 at one day and
-0.0143 at three days, and
the 3-day net R with a tradeable entry is
-0.0068R
(95% CI [-0.0154, +0.0017]), and
none
of the five instruments positive.

The hourly frame is the opposite: its gap carries
+0.0014 and its tradeable part
+0.0194, so the small hourly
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

| Feature | Mean standardised coefficient over folds |
| --- | --- |
| `close_location` | -0.2284 |
| `body_atr` | +0.1166 |
| `vol_100` | +0.0670 |
| `ret_20` | -0.0555 |
| `atr14_pct` | -0.0462 |
| `ret_1` | -0.0459 |

Gold is the control that makes this unambiguous. Its daily bars are an exchange/futures
series, not the FX convention, and its registered daily IC is
+0.0624 at one day and
+0.0137 at three days (95% CI
[-0.0351, +0.0624]), which spans zero. Same code, same folds,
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

| Instrument | IC on the tradeable part | sd of the 1h return in R | edge per trade (IC x sd) | measured cost per R at 1h | break-even IC |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.0213 | 0.550 | +0.0117 | 0.0655 | 0.119 |
| EURUSD | +0.0217 | 0.538 | +0.0117 | 0.0310 | 0.058 |
| GBPUSD | +0.0206 | 0.542 | +0.0112 | 0.0300 | 0.055 |
| USDJPY | +0.0010 | 0.488 | +0.0005 | 0.0344 | 0.070 |
| XAUUSD | +0.0255 | 0.481 | +0.0123 | 0.0101 | 0.021 |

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
| A. 3-day IC, CI lower bound above zero, and above the sign-of-last-return baseline | Passes on the registered measurement (+0.2134, paired delta +0.2172 with clustered CI [+0.1815, +0.2530]) and is **invalid**: the information is the feed, not the future (section 6). With a tradeable entry the 3-day IC is -0.0143. |
| B. 3-day net R above zero, CI lower bound above zero, two of five instruments positive | Passes on the registered measurement (+0.0728R, all five positive) and is **invalid** for the same reason. With the entry at the next bar's open: -0.0068R, 95% CI [-0.0154, +0.0017], none of the five instruments positive. |
| Sample floor: 1,000 pooled and 150 per instrument at 3 days | Met: 8241 pooled, 1617 at the smallest instrument. |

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
