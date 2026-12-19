# Amendment 2: hourly candles come from Dukascopy's candle endpoint

Recorded before the measurement ran.

The price data is still Dukascopy's own bid feed. The per-day minute-candle endpoint
(`BID_candles_min_1.bi5`) rate-limits this address with 429s after a few dozen requests, which
would have taken hours and risked silent holes. Dukascopy's public candle endpoint returns
30,000 hourly candles per request, paged backwards, which is the same bid data at exactly the
resolution this experiment trades (1h). Each symbol is one or two requests, and the full
2021-2025 range is on disk: 31,150-31,160 hourly bars per pair, first bar 2021-01-03 22:00 UTC,
last bar 2025-12-30 23:00 UTC.

Nothing else changes: same universe, same rules, same costs, same events, same statistic.
