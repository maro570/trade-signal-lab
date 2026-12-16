package com.example.tradesignallab

/**
 * Whether the "activate engine" button may be pressed for the selected account.
 *
 * The rule lives here once so the screen and the tests read the same thing. Real always
 * needs the live-confirmation token: the server refuses Real without it. Demo arms on the
 * app key plus the explicit confirm the button itself sends, which is what the server
 * allows unless the operator turns TSL_DEMO_ARMING_REQUIRES_CONFIRMATION_TOKEN back on,
 * and the token field is not even shown for Demo. Asking Demo for a token the screen
 * cannot collect left the button disabled on a fresh install with no way to satisfy it.
 */
object LiveArmingGate {

    /** Same minimum the server holds a live-confirmation token to. */
    const val MIN_CONFIRMATION_TOKEN_LENGTH = 32

    /** The frames the backend accepts for an automatic cycle. */
    val SUPPORTED_TIMEFRAMES = setOf("1m", "5m", "15m", "1h")

    /** Real needs the token; Demo does not, and must never be gated on a hidden field. */
    fun requiresConfirmationToken(accountMode: String): Boolean =
        accountMode.trim().lowercase() != "demo"

    /**
     * A cycle needs a target: either the all-assets scan or one instrument on a frame
     * the backend accepts. Nothing here can arm while a start is in flight or already armed.
     */
    fun canArm(
        accountMode: String,
        confirmationToken: String,
        busy: Boolean,
        armed: Boolean,
        scanAllAssets: Boolean,
        instrument: String,
        timeframe: String,
    ): Boolean {
        if (busy || armed) return false
        if (requiresConfirmationToken(accountMode) &&
            confirmationToken.trim().length < MIN_CONFIRMATION_TOKEN_LENGTH
        ) {
            return false
        }
        return scanAllAssets || (instrument.isNotBlank() && timeframe in SUPPORTED_TIMEFRAMES)
    }
}
