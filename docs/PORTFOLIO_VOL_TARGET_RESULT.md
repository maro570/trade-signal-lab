# Result: the portfolio-wide volatility target - one bar failed, so it is not merged

Rules and pass bars are in `docs/PORTFOLIO_VOL_TARGET_PREREGISTRATION.md`, committed before
this ran. The study is `research/portfolio_vol_target.py`, on the same 28,995 published 1h
momentum trades, three pricings, all through `/research/monte-carlo-risk` with the same seed.

**The change is not merged.** Three of the four bars pass and one fails, and the bar that fails
is the one about ending below the starting balance - the thing the rule exists to improve.

| | Fixed notional | Per-instrument target (#266) | Portfolio target |
| --- | --- | --- | --- |
| Mean net R per trade | -0.05196 | -0.05196 | -0.05196 |
| Mean dollars per trade | -0.1245 | -0.1035 | -0.1096 |
| Dollars per trade, stdev | 2.2747 | 2.1274 | 1.9421 |
| Ending balance p05 | 9,867.58 | 9,878.07 | **9,883.04** |
| Ending balance p50 | 9,947.76 | **9,958.10** | 9,954.89 |
| Max drawdown p50 | 0.80% | 0.72% | 0.71% |
| Max drawdown p95 | 1.50% | 1.37% | **1.32%** |
| Probability below start | 84.95% | **82.25%** | 85.20% |

The four bars, portfolio target against the per-instrument target:

1. **Mean net R identical.** Met - same trades.
2. **p95 drawdown lower.** Met: 1.32% against 1.37%.
3. **Probability below the starting balance not higher.** **Failed: 85.20% against 82.25%**,
   three percentage points worse.
4. **p05 ending balance not lower.** Met: 9,883.04 against 9,878.07.

## What the numbers say

The portfolio target trades a fatter tail for a worse centre. It makes the worst outcomes less
bad - p05 up, p95 drawdown down, the spread of dollar results narrower (stdev 1.94 against
2.13) - and it makes the typical outcome slightly worse and the chance of finishing behind the
start higher. Equalising risk in dollars across instruments means giving more weight to the
quiet instruments, and on this trade set the quiet instruments are not the ones with the better
results: the book's edge, such as it is, sits in the volatile ones.

So the honest answer is that the per-instrument target merged in #266 was already doing the work
that helps, and pushing the normalisation to the whole book adds a real cost in the middle of
the distribution. The code was written, measured and reverted: `backend/vol_sizing.py`,
`backend/cost_probe.py` and `backend/main.py` are unchanged from #266, and the app keeps the
per-instrument target.

A different construction - for example capping total portfolio risk while keeping the
per-instrument target - would be a new test with its own pre-registration. It is not this one.
