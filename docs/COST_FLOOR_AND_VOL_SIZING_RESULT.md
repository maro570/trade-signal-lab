# Result: the stop-distance floor and volatility-scaled sizing

Rules, thresholds and pass bars are fixed in
`docs/COST_FLOOR_AND_VOL_SIZING_PREREGISTRATION.md`, committed before the study ran. The study
is `research/cost_floor_and_vol_sizing_study.py`; its JSON is reproducible from the bars in
`/tmp/tsl` and the trade set committed as `research/momentum_1h_oos_trades.csv`.

The short version: the floor removes **nothing at 1h and 1d**, **six of sixteen instruments at
15m** and **twelve of sixteen at 5m**, and **none of the 28,995 published momentum trades**.
The sweep walks 5m, 15m and 1h, so this is not a change on paper: most 5m slots will now be
refused and a third of the 15m ones, and every hour-and-above slot still passes. Volatility
sizing passes all four bars and moves the outcome distribution by about a tenth: p95 drawdown
1.50% to 1.37%, probability of ending below the starting balance 84.95% to 82.25%, with the
expectancy in R unchanged because it is the same trades.

## 1. The floor, measured on 16 instruments and four frames

Spread per instrument is the app's own measured 1h cost per R divided back through the same
1.5 x ATR it was measured against, so the number is the store's and not a new assumption. The
stop is the one the app places, 1.5 x ATR(14). The figure below is how many round-trip costs
that stop sits away from the entry; the floor refuses anything under **8**.

| Instrument | Spread % | 5m | 15m | 1h | 1d |
| --- | --- | --- | --- | --- | --- |
| AUDJPY | 0.000121 | 5.90 | 10.43 | 22.10 | 115.12 |
| AUDUSD | 0.000130 | **2.72** | **6.24** | 15.31 | 92.53 |
| CADJPY | 0.000103 | **6.45** | 10.17 | 19.27 | 98.51 |
| CHFJPY | 0.000115 | **5.92** | 10.32 | 17.30 | 89.95 |
| EURCAD | 0.000110 | **5.76** | 8.41 | 15.22 | 61.32 |
| EURCHF | 0.000250 | **3.97** | **5.18** | 8.01 | 26.00 |
| EURJPY | 0.000077 | **7.64** | 12.20 | 21.86 | 124.23 |
| EURUSD | 0.000046 | **7.70** | 15.13 | 32.54 | 184.76 |
| GBPJPY | 0.000079 | 8.20 | 14.58 | 24.46 | 124.58 |
| GBPUSD | 0.000046 | 8.12 | 18.33 | 33.59 | 205.76 |
| NZDJPY | 0.000171 | **4.00** | **7.29** | 16.28 | 76.75 |
| NZDUSD | 0.000223 | **1.74** | **3.92** | 8.91 | 60.58 |
| USDCAD | 0.000161 | **4.78** | **6.46** | 11.25 | 44.32 |
| USDCHF | 0.000162 | **3.61** | **6.79** | 13.34 | 67.62 |
| USDJPY | 0.000048 | 10.75 | 14.44 | 28.88 | 196.06 |
| XAUUSD | 0.000071 | 20.51 | 43.84 | 99.17 | 527.05 |

Bold is refused at K = 8. **12 of 16 at 5m, 6 of 16 at 15m, 0 of 16 at 1h, 0 of 16 at 1d.**

What that says:

* The sweep walks 5m, 15m and 1h (`DEFAULT_SCAN_TIMEFRAMES`), so the floor bites on the
  current path. It refuses most of the 5m book and a third of the 15m book, and nothing at
  1h - the tightest 1h instrument is EURCHF at 8.01, one hundredth of a multiple above the
  line. On the median 5m bar only GBPUSD (8.12), GBPJPY (8.20), USDJPY (10.75) and XAUUSD
  (20.51) still clear it. Those are the instruments that are genuinely cheap on that frame;
  the rest were paying a fifth to a half of their risk to the spread before the market moved.
* That is the same evidence that removed the 1-minute frame, stated as a number instead of a
  frame list: 1m was removed because "the stop sits inside the spread", and this says how far
  inside is too far, on any frame, including ones added later.
* It removes **0 of the 28,995** published 1h momentum trades. Their cost per R runs from
  0.0101 (gold) to 0.1249 (EURCHF), all under the 0.125 the floor draws. That is not a
  weakness of the gate, it is the measurement: at a 1h stop the spread is already small
  against the risk for every instrument in that set.
* Where it does bite, it bites hard. The app's own ledger already recorded MXNJPY at a
  **1.73R** cost and PLNJPY at **32.46R** - stops a fraction of a spread away - which is the
  class of trade this refuses before it is taken rather than after it is scored.
* The floor and the existing ceiling measure the same quantity from two observations. K = 8 is
  `cost_per_r > 0.125`; `trade_cost.MAX_COST_PER_R` is `> 0.20` on the moment's quote. Both
  can refuse, and the floor is the stricter one. The reason both exist is that they disagree
  in exactly the case worth catching: a tight quote at decision time on an instrument whose
  measured median spread is wide.

## 2. Volatility sizing, priced on 28,995 real trades

