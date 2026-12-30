# Result: the pre-registered calendar-timing and session-open tests

**Nothing passed.** Eleven cells, sixteen tests, and not one clears the bar that
`PREREGISTRATION.md` fixed before the run. One cell (turn-of-month) reaches +0.097R net per trade
over 22 years and 2,087 trades, but it fails the training stage, it fails the whole-sample
significance bar, it is gold and nothing else, and it does not survive the multiple-testing
correction. That is the honest reading: the calendar and the session clock do not give an entry
edge on free data either.

Rules, cells, split, cost model and pass bar were fixed in `PREREGISTRATION.md` before any number
was computed. Nothing below was re-tuned, and no cell outside that list was run.

## All eleven cells

Pooled over 8 instruments (EURUSD, GBPUSD, USDJPY, USDCHF, AUDUSD, USDCAD, NZDUSD, XAUUSD), cost =
the broker's measured spread, R = 1.5 x ATR14 at entry, standard errors clustered by event date.
`mean` is net R per trade in the traded direction; train / confirm / validate are the chronological
60 / 20 / 20 splits; `gross` is the long-side gross before cost; `cost` is the spread in R.

| cell | trades | mean net R | t | train | confirm | validate | gross | cost | +inst |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A1 month-end | 2,087 | -0.0017 | -0.07 | -0.010 (-0.3) | -0.012 (-0.2) | +0.032 (+0.6) | +0.0062 | 0.0088 | 1/8 |
| A2 turn-of-month | 2,087 | +0.0969 | +1.94 | +0.044 (+0.6) | +0.162 (+1.7) | +0.190 (+2.2) | +0.1046 | 0.0088 | 7/8 |
| A3 Monday | 8,933 | -0.0136 | -3.10 | -0.014 (-2.2) | -0.006 (-0.7) | -0.021 (-2.8) | +0.0050 | 0.0086 | 0/8 |
| A4 Tuesday | 9,047 | +0.0018 | +0.43 | +0.003 (+0.5) | +0.004 (+0.5) | -0.004 (-0.6) | +0.0104 | 0.0086 | 4/8 |
| A5 Wednesday | 9,046 | -0.0101 | -2.19 | -0.009 (-1.5) | -0.011 (-1.0) | -0.012 (-1.4) | +0.0015 | 0.0086 | 2/8 |
| A6 Thursday | 9,015 | -0.0119 | -2.31 | -0.012 (-1.7) | -0.003 (-0.3) | -0.021 (-2.0) | +0.0033 | 0.0086 | 2/8 |
| A7 Friday | 4,375 | -0.0001 | -0.01 | -0.007 (-0.4) | +0.024 (+0.8) | -0.003 (-0.1) | -0.0058 | 0.0080 | 4/8 |
| B1 London +2h | 5,535 | -0.0644 | -4.17 | -0.062 (-3.1) | -0.051 (-1.5) | -0.084 (-2.4) | +0.0084 | 0.0721 | 0/8 |
| B2 London +6h | 5,527 | +0.0081 | +0.22 | +0.011 (+0.2) | +0.065 (+0.9) | -0.055 (-0.7) | +0.0809 | 0.0720 | 2/8 |
| B3 New York +2h | 5,545 | -0.0610 | -3.12 | -0.036 (-1.4) | -0.110 (-2.5) | -0.089 (-2.2) | -0.0005 | 0.0602 | 1/8 |
| B4 New York +6h | 5,544 | -0.0405 | -1.43 | -0.019 (-0.5) | -0.106 (-1.6) | -0.040 (-0.6) | +0.0201 | 0.0602 | 3/8 |

Pass bar, from the pre-registration: 300/100/100 trades per split, train mean > 0 with |t| >= 2,
confirm and validate positive with t >= 1, whole sample mean >= +0.05R with |t| >= 2.95, 60% of
instruments positive, and beating the drift control. No cell passes; A2 clears the trade-count,
confirm and validate conditions but fails the training stage and the whole-sample bar.

## Family A: the calendar

**Month-end (A1) is nothing.** Entering at the last close of the month and exiting at the first
close of the next, long the non-dollar side: -0.0017R per trade, t = -0.07, one instrument of
eight positive. The gross move across the turn is +0.006R, which is smaller than the 0.009R
spread.

**Turn-of-month (A2) is the one interesting number, and it does not pass.** Four days held (enter
two days before month end, exit on the third trading day of the new month), long the non-dollar
side: +0.0969R net per trade over 2,087 trades, t = +1.94, seven of eight instruments positive,
and +0.076R above the drift control. It fails on three counts:

1. **The training stage is flat.** 2005-2018 gives +0.044R with t = 0.62. The whole result lives
   after 2019: 2019-2022 +0.190R, 2023-2026 +0.195R. A pre-registered test does not get to move
   its start date after the fact.
