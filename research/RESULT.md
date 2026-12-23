# What was measured, and what it found

This is the record of the tests that decide whether a directional edge exists in this project.
Every one is read-only. None touches the order path, the strategy weights or the live account.

## 1. Cost census: where the spread is small enough to trade

`backend/cost_census.py`, over the feed store the recorder writes (`feed_cost_samples`).

Coverage of the run recorded here: 47,455 rows, 46,956 bars, 1,881 measured spreads, 35
instruments on three frames. Measured spread window 2026-12-17 07:20 to 2026-12-23 23:01 UTC,
6.6 days, demo account. Bars reach back to 2026-08-17 on crypto and 2026-11-29 on FX 1h.

For every instrument, frame, hour of day and volatility bucket it reports the measured cost per
R (spread divided by the 1.5 x ATR stop `auto_live.compute_levels` places), the favourable
excursion the same bars offered over the system's 3-day holding horizon, the rate at which the
app's 1.33R target is reached, the break-even rate that cost implies, and the net R per trade.

- 98 slots (instrument x frame) hold enough bars to score. **None is net positive.**
- 20 slots cost 0.10R or less, 49 cost 0.25R or less, 24 cost more than 1R.
- Median cost per R by frame: 5m 0.30, 15m 0.18, 1h 0.11.
- Cheapest scoreable slots: XAUUSD 15m 0.018R, GBPUSD 1h 0.041R, EURUSD 1h 0.041R,
  BTCUSD 5m 0.048R, AUDJPY 1h 0.058R. XAUUSD 1h is cheaper still at 0.0096R but the store
  holds only four bars for it, so its cost is measured and its move is not.
- Cost by hour of day, each reading taken against its own slot's median: cheapest 16 UTC
  (0.81x), 15 UTC (0.87x), 10 UTC (0.91x), 18 UTC (0.92x); worst 22 UTC (2.99x) and 21 UTC
  (2.01x), the rollover. The move side is flat across hours (0.96 to 1.02x), so an hour filter
  buys cheaper cost and no more movement.
- The pre-registered pass bar (cost 0.10R or less and a 1.33R favourable excursion) is met by
  no slot. Exactly one cell of the 69 with at least 30 trades reached 1.33R (BTCUSD 5m, 20 UTC,
  low volatility: 0.058R cost, 1.49R median excursion, 47 trades) and the deflated Sharpe
  across the 383 cells scored rejects it (probability 0.62 against a 0.95 bar).
- The fail bar (nothing anywhere under 0.25R) is not met either, so cost does not close the
  directional programme on its own.
- Holdout split at 2026-12-13: the best choosing-window slot (BTCUSD 5m, +0.003R over 111
  trades) went to -0.029R over 2,048 trades in the later window.
- In the cheap cells the spread is not what loses the trade. Median favourable excursion across
  all slots is 0.96R against a 1.33R target, and the target arrives 41 to 44% of the time
  against a 44 to 46% break-even. Choosing the cheapest cells moves the bleed from about
  -0.031R to -0.018R per trade. It does not move it positive.
- Limit of this run: 6.6 days of spread readings and a 3-day holding horizon leave no
  week-separated holdout for the cost side; the last usable entry date is 2026-12-20. Spreads
  also drifted upward across the week (median second half / first half 1.33). A true holdout
  needs about another week of recording.

## 2. Target and horizon sweep: is the target the problem

`backend/cost_census.py --sweep`. Seven targets (0.5, 0.75, 1.0, 1.25, 1.33, 1.5, 2.0 R) by
five holding horizons (1, 2, 3, 5, 10 days), stop held at 1.5 x ATR, in every slot whose
measured cost is 0.25R or less, minimum 30 trades. 1,505 combinations scored. A time exit
banks the trade's own result at the horizon instead of counting it as a loss.

Median net R per trade across slots at the 3-day horizon:

| target | hit rate | break-even | net R |
| --- | --- | --- | --- |
| 0.50 | 66.2% | 74.8% | -0.125 |
| 0.75 | 56.6% | 64.1% | -0.113 |
| 1.00 | 49.0% | 56.1% | -0.126 |
| 1.25 | 42.9% | 49.9% | -0.107 |
| 1.33 | 41.2% | 48.2% | -0.120 |
| 1.50 | 38.0% | 44.9% | -0.126 |
| 2.00 | 30.5% | 37.4% | -0.139 |

