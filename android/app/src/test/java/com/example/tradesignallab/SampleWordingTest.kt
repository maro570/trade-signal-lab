package com.example.tradesignallab

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** A number without its sample is a claim the data cannot back. */
class SampleWordingTest {

    @Test
    fun aShortSampleSaysThereIsNoVerdictYet() {
        val reading = SampleWording.describe(6)
        assertEquals(6, reading.settled)
        assertEquals(50, reading.required)
        assertTrue(reading.statement.contains("مفيش حكم"))
    }

    @Test
    fun fiftyIsAFirstReadingAndNotAConclusion() {
        val reading = SampleWording.describe(50)
        assertTrue(reading.statement.contains("قراءة أولية"))
        assertTrue(reading.statement.contains("ممكن يتغير"))
    }

    @Test
    fun aHundredIsReadableAndStillOneMarket() {
        val reading = SampleWording.describe(100)
        assertTrue(reading.statement.contains("كافية للقراءة"))
        assertTrue(reading.statement.contains("سوق واحد"))
    }

    @Test
    fun theBoundariesAreExact() {
        assertTrue(SampleWording.describe(49).statement.contains("مفيش حكم"))
        assertTrue(SampleWording.describe(99).statement.contains("قراءة أولية"))
        assertTrue(SampleWording.describe(0).statement.contains("مفيش حكم"))
    }
}
