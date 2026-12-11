package com.example.tradesignallab

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class AppBuildContractTest {
    @Test
    fun applicationIdRemainsStableForInPlaceUpdates() {
        assertEquals("com.example.tradesignallab", BuildConfig.APPLICATION_ID)
    }

    @Test
    fun versionCodeIsPositive() {
        assertTrue(BuildConfig.VERSION_CODE > 0)
    }
}
