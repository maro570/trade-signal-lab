# Result: Mizan (ميزان), the model we train ourselves, built from the properties of the engines we looked at

Model id `mizan`; display name ميزان, "the scale" - the owner named it on 2026-12-20. This is
the second design; the first one, without the borrowed properties, is
`docs/OWN_MODEL_RESULT.md` and is its predecessor rather than a different model.

Rules, features, frames, heads, thresholds and pass bars are fixed in
`docs/OWN_MODEL_V2_PREREGISTRATION.md`, committed before the first v2 run. The first design's
result is `docs/OWN_MODEL_RESULT.md` and is not changed by this one.

**The plain sentence: still not worth continuing.** The borrowed properties produced a
higher and more even hourly IC - +0.0259 pooled
against the first design's +0.0201, positive on all five instruments with an interval that
excludes zero on each - and on a paired comparison against the first design the improvement
is +0.0058 with a clustered interval of [-0.00569, +0.01770] that contains zero. So
the properties bought a better-looking number and no measurable edge. One of the six
properties, the probabilistic output, did not work at all: its fit diverged and its coverage
number describes the optimiser, not the market. At the hourly cost the measured IC clears the
break-even IC on one of the five instruments.

## 1. The six properties, and what each one actually delivered

| Property | Built as | Delivered? |
| --- | --- | --- |
| probabilistic output | three linear quantile models per fold, pinball loss, q10/q50/q90 of the risk-normalised return | **No.** The fit diverged: its loss is above the constant-quantile baseline on every fold (section 7). The band covers 0.267 of outcomes instead of 80%, which is a statement about the optimiser. |
| cross-instrument input | each other instrument's `ret_1`, `ret_5`, `vol_20` at the same timestamp: twelve inputs | As an input, yes. Whether it helped is **not measured**: no ablation was run, and running one now would be a search over designs. |
| small and fast on CPU | numpy linear algebra only, no downloads | Yes. 1.96 seconds per fold, 15.65 s for the whole hourly frame including both heads. |
| long lookback | `ret_60`, `ret_250`, `vol_250`, `dist_sma250` | As inputs, yes. Effect **not measured**, same reason. |
| training that targets the rank correlation | a ridge head fitted to the within-fold, within-instrument rank of the forward return | Yes, and it is the head every IC below is measured on. It is the one design change that is separable from the rest: it is a different target, not an extra column. |
| candle representation | upper wick, lower wick, body as fractions of the bar's range, plus five bars of signed pressure | As inputs, yes. Effect **not measured**, same reason. |

The guardrail held: nothing here was tuned. `alpha = 10.0`, 600 iterations, the step schedule
and the fold sizes are the ones the pre-registration fixed, and they were not revisited after
any number appeared. The quantile head failed at those settings and is reported as a failure
rather than repaired and re-reported.

## 2. Frames and data

Same provider and window as the first design: Yahoo Finance's chart endpoint, five
instruments, one source, nothing stitched. The hourly frame is the provider's own hourly bars
(2024-03-04, gold 2024-07-29, to 2026-12-18). The aggregated daily frame is new: daily bars
built from that hourly series by UTC date, because the provider's own daily FX bars are not a
day's trading - their high and low span the day while their open and close sit at its start
(`docs/OWN_MODEL_RESULT.md` section 6).

| Frame | Bars per instrument | Usable feature rows |
| --- | --- | --- |
| hourly | 13,442 - 17,272 | 39428 non-overlapping origins pooled |
| aggregated daily | 467 - 553 | 1517 at 1 day, 506 at 3 days |

## 3. The folds

Strictly walk-forward, contiguous, refit every fold, purge of `horizon` bars at each seam, no
shuffling. One model per instrument, because each instrument's twelve cross-instrument
columns name different instruments and its ranking target is its own ranks, so a pooled design
matrix would be positionally wrong.

| Frame / horizon | Folds | First fold trains | First fold predicts | Last fold predicts | Training rows per fold | Seconds per fold |
| --- | --- | --- | --- | --- | --- | --- |
| 1d_agg_h1 | 6 | 2025-01-22 00:00 -> 2025-11-25 00:00 | 2025-11-26 00:00 -> 2026-02-03 00:00 | 2026-10-08 00:00 -> 2026-12-14 00:00 | 1142 -> 1254 | 0.1 |
| 1d_agg_h3 | 6 | 2025-01-22 00:00 -> 2025-11-25 00:00 | 2025-11-26 00:00 -> 2026-02-03 00:00 | 2026-10-08 00:00 -> 2026-12-14 00:00 | 1131 -> 1244 | 0.1 |
| 1h_h1 | 8 | 2024-03-19 00:00 -> 2025-07-03 13:00 | 2025-07-03 14:00 -> 2025-09-01 14:00 | 2026-08-27 10:00 -> 2026-10-26 11:00 | 37116 -> 39433 | 1.96 |

