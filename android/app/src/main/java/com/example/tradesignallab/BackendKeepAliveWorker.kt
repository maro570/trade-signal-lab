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
        val savedBase = prefs.getString("backend_url", null)?.trim().orEmpty()
        val savedHost = runCatching { java.net.URI(savedBase).host?.lowercase().orEmpty() }.getOrDefault("")
        val configuredEdge = BuildConfig.TSL_PUBLIC_EDGE_URL.trim()
        val base = if (savedBase.isBlank() || savedHost == "bakar.prod.page" || savedHost.endsWith(".bakar.prod.page")) configuredEdge else savedBase
        if (savedBase != base) prefs.edit().putString("backend_url", base).apply()
        if (base.isBlank()) return@withContext Result.success()
        prefs.edit().putLong("backend_keepalive_last_attempt", System.currentTimeMillis()).apply()
        try {
            TradeApiClient.checkServerHealth(base)
            val hadState = prefs.contains("last_server_connected")
            val wasConnected = prefs.getBoolean("last_server_connected", false)
            prefs.edit()
                .putBoolean("backend_keepalive_last_success", true)
                .putLong("backend_keepalive_last_success_at", System.currentTimeMillis())
                .putBoolean("last_server_connected", true)
                .putBoolean("blitz_wake_notification_shown", false)
                .apply()
            if (!hadState || !wasConnected) postConnectionNotification(applicationContext, true)
            runCatching { pollSupervisorEvents(base, prefs) }
                .onFailure { Log.w("TSLKeepAlive", "Supervisor event polling failed; dashboard will retry", it) }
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
        // Background delivery mirrors the foreground feed: every actionable event
        // is notified; routine health heartbeats are suppressed to prevent spam.
        fresh.asReversed().filter { it.optString("event_type") != "server_health" }
            .takeLast(40).forEach { item ->
                val kind = item.optString("event_type")
                val data = item.optJSONObject("payload") ?: org.json.JSONObject()
                val details = data.optJSONObject("details") ?: org.json.JSONObject()
                val component = data.optString("component")
                val account = when (item.optString("account_mode")) {
                    "demo" -> "Demo"
                    "real" -> "Real"
                    else -> "النظام"
                }
                val summary = details.optString("summary").ifBlank {
                    details.optString("findings").ifBlank {
                        data.optString("reason").ifBlank {
                            data.optString("status").ifBlank { "تم تسجيل حدث جديد." }
                        }
                    }
                }
                val title = when {
                    component.startsWith("local_ai_") -> "العقل المحلي • $account"
                    kind == "risk_gate" -> "تنبيه بوابة المخاطر • $account"
                    kind == "engine_health" -> "حالة المحركات • $account"
                    kind == "analysis" -> "نتيجة تحليل جديدة • $account"
                    kind == "exception" -> "خطأ يحتاج المراجعة • $account"
                    kind == "reconciliation" -> "مراجعة سجل الصفقات • $account"
                    kind == "execution_status" -> "تحديث حالة التشغيل • $account"
                    kind == "ai_review" -> "مراجعة الذكاء الاصطناعي • $account"
                    else -> "تحديث Trade Signal Lab • $account"
                }
                postAISupervisorEventNotification(
                    applicationContext, item.optString("event_id"), title, summary
                )
            }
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
