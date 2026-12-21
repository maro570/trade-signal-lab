## Demo paper journal: BTCUSD daily trend, to measure the real spread and swap
- `backend/btc_trend_paper.py` paper-trades the pre-registered BTCUSD daily-trend rule (mean of the 63/126/252-day returns, read at each Friday daily close, one position at a time) inside the app's own demo data directory. It never builds an order, never touches the approval queue and never reads the execution journal, and it refuses any mode but demo.
- `backend/btc_trend_bars.py` keeps the daily closes the rule needs: the broker's hourly bars resampled to completed UTC days on every pass, and a one-shot warm-up seed from a free public daily series that is labelled `yahoo:BTC-USD` in the store so a reader can tell it from the broker's own `exness:H1` bars.
- `backend/btc_trend_paper_adapter.py` reads the account's measured BTCUSD spread from the feed cost store (refusing samples older than 48h) and both swap sides from the instrument rules. A swap value too large to be a percent is recorded as `unmeasured:..._unit_implausible_...` rather than subtracted as if it were one.
- A flip now charges the spread twice and uses the swap rate of the side being closed for the close and of the side being opened for the open; one number for both was the reference design's mistake and this is a journal whose whole purpose is measuring that number.
- `POST /demo/btc-trend/backfill` (admin) seeds and takes the broker's bars once; `POST /demo/btc-trend/tick` (admin) runs one pass; `GET /demo/btc-trend/summary` reads what has been recorded; `/health` carries a compact pulse (reads, weekly reads, open direction, bar sources) so a deploy can be confirmed without a secret.
- A startup hook seeds the warm-up once, in a worker thread, only when a demo profile is configured, so a fresh deployment starts reading without anyone holding an admin token. It is off in every test environment and can be switched off with `TSL_BTC_TREND_SEED_ON_START=0`.
- The read belongs to the last weekly close in the series, not to the newest bar: on a host that sleeps, a pass landing on Sunday still records Friday's read instead of silently skipping the week. A test covers exactly that case.
- The trading cycle calls it on every pass, demo only, with the seed disabled: one broker candle request and an idempotent read, and a failure in the journal is logged rather than allowed to stop the sweep.
- Unmeasured costs stay NULL with their reason, never zero. That is the finding this exercise exists to produce.
- No change to the scan, the engines, sizing or the real path. Real stays locked.

## Portfolio volatility target, sweep continuation and Ichimoku: measured and closed
- **Portfolio-wide volatility target: not merged.** Three of four pre-registered bars pass and one fails - probability of ending below the starting balance 85.20% against 82.25% for the per-instrument target merged in #266. It narrows the tail (p95 drawdown 1.37% to 1.32%, stdev 2.13 to 1.94) and worsens the centre, so the per-instrument target stays and the code was reverted. `docs/PORTFOLIO_VOL_TARGET_RESULT.md`, `research/portfolio_vol_target.py`.
- **Sweep continuation (ICT): fails.** 2,885 trades on 15-minute bars over 60 days, mean net R **-0.531**, t **-7.75**, negative in both halves, deflated Sharpe 0.0. The pre-registered rule fades the sweep; the one published thread on the subject says sweeps continue, which is consistent with a fade losing this hard. Closed as a fade; the continuation direction would be a new pre-registration, not a rescue. `docs/SWEEP_CONTINUATION_RESULT.md`, `research/sweep_continuation.py`.
- **Ichimoku on indices and gold: fails.** Seven indices plus gold, daily, 15 years, out of sample from 2016: annualised net Sharpe **-0.052**, t -0.17, negative in the second half, deflated 0.0. Cost is 0.04% of capital over eleven years, so this is the signal and not the spread. Indices are not tradable on this account, so a pass could not have been used either way. `docs/ICHIMOKU_INDICES_RESULT.md`, `research/ichimoku_indices.py`.
- Three pre-registrations committed before their numbers: `docs/PORTFOLIO_VOL_TARGET_PREREGISTRATION.md`, `docs/SWEEP_CONTINUATION_PREREGISTRATION.md`, `docs/ICHIMOKU_INDICES_PREREGISTRATION.md`.
- No trading behaviour changes: the sizing layer and every entry rule are exactly as #266 left them, nothing arms by itself, and Real stays locked.

