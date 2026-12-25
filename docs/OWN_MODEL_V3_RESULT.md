# Result: the multi-day horizon, on 27 years of ECB reference rates

Rules, instruments, features, folds, risk unit, spread basis and pass bar are fixed in
`docs/OWN_MODEL_V3_PREREGISTRATION.md`, committed before the first run. The two hourly designs
are `docs/OWN_MODEL_RESULT.md` and `docs/OWN_MODEL_V2_RESULT.md`; this is the horizon neither
could measure.

**The plain sentence: the answer is zero, and the research question is closed.** On 27 years of
official daily reference rates, at the horizon where cost per R is 0.0017-0.0058 instead of
0.021-0.119, the pooled IC at three days is -0.0037 with an
interval of [-0.0261, +0.0186] that contains zero, two of four instruments are
positive, net R before swap is -0.000004R and the breakeven swap per night is
+0.0006% - so there is nothing for a swap to eat. All four parts of the pass bar
fail.

## 1. The data, and what it costs in coverage

The European Central Bank's full reference-rate history, one file, one provider:
`https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip`. Coverage as the file serves it: **1999-01-04 to 2026-12-18**,
7161 business days. The four instruments are built from the same rows, so they
are aligned by construction: EURUSD = USD per euro, GBPUSD = USD/GBP, USDJPY = JPY/USD,
AUDUSD = USD/AUD.

Usable feature rows per instrument after the 250-row warmup: **6911**,
about 27 years. Folds: 23 per horizon. Non-overlapping three-day windows:
7668 pooled, 1917 per instrument.

**Gold is not in this test.** No official gold fix was reachable from this environment: the
LBMA JSON endpoint returns 403, the Bundesbank series id for the LBMA fix in USD reports "series
not valid or not present", DBnomics' LBMA series returns 404, and FRED's CSV endpoint times out.
Rather than substitute a secondary source the instrument is out, and the bar was written for
four instruments before the run.

**The caveat that matters.** An ECB reference rate is a point-in-time mid fixed around 14:15
CET, not a print anyone could trade at. The cost side charges a broker spread as if it were, so
the cost is the strict part of this test, which is the direction one wants it to err.

## 2. What the data no longer carries

The source has a close and nothing else - no high, no low, no volume. So the candle-shape
inputs, the ATR-based inputs and the intraday calendar are gone, and the risk unit is not ATR:

* **gone**: `atr14_pct`, `range_atr`, `body_atr`, `close_location`, `atr_percentile_250`,
  `upper_wick_frac`, `lower_wick_frac`, `body_frac`, `pressure_5`, `tod_sin`, `tod_cos`;
  `dow_sin`/`dow_cos` cut on purpose (one fix a day has no session to model).
* **kept, 20 inputs**: five multi-horizon returns, three realised volatilities, two distances
  from long moving averages in units of the pair's own move over that window, a trend marker,
  a cross-instrument correlation and the other three pairs' five- and twenty-day returns.
* **the risk unit**: `1.5 x close x sigma_20 x sqrt(h)`. Same 1.5 multiple as the app's stop,
  with horizon-scaled realised volatility standing in for average true range. This R is not the
  hourly documents' R and the two are not compared.

## 3. The information coefficient

### 3 days

| Instrument | IC at 3 days | 95% CI | n | Hit rate | sign(last return) IC |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | -0.0209 | [-0.0656, +0.0239] | 1917 | 0.498 | -0.0579 |
| EURUSD | -0.0250 | [-0.0697, +0.0197] | 1917 | 0.493 | +0.0091 |
| GBPUSD | +0.0324 | [-0.0124, +0.0770] | 1917 | 0.517 | -0.0183 |
| USDJPY | +0.0048 | [-0.0400, +0.0495] | 1917 | 0.507 | -0.0098 |
| **pooled** | **-0.0037** | **[-0.0261, +0.0186]** | **7668** | **0.504** | **-0.0202** |

Paired delta against the sign-of-last-return baseline, week-clustered:
+0.0165 [-0.02306, +0.05626].

### 5 days

| Instrument | IC at 5 days | 95% CI | n | Hit rate | sign(last return) IC |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | -0.0368 | [-0.0944, +0.0211] | 1150 | 0.489 | -0.0223 |
| EURUSD | -0.0313 | [-0.0889, +0.0266] | 1150 | 0.496 | -0.0215 |
| GBPUSD | +0.0413 | [-0.0166, +0.0988] | 1150 | 0.508 | -0.0019 |
| USDJPY | -0.0223 | [-0.0800, +0.0356] | 1150 | 0.489 | -0.0264 |
| **pooled** | **-0.0143** | **[-0.0431, +0.0147]** | **4600** | **0.495** | **-0.0173** |

