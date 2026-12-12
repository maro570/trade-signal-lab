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
| POST | /research/eight-engine-ensemble | Run all eight approved engines for the selected timeframe; incomplete ensembles return WAIT |
| POST | /research/walk-forward | Cost-aware chronological holdout evaluation on supplied timestamped OHLC |
| POST | /research/monte-carlo-risk | Admin-only Demo-return bootstrap stress test with fixed seed 42 and 100–5000 simulations |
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
- a mandatory enabled state (all eight must remain enabled);
- decision weight greater than 0 and up to 5;
- one or more allowed timeframes from 1m, 5m, 15m, 30m, 1h, and 4h.

The global `minimum_active_engines` value must equal 8; it cannot be lowered. Every engine must be eligible for the requested timeframe and have a positive weight. The runtime requires 512 validated, closed candles and runs the eight engines sequentially in isolated CPU processes. If any required engine is unavailable, inference fails, memory headroom is insufficient, candles are incomplete, or return dispersion exceeds the configured cap, the research direction is WAIT. The ensemble never sends orders and is never live-eligible.

## Demo learning and proposals

Only fully correlated Exness Demo close deals with explicit opening/closing commission, fee, swap and matching full position volume enter the family-attribution journal. Partial closes or missing cost fields are skipped, not estimated as zero. Strategy-family attribution means the closed trade direction matched a recorded candidate signal; it is cohort evidence, not proof of causality.

The optimizer endpoint only returns proposed small weight changes. It never writes a configuration, promotes a strategy, uses Real-account PnL, or enables execution. A user must review a proposal and explicitly save settings in the strategy center. Approved saves create a revision and can be rolled back.

## Walk-forward evaluation limitations

The /research/walk-forward endpoint requires 120–2000 timestamped candles and a caller-supplied round-trip cost estimate in basis points. It uses an expanding chronological warm-up followed by three contiguous, non-overlapping out-of-sample windows; each signal uses only prior closed candles, enters at the next candle open and exits at that candle close. Each strategy/window reports net expectancy, drawdown and longest losing streak; windows with fewer than 30 resolved signals are marked insufficient and never promote a strategy. The response explicitly labels its input as caller_supplied_ohlc_not_broker_verified. This endpoint does not fetch Exness historical candles, independently verify the data source, model intrabar stops/targets, or approve a strategy for Real. Obtain and validate historical data from a supported source before treating results as evidence about live Exness performance.

The /research/monte-carlo-risk endpoint accepts caller-supplied returns labelled Demo, requires the admin token, uses fixed seed 42, and permits 100–5,000 simulations. It is a deterministic bootstrap stress test, not a forecast or a trade recommendation. The endpoint cannot independently verify the account mode, broker provenance, or whether spread/commission/swap/slippage were deducted; its response marks costs unverified and promotion_eligible=false. Real mode is rejected, but callers must not submit Real returns disguised as Demo. No settings, limits or orders are changed.

## Safety gates

- Every response remains research_only / live_eligible=false.
- No endpoint here places, modifies or closes broker orders.
- No AI provider can change these settings automatically.
- Passing a walk-forward or Demo evidence threshold is not permission to activate Real trading.


## Strategy parameter optimization handoff

The isolated research worker now supports a bounded search over each of the six
existing strategy `minimum_strength` controls. The candidate is selected using
chronological validation data (60–80%) and checked once on the untouched final
holdout (80–100%). The objective penalizes drawdown, requires at least 30 resolved
signals in both windows, and requires positive holdout expectancy. The worker
writes `strategy-parameter-optimizer.json`, and the sanitized evidence bundle
carries it to `GET /ai/supervisor/research-evidence`.

The Android Performance screen reads this report and displays candidate threshold
changes and research status. These candidates are not automatically eligible for
the existing approval queue: the supplied OHLC and round-trip cost must first be
independently reconciled to Exness Demo, including spread, commission, fees, swap,
slippage, volume and account-currency semantics. No report from an unverified CSV
can change saved strategy settings. The existing Demo learning approval remains
the only path for saving approved changes; Real stays monitoring-only.

The optimizer currently searches only the existing signal-strength threshold.
It does not yet tune undocumented RSI/EMA/MACD/ATR indicator periods or claim
that any public internet preset is optimal for Exness instruments.


## Demo-only adaptive signal-strength proposals

The normal in-app learning proposal now evaluates higher `minimum_strength`
thresholds from saved decision-time strategy signatures joined to fully closed,
broker-reconciled Demo outcomes with explicit execution costs. It compares the
current threshold with stricter observed-signal cohorts, requires at least 30
closed Demo outcomes over seven days, positive net expectancy, profit factor at
least 1.2, win rate at least 52%, no material drawdown worsening, and at least
two instrument/timeframe cohorts with positive results. It only raises the
threshold; it never lowers it based on missing below-threshold observations.

The candidate is included in the existing versioned learning proposal together
with engine-weight and strategy-weight suggestions. The Performance and
Notifications screens show current and proposed thresholds, sample counts,
net expectancy and the reason. The existing explicit approve/reject action is
the only way to save the new configuration; stale revisions are rejected and
the saved configuration remains rollback-capable. This changes research signal
filtering only, not lot size, risk limits, trade execution, or Real eligibility.