## 4. The information coefficient, hourly frame

| Instrument | Ranking-head IC | 95% CI | n | Hit rate | Coverage of q10-q90 |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.0229 | [+0.0010, +0.0448] | 8030 | 0.511 | 0.316 |
| EURUSD | +0.0326 | [+0.0106, +0.0544] | 8000 | 0.512 | 0.277 |
| GBPUSD | +0.0235 | [+0.0016, +0.0454] | 8003 | 0.510 | 0.309 |
| USDJPY | +0.0234 | [+0.0014, +0.0453] | 7953 | 0.513 | 0.116 |
| XAUUSD | +0.0255 | [+0.0028, +0.0482] | 7442 | 0.515 | 0.319 |
| **pooled** | **+0.0259** | **[+0.0160, +0.0358]** | **39428** | **0.512** | **0.267** |

Paired delta against the sign-of-last-return baseline, on identical origins:
**+0.0497** IC, week-clustered 95% CI
[+0.02802, +0.07169] over 69 weeks.

| Instrument | sign(last return) IC | 95% CI | n |
| --- | --- | --- | --- |
| AUDUSD | -0.0413 | [-0.0631, -0.0194] | 8030 |
| EURUSD | -0.0260 | [-0.0478, -0.0040] | 8000 |
| GBPUSD | -0.0371 | [-0.0589, -0.0152] | 8003 |
| USDJPY | -0.0137 | [-0.0356, +0.0083] | 7953 |
| XAUUSD | -0.0123 | [-0.0350, +0.0104] | 7442 |
| **pooled** | **-0.0238** | **[-0.0336, -0.0139]** | **39428** |

## 5. Did the borrowed properties beat the first design?

Both designs re-run on the identical hourly origins with their own frozen code
(`research/own_model_v1_vs_v2.py`), paired on 39428 origins:

| | First design | Second design |
| --- | --- | --- |
| Pooled IC | +0.0201 | +0.0259 |
| 95% CI (Fisher-z) | [+0.0102, +0.0300] | [+0.0160, +0.0358] |

Paired delta, second minus first: **+0.0058** IC, week-clustered 95% CI
[-0.00569, +0.01770]. The interval contains zero, so the improvement is not measurable at this
sample. Per instrument:

| Instrument | First design IC | Second design IC | n |
| --- | --- | --- | --- |
| AUDUSD | +0.0217 | +0.0229 | 8030 |
| EURUSD | +0.0242 | +0.0326 | 8000 |
| GBPUSD | +0.0243 | +0.0235 | 8003 |
| USDJPY | +0.0028 | +0.0234 | 7953 |
| XAUUSD | +0.0249 | +0.0255 | 7442 |

The second design is more even - the first design's USDJPY cell was +0.0028 and is now
+0.0234 - but "more even" is not "more
information", and the paired test is what decides it.

## 6. Does the hourly IC clear the hourly cost?

| Instrument | measured IC | sd of the 1h return in R | measured cost per R at 1h | break-even IC | edge per trade (IC x sd) | clears? |
| --- | --- | --- | --- | --- | --- | --- |
| AUDUSD | +0.0229 | 0.550 | 0.0655 | 0.119 | +0.0126 | no |
| EURUSD | +0.0326 | 0.538 | 0.0310 | 0.058 | +0.0175 | no |
| GBPUSD | +0.0235 | 0.542 | 0.0300 | 0.055 | +0.0127 | no |
| USDJPY | +0.0234 | 0.488 | 0.0344 | 0.070 | +0.0114 | no |
| XAUUSD | +0.0255 | 0.481 | 0.0101 | 0.021 | +0.0123 | yes |

One of five clear. The pattern is the first design's, unchanged: the hourly
horizon's cost per R is two to six times what a 0.02-0.03 IC is worth.

## 7. The probabilistic output, which did not work

The quantile head is three linear pinball-loss fits per fold on the forward return in ATR
units. It diverged: the loss of the fit is worse than simply predicting the training
quantile, on every fold, for every quantile.

| Quantile | Mean pinball loss of the fit | Mean loss of the constant quantile | Folds where the fit beat the constant | Folds |
| --- | --- | --- | --- | --- |
| q0.1 | 23.990521 | 0.135392 | 0 | 40 |
| q0.5 | 21.946991 | 0.257167 | 0 | 40 |
| q0.9 | 23.835276 | 0.131433 | 0 | 40 |

The cause is the target's tails: a return divided by the entry bar's ATR explodes when the ATR
is small, and a subgradient step that does not shrink fast enough chases those points. The
honest reading is that this run did not deliver the property. Winsorising the target would
almost certainly fix it, and that fix is deliberately not shipped here: it would be a design
change made after seeing a failure, which is the one thing the specification forbids. The
coverage column in section 4 is therefore reported and not believed.