Paired delta: +0.0031 [-0.05255, +0.06004].

### 10 days

| Instrument | IC at 10 days | 95% CI | n | Hit rate | sign(last return) IC |
| --- | --- | --- | --- | --- | --- |
| AUDUSD | -0.0282 | [-0.1097, +0.0537] | 575 | 0.475 | -0.0874 |
| EURUSD | -0.0350 | [-0.1164, +0.0469] | 575 | 0.477 | -0.0673 |
| GBPUSD | +0.0806 | [-0.0011, +0.1613] | 575 | 0.520 | -0.0342 |
| USDJPY | -0.0304 | [-0.1119, +0.0515] | 575 | 0.504 | +0.0308 |
| **pooled** | **-0.0031** | **[-0.0440, +0.0378]** | **2300** | **0.494** | **-0.0391** |

Paired delta: +0.0360 [-0.02898, +0.10918].

Every horizon sits at zero. The 10-day pooled IC is the most extreme at
-0.0031, and its interval still spans zero. Predicting zero is
therefore as good as this model at every horizon, which is the honest baseline to read these
against.

## 4. Net R before swap at 3 days, and the swap that would be needed

Swap is not observable offline, so it is not charged. What is reported is the result before
swap, and the swap per night at which the result disappears.

| Instrument | gross R | cost R | net R before swap | 95% CI (week-clustered) | n | breakeven swap per night (% of notional) |
| --- | --- | --- | --- | --- | --- | --- |
| AUDUSD | -0.0043 | +0.0095 | -0.0138 | [-0.0476, +0.0214] | 1917 | -0.0062 |
| EURUSD | -0.0152 | +0.0041 | -0.0193 | [-0.0546, +0.0125] | 1917 | -0.0061 |
| GBPUSD | +0.0279 | +0.0039 | +0.0240 | [-0.0110, +0.0575] | 1917 | +0.0082 |
| USDJPY | +0.0155 | +0.0064 | +0.0092 | [-0.0260, +0.0423] | 1917 | +0.0010 |
| **pooled** | - | - | **-0.0000** | **[-0.0194, +0.0176]** | **7668** | **+0.0006** |

Two of four instruments are positive before swap (GBPUSD +0.0240R,
USDJPY +0.0092R) and two are negative,
and the pooled figure is -0.000004R with an interval of [-0.0194, +0.0176]. The breakeven
swap is the number that decides it: +0.0006% of notional per night pooled, against
the 0.02% the bar required and against the project's own measured 3-day breakevens of
0.0108%-0.0880%. There is no margin here for a swap to eat, because there is no margin.

## 5. Against the pass bar, fixed before the run

| Bar | Result |
| --- | --- |
| A. Pooled 3-day IC with a 95% CI lower bound above zero | **Fails**: -0.0037 [-0.0261, +0.0186]. |
| B. At least three of four instruments positive at 3 days | **Fails**: 2 of four (GBPUSD, USDJPY). |
| C. Pooled net R before swap at 3 days above zero, clustered CI lower bound above zero | **Fails**: -0.000004R [-0.0194, +0.0176]. |
| D. Median breakeven swap per night at or above 0.02% of notional | **Fails**: +0.0006%. |

Four of four fail. The question this project has been asking since the first momentum test -
whether any rule built on free data carries information that survives the cost of trading it -
is answered for the horizons that can be measured on free data: no.

## 6. What this does and does not settle

It settles the multi-day horizon on free official data, with 27 years, 7,668 non-overlapping
three-day observations and a cost that is four to twenty times lower than the hourly frame's.
A 0.02-0.03 IC would have shown up here as a positive net R with a breakeven swap well above
0.02%. It did not.

It does not settle three things, and they are named rather than implied:

1. **Gold.** The one instrument whose cost per R is lowest is missing, because no official fix
   was reachable. The hourly work found its one clearing cell on gold, so this is the gap most
   worth closing - one working source away.
2. **Swap.** The result is before swap by necessity. That makes it an upper bound, and an upper
   bound that is already zero needs no further discounting.
3. **Paid data.** Every test in this project has used free bars. Nothing here says a paid feed
   with order-book or positioning data carries no information; it says free data does not.

## 7. Reproduce

```
python3 research/own_model_v3.py --fetch --data /tmp/ecb --out /tmp/ecb/own_model_v3_result.json
python3 research/own_model_v3_report.py --result /tmp/ecb/own_model_v3_result.json \
    --out docs/OWN_MODEL_V3_RESULT.md
```
The run takes about 11 seconds on two cores, download included.
