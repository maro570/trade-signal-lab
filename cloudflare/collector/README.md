# Broker data collected on Cloudflare, independent of the sleeping server

The app on Blitz records the broker's bars and quoted spread into `feed_cost.sqlite3`, and it
works. It only records while the container is awake, and the container sleeps after 30 minutes
without a human visitor. This Worker does the same recording on a Cron Trigger, so the history
keeps filling overnight, over a weekend, and while the app is asleep.

It is read-only market data. No order route, no position, no account mutation: one signed GET
per instrument and frame against the same Exness Trader API the app uses.

## What it records

One request per instrument and frame, asked for **both** price types:

```
GET /v1/market-data/accounts/{account}/candles
    ?instrument=EURUSD&timeframe=M5&price_type=both&from=<now>&count=-20
```

A negative `count` walks backwards from `from`, so the call returns the newest 20 bars even when
the market has been closed for two days. Each bar carries `bid` and `ask`: the bid side is the
bar, and `ask.close - bid.close` over `bid.close` is the spread the broker quoted at that bar's
close. The bar and its spread therefore come from the same call and describe the same instant.

From those bars it computes what the app's `cost_probe` computes:

- `stop_pct` = 1.5 x ATR(14) over the entry price, the stop `auto_live.compute_levels` places.
- `cost_per_r` = `spread_pct / stop_pct`.

One reading per slot per UTC hour, because the app's rule counts distinct session hours and a
second reading inside the same hour cannot change it.

## Storage: D1, not R2

R2 needs billing information on the account before a bucket can be created, and this account has
no payment method. D1 is included in the Workers Free plan with no billing step, and it is a
SQLite database, which is what the app's own recorder already is: the same schema, the same
`INSERT OR IGNORE` idempotency, and SQL for the analysis that follows.

| Free-tier limit | This collector |
| --- | --- |
| 100,000 requests/day | 288 cron fires + read traffic |
| 10 ms CPU per invocation | 18-24 native Ed25519 signatures and small JSON parses |
| 50 subrequests per invocation | 1 access-point lookup + 8 instruments x 3 frames = 25 |
| 5 cron triggers per account | 1 (the dead-man worker uses another) |
| 5,000,000 rows read/day | ~150,000 (two pre-read queries per fire) |
| 100,000 rows written/day | ~21,000 steady state (new bars and one cost row per slot-hour) |
| 5 GB storage | ~2 MB/day of bars, so years |

### The schedule and its arithmetic

`*/5 * * * *`: 288 fires a day. Each fire collects one slice of the instrument list; the slice
index is `floor(minutes / 5) mod slices`, so a full pass over 43 instruments at 8 per slice takes
6 fires, i.e. 30 minutes. A slice is 8 instruments x 3 frames = 24 candle calls plus one
access-point lookup, 25 subrequests against a limit of 50.

Requests per day: 288 fires + the read endpoints. Nothing here approaches 100,000.

### Where it would break

- **More than ~16 instruments per slice**: 16 x 3 + 1 = 49 subrequests, at the 50 limit.
  Raise `SLICE_SIZE` only down, never up past 16.
- **A wider instrument list**: 100,000 rows written/day is reached at roughly 240 instruments
  across these three frames. Past that, drop a frame or move to Workers Paid.
- **CPU**: the free 10 ms per invocation is the tightest constraint here. More instruments per
  fire means more signatures; the slice exists to keep that bounded.
- **The account's own rate limit**: the app on the server shares the same Exness account. The
  collector paces itself 400 ms between calls and retries a 429 twice using the server's
  `retry_after`. A slot that still fails is skipped, not invented, and the next cycle backfills
  it because each call re-reads the newest 20 bars.
- **The broker's edge** challenges a bare program request. Ordinary client headers
  (`accept`, `accept-language`, `user-agent`) are sent with the signed set; without them the
  gateway answers with a bot-management page instead of JSON.

## Idempotency

Both tables are keyed so a retry cannot double-count:

- `bars`: `PRIMARY KEY (instrument, timeframe, bar_time)`, written with `INSERT OR IGNORE`.
- `cost_samples`: `PRIMARY KEY (instrument, timeframe, hour_start)`, same.

Overlapping crons, a manual run minutes after a scheduled one, and a retried invocation all
insert nothing the second time. Verified: a repeated run on the same slice reported
`barsWritten: 0, costWritten: 0`.

## Read it back

Public market data, GET only, no token:

```
GET /health                                        last run and table totals
GET /bars?instrument=EURUSD&timeframe=5m&limit=100
GET /cost?instrument=EURUSD&timeframe=5m
GET /cost?instrument=EURUSD                        every frame for one instrument
GET /runs                                          the last 20 runs
```

A manual run needs the collector token, which is a Worker secret and never in this repository:

```
curl -H "Authorization: Bearer $COLLECT_TOKEN" \
  "https://tsl-market-data-collector.maroahmed570.workers.dev/?run=1&slice=0"
```

`slice` is optional and forces one slice, which is how a fresh deploy is backfilled.

## Which store is the record

**D1 is the record of truth for history.** It is the only store that keeps recording when the
container sleeps, which is the whole point, and it holds bars as well as cost readings, so a
period can be re-measured later rather than trusted.

`feed_cost.sqlite3` in the app stays what it is: the live, per-cycle measurement the cost gate
reads at decision time, including the quote the broker gave at the moment of a candidate. It is
not a copy of this table and is not meant to be.

The two stay comparable because they agree on the keys and the maths: same instrument symbols,
same frame names, same UTC-hour rule, same `1.5 x ATR(14)` stop, same `cost_per_r`. Where both
have a reading for the same slot-hour, the first one written wins in each store and the app
should prefer its own row when it reconciles, because that one was measured against a live
candidate. For any period the container was asleep, D1 is the only reading there is.

## Deploying and rotating

```
cd cloudflare/collector
npx wrangler@4 deploy --config wrangler.toml
npx wrangler@4 secret put EXN_API_KEY      --config wrangler.toml
npx wrangler@4 secret put EXN_PRIVATE_KEY  --config wrangler.toml
npx wrangler@4 secret put EXN_ACCOUNT_ID   --config wrangler.toml
npx wrangler@4 secret put COLLECT_TOKEN    --config wrangler.toml
```

Secrets: `EXN_API_KEY`, `EXN_PRIVATE_KEY` (the 128-hex Ed25519 key), `EXN_ACCOUNT_ID`,
`COLLECT_TOKEN`. None of them is in this repository, in the app bundle, or in any message. The
account is the demo account: market data is the same feed, and no order route exists here.

The instrument list is a plain var in `wrangler.toml`; change it and redeploy.
