# إعداد CircleCI لمشروع Trade Signal Lab

## ما أُضيف

ملف .circleci/config.yml يشغّل أربع بوابات على main:

1. Backend regression: compileall + مجموعة pytest كاملة مع JUnit XML.
2. Python quality: Ruff critical gate وMypy للملفات الأمنية/الموجهات الجديدة؛ الفحص الشامل القديم advisory.
3. Cloudflare Worker security: اختبارات Node الرسمية الموجودة في المستودع.
4. Android validation: Kotlin unit tests + lintDebug + assembleDebug، مع حفظ تقارير الاختبار وAPK Debug كـ artifacts.

تستخدم الوظائف caches مبنية على checksums لملفات الاعتماديات وGradle، ولا يوجد نشر أو توقيع APK أو وصول إلى أسرار الإنتاج.

## التفعيل المطلوب مرة واحدة

1. افتح https://app.circleci.com/projects/project-dashboard/github/maro570/trade-signal-lab
2. إذا لم يكن المشروع متصلًا، اختر Set Up Project ثم استخدم الإعداد الموجود في المستودع (.circleci/config.yml).
3. فعّل البناء لفرع main.
4. افتح أول Pipeline وتأكد من ظهور الوظائف الأربع: backend-regression وpython-quality وcloudflare-worker-security وandroid-validation.
5. راجع أول نتيجة؛ قد تحتاج صورة Android إلى تنزيل API 35 وGradle dependencies في التشغيل البارد.

## حدود الأمان

- هذا المسار لا يبني APK موقّعًا؛ APK الناتج Debug للاختبار فقط ولا يصلح تحديثًا فوق التطبيق المثبت.
- لا تضف keystore أو Exness tokens أو API keys إلى CircleCI config. أي أسرار نشر لاحقة توضع في Context/Environment محمية ويجب مراجعتها قبل استخدامها.
- لا يوجد اتصال CircleCI API في جلسة ChatGPT الحالية، لذلك أُضيف ملف الإعداد فقط ولم أستطع تفعيل المشروع أو تأكيد أول Pipeline من لوحة CircleCI.
- لا تستبدل بوابات GitHub الحالية أو تحذفها قبل أن ينجح CircleCI على main ويثبت أن كل الوظائف الأربع تعمل.
