package com.example.tradesignallab

internal fun localizedHistoryStatus(
    accountMode: String,
    status: String,
    pages: Int = 0,
    items: Int = 0,
    outcomesImported: Int = 0,
    outcomesSkipped: Int = 0,
    dealsStored: Int = 0,
): String {
    val account = if (accountMode == "real") "Real" else "Demo"
    val readOnlyNote = if (accountMode == "real") " • قراءة فقط؛ لا أوامر." else ""
    return when (status) {
        "completed" ->
            "اكتملت قراءة نافذة Exness المنشورة لـ $account • $pages صفحات • $items أحداث • $dealsStored محفوظة • $outcomesImported نتائج مؤهلة للتعلم • $outcomesSkipped مؤجلة.$readOnlyNote"
        "in_progress" ->
            "مزامنة سجل $account مستمرة • $pages صفحات في هذه الدفعة • $items أحداث مقروءة.$readOnlyNote"
        "not_started" ->
            "لم تبدأ مزامنة سجل $account بعد • $dealsStored حدث محفوظ."
        "disabled" ->
            "مزامنة سجل $account متوقفة من إعدادات الخادم."
        "skipped_no_demo_profile", "skipped_no_real_profile" ->
            "حساب $account غير مربوط بعد."
        "blocked_gateway_update_required" ->
            "مزامنة $account متوقفة حتى تحديث Exness Gateway."
        "rate_limited" ->
            "تم تأجيل مزامنة $account بسبب حد طلبات Exness. أعد المحاولة لاحقًا."
        "unavailable_or_limits_not_published" ->
            "حدود سجل Exness غير متاحة حاليًا؛ لم يتم تجاوزها."
        else ->
            "حالة سجل $account غير متاحة حاليًا. راجع حالة الخادم."
    }
}

internal fun localizedHistoryFailure(accountMode: String): String {
    val account = if (accountMode == "real") "Real" else "Demo"
    return "تعذر تحديث سجل $account. تحقق من اتصال الخادم وبيانات Exness ثم أعد المحاولة."
}
