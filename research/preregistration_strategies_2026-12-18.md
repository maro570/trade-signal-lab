# Pre-registration: three strategy hypotheses, tested once

Written before any of the three was run, on the owner's instruction (2026-12-18): three
hypotheses, each written down as a rule, each tested once, the answer accepted, and no fourth
search if all three fail.

The point of writing this first is that a result seen before the rule is written is not a test.
Nothing in this file may be changed after the first run. If something in it turns out to be
wrong, it is recorded as a deviation with its reason, and the deviation is reported with the
result.

## Data

- Instruments: EURUSD, XAUUSD, XAGUSD. These are the instruments the deep replay covered and the
  only ones where the cost of a trade is measured rather than assumed.
- Bars: 1h, from the account's own feed (`series_ext/`), 2023-01-01 through the last complete bar
  before the run. The 1h frame is the frame the automated path trades.
- Cost: the measured spread on the entry bar, charged once per trade as a round trip. No
  commission is added because this account's instruments carry none on the tested set; if that
  turns out to be false for one of them, the trade is repriced and the result reported again.
- Gaps: weekend and daily-break bars are absent, not filled. A trade whose entry bar is missing
  is skipped, never shifted.

## Common protocol

Every hypothesis uses the same mechanics so the three are comparable:

- Signal on a closed bar, entry at the next bar's open. No same-bar entry.
- Stop 1.5 x ATR(14) from entry; target 2R; whichever is touched first inside a bar resolves the
  trade, and when both are touched in the same bar the stop wins. This is deliberately the
  pessimistic reading.
- Maximum hold 24 bars, then exit at the close.
- One position at a time per instrument. A new signal while a trade is open is ignored.
- Primary metric: mean net R per trade, where R is the stop distance and net means after cost.
- Secondary: number of trades, win rate, total net R, maximum drawdown in R.
- Effect size: mean net R with a 95% interval from a bootstrap over trades (10,000 resamples).
- Test: two-sided t-test on mean net R against zero, or the bootstrap percentile interval when
  the trade count is under 30.
- Three tests, so Holm correction at family-wise alpha = 0.05. A hypothesis is **kept** only if
  its Holm-adjusted p < 0.05 **and** its mean net R is positive. Everything else is **rejected**.
- A rejected hypothesis is not re-run with different parameters. If all three are rejected, that
  is the result and it is reported as the result.

## Hypothesis A - channel breakout

Rule: long when the bar's close is above the highest high of the previous 20 bars; short when the
close is below the lowest low of the previous 20 bars. Exit per the common protocol.

Why this one: it is the trend hypothesis in its simplest falsifiable form, and it is the shape the
current Donchian strategy already implements, so a rejection would say the trend premise itself is
wrong rather than that the code is.

## Hypothesis B - short-period RSI extreme against the trend

Rule: long when RSI(7) <= 20 and EMA(20) > EMA(50); short when RSI(7) >= 80 and EMA(20) < EMA(50).
The trend condition is there because an oversold reading inside an uptrend and an oversold reading
inside a downtrend are different bets. Exit per the common protocol, including the 2R target.

Known weakness, stated before the run: a 2R target is an unusual exit for mean reversion, and a
mean-reversion entry often gives back the edge to a 2R target. It is kept for comparability with
the other two, and the secondary metrics will show whether the entry was any good independently of
the exit. If the entry shows an effect and the exit destroys it, that is the finding.

## Hypothesis C - FX fixing reversal

The documented effect: order flow into the 16:00 London WM/R fix pushes price in one direction
before the fix, and price partly reverses afterwards.

Data limitation, stated before the run: the fix is a specific 16:00 London instant and our data is
1h bars, so the fix is approximated by the 16:00 London bar. This is an approximation of the study,
not a replication of it, and it is reported as such whatever it shows. It is also testable on
EURUSD only in this sample, because the other two instruments are not in the study's universe, so
its sample is the smallest of the three.

Rule: at the 16:00 London bar, take the opposite side of the sign of the previous 1h bar's return
(if the 15:00-16:00 bar closed up, go short). Exit at the close of the 17:00 London bar. The common
stop and target still apply; if neither is touched, the trade closes on the exit bar.

## What is reported

For each hypothesis: the rule as run, the sample, the trade count, mean net R with its interval,
the adjusted p-value, and kept or rejected. Plus any deviation from this file with its reason, and
the pooled cost drag so the reader can see how much of the result is cost.