## Slow daily trend, pre-registered: it fails on what the account can trade
- `research/slow_trend_daily.py` runs the course review's third item exactly as `docs/SLOW_TREND_DAILY_PREREGISTRATION.md` fixed it: 34 instruments (28 FX, 2 metals, 2 energy, 2 crypto), Yahoo daily over 20 years, weekly rebalance, volatility-scaled gross-1.0 book, measured spread on turnover, out of sample from 2016.
- Result: time-series momentum at an annualised net Sharpe of **-0.022** (t -0.07), Donchian 55/20 at **-0.38** (t -1.26). All four pass bars fail and the deflated Sharpe is 0.0 for both. In sample the same rules give 0.17 and 0.19, so this is not a rule that decayed; on our universe it never worked.
- Cost is not the reason: the book paid 1.44% of capital in spreads over eleven years and doubling every spread moves the Sharpe only to -0.06. The earlier 1h momentum failure was a cost failure; this one is not.
- Per instrument, out of sample: 14 of 34 positive, median -0.086. The two that work are crypto and gold, which is one regime, not a family.
- `research/yahoo_bars_pull.py` gains the 20-year daily frame and the full 34-instrument list, and `research/tests/test_slow_trend_daily.py` covers the weekly grid, the weekend read, the momentum sign and the Donchian state machine.
- No trading behaviour changes: nothing arms by itself, Real stays locked, and no entry rule was touched.

## The stop-distance floor and volatility-scaled sizing / two risk rules, measured
- A candidate is now refused when its stop sits closer than eight times the instrument's measured round-trip cost (`entry_gates.stop_distance_floor`, K read from `TSL_STOP_FLOOR_K`). The cost is the median spread of that slot in the app's own store, not the moment's tick, so one wide print cannot move it; a slot with no measurement abstains instead of refusing.
- Measured on 16 instruments and four frames: nothing is refused at 1h or 1d, six of sixteen at 15m and twelve of sixteen at 5m. The sweep walks 5m, 15m and 1h, so most 5m slots and a third of the 15m ones will now be skipped with `stop_floor_...` as the recorded reason. On the median 5m bar only GBPUSD, GBPJPY, USDJPY and XAUUSD still clear it.
- Position value is now scaled by ATR(14) against the instrument's own 250-bar median and capped to [0.5, 2.0] (`vol_sizing`), so a fast instrument stops quietly risking several times what a calm one risks on the same fixed value. Fewer than 60 bars abstains at 1.0, and an approved candidate carries the multiplier it was approved with, so the lot shown is the lot sent.
- Monte Carlo through `/research/monte-carlo-risk` on the 28,995 published 1h momentum trades, fixed notional against scaled: p95 max drawdown 1.50% to 1.37%, probability of ending below the starting balance 84.95% to 82.25%, p05 ending balance 9,867.58 to 9,878.07, mean net R unchanged at -0.05196 because it is the same trades.
- Both rules are risk rules: neither creates, redirects or resizes a signal, and neither claims an edge. `docs/COST_FLOOR_AND_VOL_SIZING_PREREGISTRATION.md` fixes the thresholds before the numbers, `docs/COST_FLOOR_AND_VOL_SIZING_RESULT.md` reports them.
- No entry rule, direction, level or engine changes. Nothing arms by itself, Real stays locked, and the real-trading flag stays off.

