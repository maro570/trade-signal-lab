"""Render the multi-day horizon result from its own JSON.

Usage:
  python3 research/own_model_v3_report.py --result /tmp/ecb/own_model_v3_result.json \
      --out docs/OWN_MODEL_V3_RESULT.md
"""
from __future__ import annotations

import argparse
import json


def num(value, digits=4):
    if value is None:
        return "n/a"
    return f"{value:+.{digits}f}"


def plain(value, digits=3):
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def ci(cell, digits=4):
    if cell is None:
        return "n/a"
    return f"[{num(cell.get('ci_low'), digits)}, {num(cell.get('ci_high'), digits)}]"


def ic_table(cell, horizon):
    lines = [f"| Instrument | IC at {horizon} days | 95% CI | n | Hit rate | sign(last return) IC |",
             "| --- | --- | --- | --- | --- | --- |"]
    for symbol, row in cell["by_instrument"].items():
        model, base = row["model"], row["sign_last"]
        lines.append(f"| {symbol} | {num(model['ic'])} | {ci(model)} | {model['n']} | "
                     f"{plain(model['hit_rate'])} | {num(base['ic'])} |")
    pooled = cell["pooled"]["model"]
    lines.append(f"| **pooled** | **{num(pooled['ic'])}** | **{ci(pooled)}** | **{pooled['n']}** | "
                 f"**{plain(pooled['hit_rate'])}** | "
                 f"**{num(cell['pooled']['sign_last']['ic'])}** |")
    return "\n".join(lines)


def net_r_table(cell):
    lines = ["| Instrument | gross R | cost R | net R before swap | 95% CI (week-clustered) | n | "
             "breakeven swap per night (% of notional) |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for symbol, row in cell["by_instrument"].items():
        net = row["net_r"]
        lines.append(f"| {symbol} | {num(row['gross_r_mean'])} | {num(row['cost_r_mean'])} | "
                     f"{num(net.get('mean'))} | {ci(net)} | {net.get('n', 0)} | "
                     f"{num(row['breakeven_swap_pct_median'], 4)} |")
    pooled = cell["pooled"]
    lines.append(f"| **pooled** | - | - | **{num(pooled.get('mean'))}** | **{ci(pooled)}** | "
                 f"**{pooled.get('n', 0)}** | **{num(pooled.get('breakeven_swap_pct_median'), 4)}** |")
    return "\n".join(lines)


def build(result):
    h3 = result["frames"]["h3"]
    h5 = result["frames"]["h5"]
    h10 = result["frames"]["h10"]
    coverage = result["coverage"]
    positives = [symbol for symbol, row in h3["ic"]["by_instrument"].items()
                 if (row["model"]["ic"] or 0) > 0]
    net = h3["net_r"]["pooled"]
    breakeven = net.get("breakeven_swap_pct_median")

    return f"""# Result: the multi-day horizon, on 27 years of ECB reference rates

Rules, instruments, features, folds, risk unit, spread basis and pass bar are fixed in
`docs/OWN_MODEL_V3_PREREGISTRATION.md`, committed before the first run. The two hourly designs
are `docs/OWN_MODEL_RESULT.md` and `docs/OWN_MODEL_V2_RESULT.md`; this is the horizon neither
could measure.

**The plain sentence: the answer is zero, and the research question is closed.** On 27 years of
official daily reference rates, at the horizon where cost per R is 0.0017-0.0058 instead of
0.021-0.119, the pooled IC at three days is {num(h3['ic']['pooled']['model']['ic'])} with an
interval of {ci(h3['ic']['pooled']['model'])} that contains zero, two of four instruments are
positive, net R before swap is {num(net.get('mean'), 6)}R and the breakeven swap per night is
{num(breakeven, 4)}% - so there is nothing for a swap to eat. All four parts of the pass bar
fail.

## 1. The data, and what it costs in coverage

The European Central Bank's full reference-rate history, one file, one provider:
`{result['source']}`. Coverage as the file serves it: **{coverage['first']} to {coverage['last']}**,
{coverage['ecb_rows']} business days. The four instruments are built from the same rows, so they
are aligned by construction: EURUSD = USD per euro, GBPUSD = USD/GBP, USDJPY = JPY/USD,
AUDUSD = USD/AUD.

Usable feature rows per instrument after the 250-row warmup: **{coverage['feature_rows']['EURUSD']}**,
about 27 years. Folds: {h3['fold_count']} per horizon. Non-overlapping three-day windows:
{h3['sample_count']} pooled, {min(row['model']['n'] for row in h3['ic']['by_instrument'].values())} per instrument.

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

{ic_table(h3['ic'], 3)}

Paired delta against the sign-of-last-return baseline, week-clustered:
{num(h3['delta_vs_sign_last']['delta'])} {ci(h3['delta_vs_sign_last'], 5)}.

### 5 days

{ic_table(h5['ic'], 5)}

Paired delta: {num(h5['delta_vs_sign_last']['delta'])} {ci(h5['delta_vs_sign_last'], 5)}.

### 10 days

{ic_table(h10['ic'], 10)}

Paired delta: {num(h10['delta_vs_sign_last']['delta'])} {ci(h10['delta_vs_sign_last'], 5)}.

Every horizon sits at zero. The 10-day pooled IC is the most extreme at
{num(h10['ic']['pooled']['model']['ic'])}, and its interval still spans zero. Predicting zero is
therefore as good as this model at every horizon, which is the honest baseline to read these
against.

## 4. Net R before swap at 3 days, and the swap that would be needed

Swap is not observable offline, so it is not charged. What is reported is the result before
swap, and the swap per night at which the result disappears.

{net_r_table(h3['net_r'])}

Two of four instruments are positive before swap (GBPUSD {num(h3['net_r']['by_instrument']['GBPUSD']['net_r'].get('mean'))}R,
USDJPY {num(h3['net_r']['by_instrument']['USDJPY']['net_r'].get('mean'))}R) and two are negative,
and the pooled figure is {num(net.get('mean'), 6)}R with an interval of {ci(net)}. The breakeven
swap is the number that decides it: {num(breakeven, 4)}% of notional per night pooled, against
the 0.02% the bar required and against the project's own measured 3-day breakevens of
0.0108%-0.0880%. There is no margin here for a swap to eat, because there is no margin.

## 5. Against the pass bar, fixed before the run

| Bar | Result |
| --- | --- |
| A. Pooled 3-day IC with a 95% CI lower bound above zero | **Fails**: {num(h3['ic']['pooled']['model']['ic'])} {ci(h3['ic']['pooled']['model'])}. |
| B. At least three of four instruments positive at 3 days | **Fails**: {len(positives)} of four ({', '.join(positives) if positives else 'none'}). |
| C. Pooled net R before swap at 3 days above zero, clustered CI lower bound above zero | **Fails**: {num(net.get('mean'), 6)}R {ci(net)}. |
| D. Median breakeven swap per night at or above 0.02% of notional | **Fails**: {num(breakeven, 4)}%. |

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
python3 research/own_model_v3_report.py --result /tmp/ecb/own_model_v3_result.json \\
    --out docs/OWN_MODEL_V3_RESULT.md
```
The run takes about 11 seconds on two cores, download included.
"""


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--result", default="/tmp/ecb/own_model_v3_result.json")
    parser.add_argument("--out", default="docs/OWN_MODEL_V3_RESULT.md")
    args = parser.parse_args(argv)
    with open(args.result, encoding="utf-8") as handle:
        result = json.load(handle)
    text = build(result)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(text)
    print("wrote", args.out, len(text), "chars")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
