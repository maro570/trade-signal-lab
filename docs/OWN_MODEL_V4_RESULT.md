# Result: Mizan on bid/ask bars, with the spread measured instead of assumed

Rules, data, features, folds, risk unit, cost bases and pass bar are fixed in
`docs/OWN_MODEL_V4_PREREGISTRATION.md`, committed before the run. The design is Mizan's
(`docs/OWN_MODEL_V2_RESULT.md`); the data and the cost are what changed.

**The plain sentence: the strongest signal this project has produced, and it still loses to the
spread.** On 20 years of Dukascopy-derived bid/ask bars the hourly IC is
+0.0533 [+0.0506, +0.0560] over
528,355 non-overlapping hours, with all five instruments positive and
every interval excluding zero - twice the hourly IC the Yahoo bars gave. Net R after the
**measured** spread is still negative at every horizon: -0.0413R
at one hour and -0.0223R at three days. At three
days the IC is -0.0037 [-0.0262, +0.0189], which contains zero.
The bar fails on A and C.

**And the cost assumption was wrong in both directions**, which matters for everything this
project reported before: far too generous on gold (5.7x at the traded bars), on GBPUSD (2.2x)
and mildly on EURUSD and AUDUSD (1.2-1.3x), and too harsh on USDJPY (0.69x). Every net R this
project has reported is therefore optimistic on gold, GBPUSD, EURUSD and AUDUSD, and
conservative on USDJPY.

## 1. The three sources, and what came back

| Source | Result |
| --- | --- |
| EV Trading Labs (`evtradelabs.com/api/simulator/data/...`) | **Works.** Free historical years of gzipped JSON per symbol, timeframe and year, with bid and ask. No account created. |
| HistData.com | **Reachable.** The download page loads; the file needs a POST with the page's own token, which was not needed once the first source worked. |
| Binance public data (`data.binance.vision`) | **Reachable.** A real monthly kline zip downloads (BTCUSDT 1h 2024-01, 43 KB). Not used here; BTCUSD is on the demo book and this is the source for it when we want it. |

Coverage as the files actually serve it, not as the catalogue claims:

| Instrument | Hourly bars | First bar | Last bar | Daily bars |
| --- | --- | --- | --- | --- |
| EURUSD | 141,506 | 2003-05-04 21:00 | 2025-12-31 21:00 | 7,090 |
| GBPUSD | 141,492 | 2003-05-04 21:00 | 2025-12-31 21:00 | 7,089 |
| USDJPY | 68,556 | 2015-01-01 22:00 | 2025-12-31 21:00 | 3,439 |
| AUDUSD | 68,557 | 2015-01-01 22:00 | 2025-12-31 21:00 | 3,439 |
| XAUUSD | 136,732 | 2003-05-05 00:00 | 2025-12-31 21:00 | 7,055 |

EURUSD, GBPUSD and gold start in 2003; USDJPY and AUDUSD only from 2015, which is what their
files serve. 2026 returns 401 (account required) and is excluded, as instructed.

## 2. Is this data clean? The check that caught the last one

| Check | Result |
| --- | --- |
| Served D1 against an aggregation of its own H1 by UTC date | **Exact.** Close, high and low match to 0.0 bp on all five instruments, 100% of days within 1 bp. |
| Next hour's open against the previous hour's close | Median 0.08-0.22 bp, mean 0.32-1.42 bp |
| Next hour's open outside the previous hour's range | 1.98% (EURUSD), 2.15% (GBPUSD), 2.35% (gold) |

Compare that with the Yahoo daily bars, where the same checks gave 34.5 bp and 42% and produced
a fake IC of 0.44. This feed is internally consistent, so the hourly IC below is not a bar
artefact. One cosmetic imperfection worth knowing: 21-33% of bars open exactly at the previous
close, which is a stale open in a quiet hour rather than a leak.

## 3. The spread: measured, against what we have been assuming

Median over every bar in the file, and the mean actually paid at the bars where trades were
taken.

| Instrument | Measured spread, median (bp) | p10 | p90 | At the entry bars, mean (bp) | Assumed (bp) | Ratio measured/assumed | Direction of the error |
| --- | --- | --- | --- | --- | --- | --- | --- |
| AUDUSD | 1.428 | 1.076 | 2.247 | 1.74 | 1.468 | 1.19x | assumed too generous - every net R reported for it was optimistic |
| EURUSD | 0.444 | 0.176 | 1.338 | 0.617 | 0.485 | 1.27x | assumed too generous - every net R reported for it was optimistic |
| GBPUSD | 0.819 | 0.455 | 1.701 | 1.055 | 0.483 | 2.18x | assumed too generous - every net R reported for it was optimistic |
| USDJPY | 0.351 | 0.181 | 0.789 | 0.554 | 0.803 | 0.69x | assumed too harsh - net R was understated |
| XAUUSD | 2.599 | 1.651 | 9.424 | 3.712 | 0.648 | 5.73x | assumed too generous - every net R reported for it was optimistic |

