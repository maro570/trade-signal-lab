# Trade Signal Lab v1.33.3 — Exness Demo + Real Profiles

مشروع Android + Backend للتحليل الفني والبحث وPaper Trading، مع ملفي اتصال مستقلين ومشفرين لـExness Demo وReal، واختبار قراءة وفحص جاهزية منفصلين. التنفيذ الحقيقي اليدوي ما زال محميًا ومغلقًا افتراضيًا، والتداول الآلي الحقيقي غير مكتمل.

## حالة اتصال الخادم في Android

تعرض لوحة التطبيق حالة Backend تلقائيًا عبر `GET /health`: متصل، يستيقظ/يعيد المحاولة، أو غير متصل. أثناء استيقاظ الاستضافة يعيد التطبيق الفحص كل 5 ثوانٍ لمدة تصل إلى 90 ثانية، ثم يقلل الفحص إلى مرة كل 30 ثانية، مع عرض زمن الاستجابة وآخر نجاح وزر لإعادة الفحص. نجاح `/health` يثبت وصول التطبيق إلى Backend فقط ولا يثبت اتصال Exness أو جاهزية التداول.

## مكونات المشروع

- `android/`: تطبيق Android؛ يتصل بالـBackend ولا يحتوي على مفتاح Exness الخاص.
- `backend/`: FastAPI، محرك التحليل الفني، الأبحاث، الذكاء الاصطناعي الاختياري، وسجل Paper Trading.
- `backend/exness_api.py`: عميل Exness Trader API للقراءة، واكتشاف Access Point وقراءة الحساب والأدوات والشموع.
- `backend/exness_live.py`: طبقة توقيع Ed25519 لفتح/إغلاق المراكز مع تحقق شروط الأداة وحجمها ودقة السعر.
- `backend/exness_profiles.py`: ملفات اعتماد مشفرة منفصلة لحساب Demo وReal.
- `GET /exness/api/analyze`: جلب الشموع التاريخية وتحليلها مباشرةً دون إدخال JSON يدوياً.
- `docs/EXNESS_API_READONLY_SETUP_AR.md`: إعداد القراءة.
- `docs/EXNESS_DUAL_ACCOUNT_PROFILES_v1.33.1_AR.md`: إعداد حسابي Demo وReal.
- `docs/EXNESS_DEMO_TEST_RUNBOOK_v1.33.1_AR.md`: خطوات اختبار Demo دون مشاركة الأسرار.
- `docs/RELEASE_AUDIT_v1.33.1_AR.md`: حدود الإصدار والتدقيق.

## الأمان

- التداول الحقيقي اليدوي معطل افتراضيًا؛ تتوفر قراءة حالة العملية بعد ACK، لكن لم يكتمل استهلاك WebSocket transaction events ولا حساب الخسارة اليومية النهائي.
- ابدأ بمفتاح Trading Read-only وحساب Demo.
- لا تضع `EXN_PRIVATE_KEY` في APK أو الهاتف أو Git أو المحادثة؛ يُحفظ في أسرار Backend فقط.
- لا يتم استخدام Windows أو MT5 في مسار Exness API.
- لا تخلط بين Gateway الظاهر في DNS Widget وAccess Point الذي يرجعه اكتشاف الحساب.
- حافظ على `TSL_REQUIRE_AUTH=true` و`TSL_API_TOKEN` عند النشر العام.

## فحص الربط

- `GET /exness/api/status`: يتحقق من وجود إعدادات Backend فقط.
- `POST /exness/api/test-connection`: يوقّع طلب GET لاكتشاف Access Point ثم يقرأ بيانات الحساب من Exness.
- `GET /exness/api/analyze`: يجلب بيانات تاريخية ويمررها لمحرك التحليل؛ النتيجة ليست سعراً حياً ولا توصية مضمونة.
- بث ticks متاح كـBackend WebSocket proxy، لكن واجهة Android لم تعرض بثاً حياً متصلاً بعد.

