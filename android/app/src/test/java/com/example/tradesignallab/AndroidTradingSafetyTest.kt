package com.example.tradesignallab

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AndroidTradingSafetyTest {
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
    fun blitzSleepGateIsDetectedFromItsDedicatedHeaderOrBodyStatus() {
        assertTrue(TradeApiClient.isBlitzSleepResponse("asleep", ""))
        assertTrue(TradeApiClient.isBlitzSleepResponse(null, """{"status":"asleep"}"""))
        assertFalse(TradeApiClient.isBlitzSleepResponse(null, """{"status":"ok"}"""))
        assertFalse(TradeApiClient.isBlitzSleepResponse("awake", """{"status":"ok"}"""))
    }

    @Test
    fun blitzRetryAfterIsParsedAndBounded() {
        assertEquals(900L, TradeApiClient.parseBlitzRetryAfter("900"))
        assertEquals(1L, TradeApiClient.parseBlitzRetryAfter("0"))
        assertEquals(1800L, TradeApiClient.parseBlitzRetryAfter("99999"))
        assertEquals(900L, TradeApiClient.parseBlitzRetryAfter("invalid"))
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
