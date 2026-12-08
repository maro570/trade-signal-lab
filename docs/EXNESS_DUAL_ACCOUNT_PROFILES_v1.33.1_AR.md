# ملفات حساب Exness المتعددة — v1.33.1

## لماذا ملفان؟
Exness Trader API يربط مفتاح Trading Full بحساب تداول واحد فقط. لذلك لا تستخدم مفتاحًا واحدًا على أنه مفتاح Full للحسابين. أنشئ مفتاح Full لكل حساب تريد تنفيذ أوامر عليه. يمكن استخدام Read-only لقراءة عدة حسابات ضمن حدود Exness.

## تخزين الأسرار
- Endpoint الإعداد يطلب `X-Admin-Token` المطابق لـ`APP_CONFIG_TOKEN`.
- بيانات Demo وReal تحفظ في سجل مشفر مستقل داخل `EXN_PROFILES_ENCRYPTED` في `backend/.env`.
- يستخدم التشفير مفتاحًا مشتقًا من `APP_CONFIG_TOKEN`؛ فقدان هذا الرمز يعني عدم القدرة على فك الملفات المحفوظة.
- API لا يعيد المفتاح الخاص أو المفتاح العام كاملًا؛ يعيد آخر أربعة أرقام من Account ID فقط.
- احفظ `.env` على persistent disk، واضبط صلاحياته `0600`.

## اختبار كل ملف
بعد حفظ الملف، نفّذ `POST /exness/accounts/demo/test-connection` أو `POST /exness/accounts/real/test-connection`. الاختبار يكتشف Access Point من Gateway ويقرأ الحساب، ثم يقارن Account ID العائد بالرقم المحفوظ. لا يرسل أي أمر.

**تنبيه:** API account details لا يعلن في schema المستخدم هنا حقلًا موثوقًا يصنف الحساب Demo/Real. تسمية الملف يختارها المستخدم؛ لذلك لا بد من التحقق اليدوي من Account ID في Exness قبل الحفظ.

## فصل التداول اليدوي
- `LIVE_TRADING_DEMO_ENABLED=false`
- `LIVE_TRADING_REAL_ENABLED=false`
- عند تمرير `account_mode=demo` لا ينظر الخادم إلا إلى بوابة Demo.
- عند تمرير `account_mode=real` لا ينظر الخادم إلا إلى بوابة Real.
- لا تستخدم `LIVE_TRADING_ENABLED` القديمة لتجاوز بوابات الحسابين.

هذه البوابات لا تجعل النظام جاهزًا للتداول الآلي؛ بل تسمح لاحقًا باختبارات تنفيذ يدوية مستقلة بعد استكمال جميع متطلبات السلامة. لا تفعّلها في الإنتاج الآن.

## مراجع Exness
- [API Key & Host Setup](https://www.exness-api.com/authentication/api-key-and-host-setup)
- [Access Point Discovery](https://www.exness-api.com/documentation/access-point-host-discovery)
- [Get Account Details](https://www.exness-api.com/reference/get-account-details)
- [Place First Trade](https://www.exness-api.com/trading/get-started/place-first-trade)
- [Runtime Semantics and Recovery](https://www.exness-api.com/trading/guides/runtime-semantics)

## أحداث الحساب والصفقات — v1.33.1
- بث ticks يقرأ ملف الاعتماد المحدد عبر `account_mode=demo|real`.
- بث المعاملات: `/exness/api/stream/events?account_mode=demo|real` ويشترك في `transactions`.
- عند وصول `transaction_event` نهائي، يتم تحديث الطلب المحلي المطابق بواسطة `client_request_id` مع نطاق منفصل لكل حساب.
- الحدث يمثل تغييرات الصفقة فقط، وليس Snapshot كاملًا. بعد الانقطاع أعد الاشتراك وخذ Snapshot جديدًا ثم طابق المراكز والأوامر قبل أي استئناف.
- واجهة Android تفتح بث الأحداث عبر `openExnessEventsStream` وتعرض حالة الاتصال/آخر حدث، وتحدّث ملخص الحساب من `account_state_event`.
- Backend يشترك في `transactions` لمزامنة Snapshot والنتائج النهائية، وفي `account_state` لتحديث الرصيد وحقوق الملكية والهامش بصورة دورية، ويطابق أحداث التداول مع `client_request_id`.
- عرض الحدث في Android ليس بديلًا عن مصالحة Snapshot. بعد الانقطاع يجب استعادة Snapshot ومقارنة المراكز والأوامر قبل أي استئناف.
- رغم وجود استهلاك البث ومسارات الأوامر، لا يعتبر الإصدار جاهزًا للتداول الآلي؛ إذ لا يزال دمج المحركات الثمانية مع التنفيذ ومعايرتها على بيانات Exness وتكاليف التنفيذ غير معتمد.
