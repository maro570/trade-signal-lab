# Trade Signal Lab — Exness only

مشروع Android + FastAPI لتحليل بيانات السوق من **Exness Trader API** وتنفيذ أوامر Exness عبر مسار حي محمي. لا يوجد دعم تنفيذي لأي وسيط آخر أو Paper Trading أو MT5.

## النطاق المعتمد

- الوسيط الوحيد: Exness.
- الحسابات: Exness Demo وExness Real عبر ملفات اعتماد منفصلة ومشفرة.
- الفريمات: 1m و5m و15m و1h.
- المحركات المعتمدة: Chronos Bolt Tiny، Chronos-2، Granite TTM R2، Kronos Mini، Toto 2.0-22M، Toto 2.0-4M، TiRex، Sundial Base 128M.
- التنفيذ الحقيقي يظل مغلقًا افتراضيًا، ويتطلب إعدادات خادم صريحة وتفعيلًا يدويًا وحدود مخاطرة وإيقاف طوارئ.
- لا يُسمح بتشغيل التداول الآلي قبل ربط المحركات الثمانية فعليًا بدورة القرار واعتماد مخرجاتها. يوجد قفل fail-closed باسم `LIVE_AUTO_ENGINE_ENSEMBLE_READY`.

## الحالة التقنية الحالية

- `backend/exness_api.py`: اتصال Exness الموقّع لقراءة الحساب والشموع وبيانات السوق.
- `backend/exness_live.py`: نقل أوامر Exness الحية مع تحقق الحجم والسعر والمفاتيح الفريدة.
- `backend/auto_live.py` و`backend/main.py`: حالة محرك التداول الآلي، حدود المخاطر، متابعة الأوامر والإيقاف.
- `backend/TSL_PREPARE_EIGHT_ENGINES.py`: ملف تحقق غير هدّام من وجود بيئات المحركات والحزم والأوزان. لا ينزّل أو يثبت أو يحذف أو ينفذ inference.
- مسارات Paper وMT5 التنفيذية القديمة أزيلت من الخادم وعميل Android.

**قيد مهم:** مسار القرار الآلي الحالي لا يزال يستخدم تحليل المؤشرات/القواعد؛ ربط المحركات الثمانية كـ ensemble داخل قرار التداول لم يكتمل بعد. لذلك يمنع القفل أعلاه إرسال أوامر آلية حتى يكتمل ذلك الربط. لا تغيّر القفل إلى true لمجرد أن ملفات الأوزان موجودة.

## تجهيز المحركات على Blitz

بعد نشر المستودع على Blitz، نفّذ مرة واحدة:

```bash
python /app/backend/TSL_PREPARE_EIGHT_ENGINES.py
```

التقرير النصي وJSON يُكتبان في:

```
/app/data/tsl-ml-runtime/engine-state/
```

الملف يتحقق من وجود ملفات البيئة والأوزان والحزم فقط؛ لا يثبت جاهزية الدقة التنبؤية أو الربحية.

## أبحاث وضبط المحركات

اقرأ [خطة جاهزية Exness والمحركات الثمانية](docs/EXNESS_EIGHT_ENGINE_LIVE_READINESS_AR.md). لا توجد إعدادات عامة تضمن الربح. يلزم ضبط زمني walk-forward، معايرة منفصلة، واحتساب السبريد والعمولة والانزلاق قبل اعتماد أوزان المحركات أو عتبات الدخول.

## البناء والنشر

- Android project: `android/`
- Backend project: `backend/`
- Blitz build workflow: `.github/workflows/blitz-cloud.yml`
- لا تعتبر تغييرات GitHub منشورة على Blitz حتى يكتمل بناء Blitz بنجاح.
