package com.example.tradesignallab

/** Process-local safety defaults and restart gate for fail-closed Android startup. */
internal object TradeSafetyDefaults {
    const val REAL_AUTO_EXECUTE_WITHOUT_APPROVAL_DEFAULT = false
}

internal object ProcessRestartSafety {
    @Volatile private var processStarted = false

    @Synchronized
    fun liveMonitorEnabledAfterProcessStart(persistedValue: Boolean): Boolean {
        if (!processStarted) {
            processStarted = true
            return false
        }
        return persistedValue
    }

    @Synchronized
    internal fun resetForTests() {
        processStarted = false
    }
}
