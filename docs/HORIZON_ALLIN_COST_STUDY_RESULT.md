# Result: horizon, all-in cost, and four entry gates

Rules, thresholds and pass bars are fixed in
`docs/HORIZON_ALLIN_COST_AND_ENTRY_GATES_PREREGISTRATION.md`. This file reports what they
measured on real bars and what each measurement can and cannot say.

The short version: the horizon is the change that matters and it is large - the same spread
costs about **9x** less per trade at three days than at the one-hour slot, and the annual
drag falls by more than an order of magnitude. The trend gate does not separate forward
returns at all. The volatility rule as specified removes the best-performing tail. The limit
entry loses far more on its misses than it gains on its fills. The best cell in the study
does not survive deflation for the number of trials this project has run. The engine's own
forecast is not measured here, and the IC path that measures it is built but unrun.

## 1. The holding horizon

Cost per R and its annual drag, pooled over the 16 instruments with a measured 1h cost:

| Horizon | Instruments | Mean cost per R | Mean Sharpe drag a year | Median cost per R |
| --- | --- | --- | --- | --- |
| 1h | 16 | 0.0588 | 3.412 | 0.0579 |
| 1d | 16 | 0.0103 | 0.411 | 0.0095 |
| 3d | 16 | 0.0063 | 0.081 | 0.0058 |
| 5d | 16 | 0.005 | 0.039 | 0.0046 |

The drag is `cost_per_r x sqrt(trades a year) / sigma_R`, with `sigma_R` measured from the
same bars as the spread of the horizon return divided by the 1.5-ATR risk unit; it is not a
backtest and says nothing about whether the forecast is right. It says what one trade costs
relative to what it can lose, and how often that is paid.

Read against the figure that motivated the change: at about 2,000 trades a year a cost of
roughly 0.01R per trade is about 0.45 Sharpe a year, and the measured **daily** drag is 0.41,
which is the same statement. The hourly frame is the one that is not survivable: at 0.0588R
per trade the same arithmetic gives **3.41** Sharpe a year of drag. The horizon is worth more
than any forecast improvement this project has found, because it divides the number of times
the cost is paid.

Per instrument, cost per R by horizon (spread implied from the measured 1h cost per R and the
1h ATR):

| Instrument | Spread % | 1h | 1d | 3d | 5d |
| --- | --- | --- | --- | --- | --- |
| AUDJPY | 0.01311 | 0.0451 | 0.0079 | 0.0048 | 0.0037 |
| AUDUSD | 0.01468 | 0.0655 | 0.0095 | 0.0058 | 0.0046 |
| CADJPY | 0.01311 | 0.0521 | 0.0089 | 0.0054 | 0.0042 |
| CHFJPY | 0.01247 | 0.0579 | 0.0104 | 0.0064 | 0.0050 |
| EURCAD | 0.01154 | 0.0658 | 0.0110 | 0.0068 | 0.0054 |
| EURCHF | 0.02505 | 0.1249 | 0.0309 | 0.0192 | 0.0150 |
| EURJPY | 0.01006 | 0.0459 | 0.0078 | 0.0048 | 0.0038 |
| EURUSD | 0.00485 | 0.0310 | 0.0044 | 0.0027 | 0.0021 |
| GBPJPY | 0.00961 | 0.0411 | 0.0065 | 0.0040 | 0.0031 |
| GBPUSD | 0.00483 | 0.0300 | 0.0037 | 0.0023 | 0.0018 |
| NZDJPY | 0.01723 | 0.0613 | 0.0106 | 0.0065 | 0.0051 |
| NZDUSD | 0.02367 | 0.1122 | 0.0151 | 0.0092 | 0.0072 |
| USDCAD | 0.01560 | 0.0887 | 0.0155 | 0.0096 | 0.0075 |
| USDCHF | 0.01593 | 0.0748 | 0.0137 | 0.0085 | 0.0067 |
| USDJPY | 0.00803 | 0.0344 | 0.0063 | 0.0038 | 0.0030 |
| XAUUSD (futures proxy) | 0.00648 | 0.0101 | 0.0030 | 0.0017 | 0.0013 |

## 2. All-in cost, and the swap it can afford

The model (`backend/all_in_cost.py`) carries spread, commission, swap for the nights held and
slippage, reports the realised mean and total, and names a missing component instead of
zeroing it. Only the spread is observable before a trade exists, so the other three are
recorded as missing on a candidate and filled from the account's own deals once it exists.

Swap is not observable offline, so the study reports the **breakeven**: the swap per night, in
percent of notional, at which the longer horizon's saving is spent.

| Horizon | Min | Median | Max |
| --- | --- | --- | --- |
| 1 day | 0.0156% | 0.0619% | 0.1522% |
| 3 days | 0.0108% | 0.0368% | 0.0880% |

A three-day horizon keeps its advantage against any swap below about 0.037% of notional per
night (median instrument). Whether the broker charges less than that is unmeasured here and
is the one input that could reverse this item.

## 3. The information coefficient

Not measured. `research/forecast_ic.py` reads the engine's own resolved forecasts from
`forecast_monitor.forecast_observations`, computes the rank correlation per instrument and
horizon with a Fisher-z interval, and refuses to report a cell below its minimum sample. It
is unit-tested, but this environment has no forecast journal and cannot run the engine
(Chronos-3-mini needs its 1.07 GB checkpoint and about 42 seconds of CPU per inference), so
no IC number appears here. The command and the sample it needs are in the PR body.

