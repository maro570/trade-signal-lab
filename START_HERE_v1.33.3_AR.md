# بدء تشغيل Trade Signal Lab v1.33.3

## التحديث
- Android versionName: `1.33.3`، versionCode: `68`.
- خط CI يشغّل اختبارات Backend أولاً، ثم يبني APK Debug على GitHub Actions باستخدام JDK 17 وAndroid SDK 35 وGradle 8.9.
- يتضمن فحصًا لمنع الملفات السرية المتعقبة، وفحص وجود APK، وإنشاء SHA-256.

## الحالة الفعلية في بيئة العمل هذه
- اختبارات Backend شُغّلت محليًا: 244 passed.
- لم يُبنَ APK محليًا: لا يوجد Android SDK أو Gradle مثبتان، كما أن DNS/الاتصال الخارجي غير متاح لتنزيلهما.
- لم أتمكن من تشغيل GitHub Actions لأن حساب GitHub المتصل لا يعرض أي مستودعات متاحة.
- يلزم رفع هذا الأرشيف إلى مستودع GitHub تملكه ثم تشغيل workflow باسم `Trade Signal Lab CI + Android APK` من Actions. بعد نجاحه سيظهر Artifact للـAPK وبصمته.

## قيود التداول
- Demo/Real profiles منفصلان؛ لا تضع مفاتيح Exness في Git أو APK أو المحادثة.
- لا يوجد تحقق اتصال حي بحساب Exness في هذه البيئة.
- Android لم يكتمل بعد استهلاكه transaction events ومصالحة snapshot بعد إعادة الاتصال.
- التداول الآلي الحقيقي غير مكتمل ومغلق؛ Paper simulation لا يرسل أوامر وسيط.