### By hour of day

| Instrument | Cheapest hour (UTC) | Median there (bp) | Overall median (bp) | Best hour vs median |
| --- | --- | --- | --- | --- |
| AUDUSD | 15:00 | 1.332 | 1.428 | 0.93x |
| EURUSD | 4:00 | 0.335 | 0.444 | 0.75x |
| GBPUSD | 14:00 | 0.581 | 0.819 | 0.71x |
| USDJPY | 15:00 | 0.274 | 0.351 | 0.78x |
| XAUUSD | 15:00 | 2.308 | 2.599 | 0.89x |

There is no hour where the spread collapses to something that changes the arithmetic: the best
hour is only 1.1-1.4x better than the median, so a rule that traded only in the cheapest hour
would still pay most of the same spread. Gold's spread is the widest relative to what we assumed
and it is also the instrument with the highest IC, which is why its hourly net R swings from
-0.003R on the assumed cost to -0.072R on the measured one.

A correction to what I reported when the source was first probed: I said AUDUSD showed a 4.1 pip
spread. That was one bar at the start of a year, in a thin session. The median AUDUSD spread over
20 years of hourly bars is 1.428 bp, about 0.88 pip, which
is what the project had assumed.

## 4. The information coefficient

### 1 hour (hourly frame)

| Instrument | IC at 1 hour | 95% CI | n | Hit rate | folds |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.0339 | [+0.0263, +0.0415] | 66993 | 0.515 | 67 |
| EURUSD | +0.0512 | [+0.0459, +0.0566] | 133000 | 0.526 | 133 |
| GBPUSD | +0.0487 | [+0.0433, +0.0541] | 132990 | 0.524 | 133 |
| USDJPY | +0.0237 | [+0.0161, +0.0313] | 66991 | 0.515 | 67 |
| XAUUSD | +0.0764 | [+0.0710, +0.0819] | 128381 | 0.531 | 133 |
| **pooled** | **+0.0533** | **[+0.0506, +0.0560]** | **528355** | **0.524** | - |

### 1 day (daily frame)

| Instrument | IC at 1 day | 95% CI | n | Hit rate | folds |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | -0.0029 | [-0.0403, +0.0345] | 2750 | 0.487 | 11 |
| EURUSD | -0.0159 | [-0.0417, +0.0100] | 5750 | 0.496 | 23 |
| GBPUSD | -0.0163 | [-0.0422, +0.0095] | 5749 | 0.495 | 23 |
| USDJPY | -0.0316 | [-0.0689, +0.0058] | 2750 | 0.474 | 11 |
| XAUUSD | +0.0167 | [-0.0092, +0.0425] | 5724 | 0.511 | 23 |
| **pooled** | **-0.0049** | **[-0.0180, +0.0081]** | **22723** | **0.496** | - |

### 3 days (daily frame)

| Instrument | IC at 3 days | 95% CI | n | Hit rate | folds |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.0240 | [-0.0408, +0.0886] | 917 | 0.510 | 11 |
| EURUSD | -0.0210 | [-0.0657, +0.0238] | 1917 | 0.499 | 23 |
| GBPUSD | +0.0001 | [-0.0447, +0.0449] | 1917 | 0.485 | 23 |
| USDJPY | -0.0416 | [-0.1061, +0.0232] | 917 | 0.481 | 11 |
| XAUUSD | +0.0026 | [-0.0423, +0.0475] | 1908 | 0.507 | 23 |
| **pooled** | **-0.0037** | **[-0.0262, +0.0189]** | **7576** | **0.496** | - |

### 10 days (daily frame)

| Instrument | IC at 10 days | 95% CI | n | Hit rate | folds |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.0424 | [-0.0762, +0.1599] | 275 | 0.502 | 11 |
| EURUSD | -0.0790 | [-0.1598, +0.0027] | 575 | 0.452 | 23 |
| GBPUSD | -0.0084 | [-0.0901, +0.0734] | 575 | 0.492 | 23 |
| USDJPY | -0.1116 | [-0.2269, +0.0068] | 275 | 0.494 | 11 |
| XAUUSD | -0.0267 | [-0.1084, +0.0553] | 573 | 0.499 | 23 |
| **pooled** | **-0.0265** | **[-0.0676, +0.0146]** | **2273** | **0.485** | - |

The hourly signal is the one real result in this document, and it is a reversal signal: the
sign-of-last-return baseline has an IC of -0.0432
[-0.0459, -0.0405], so the model is finding the same thing the naive baseline
finds, better. It decays to nothing by three days.

