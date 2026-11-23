## Unreleased — Android server connection indicator
- Added an automatic backend `/health` check when the dashboard opens and whenever the server URL changes.
- Added an Arabic in-app status card for connected, waking/retrying, and unavailable states, including response time and last successful check.
- Retries every 5 seconds while a sleeping host wakes for up to 90 seconds, then backs off to 30-second checks; includes a manual retry button.
- Health status confirms only backend reachability; it does not imply Exness connectivity or trading readiness.

## v1.33.3 — CI verification and APK release gate
- Bumped Android version to 1.33.3 (versionCode 68).
- Hardened GitHub Actions to run backend compile and regression tests before the Android build.
- Added a tracked-secret guard, clean Gradle build, APK existence check, and SHA-256 artifact manifest.
- This source update does not itself mean a GitHub Actions run or APK build has completed.
- Exness live trading and automatic broker execution remain disabled pending Demo validation and complete Android event reconciliation/risk controls.

## v1.33.1
- Profile-aware Exness ticks and transaction WebSocket proxies for Demo/Real.
- Correlated finalized transaction events update account-scoped request journal states.
- Live status reports Demo/Real profile presence rather than relying only on legacy single-profile credentials.
- Automatic trading remains disabled; Android does not yet consume the transaction stream.

## v1.33.0
- Added encrypted, independent Exness Demo and Real credential profiles.
- Added account-scoped connection tests, readiness checks, candle analysis, and Paper account selection.
- Added independent manual execution gates for Demo and Real, disabled by default.
- Automatic live trading and APK build remain incomplete.

# سجل التغييرات

## v1.29.0 — Exness MT5 فقط
- حذف تكاملات Olymp Trade وIQ Option وOTCharts ومصادر الأسعار البديلة من التطبيق والخادم.
- إضافة جسر Exness MetaTrader 5 للقراءة فقط مع مصادقة منفصلة.
- إضافة استقبال شموع MT5، وفحص حداثة البيانات، وتحميلها مباشرة إلى محرر التحليل.
- تمييز Demo وLive مع إبقاء تنفيذ الأوامر معطلاً.
- الحفاظ على محرك التحليل الفني والاستراتيجيات والذكاء الاصطناعي وإدارة المخاطر وPaper Trading.

## v1.30.0 — Exness Trader API read-only foundation
- إضافة عميل Exness Trader API موقّع بـEd25519.
- إضافة اكتشاف Access Point عبر Gateway DNS وقراءة بيانات الحساب.
- إضافة مسارات فحص الإعداد واختبار الاتصال للقراءة فقط.
- إبقاء تنفيذ الأوامر غير متاح؛ لا يوجد أي endpoint لإرسال الصفقات.
- إضافة اختبارات توقيع ومفاتيح وإعدادات ومسار فحص الاتصال.
- لم يتم ادعاء نجاح اتصال حي دون إدخال أسرار الحساب في Backend.

## v1.30.1 — Exness market data (read-only)
- Added account-scoped instrument discovery and historical candle REST retrieval.
- Added signed Exness live-tick WebSocket proxy using the discovered account Access Point.
- Added Android action to fetch 300 historical Exness candles into the existing analysis editor.
- Kept all trading mutations unavailable; backend tests cover request signing, candle query construction and WebSocket handshake path signing.
- Live connectivity still requires the user's own API credentials and an eligible Exness account; no live account test was performed in this build environment.


## v1.30.2 — Direct Exness analysis (read-only)
- Added `GET /exness/api/analyze` to fetch Exness historical candles and feed them directly into the technical-analysis engine.
- Added timeframe mapping, timestamp normalization, OHLC validation, and explicit historical/non-live metadata.
- Added an Android action to analyze Exness history directly without copying candles into the JSON editor.
- Kept the connector read-only; the result is informational and cannot place, modify, or cancel trades.
- Added endpoint tests for the engine handoff and invalid input; full backend suite is run for this release.


## v1.30.3 — Automatic Exness monitoring (read-only)

