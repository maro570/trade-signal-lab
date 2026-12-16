package com.example.tradesignallab

/**
 * How often the app is allowed to ask the server for something.
 *
 * The armed app used to probe the Exness instrument universe one instrument at a time
 * every two seconds, re-fetch deal history on a one-minute timer while the trades screen
 * was open, and poll pending and journal every fifteen seconds. Between them that is the
 * traffic that earned a broker 429 and got the session disarmed. The rules live here so
 * the screens, the background service and the tests all read the same numbers.
 */
object RequestPacing {

    /** A cached instrument list is good for a day; the account's universe does not change. */
    const val UNIVERSE_CACHE_TTL_MS = 24L * 60L * 60L * 1000L

    /** While armed with nothing pending, this is enough to notice a new candidate. */
    const val ARMED_IDLE_POLL_MS = 45_000L

    /** Only a candidate that is waiting on the user earns a faster look, for its ten minutes. */
    const val ARMED_PENDING_POLL_MS = 10_000L

    /** Account summaries and engine status do not change faster than this. */
    const val FOREGROUND_STATUS_POLL_MS = 60_000L

    /** The slowest the background poll backs off to when the server cannot be reached. */
    const val MAX_BACKOFF_MS = 240_000L

    /** Up to this much extra wait is added on top of the broker's Retry-After. */
    const val THROTTLE_JITTER_FRACTION = 0.2

    /**
     * The wait the broker asked for, plus a little jitter so several callers that were
     * throttled together do not come back in the same instant.
     *
     * [seed] keeps the result reproducible for tests; production passes the current time.
     */
    fun throttleDelayMs(retryAfterSeconds: Int, seed: Long = 0L): Long {
        val base = retryAfterSeconds.coerceIn(1, 900) * 1000L
        val span = (base * THROTTLE_JITTER_FRACTION).toLong()
        if (span <= 0L) return base
        val offset = Math.floorMod(seed, span + 1)
        return base + offset
    }

    fun isThrottled(throttledUntilMs: Long, nowMs: Long): Boolean = throttledUntilMs > nowMs

    /** The armed background cadence: slow when idle, quick only while a candidate waits. */
    fun armedPollIntervalMs(candidatePending: Boolean): Long =
        if (candidatePending) ARMED_PENDING_POLL_MS else ARMED_IDLE_POLL_MS

    /**
     * Exponential backoff for a poll loop: doubling from [baseMs] up to [MAX_BACKOFF_MS],
     * never faster than the armed cadence, and never shorter than a broker throttle.
     */
    fun pollDelayMs(failures: Int, baseMs: Long, throttledUntilMs: Long, nowMs: Long): Long {
        val exponent = failures.coerceIn(0, 4)
        val grown = baseMs shl exponent
        val bounded = grown.coerceAtMost(MAX_BACKOFF_MS)
        val throttleWait = (throttledUntilMs - nowMs).coerceAtLeast(0L)
        return maxOf(bounded, throttleWait)
    }

    fun universeCacheFresh(cachedAtMs: Long, nowMs: Long): Boolean =
        cachedAtMs > 0L && nowMs - cachedAtMs in 0 until UNIVERSE_CACHE_TTL_MS

    /**
     * The requests per minute these cadences imply, so the rate can be compared before
     * and after instead of argued about. Counts the armed background tick (health,
     * journal, pending) and the foreground status refresh.
     */
    fun armedRequestsPerMinute(candidatePending: Boolean, foregroundOpen: Boolean): Double {
        val perTick = 3.0 // health + journal + pending
        val ticksPerMinute = 60_000.0 / armedPollIntervalMs(candidatePending)
        val foreground = if (foregroundOpen) 60_000.0 / FOREGROUND_STATUS_POLL_MS else 0.0
        return perTick * ticksPerMinute + foreground
    }
}
