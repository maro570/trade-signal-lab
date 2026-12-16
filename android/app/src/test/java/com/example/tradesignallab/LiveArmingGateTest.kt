package com.example.tradesignallab

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LiveArmingGateTest {

    private fun canArm(
        accountMode: String = "demo",
        token: String = "",
        busy: Boolean = false,
        armed: Boolean = false,
        scanAllAssets: Boolean = true,
        instrument: String = "EURUSD",
        timeframe: String = "5m",
    ) = LiveArmingGate.canArm(accountMode, token, busy, armed, scanAllAssets, instrument, timeframe)

    @Test
    fun `demo arms on a fresh install with no confirmation token saved`() {
        assertTrue(canArm(accountMode = "demo", token = ""))
    }

    @Test
    fun `demo ignores a short or saved token either way`() {
        assertTrue(canArm(accountMode = "demo", token = "short"))
        assertTrue(canArm(accountMode = "DEMO ", token = "x".repeat(40)))
    }

    @Test
    fun `real still needs the live confirmation token`() {
        assertFalse(canArm(accountMode = "real", token = ""))
        assertFalse(canArm(accountMode = "real", token = "x".repeat(31)))
        assertTrue(canArm(accountMode = "real", token = "x".repeat(32)))
        assertTrue(canArm(accountMode = "Real", token = "x".repeat(40)))
    }

    @Test
    fun `an unknown account mode is held to the token rule`() {
        assertFalse(canArm(accountMode = "live", token = ""))
        assertFalse(canArm(accountMode = "", token = ""))
    }

    @Test
    fun `nothing arms while a start is running or a session is already armed`() {
        assertFalse(canArm(busy = true))
        assertFalse(canArm(armed = true))
        assertFalse(canArm(accountMode = "real", token = "x".repeat(40), armed = true))
    }

    @Test
    fun `the curated list is the default scan and needs no instrument`() {
        assertTrue(canArm(scanAllAssets = false, instrument = "", timeframe = ""))
        assertTrue(canArm(scanAllAssets = false, instrument = "", timeframe = "5m"))
    }

    @Test
    fun `naming an instrument narrows the cycle and then its frame must be supported`() {
        assertFalse(canArm(scanAllAssets = false, instrument = "EURUSD", timeframe = "30m"))
        assertTrue(canArm(scanAllAssets = false, instrument = "EURUSD", timeframe = "1h"))
    }

    @Test
    fun `the all-assets scan needs no instrument`() {
        assertTrue(canArm(scanAllAssets = true, instrument = "", timeframe = ""))
    }
}
