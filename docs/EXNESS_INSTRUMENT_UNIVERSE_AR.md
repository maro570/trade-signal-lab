# تدقيق أدوات Exness Trader API حسب الحساب

## ما الذي يفعله التدقيق

المسار `GET /exness/accounts/{demo|real}/universe` يقرأ الحساب المحدد، ثم قائمة الأدوات التي يعيدها Exness لذلك الحساب، ويطلب شروط كل أداة بالتتابع. النتيجة تصنف كل رمز وتعرض الحقول التي أعادها الوسيط، وتوضح أسباب الاستبعاد. النتيجة محفوظة مؤقتًا 15 دقيقة؛ استخدم `?refresh=true` لإعادة الفحص.

## حدود دعم API المؤكدة

وفق وثائق Exness الحالية، **الأسهم والمؤشرات غير مدعومة في Trading API الحالية لا لبيانات السوق ولا للتداول**. قد تظهر بعض الرموز في سجل الصفقات إذا فتحت يدويًا من Terminal، لكن هذا لا يجعلها قابلة للاستعلام أو التنفيذ عبر API.

أما Forex وCommodities/Metals/Energies وCryptocurrencies فلا يُفترض دعم كل رمز تلقائيًا. القائمة تختلف حسب حساب التداول والمنطقة، ويجب التحقق من شروط الرمز الفعلية. تصنيف الاسم وحده يعطي فئة مرشحة فقط، وليس دليل دعم.

## معنى حقول النتيجة

- `category`: فئة مستمدة من بيانات شروط Exness متى توفرت؛ وإلا تكون تخمينًا معلّمًا بوضوح.
- `trade_supported_by_conditions`: الشروط الأساسية موجودة، ووضع التداول enabled، والفئة ليست من الفئات المستبعدة رسميًا. هذا **ليس تصريحًا بالتنفيذ**.
- `market_data_supported` و`historical_data_supported`: تظل `null` حتى ينجح طلب بيانات فعلي؛ وجود الرمز في القائمة أو نجاح قراءة الشروط لا يثبت توافر الشموع أو ticks.
- `execution_eligible`: تظل `false` في هذا التدقيق؛ لا يرسل المسار أي أوامر.

## المسار الحالي والقيود

- المسار للقراءة فقط ولا يرسل أوامر.
- يتم طلب شروط الرموز بالتتابع لتجنب burst متزامن على API.
- فشل قراءة شروط رمز لا يحوله إلى رمز مدعوم؛ يسجل كـ `instrument_conditions_unavailable`.
- يلزم اختبار بيانات تاريخية وبيانات لحظية لكل رمز على حدة قبل إعلان دعم السوق.
- يلزم preflight لكل رمز وحساب قبل أي تنفيذ، إضافة إلى استكمال دمج المحركات الثمانية والتحقق من المخاطر. دورة auto-live ما زالت fail-closed ولا تفتح صفقات.

## مرجع Exness

- Exness API Help Center: https://get.exness.help/hc/en-us/articles/27866287512476-Exness-API
- Trading API overview: https://www.exness-api.com/trading/get-started
- Get available instrument list: https://www.exness-api.com/reference/trading/get-available-instrument-list
- Available trading instruments: https://get.exness.help/hc/en-us/articles/360010646760-Available-trading-instruments
