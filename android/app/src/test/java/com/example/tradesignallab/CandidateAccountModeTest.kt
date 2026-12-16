package com.example.tradesignallab

import org.junit.Assert.assertEquals
import org.junit.Test

class CandidateAccountModeTest {

    @Test
    fun `candidate account wins after a demo to real switch`() {
        assertEquals("demo", CandidateAccountMode.resolve("demo", "real"))
    }

    @Test
    fun `candidate account wins after a real to demo switch`() {
        assertEquals("real", CandidateAccountMode.resolve("real", "demo"))
    }

    @Test
    fun `active account is used only when the candidate names none`() {
        assertEquals("real", CandidateAccountMode.resolve("", "real"))
        assertEquals("demo", CandidateAccountMode.resolve(null, "demo"))
    }

    @Test
    fun `unexpected account values never pass through`() {
        assertEquals("demo", CandidateAccountMode.resolve("Demo ", "real"))
        assertEquals("real", CandidateAccountMode.resolve("live", "real"))
    }
}
