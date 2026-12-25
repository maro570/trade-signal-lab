# Pre-registration: the multi-day horizon, on official reference rates

Status: written 2026-12-20, committed before any v3 run and before any v3 IC or net R existed.
`docs/OWN_MODEL_RESULT.md` and `docs/OWN_MODEL_V2_RESULT.md` are the two hourly designs; this
is the horizon they could not measure.

## The question

Cost per R at one hour is 0.021-0.119 and at three days 0.0017-0.0058. The hourly IC of 0.026
loses to the hourly cost and would clear the three-day cost several times over. Two years of
hourly bars give about 170 non-overlapping three-day windows per instrument, which is not
enough to test it. So the test moves to a long daily history from a primary source.

## Data (fixed)

- **Source**: the European Central Bank's euro foreign exchange reference rates, full history
  (`https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip`), one file, one provider.
  Coverage as the file serves it: 1999-01-04 to 2026-12-18, 7,161 business days.
- **Series used**: USD, GBP, JPY and AUD per euro from that file, and the three crosses derived
  arithmetically from them on the same row: `GBPUSD = USD/GBP`, `USDJPY = JPY/USD`,
  `AUDUSD = USD/AUD`. `EURUSD = USD`. No second provider, no pre-1999 splice to the D-mark, no
  interpolation of missing days.
- **Instruments (4)**: EURUSD, GBPUSD, USDJPY, AUDUSD.
- **Gold is dropped, and why**: no official gold fix was reachable from this environment. The
  LBMA JSON endpoint returns 403, the Bundesbank series id for the LBMA fix in USD returns
  "series not valid or not present", DBnomics' LBMA series returns 404, and FRED's CSV endpoint
  times out. Rather than substitute a secondary source, the instrument is out and the bar below
  is written for four instruments.
- **Conventions, stated rather than assumed**: one reference rate per business day, fixed around
  14:15 CET; it is a mid rate with no high, low or volume, and no revisions. Days are the
  TARGET business-day calendar, so holidays are absent rows, not gaps to fill. All four series
  come from the same rows, so they are aligned by construction. **The main caveat**: a reference
  fix is a point-in-time mid, not a print anyone could have traded at, and the cost below is
  charged as if it were. That makes the cost side the strict part of this test, which is the
  direction one wants it to err.

## Frozen feature list (20 inputs, closes only)

Computed at the decision row `t` from rows up to and including `t`. `sigma_20` is the sample
standard deviation of the 1-day log return over the last 20 rows. A `z_smaN` is
`(close - SMA(N)) / (close * sigma_20 * sqrt(N))`, the distance from a moving average in units
of the move the pair typically makes over that window.

| Group | Inputs |
| --- | --- |
| multi-horizon returns (5) | `ret_1`, `ret_5`, `ret_20`, `ret_60`, `ret_250` |
| realised volatility (3) | `vol_20`, `vol_60`, `vol_250` |
| distance from long means (2) | `z_sma50`, `z_sma200` |
| regime marker (1) | `trend_sign` = sign(SMA50 - SMA200) |
| cross-instrument (1) | `xs_corr_60`, correlation of own `ret_1` with the equal-weight mean of the other three over 60 rows |
| cross-instrument (8) | each other instrument's `ret_5` and `ret_20` at the same row |

**Gone from Mizan, because a closes-only source does not carry them**: `atr14_pct`, `range_atr`,
`body_atr`, `close_location`, `atr_percentile_250` (all need a high and a low), the four candle
shape inputs (`upper_wick_frac`, `lower_wick_frac`, `body_frac`, `pressure_5`, same reason),
`tod_sin`/`tod_cos` (no intraday structure), `dow_sin`/`dow_cos` (cut on purpose: one fix a day
has no session to model, and it would be two parameters for nothing), and `xs_ret_5`, which is
now exactly the mean of the eight explicit cross-instrument inputs.

## The risk unit, and why it is not ATR

The app sizes a position at 1.5 x ATR14, and this source has no high or low, so ATR cannot be
computed. The risk unit used here is `1.5 x close x sigma_20 x sqrt(h)`: the same 1.5 multiple,
with the horizon-scaled realised volatility standing in for the average true range. It is a
random-walk equivalent, it is stated rather than hidden, and it makes the R in this document a
different R from the hourly documents' R. The two are not compared to each other.

## Model (fixed)

Ridge regression on standardised inputs, fitted to the **rank** target the second design used -
the within-fold, within-instrument rank of the horizon return, mapped to (-1, 1) - one model
per instrument, `alpha = 10.0`, refit every fold. No quantile head: the second design's did not
fit, and re-running it here without repairing it would add nothing.

## Validation (fixed)

Strictly walk-forward on the row index, contiguous, purge of `h` rows at each seam, no
shuffling: train 1,000 rows, predict the next 250, roll by 250. Reference calendar: EURUSD's
rows.

## Measurements (fixed)

1. **IC** at 3, 5 and 10 rows, per instrument and pooled, on non-overlapping samples
   (stride = horizon), with n and a Fisher-z 95% interval, using `research/forecast_ic.py`.
2. **Paired delta** against the sign-of-last-return baseline on identical rows, week-clustered
   bootstrap, 1,000 draws. The zero-prediction baseline is reported as zero information by
   construction.
3. **Net R before swap at 3 days**: entry at the close of `t`, exit at the close of `t+3`,
   direction = sign(prediction), `R = direction x (exit - entry) / risk_unit`,
   `cost_R` from `backend/all_in_cost.cost_per_r` with the project's measured broker spreads
   (EURUSD 0.00485%, GBPUSD 0.00483%, USDJPY 0.00803%, AUDUSD 0.01468%) and the basis recorded.
   Week-clustered 95% interval. Swap is not observable, so it is not charged: the number is
   **before swap**, and it is labelled so everywhere.
4. **Breakeven swap per night**: `net_R x risk_pct / nights`, with `nights` the calendar days
   between the entry and exit rows. Reported per instrument and as the pooled median. This is
   the number that decides whether a positive net R is real.

## Pass bar, fixed now

All four required for "worth continuing":

- **A.** Pooled 3-day IC with a 95% CI lower bound above zero.
- **B.** At least three of the four instruments positive at 3 days.
- **C.** Pooled net R before swap at 3 days above zero with a week-clustered CI lower bound
  above zero.
- **D.** The median breakeven swap per night at or above 0.02% of notional. That threshold is
  the low end of the project's own measured band - the cost study's 1-day breakevens run
  0.0156%-0.1522% and its 3-day breakevens 0.0108%-0.0880% - so a result that cannot survive a
  0.02%/night swap is one the project's own record says would be wiped out.

If it fails, the research question is closed and the document says so.

## Prohibited, fixed now

No alpha search. No feature added, removed or re-encoded after a score. No threshold moved after
a score. No instrument added back after a score. No second target, no quantile head, no
alternative risk unit. If a step cannot be done honestly it is left out and named.
