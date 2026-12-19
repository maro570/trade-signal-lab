# Three-arm news experiment (research only)

Does scheduled macroeconomic information, read by a model, add anything to a price-only rule
system that a free calendar filter does not already add?

* **Arm A**: the project's rules alone.
* **Arm B**: the same rules, minus entries inside a 30-minute window around high-importance
  releases. A calendar, no model.
* **Arm C**: the same rules and releases, plus a model that argues the bull case and the bear
  case for each trade (two calls) and only lets it through when the rule's own side wins.

Conditions, data, exclusions and the declared data-source deviation are in
`PREREGISTRATION.md`, committed before any measurement. `preregistration.json` holds the
hashes of the config and the prompts; `run.py measure` refuses to start if either changed.

## Run

```bash
python research/news_experiment/run.py preregister   # hash file, commit before measuring
python research/news_experiment/run.py fetch         # Dukascopy minute candles + TradingView calendar
python research/news_experiment/run.py signals       # rule signals per symbol
python research/news_experiment/run.py measure       # the run; writes results/ and an Arabic memo
python research/news_experiment/run.py dry-run       # synthetic check, no network
python -m pytest -q research/news_experiment/tests
```

Arm C needs a provider key in `NEWS_EXPERIMENT_API_KEY` (or `OPENAI_API_KEY`), with
`NEWS_EXPERIMENT_MODEL` and `NEWS_EXPERIMENT_BASE_URL` optional. The key is never written to
a file or a result record. Spend is capped by `model.budget_usd` in `config.json`.

## Boundaries

This package is research-only. It does not import the broker client, does not read the live
journals, does not send orders, and does not run inside the Blitz API image. It is not part
of `backend/requirements.txt` and needs nothing beyond the standard library.

## Known limits, stated before the numbers

* The release archive carries no point-in-time vintage stamp; the exact-match rate between
  forecast and actual is reported as a backfill indicator, and a rate above the pre-registered
  gate stops the run.
* Spreads are declared assumptions, not broker-observed fills.
* The rules are the six live strategy families; a lookahead leak in that engine would
  invalidate all three arms equally, which is why the baseline is checked separately.
