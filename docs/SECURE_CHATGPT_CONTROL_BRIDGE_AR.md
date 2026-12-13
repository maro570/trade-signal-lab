# ربط ChatGPT بخادم Trade Signal Lab عبر Cloudflare MCP

هذه الطبقة مخصصة للوصول التشخيصي للقراءة فقط من ChatGPT، بما في ذلك تطبيق الهاتف. لا تمنح Terminal أو تنفيذ أوامر shell أو تعديل الملفات أو إعدادات التداول أو إرسال الصفقات.

## الأدوات المتاحة

- `tsl_health`: فحص حالة Backend.
- `tsl_supervisor_status`: حالة المشرف ومزودي AI والعقل المحلي، بعد تنقية الحقول.
- `tsl_local_ai_status`: جاهزية Local AI دون مسارات الملفات أو تفاصيل الذاكرة الخام.
- `tsl_recent_events`: أحدث أحداث النظام أو Demo فقط، بحد أقصى 50 حدثًا. لا يقبل Real.

## الأسرار المطلوبة

1. أنشئ رمزًا عشوائيًا مستقلًا بطول 64 خانة hex مثلًا باستخدام `openssl rand -hex 32`.
2. أضف الرمز نفسه كمتغير بيئة في Blitz باسم `TSL_CONTROL_TOKEN`.
3. أضف الرمز نفسه كـ Worker Secret في Cloudflare باسم `TSL_CONTROL_TOKEN`.
4. إذا كان `TSL_REQUIRE_AUTH=true` على Backend، أضف أيضًا نسخة من `TSL_API_TOKEN` إلى Worker Secrets في Cloudflare بالاسم نفسه. لا تضف هذا السر إذا لم يكن مطلوبًا.
5. لا تنسخ `APP_CONFIG_TOKEN` إلى Cloudflare؛ هذه الطبقة تستخدم رمز تحكم مستقلًا.

لا ترسل أيًا من هذه الرموز داخل المحادثة أو تضعها في GitHub أو في عنوان URL أو Query String.

## النشر

بعد ضبط الأسرار في Cloudflare وBlitz، انشر Worker من جذر المشروع:

```bash
npx wrangler deploy
```

يجب أن يبقى اسم Worker هو `trade-signal-lab`، وأن يبقى أصل Blitz مضبوطًا على العنوان الحالي في `cloudflare/worker.js`.

## عنوان MCP

```
https://trade-signal-lab.maroahmed570.workers.dev/mcp
```

في ChatGPT، أضف هذا العنوان كخادم MCP مخصص مع مصادقة Bearer Token، واستخدم قيمة `TSL_CONTROL_TOKEN` التي أنشأتها. بعد إضافة الاتصال مرة واحدة، استخدم أدوات Trade Signal Lab من ChatGPT على الهاتف إذا كان عميل ChatGPT يعرض هذا التطبيق/الاتصال.

إذا كانت واجهة إضافة التطبيقات في حساب ChatGPT لا تدعم Bearer Token لخادم MCP مخصص، فلا تعطل المصادقة لتجاوز ذلك؛ اترك الخادم محميًا واستخدم واجهة REST المحمية إلى أن يتوفر نوع مصادقة مدعوم.

## الحماية

- Worker لا يقبل إلا أسماء الأدوات الأربعة المعرفة في القائمة الثابتة.
- كل طلب خلفي يذهب إلى مسار ثابت على أصل Blitz؛ لا توجد إمكانية تمرير URL أو مسار عشوائي.
- Backend يتحقق من `TSL_CONTROL_TOKEN` بصورة مستقلة.
- عند تفعيل مصادقة API العامة، يمرر Worker `TSL_API_TOKEN` من Secret إلى Backend.
- لا تُعرض مفاتيح مزودي AI أو مفاتيح Exness أو معرفات الحسابات.
- أحداث Real محظورة من واجهة MCP.
- لا يوجد تنفيذ أوامر أو تغييرات إعدادات أو تداول أو صلاحية تفعيل Real.
- لا تُسجل الرموز السرية في سجلات Worker أو Backend.

## الفحوص

```bash
node --input-type=module --check < cloudflare/worker.js
node --test cloudflare/worker.test.mjs
cd backend && python -m pytest -q test_control_bridge.py
```
