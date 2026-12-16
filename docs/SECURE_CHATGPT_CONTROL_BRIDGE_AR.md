# جسر التحكم الآمن للقراءة فقط عبر Cloudflare

هذا الجسر مخصص للتشخيص وقراءة حالة Trade Signal Lab فقط. لا يمنح تنفيذ أوامر shell أو تعديل الملفات أو إعدادات التداول أو إرسال الصفقات أو الوصول إلى بيانات حساب Real.

## الأدوات الأربع المسموحة

- `tsl_health`: حالة Backend.
- `tsl_supervisor_status`: ملخص منقح لحالة المشرف ومزودي AI والعقل المحلي.
- `tsl_local_ai_status`: جاهزية Local AI دون مسارات النماذج أو تفاصيل الذاكرة الخام.
- `tsl_recent_events`: أحداث النظام أو Demo فقط، بحد أقصى 50 سجلًا، دون payloads.

## الأسرار

1. أنشئ قيمة عشوائية مستقلة لا تقل عن 32 حرفًا، ويفضل 64 خانة hex باستخدام `openssl rand -hex 32`.
2. أضف القيمة نفسها إلى متغيرات بيئة Blitz باسم `TSL_CONTROL_TOKEN`.
3. أضف القيمة نفسها إلى Worker Secrets في Cloudflare باسم `TSL_CONTROL_TOKEN`.
4. إذا كان `TSL_REQUIRE_AUTH=true` في Backend، احتفظ أيضًا بـ `TSL_API_TOKEN` في Worker Secrets حتى يمررها Worker إلى Backend كـ Bearer Token.
5. لا تستخدم `TSL_API_TOKEN` أو `BLITZ_API_TOKEN` بديلًا عن `TSL_CONTROL_TOKEN`. ولا تضع أي سر في GitHub أو Query String أو المحادثة.

إذا غاب `TSL_CONTROL_TOKEN` أو كان أقصر من 32 حرفًا، يعيد الجسر 503 ويظل مغلقًا.

## حالة إعداد MCP الحالية

فحص Cloudflare في 2026-12-15 وجد أن `TSL_CONTROL_TOKEN` غير موجود ضمن أسرار Worker. لذلك تظل مسارات MCP مغلقة بأمان حتى يُضبط سر مستقل واحد على Blitz وCloudflare Worker. لا تعِد استخدام `TSL_API_TOKEN` أو `APP_CONFIG_TOKEN`، ولا تضع قيمة السر في Git أو APK أو المحادثات.

## عنوان الحافة العامة

عنوان Cloudflare Worker المنشور:

- `https://trade-signal-lab.maroahmed570.workers.dev`
- MCP: `https://trade-signal-lab.maroahmed570.workers.dev/blitz-mcp` أو `/mcp`

بعد نشر Worker والتحقق من `/__tsl/edge-health`، يستخدم Android عنوان Worker فقط. لا تغيّر `TSL_PUBLIC_EDGE_URL` في التطبيق قبل نجاح الفحص. أصل Blitz (`https://bakar.prod.page`) وقائمة السماح `bakar.prod.page` يظلان إعدادين في بيئة Worker على الخادم، ولا يوضعان في التطبيق. ويستخدم Backend `TSL_PUBLIC_EDGE_URL` و`TSL_PUBLIC_EDGE_ALLOWED_HOSTS` لفحص الحافة بشكل صادق.

إعداد عنوان الحافة في الكود لا يثبت أن upstream متصل. يجب أن يرجع `/__tsl/edge-health` الحالة `ok` و`upstream_ok=true` قبل إعلان اكتمال الربط. ولا يُفعّل `TSL_REQUIRE_EDGE_PROXY=true` إلا بعد ضبط نفس `TSL_EDGE_ORIGIN_SECRET` على Blitz وWorker والتحقق منهما؛ يظل مفتاح الحجب متوقفًا حتى ذلك الحين.

العنوانان يشيران إلى نفس قائمة الأدوات المحدودة:

- `https://trade-signal-lab.maroahmed570.workers.dev/blitz-mcp`
- `https://trade-signal-lab.maroahmed570.workers.dev/mcp`

المصادقة Bearer Token باستخدام قيمة `TSL_CONTROL_TOKEN`.

## النشر والتحقق

بعد اجتياز اختبارات GitHub، وإضافة السر في Blitz وCloudflare، انشر Worker من جذر المشروع باستخدام Wrangler أو مسار النشر المحمي الموجود بالمستودع. لا تنشر قبل ضبط السرّين؛ ستظل الواجهة الجديدة مغلقة حتى ذلك الوقت.

فحوص ما بعد النشر:
1. طلب دون Bearer يجب أن يرجع 401.
2. طلب بمفتاح `TSL_API_TOKEN` القديم بدل مفتاح التحكم يجب ألا يُقبل.
3. `tools/list` يجب أن يعرض الأدوات الأربع فقط.
4. `tsl_recent_events` مع `account_mode=real` يجب أن يُرفض.
5. استدعاء أداة مسموحة يجب أن يصل فقط إلى مسار Backend ثابت تحت `/__tsl/control`.
6. يجب ألا يحدث أي اتصال إلى `mcp.blitz.cloud` أو تمرير عام لرسالة MCP.

## ملاحظة عن ChatGPT

إتاحة خادم MCP مخصص داخل ChatGPT تعتمد على نوع مساحة العمل والعميل. لا تفترض أن حساب Free أو تطبيق Android يستطيع إضافة خادم MCP مخصص مباشرة. يمكن استخدام عنوان الجسر من عميل MCP خارجي يدعم Bearer Token، دون تعطيل المصادقة.

## حدود الصلاحيات

- لا أدوات كتابة أو تغيير إعدادات.
- لا shell ولا arbitrary URL ولا file/resource access.
- لا بيانات Real أو معرفات حساب أو بيانات اعتماد Exness.
- لا تغيير للمخاطر أو الأوزان أو الاستراتيجيات.
- لا تفعيل للتداول أو تجاوز للموافقة اليدوية.
