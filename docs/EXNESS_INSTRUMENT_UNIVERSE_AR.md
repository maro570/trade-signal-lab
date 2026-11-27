# تدقيق أدوات Exness Trader API حسب الحساب

## ما الذي يفعله التدقيق

المسار `GET /exness/accounts/{demo|real}/universe` يقرأ الحساب المحدد، ثم قائمة الأدوات التي يعيدها Exness لذلك الحساب، ويطلب شروط كل أداة بالتتابع. النتيجة تصنف كل رمز وتعرض الحقول التي أعادها الوسيط، وتوضح أسباب الاستبعاد. النتيجة محفوظة مؤقتًا 15 دقيقة؛ استخدم `?refresh=true` لإعادة الفحص. ولطلب اختبار الشموع التاريخية لكل رمز مؤهل أضف `?refresh=true&probe_historical_data=true`؛ هذا يرسل طلب M1 محدودًا لكل رمز غير مستبعد رسميًا، وقد يستهلك حصة API أكبر.

## حدود دعم API المؤكدة

وفق وثائق Exness الحالية، **الأسهم والمؤشرات غير مدعومة في Trading API الحالية لا لبيانات السوق ولا للتداول**. قد تظهر صفقات فُتحت يدويًا من Terminal في سجل الحساب، لكن هذا لا يجعل الأداة قابلة للاستعلام أو التنفيذ عبر API. قائمة `/instruments` تعيد أسماء الأدوات فقط؛ شروط الأداة هي المصدر الرسمي للفئة والوصف وقواعد الحجم والدقة ووضع التداول والجلسات وأنواع الأوامر والعمولات.

أما Forex وCommodities/Metals/Energies وCryptocurrencies فلا يُفترض دعم كل رمز تلقائيًا. القائمة تختلف حسب حساب التداول والمنطقة، ويجب التحقق من شروط الرمز الفعلية. تصنيف الاسم وحده يعطي فئة مرشحة فقط، وليس دليل دعم.

## معنى حقول النتيجة

- `category`: فئة مستمدة من `category` داخل شروط Exness متى توفرت؛ وإلا يكون تصنيفًا مرشحًا من شكل الرمز ولا يثبت دعم الوسيط. تم ترتيب المعادن والطاقة والعملات الرقمية والمؤشرات قبل نمط أزواج الفوركس لتجنب تصنيف `XAUUSD` كزوج عملات.
- `trade_supported_by_conditions`: الشروط الأساسية موجودة، ووضع تداول الأداة enabled، وفئتها ليست من الفئات المستبعدة رسميًا، وحالة الحساب ليست close-only أو disabled. هذا **ليس تصريحًا بالتنفيذ**.
- `historical_data_supported`: تظل `null` افتراضيًا. عند تفعيل `probe_historical_data=true` تصبح `true` فقط إذا أعاد طلب M1 شمعة واحدة على الأقل؛ الاستجابة الفارغة لا تثبت عدم الدعم النهائي.
- `market_data_supported`: تظل `null` لأن اختبار الشموع التاريخية لا يثبت بث ticks الحي عبر WebSocket.
- `execution_eligible`: تظل `false` في هذا التدقيق؛ لا يرسل المسار أي أوامر.
- تُحفظ أيضًا خصائص `calc_mode`, `exec_mode`, `margin_percent`, `order_types`, `filling_modes`, `trade_sessions`, `swap_*` و`commission_settings` عندما يعيدها Exness.

## المسار الحالي والقيود

- المسار للقراءة فقط ولا يرسل أوامر.
- يتم طلب شروط الرموز بالتتابع لتجنب burst متزامن على API. إذا أعاد Exness HTTP 429 يتوقف التدقيق فورًا، وتُعلّم بقية الرموز بأنها مؤجلة بدل مواصلة الضغط على API؛ تعرض النتيجة `audit_complete=false` و`rate_limited=true`.
- فشل قراءة شروط رمز لا يحوله إلى رمز مدعوم؛ يسجل كـ `instrument_conditions_unavailable`.
- يلزم اختبار بيانات تاريخية وبيانات لحظية لكل رمز على حدة قبل إعلان دعم السوق.
- يلزم preflight لكل رمز وحساب قبل أي تنفيذ، بما في ذلك السعر الحي، الجلسة، الهامش، نوع التنفيذ، SL/TP وحدود الحجم. دورة auto-live ما زالت fail-closed ولا تفتح صفقات.
- يتم تسجيل `account.trade_mode` و`account.account_status`؛ الحساب `close_only` أو `trading_disabled` يمنع اعتبار أي أداة صالحة لفتح صفقات.

## مرجع Exness

- Exness API Help Center: https://get.exness.help/hc/en-us/articles/27866287512476-Exness-API
- Trading API instrument support: https://www.exness-api.com/trading/get-started
- Instrument conditions schema: https://www.exness-api.com/reference/trading/get-instrument-condition
- Account details schema: https://www.exness-api.com/reference/trading/get-account-details
- Candle history schema and history limits: https://www.exness-api.com/reference/get-candle-history
- Trading API overview: https://www.exness-api.com/trading/get-started
- Get available instrument list: https://www.exness-api.com/reference/trading/get-available-instrument-list
- Available trading instruments: https://get.exness.help/hc/en-us/articles/360010646760-Available-trading-instruments
