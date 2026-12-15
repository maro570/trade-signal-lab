package com.example.tradesignallab

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AndroidTradingSafetyTest {
    @Test
    fun exnessErrorsMaskOnlyServerFailuresAndTranslateClientRejectionsAccurately() {
        assertEquals(
            "تعذر الاتصال بخدمة Exness الآن. حاول مرة أخرى لاحقًا.",
            TradeApiClient.exnessErrorMessage(503, """{"detail":"upstream unavailable"}""")
        )
        assertEquals(
            "عنوان بوابة Exness غير محفوظ لهذا الحساب على الخادم. أضِفه في إعدادات الخادم.",
            TradeApiClient.exnessErrorMessage(409, """{"detail":"gateway_missing"}""")
        )
        assertEquals(
            "هذا الطلب مكرر بالفعل؛ لم يتم إرسال عملية جديدة.",
            TradeApiClient.exnessErrorMessage(409, """{"detail":"duplicate_order"}""")
        )
        assertEquals(
            "لا توجد موافقة معلّقة صالحة لهذا الطلب. حدّث قائمة الموافقات.",
            TradeApiClient.exnessErrorMessage(409, """{"detail":"approval_not_pending"}""")
        )
        assertEquals(
            "رفضت Exness التوقيع الرقمي للطلب. راجع المفتاح الخاص المرتبط بمفتاح API.",
            TradeApiClient.exnessErrorMessage(401, """{"detail":"AUTH_INVALID_SIGNATURE"}""")
        )
        assertEquals(
            "بيانات الطلب غير صالحة أو لا تستوفي شروط التنفيذ.",
            TradeApiClient.exnessErrorMessage(422, """{"detail":"invalid_volume"}""")
        )
    }

    @Test
    fun authenticatedAdminRequestsCarryBothBearerAndAdminHeaders() {
        TradeApiClient.setApiToken("test-api-token")
        try {
            val request = TradeApiClient.adminRequest(
                "https://edge.example.test", "/app-update/latest", "test-admin-token"
            ).get().build()
            assertEquals("Bearer test-api-token", request.header("Authorization"))
            assertEquals("test-admin-token", request.header("X-Admin-Token"))
            assertEquals("https://edge.example.test/app-update/latest", request.url.toString())
        } finally {
            TradeApiClient.setApiToken("")
        }
    }

    @Test
    fun baseUrlRequiresHttpsExceptForLoopbackDevelopment() {
        assertEquals("https://api.example.test", TradeApiClient.normalizedBase("https://api.example.test/"))
        assertEquals("http://127.0.0.1:8088", TradeApiClient.normalizedBase("http://127.0.0.1:8088/"))
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsCleartextRemoteApiBaseUrl() {
        TradeApiClient.normalizedBase("http://api.example.test")
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsCredentialsOrQueryInApiBaseUrl() {
        TradeApiClient.normalizedBase("https://user:password@api.example.test?token=bad")
    }

    @Test
    fun persistedLiveMonitorIsClearedOnNewProcessButPreservedWithinSameProcess() {
        ProcessRestartSafety.resetForTests()
        assertFalse(ProcessRestartSafety.liveMonitorEnabledAfterProcessStart(true))
        assertTrue(ProcessRestartSafety.liveMonitorEnabledAfterProcessStart(true))

        // A fresh process has fresh static state, even if SharedPreferences still contains true.
        ProcessRestartSafety.resetForTests()
        assertFalse(ProcessRestartSafety.liveMonitorEnabledAfterProcessStart(true))
    }

    @Test
    fun automaticRealExecutionWithoutApprovalIsOffByDefault() {
        assertFalse(TradeSafetyDefaults.REAL_AUTO_EXECUTE_WITHOUT_APPROVAL_DEFAULT)
    }
}