2. **The whole-sample bar is t >= 2.95 and the cell reaches 1.94.** The bootstrap check below sets
   the same bar at 3.10.
3. **It is gold, and only gold.** Post-hoc, and reported only as a warning: XAUUSD alone is
   +0.224R; the other seven instruments together are +0.037R with t = 0.94. A gold-only
   turn-of-month effect on a 22-year series is one cell out of many, and the pre-registration
   exists to stop exactly this being called a result.

**Day of week is nothing, in either direction.** The long-side gross for every weekday is between
-0.006R and +0.010R, which is the same as zero at these sample sizes, and the 0.0086R spread is
larger than all of it. Monday is the only weekday with a t past 2 and it is *negative*
(-0.0136R, t = -3.10): shorting Monday loses, because the gross is zero and the cost is not.

## Family B: the session opens

**The first hour after the London or New York open does not forecast the next hours.** The gross
numbers are the whole story, because the cost at 1h is 0.060-0.072R per trade:

| cell | gross R | gross t | cost R | net R |
| --- | --- | --- | --- | --- |
| B1 London +2h | +0.0084 | +0.55 | 0.0721 | -0.0644 |
| B2 London +6h | +0.0809 | +2.21 | 0.0720 | +0.0081 |
| B3 New York +2h | -0.0005 | -0.02 | 0.0602 | -0.0610 |
| B4 New York +6h | +0.0201 | +0.71 | 0.0602 | -0.0405 |

- **Continuation of the London open hour** carries +0.008R before cost, which is nothing, and
  -0.064R after. **Reversal of it is worse**, -0.079R: the sign of the first London hour has no
  information, so fading it just pays the spread from the other side.
- **New York is the same**: gross -0.0005R at 2h and +0.020R at 6h, both indistinguishable from
  zero, both negative after cost. Reversal at New York is -0.060R.
- **The one gross number above 2** is London +6h at +0.081R (t = 2.21). It is smaller than the
  0.072R cost, it comes from two instruments (EURUSD +0.156, USDJPY +0.144) out of eight, and its
  confirm and validate splits are +0.065 and -0.055. It is the same shape as every earlier
  thread in this project: a gross effect that cost erases, with no breadth behind it.

The drift control makes the same point from the other side: taking the first-hour direction but
entering at a random bar pays -0.070R (the spread), and the continuation rule pays -0.064R. The
rule is the spread, nothing more.

## Multiple testing

Sixteen tests were run (11 cells; A3-A7 counted twice because either sign was available). The
Bonferroni bar at 0.05 is |t| = 2.95. The correlation-aware check - a block bootstrap over event
dates, 5,000 resamples, 20-date blocks, resampling under the null of no mean effect - puts the
95th percentile of the best |t| across the 16 tests at **3.10**. The best |t| observed is 4.17, on
B1, and it is a *loss* (the continuation rule paying the spread). The best positive cell, A2, is at
1.94. Nothing is close.

## What this run fixed, and one correction

The first execution of the script had a sign bug: when the weekday cells' direction was flipped
from long to short after the training stage, the cost term was flipped with it, which credited the
spread instead of charging it. It was caught before any result was written down, fixed, and the
study was re-run with the pre-registration unchanged. The corrected weekday numbers are the ones
in the table (all of them lose). The raw trade files are `trades_A.csv` and `trades_B.csv`, the
script is `calendar_session_test.py`, and `results.json` holds every split and per-instrument
figure.

## Limits of this test

- The hourly series is Yahoo's, 2024-03 to 2026-12 only - two years, one regime. The session
  cells therefore have about 720 event dates each, which is enough to detect a 0.05R effect but
  not to say anything about how a session effect behaves across decades. The daily calendar cells
  do have 22 years.
- Gold is the futures contract (`GC=F`), not the broker's spot XAUUSD. This project's earlier
  source check passed gold on its one-bar changes, and the same proxy is used here.
- Cost is the measured spread only. Swap and slippage are not in these numbers; they would make
  the negative cells worse and the positive cell smaller.
- The session rule uses the hour *containing* each open (08:00 London, 09:00 New York). A rule
  built on the first 30 minutes would need a finer series than free data provides beyond 60 days.

## Verdict

Both families fail, and they fail in the way the earlier families failed: what gross edge exists
is smaller than the spread, and the one cell with a real-looking number is gold over four days a
month, out of sample in the wrong direction before 2019, and not significant once the number of
tests is counted. With this, the search for an entry rule on free data is finished for the
families this project can build: price shape, calendar timing, session opens, carry, funding,
positioning, news and cross-asset lead have all now been tested the same way and all have failed.
