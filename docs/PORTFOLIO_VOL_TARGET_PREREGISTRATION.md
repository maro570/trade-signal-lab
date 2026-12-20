# Pre-registration: the portfolio-wide volatility target

Written before its numbers exist. Rule, target, fallback and pass bars are fixed here; the
study is `research/portfolio_vol_target.py` and the numbers are in
`docs/PORTFOLIO_VOL_TARGET_RESULT.md`.

This is not an edge and does not claim to be one. It is the completion of the sizing change
merged in #266: that one scaled each trade against **its own instrument's** typical volatility,
so a JPY cross still risked more dollars per trade than EURUSD. This one scales against the
**book's** typical stop for the frame, so every instrument on that frame risks the same money.

## The rule

    target_stop_pct = median measured stop_pct of this frame, across every instrument in the store
    multiplier      = clamp(target_stop_pct / this candidate's stop_pct, 0.5, 2.0)
    position_value  = base position value x multiplier

`stop_pct` is `|entry - stop| / entry x 100`, which is the same quantity the cost probe stores
beside each spread, so the target and the candidate are measured on one basis and nothing has
to be converted. Size x stop is then the same dollars for every trade on the frame, which is
what "same risk" means.

* **The target is measured, not configured.** It is the median of the store's own `stop_pct`
  for that frame. A frame with no measurements returns null, and the sizing falls back to the
  per-instrument target from #266 and says so in `sizing_basis`.
* **The cap stays [0.5, 2.0]**, for the reason it was there: a volatility ratio has no natural
  bound, and a rule that can multiply a position by five is a leverage decision.
* **An approved candidate still carries its multiplier**, so the lot shown is the lot sent.

## The measurement

The same 28,995 published 1h momentum trades used in #266, priced three ways on a 10,000
balance with a base notional of 1,000:

1. fixed notional (the app before #266),
2. per-instrument target (#266 as merged),
3. portfolio target (this change).

Each series through the deployed `/research/monte-carlo-risk` endpoint, 2,000 simulations of
500 trades, seed 42, on the same 10,000-trade sample, so all three share their draws.

Pass bars, all four, on series 3 against series 2:

1. Mean net R per trade identical (same trades - a consistency check).
2. p95 maximum drawdown lower than the per-instrument target.
3. Probability of ending below the starting balance not higher.
4. p05 ending balance not lower.

A fail on 2-4 means the change is reported as not worth keeping and is not merged.

## What it cannot claim

It cannot improve the expectancy of a trade, and on this trade set the expectancy is negative,
so all three series lose. It changes how much is at risk per trade, not whether the trade is
right. If the measured drawdown does not improve, the honest answer is that the per-instrument
target was already doing the work and the extra complexity is not worth it.