- Added an opt-in Android automatic analysis switch, persisted across app launches.
- Automatically fetches Exness historical candles and refreshes the analysis while the dashboard is active.
- Polling cadence follows the selected timeframe (1m/5m/15m/1h), with automatic retry after failures.
- No automatic trading, order placement, modification, or cancellation.
- Automatic monitoring does not promise background execution after the app is closed or Android suspends it.

## v1.30.4 — Background automation and cloud APK build
- Added a WorkManager periodic background refresh for Exness read-only analysis when the app leaves the foreground.
- Background refresh requires network connectivity, stores a compact last-result/status locally, and retries transient failures.
- Foreground dashboard cancels the periodic worker to avoid duplicate requests; background scheduling resumes when the activity stops and auto-monitoring is enabled.
- Added a GitHub Actions workflow to build and publish a debug APK artifact in the cloud, without requiring Windows or a local Android SDK.
- Fixed a security gap: WebSocket connections now enforce the same `TSL_API_TOKEN` bearer authentication when `TSL_REQUIRE_AUTH=true`; added regression coverage.
- Safety remains read-only / paper-only; no order execution added.
- Android periodic work is best-effort and subject to OS scheduling; 15 minutes is the minimum periodic interval, not a guaranteed cadence.


## v1.30.6
- Added Exness-fed automatic Paper execution simulator with SQLite position/decision journal.
- Added closed-candle freshness checks, signal deduplication, ATR stop/target, max one open position, daily loss/trade and loss-streak limits.
- Wired Android foreground polling and WorkManager background refresh to the Paper step endpoint.
- Live broker order placement remains disabled.

## v1.30.7 — User-controlled Paper session rules
- Added Android controls for maximum Paper trades per session (1–100), session duration (1–1440 minutes), and signal score threshold (91–100).
- Added three post-loss policies: stop the current session, pause for one candle, or continue with half stake.
- Persisted session start time and settings across app restarts; added an explicit start-new-session/reset-timer control.
- Applied the same settings to foreground polling and WorkManager background runs.
- Added server-side validation, session trade counting, session expiry enforcement, and loss-action handling.
- Default entry threshold is 91/100. This is an internal analysis score threshold, not a calibrated 91% win probability.
- Execution remains Paper-only; no Exness broker orders are sent.
- Added regression tests for threshold, trade cap, session expiry, stop-after-loss, pause-after-loss, and half-stake-after-loss behavior.

## v1.31.0 — Gated Exness live-order transport
- Added signed Ed25519 market-position open request behind a backend opt-in gate.
- Live trading remained disabled by default and required Trading Full scope and explicit confirmation.
- Added request signing and acknowledgement-only tests; no live order was sent.

## v1.32.0 — Exness preflight, async status and durable safety journal
- Added read-only account/instrument/snapshot/API-limit preflight and account trading-state checks.
- Added Exness operation-status polling and explicit manual close transport.
- Added Decimal validation for instrument volume bounds/step and price precision.
- Added SQLite idempotency journal with daily request cap and duplicate request blocking.
- Added one-open-position and 0.01-lot hard caps; live mode remains disabled by default.
- Added Android UI action for read-only instrument/account readiness preflight.
- Added regression tests; Android APK and live account validation remain outstanding.

## v1.33.2 — Android cloud APK build pipeline
- Bumped Android app version to 1.33.2 (versionCode 67).
- Added GitHub Actions workflow to build a debug APK with JDK 17, Android SDK 35 and Gradle 8.9, and upload it as a downloadable artifact.
- The workflow has not been run from a GitHub repository in this environment; no APK is claimed as built.
- Live/automatic broker execution remains disabled; Android transaction-event consumption and live risk reconciliation remain outstanding.

## v1.34.0 (unreleased, untested on device)
- Auto-live trading: backend `auto_live.py` + endpoints `/exness/live/auto/{start,stop,status,step}` and a background loop.
- Guards: Demo by default; Real needs LIVE_TRADING_REAL_ENABLED and LIVE_AUTO_REAL_ENABLED; per-candle dedup; fail-closed daily equity-loss lock; halt after 3 order failures; kill switch.
- Android: start / emergency-stop / status card.
- Not verified: live Exness connection, full backend test suite (dependencies unavailable here), Android compile.
- v1.34.2: optional AI veto layer for auto-live (fail-closed; can only block a trade). Not tested against real providers.
