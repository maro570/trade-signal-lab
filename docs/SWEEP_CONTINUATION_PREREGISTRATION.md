# Pre-registration: sweep continuation (ICT), one test, time-boxed

Written before any number is computed. The rule, the data, the sample bar and the pass bar are
fixed here; the study is `research/sweep_continuation.py` and the numbers are in
`docs/SWEEP_CONTINUATION_RESULT.md`.

This is the fourth item of the course review: the one SMC/ICT claim that has any cross-study
support (a sweep of liquidity predicting continuation rather than reversal, 65 of 66 folds in
one SSRN paper), against the wider record that SMC rules fail 154 of 154 tests in one
independent study and fail the deflated Sharpe in the one faded-CHoCH test that looked good.
It is run once and closed either way.

## The rule

On 15-minute bars, per instrument:

* **Swing.** A bar is a swing high when its high is the highest of the five bars on each side
  of it, confirmed five bars later. Swing low is the mirror. Swings are taken from the bars
  that precede the signal bar only.
* **Sweep.** A bar whose high trades above the most recent confirmed swing high **and** closes
  back below it is a sweep of that high. Mirror for a low.
* **Entry.** At the close of the sweep bar, against the direction of the sweep: a sweep of a
  high is a short, a sweep of a low is a long.
* **Stop.** Beyond the wick the sweep made - the sweep bar's high for a short, its low for a
  long. `R` is the move to that stop.
* **Exit.** At the first of: the stop, or the close 96 bars later (one trading day on 15m).
  No target: a target would be a second free parameter.

One entry per instrument at a time; a second sweep while a trade is open is ignored.

## The data and the time box

Yahoo 15-minute bars, 60 days - the most the free source serves at that resolution - across the
16 instruments with a measured 1h cost plus gold. The window is the limit of free data, not a
choice: the broker serves about 325 candles per frame, which is not a sample.

Cost: the app's measured spread for the instrument, as a percent of price, charged once per
trade against the trade's own stop distance: `cost_R = spread_pct / stop_pct`. Where the spread
is a class proxy it is named in the result.

**The test is time-boxed to this one pass.** No second window, no parameter change, no
re-run on another frame.

## The pass bar

* **n >= 200 trades**, else the test is **closed as underpowered** - the honest outcome when
  the free data cannot support the question, and not a pass by default.
* Mean net R > 0 with **t >= 2.0** (clustered by entry day, because instruments sweeping the
  same hour are not independent).
* **Positive in both halves** of the sample, split at its midpoint.
* **Deflated Sharpe >= 0** against 985 trials.

A pass would earn a second, larger sample before anything is built on it. A fail or an
underpowered result closes ICT for this project, and the result doc will say which.
