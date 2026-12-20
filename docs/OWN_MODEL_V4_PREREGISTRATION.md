# Pre-registration: Mizan on Dukascopy-derived bars, with a measured spread

Status: written 2026-12-20, committed before any v4 download was parsed into a model run and
before any v4 IC or net R existed. The design is Mizan's, frozen in
`docs/OWN_MODEL_V2_PREREGISTRATION.md`. **The only thing that changes here is the data**, and
the cost it lets us measure instead of assume.

## Why this exists

Every dataset this project has used carries no bid or ask, so every net R it has reported rests
on an assumed spread. EV Trading Labs publishes OHLCV candles aggregated from Dukascopy ticks
with **bid and ask**, 2003 onwards for the majors and gold, free for historical years.

## Data (fixed)

- **Source**: `https://evtradelabs.com/api/simulator/data/{SYMBOL}/{TIMEFRAME}/{YEAR}.json.gz`,
  the files the site's own catalogue links. Free historical years only. **No account is created**,
  so the current year (2026, which returns 401) and M1 are out.
- **Probed coverage**: EURUSD and XAUUSD return files from 2003, AUDUSD from 2015 (its catalogue
  entry says 2015-2026 and that is what the endpoint serves), 2026 returns 401. Per-instrument
  first and last bar are reported from the files themselves in the result, not from the
  catalogue's blanket claim.
- **Instruments (5)**: EURUSD, GBPUSD, USDJPY, AUDUSD, XAUUSD.
- **Frames**: the served H1 files for the hourly frame, and the served D1 files for the daily
  frame, with D1 cross-checked against an aggregation of H1 by UTC date. If a D1 file disagrees
  with its own H1 aggregation, that is reported and the H1 aggregation is used.
- **Row format**: `ts`, bid `o/h/l/c`, ask `ao/ah/al/ac`, `v`. Every bar therefore carries a
  spread: `ask_close - bid_close`, in price and in basis points of the mid.
- **Conventions**: timestamps are epoch seconds, UTC. Gaps and holidays are absent rows, not
  filled. Duplicate timestamps are dropped, keeping the first. No second provider, no stitching.

## Features, model, validation: unchanged from Mizan

The 36 inputs of `docs/OWN_MODEL_V2_PREREGISTRATION.md`, computed from bid closes; the same
ridge on the within-fold, within-instrument rank target; `alpha = 10.0`; one model per
instrument; strictly walk-forward with a purge of `horizon` bars at each seam. Fold sizes, which
the longer history makes worth stating: hourly train 8,000 bars / predict 1,000, daily train
1,000 / predict 250.

**The candle-shape inputs are now computable from a real high and low, and they are not being
tested here.** The frozen list already contains them (`range_atr`, `body_atr`, `close_location`,
`atr_percentile_250`, `upper_wick_frac`, `lower_wick_frac`, `body_frac`, `pressure_5`), so they
run as part of the same design; what is *not* happening is adding anything new because the data
now carries a high and a low. Any such addition is a separate pre-registration.

**Risk unit**: 1.5 x ATR14 on the frame in use, the app's own stop basis. Unlike the ECB test,
this source has a high and a low, so this is the real ATR again.

## Horizons (fixed)

1 hour, 1 day, 3 days, 10 days. IC per instrument and pooled, non-overlapping (stride = horizon),
with n and a Fisher-z 95% interval; paired delta against the sign-of-last-return baseline with a
week-clustered bootstrap; the zero-prediction baseline reported as zero information.

## Cost: measured, and the assumption beside it

- **Measured cost**: the spread at the entry bar, `ask_close - bid_close` at that timestamp,
  divided by the risk unit through `backend/all_in_cost.cost_per_r`. Commission, swap and
  slippage remain unobserved and are named; the basis is recorded per trade.
- **Assumed cost**: the project's existing per-instrument spreads (EURUSD 0.00485%, GBPUSD
  0.00483%, USDJPY 0.00803%, AUDUSD 0.01468%, gold 0.00648%), through the same arithmetic.
- Both are reported side by side, per instrument and pooled, so the direction and size of the
  error in everything this project has reported so far is visible rather than implied.

## The spread by hour of day (fixed now)

For each instrument, the median, 10th and 90th percentile spread in basis points by UTC hour,
and the hour with the lowest median. If a tradeable hour exists, it is a finding and is reported
as one. No trading rule is fitted to it: the table is a description, and a rule built on it
would be a separate pre-registration.

## Pass bar, fixed now

The traded horizon is **3 days**, the one the cost study identifies as the practical one. All
three required:

- **A.** Pooled 3-day IC with a 95% CI lower bound above zero.
- **B.** At least three of the five instruments positive at 3 days.
- **C.** Pooled net R after the **measured** spread at 3 days above zero with a week-clustered
  CI lower bound above zero.

A pass at another horizon while 3 days fails is reported as a finding and not as a pass. If all
three fail, the document says the research question is closed on real data too.

## Prohibited, fixed now

No alpha search. No feature added, removed or re-encoded after a score - including the
candle-shape inputs, which stay in exactly as frozen. No threshold moved after a score. No
instrument added or dropped after a score. No account creation. No second cost basis chosen after
seeing a result. If a step cannot be done honestly it is left out and named.
