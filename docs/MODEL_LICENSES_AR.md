# تراخيص نماذج المحركات النشطة

هذا الملف يسجل ترخيص **أوزان النماذج** كما هو معروض في بطاقات النماذج الرسمية عند المراجعة بتاريخ 15 ديسمبر 2026. ترخيص مكتبة التشغيل أو كود المستودع لا يحل محل ترخيص الأوزان. يجب إعادة التحقق من بطاقة النموذج والترخيص قبل تنزيل أوزان جديدة أو إعادة توزيعها أو تقديم خدمة تجارية.

| المحرك | النموذج | الترخيص المسجل | ملاحظة |
|---|---|---|---|
| chronos_bolt_tiny | Amazon Chronos-Bolt Tiny | Apache-2.0 | بطاقة النموذج الرسمية |
| chronos_2 | Amazon Chronos-2 | Apache-2.0 | بطاقة النموذج الرسمية |
| granite_ttm_r2 | IBM Granite TTM R2 | Apache-2.0 | بطاقة النموذج الرسمية |
| kronos_mini | NeoQuasar Kronos Mini | MIT | بطاقة النموذج الرسمية |
| toto_2_22m | Datadog Toto 2.0 22M | Apache-2.0 | بطاقة النموذج الرسمية |
| toto_2_4m | Datadog Toto 2.0 4M | Apache-2.0 | بطاقة النموذج الرسمية |
| tirex | NX-AI TiRex | NXAI Community License | راجع شروط الاستخدام التجاري وإعادة التوزيع؛ ليست Apache/MIT |
| sundial_base_128m | THUML Sundial Base 128M | Apache-2.0 | مستبعد من المجموعة المعتمدة (2026-12-16): لا ينتج توقعًا صالحًا من شموع حقيقية |
| flowstate_r1 | IBM Granite FlowState r1 | Apache-2.0 | بطاقة النموذج الرسمية |

## روابط بطاقات النماذج

- Chronos-Bolt Tiny: https://huggingface.co/amazon/chronos-bolt-tiny
- Chronos-2: https://huggingface.co/amazon/chronos-2
- Granite TTM R2: https://huggingface.co/ibm-granite/granite-timeseries-ttm-r2
- Kronos Mini: https://huggingface.co/NeoQuasar/Kronos-mini
- Toto 2.0 22M: https://huggingface.co/Datadog/Toto-2.0-22m
- Toto 2.0 4M: https://huggingface.co/Datadog/Toto-2.0-4m
- TiRex: https://huggingface.co/NX-AI/TiRex
- Sundial Base 128M: https://huggingface.co/thuml/sundial-base-128m

## سياسة الإصدار

1. لا يُفعّل نموذج في مجموعة الإنتاج إلا بعد تسجيل معرف checkpoint والترخيص ومصدر البطاقة.
2. أي تغيير في checkpoint يتطلب مراجعة الترخيص من جديد، حتى لو بقي اسم المحرك كما هو.
3. لا تُنسخ الأوزان إلى APK؛ مكانها خادم/تخزين النموذج.
4. سجل الحالة لا يعني أن الأوزان موجودة أو أن الاستدلال الحقيقي تم التحقق منه؛ يجب أن تظل حالة توفر الأوزان منفصلة عن حالة الترخيص.
