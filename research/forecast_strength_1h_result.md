# Forecast-strength selection at 1h: result

**Verdict: UNDERPOWERED - the confirmation sample came in below the 1,500 floor, so no verdict is claimed**

Spec: `research/FORECAST_STRENGTH_1H_PREREGISTRATION.md`, committed before any result existed. Run code: `research/forecast_strength_1h_test.py`, `research/forecast_strength_cost.py`, `research/forecast_strength_analysis.py`. Branch `research/forecast-strength-1h`, commit `PR #262 (branch head)`.

## The number

| quantity | value |
|---|---|
| confirmation trades | 116 |
| mean **gross** R | -0.0509 |
| mean **all-in cost** R | 0.0584 |
| mean **net** R | -0.1093 |
| 95% CI on net R (clustered by week; one instrument only) | [-0.2340, +0.0155] |
| t on net R | -1.72 |
| 95% CI on gross R | [-0.1767, +0.0750] |
| t on gross R | -0.79 |
| directional hit rate | 47.41% |
| total cost charged across the sample | 6.8 R |

## Pass bar, as frozen

| condition | required | actual | met |
|---|---|---|---|
| net R | >= +0.020 | -0.1093 | no |
| 95% CI lower bound | > 0 | -0.2340 | no |
| instruments positive | >= 2 | 0 of 1 | no |
| sample floor | >= 1,500 | 116 | no |

## Per instrument

| instrument | trades | gross R | cost R | net R | net R, no slippage | hit % |
|---|---|---|---|---|---|---|
| EURUSD | 116 | -0.0509 | 0.0584 | -0.1093 | -0.0978 | 47.41 |

## What the cost is made of

| instrument | spread R | slippage R | swap R | total cost R | total charged (R) |
|---|---|---|---|---|---|
| EURUSD | 0.0458 | 0.0114 | 0.0012 | 0.0584 | 6.8 |

## Strength terciles in the confirmation window (supporting, not a pass criterion)

| tercile | trades | mean net R |
|---|---|---|
| tercile 1 low | 279 | -0.0564 |
| tercile 2 mid | 278 | -0.0055 |
| tercile 3 high | 278 | -0.0358 |

## Run facts

- Forecasts scored: 1,627 (1h bars, 512-bar context, 3-bar horizon, non-overlapping, step 3)
- Development period observations: 792; frozen threshold (80th percentile of forecast strength): 0.229144
- Confirmation observations: 835; trades taken above the threshold: 116
## Why this is a partial, and what it cannot carry

This run was stopped on instruction before it finished. The engine was being removed from the
server, so no further origins were launched. What follows is what had been scored at the moment
of stopping: **1,627 forecasts, one instrument (EURUSD), 116 confirmation trades.**

Three things are therefore not what the frozen spec asked for, and none of them is a substitute
for it:

- **One instrument, not five.** The clustering by instrument is undefined with a single
  instrument, so the interval above is clustered by week only. It is labelled that way in the
  result JSON (`cluster_basis`).
- **A partial development period.** The frozen threshold (0.229144) was computed on 792
  development observations covering roughly eight of the twelve development months, not the full
  year.
- **116 confirmation trades against a floor of 1,500.** The sample is about 8% of the required
  size, so its standard error is roughly 3.5x larger than the design intended.

The pass bar needs at least two instruments positive; with one instrument that condition cannot
be met by construction. **No verdict is claimed.** What the numbers do say, at this sample size:

- the point estimate is negative on **gross R** (-0.0509) before any cost is charged, and the
  gross interval spans zero;
- the all-in cost basis (0.0584R on EURUSD) is about 1.9x the record's spread-only figure
  (0.0310R), because it charges the realised 24-hour average spread plus slippage and swap rather
  than a median spread;
- the strength terciles do not improve monotonically (low -0.0564, mid -0.0055, high -0.0358),
  which is the pattern a zero-edge signal produces rather than a magnitude effect.

None of that is a finding. It is a partial that points the same way as the rest of the record and
cannot close the question on its own.