The trade set is the pre-registered 1h momentum test's own out-of-sample trades, reproduced
here from the same Yahoo bars, split and cost store: **28,995 trades**, mean net R **-0.05196**
against the published 29,016 / -0.0513. Per-instrument means match the published table to
0.001R except gold (+0.0369 here, +0.0479 published; 21 fewer trades overall because the bars
were pulled again today).

Each trade priced at a fixed notional of 1,000 on a 10,000 balance, and again at the
volatility-scaled notional. Both series through the deployed `/research/monte-carlo-risk`
endpoint, 2,000 simulations of 500 trades, seed 42, on the same 10,000-trade sample of the set
(the endpoint's cap) so the two runs share their draws.

| | Fixed notional | Volatility scaled |
| --- | --- | --- |
| Mean net R per trade | -0.05196 | -0.05196 |
| Mean dollars per trade | -0.1245 | -0.1035 |
| Dollars per trade, stdev | 2.2747 | 2.1274 |
| Ending balance p05 | 9,867.58 | 9,878.07 |
| Ending balance p50 | 9,947.76 | 9,958.10 |
| Ending balance p95 | 10,029.61 | 10,036.60 |
| Max drawdown p50 | 0.80% | 0.72% |
| Max drawdown p95 | 1.50% | **1.37%** |
| Max loss streak p95 | 13 | 13 |
| Probability below start | 84.95% | **82.25%** |

The four pass bars:

1. **Mean net R identical.** Met by construction: same trades, and the sizing layer cannot
   change which trades exist.
2. **p95 maximum drawdown lower.** Met: 1.37% against 1.50%, a tenth lower.
3. **Probability below the starting balance not higher.** Met: 82.25% against 84.95%.
4. **p05 ending balance not lower.** Met: 9,878.07 against 9,867.58.

Both runs are negative in every percentile, and that is the honest reading: the trade set has
a negative expectancy of -0.052R, so no sizing rule rescues it. What the rule buys is the
shape - a smaller, steadier loss, and a lower chance of being below the start - which is the
only thing a risk rule is allowed to claim.

**Why the effect is small, stated plainly.** The multiplier's median is 1.0 and only 5.8% of
trades hit either end of the cap, because a single instrument's ATR over its last 250 bars is
a stable quantity: the rule mostly trims the fast hours and adds to the quiet ones within each
instrument. It does **not** equalise risk across instruments - a JPY cross still risks more
dollars per trade than EURUSD at the same base position value - because the target is each
instrument's own median. A single portfolio-wide target would equalise that too, and would be
the larger change; it is a separate measurement with its own pre-registration, not something
to fold into this one after seeing the numbers.

## 3. What changed in the code

* `backend/entry_gates.py`: `stop_distance_pct`, `stop_distance_floor`, `stop_floor_k` (K = 8,
  `TSL_STOP_FLOOR_K`), and the gate added to `evaluate()` as a fifth gate. It can only remove
  an entry; it cannot flip a direction, move a level or change a size, and an unmeasured stop
  or cost abstains instead of refusing.
* `backend/cost_probe.py`: `round_trip_cost_pct`, the measured median spread of a slot from
  the store the cost probe already writes. A slot with no measurement returns null and says so.
* `backend/vol_sizing.py`: `multiplier_for` and `volatility_plan` - ATR(14)/close against the
  instrument's own 250-bar median, capped to [0.5, 2.0], abstaining below 60 bars, and
  carrying an approved multiplier rather than re-deriving it at send time.
* `backend/main.py`: the floor is evaluated on every candidate against the store (not the
  moment's tick) and an ineligible candidate carries `stop_floor` and an
  `ineligible_reason` of `stop_floor_8x_cost_stop_...`; sizing runs inside
  `_auto_live_prepare_order`, so every approval path gets it, and the prepared payload and the
  pending candidate carry `position_value`, `sizing_multiplier`, `sizing_atr_pct`,
  `sizing_target_atr_pct`, `sizing_basis` and `sizing_clamped`.
* Tests: 13 new (`backend/test_entry_gates.py`, `backend/test_vol_sizing.py`,
  `backend/test_cost_observation.py`). The backend suite is 1,010 passing with the same 25
  pre-existing environment failures as before this branch, none of them in the touched files.

## 4. What it does not do

Neither change is an edge and neither raises the expected return of a trade. The floor removes
trades that were certain to lose to cost; the sizing rule decides how much is at risk when a
trade is taken. If the engine's forecast has no edge - which is what every test in this
project has found so far - the account still loses, more slowly and more predictably.

Real money is untouched: the real-trading flag stays off, the real account is not connected,
and nothing in this branch changes either.

## 5. What is next

In the order the course review ranks them, and after these two land:

1. **Slow trend at the daily horizon across the full universe** (63/126/252-day return, weekly
   rebalance, volatility-scaled, Donchian 55/20 as the second pre-declared definition). The
   one test in the review with real published support behind it. Needs a daily bar loader and
   a research-only portfolio module; it does not fit the per-slot approval queue.
2. **Sweep continuation** (ICT), one pre-registered test, closed either way.
3. **Ichimoku on indices**, daily and 1h, where the published evidence points.

And one measurement this result makes obvious: a single portfolio-wide volatility target,
which is the version that equalises risk across instruments rather than across time.
