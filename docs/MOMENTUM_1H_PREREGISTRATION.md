# Pre-registered test: MACD/ROC momentum at 1h

Status: written 2026-12-20, before any out-of-sample number was computed. The commit that
adds this file contains no result. If a later commit changes the bar below, the git history
shows the order.

## What is being tested, and why it needs a test

Scoring the six strategy families on the broker's own 1h candles found one thread that was
not obviously noise: MACD/ROC momentum was positive on all three instruments, pooling to
1,216 trades at +0.044R net per trade with t = 1.59. That is a thread, not a result: it was
found by looking at many cells, it is short of significance, and the three instruments share
a period and a market.

So this is the one properly powered test it gets. It closes the question either way.

## The hypothesis

`macd_roc_momentum` exactly as `backend/strategy_engine.py` implements it, unchanged: MACD
line (EMA12 - EMA26) against its EMA9 signal line, confirmed by the five-bar rate of change,
taking the direction the two agree on, and only when the regime is `trend` or `transition`.
No parameter is re-tuned, and no filter is added.

- Horizon: three 1h bars, entered at the close of the signal bar.
- Stop for R: 1.5 x ATR(14) of the signal window, the same multiple the app places.
- Cost: the measured median cost per R for that instrument and 1h from the app's feed cost
  store. A slot with no measurement is excluded, not estimated.
- Statistic: mean net R per trade, pooled across instruments.

## The data

Broker candles are the in-sample half: they cover about four months at 1h and are where the
thread was found. They cannot test it.

Out-of-sample is hourly history from Yahoo Finance's chart endpoint (`interval=1h`,
`range=730d`), which reaches back to 2024. Before it is used, it must pass two checks against
the broker's own candles on the overlapping window, both fixed here in advance:

1. The level offset is reported separately from the disagreement. A constant offset is
   harmless to a rule that reads changes, so it is measured and set aside, not counted as
   error.
2. After that offset is removed, the one-bar change correlation must be at least 0.90 and the
   mean absolute one-bar disagreement must be at most 0.10 ATR. If a source fails either, it
   is not used and the test says so.

Gold and silver are spot on the broker but Yahoo serves only futures (`GC=F`, `SI=F`). They
are included only if the same checks pass on their one-bar changes (correlation at least
0.90, disagreement at most 0.10 ATR); otherwise they are excluded and named as excluded.

## Instruments

Every FX instrument that the app already scans, has a measured 1h cost for, and Yahoo serves:
the majors (EURUSD, GBPUSD, USDJPY, AUDUSD, USDCAD, USDCHF, NZDUSD) and the crosses the app
knows (EURJPY, GBPJPY, EURCHF, EURCAD, AUDJPY, CADJPY, CHFJPY, NZDJPY). Plus XAUUSD and
XAGUSD if the futures check passes. The list is fixed here, not chosen later.

## The split

The thread was found on the broker window, roughly 2026-07-01 onwards. Everything earlier is
out-of-sample. Concretely:

- In-sample: broker 1h candles, from the first bar the broker serves to 2026-06-30.
- Out-of-sample: Yahoo 1h bars before 2026-07-01.

No choice is made on the out-of-sample half. Both halves are reported separately, and the
pass or fail is decided on the out-of-sample half alone.

## The pass bar

The rule passes only if all four hold on the out-of-sample half:

1. At least 2,000 trades, pooled. With a per-trade standard deviation near 0.9R, 2,000
   trades give about 80% power to detect +0.05R at a one-sided 5% level; below that the test
   cannot see the effect it is looking for and does not count.
2. Pooled mean net R of at least +0.05R per trade. That is the effect size worth believing:
   roughly one and a half times the cost of the cheapest slot in the book.
3. One-sided p < 0.05 using a standard error clustered by timestamp, because instruments
   trading the same hour are not independent observations.
4. Sign agreement: at least 60% of the instruments with 100 or more trades show a positive
   mean net R.

The in-sample half must also be positive, or the result is reported as a failed replication
even if the out-of-sample half passes.

Anything else is a fail, including "positive but short of the bar". A fail closes the
question: the app is an execution and risk tool, and no further engine or strategy is added
on the strength of a thread.

## What is reported either way

Per instrument: trades, hit rate, break-even hit rate, average gross R, average net R, t
statistic. Pooled: mean net R, its clustered standard error, a 95% confidence interval, and
the count. Plus the source check numbers, the excluded instruments and why, and a plain
sentence on whether the bar was met.
