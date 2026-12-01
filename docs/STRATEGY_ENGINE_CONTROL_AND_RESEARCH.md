# Strategy and engine control plane

All controls in this document are research-only. They do not enable Demo or Real order execution and cannot change risk limits.

## Authenticated API

Send the server's X-Admin-Token: APP_CONFIG_TOKEN header:

| Method | Path | Purpose |
|---|---|---|
| GET | /research/strategy-config | Read the six-strategy configuration and revision |
| PUT | /research/strategy-config | Save a complete validated configuration using expected_revision |
| GET | /research/strategy-config/history | List saved revisions |
| POST | /research/strategy-config/rollback | Restore a prior revision as a new revision |
| GET | /research/engine-config | Read the eight-engine configuration and revision |
| PUT | /research/engine-config | Save engine enablement, weights and timeframe coverage |
| GET | /research/engine-config/history | List saved engine revisions |
| POST | /research/engine-config/rollback | Restore a prior engine revision as a new revision |
| POST | /research/strategy-ensemble | Evaluate strategy signals with the saved configuration |
| POST | /research/eight-engine-ensemble | Run the enabled, timeframe-eligible engine subset |
| POST | /research/walk-forward | Cost-aware chronological holdout evaluation on supplied timestamped OHLC |
| GET | /ai/supervisor/strategy-family-performance | Demo-only per-strategy/per-instrument/timeframe evidence |
| GET | /ai/supervisor/optimization/proposals | Read-only adjustment suggestions from Demo evidence |

## Persistence

- Strategy settings: TSL_STRATEGY_CONFIG_DB_PATH, otherwise TSL_DATA_DIR/strategy_config.sqlite3.
- Engine settings: TSL_ENGINE_CONFIG_DB_PATH, otherwise TSL_DATA_DIR/engine_config.sqlite3.
- Both databases use SQLite WAL and immutable revision history. A stale expected_revision is rejected with HTTP 409.
- A database is not guaranteed to survive a Blitz container restart merely because SQLite is used. Confirm the configured path is on a durable mounted volume before relying on persistence.

## Strategy controls

Each of the six known strategy families has:
- enabled/disabled state;
- weight from 0 to 5;
- allowed markets (forex, metals, energies, indices, crypto);
- allowed regimes (trend, range, transition, high_volatility);
- allowed timeframes (1m, 5m, 15m, 30m, 1h, 4h);
- minimum rule strength from 0 to 5.

Global settings control minimum agreement and weighted score. The strategy evaluator continues to report rule-confluence points, not probabilities.

## Engine controls

Each of the eight approved engines has:
- enabled/disabled state;
- decision weight from 0 to 5;
- allowed timeframes.

The ensemble requires at least four enabled, positive-weight engines, defaults to a five-engine minimum, uses a weighted median return, and returns WAIT when the enabled set is too small, any active inference fails, or dispersion exceeds the configured cap. Disabled engines are not launched. All inference remains isolated, sequential and CPU-only as previously configured.

## Demo learning and proposals

Only fully correlated Exness Demo close deals with explicit opening/closing commission, fee, swap and matching full position volume enter the family-attribution journal. Partial closes or missing cost fields are skipped, not estimated as zero. Strategy-family attribution means the closed trade direction matched a recorded candidate signal; it is cohort evidence, not proof of causality.

The optimizer endpoint only returns proposed small weight changes. It never writes a configuration, promotes a strategy, uses Real-account PnL, or enables execution. A user must review a proposal and explicitly save settings in the strategy center. Approved saves create a revision and can be rolled back.

## Walk-forward evaluation limitations

The /research/walk-forward endpoint requires 120–2000 timestamped candles and a caller-supplied round-trip cost estimate in basis points. It uses a chronological warm-up/holdout split; each signal uses only prior candles, enters at the next candle open and exits at that candle close. The response explicitly labels its input as caller_supplied_ohlc_not_broker_verified. This endpoint does not fetch Exness historical candles, independently verify the data source, model intrabar stops/targets, or approve a strategy for Real. Obtain and validate historical data from a supported source before treating results as evidence about live Exness performance.

## Safety gates

- Every response remains research_only / live_eligible=false.
- No endpoint here places, modifies or closes broker orders.
- No AI provider can change these settings automatically.
- Passing a walk-forward or Demo evidence threshold is not permission to activate Real trading.
