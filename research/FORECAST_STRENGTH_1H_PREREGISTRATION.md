# Pre-registration: forecast-strength selection, 1h

Written and committed before any forecast-strength result existed. Nothing below was chosen
after seeing a confirmation number.

## The question

Does selecting trades on forecast magnitude relative to ATR - the one lever the record's own
arithmetic leaves open - clear the cost of trading? Net R = gross R - cost R, so the question is
whether the gross R of a forecast-strength-selected bucket exceeds its cost.

## Frozen specification

- **Engine**: `chronos_3_mini` (`amazon/chronos-3-mini`, Apache-2.0), the one engine left after
  the cleanup at c816916. Loaded through `backend/chronos3_research.py`, 512-bar context,
  `prediction_length=3`, median quantile. No other engine, no ensemble, no variant.
- **Timeframe**: 1h only. 30m and 4h were removed from the codebase; 1m/5m/15m are excluded
  because the record's own finding is that their cost per R is 2-11x the 1h figure.
- **Signal**: forecast strength = `|forecast_median(step 3) - entry_close| / ATR14`, where ATR14
  is the mean of the last 14 true ranges at the origin bar - the same stop basis the app uses
  (`auto_live.compute_levels`, 1.5 x ATR). Strength is scale-free by construction, so one pooled
  threshold is meaningful across instruments.
- **Universe, fixed now (5)**: EURUSD, GBPUSD, USDJPY, AUDUSD, XAUUSD.
  Rule: the four most liquid FX majors in the app's universe, plus gold. Gold is included because
  it is the lowest cost-per-R slot the account can trade, which is the mechanism under test - not
  because of any prior result. GBPUSD is included despite being the weakest instrument in the
  record, because excluding it would be selection on results.
- **Data**: Yahoo Finance hourly bars, `range=730d`, the same source and the same proxy the
  pre-registered 1h momentum test used (`docs/MOMENTUM_1H_PREREGISTRATION.md`), where one-bar
  change correlation against the broker was 0.9849 GBPUSD / 0.9889 EURUSD / 0.9892 gold. Gold is
  `GC=F`, a futures proxy. Series begin 2024-03-04 (gold 2024-07-29).
- **Development period**: 2024-03-04 to 2025-03-04 (12 months). Used only to compute one number:
  the 80th percentile of forecast strength, pooled across the five instruments. Computed once,
  written to the result file, never recomputed.
- **Threshold**: that frozen 80th percentile. A trade is taken only if strength strictly exceeds
  it - the top 20% of the development distribution.
- **Confirmation period**: 2025-03-04 to the end of the series (2026-12-18, ~21.5 months).
  Every origin in this window whose strength exceeds the frozen threshold is one trade. No
  re-thresholding, no per-instrument thresholds, no added instruments or frames.
- **Trade**: direction = sign(forecast_median - entry_close); entry at the origin close; exit at
  the close of origin+3 bars (the engine's own 3-bar horizon); stop distance = 1.5 x ATR14;
  R = direction x (exit - entry) / stop. Origins step by 3 bars so trades do not overlap.
- **Costs**: charged per trade in R as all-in price cost / stop distance. All-in means spread +
  commission + swap for the holding period + slippage. Because no reachable source carries a
  realised historical bid/ask series for these five slots, the cost basis is built from the
  record's measured broker spread per R and stated add-ons, and every component is reported
  separately. The gross and zero-cost results are reported beside it so the reader can see how
  much of the verdict the cost basis carries. See `research/forecast_strength_1h_result.md`.
- **Inference**: standard error clustered two ways, by instrument and by week (entry timestamp
  bucket). 95% CI on the pooled mean net R.
- **Pass bar, all three required**: (1) net >= +0.020R; (2) 95% CI lower bound > 0; (3) at least
  two of the five instruments positive on net R.
- **Sample floor**: at least 1,500 confirmation trades, else the run is underpowered and reports
  that instead of a verdict.

## Prohibited, fixed now

No parameter search. No alternative threshold after seeing results. No added instrument or frame.
No second signal variant. No re-running the threshold. If the confirmation count falls below
1,500, the result is reported as underpowered rather than extended.
