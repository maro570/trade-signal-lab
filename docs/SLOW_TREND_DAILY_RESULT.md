# Result: the pre-registered slow daily-trend test

**Failed.** Both definitions, on the full 34-instrument universe, out of sample from 2016:
time-series momentum at an annualised net Sharpe of **-0.02** (t = -0.07) and the Donchian
55/20 breakout at **-0.38** (t = -1.26). All four pass bars fail for the primary definition,
and the deflated Sharpe is 0.0 for both. In sample, on 2006-2015, the same rules give 0.17 and
0.19 - weak there too, so this is not a case of a rule that worked and then decayed; on our
universe and our data it never worked.

Rules, universe, sizing, cost model, split and pass bars are fixed in
`docs/SLOW_TREND_DAILY_PREREGISTRATION.md`, committed before this file ran. The study is
`research/slow_trend_daily.py`; data is Yahoo daily, 20 years, 34 instruments, all of which
were available (`excluded: {}`).

## 1. The numbers

Out of sample, 2016-01-01 to the last bar, 573 weeks, gross exposure 1.0, net of the measured
spread on turnover:

| | TSM (primary) | TSM at 2x spreads | Donchian (secondary) | Donchian at 2x |
| --- | --- | --- | --- | --- |
| Annualised return, net | -0.07% | -0.20% | -1.51% | -1.70% |
| Annualised volatility | 3.25% | 3.25% | 3.97% | 3.97% |
| **Sharpe, net** | **-0.022** | -0.062 | **-0.380** | -0.427 |
| t-statistic | -0.07 | -0.21 | -1.26 | -1.42 |
| Max drawdown | 9.28% | 9.76% | 21.42% | 22.63% |
| Total return, net | -1.36% | -2.77% | -16.08% | -17.76% |
| Total cost paid | 1.44% | 2.88% | 2.02% | 4.04% |
| Deflated Sharpe probability | 0.0 | - | 0.0 | - |

In sample, 2006-2015: TSM 0.171, Donchian 0.188. Out-of-sample halves: TSM -0.153 then +0.149;
Donchian -0.280 then -0.517. The three single lookbacks, out of sample: 63 days -0.214,
126 days -0.040, 252 days +0.029.

Cost is not the reason it fails. At gross 1.0 and weekly rebalancing the book paid 1.44% of
capital in spreads over eleven years, and doubling every spread moves the Sharpe from -0.02 to
-0.06 while the Donchian book's total cost goes from 2.02% to 4.04%. This is the one result in the project where cost is almost irrelevant: the signal
itself is flat. The earlier 1h momentum failure was a cost failure; this is not.

## 2. The four pass bars

1. **Net Sharpe ≥ 0.50.** -0.022. Failed.
2. **t ≥ 2.0.** -0.07. Failed.
3. **Positive in both halves.** Failed: negative in the first half, positive in the second.
4. **Deflated Sharpe ≥ 0.** 0.0 with 985 trials; the observed weekly Sharpe (0.02) is far below
   the 3.25 a thousand null trials are expected to produce. Failed.

The secondary definition fails every bar as well, with a larger drawdown.

## 3. Why the book is flat, and not because of diversification

Run on each instrument alone, out of sample: **14 of 34** have a positive Sharpe, median
**-0.086**. The best are BTCUSD 1.158, CHFJPY 0.531, ETHUSD 0.342, USOIL 0.263, EURJPY 0.238
and XAUUSD 0.224; the worst are NZDCAD -0.491, USDCAD -0.486, NZDUSD -0.475, AUDCAD -0.439,
CADJPY -0.352 and AUDNZD -0.308. So the book is not flat because good single-instrument
results cancel out; the majority of instruments have no trend edge at this horizon over this
decade, and the two that do - crypto, and to a lesser degree gold - are exactly the assets
whose trend came from a single regime.

That is worth stating plainly against the published record. The literature's positive
multi-asset trend results are built on futures books of fifty-odd contracts, decades that
include the 1970s-80s commodity trends and the 2008 crisis, and rolling futures returns. Our
universe is 28 FX pairs (where central-bank-managed ranges have suppressed trend), two metals,
two energy contracts and two crypto pairs, over a decade that had one dollar cycle. The idea
is not disproved; it is unmeasurable on what this account can trade, which for our purposes is
the same answer.

## 4. Limits

* **Yahoo, not the broker.** Daily closes are a free source; metals and energy are front-month
  futures, so their levels and roll differ from the broker's spot. Returns are what a trend
  rule reads, and a roll shows up as a small artefact rather than a bias, but it is there.
* **Unmeasured spreads are proxies.** Four instruments have a measured spread (from the 1h cost
  store); the rest carry the median measured spread of their class. At this horizon the cost is
  a rounding error against the signal, so the proxy cannot be what decided the result - the 2x
  column is the check on that.
* **No commission and no slippage.** Both would make the result worse, not better, and the
  result is already a fail.
* **One construction.** Volatility-scaled, gross 1.0, weekly, one week of lag. The
  pre-registration fixed it before the run; a different construction would be a new test, and
  searching constructions for one that works is the mistake this project exists to avoid.

## 5. What this leaves

The course review named three originals worth one test each: this was the one with real
published support, and it fails on what the account can trade. Sweep continuation and Ichimoku
on indices remain, and both are weaker on the published evidence than this was.

The honest position for the project after this result: there is no measured entry edge in
anything the free material offers, on the instruments this account can trade. What is left,
and what the two changes merged in #266 actually deliver, is an execution and risk tool - a
book that pays less to cost, sizes consistently, and does not blow up. That is a real product;
it is not a profitable strategy, and saying so is the point of running the test this way.
