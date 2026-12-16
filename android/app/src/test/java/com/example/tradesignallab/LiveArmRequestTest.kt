package com.example.tradesignallab

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Arming must reach the server even when the phone cannot raise a notification. The build that
 * shipped before this test returned early on a missing permission, so a tap on the card produced
 * no request at all and the user was told the engine had not been activated.
 */
class LiveArmRequestTest {

    @Test
    fun armingPostsTheStartRequestWhenNotificationPermissionIsDenied() {
        var postedPayload: JSONObject? = null
        val attempt = ArmAttempt(notificationsAllowed = false) {
            JSONObject().put("armed", true).also { postedPayload = it }
        }

        val result = attempt.run()

        assertTrue("the start request must be posted with notifications denied", attempt.posted)
        assertEquals(true, postedPayload?.optBoolean("armed"))
        assertEquals(true, result.optBoolean("armed"))
    }

    @Test
    fun aDeniedPermissionBecomesAWarningInsteadOfARefusal() {
        val attempt = ArmAttempt(notificationsAllowed = false) { JSONObject() }
        attempt.run()
        assertEquals(ArmAttempt.NOTIFICATIONS_OFF_WARNING, attempt.warning)
    }

    @Test
    fun anAllowedPermissionPostsWithoutAWarning() {
        val attempt = ArmAttempt(notificationsAllowed = true) { JSONObject().put("armed", true) }
        attempt.run()
        assertTrue(attempt.posted)
        assertNull(attempt.warning)
    }

    @Test
    fun aServerRefusalStillSurfacesAsAFailureRatherThanBeingSwallowed() {
        val attempt = ArmAttempt(notificationsAllowed = false) {
            throw IllegalStateException("الحساب غير جاهز")
        }
        val failure = runCatching { attempt.run() }.exceptionOrNull()
        assertTrue(attempt.posted)
        assertEquals("الحساب غير جاهز", failure?.message)
    }
}
