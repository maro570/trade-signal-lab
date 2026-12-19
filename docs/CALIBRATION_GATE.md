# The calibration gate: what has to be true before an engine may trade

Status: design fixed 2026-12-19, before any hit rate was computed from the new journal.
Nothing in this document was chosen after looking at results.

The gate exists because a forecast that is right more often than a coin flip can still
lose money, and because a hit rate computed over a handful of trades is mostly noise.
It blocks entries. It never creates one.

## The bar, fixed in advance

| Parameter | Value | Why |
|---|---|---|
| Test | Exact one-sided binomial | Small samples; no normal approximation to hide behind |
| Null hypothesis | `p <= p_BE`, the break-even hit rate | Testing against 0.5 only proves directional skill, not profitability |
| Alternative | `p > p_BE` | The question is whether the engine clears the cost of trading |
| Family-wise error | 5% across 18 cells | 6 instruments x 3 timeframes are tested at once |
| Per-cell alpha | 0.002778 (Bonferroni) | 0.05 / 18, the conservative first implementation |
| Minimum effective observations | 1314 per cell | 80% power to detect 55% when the null is 50% |
| Window | Rolling 12 months | Regimes change; all-history hides deterioration |
| Evaluation | Weekly, on a fixed schedule | Re-testing every few minutes is repeated-testing bias |
| Insufficient data | BLOCK | Not enough evidence is not evidence of skill |
| Test failed | BLOCK | Same outcome, different reason; the record keeps them apart |

The sample minimum is the sample size that detects a 55% hit rate at 80% power under a
0.002778 one-sided alpha. A smaller edge needs more observations, not fewer: 53% needs
over 3000, 56% needs 911, 60% needs 325. 1314 is the number for a 5-point edge, not a
universal constant.

## Break-even, and why it is the null

With a win of +1R gross, a loss of -1R gross and cost `c` in R taken on every trade:

    E[R] = p(1 - c) - (1 - p)(1 + c) = 2p - 1 - c
    p_BE = (1 + c) / 2

At 0.10R per trade the break-even hit rate is 55%, so a 53% engine loses money while
looking skilled. Where wins and losses are not symmetric:

    p_BE = (L + c) / (W + L)

`W` is the average gross winning trade in R, `L` the average gross losing trade expressed
positively, `c` the average cost in R.

The gate therefore carries two tests: directional skill against 0.5, recorded as a
diagnostic, and economic viability against `p_BE`, which is the one that permits trading.

## Overlapping forecasts are not independent observations

A three-bar horizon evaluated at every bar overlaps its neighbours: the forecast at bar
100 is scored on closes 101-103, the forecast at bar 101 on 102-104. Counting those as
independent makes every p-value optimistic. The primary test therefore uses
non-overlapping three-bar intervals, and the count that matters is the effective sample
size, not the number of forecasts made.

## What this means for this account, stated before the numbers

The broker's candle history is about 3000 bars per frame. At 5m that is roughly 1000
non-overlapping three-bar observations, below the 1314 the bar requires; at 15m and 1h the
same 1000, so no cell can clear the bar from history alone. The gate will therefore block
every entry until enough forward observations accumulate at four per hour per cell.

That is the intended behaviour of a fail-closed gate, and it is a real cost: no trading
until the evidence exists. Lowering the bar to trade sooner is a decision for the owner of
the account, made in the open, not by quietly editing this table.

## Source

Design consulted with the owner's ChatGPT on 2026-12-19, before implementation:
https://chatgpt.com/c/6b26ead6-08b0-83e9-893a-04b87170b4f8
The sample-size figures, the Bonferroni adjustment, the break-even derivation and the
overlap warning come from that conversation; the record of what the gate blocked comes
from this repository.