## Feed recording / the broker's own spread, written down
- The cost store (`cost_probe`, `feed_cost.sqlite3`) now records the bar as well as the measurement: open, high, low, close, volume, the bar's own timestamp, bid and ask, the observation time and the account profile. One row per bar per account, enforced by a partial unique index, so repeated polls and restarts cannot duplicate or lose the sequence.
- `feed_recorder` fills it on a cadence of its own, independent of arming: a bounded pass of the stalest slots, a throttle ending the pass rather than being retried into it, and a backfill that reports the depth the broker actually gave.
- The scan loop now calls the recorder where it used to call the hourly probe: the same store, the same cost-per-R rule, with the bar the spread was measured against kept beside it.
- The existing spread-only rows are carried forward by an in-place migration; the measurement columns become nullable so an unreadable quote is stored as missing rather than as a cheap one.
- `GET /exness/feed/store` reports rows, newest bar, bytes and per-slot depth, so the recording can be read from outside the container.
- Measured growth is about 216 bytes a row, 408 rows per instrument per day at 5m/15m/1h; `docs/FEED_RECORDING.md` states the arithmetic and the retention.
- No trading behaviour changes: nothing arms by itself, the risk gates are untouched, Real stays locked, and the engine is not brought back.

## Android 1.34.35 / a win rate that carries its own sample
- The performance screen prints the count and what it can support beside the win rate: below fifty closed trades it says there is no verdict yet, from fifty a first reading that can still move, from a hundred a reading that is large enough and still one market.
- `SampleWording` holds those three states with the same thresholds as the server's `sample_verdict`, so the app and the ledger cannot disagree about what a sample can say.
- Bump to 1.34.35 (versionCode 98) so the build installs over 1.34.34 / 97.
- No trading behaviour changes: nothing arms by itself, Real stays locked, and the readiness flag stays unset.

## Android 1.34.34 / one line that says what the project is doing, and nothing else
- The notifications are now one ongoing line plus the approval request. The line says whether the project is running or stopped, and whether each trade waits for his approval or is executed automatically; while a trade waits it says which one.
- Removed the notifications that told him nothing he could act on and that he deleted by hand: server connected, server disconnected, server needs waking, every journal status change, and every AI supervisor event. The events are still recorded and readable in the app; they are no longer pushed.
- The outcome of his own approval rides on the same line instead of a new notification, so a failed approval cannot look like one that went through and cannot cost him a second notification to discover.
- `StatusNotification` holds the wording and its rules with unit tests for connecting, stopped, unreachable, research-only, waiting for approval, executing automatically, and a note about his own action.
- Bump to 1.34.34 (versionCode 97) so this build installs over 1.34.33 / 96 rather than sharing its version code.
- No trading behaviour changes: nothing arms by itself, Real stays locked, and the readiness flag stays unset.

## Android 1.34.33 / arming never blocked by notifications, and a sweep estimate that is measured
- Arming posts the start request even when POST_NOTIFICATIONS is denied: the permission is asked for, and a denial becomes a warning line on the card instead of a refusal that never reached the server.
- The arm step is `ArmAttempt`, with a test that posts with the permission denied, which is the case that reached the user twice tonight.
- A cycle that ends in a consensus wait now records how long it took, so `estimated_sweep_minutes` is a measurement instead of a permanent null.
- Bump to 1.34.33 (versionCode 96) so this build installs over 1.34.32 / 95 rather than sharing its version code.
- No trading behaviour changes: nothing arms by itself, Real stays locked, and the readiness flag stays unset.

## Android 1.34.32 / one language per sentence, and a dot that tells the truth
- Say the account mode in Arabic everywhere it appears in a sentence: the arming hint, the status line, the account-switch notice, the trades and signals lines, the settings file card, the analysis screens and the sync controls. Arabic and Latin run in opposite directions, so a Latin word dropped mid-sentence reordered the words around it. The English copy stays only where it is the whole label or a product name, such as Exness, OHLC or TSL_API_TOKEN.
- The monitor dot is muted when the monitor is stopped or its state is not yet known, green only when it is running and the last server check succeeded, and red when it is running and the check failed. A stopped monitor showing green was the bug.
- Bump to 1.34.32 (versionCode 95) so the APK installs over the 1.34.31 build without relying on Android accepting a reinstall at the same version code.
- The version now has one source, `version.properties`: the Exness user agent and the two tests that asserted the release number read it instead of repeating the literal.
- No trading behaviour changes: nothing is armed by this release, Real stays locked, and the readiness flag stays unset.

