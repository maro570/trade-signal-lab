package com.example.tradesignallab

/**
 * A trade candidate belongs to the account that produced it. Approving or rejecting it
 * must name that account, not whichever account the dashboard is showing, otherwise a
 * switch between Demo and Real turns the decision into a rejection for the wrong account.
 */
object CandidateAccountMode {

    private val VALID = setOf("demo", "real")

    /**
     * The candidate's own account mode, falling back to [activeMode] only when the
     * candidate names none, so a missing field never changes which account is decided.
     */
    fun resolve(candidateMode: String?, activeMode: String): String {
        val own = candidateMode.orEmpty().trim().lowercase()
        return if (own in VALID) own else activeMode.trim().lowercase().ifBlank { "demo" }
    }
}