## 5. Net R, measured cost beside the assumed one

### 1 hour

| Instrument | net R, measured spread | 95% CI | net R, assumed spread | 95% CI | n |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | -0.0588 | [-0.0627, -0.0550] | -0.0494 | [-0.0533, -0.0457] | 66993 |
| EURUSD | -0.0160 | [-0.0189, -0.0133] | -0.0124 | [-0.0150, -0.0096] | 133000 |
| GBPUSD | -0.0370 | [-0.0396, -0.0343] | -0.0123 | [-0.0149, -0.0096] | 132990 |
| USDJPY | -0.0226 | [-0.0268, -0.0187] | -0.0378 | [-0.0421, -0.0339] | 66991 |
| XAUUSD | -0.0724 | [-0.0754, -0.0693] | -0.0034 | [-0.0063, -0.0006] | 128381 |
| **pooled** | **-0.0413** | **[-0.0429, -0.0395]** | **-0.0181** | **[-0.0198, -0.0164]** | **528355** |

### 3 days

| Instrument | net R, measured spread | 95% CI | net R, assumed spread | 95% CI | n |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | -0.0313 | [-0.0839, +0.0236] | -0.0210 | [-0.0735, +0.0336] | 917 |
| EURUSD | -0.0334 | [-0.0713, +0.0026] | -0.0299 | [-0.0678, +0.0060] | 1917 |
| GBPUSD | -0.0289 | [-0.0670, +0.0048] | -0.0217 | [-0.0600, +0.0120] | 1917 |
| USDJPY | -0.0284 | [-0.0815, +0.0292] | -0.0245 | [-0.0783, +0.0329] | 917 |
| XAUUSD | +0.0028 | [-0.0360, +0.0419] | +0.0196 | [-0.0194, +0.0586] | 1908 |
| **pooled** | **-0.0223** | **[-0.0426, -0.0031]** | **-0.0136** | **[-0.0341, +0.0059]** | **7576** |

### 10 days

| Instrument | net R, measured spread | 95% CI | net R, assumed spread | 95% CI | n |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.0201 | [-0.1459, +0.1757] | +0.0307 | [-0.1343, +0.1861] | 275 |
| EURUSD | -0.1425 | [-0.2636, -0.0243] | -0.1369 | [-0.2584, -0.0170] | 575 |
| GBPUSD | -0.1079 | [-0.2335, +0.0036] | -0.0914 | [-0.2183, +0.0188] | 575 |
| USDJPY | -0.0827 | [-0.2556, +0.0859] | -0.0762 | [-0.2478, +0.0926] | 275 |
| XAUUSD | -0.0264 | [-0.1517, +0.1041] | -0.0103 | [-0.1361, +0.1198] | 573 |
| **pooled** | **-0.0776** | **[-0.1432, -0.0105]** | **-0.0659** | **[-0.1318, +0.0011]** | **2273** |

At the measured spread, four of five instruments lose money at three days and all five lose at
one hour. The assumed basis makes the same trades look between 0.007R and 0.02R better per trade
depending on the instrument, which is the size of the error every earlier document carried.

## 6. Against the pass bar, fixed before the run

| Bar | Result |
| --- | --- |
| A. Pooled 3-day IC with a 95% CI lower bound above zero | **Fails**: -0.0037 [-0.0262, +0.0189]. |
| B. At least three of the five instruments positive at 3 days | **Passes, barely**: 3 of five (AUDUSD, GBPUSD, XAUUSD), and two of them are within 0.003 of zero. |
| C. Pooled net R after the measured spread at 3 days above zero, clustered CI lower bound above zero | **Fails**: -0.0223R [-0.0426, -0.0031]. |

Two of three fail. A pass at another horizon while three days fails is not a pass: the 1-hour
cell has the highest IC and the worst net R (-0.0413R),
so there is no horizon where this design is worth trading.

## 7. What this settles

With real bid and ask, 20 years, and the cost measured rather than assumed, the answer is the
same as it was on assumed costs: the information is smaller than the spread at every horizon the
data can measure. The hourly IC of +0.0533 is the best this
project has found and it is worth about a third of the spread it pays.

It also puts a number on how much of the earlier record rested on the cost guess: on gold the
assumed spread was 5.7x too small, and gold is the instrument whose hourly cell was the only one
that cleared cost in the first two designs. That cell was an artefact of the assumption, not of
the market.

What is left, and it is small: the hourly reversal is real and repeatable across 20 years, so a
design that trades it only in the cheapest hour, on the cheapest instrument, at a size where the
spread is a smaller fraction of the move, is the only remaining question. That is a new
pre-registration, with a cost model that includes the spread-by-hour table above, and it starts
from a real signal rather than from zero. It is not attempted here.
