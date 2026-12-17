package com.example.tradesignallab

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * One line, always the truth: running or stopped, waiting for his approval or executing.
 */
class StatusNotificationTest {

    private fun running(
        approvalRequired: Boolean = true,
        pendingCandidate: String = "",
        researchOnly: Boolean = false,
        note: String = "",
    ) = StatusNotification.describe(
        EngineStatus(
            serverReachable = true,
            armed = true,
            researchOnly = researchOnly,
            approvalRequired = approvalRequired,
            pendingCandidate = pendingCandidate,
            note = note,
        )
    )

    @Test
    fun beforeTheFirstCheckItSaysItIsStillConnecting() {
        val status = StatusNotification.describe(EngineStatus(serverReachable = false, armed = false, checked = false))
        assertTrue(status.text.contains("بجرّب أوصل للسيرفر"))
    }

    @Test
    fun anUnreachableServerSaysTheProjectIsStopped() {
        val status = StatusNotification.describe(EngineStatus(serverReachable = false, armed = true))
        assertEquals("المشروع واقف", status.title)
        assertTrue(status.text.contains("مش قادر أوصل للسيرفر"))
    }

    @Test
    fun aDisarmedEngineSaysItIsStoppedAndWhatToDo() {
        val status = StatusNotification.describe(EngineStatus(serverReachable = true, armed = false))
        assertEquals("المشروع واقف", status.title)
        assertTrue(status.text.contains("افتح التطبيق وشغّله"))
    }

    @Test
    fun aRunningEngineSaysWhetherEachTradeNeedsHisApproval() {
        val manual = running(approvalRequired = true)
        assertEquals("المشروع شغال", manual.title)
        assertTrue(manual.text.contains("بانتظار موافقتك"))

        val automatic = running(approvalRequired = false)
        assertEquals("المشروع شغال", automatic.title)
        assertTrue(automatic.text.contains("التنفيذ الآلي مفعّل"))
        assertFalse(automatic.text.contains("بانتظار موافقتك"))
    }

    @Test
    fun aWaitingTradeIsTheHeadline() {
        val manual = running(approvalRequired = true, pendingCandidate = "EURUSD شراء 0.04")
        assertEquals("صفقة مستنية موافقتك", manual.title)
        assertTrue(manual.text.contains("EURUSD شراء 0.04"))

        val automatic = running(approvalRequired = false, pendingCandidate = "EURUSD شراء 0.04")
        assertEquals("صفقة بانتظار التنفيذ", automatic.title)
    }

    @Test
    fun researchOnlyNeverClaimsItIsTrading() {
        val status = running(researchOnly = true, pendingCandidate = "EURUSD شراء 0.04")
        assertEquals("المشروع شغال · بحث فقط", status.title)
        assertTrue(status.text.contains("مفيش تنفيذ"))
    }

    @Test
    fun aNoteAboutHisOwnActionRidesOnTheSameLine() {
        val status = running(note = "تعذر تنفيذ قرارك: مفيش اتصال")
        assertTrue(status.text.contains("تعذر تنفيذ قرارك"))
        assertEquals("المشروع شغال", status.title)
    }
}
