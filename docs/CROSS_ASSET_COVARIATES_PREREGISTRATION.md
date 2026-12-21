# Pre-registered test: do other instruments make the engine better?

Status: written 2026-12-21, before any number for this test was computed. The commit that adds
this file contains no result. If a later commit changes the bar below, the git history shows
the order.

## The question

Every forecasting engine in this project is the same shape of thing: a transformer pretrained
on generic series, handed one instrument's closes, asked for the next few bars. Fourteen of the
sixteen open models surveyed on 2026-12-21 are that shape, and the whole open zoo sits inside a
7.8% MASE band on GIFT-Eval. Adding a fifteenth does not change the input.

There is exactly one capability difference among them that is not cosmetic: some of them take
other series and known covariates as input, and the two we already run - chronos-3-mini and
chronos-2 - are among them. Chronos-3 takes multivariate input, past and future covariates, a
32k context and 103 quantiles. Today we feed it one instrument.

So the question is not "which model", it is: **does the euro-dollar move carry information from
the other instruments on the same feed, and does the engine find it when it is given them?**

If the answer is no, the cross-asset line is closed and no new engine of this family can
reopen it. If the answer is yes, it is the first thing in this project that has ever beaten a
forecast that never moves.

## The two arms

Both arms use `amazon/chronos-3-mini`, the checkpoint the Demo path already runs, unmodified.
No fine-tuning, no prompt steering, no parameter change.

- **Arm A - today's input.** One series: the target's closes, with its own open/high/low/volume
  as past covariates, exactly as `backend/chronos3_research.py` sends them.
- **Arm B - the same engine, more input.** The same target and the same covariates, plus the
  other instruments' closes as past covariates.

Past covariates only. Future-known covariates do not exist for price: a future bar's close is
the thing being forecast, and feeding it would be the look-ahead bias this project already
tested for once.

## Targets, fixed here

1. `EURUSD` 1h - the primary target.
2. `GBPUSD` 1h - a replication on a second, correlated major. It is named now so that a win on
   the first cannot be reported alone.

Two targets, both declared. No third target is added after the numbers are seen.

## Covariates, fixed here

For EURUSD: `USDX` (the broker's dollar index if it serves one, otherwise `DX-Y.NYB` from the
data source below), `USDJPY`, `USDCHF`, `USDCAD`, `XAUUSD`, `US500`.

For GBPUSD: the same list with `GBPUSD` removed and `EURUSD` added, since EURUSD is the
covariate for GBPUSD that GBPUSD is for EURUSD.

A covariate that fails the data checks below is excluded and named in the result. If fewer than
three covariates survive, the test does not run and says so rather than running on a thinner
panel and reporting it as the same experiment.

## The data

The engine's own history is short: the broker serves roughly 370 hourly bars, about two weeks.
That is not a test. Hourly history comes from the same source the 1h momentum test used,
Yahoo Finance's chart endpoint (`interval=1h`, `range=730d`), and it must pass the same two
checks against the broker's own candles on the overlapping window before it is used:

1. The level offset is measured and set aside. A constant offset is harmless to a rule that
   reads changes.
2. After the offset is removed, the one-bar change correlation must be at least 0.90 and the
   mean absolute one-bar disagreement at most 0.10 ATR(14). A series that fails either check is
   not used, and the result names it.

Bars are aligned on the timestamp. A bar is used only when every series in the arm has a bar at
that timestamp: the arms see exactly the same evaluation bars, so the comparison is paired.

## How it is scored

- Context: 512 closed bars in, three bars out, forecast taken at the close of the evaluation
  bar.
- Evaluation bars are non-overlapping (step of 3 bars), so the errors are not three copies of
  the same forecast.
- At most 300 evaluation bars per window per arm, sampled evenly across the window and fixed
  before the first call. The cap is stated so that a longer window cannot be read as a stronger
  result.

Per window and per arm: mean absolute error of the forecast return, the error of the driftless
forecast (0% return) on the same bars, skill = 1 - error / baseline error, directional accuracy,
and the paired t-statistic on the per-bar difference in absolute error between B and A
(negative means B is closer).

## The split

Contiguous by date, fixed now: the earliest 40% of the aligned window is **search**, the next
30% is **confirm**, the last 30% is **validate**. Nothing is chosen in search except whether the
run is well-formed; the covariate list is fixed above and is not re-chosen.

## The decision rule, stated before the result

Arm B is adopted only if all of these hold:

1. `skill_B > skill_A` in **confirm** and in **validate**, on both targets.
2. The paired t-statistic for B being closer than A is at least 2.0 in **confirm** and in
   **validate**, on both targets.
3. `skill_B > 0` in **confirm** and in **validate**, on both targets - the arm has to be better
   than doing nothing, not only better than the other arm.

Any one of them failing closes the cross-asset line. The result is then reported as a negative
result, the engine inventory stays as it is, and no new engine is installed on the strength of
"maybe a bigger one would find it".

## Cost

Skill is measured in percent of price, and percent of price is not money. Every window also
reports the measured median round-trip cost per R for that instrument and timeframe, from the
app's own cost store, and the skill converted to R terms. A forecast edge that is real but
smaller than the round-trip cost is a negative result for trading purposes even when it is a
positive result for forecasting, and the report says which one it is.

## What this test does not do

- It does not tune anything. No parameter search, no covariate selection after the fact.
- It does not add instruments, timeframes or targets after seeing numbers.
- It does not claim that a win on EURUSD and GBPUSD generalises to the rest of the universe. It
  would justify the same test on the rest, run the same way.
- It does not touch the live decision path. It is research output, recorded as such.
