# Result: the pre-registered 1h momentum test

**Failed.** On 29,016 out-of-sample trades the rule lost 0.051R per trade, and the loss is
not a sample-size accident: the 95% confidence interval is [-0.065R, -0.038R], entirely
below zero. It is not "positive but short of the bar"; it is negative, and it fails three of
the four conditions.

Rule, horizon, cost model, instrument list, split and bar were fixed in
`docs/MOMENTUM_1H_PREREGISTRATION.md` in commit `cfd669a`, pushed before any out-of-sample
number existed. This file and `research/momentum_1h_test.py` are the commit that follows it. *Note, 2026-12-21:* the strategy module that script ran was deleted in #260, so the script was removed rather than left broken. Its out-of-sample trade set is committed as `research/momentum_1h_oos_trades.csv` and is what the later sizing studies read.

## The numbers

Out-of-sample: Yahoo Finance hourly bars, 2024-03-04 to 2026-06-30 (gold from 2024-07-29),
entry at the signal bar's close, exit three bars later, R = move / (1.5 x ATR14), net of the
measured cost per R for that instrument's 1h slot from the app's own cost store. Every
origin in each series is scored at a 3-bar step, so no window is chosen.

Pooled across 16 instruments:

| | |
| --- | --- |
| Trades | 29,016 |
| Mean gross R per trade | +0.0060 |
| Average cost per trade | 0.0573 |
| Mean net R per trade | **-0.0513** |
| Clustered standard error (by entry hour) | 0.0069 |
| t | **-7.49** |
| One-sided p | 1.00 |
| 95% CI | [-0.0647, -0.0379] |
| Positive instruments (of those with 100+ trades) | 2 of 16 |

Per instrument:

| Instrument | Trades | Hit rate | Break-even | Gross R | Net R | t | Cost/R |
| --- | --- | --- | --- | --- | --- | --- | --- |
| EURUSD | 1963 | 48.40% | 52.79% | -0.0332 | -0.0642 | -2.58 | 0.0310 |
| GBPUSD | 2027 | 49.04% | 50.81% | +0.0041 | -0.0259 | -1.04 | 0.0300 |
| USDJPY | 2021 | 49.83% | 47.70% | +0.0604 | +0.0260 | +1.16 | 0.0344 |
| AUDUSD | 1962 | 47.50% | 52.54% | +0.0006 | -0.0649 | -3.08 | 0.0655 |
| USDCAD | 1561 | 51.25% | 60.03% | +0.0037 | -0.0850 | -4.72 | 0.0887 |
| USDCHF | 1870 | 49.79% | 53.91% | +0.0242 | -0.0506 | -2.45 | 0.0748 |
| NZDUSD | 2074 | 50.82% | 56.50% | +0.0304 | -0.0818 | -3.68 | 0.1122 |
| EURJPY | 1903 | 49.03% | 54.25% | -0.0171 | -0.0630 | -3.13 | 0.0459 |
| GBPJPY | 1832 | 49.62% | 54.42% | -0.0180 | -0.0591 | -2.90 | 0.0411 |
| EURCHF | 1126 | 48.58% | 67.50% | -0.0309 | -0.1558 | -8.99 | 0.1249 |
| EURCAD | 1607 | 49.78% | 54.41% | +0.0170 | -0.0488 | -2.54 | 0.0658 |
| AUDJPY | 1930 | 47.98% | 53.19% | -0.0157 | -0.0608 | -3.16 | 0.0451 |
| CADJPY | 1849 | 49.49% | 53.13% | +0.0101 | -0.0420 | -2.01 | 0.0521 |
| CHFJPY | 1818 | 51.21% | 55.65% | +0.0055 | -0.0524 | -2.49 | 0.0579 |
| NZDJPY | 1935 | 49.87% | 56.12% | -0.0111 | -0.0724 | -3.87 | 0.0613 |
| XAUUSD | 1538 | 53.84% | 49.80% | +0.0580 | +0.0479 | +2.22 | 0.0101 |

## The four conditions

1. **At least 2,000 trades.** 29,016. Met, with room to spare, so the test had the power the
   bar asked for.
2. **Mean net R of at least +0.05R.** -0.0513R. Failed, and in the opposite direction.
3. **One-sided p below 0.05.** p = 1.00, t = -7.49. Failed. The pooled estimate is
   significantly *negative*, not merely insignificant.
4. **At least 60% of instruments positive.** 2 of 16, or 12.5%. Failed.

## What the failure actually says

The raw rule is flat: +0.0060R per trade before cost, which is statistically nothing across
29,000 trades. The cost of trading it is 0.0573R per trade on average. So the thread was
never a signal that cost then ate; it was noise that cost made into a loss. That is the same
conclusion the engine and the other five strategy families reached on the broker's own
candles, now measured on a longer, independent series.

Two instruments came out positive: XAUUSD at +0.0479R (t 2.22) and USDJPY at +0.0260R
(t 1.16). Neither clears the bar on its own, and with 16 instruments tested, the chance of at
least one t above 2 by luck is about 56%. Reading gold as the survivor would be exactly the
cell-picking the pre-registration was written to prevent.

## The source check

Yahoo hourly FX is level-offset from the broker by a roughly constant amount, which does not
matter to a rule that reads changes, so it was measured and set aside. On one-bar changes,
against the broker's own 1h candles over the overlapping window:

| Instrument | Matched bars | One-bar change correlation | Mean abs disagreement | Verdict |
| --- | --- | --- | --- | --- |
| EURUSD | 3,307 | 0.9889 | 0.060 ATR | passes (needs 0.90 / 0.10) |
| GBPUSD | 3,307 | 0.9849 | 0.059 ATR | passes |
| XAUUSD (via `GC=F`) | 3,121 | 0.9892 | 0.042 ATR | passes |

Bars are aligned at lag 0, not shifted: correlation at ±1h is about 0.03.

The check could only be run on the three instruments the broker serves hourly candles for.
The other twelve share the same feed and the same field, and were not individually verified;
that is a limit of this test, stated rather than papered over.

**Excluded:** XAGUSD. The app has a measured 1h cost for it, but there are no broker hourly
silver candles to check the `SI=F` futures proxy against, and the pre-registration allows a
metal only if the check passes. It was run for information (-0.0096R, t -0.38) and is not in
the pooled number.

## The in-sample half

The pre-registration put the in-sample half at broker candles before 2026-07-01. The broker's
1h history starts 2026-06-02 22:00 UTC, so only about four weeks fall before that split. The
window the thread was actually found on is the broker's whole 1h series, 2026-06-02 to
2026-12-18, and on that window the three cells are:

| Cell | Trades | Net R | t |
| --- | --- | --- | --- |
| EURUSD 1h | 413 | +0.0692 | 1.29 |
| GBPUSD 1h | 427 | +0.0423 | 0.92 |
| XAUUSD 1h | 376 | +0.0190 | 0.43 |

So the sign agrees between halves, which is condition five, but the in-sample half as written
was almost empty and this is a deviation from the letter of the document. It changes nothing:
the out-of-sample half alone fails on three of four counts.

## What this closes

The question is closed. The 1h MACD/ROC momentum thread does not survive a powered test on
data it was not found on. No engine or strategy is added on the strength of it.

Nothing was changed in the app for this test: no gate, no fusion, no risk setting, no engine
list. The demo stays halted, the real account stays locked, and the calibration gate still
requires observations before it will let anything trade.
