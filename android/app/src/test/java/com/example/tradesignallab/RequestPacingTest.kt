package com.example.tradesignallab

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class RequestPacingTest {

    @Test
    fun `a cached instrument list is reused inside its day and refreshed after it`() {
        val now = 1_700_000_000_000L
        assertTrue(RequestPacing.universeCacheFresh(now - 60_000L, now))
        assertTrue(RequestPacing.universeCacheFresh(now - RequestPacing.UNIVERSE_CACHE_TTL_MS + 1, now))
        assertFalse(RequestPacing.universeCacheFresh(now - RequestPacing.UNIVERSE_CACHE_TTL_MS, now))
        assertFalse(RequestPacing.universeCacheFresh(0L, now))
    }

    @Test
    fun `the armed cadence is slower when nothing is waiting on the user`() {
        assertTrue(RequestPacing.armedPollIntervalMs(false) >= 45_000L)
        assertTrue(RequestPacing.armedPollIntervalMs(true) < RequestPacing.armedPollIntervalMs(false))
    }

    @Test
    fun `armed idle traffic is a fraction of the old fifteen second poll`() {
        val idle = RequestPacing.armedRequestsPerMinute(candidatePending = false, foregroundOpen = true)
        val pending = RequestPacing.armedRequestsPerMinute(candidatePending = true, foregroundOpen = true)
        // Old behaviour: three calls every 15 s plus a 30 s status refresh = 14 a minute.
        assertTrue("idle was $idle", idle <= 5.0)
        assertTrue("pending was $pending", pending < 20.0)
        assertTrue(pending > idle)
    }

    @Test
    fun `a broker throttle is honoured with jitter and never shortened`() {
        assertEquals(30_000L, RequestPacing.throttleDelayMs(30, seed = 0L))
        val jittered = RequestPacing.throttleDelayMs(30, seed = 3_000L)
        assertTrue(jittered >= 30_000L)
        assertTrue(jittered <= 36_000L)
        // Out-of-range values are clamped rather than trusted.
        assertEquals(1_000L, RequestPacing.throttleDelayMs(0, seed = 0L))
        assertTrue(RequestPacing.throttleDelayMs(5_000, seed = 0L) <= 900_000L)
    }

    @Test
    fun `poll backoff doubles, stops at the ceiling and never beats a throttle`() {
        val now = 1_000L
        assertEquals(45_000L, RequestPacing.pollDelayMs(0, 45_000L, 0L, now))
        assertEquals(90_000L, RequestPacing.pollDelayMs(1, 45_000L, 0L, now))
        assertEquals(RequestPacing.MAX_BACKOFF_MS, RequestPacing.pollDelayMs(9, 45_000L, 0L, now))
        assertEquals(120_000L, RequestPacing.pollDelayMs(0, 45_000L, now + 120_000L, now))
    }

    @Test
    fun `throttled means wait, and the wait expires`() {
        assertTrue(RequestPacing.isThrottled(2_000L, 1_000L))
        assertFalse(RequestPacing.isThrottled(1_000L, 1_000L))
        assertFalse(RequestPacing.isThrottled(0L, 1_000L))
    }
}