## Android 1.34.31 / Demo arming without a token the screen cannot collect
- Let the activate-engine button arm Demo without a live-confirmation token. The button required 32 characters of that token for every account while the field is only rendered for Real, so a fresh install showed a disabled button with nothing on screen able to satisfy it. Real keeps its token rule; the server already accepts Demo on the app key plus the explicit confirm.
- Move the arming rule into `LiveArmingGate` with unit tests for the fresh-install Demo case, the Real 31/32-character boundary, unknown account modes, busy or already-armed states, and the single-instrument frame check.
- Bump to 1.34.31 (versionCode 94) so a signed release APK is published for the fix.
- No trading behaviour changes: nothing is armed by this release, Real stays locked, and the readiness flag stays unset.

## In progress — seven approved engines (sundial_base_128m excluded)
- Exclude `sundial_base_128m` from the approved ensemble. It cannot produce a valid forecast from real Exness candles at any memory headroom: standalone on real candles it fails in 16 s with non-finite or non-positive prices, and inside the batch it failed both before and after the ordering change. Its earlier passes were on synthetic monotonic candles.
- The ensemble, the fusion contract, the engine configuration gate, the calibration journal, the registry, the diagnostics report, the local AI tool descriptions, the Android strings and the tests now all say seven. A stored engine configuration that still lists the retired engine is migrated on read instead of failing validation.
- Engine weight learning now reads the approved engine list from the engine configuration store, so a journaled row from a retired engine is skipped instead of raising.
- Keep the historical `eight_engine` module names, response keys and `/research/eight-engine-*` paths so the installed Android build keeps working; every count and label inside them is seven.
- The engine memory record, the admin-only detail route and the fail-closed gates are unchanged. Real trading stays disabled and the ensemble readiness flag stays unset.

## In progress — central AI orchestration and workflow integration
- Add a lightweight durable analysis workflow with explicit stages and sanitized progress events.
- Connect Android AnalysisWorkbench to the backend workflow journal and surface synchronization failures rather than overstating server-side progress.
- Add a read-only central AI control plane for all seven engines and six strategies, including Demo-only strategy evidence and resolved forward-forecast engine evidence.
- Expose the central controller to the local AI and display its status, configuration revisions, forecast sample count, and pending learning approvals on the Performance screen.
- Reuse the existing revision-checked Demo learning proposal and Android approval flow; preserve audit events and rollback behavior.
- Keep Real execution disabled and prohibit broker orders from workflow acknowledgements or learning approvals.

## Android 1.34.30 / AI workspace, Demo learning approvals, and Gateway continuity
- Restore the dedicated advisory-only AI chat workspace with status/attribution for the local coordinator and the four approved external providers.
- Remember the Exness DNS-widget Gateway separately for Demo and Real after its first entry; do not substitute documentation example hosts or infer a customer Gateway from the account ID.
- Add durable Demo-only learning proposals with explicit approval, stale-revision protection, and isolated research evidence that cannot authorize production changes.
- Preserve secure APK package/signature verification and notification deep-link routing.
- Keep all eight engines mandatory, all six strategies, the six supported timeframes, and the 512-closed-candle ensemble gate unchanged.
- Real trading remains disabled unless explicitly configured and approved; no orders are sent by this release.

## Android 1.34.29 — Strategy and account control completion
- Add editable six-strategy center for enablement, weights, market classes, market regimes, minimum signal strength, and all six supported timeframes.
- Add revisioned save/history/rollback for explicit user strategy settings; changes remain research-only and cannot enable broker execution.
- Add eight-engine weight and timeframe controls while preserving the all-eight-required safety invariant; every engine must retain a positive weight.
- Show forward-calibrated metrics for each engine, AI-provider request/success/failure/latency telemetry, and Demo strategy outcomes by instrument/timeframe.
- Complete Android Exness candle mapping for 30m (M30) and 4h (H4), alongside 1m/5m/15m/1h.
- Remove the legacy AI chat destination from the Android navigation.
- Keep Demo/Real account selection, balances, approval mode, and broker deal/execution journals in their existing dedicated areas.

