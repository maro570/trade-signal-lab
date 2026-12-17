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
 * It uses the same bounded HTTP wake-and-health polling as foreground requests;
 * it never launches a browser from the background.
 */
class BackendKeepAliveWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val prefs = applicationContext.getSharedPreferences("trade_signal_settings", Context.MODE_PRIVATE)
        val savedBase = prefs.getString("backend_url", null)?.trim().orEmpty()
        val configuredEdge = BuildConfig.TSL_PUBLIC_EDGE_URL.trim()
        val base = TradeApiClient.resolveBackendBaseUrl(savedBase, configuredEdge)
        if (savedBase != base && base.isNotBlank()) prefs.edit().putString("backend_url", base).apply()
        if (base.isBlank()) return@withContext Result.success()
        prefs.edit().putLong("backend_keepalive_last_attempt", System.currentTimeMillis()).apply()
        try {
            TradeApiClient.ensureServerReady(base)
            prefs.edit()
                .putBoolean("backend_keepalive_last_success", true)
                .putLong("backend_keepalive_last_success_at", System.currentTimeMillis())
                .putBoolean("last_server_connected", true)
                .putBoolean("blitz_wake_notification_shown", false)
                .remove("backend_keepalive_last_error")
                .apply()
            runCatching { pollSupervisorEvents(base, prefs) }
                .onFailure { Log.w("TSLKeepAlive", "Supervisor event polling failed; dashboard will retry", it) }
            Result.success()
        } catch (error: Exception) {
            prefs.edit()
                .putBoolean("backend_keepalive_last_success", false)
                .putBoolean("last_server_connected", false)
                .apply()
            if (error.message == BlitzSleepGate.USER_MESSAGE || error is BlitzServerAsleepException) {
                prefs.edit().putString("backend_keepalive_last_error", BlitzSleepGate.USER_MESSAGE).apply()
                Log.i("TSLKeepAlive", "Blitz wake window ended; foreground UI will retry")
                Result.success()
            } else {
                Log.w("TSLKeepAlive", "Backend health probe failed; WorkManager will retry", error)
                Result.retry()
            }
        }
    }

    private fun pollSupervisorEvents(baseUrl: String, prefs: android.content.SharedPreferences) {
        val adminToken = SecureTokenStore.readAppConfigToken(applicationContext)
        val apiToken = SecureTokenStore.readApiToken(applicationContext)
        if (adminToken.isBlank() || apiToken.isBlank()) return
        TradeApiClient.setApiToken(apiToken)
        val response = TradeApiClient.aiSupervisorEvents(baseUrl, adminToken, "all", 200)
        val rows = response.optJSONArray("items") ?: org.json.JSONArray()
        val previousId = prefs.getString("last_ai_supervisor_notification_event", "").orEmpty()
        val newestId = if (rows.length() > 0) rows.optJSONObject(0)?.optString("event_id").orEmpty() else ""
        if (previousId.isBlank()) {
            if (newestId.isNotBlank()) prefs.edit().putString("last_ai_supervisor_notification_event", newestId).apply()
            return
        }
        val fresh = mutableListOf<org.json.JSONObject>()
        for (index in 0 until rows.length()) {
            val item = rows.optJSONObject(index) ?: continue
            if (item.optString("event_id") == previousId) break
            fresh.add(item)
        }
        // Events are recorded and readable in the app; the background worker no longer
        // pushes them. One status line plus the approval request is the whole feed.
        if (newestId.isNotBlank()) prefs.edit().putString("last_ai_supervisor_notification_event", newestId).apply()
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
