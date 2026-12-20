# Pre-registration: the stop-distance floor and volatility-scaled sizing

Two changes, both of them risk rules rather than entry rules. Neither can create a signal,
flip a direction or move a level; one removes trades and the other resizes the trades that
survive. The rules, the constants and the pass bars are fixed in this file before any number
below is measured. The study is `research/cost_floor_and_vol_sizing_study.py` and its numbers
are in `docs/COST_FLOOR_AND_VOL_SIZING_RESULT.md`.

They come from the course review (`/downloads` copy, 20 December 2026), which ranked them
first and second among everything the free material in 16 languages contains: the only
material that survived every independent test is the risk half, and the one measured cost
finding is that the spread, not the signal, decides the outcome at our timeframes.

## 1. Minimum stop-distance floor

A candidate is refused when its stop distance is smaller than **K = 8** times the
instrument's round-trip cost in price terms:

    stop_distance_pct = |entry - stop| / entry x 100
    refused when stop_distance_pct < K x round_trip_cost_pct

* **The cost** is the median `spread_pct` of that instrument and frame in the app's own cost
  store (`feed_cost_samples`, written by the cost probe from the broker's bid and ask). The
  median, not the last print: one wide hour must not set a floor that a stop has to clear.
* **The frame** does not change the spread in price terms - a broker quotes a price distance,
  not a percentage that rescales with the frame - so the measured 1h spread of an instrument
  is used as its spread at every frame. That is an assumption, and it is the one thing in
  this rule that is not measured at the frame it is applied to.
* **Unmeasured is an abstention.** An instrument or slot with no stored spread is not refused
  by this gate; the current quote is already refused elsewhere when it cannot be observed.
* **K = 8** is stated, not searched. It is the multiple at which the cost is an eighth of the
  risk, which is half of the fifth that the existing eligibility ceiling
  (`trade_cost.MAX_COST_PER_R = 0.20`) already allows on the observed quote. The floor and the
  ceiling therefore measure the same quantity from two different observations - the store's
  measured median and the moment's quote - and the floor is the stricter of the two.

What it is expected to do: remove nothing from the major and cross instruments at the frames
the app trades, and remove the instruments whose spread is a large fraction of their ATR. The
prediction is falsifiable and the study reports the count either way.

## 2. Volatility-scaled sizing

    realised volatility = ATR(14) / close, per bar
    target volatility   = the instrument's own median of that series over its last 250 bars
    multiplier          = clamp(target / realised, 0.5, 2.0)
    position value      = base position value x multiplier

* **Why the instrument's own median** and not one portfolio constant: a constant would have to
  be restated per frame (a 1m ATR and a daily ATR are different magnitudes) and would reprice
  every instrument against a number we have not measured. The instrument's own median makes
  the multiplier frame-independent and leaves the average position at the size it would have
  had anyway, so the rule redistributes risk across time and does not silently add leverage.
* **The cap is [0.5, 2.0].** A volatility ratio has no natural bound, and a sizing rule that
  can multiply a position by five is a leverage decision wearing a risk rule's clothes.
* **Fewer than 60 bars abstains**: multiplier 1.0, `measured: false`, because a target read
  from a handful of bars would move every position on the strength of nothing.
* **An approved candidate carries its multiplier.** Execution recomputes levels from fresh
  candles, but not the size: re-deriving the multiplier at send time would send a lot the user
  did not approve.

What it is expected to do: leave the expectancy in R unchanged - the same trades, the same
outcomes - and lower the drawdown and the probability of ending below the starting balance,
because the dollars at risk stop being set by whichever instrument happened to be fastest.

## 3. The measurements, and the bars they must clear

**The floor.** For each of the 17 instruments and each frame (5m, 15m, 1h, 1d): the median
ATR(14)/close, the stop the app would place (1.5 x ATR), the multiple of the measured spread
that stop sits at, and whether K = 8 refuses it. Also the ATR% below which the floor binds,
which is `8 x spread_pct / 1.5`. This is arithmetic on measured inputs; there is no bar to
clear and no cell to select.

**Volatility sizing.** The trade set is the pre-registered 1h momentum test's own out-of-sample
trades (`docs/MOMENTUM_1H_RESULT.md`, and the committed trade set `research/momentum_1h_oos_trades.csv`): the same rule, the same
split date, the same cost per R, the same instruments. Using a measured distribution rather
than a simulated one means the answer is about our own trades and not about a normal
distribution's shape. Per trade:

    fixed notional:  pnl = N x net_R x (1.5 x atr_pct / 100)
    vol scaled:      pnl = N x multiplier x net_R x (1.5 x atr_pct / 100)

with **N = 1,000** on a **10,000** starting balance. Both series are then put through the
existing `/research/monte-carlo-risk` endpoint with **2,000 simulations of 500 trades**, seed
**42**, so the two runs share their random draws and the difference is the sizing and nothing
else.

Pass bars, all four:

1. **Mean net R per trade is identical** between the two series. Same trades, so this is a
   consistency check: a rule that changed expectancy would be a rule that changed the trades.
2. **p95 maximum drawdown is lower** with volatility scaling than with the fixed notional.
3. **Probability of ending below the starting balance is not higher.**
4. **p05 ending balance is not lower.**

A run that fails 2, 3 or 4 is reported as a failure. A run that passes all four says the
sizing rule changes the shape of the outcome and not its average, which is exactly what a
risk rule is allowed to claim and no more.

## 4. What neither change is

Neither is an edge. Neither raises the expected return of a trade. If the strategy's
expectancy is negative, volatility scaling makes a smaller, better-behaved loss and the floor
removes some of the trades that were certain to lose to cost. The honest summary of both is:
they decide how the account survives, not whether it wins.
