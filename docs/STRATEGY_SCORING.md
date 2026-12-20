*Historical, 2026-12-21: the six strategy families and the two scripts this document describes (`research/strategy_backtest.py`, `research/score_strategies.py`) were deleted in #260. The document is kept for the record of how cells were scored; nothing here runs.*

# Scoring the strategy layer against its own costs

Run 2026-12-20 on the demo account's candles, with the same harness the engine was scored
on: 512 bars of history, a three-bar horizon, non-overlapping windows, and the cost per R
measured for each slot in the feed cost store. No parameter was tuned, no window was
chosen, and every origin in each series was scored in order.

Break-even here is `(L + c) / (W + L)` from each cell's own measured average win and loss
in R, because a 1.5-ATR stop with no target does not produce symmetric outcomes. The
engine's table used `(1 + c) / 2`, which assumes symmetry; that assumption was wrong for
the strategies and is worth re-examining for the engine.

## The answer

No strategy family shows signal the engine does not. Seven cells with 30 or more trades are
significantly *worse* than break-even (t <= -2), none is significantly better, and the best
positive cell reaches t = 1.29. The whole stack is a coin flip or worse after cost.

The one thread worth naming: MACD/ROC momentum at 1h is positive on all three instruments
and pools to 1,216 trades at +0.044R net per trade, t = 1.59. Consistent in sign, not
significant, and nowhere near the gate's bar.

## Pooled at 1h (three instruments, cells with 30+ trades)

| strategy | trades | mean net R | pooled stderr | t |
|---|---|---|---|---|
| macd_roc_momentum | 1216 | +0.0442 | 0.0279 | 1.59 |
| ema_directional_efficiency_trend | 566 | -0.0054 | 0.0356 | -0.15 |
| donchian_atr_breakout | 187 | +0.0095 | 0.0642 | 0.15 |
| volatility_expansion | 285 | -0.0209 | 0.0653 | -0.32 |
| CONSENSUS (all six voting) | 537 | +0.0210 | 0.0421 | 0.50 |

## Cells that are significantly worse than break-even (n >= 30, t <= -2)

GBPUSD 5m: ema trend -0.210R (t -3.38), macd momentum -0.141R (t -3.25), volatility
expansion -0.220R (t -2.15), liquidity sweep -0.475R (t -2.86), consensus -0.195R (t -3.35).
XAUUSD 5m: ema trend -0.187R (t -2.21), donchian -0.512R (t -3.09), macd momentum -0.102R
(t -2.04), consensus -0.213R (t -2.35). EURUSD 15m: liquidity sweep -0.854R (t -2.80).

## Cells too small to say anything

Mean reversion produced 4 to 9 trades per cell and liquidity sweep 2 to 14. The
mean-reversion cells that look spectacular (85.7% on 7 trades, 62.5% on 8) are noise and are
reported as noise: at 8 trades the binomial cannot separate 62% from 50%.

## What the windows are

5m cells cover about ten trading days, 15m about a month, 1h about four months, which is
what the broker serves per frame. Each cell's observation count is in
`strategy_scores.json`, produced by `research/score_strategies.py` from the per-origin rows
written by `research/strategy_backtest.py`.

## Reproducing

    export TSL_BT_DIR=/path/to/data
    python research/strategy_backtest.py EURUSD M5 5m forex 3
    python research/score_strategies.py EURUSD:M5:5m

`bars_<INSTRUMENT>_<TF>.csv` is `timestamp,open,high,low,close`; `costs.json` maps
`<INSTRUMENT>|<timeframe>` to the measured `median_cost_per_r`.
