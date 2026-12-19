# Pre-registration: holding horizon, all-in cost, and four entry gates

This file fixes the eight rules before any of them is measured. Each rule is stated with the
threshold it uses and where that threshold comes from, so that the result can be read as a
test of the rule rather than as a search that produced one. The study that measures them is
`research/horizon_cost_study.py` and its numbers are in
`docs/HORIZON_ALLIN_COST_STUDY_RESULT.md`.

**What the commit history can and cannot show.** These rules were written before the study
script was run. The branch is one review unit, so the ordering is a statement here rather
than something a reader can prove from commit timestamps. What is checkable is the other
half: every threshold below appears once, as a constant, with no alternatives in the file
and no loop over candidate values anywhere in the study. Nothing was tuned after a number
came back.

## 1. Holding horizon in days

A position is entered once and held for a fixed number of days, then closed at the horizon's
close. The horizon is a system parameter (`TSL_HOLDING_HORIZON_DAYS`), not a property of the
frame, and its default is **3 days**.

Why three: one day is short enough that a single news day decides the trade, and a week is
long enough that the forecast's own decay would be unmeasured by this project. Three days is
between them, it is what a forecast with a multi-day horizon is for, and it is a round
number that was not selected from a grid.

The mechanism that makes the horizon bite: one entry per instrument per horizon window. A
scan that runs every few minutes may not re-enter the same instrument every cycle, so the
number of trades a year falls from about 2,000 to about 84, and the spread is paid 84 times
instead of 2,000.

## 2. All-in cost

Every trade carries four components: **spread**, **commission**, **swap for the number of
nights actually held**, and **slippage**. Each is observed or absent; a missing component is
named, never set to zero, and the basis travels with the total. The reported figure is the
**realised** one - the mean and the total of what the rows paid - with the median kept only
as a diagnostic of the distribution.

The ledger's per-instrument pruning decision moves from the median cost per R to the
realised (mean) cost per R, because the account pays every row and not the middle one.

## 3. Information coefficient

Rank correlation between the forecast and the return that followed it, per instrument and
per horizon, each row with its sample size and a Fisher-z 95% interval. The bar for reading
a cell: **n >= 30** to report it and **n >= 384** to place a 0.10 correlation inside a
±0.10 interval. A cell below the bar is reported as insufficient, not as zero.

Nothing about the engine is reconstructed here: the input is the engine's own stored
forecasts (`forecast_monitor.forecast_observations`), where the origin close, the forecast
close and the resolved actual close are already recorded.

## 4. Daily trend gate (entry only)

Daily closes aggregated by UTC day. Trend is **up** when the last close is above the 50-day
simple average **and** that average is higher than it was 10 days ago; **down** when the
mirror holds; **flat** otherwise. A BUY is allowed only in an up trend and a SELL only in a
down trend. It never flips a direction, moves a level or changes a size.

50 days is the conventional medium-term window and 10 days is two trading weeks; a slope over
a shorter window is mostly noise. Fewer than 60 daily closes is not a trend, and the gate
abstains rather than refusing.

## 5. Spread and volatility filter

**Spread:** refuse when the quoted spread is above the **90th percentile** of the
instrument's own last **200** recorded spreads. Two hundred samples is ten times the count at
which one wide hour can decide the percentile. Fewer samples, or no quote, is an abstention.

**Volatility:** ATR(14) as a fraction of the close, ranked inside its own trailing **250**
bars; refuse when the rank is in the top **10%** or the bottom **10%**. Ten percent each side
is the smallest tail that still holds enough bars to be a tail.

Both gates can only remove an entry.

## 6. Limit instead of market entries

The limit sits **one spread inside** the market price: the offset is the spread itself, which
is the cost the limit is trying to avoid, so there is no free parameter. A buy fills when the
next bar's low reaches the limit, a sell when its high does.

**Every attempt is counted.** A limit study that reports only its fills is a study of the
entries the market happened to favour, so the fill rate, the mean improvement on fills and
the mean move given up on misses are reported together.

## 7. Rollover exclusion

The daily settlement window is excluded from entries: **21:00-22:00 UTC** by default, and
configurable (`TSL_ROLLOVER_WINDOW_UTC`), because the study that motivates it must be able to
move it.

## 8. Deflated Sharpe

Bailey and Lopez de Prado's deflated Sharpe: the probability that the observed Sharpe exceeds
what **N** null trials would be expected to produce, where N is the number of configurations
this project has actually scored. N = **982** (981 from the 2026-12-16 three-stage sweep plus
the pre-registered 1h momentum test), and the trial-Sharpe variance comes from the same
sweep. A result is reported as surviving only at a probability of 0.95 or above.

## What is measured, and on what data

* Bars: Yahoo Finance daily (about 10 years) and hourly (about 2 years) for the 15 FX pairs
  the momentum test used plus gold and silver. The metals are the front futures contract,
  which is a proxy for the broker's spot price and is labelled as one everywhere it appears.
  A level offset between sources is harmless to every measure here, because each is computed
  inside one series.
* Spread: the cost per R the project already measured on the broker's own feed at the 1h slot
  (`docs/MOMENTUM_1H_RESULT.md`), converted back to a percent of price through the 1h ATR it
  was measured against. This is the one measured cost input available offline.
* Swap, commission and slippage are **not** observable offline: the broker's rate is per
  account and per day. The study therefore reports the **swap per night at which the longer
  horizon stops paying**, rather than inventing a rate.

## Pass bars, fixed now

1. **Horizon:** the measured cost per R at 3 days is at least **5x** lower than at the 1h
   slot, and the Sharpe drag falls by the same order.
2. **All-in cost:** the model reports all four components and names the missing ones; a
   partial cost is never presented as a complete one.
3. **IC:** a cell is only read as informative if its interval excludes zero at n >= 30.
4. **Trend gate:** the gate is only enabled for entries if the up-minus-down difference in
   forward return has |t| >= 2. Otherwise it is implemented, reported, and left off.
5. **Spread/volatility:** the same |t| >= 2 bar for the tails it removes.
6. **Limit entries:** the fill rate is reported and the missed-move mean is not smaller than
   the improvement on fills; otherwise the limit is not an improvement in expectation.
7. **Rollover:** the excluded window's share of the day is reported and the measurement must
   be free of the free-data reset artifact at 21:00 UTC, or it is reported as contaminated.
8. **Deflated Sharpe:** the best cell in the study is reported with its deflated probability,
   whatever that probability is.
