package com.example.tradesignallab

/**
 * The step between the arm tap and the request that leaves the phone.
 *
 * Notification permission used to gate this step: without it the tap returned before posting
 * anything, the card said the engine was not activated, and the server never received a start
 * request. The permission only decides whether the phone can raise a notification; it must not
 * decide whether a session may start. Arming posts, and a missing permission becomes a warning
 * on the card instead of a refusal.
 *
 * Kept out of the composable so a test can prove the request is posted with the permission
 * denied, which is the case that reached the user. Generic in the result so the test needs no
 * Android JSON implementation.
 */
internal class ArmAttempt<T>(
    private val notificationsAllowed: Boolean,
    private val post: () -> T,
) {
    /** Set when the attempt ran with something worth telling the user, without blocking it. */
    var warning: String? = null
        private set

    /** True once [run] has called the request, whether or not the server accepted it. */
    var posted: Boolean = false
        private set

    fun run(): T {
        if (!notificationsAllowed) warning = NOTIFICATIONS_OFF_WARNING
        posted = true
        return post()
    }

    companion object {
        const val NOTIFICATIONS_OFF_WARNING =
            "الإشعارات مقفولة على الجهاز: المحرك شغال، لكن تنبيه الفرص مش هيظهر. افتح التطبيق لمتابعتها."
    }
}
