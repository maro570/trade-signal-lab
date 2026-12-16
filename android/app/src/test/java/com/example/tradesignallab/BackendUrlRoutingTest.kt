package com.example.tradesignallab

import org.junit.Assert.assertEquals
import org.junit.Test

class BackendUrlRoutingTest {
    @Test
    fun blankEdgeKeepsAnExistingBlitzOrigin() {
        assertEquals(
            "https://bakar.prod.page",
            TradeApiClient.resolveBackendBaseUrl("https://bakar.prod.page", ""),
        )
    }

    @Test
    fun configuredEdgeReplacesTheKnownBlitzOrigin() {
        assertEquals(
            "https://trade-signal-lab.maroahmed570.workers.dev",
            TradeApiClient.resolveBackendBaseUrl(
                "https://bakar.prod.page",
                "https://trade-signal-lab.maroahmed570.workers.dev",
            ),
        )
    }

    @Test
    fun customSavedOriginIsNotOverwrittenByTheEdgeDefault() {
        assertEquals(
            "https://custom.example.test",
            TradeApiClient.resolveBackendBaseUrl(
                "https://custom.example.test",
                "https://trade-signal-lab.maroahmed570.workers.dev",
            ),
        )
    }

    @Test
    fun blankSavedAndBlankEdgeStayUnconfigured() {
        assertEquals("", TradeApiClient.resolveBackendBaseUrl("", ""))
    }

    @Test
    fun blankSavedUrlUsesTheConfiguredEdge() {
        assertEquals(
            "https://trade-signal-lab.maroahmed570.workers.dev",
            TradeApiClient.resolveBackendBaseUrl(
                "",
                "https://trade-signal-lab.maroahmed570.workers.dev",
            ),
        )
    }
}
