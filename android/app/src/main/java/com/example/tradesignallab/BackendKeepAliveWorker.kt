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
 * Periodic best-effort health probe. It helps prevent idle sleep when Android
 * grants the work window, and retries after transient failures. It cannot
 * override a hosting provider's sleep gate or execute remote shell commands.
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
            prefs.edit()
                .putBoolean("backend_keepalive_last_success", true)
                .putLong("backend_keepalive_last_success_at", System.currentTimeMillis())
                .apply()
            Result.success()
        } catch (error: Exception) {
            prefs.edit().putBoolean("backend_keepalive_last_success", false).apply()
            // Try a second lightweight host request; some hosts wake on a visitor request.
            val wakeStatus = runCatching { TradeApiClient.sendWakeProbe(base) }.getOrNull()
            prefs.edit().putInt("backend_keepalive_last_wake_http", wakeStatus ?: -1).apply()
            Log.w("TSLKeepAlive", "Backend health probe failed (wake HTTP=$wakeStatus); retrying within WorkManager limits", error)
            Result.retry()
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
