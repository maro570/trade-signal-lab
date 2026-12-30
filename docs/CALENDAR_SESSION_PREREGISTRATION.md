# Pre-registered test: calendar timing and session-open entries

Status: written 2026-12-30, before any number from this study was computed. The commit that adds
this file contains no result. `calendar_session_test.py` and `RESULT.md` are the files that follow
it, and their mtimes and the git history show the order.

## What is being tested, and why it needs a test

Two families of entry rules this project has never tested, requested on 2026-12-30:

1. **Calendar timing.** End-of-month / start-of-month flows (rebalancing), and day of week, on the
   major FX pairs and gold.
2. **Session opens.** The first hour after the London and New York opens, and whether that hour
   continues or reverses.

Every earlier test in this project used price shape (momentum, breakouts, sweeps, ICT, engine
forecasts). These two use only the clock. They are the last free-data families on the request, so
they are tested once, properly, and the answer closes the question either way.

## Instruments (fixed here, not chosen later)

Eight: EURUSD, GBPUSD, USDJPY, USDCHF, AUDUSD, USDCAD, NZDUSD, XAUUSD.
Source symbols: Yahoo `EURUSD=X, GBPUSD=X, JPY=X, CHF=X, AUDUSD=X, CAD=X, NZDUSD=X`, and `GC=F`
for gold (spot gold is not served by the source; the futures contract is used and is named as
such everywhere below).

## Data

- **Daily bars**: Yahoo chart endpoint, `interval=1d`, 2005-01-01 to 2026-12-30. About 5,400 bars
  per instrument (AUDUSD starts 2006-05-15; XAUUSD has 5,529).
- **Hourly bars**: same endpoint, `interval=1h`, `range=730d`, 2024-03-14 to 2026-12-30 (XAUUSD
  hourly from 2024-08-08).
- Both are sources this project already uses. The hourly series passed the pre-registered source
  check against the broker's own 1h candles in `docs/MOMENTUM_1H_RESULT.md` (level offset set
  aside, one-bar change correlation >= 0.90, disagreement <= 0.10 ATR), and gold was the futures
  proxy there too. That verdict is inherited; no new source check is run.
- Cleaning, fixed in advance: bars with a null open or close are dropped; Sunday daily bars are
  dropped; a trade is kept only if the exit bar exists at the exact expected hour or day.
  ATR(14) needs 14 prior bars, so events before that are dropped.

## Cost: the broker's measured spread, one per round trip

Spread from the app's own cost store, as reported in `docs/HORIZON_ALLIN_COST_STUDY_RESULT.md` §1:

| Instrument | Spread % | Instrument | Spread % |
| --- | --- | --- | --- |
| EURUSD | 0.00485 | USDCAD | 0.01560 |
| GBPUSD | 0.00483 | USDCHF | 0.01593 |
| USDJPY | 0.00803 | NZDUSD | 0.02367 |
| AUDUSD | 0.01468 | XAUUSD (futures proxy) | 0.00648 |

Cost in R per trade = spread% / (1.5 x ATR14% at entry). One spread per round trip, the same
convention as the project's cost store. R itself = 1.5 x ATR14 at entry, the multiple the app
places.

## The cells: 11, and nothing outside this list is computed

### Family A - calendar, daily bars, one trade per instrument per event, entered at a daily close

- **A1 month-end.** Enter at the close of the last trading day of the month, exit at the close of
  the first trading day of the next month. Direction is fixed by the hypothesis, not chosen: long
  the non-USD side (long EURUSD, GBPUSD, AUDUSD, NZDUSD, XAUUSD; short USDJPY, USDCHF, USDCAD),
  i.e. the dollar weakens across the turn.
- **A2 turn-of-month.** Same fixed direction, wider window: enter at the close of the
  second-to-last trading day of the month, exit at the close of the third trading day of the next
  month.
- **A3-A7 Monday, Tuesday, Wednesday, Thursday, Friday.** Enter at that weekday's close, exit at
  the next trading day's close. No hypothesis fixes a direction here, so the direction is chosen
  on the training segment only (the sign of that cell's train mean net R), then frozen. Both signs
  count as separate tests in the multiplicity correction.

### Family B - session opens, hourly bars, one trade per instrument per session per day

- **Session definition.** London = the hourly bar starting at 08:00 Europe/London. New York = the
  hourly bar starting at 09:00 America/New_York, the bar that contains the 09:30 cash open. The
  first-hour move is that bar's close minus its open.
- **Entry** at the close of that bar, in the direction of the first-hour move (continuation).
  **Exit** H hours later, at that bar's close. If the first-hour move is exactly zero, no trade.
- **B1** London, H = 2. **B2** London, H = 6. **B3** New York, H = 2. **B4** New York, H = 6.
- Continuation and reversal are one test, not two: a significantly negative mean *is* the reversal
  rule, and is reported as that.

## The statistic

Per trade: net R = [ direction x (exit/entry - 1) - spread% ] / (1.5 x ATR14% at entry).

Each cell is aggregated to a per-event-date series: for each date, the mean net R across the
instruments that traded that date. The mean and its t are computed on that date series, so the
standard error is clustered by date by construction. This matters: the eight instruments are
highly correlated on the same day, and treating each trade as independent would inflate t by
roughly the square root of the effective number of independent instruments. Trade-count-weighted
means are also reported for reference, but they are not what the bar is judged on.

## The baselines

1. **"The price stayed the same"**: 0 net R. Every cell is compared with it.
2. **The drift control**: the same instrument, same holding length, entered at every bar rather
   than only at the event bar, in the direction the cell takes, in the same R unit. That is what
   the instrument pays on average for being held that long, so a calendar or session effect must
   beat it, not only zero. Without this control, any long-biased cell in a drifting instrument
   would look like an entry edge.

## The split

By event date, chronological: **train** = the first 60% of event dates, **confirm** = the next
20%, **validate** = the last 20%. Roughly 2005-2018 / 2019-2022 / 2023-2026 for Family A, and
2024-03 to 2025-11 / 2025-11 to 2026-06 / 2026-06 to 2026-12 for Family B. The direction of
A3-A7 is chosen on train only and frozen before confirm and validate are looked at.

## The pass bar: all of these, or the cell fails

1. At least 300 pooled trades in train, 100 in confirm, 100 in validate.
2. Train: mean net R > 0, clustered |t| >= 2.0.
3. Confirm: mean net R > 0, clustered t >= 1.0, same direction.
4. Validate: mean net R > 0, clustered t >= 1.0, same direction.
5. Whole sample: mean net R >= +0.05R and clustered |t| >= 2.95, which is Bonferroni at 0.05 over
   the 16 tests this study runs (11 cells, with A3-A7 counted twice for their two possible signs).
6. At least 60% of the 8 instruments positive, each with 50+ trades.
7. Beats the drift control: mean net R minus the drift control's mean R > 0.

Then, as a second and correlation-aware correction, a block bootstrap over event dates (5,000
resamples, blocks of 20 consecutive event dates, dates resampled within each family) recomputes
every test statistic per resample; the observed best |t| must exceed the 95th percentile of the
resampled max |t|. A cell that passes 1-7 but not this is reported as "passed the cell bars,
failed the multiple-testing reality check", not as a result.

## What happens after the run

One run. No parameter is re-tuned, no window is moved, no cell outside this list is computed, and
no direction is re-chosen after a result is seen. If nothing passes, that is the result, and it
closes this family of free-data entries the way the earlier tests closed the others.