## Backend control API
- Allow authenticated, revision-checked user saves for research-only strategy and engine configurations.
- Preserve validation, revision conflict protection, rollback history, and the eight-engine mandatory ensemble; no AI provider can directly alter settings.

## Alert Center and supervisor diagnostics
- Stop emitting repeated Real history poll events when the optional Real profile is not configured; Demo monitoring remains independent.
- Preserve sanitized source traceback fingerprints for routed AI review failures and local Demo optimizer failures.
- Add regression tests for optional-profile alert suppression, real history progress events, and non-sensitive traceback fingerprints.
- No trading configuration changes, broker orders, or Android build triggered.

## Android 1.34.28 / Exness connectivity hardening
- Remove the misleading api.exness.com default from Exness Gateway setup; require the actual DNS-widget Gateway from Exness Key Management.
- Reject documentation-only Exness example hosts instead of saving them as account Gateways.
- Refresh stale account Access Points on 500/502/503/504; do not retry a known-failing Access Point when Gateway refresh fails.
- Parse Retry-After as delta-seconds or HTTP-date with bounded waits; preserve 429 cooldown behavior.
- Add a clear User-Agent and verify the account_id echoed by Access Point discovery.
- Expose a secret-free gateway validity flag for previously saved Demo/Real profiles, so legacy example hosts can be identified without returning credentials or host details.
- Add regression tests for stale Access Point recovery, failed refresh, account identity mismatch, and documentation-host rejection.
- All verification remains signed GET/read-only; no broker orders are sent.

## Android 1.34.27
- Restore Home as the default launch destination; notification deep links still open their requested destination.
- Expand the existing Performance window by default and refresh its server-backed metrics every 60 seconds while it is open.
- Improve notification center with dedicated filters for engines, analysis, system, AI, trade, and risk/error events.
- Replace swipe-only notification paging with explicit newer/older controls and add previous/next navigation inside event details.
- Keep broker execution, Demo-only learning, and Real-account safeguards unchanged.
- Exness deal-history requests without a cursor now default to a bounded 30-day window; an empty Demo history remains a successful empty result and never fabricates trades.
- Exclude Real-account event details from both manual and scheduled third-party AI supervision; all four eligible providers still receive independent advisory reviews.

## Android 1.34.26
- Open the existing Performance window on app launch; no duplicate performance screen was added.
- Add a live status panel for the eight configured engines, four external AI providers, and the server-to-trade execution path.
- Add notification filters for errors/risks, AI reviews, and trade events.
- Route notification details to the relevant in-app section.
- Keep trade execution and learning approval safeguards unchanged.

## توحيد مزودي الذكاء الاصطناعي
- اعتماد أربعة مزودين خارجيين فقط مع الإبقاء على العقل المحلي كخيار مستقل.
- إزالة إعدادات وموصلات ووثائق واختبارات المزودين غير المعتمدين.
- المراجعات استشارية فقط؛ لا تنفذ أوامر ولا تغيّر إعدادات المخاطر ولا تفعّل Real.


## Exness universe and timeframe scope
- Supported analysis frames are exactly 1m, 5m, 15m, 30m, 1h and 4h; D1/W1/MN and all other frames are rejected by analysis and candle-history APIs.
- All-assets scanning walks the selected account's full Exness instrument list across all six supported frames using a resumable instrument/frame cursor.
- Instrument audit results report real-market versus OTC classification separately with the evidence source; OTC is never inferred from a generic asset category.
- Engine, strategy, forecast, signal-safety and Android timeframe controls share the same six-frame contract.

# Trade Signal Lab — v1.34.17