- Every target sits 7 to 11 points below its own break-even. No target is close.
- The horizon barely moves it. At 1.33R the median net is -0.116 (1d), -0.122 (2d), -0.120 (3d),
  -0.130 (5d), -0.100 (10d). At 2R it is -0.126, -0.134, -0.139, -0.144, -0.082.
- A nearer target is worse, not better. At 0.5R the target is hit 66% of the time against a
  75% break-even: the spread is a fixed cost against a smaller reward. No slot is positive at
  0.5R or 0.75R.
- 2R is the only row with a real share of positive slots (19% at 3 days, 35% at 10 days),
  because a fat right tail occasionally pays for many stops. 69 of the 1,505 combinations are
  positive, 4.6%, which is about what noise gives. All of them fail the deflated Sharpe at
  1,505 trials.
- Holdout split at 2026-12-13: the best combination (GBPUSD 1h, 2R, 5 days, +0.147R, t=3.63,
  226 trades) goes to -0.075R. EURJPY 2R/5d +0.127 to -0.075, GBPJPY 2R/2d +0.118 to -0.082.
  The best combination in the later window (AUDUSD 1h 2R/5d, +0.158R) was not a winner in the
  earlier one. The winners change identity between windows.
- Method limit: the store holds bars, not ticks. A bar that touches both the stop and the
  target is scored as the stop. That bias is largest for targets nearer than the stop, so the
  0.5R and 0.75R rows are pessimistic and should not be used alone to argue against near
  targets. From 1R upward the bias is small, and those rows are negative.

## 3. Funding rate and open interest (Binance USD-M perpetual)

Free data from data.binance.vision, no key: funding every 8 hours (7,578 prints from 2020-01),
open interest every 5 minutes (BTC from 2021-01, ETH from 2021-12), 1h klines, usable price
window 2022-01-01 to 2026-11-30, 43,067 hourly bars per asset.

Thirty cells were written down before any forward return existed: five hypotheses (funding
contrarian, funding momentum, funding sign flip, the OI/price four-quadrant, OI spike fade) by
two symbols by three horizons (8h, 24h, 72h), with fixed entry, exit, cost and pass rules. Entry
at the hourly close where the signal is observable, one trade per signal episode, cost at the
project's measured BTCUSD round trip (0.0136%) and again at double.

- 13 of 30 cells are positive in the 2022-2025 choosing window, a coin flip. One of 30 is
  positive in both windows and it is noise (ETH four-quadrant 24h, +0.028R then +0.026R,
  t=0.66 and 0.28). **0 of 30 passes the bar.**
- The best cell, ETH OI-spike fade at 72h, is +0.25R per trade over four years (t=3.96, n=50)
  and -0.10R over 13 trades in 2026.
- Funding contrarian, the version with the best story: BTC +0.20R in the choosing window
  (t=0.96) then -0.58R in 2026 (t=-10.1); ETH +0.19R then -0.22R. The sign flips.
- The OI/price four-quadrant loses in every window on both assets, -0.02 to -0.09R per trade.
- Cost was 0.010 to 0.025R per trade here, so the spread is not what loses it either.

## Instruments to drop for cost

Measured cost per R above 1 in every frame the store holds, so no stop size, target or hour
rescues them: **BCHUSD, LTCUSD, XRPUSD**, and the **PLN, NOK, HKD, TRY, ZAR, SGD, SEK, DKK and
HUF yen crosses**. Measured medians run from 1.1R (XRPUSD 1h) to 28R (BCHUSD 5m).

## What the record says

Price-only rules, scheduled news, carry, cross-asset lead, gold reversion, positioning data and
funding/open interest have each been measured on free data with the project's own costs. Every
one is negative after cost, and every in-sample winner reverses or changes identity out of
sample. The measurement machinery itself is sound: an independent vectorbt re-run reproduced
5,367 trades exactly, and the look-ahead test is clean. What has not been found is an input that
carries information the cost does not eat.

This file records results, not predictions. Nothing here says what the market will do next.
