package com.example.tradesignallab

import com.example.tradesignallab.ui.TslColors
import com.example.tradesignallab.ui.monitorDotColor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

/**
 * The dot beside the monitor line is the fastest claim the card makes about the app, so green has
 * to mean the monitor is running and the last server check succeeded. A stopped monitor showing
 * green is the bug this pins.
 */
class MonitorDotTest {

    @Test
    fun stoppedMonitorIsNeverGreenEvenWhenTheServerIsHealthy() {
        val color = monitorDotColor(armed = false, armedKnown = true, healthy = true)
        assertEquals(TslColors.TextMuted, color)
        assertNotEquals(TslColors.Accent, color)
    }

    @Test
    fun unknownArmedStateIsNotGreenEither() {
        assertEquals(TslColors.TextMuted, monitorDotColor(armed = false, armedKnown = false, healthy = true))
        assertEquals(TslColors.TextMuted, monitorDotColor(armed = true, armedKnown = false, healthy = true))
    }

    @Test
    fun armedAndHealthyIsGreenAndArmedAndUnhealthyIsNot() {
        assertEquals(TslColors.Accent, monitorDotColor(armed = true, armedKnown = true, healthy = true))
        assertEquals(TslColors.Danger, monitorDotColor(armed = true, armedKnown = true, healthy = false))
    }
}
