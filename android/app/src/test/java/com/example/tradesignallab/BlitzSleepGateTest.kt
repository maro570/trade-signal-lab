package com.example.tradesignallab

import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

class BlitzSleepGateTest {
    @Test
    fun asleepResponseWakesThenRetriesTheOriginalRequestExactlyOnce() {
        val server = MockWebServer()
        server.enqueue(
            MockResponse().setResponseCode(503)
                .addHeader("x-blitz-gate", "asleep")
                .addHeader("retry-after", "12")
        )
        server.enqueue(MockResponse().setResponseCode(200).setBody("{\"status\":\"ok\"}"))
        server.start()
        try {
            val wakeCalls = mutableListOf<Pair<String, Long>>()
            val client = OkHttpClient.Builder()
                .addInterceptor(BlitzSleepGateInterceptor { request, retryAfter ->
                    wakeCalls += request.url.encodedPath to retryAfter
                })
                .build()
            val request = Request.Builder().url(server.url("/health")).get().build()

            client.newCall(request).execute().use { response ->
                assertEquals(200, response.code)
                assertEquals("{\"status\":\"ok\"}", response.body?.string())
            }

            assertEquals(2, server.requestCount)
            assertEquals(listOf("/health" to 12L), wakeCalls)
        } finally {
            server.shutdown()
        }
    }

    @Test
    fun secondAsleepResponseReturnsOnlyTheFriendlyArabicMessage() {
        val server = MockWebServer()
        repeat(2) {
            server.enqueue(
                MockResponse().setResponseCode(503)
                    .addHeader("x-blitz-gate", "asleep")
                    .addHeader("retry-after", "900")
            )
        }
        server.start()
        try {
            val client = OkHttpClient.Builder()
                .addInterceptor(BlitzSleepGateInterceptor { _, _ -> })
                .build()
            val request = Request.Builder().url(server.url("/api/status")).get().build()

            val error = try {
                client.newCall(request).execute().close()
                throw AssertionError("Expected the retry to fail while Blitz remains asleep")
            } catch (expected: IOException) {
                expected
            }

            assertEquals(BlitzSleepGate.USER_MESSAGE, error.message)
            assertEquals(2, server.requestCount)
        } finally {
            server.shutdown()
        }
    }

    @Test
    fun retryAfterIsBoundedAndHasASafeDefault() {
        assertEquals(15L, BlitzSleepGate.retryAfterSeconds(null))
        assertEquals(12L, BlitzSleepGate.retryAfterSeconds("12"))
        assertEquals(1L, BlitzSleepGate.retryAfterSeconds("0"))
        assertEquals(60L, BlitzSleepGate.retryAfterSeconds("900"))
        assertEquals(60L, BlitzSleepGate.retryAfterSeconds("1200"))
        assertTrue(BlitzSleepGate.isAsleep("ASLEEP"))
    }
}
