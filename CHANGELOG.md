## مزودا AI إضافيان: Fortytwo وDeepSeek
- الإبقاء على Gemini وGroqCloud وCloudflare Workers AI وZ.AI كمزودين أساسيين دون استبدال.
- إضافة DeepSeek API المباشر باستخدام `deepseek-flash`؛ مدفوع، ويتطلب موافقة مستقلة وسقفي طلبات/رموز يوميين موجبين قبل السماح بالتوجيه.
- إضافة Fortytwo باستخدام نموذج `deepseek/deepseek-v4.1-flash-1017:free`؛ مراجعة فنية فقط مع قائمة حقول تقنية منزوعة الهوية، ولا يُسمح بالمحادثة أو الإشراف التشغيلي.
- تطبيق حدود Fortytwo المحلية المحافظة للطلبات والرموز، مع عرض عدادات نافذة الدقيقة/الساعة في حالة المزود.
- استبعاد DeepSeek وFortytwo من المحادثة وسجلات الإشراف التشغيلي؛ Fortytwo مستبعد من تاريخ Demo، بينما DeepSeek يمكنه مراجعة ملخص Demo المجمع فقط بعد موافقة خصوصية منفصلة وإزالة المعرفات والسجلات الخام.
- إضافة اختبارات لبوابات الخصوصية والفوترة، وفلترة بيانات Fortytwo، والحدود المتحركة، ونماذج طلبات API.
- جميع مزودي AI استشاريون فقط؛ لا يملكون صلاحية تنفيذ أوامر أو تغيير إعدادات أو تفعيل Real.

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
