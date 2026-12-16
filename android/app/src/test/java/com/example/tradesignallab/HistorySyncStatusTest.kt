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
        assertTrue(blocked.contains("تعذر الاتصال بحساب Exness"))
        assertFalse(blocked.contains("Gateway"))
        assertFalse(blocked.contains("blocked_gateway_update_required"))

        val realComplete = localizedHistoryStatus("real", "completed", pages = 1, items = 30)
        assertTrue(realComplete.contains("قراءة فقط؛ لا أوامر"))
    }

    @Test
    fun unknownStatusDoesNotLeakRawStatusCode() {
        val label = localizedHistoryStatus("demo", "unexpected_internal_code")
        assertFalse(label.contains("unexpected_internal_code"))
        assertEquals("حالة سجل الحساب التجريبي غير متاحة حاليًا. راجع حالة الخادم.", label)
    }

    @Test
    fun realFailureMessageIsHumanReadableAndAccountScoped() {
        assertEquals(
            "تعذر تحديث سجل الحساب الحقيقي. تحقق من اتصال الخادم وبيانات Exness ثم أعد المحاولة.",
            localizedHistoryFailure("real")
        )
    }

    @Test
    fun emptyDemoHistoryIsShownAsNormalNotAnError() {
        val status = historyStatusCode("no_history_yet", "completed", "", "demo")
        assertEquals("no_history_yet", status)
        val label = localizedHistoryStatus("demo", status)
        assertTrue(label.contains("حالة طبيعية وليست خطأ"))
    }

    @Test
    fun nonClosedHistoryIsDistinctAndUpstreamFailuresStayFailures() {
        assertEquals("history_without_closed_trades",
            historyStatusCode("history_without_closed_trades", "completed", "", "demo"))
        assertEquals("rate_limited", historyStatusCode("", "rate_limited", "in_progress", "demo"))
        assertEquals("unavailable_or_limits_not_published",
            historyStatusCode("", "unavailable_or_limits_not_published", "", "demo"))
    }
}
