# Pre-registration: slow trend at the daily horizon

Written before any daily number is computed. The rules, the universe, the sizing, the cost
model and the pass bars are fixed here; the script that measures them is
`research/slow_trend_daily.py` and its numbers are in `docs/SLOW_TREND_DAILY_RESULT.md`. No
parameter below is searched, and no cell is chosen after a result comes back.

This is the third item of the course review (20 December 2026), and the only one in it with
real published support: multi-asset time-series momentum at daily and weekly horizons is the
one family whose out-of-sample record survives in the academic literature (AQR's *Trends
Everywhere*: 12-month TSM gross Sharpe 1.17 on traditional assets, 1.34 on alternatives, 1.60
combined; JPM: the 12-month signal holds up at 10bp costs while the 1-month signal does not).
Our own 1h momentum test is the fast version of the same idea and it failed by -0.0513R over
29,016 trades. The hypothesis here is that the horizon, not the idea, was the problem.

## 1. The universe

Fixed, literal, and stated before any series is fetched. 34 instruments in four classes, which
is the shape the published work uses (a diversified multi-asset trend book) and the shape the
account can actually trade: FX, metals, energy and crypto. Indices and single stocks are
excluded because the Exness Trading API does not serve them.

* **FX, 28 pairs.** Majors: EURUSD, GBPUSD, USDJPY, AUDUSD, USDCAD, USDCHF, NZDUSD. Crosses:
  EURJPY, GBPJPY, EURCHF, EURCAD, EURGBP, EURAUD, EURNZD, GBPAUD, GBPCAD, GBPCHF, GBPNZD,
  AUDJPY, CADJPY, CHFJPY, NZDJPY, AUDCAD, AUDCHF, AUDNZD, CADCHF, NZDCAD, NZDCHF.
* **Metals, 2.** XAUUSD (Yahoo `GC=F`), XAGUSD (`SI=F`).
* **Energy, 2.** USOIL (`CL=F`), UKOIL (`BZ=F`).
* **Crypto, 2.** BTCUSD (`BTC-USD`), ETHUSD (`ETH-USD`).

Yahoo's symbols are the free daily source. Metals and energy are front-month futures, not the
broker's spot: the level differs and the roll shows up as a small return artefact, which is
named as a limitation rather than corrected. An instrument whose series Yahoo does not serve,
or serves with fewer than 300 daily bars, is excluded and named in the result.

## 2. The two entry definitions

**A. Time-series momentum (primary).** For lookbacks of 63, 126 and 252 trading days:

    r_L(t) = close(t) / close(t - L) - 1
    signal(t) = +1 when mean(r_63, r_126, r_252) > 0, -1 when it is < 0

Long when the average of the three lookbacks is positive, short when it is negative. The three
lookbacks are 3, 6 and 12 months, the standard set in the published work; they are averaged
rather than tested separately because averaging is what the published rule does and choosing
one after the fact would be a search.

**B. Donchian breakout (secondary).** The Turtle definition: enter long when the close is above
the highest close of the previous 55 days, enter short when it is below the lowest close of the
previous 55 days, and exit to flat on the opposite 20-day extreme. The position carries
between signals; it is evaluated on the same weekly grid as A.

Both are reported. A is the primary: the pass or fail is decided on A, and B is reported beside
it as the second pre-declared definition, with the multiple-testing note that two definitions
and three lookbacks are four cells, not one.

## 3. Sizing

Every position is scaled to the same volatility, so a quiet pair and a volatile one contribute
the same risk:

    vol_i = stdev(last 60 daily log returns) x sqrt(252)          (annualised)
    raw_i = direction_i x (median(vol) / vol_i)
    w_i   = raw_i / sum(|raw|)                                    (gross exposure 1.0)
    w_i   = min(|w_i|, 4/N) x sign(w_i)                           (per-position cap)

Gross exposure is 1.0: the book is fully invested and never levered, so the result is
comparable to a fund and no reading depends on a leverage choice. The per-position cap at four
times the equal weight stops one unusually quiet instrument from taking most of the book. A
position whose volatility cannot be measured (fewer than 60 returns) is dropped for that week
and named in the count.

## 4. Rebalance and costs

Weekly, on the last daily bar of each ISO week: signals and volatilities are read at that
close, weights are held for the following week, and the P&L is the sum of `w_i x r_i,d` over
the days of that week with the weight lagged one bar. Nothing is read before it exists.

Cost is charged on turnover at each rebalance:

    cost = sum(|w_i(t) - w_i(t-1)|) x spread_pct_i / 100

so a flip from +1 to -1 unit of weight pays two spreads (close and open) and a hold pays none.
`spread_pct_i` is the app's measured 1h spread for that instrument, derived from the cost per R
the app already measured (`docs/MOMENTUM_1H_RESULT.md`) divided back through the same 1.5 x ATR.
For an instrument with no measurement the cost is the median measured spread of its own class
(FX: the 16 measured pairs; metals: the two measured metals; energy and crypto: the FX median,
since neither has ever been measured). That is a declared proxy, not a measurement, and the
result is also reported at **2x** every spread as a stress reading.

Commission is not modelled: the account's commission on these instruments is unmeasured, and
the demo account has been quoted zero. Slippage is not modelled either. Both omissions make the
result optimistic, and the 2x stress is the only correction for that.

## 5. The split

* **In-sample, descriptive only:** 2006-01-01 to 2015-12-31.
* **Out-of-sample:** 2016-01-01 onwards, to the last bar Yahoo serves.

The split date is the start of a decade, not a chosen date: nothing in this test was fitted on
any window, so the split exists to answer "does it still work in the recent regime" rather than
to separate fitting from testing. Both halves are reported.

## 6. The pass bar

Definition A passes only if all four hold on the out-of-sample half:

1. **Annualised Sharpe, net of cost, of at least 0.50.** Half the published gross figure for a
   single asset class, which is a bar a real net-of-cost book should be able to clear if the
   effect is there.
2. **t-statistic of the mean daily net return of at least 2.0.** With about 2,500 out-of-sample
   days, a Sharpe of 0.5 gives t ≈ 1.6; the bar is deliberately above what the Sharpe bar alone
   would produce, so a pass cannot come from the Sharpe alone.
3. **Positive net return in both halves of the out-of-sample period**, split at its midpoint.
   A book that made everything in one regime has not passed.
4. **Deflated Sharpe at least 0** against the project's own trial count, using
   `backend/deflated_sharpe.py`. The trial count is the project's measured history: the 981
   configurations of the earlier sweep plus the four originals named in the course review, so
   N = 985. A cell that only looks good against "one test" is not a result.

Definition B is reported with the same four statistics and no pass/fail, because two
definitions and three lookbacks are already four cells.

## 7. What a pass would and would not mean

A pass would mean the project has one measured, cost-surviving rule at the daily horizon, and
the next step would be a paper-traded portfolio module - not an entry in the per-slot approval
queue, which is built for a different shape of trade. A fail would mean the last idea in the
course review with published support behind it does not survive on our data, and the honest
conclusion would be that the project's remaining value is execution and risk control.