## 8. The aggregated daily frame, and the 3-day result

The frame is built from the hourly series, so its close is the last hour's close and its next
open is the next day's first hour: the gap column below is the check that the entry is a price
that exists. It is 2.7-4.8 bp for the FX pairs, which is a real rollover and not a data
artefact. Gold's 9.5-13.8 bp is larger because the UTC day boundary falls in the middle of its
session.

**One day:**

| Instrument | Ranking-head IC | 95% CI | n |
| --- | --- | --- | --- |
| AUDUSD | -0.1064 | [-0.2170, +0.0069] | 300 |
| EURUSD | +0.0042 | [-0.1091, +0.1174] | 300 |
| GBPUSD | +0.0230 | [-0.0904, +0.1359] | 300 |
| USDJPY | +0.0562 | [-0.0574, +0.1684] | 300 |
| XAUUSD | +0.0206 | [-0.0898, +0.1305] | 317 |
| **pooled** | **+0.0030** | **[-0.0474, +0.0533]** | **1517** |

**Three days:**

| Instrument | Ranking-head IC | 95% CI | n |
| --- | --- | --- | --- |
| AUDUSD | -0.2567 | [-0.4314, -0.0635] | 100 |
| EURUSD | +0.0447 | [-0.1531, +0.2390] | 100 |
| GBPUSD | +0.0296 | [-0.1678, +0.2247] | 100 |
| USDJPY | +0.1316 | [-0.0666, +0.3197] | 100 |
| XAUUSD | -0.0782 | [-0.2650, +0.1143] | 106 |
| **pooled** | **-0.0380** | **[-0.1248, +0.0493]** | **506** |

Net R at three days, all-in cost with the basis named (`all_in_partial`: spread observed,
commission/swap/slippage missing):

| Instrument | gross R | cost R | net R | 95% CI (week-clustered) | n | mean abs close-to-open gap (bp) |
| --- | --- | --- | --- | --- | --- | --- |
| AUDUSD | -0.0856 | +0.0081 | -0.0937 | [-0.1834, -0.0072] | 100 | 4.47 |
| EURUSD | -0.0182 | +0.0037 | -0.0219 | [-0.1132, +0.0636] | 100 | 3.14 |
| GBPUSD | +0.0208 | +0.0034 | +0.0174 | [-0.0656, +0.0990] | 100 | 3.0 |
| USDJPY | +0.0704 | +0.0050 | +0.0654 | [-0.0339, +0.1648] | 100 | 2.69 |
| XAUUSD | +0.0049 | +0.0011 | +0.0038 | [-0.0748, +0.0809] | 106 | 9.51 |
| **pooled** | - | - | **-0.0057** | **[-0.0636, +0.0469]** | **506** | - |

Pooled: **-0.0057R** over
506 trades, week-clustered 95% CI
[-0.0636, +0.0469]. At one day it is
-0.0158R [-0.0497, +0.0147].

## 9. Against the pass bar, fixed before the run

| Bar | Result |
| --- | --- |
| A. Hourly pooled IC with a CI lower bound above zero, and a paired delta against the naive baseline whose clustered CI lower bound is above zero | **Passes**: IC +0.0259 [+0.0160, +0.0358], delta +0.0497 [+0.02802, +0.07169]. |
| B. Measured IC clears the break-even IC on at least three of five instruments | **Fails**: one of five (XAUUSD). |
| C. Pooled net R at 3 days above zero, clustered CI lower bound above zero, on at least 500 pooled and 100 per instrument | Floor met (506 pooled), **fails**: -0.0057R [-0.0636, +0.0469]. |
| D. Paired delta against the first design with a clustered CI lower bound above zero | **Fails**: +0.0058 [-0.00569, +0.01770]. |

Two of four fail, and B and D are the two that matter for "is this worth continuing": the
edge is smaller than the cost, and the second design is not measurably better than the first.
The one clear pass, A, is a statement about the baseline, not about the money.

## 10. What would change the answer

* A cost structure at the hourly horizon below about 0.01R per trade. Nothing in the project's
  record comes close; this is the binding constraint, not the model.
* A design that raises the hourly IC from 0.026 to something above 0.055 on EURUSD and 0.119 on
  AUDUSD without adding a parameter per observation. The second design's six properties moved
  it by 0.006, which is the scale of what this kind of feature engineering is worth here.
* A repaired probabilistic head (winsorised target, or an exact quantile fit) would be worth
  having as a risk tool even if the IC does not move, because a calibrated band is useful for
  position sizing. That is a separate piece of work and it is not claimed here.