راجع `docs/EXNESS_API_READONLY_SETUP_AR.md` قبل الإعداد. لا تضع أسراراً حقيقية في `.env.example`.

## الاختبارات

من مجلد `backend/`:

```bash
pip install -r requirements.txt
pytest -q
```

اختبارات النسخة تشمل محاكاة التوقيع والتحقق من المفاتيح وسلوك الواجهات، ولا تعني نجاح اتصال حي بحساب المستخدم.


## Exness API and gated live-order transport

Version 1.33.1 adds profile-aware Demo/Real ticks and a transaction-events WebSocket proxy. Correlated final transaction events update the correct account-scoped local journal. The Android UI does not yet consume this stream; automatic strategy-to-order execution remains disabled.


Quick start (Arabic): see `START_HERE_v1.33.3_AR.md` for backend setup, security settings, Paper session controls, and current Android limitations. The archive includes `.github/workflows/android-apk.yml`, which runs backend tests and builds a debug APK when the source tree is pushed to GitHub or the workflow is manually dispatched.


## Exness Auto Paper Execution v1.30.6

The Exness background monitor now calls `/exness/paper/auto-step` to analyze fresh Exness candles and manage simulated paper positions with duplicate prevention and daily risk limits. This endpoint never sends broker orders. See `docs/AUTO_PAPER_EXECUTION_v1.30.6_AR.md`.

## Exness Paper session controls v1.30.9

The Android dashboard lets the user set a per-session trade cap and session duration. Entry score is configurable from 50 to 100, with a recommended default of 90/100 across the app, background worker, and backend route. After a loss, the user can stop the session, pause one candle, or continue with half the simulated stake. The score is an internal heuristic ranking, not a calibrated win probability. Broker order execution remains disabled. See `docs/AUTO_PAPER_SESSION_CONTROLS_v1.30.9_AR.md`.


Release v1.33.1: Demo/Real transaction WebSocket streams are now profile-aware; finalized transaction events update the correct account-scoped local request journal. The tick stream now also selects the requested encrypted profile. Automatic strategy-to-order execution remains disabled; transaction event forwarding is available as a backend proxy, not yet consumed by the Android UI.


## v1.33.3 CI build
See `START_HERE_v1.33.3_AR.md`. GitHub Actions runs backend regression tests before building a debug APK and publishes an APK checksum. The workflow must be run in a GitHub repository; no APK is included in this source archive.


## v1.34.6 — background approval flow

The Android app now starts a foreground monitoring service after the user arms auto-live. The service polls the authenticated backend for pending trade candidates and posts an interactive notification with Approve/Reject actions. The backend auto-live cycle is approval-gated: it creates a 120-second candidate and does not submit an order. Approval must match the candidate ID and pass expiry, market-data, open-position, volume, and price-precision checks. The confirmation token is stored using Android EncryptedSharedPreferences.

Important: this build does not yet implement automatic scanning/ranking across every Exness instrument and timeframe; it still uses the selected instrument/timeframe. Android 15 places time limits on dataSync foreground services, and force-stop disables background execution until the app is launched again.

### v1.34.7 all-assets scanner
The optional Exness scanner reads the configured account's available instrument universe and rotates through it in bounded batches. For each instrument in a batch it compares the supported closed-candle timeframes (1m, 5m, 15m, 1h), then retains the strongest accepted signal in that batch. The scanner does not imply a simultaneous tick-by-tick comparison of every market: the batch size and polling interval trade off coverage time against Exness API rate limits. Set `LIVE_AUTO_SCAN_BATCH_SIZE` (1–8, default 4) and `LIVE_AUTO_POLL_SECONDS` (minimum 10 seconds, default 30) conservatively. Pending opportunities pause further scanning until accepted, rejected, or expired. Stocks and indices are excluded from execution because the current Exness order path does not support those categories. All orders still require an explicit, unexpired user approval and are revalidated before submission.
