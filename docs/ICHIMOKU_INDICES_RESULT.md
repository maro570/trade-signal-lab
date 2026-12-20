# Result: Ichimoku on indices and gold - it fails

Rule, universe, costs and pass bar are in `docs/ICHIMOKU_INDICES_PREREGISTRATION.md`, committed
before this ran. The study is `research/ichimoku_indices.py`: seven indices plus gold, daily,
15 years, weekly evaluation, the same volatility-scaled gross-1.0 book as the slow-trend test.

**Out of sample, 2016 onward, 572 weeks: annualised net Sharpe -0.052, t -0.17.** Negative in
the second half (-0.249) and barely positive in the first (+0.104). In sample it is worse:
-0.485. Deflated Sharpe 0.0 against 985 trials.

| | Out of sample | First half | Second half |
| --- | --- | --- | --- |
| Annualised return, net | -0.62% | +1.37% | -2.62% |
| Annualised volatility | 11.93% | 13.21% | 10.52% |
| **Sharpe, net** | **-0.052** | +0.104 | -0.249 |
| t-statistic | -0.17 | 0.24 | -0.58 |
| Max drawdown | 27.7% | 21.4% | 25.2% |
| Total return, net | -13.68% | +2.76% | -16.00% |
| Total cost paid | 0.04% | 0.02% | 0.02% |

All four pass bars fail.

Cost is not the reason: 0.04% of capital in spreads over eleven years, because the rule trades
rarely. This is a signal result, and the signal is not there. The 27.7% drawdown against a
0.6% annual loss is the shape of a rule that is right about direction as often as a coin and
pays for it in volatility.

Worth recording against the published record: Deng found Ichimoku profitable on indices in one
subperiod and failing the next, and a DAX study found 22 trades in five years. Our measurement
sits with the second finding - across seven indices and gold over a decade it produces nothing.

And the structural point stands: **indices are not tradable on this account.** The Exness
Trading API does not serve them, so even a pass could not have been used. The test was run
because the review asked for it and because a question left open is a question that gets
reopened; it is now closed.
