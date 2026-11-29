package com.example.tradesignallab

import android.content.Context
import android.util.Log
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.util.concurrent.TimeUnit

/**
 * Periodic best-effort health probe while the dashboard is closed.
 * It detects sleep/connectivity changes and retries; Blitz Free does not count
 * programmatic requests as visits, so this worker cannot wake or keep that app awake.
 */
class BackendKeepAliveWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val prefs = applicationContext.getSharedPreferences("trade_signal_settings", Context.MODE_PRIVATE)
        val base = prefs.getString("backend_url", "https://bakar.prod.page").orEmpty().trim()
        if (base.isBlank()) return@withContext Result.success()
        prefs.edit().putLong("backend_keepalive_last_attempt", System.currentTimeMillis()).apply()
        try {
            TradeApiClient.checkServerHealth(base)
            // Best-effort read-only supervisor observation while the dashboard is closed.
            // Android may defer this periodic worker; it is not a real-time/24x7 guarantee.
            val apiToken = SecureTokenStore.readApiToken(applicationContext)
            TradeApiClient.setApiToken(apiToken)
            val adminToken = SecureTokenStore.readAppConfigToken(applicationContext)
            if (adminToken.isNotBlank()) {
                val observation = runCatching { TradeApiClient.aiSupervisorObserve(base, adminToken) }
                    .onFailure { Log.w("TSLAISupervisor", "Background supervisor observation failed", it) }
                    .getOrNull()
                val openAiConfigured = observation?.optJSONObject("status")
                    ?.optJSONObject("ai_providers")?.optJSONObject("openai")
                    ?.optBoolean("configured") == true
                val now = System.currentTimeMillis()
                val lastReview = prefs.getLong("ai_supervisor_last_review_attempt", 0L)
                if (openAiConfigured && now - lastReview >= TimeUnit.HOURS.toMillis(1)) {
                    prefs.edit().putLong("ai_supervisor_last_review_attempt", now).apply()
                    runCatching { TradeApiClient.aiSupervisorReview(base, adminToken, "openai") }
                        .onFailure { Log.w("TSLAISupervisor", "Scheduled OpenAI supervisor review failed", it) }
                }
            }
            val hadState = prefs.contains("last_server_connected")
            val wasConnected = prefs.getBoolean("last_server_connected", false)
            prefs.edit()
                .putBoolean("backend_keepalive_last_success", true)
                .putLong("backend_keepalive_last_success_at", System.currentTimeMillis())
                .putBoolean("last_server_connected", true)
                .putBoolean("blitz_wake_notification_shown", false)
                .apply()
            if (!hadState || !wasConnected) postConnectionNotification(applicationContext, true)
            Result.success()
        } catch (error: Exception) {
            val wasConnected = prefs.getBoolean("last_server_connected", false)
            prefs.edit()
                .putBoolean("backend_keepalive_last_success", false)
                .putBoolean("last_server_connected", false)
                .apply()
            if (wasConnected) postConnectionNotification(applicationContext, false)
            // Blitz Free does not wake from programmatic requests. Notify the user
            // with a browser link and wait for the next periodic check instead of
            // retrying futilely every few seconds.
            if (error is BlitzServerAsleepException) {
                postServerWakeRequiredNotification(applicationContext, base)
                Log.i("TSLKeepAlive", "Blitz reports sleeping; browser visit is required")
                Result.success()
            } else {
                Log.w("TSLKeepAlive", "Backend health probe failed; WorkManager will retry", error)
                Result.retry()
            }
        }
    }

    companion object {
        private const val UNIQUE_WORK = "trade_signal_backend_keepalive"

        fun ensureScheduled(context: Context) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()
            val request = PeriodicWorkRequestBuilder<BackendKeepAliveWorker>(15, TimeUnit.MINUTES)
                .setConstraints(constraints)
                .setBackoffCriteria(
                    androidx.work.BackoffPolicy.EXPONENTIAL,
                    30,
                    TimeUnit.SECONDS
                )
                .build()
            WorkManager.getInstance(context.applicationContext).enqueueUniquePeriodicWork(
                UNIQUE_WORK,
                ExistingPeriodicWorkPolicy.KEEP,
                request
            )
        }
    }
}
