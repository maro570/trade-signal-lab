package com.example.tradesignallab

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class HistorySyncStatusTest {
    @Test
    fun mapsKnownStatusesToArabicInsteadOfRawBackendCodes() {
        val completed = localizedHistoryStatus("demo", "completed", pages = 2, items = 30, dealsStored = 30)
        assertTrue(completed.contains("اكتملت قراءة نافذة Exness"))
        assertFalse(completed.contains("completed"))

        val blocked = localizedHistoryStatus("real", "blocked_gateway_update_required")
        assertTrue(blocked.contains("تحديث Exness Gateway"))
        assertFalse(blocked.contains("blocked_gateway_update_required"))

        val realComplete = localizedHistoryStatus("real", "completed", pages = 1, items = 30)
        assertTrue(realComplete.contains("قراءة فقط؛ لا أوامر"))
    }

    @Test
    fun unknownStatusDoesNotLeakRawStatusCode() {
        val label = localizedHistoryStatus("demo", "unexpected_internal_code")
        assertFalse(label.contains("unexpected_internal_code"))
        assertEquals("حالة سجل Demo غير متاحة حاليًا. راجع حالة الخادم.", label)
    }

    @Test
    fun realFailureMessageIsHumanReadableAndAccountScoped() {
        assertEquals(
            "تعذر تحديث سجل Real. تحقق من اتصال الخادم وبيانات Exness ثم أعد المحاولة.",
            localizedHistoryFailure("real")
        )
    }
}
