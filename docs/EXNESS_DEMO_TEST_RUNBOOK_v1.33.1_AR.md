# دليل اختبار Exness Demo — Trade Signal Lab v1.33.1

## قبل إرسال أي بيانات اعتماد

**لا ترسل API Key أو Private Signing Key أو APP_CONFIG_TOKEN في محادثة ChatGPT أو رسائل أو لقطات شاشة.** حذف المفتاح بعد التجربة لا يضمن محو نسخه من سجل المحادثة. أدخل بيانات Demo في شاشة إعداد Exness داخل التطبيق، أو في قناة أسرار الخادم عبر HTTPS فقط. لا تستخدم مفتاح Real لهذا الاختبار.

## تجهيز Backend

1. استخدم خادمًا تملكه وتتحكم فيه مع HTTPS وتخزين دائم.
2. أنشئ `APP_CONFIG_TOKEN` عشوائيًا قويًا بطول 32 حرفًا على الأقل، واحفظه على الخادم فقط.
3. اضبط `TSL_REQUIRE_AUTH=true` و`TSL_API_TOKEN` عشوائيًا قويًا.
4. أبقِ `LIVE_TRADING_DEMO_ENABLED=false` و`LIVE_TRADING_REAL_ENABLED=false` و`LIVE_TRADING_ENABLED=false`.
5. احتفظ بملف `backend/.env` و`TSL_LIVE_JOURNAL_PATH` على تخزين دائم وصلاحيات وصول مقيدة.
6. لا تنشر API أو WebSocket دون HTTPS وBearer authentication.

## إضافة مفتاح Demo بأمان

1. أنشئ مفتاحًا مخصصًا لحساب Demo فقط من Exness.
2. استخدم Trading Full فقط إذا كان الاختبار يتضمن فتح/إغلاق صفقة Demo؛ أما فحص الاتصال والشموع فيكفيه Read-only.
3. أدخل API Key وPrivate Signing Key وAccount ID وGateway في شاشة إعداد Demo داخل التطبيق، مع رمز إدارة الخادم. لا تلصق أيًا منها في هذه المحادثة.
4. اختبر `POST /exness/accounts/demo/test-connection`. هذا يثبت قراءة الحساب وتطابق رقم الحساب، لكنه **لا يثبت صلاحية Trading Full**.
5. اختبر `GET /exness/accounts/demo/preflight?instrument=EURUSD` لأداة متاحة في حسابك. لا يرسل أوامر.
6. اختبر قراءة الشموع والتحليل وبيانات الحساب من Demo فقط. لا ترسل أمرًا قبل اكتمال مراجعة دورة تنفيذ Demo المستقلة في القسم التالي.

## اختبار بث الأحداث

- الأسعار: `/exness/api/stream/ticks/EURUSD?account_mode=demo`
- أحداث الحساب والمعاملات: `/exness/api/stream/events?account_mode=demo`
- بعد الاشتراك في `transactions` يجب استقبال `trading_state_snapshot` ثم أحداث `transaction_event`. الحدث النهائي تغيير جزئي وليس Snapshot كاملًا.
- بعد أي انقطاع: أعد الاشتراك، استقبل Snapshot جديدًا، وطابق المراكز والأوامر المفتوحة قبل متابعة أي قرار. لا تعاود إرسال طلب مجهول النتيجة.

## اختبار أمر Demo — لا تنفذه إلا بعد مراجعة يدوية

مسار فتح المركز موجود لكنه مقفل افتراضيًا. لا تفعّل `LIVE_TRADING_DEMO_ENABLED` إلا بعد مراجعة شروط الأداة والهامش وحجم 0.01 أو الحد الأدنى الذي يسمح به الوسيط، وتحديد SL/TP صالحين وفق سعر السوق الحالي ودقة الأداة. استخدم مفتاح Demo فقط، وراقب ACK ثم `transaction_event` أو `GET /exness/live/operations/{operation_id}` حتى `confirmed` أو `rejected` أو `failed`. بعد التأكيد، أغلق المركز التجريبي وتحقق من نتيجة الإغلاق النهائية ومن Snapshot المراكز.

لا يوجد في هذا الإصدار تشغيل آلي حقيقي متصل بمحرك الإشارات. بث الأحداث الآن Backend proxy؛ واجهة Android لا تستهلكه بعد. لا تفعّل التداول الحقيقي أو الآلي اعتمادًا على هذا الدليل وحده.

## التحقق البرمجي

من مجلد `backend/`:

```bash
pip install -r requirements.txt
pytest -q
```

نجاح الاختبارات المحلية لا يثبت الاتصال الفعلي أو نجاح صلاحيات المفتاح أو تنفيذ أمر لدى Exness.
