# Feed recording: the broker's own bars and spreads, written down

## Why

Every cost figure this project has used is an estimate. `trade_cost.MAX_COST_PER_R` decides
whether a candidate is tradeable, and the number it is compared against came from published
spreads applied to a stop derived from candles. The spread the account actually pays has
never been recorded, so "cost per R" has always been a model rather than a measurement.

The broker's own feed carries that number. A tick has bid and ask; a bar has its own
timestamp; both are free with the account. Recording them for months turns the estimate into
a distribution: the spread at the London open, at the rollover, on the 5m frame against the
1h frame, on this instrument against that one.

## What is recorded

One row per bar per account profile, in `cost_probe`'s store
(`$TSL_DATA_DIR/feed_cost.sqlite3`, `feed_cost_samples`):

| field | meaning |
| --- | --- |
| `instrument`, `timeframe` | the slot |
| `bar_ts` | the bar's own open time, epoch seconds, UTC |
| `bar_open`, `bar_high`, `bar_low`, `bar_close`, `bar_volume` | the bar |
| `bid`, `ask` | the last usable quote of the sample |
| `spread_pct` | the median spread of the sample, as a percentage of bid |
| `samples` | how many ticks the median came from |
| `stop_pct` | the stop the strategy would place, 1.5 x ATR over entry |
| `cost_per_r` | `spread_pct / stop_pct`, the number the ceiling is compared against |
| `sampled_at`, `utc_hour` | when the observation was taken, and its session hour |
| `account_mode` | `demo` or `real` |
| `source` | `live` for the recorder, `backfill` for history |

The spread is a median of three ticks a second apart, not one quote, so an illiquid moment
cannot become the verdict. A quote that cannot be read is stored as `NULL`, never as zero:
an unmeasured bar is not a cheap one, and `feed_profile` ignores rows whose `cost_per_r` is
missing rather than letting them vote.

## Which store, and why not a new one

The repository already had two candidates. `forecast_monitor.sqlite3` holds forecast outcomes
and model accuracy: it is a journal of what a model predicted and what happened, and it has no
place for a quote. `cost_probe`'s store holds exactly this question's answer - a spread, the
stop it is measured against, and the derived cost per R, per instrument and frame - and it was
empty for a reason worth fixing rather than working around: it was written only from the scan
loop, once per slot per hour, and only while the book was armed. So the store was extended in
place (additive columns, one migration that carries the old rows over unchanged) and the
recorder fills it. There is one store for cost, and the cost-per-R rule reads the same rows it
always read.

## Idempotency

The identity of a row is `(instrument, timeframe, bar_ts, account_mode)`, enforced by a
partial unique index. A poll that sees a bar again writes nothing; a restart that re-reads the
window writes nothing either; a gap left by a stopped container is filled by the next backfill
of that slot. Nothing depends on an in-memory cursor, so there is no sequence to lose.

## Backfill

`feed_recorder.backfill_slot` walks backwards through the history the account still holds -
the broker answers forward from the start it is given, so each page asks for the window that
ends just before the oldest bar already held - and stops at the first short or empty answer.
It reports the depth it reached (`oldest_bar_ts`, `bars_written`, `pages`,
`reached_broker_limit`), not the depth it asked for. Backfilled bars carry no quote: they are
history for context, and `source = 'backfill'` keeps them distinguishable from measurements.

## Cadence and load

The recorder runs on its own loop (`FEED_RECORDER_POLL_SECONDS`, default 60) and does not
depend on the book being armed. Each pass is bounded by `FEED_RECORDER_REQUESTS_PER_PASS`
(default 6 slots, stalest first, shut instruments skipped) because the broker throttles candle
requests with HTTP 429 and a pass that is refused records nothing. A throttle ends the pass and
the next one resumes where this one stopped.

Frames recorded: `FEED_RECORDER_TIMEFRAMES`, default `5m,15m,1h` - the frames the sweep
trades. `1m` is available but off by default: its stop sits inside the spread, so it is the
slot the cost rule already rejects.

## Growth and retention

Measured on this schema: **about 216 bytes per row**, indexes included (5,000 rows written
across 40 instruments and three frames, WAL checkpointed, 1,081,344 bytes).

Per instrument per day at the default frames: 288 (5m) + 96 (15m) + 24 (1h) = **408 rows**,
about **88 KB per instrument per day**.

That scales linearly with the universe:

| instruments | rows/day | MB/day | MB/month | GB/year |
| --- | --- | --- | --- | --- |
| 6 (curated) | 2,448 | 0.5 | 16 | 0.19 |
| 40 | 16,320 | 3.5 | 107 | 1.28 |
| 100 | 40,800 | 8.8 | 268 | 3.21 |

The container's data volume is 5 GiB (`volumes: ["/app/data"]` on the app), and 2.4 GB of it
was already used by the other journals when this was measured, so about **2.6 GB** is
available for this store - not the 7.3 GB a bare `df` suggests. At 43 instruments (the size of
the demo book's available universe) the store reaches 1 GB in about nine months and 2.6 GB in
about two years; at 100 instruments it reaches 2.6 GB in about nine months. That is the point
at which it matters, and it is why retention exists before the first row is written:

* `prune(keep_days_for_backfill=90)` drops backfilled history after 90 days. The broker will
  hand it out again on request, so it is the cheapest thing to let go.
* `prune(keep_days_by_frame={...})` sets an explicit window per frame. Live rows are the only
  measured spread history this project has, so they are kept by default: the recorder does not
  prune them on its own.
* The one-off backfill itself is small: 500 bars a slot across 120 slots is about 13 MB.

## What the broker actually gave

Measured on the demo book, 2026-12-20:

| slot | bars held | span | notes |
| --- | --- | --- | --- |
| `BTCUSD` 5m | ~1,900 | ~7 days | the account's 5m history, walked back page by page until it ran out |
| `AUDCAD` 5m | 187 | ~15 hours | a short page: this is all the account serves for this pair |

The depth is per instrument and the broker decides it. The recorder asks for 500 bars a page,
walks back until a page comes up short, and records the depth it reached; it does not pad the
history to a target.

The first rows measured live, on the weekend when only crypto quotes:

| slot | spread | stop (1.5 x ATR) | cost per R |
| --- | --- | --- | --- |
| `BTCUSD` 5m | 0.0136% | 0.219% | 0.062 |
| `BTCUSD` 15m | 0.0136% | 0.466% | 0.029 |

Those two numbers are the point of the whole change: before it, both were estimates.

## Reading it back

`GET /exness/feed/store` returns the store's own numbers: rows, bars, measured rows, the
oldest and newest bar, bytes on disk, and the counts by frame, account and source.
`?include_slots=true` adds per-slot depth (bars, oldest and newest bar) for every slot.

## What it does not do

It never arms, signals, sizes or places anything. It reads market data with the read-only
client, writes to its own store, and reports. The trading gates, the fail-closed state and the
real-book lock are untouched.

## Known limits

* The free host sleeps the container after 30 minutes without a browser visit. The recorder
  records while the container is awake; a sleeping host is a gap in the record, and the next
  pass backfills that slot rather than pretending the gap was not there.
* The store lives on the mounted data volume (`/app/data`), which is the same volume the other
  journals use. It survives a redeploy or a restart; it does not survive the volume being
  recreated.
