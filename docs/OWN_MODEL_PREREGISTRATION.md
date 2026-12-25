# Pre-registration: a supervised model we train ourselves, on inputs a candle window cannot carry

Status: written 2026-12-20, committed before any training run and before any IC or net-R
number existed. The commit that adds this file contains no result. Every threshold, fold
boundary, feature and pass bar below is fixed here; if a later commit changes one, the git
history shows the order.

## The question, and why it is worth a run

The pretrained engine (`chronos_3_mini`) reads one thing: the raw candle window of one
instrument. A model trained in-house can read things that window does not contain - several
lookbacks at once, a risk-normalised target, the other four instruments on the same
timestamp, the calendar. That difference is the entire reason to build one, so the test has
to be: does a model with those inputs carry information that clears the cost of trading?

The premise is tested, not assumed. If the answer is that it does not beat predicting zero,
that is the answer and the work stops there.

## Instruments and data (fixed)

- **Source**: Yahoo Finance chart endpoint (`query1.finance.yahoo.com/v8/finance/chart`), the
  same source and the same hourly window the project's two pre-registered tests use
  (`docs/MOMENTUM_1H_PREREGISTRATION.md`, `research/FORECAST_STRENGTH_1H_PREREGISTRATION.md`).
  One source for all five instruments. Nothing is stitched from a second provider.
- **Instruments (5)**: EURUSD, GBPUSD, USDJPY, AUDUSD, XAUUSD. Gold is served only as the
  futures proxy `GC=F`, which is what the project's cost study also used ("XAUUSD (futures
  proxy)"). No instrument is added or dropped after a number exists.
- **Hourly frame**: `interval=1h&range=730d`. Reach: EURUSD/GBPUSD/USDJPY/AUDUSD from
  2024-03-04, gold from 2024-07-29, all to 2026-12-18. About 17.2k bars per FX instrument.
- **Daily frame**: `interval=1d` with explicit `period1`/`period2`. Reach as the feed actually
  serves it: USDJPY from 2000-01, gold from 2000-08, EURUSD and GBPUSD from 2003-12, AUDUSD
  from 2006-05. About 5.4k-7.0k bars per instrument. (`range=max` returns monthly bars, not
  daily; it is not used.)
- **Timestamps and conventions**: UTC epochs as the feed returns them, used as the bar's open
  time. FX daily bars are stamped 00:00 UTC (AUDUSD at 23:00 UTC); gold futures daily bars are
  stamped at New York midnight (04:00/05:00 UTC). This is one provider's convention applied
  consistently, not two conventions merged. The calendar feature for the daily frame is
  day-of-week from the bar's own UTC date, which is invariant to that offset.
- **Gaps**: bars the feed does not have are gaps. A row is dropped unless every input it needs
  is present, so no feature is computed across a missing bar.

## Frozen feature list

Every feature is computed at the decision bar `t` from bars up to and including `t`'s close,
and nothing later. ATR is Wilder's ATR(14) on the frame in use. `ret_k` is the log return over
`k` bars. `vol_k` is the sample standard deviation of the 1-bar log return over the last `k`
bars.

| # | Feature | Why it is in |
| --- | --- | --- |
| 1 | `ret_1` | the bar just closed; short-horizon reversal or continuation |
| 2 | `ret_5` | one-week (hourly frame: one session) drift |
| 3 | `ret_20` | one-month (hourly frame: one day) drift |
| 4 | `vol_20` | current realised volatility, short |
| 5 | `vol_100` | current realised volatility, long - a regime input the candle window alone does not normalise for |
| 6 | `atr14_pct` | ATR as a percent of price: the instrument's own current scale |
| 7 | `range_atr` | (high - low) / ATR14 at `t`: whether this bar was unusual for this instrument |
| 8 | `body_atr` | (close - open) / ATR14 at `t` |
| 9 | `close_location` | (close - low) / (high - low) at `t`: where the bar closed in its range |
| 10 | `dist_sma20` | (close - SMA20) / ATR14: stretch from the short mean, in risk units |
| 11 | `dist_sma100` | (close - SMA100) / ATR14: stretch from the long mean |
| 12 | `atr_percentile_250` | where ATR14 sits in its own trailing 250-bar distribution, in [0,1]: a scale-free regime marker |
| 13 | `trend_sign` | sign(SMA20 - SMA100): the trend state the daily gate in `backend/entry_gates.py` uses |
| 14 | `xs_ret_5` | mean `ret_5` of the other four instruments at the same timestamp: the dollar/session factor a single candle window cannot see |
| 15 | `xs_corr_60` | correlation of own `ret_1` with that equal-weight cross-sectional mean over the last 60 bars: how much of this instrument's move is the common factor right now |
| 16 | `tod_sin` | hour of day, cyclical, hourly frame only |
| 17 | `tod_cos` | hour of day, cyclical, hourly frame only |
| 18 | `dow_sin` | day of week, cyclical, daily frame only |
| 19 | `dow_cos` | day of week, cyclical, daily frame only |

That is 17 inputs on the hourly frame and 17 on the daily frame (features 16-19 are split by
frame; the count differs by which pair applies, not by instrument).

### Cut from the candidate list, with the reason

