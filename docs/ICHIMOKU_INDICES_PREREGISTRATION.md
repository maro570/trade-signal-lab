# Pre-registration: Ichimoku on indices, daily and 1h

Written before any number is computed. Rule, universe, costs and pass bar are fixed here; the
study is `research/ichimoku_indices.py` and the numbers are in
`docs/ICHIMOKU_INDICES_RESULT.md`.

The fifth and last item of the course review, and the weakest on the published evidence: Deng
(2021) found Ichimoku profitable in one subperiod and failing the next on FX, with parameter
sweeps that worked on some stock indices and none on FX; a DAX study found 22 trades in five
years at 54.55% wins. It is tested once, on the asset class the evidence points at, and closed.

## The rule

Standard Ichimoku, no parameters changed:

* Tenkan 9 = (highest high + lowest low of 9) / 2; Kijun 26 likewise; Senkou A = (Tenkan +
  Kijun)/2 projected 26 ahead; Senkou B = midpoint of the 52-bar range projected 26 ahead.
  The cloud at bar t is therefore Senkou A and B computed 26 bars earlier.
* Chikou: the close compared with the close 26 bars ago.

**Long** when the close is above both cloud lines, Tenkan > Kijun, and the close is above the
close 26 bars ago. **Short** when the mirror holds. **Exit** to flat when Tenkan crosses Kijun
against the position, or when the close enters the cloud.

Evaluated on the last bar of each week (the same weekly grid as the slow-trend test), held
until the exit condition, then re-entered on the next qualifying signal.

## The universe, the data and the costs

* Indices, daily, 15 years from Yahoo: `^GSPC`, `^NDX`, `^GDAXI`, `^N225`, `^FTSE`, `^HSI`,
  `^STOXX50E`. Plus XAUUSD, because the review asks for gold in the same family.
* **Indices are not tradable on this account**: the Exness Trading API does not serve them.
  A pass therefore cannot be used; it would only tell us the rule has something in it, and a
  fail closes it. That is stated here rather than discovered afterwards.
* Costs: the FX spread proxy for indices (no index spread has ever been measured on this
  account) charged on turnover, plus a 2x-spread stress column. Both are declared, and the
  stress column is the one that decides whether cost is what killed it.
* Sizing: the same volatility-scaled, gross-1.0 book as the slow-trend test, so the two are
  comparable.

## The pass bar

On the pooled out-of-sample half (2016 onward), net of cost:

1. Annualised Sharpe >= 0.50.
2. t >= 2.0.
3. Positive in both halves.
4. Deflated Sharpe >= 0 with 985 trials.

Anything else is a fail and is reported as one. A pass would not be built on, because the
instrument cannot be traded here; it would be recorded as the one method with something in it.