## v1.34.17 — إصلاح ألوان النص وتحسينات الكفاءة
- إصلاح النص الأسود: كان Scaffold يستخدم لون خلفية خارج الثيم فيرجع أي Text بلا لون إلى الأسود؛ تم تعيين contentColor صراحة.
- ثيم Material3 داكن مكتمل (حاويات، onError، onPrimary، outline) لنوافذ الحوار والأزرار والشرائح.
- ثيم نظام Android مخصص يمنع وميض الخلفية البيضاء عند فتح التطبيق.
- OkHttp: تجميع اتصالات مشترك بين الطلبات العادية وفحص الصحة.
- الخادم: ضغط GZip للاستجابات الكبيرة.
- خدمة الخلفية: تأخير متزايد (حتى 120 ثانية) عند انقطاع الخادم لتوفير البطارية والبيانات.
- البناء: تخزين مؤقت وتوازٍ في Gradle، إلغاء تشغيلات CI المتكررة، حدود زمنية للمهام.

# Trade Signal Lab — v1.34.6

## Updates
- Added a dedicated Android foreground data-sync service for background monitoring while the app UI is not visible.
- Added interactive Android opportunity notifications with Approve and Reject actions.
- Encrypted storage now retains the explicit trade-confirmation token on-device for notification approval actions.
- Changed the server auto-live scan cycle: it now creates a short-lived pending candidate and NEVER submits a broker order automatically.
- Added authenticated pending-candidate, approve, and reject endpoints. Approval rechecks candidate identity, expiry, market-data freshness, account positions, instrument volume rules, and price precision before using the existing guarded Exness order path.
- Candidate notifications show calculated price distance to target and stop separately; these are not win-probability estimates.

## Safety and limitations
- Real execution remains disabled unless deployment flags and Exness real-account credentials are explicitly configured.
- Existing server scan configuration still evaluates one configured instrument/timeframe; automatic all-instrument and automatic timeframe ranking is not implemented in this build.
- Android background service has platform limits (including Android 15 data-sync foreground-service time limits); force-stop prevents restart until the user opens the app.
- APK build/device validation was not possible in this environment because Gradle and Android SDK are unavailable.

## v1.34.7 — Exness rotating all-assets scanner and visual refresh
- Added optional account-wide Exness instrument scanning for auto-live monitoring.
- The backend rotates through the account instrument universe in bounded batches and compares 1m/5m/15m/1h closed candles per instrument, selecting the strongest accepted signal in each batch.
- Added cached Exness instrument-universe discovery, scan cursor/total status, per-candle de-duplication, and fail-closed skips for disabled instruments and stock/index categories not supported by the current order path.
- Added the all-assets scanner toggle to Android live-trading settings; volume remains user-entered and server-capped at 0.01.
- Refined the shared dark navy / emerald visual language, top brand header, screen panels, app label, and Android version metadata.
- Added scanner-universe normalization tests. Backend suite: 253 passed.
- Android APK build/device validation remains pending because Gradle wrapper and Android SDK are not present in this build environment.


## v1.34.12 — مراقبة الخادم والإيقاظ الآمن
- فحص صحة الخادم عند بدء التطبيق ومراقبته دوريًا مع إشعارات الانقطاع والعودة.
- اكتشاف استجابة Blitz.cloud الصريحة `asleep` وفتح صفحة `/health` في المتصفح تلقائيًا مرة واحدة لكل دورة نوم عند إمكان ذلك.
- إضافة إشعار قابل للنقر لفتح صفحة الإيقاظ عندما يمنع Android تشغيل المتصفح من الخلفية.
- فرض بوابة جاهزية `/health` قبل جميع طلبات API القياسية (GET/POST/تحميل الملفات)، لمنع التحليل وأوامر التداول عند عدم جاهزية الخادم.
- حماية خدمة فرص التداول بالخلفية ومستقبل موافقات الصفقات بفحص الجاهزية قبل الاستعلام أو إرسال قرار.
- لا يمكن تجاوز قيد Blitz المجاني: إذا منع النظام فتح المتصفح تلقائيًا، يلزم ضغط إشعار الإيقاظ مرة واحدة؛ لا توجد واجهة برمجية موثوقة لإيقاظ التطبيق النائم على الخطة الحالية.
