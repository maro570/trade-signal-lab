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


    @Test
    fun emptyDemoHistoryIsShownAsNormalNotAnError() {
        val snapshot = org.json.JSONObject("""{"history_state":"no_history_yet","status":"completed"}""")
        assertEquals("no_history_yet", historyStatusCode(snapshot, "demo"))
        val label = localizedHistoryStatus("demo", historyStatusCode(snapshot, "demo"))
        assertTrue(label.contains("حالة طبيعية وليست خطأ"))
    }

    @Test
    fun nonClosedHistoryIsDistinctAndUpstreamFailuresStayFailures() {
        val noClosed = org.json.JSONObject("""{"history_state":"history_without_closed_trades","deals_stored":4}""")
        assertEquals("history_without_closed_trades", historyStatusCode(noClosed, "demo"))
        val rateLimited = org.json.JSONObject("""{"status":"rate_limited","sync_state":{"status":"in_progress"}}""")
        assertEquals("rate_limited", historyStatusCode(rateLimited, "demo"))
        val unavailable = org.json.JSONObject("""{"status":"unavailable_or_limits_not_published"}""")
        assertEquals("unavailable_or_limits_not_published", historyStatusCode(unavailable, "demo"))
    }