- **Spread relative to its own recent distribution: cut.** No free bar feed carries a bid or
  ask. The project's spread history exists only on the broker's server, and
  `docs/HORIZON_ALLIN_COST_STUDY_RESULT.md` §5 records the same limit ("the spread half of the
  rule ... cannot be measured offline"). Estimating a spread from bar ranges would be
  inventing the input.
- **Per-pair cross-instrument correlations (four per instrument): cut.** Twenty pairwise
  parameters on a few thousand rows, collinear with each other and with `xs_ret_5`. The single
  aggregate correlation `xs_corr_60` carries the same information with one parameter.
- **Hour of day as 24 dummies: cut, replaced by two cyclical terms.** The same information at
  two parameters instead of 24, which matters at this sample size.
- **Day of week on the hourly frame, hour of day on the daily frame: cut.** Redundant within
  the frame they would be added to.
- **Anything computed from bars after `t`: not admitted.** No centred windows, no
  whole-sample normalisation, no target-derived scaling. The ATR that normalises the target is
  the ATR at `t`, which is known at the decision.

No feature is added, removed or re-encoded after a score exists.

## Model (fixed)

- **Ridge regression**, closed form, on standardised features, refit per fold. Implementation
  is numpy in `research/own_model_walkforward.py`; no new dependency.
- **`alpha = 10.0`, fixed here, not tuned.** No other alpha is run, and no alpha is chosen
  after seeing a result. One alpha and one result is the honest version of this test.
- **One model per (frame, horizon)**, pooled across the five instruments so the cross-sectional
  features have something to learn from. Pooling needs a comparable target, hence:
- **Target**: forward log return over `h` bars, divided by `atr14_pct` at `t` - i.e. the return
  in units of the instrument's own current risk. This is the quantity a fixed-risk position
  earns, and it is what makes one pooled model meaningful across EURUSD and gold.
- **Not a tree ensemble or an MLP.** With a few thousand training rows per fold and a signal
  this small, extra capacity is a way to fit noise, and this environment has no sklearn. The
  smallest model that can express the cross-sectional interaction is the one to test first.

## Validation (fixed)

- **Strictly walk-forward, fixed-length rolling windows, refit each fold.**
  - Hourly frame: train 8,000 bars, predict the next 1,000, roll by 1,000.
  - Daily frame: train 1,500 bars, predict the next 250, roll by 250.
- **Embargo**: the last `h` rows of every training window are dropped, so no training target
  extends past the first predicted bar.
- **No shuffling, ever.** Folds are contiguous in time and reported as a table.
- **Folds are counted and reported.** A fold whose training window is short of its size is not
  run.

## Measurements (fixed)

1. **IC** - Spearman rank correlation between the prediction and the realised forward return,
   per instrument and per horizon, on **non-overlapping** samples only (stride = horizon), with
   `n` and a Fisher-z 95% interval, reusing `research/forecast_ic.py`'s `information_coefficient`
   and `fisher_interval` rather than a second implementation. Headline cells: **1h on the hourly
   frame; 1d and 3d on the daily frame.** A diagnostic column repeats the IC against the
   risk-normalised return, since that is the target the model was fitted to.
2. **Net R after all-in cost at 3 days**, on the daily frame, non-overlapping (stride 3):
   direction = sign(prediction), entry at the close of `t`, exit at the close of `t+3`, stop
   distance = 1.5 x ATR14 of the 3-day frame at `t`, `R = direction x (exit - entry) / stop`,
   `cost_R = spread_pct / (1.5 x ATR3d_pct at t)`, `net_R = R - cost_R`.
   - `spread_pct` is the project's own measured broker spread per instrument from
     `docs/HORIZON_ALLIN_COST_STUDY_RESULT.md` §1 (EURUSD 0.00485%, GBPUSD 0.00483%,
     USDJPY 0.00803%, AUDUSD 0.01468%, gold 0.00648%), through the same `cost_per_r` arithmetic
     `backend/all_in_cost.py` implements. Nothing is re-estimated here.
   - **Swap is not observable offline** and is therefore excluded and named, exactly as the cost
     study does. The cost study's own break-even is quoted beside the result: a 3-day hold keeps
     its advantage below about 0.037% of notional per night (median instrument), so a swap above
     that would worsen these net numbers, not improve them.
3. **Naive baselines, beside every number**: (a) predict zero - a constant, so its IC is
   undefined and reported as zero information with hit rate 0.5; (b) predict the sign of the
   last return (`sign(ret_1)`) - a real, measurable baseline. Both are also run through the same
   net-R arithmetic so a zero result is visible as zero.

## Pass bar, fixed now

All three are required for "worth continuing":

- **A. Information**: pooled 3-day IC with 95% CI lower bound > 0, and a point estimate larger
  than the `sign(ret_1)` baseline's 3-day IC.
- **B. Cost**: pooled mean net R at 3 days > 0 with 95% CI lower bound > 0, and at least two of
  the five instruments positive.
- **C. Beats the pretrained engine** on the same IC measurement, same instruments, same dates.
  `chronos_3_mini` cannot run in this environment (1.07 GB checkpoint, ~42 s CPU per inference,
  and `docs/HORIZON_ALLIN_COST_STUDY_RESULT.md` §3 records that the IC path is built but unrun),
  so **C is reported as unmeasured, not as passed**. A model that has not beaten the engine on a
  measurement nobody has taken does not replace the engine.

Sample floor: at least 1,000 non-overlapping 3-day observations pooled and 150 per instrument,
else the run is reported as underpowered instead of scored.

## Prohibited, fixed now

No alpha search. No feature added or removed after a score. No alternative window or block
size. No per-instrument model or threshold. No extra instrument. No second target. No re-run
after seeing the IC or net R. If a step cannot be done honestly it is left out and named.
