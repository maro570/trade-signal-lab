package com.example.tradesignallab

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ProcessLifecycleOwner
import java.util.concurrent.TimeUnit
import org.json.JSONObject

/**
 * Best-effort background refresh for Exness-fed paper execution simulation.
 * Android/WorkManager enforces a 15-minute minimum periodic interval; this is
 * not a tick stream and cannot promise exact scheduling while Doze is active.
 */
class ExnessBackgroundWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {
    override suspend fun doWork(): Result {
        val settings = applicationContext.getSharedPreferences("trade_signal_settings", Context.MODE_PRIVATE)
        val monitor = applicationContext.getSharedPreferences(ScreenCaptureService.PREFS, Context.MODE_PRIVATE)
        if (!settings.getBoolean("auto_exness_monitor", false)) return Result.success()
        // The foreground dashboard already polls at the selected timeframe.
        if (ProcessLifecycleOwner.get().lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) {
            return Result.success()
        }

        val baseUrl = settings.getString("backend_url", "").orEmpty()
        val symbol = monitor.getString(ScreenCaptureService.KEY_MONITOR_SYMBOL, "EUR/USD").orEmpty()
        val timeframe = monitor.getString(ScreenCaptureService.KEY_MONITOR_TIMEFRAME, "5m").orEmpty()
        val accountMode = settings.getString("exness_account_mode", "demo")?.takeIf { it == "demo" || it == "real" } ?: "demo"
        val token = SecureTokenStore.readApiToken(applicationContext)
        if (baseUrl.isBlank() || token.isBlank() || symbol.isBlank()) {
            settings.edit().putString("auto_exness_bg_status", "المراقبة بالخلفية تنتظر إعداد رابط Backend ورمز الوصول ورمز الأصل.").apply()
            return Result.failure()
        }

        return try {
            TradeApiClient.setApiToken(token)
            val sessionStart = settings.getLong("auto_paper_session_started_at", System.currentTimeMillis()/1000L)
            val report = TradeApiClient.runExnessPaperStep(
                baseUrl, symbol, timeframe,
                minScore = settings.getInt("auto_paper_min_score", 90).coerceIn(50, 100),
                maxTrades = settings.getInt("auto_paper_max_trades", 5),
                sessionStartedAt = sessionStart,
                sessionDurationMinutes = settings.getInt("auto_paper_duration_minutes", 240),
                lossAction = settings.getString("auto_paper_loss_action", "stop_session") ?: "stop_session",
                accountMode = accountMode
            )
            val analysis = report.optJSONObject("analysis") ?: JSONObject()
            val paper = report.optJSONObject("paper_execution") ?: JSONObject()
            val now = System.currentTimeMillis()
            val summary = JSONObject()
                .put("symbol", analysis.optString("symbol", symbol))
                .put("timeframe", analysis.optString("timeframe", timeframe))
                .put("direction", analysis.optString("direction", "WAIT"))
                .put("score", analysis.optInt("score", 0))
                .put("quality", analysis.optString("quality", "unknown"))
                .put("paper_decision", paper.optString("decision", "unknown"))
                .put("timestamp_ms", now)
                .put("execution", "paper_only")
            settings.edit()
                .putString("auto_exness_bg_last_result", summary.toString())
                .putString("auto_exness_bg_status", "آخر تحليل بالخلفية: ${java.text.SimpleDateFormat("yyyy-MM-dd HH:mm:ss", java.util.Locale.getDefault()).format(java.util.Date(now))} • ${summary.optString("direction")} • Paper: ${summary.optString("paper_decision")} • لا أوامر وسيط")
                .apply()
            Result.success()
        } catch (error: Exception) {
            settings.edit().putString(
                "auto_exness_bg_status",
                "فشل تحديث Exness بالخلفية؛ ستتم إعادة المحاولة: ${error.message ?: error.javaClass.simpleName}".take(500)
            ).apply()
            Result.retry()
        }
    }

    companion object {
        private const val UNIQUE_WORK = "exness_paper_background_refresh"

        fun schedule(context: Context) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()
            val request = PeriodicWorkRequestBuilder<ExnessBackgroundWorker>(15, TimeUnit.MINUTES)
                .setConstraints(constraints)
                .setBackoffCriteria( androidx.work.BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context.applicationContext).enqueueUniquePeriodicWork(
                UNIQUE_WORK, ExistingPeriodicWorkPolicy.UPDATE, request
            )
        }

        fun cancel(context: Context) {
            WorkManager.getInstance(context.applicationContext).cancelUniqueWork(UNIQUE_WORK)
        }
    }
}