## 4. The daily trend gate

Forward three-day returns by the gate's own trend state, pooled over the instrument list:

| Trend state | Share of days | Mean forward 3d return | t |
| --- | --- | --- | --- |
| up | 41.52% | 0.02572% | 2.48 |
| down | 34.28% | 0.03617% | 3.32 |
| flat | 24.2% | 0.04479% | 3.78 |

Up minus down: **-0.01045%**, t = **-0.69**.

The gate does not separate forward returns. All three states are positive (the pooled drift),
the difference between them is a hundredth of a percent and indistinguishable from zero, and
the gate would have blocked **58.5%** of BUY entries to buy
nothing measurable. It is implemented as specified, exposed in the analysis response and on
the candidate, and **not enabled** for live entries: the pass bar was |t| >= 2 and it is not
close.

## 5. The spread and volatility filter

Forward three-day returns by where the entry bar's ATR sits in its own trailing distribution:

| Bucket | Share of bars | Mean forward 3d | Mean absolute move | t |
| --- | --- | --- | --- | --- |
| bottom 10% | 16.42% | -0.02% | 0.65562% | -1.58 |
| middle | 71.86% | 0.02812% | 0.80462% | 3.82 |
| top 10% | 11.72% | 0.12923% | 1.22184% | 4.1 |

The rule as pre-registered removes both tails. The measurement says the **top tail is the
best** bucket, not the worst: it carries the largest mean forward return (t = 4.1) and
the largest moves. Removing it would remove the trades with the most to gain. The bottom tail
is the one with a negative mean, and even that is short of the bar (t = -1.58).

So the gate is implemented exactly as fixed, with the tail fraction configurable, and it is
**not enabled** for entries. Enabling the top-tail half would be acting against this
measurement.

The spread half of the rule is implemented and cannot be measured offline: it needs the
instrument's own recorded spread history, which exists only on the running server.

## 6. Limit instead of market entries

One spread inside the market, filled by the next daily bar, non-overlapping three-day windows:

| | |
| --- | --- |
| Attempts | 27680 |
| Filled | 20065 (72.49%) |
| Missed | 7615 |
| Mean improvement on fills | 0.012815% |
| Mean move given up on misses | 0.817743% |

The limit saves about 0.013% when it fills and gives up about 0.82% when it does not: a miss
costs roughly **64x** what a fill saves. The pass bar said the missed-move mean must not be
smaller than the improvement, and it fails by two orders of magnitude.

Two caveats that do not rescue it. The fill model is optimistic - a touch fills, with no queue
and no partial fill - so the real fill rate is lower and the real loss from misses is larger.
And this is measured at a daily horizon with a one-spread offset; a smaller offset would fill
more often and save less, which moves along the same trade-off rather than off it.

The rule is implemented and its misses are counted wherever it is used, so a limit result can
never be reported without its fill rate. On this evidence it is not a default.

## 7. The rollover window

Excluded window: **21:00-22:00 UTC**,
**4.17%** of the day, now configurable
(`TSL_ROLLOVER_WINDOW_UTC`).

Per UTC hour on the hourly series, the three largest mean absolute one-hour moves were
13:00 (0.13817%), 12:00 (0.13087%), 11:00 (0.1187%);
the quietest were 20:00 (0.05813%), 3:00 (0.06208%), 19:00 (0.06431%).

The measurement is **contaminated and is reported as such**: hours 21 and 22 show a mean
one-hour return of about +0.07% with t of 9.7 and 4.7, which is not a market fact but the free
series' daily reset at the settlement hour. That artifact is itself the argument for excluding
the window rather than trading it - a bar whose price steps by construction cannot be read -
but it also means this study cannot price what the exclusion costs or saves. The exclusion
stays, the window is now a configuration, and pricing it needs the broker's own tick data.

## 8. The deflated Sharpe

The best cell this study produces is XAUUSD:long_3d: mean 0.1586% per
three days, per-observation Sharpe 0.0861, n = 838. Deflated
against 982 trials with the trial-Sharpe variance measured from the
34 cells here:

| | |
| --- | --- |
| Expected maximum Sharpe from the null | 0.129007 |
| Observed Sharpe | 0.086067 |
| Deflated probability | **0.10749** |
| Verdict | does_not_survive_deflation |

A raw Sharpe that looks like something is the maximum of 34 draws and does not
survive the count of trials this project has already run. That is the expected outcome and it
is the reason the rule exists.

## What is still unproven

* **The engine's forecast.** No IC number, so no statement that the forecast has information
  at any horizon. Everything above is about cost and conditional distributions, not edge.
* **The effect of these rules on the engine's P&L.** The gates and the horizon are measured
  on a neutral population (every bar, or every non-overlapping window), not on the engine's
  entries, because the engine could not be run here. The horizon's cost arithmetic is
  signal-independent; the gates' effect on the engine's trades is not measured.
* **Swap, commission and slippage.** The model takes them from the account's own deals. What
  the account actually pays is unmeasured here, and the breakeven above is what the horizon
  needs, not what it gets.
* **Limit fills at the broker.** The fill model assumes a touch fills. Real fill rates and
  queue position are unmeasured.
* **The metals.** Gold and silver are the front futures contract, not the broker's spot.
* **The spread half of the volatility/spread rule.** Needs the server's recorded spread
  history.
