package com.example.tradesignallab

import android.app.*
import android.content.*
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.*
import org.json.JSONObject
import org.json.JSONArray

class TradeOpportunityService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    @Volatile private var lastCandidateId = ""
    @Volatile private var serverHealthy = true
    override fun onBind(intent: Intent?): IBinder? = null
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val enabled = getSharedPreferences("trade_signal_settings", MODE_PRIVATE)
            .getBoolean("live_auto_monitor_enabled", false)
        if (!enabled) {
            stopSelf(startId)
            return START_NOT_STICKY
        }
        return START_STICKY
    }

    override fun onCreate() {
        super.onCreate()
        val prefs = getSharedPreferences("trade_signal_settings", MODE_PRIVATE)
        val monitorEnabled = ProcessRestartSafety.liveMonitorEnabledAfterProcessStart(
            prefs.getBoolean("live_auto_monitor_enabled", false)
        )
        prefs.edit().putBoolean("live_auto_monitor_enabled", monitorEnabled).apply()
        createChannels()
        val researchOnly = prefs.getBoolean("live_research_only", false)
        val researchBlocker = prefs.getString("live_execution_blocker", "").orEmpty().take(120)
        startForeground(8801, NotificationCompat.Builder(this, CHANNEL_SERVICE)
            .setSmallIcon(R.drawable.ic_trade_notification)
            .setContentTitle(if (researchOnly) "Trade Signal Lab • بحث فقط" else "Trade Signal Lab")
            .setContentText(if (researchOnly) "لا توجد أوامر تداول. ${researchBlocker.ifBlank { "بوابة التنفيذ غير مستوفاة" }}" else "مراقبة الصفقات")
            .setOngoing(true).setOnlyAlertOnce(true).build())
        if (!monitorEnabled) {
            stopSelf()
            return
        }
        scope.launch {
            var failures = 0
            while (isActive) {
                runCatching { pollOpportunity() }
                // A 45 second idle cadence, a 10 second one only while a candidate is waiting
                // on the user, doubling back to four minutes when the server cannot be reached,
                // and never faster than a broker throttle allows.
                failures = if (serverHealthy) 0 else minOf(failures + 1, 4)
                val candidateWaiting = lastCandidateId.isNotBlank()
                delay(
                    RequestPacing.pollDelayMs(
                        failures,
                        RequestPacing.armedPollIntervalMs(candidateWaiting),
                        BrokerThrottleGate.throttledUntil(),
                        System.currentTimeMillis(),
                    )
                )
            }
        }
    }

    private fun pollOpportunity() {
        val prefs = getSharedPreferences("trade_signal_settings", MODE_PRIVATE)
        val base = prefs.getString("backend_url", "").orEmpty()
        val api = SecureTokenStore.readApiToken(this)
        if (base.isBlank() || api.isBlank()) return
        TradeApiClient.setApiToken(api)
        // Background polling is also fail-closed: never query/approve opportunities while the API is asleep.
        val connectionPrefs = getSharedPreferences("trade_signal_settings", MODE_PRIVATE)
        try {
            TradeApiClient.checkServerHealth(base)
            serverHealthy = true
            val hadState = connectionPrefs.contains("last_server_connected")
            val wasConnected = connectionPrefs.getBoolean("last_server_connected", false)
            connectionPrefs.edit().putBoolean("last_server_connected", true)
                .putBoolean("blitz_wake_notification_shown", false).apply()
            TradeDashboardWidget.updateAll(this)
            if (!hadState || !wasConnected) postConnectionNotification(this, true)
        } catch (e: BlitzServerAsleepException) {
            serverHealthy = false
            val wasConnected = connectionPrefs.getBoolean("last_server_connected", false)
            if (wasConnected) postConnectionNotification(this, false)
            connectionPrefs.edit().putBoolean("last_server_connected", false).apply()
            TradeDashboardWidget.updateAll(this)
            postServerWakeRequiredNotification(this, base)
            return
        } catch (_: Exception) {
            serverHealthy = false
            val wasConnected = connectionPrefs.getBoolean("last_server_connected", false)
            if (wasConnected) postConnectionNotification(this, false)
            connectionPrefs.edit().putBoolean("last_server_connected", false).apply()
            TradeDashboardWidget.updateAll(this)
            return
        }
        runCatching { pollJournal(base, connectionPrefs) }
        val pending = TradeApiClient.autoLivePending(base)
        if (!pending.optBoolean("pending", false)) {
            clearPendingWidgetCandidate(connectionPrefs)
            return
        }
        val c = pending.optJSONObject("candidate") ?: run {
            clearPendingWidgetCandidate(connectionPrefs)
            return
        }
        val id = c.optString("candidate_id")
        if (id.isBlank()) {
            clearPendingWidgetCandidate(connectionPrefs)
            return
        }
        connectionPrefs.edit().putString("widget_pending_candidate", c.toString()).apply()
        TradeDashboardWidget.updateAll(this)
        if (id == lastCandidateId) return
        lastCandidateId = id
        showOpportunity(c)
    }

    private fun clearPendingWidgetCandidate(prefs: android.content.SharedPreferences) {
        val previous = runCatching { JSONObject(prefs.getString("widget_pending_candidate", "{}") ?: "{}") }.getOrDefault(JSONObject())
        val previousId = previous.optString("candidate_id")
        if (previousId.isNotBlank()) getSystemService(NotificationManager::class.java).cancel(previousId.hashCode())
        prefs.edit().remove("widget_pending_candidate").apply()
        lastCandidateId = ""
        TradeDashboardWidget.updateAll(this)
    }

    private fun pollJournal(base: String, prefs: android.content.SharedPreferences) {
        val accountMode = prefs.getString("live_account_mode", "demo")?.takeIf { it in setOf("demo", "real") } ?: "demo"
        val response = TradeApiClient.exnessLiveJournal(base, accountMode, 100)
        val requests = response.optJSONArray("requests") ?: JSONArray()
        // Bound upstream reconciliation work per poll. Update the already-fetched
        // journal rows from each read-only operation response instead of refetching
        // the entire journal immediately after up to 100 individual GET requests.
        val finalStates = setOf("confirmed", "rejected", "failed", "closed")
        var reconciledCount = 0
        for (i in 0 until requests.length()) {
            if (reconciledCount >= 5) break
            val item = requests.optJSONObject(i) ?: continue
            val operationId = item.optString("operation_id")
            val status = item.optString("status", "unknown").lowercase()
            if (operationId.matches(Regex("[0-9]{1,20}")) && status !in finalStates) {
                reconciledCount++
                runCatching {
                    val statusPayload = TradeApiClient.exnessLiveOperationStatus(base, operationId, accountMode)
                    val operation = statusPayload.optJSONObject("operation")
                    val returnedId = operation?.optString("operation_id").orEmpty()
                    if (operation != null && returnedId == operationId) {
                        val updatedStatus = operation.optString("status").lowercase()
                        if (updatedStatus.isNotBlank()) item.put("status", updatedStatus)
                    }
                }
            }
        }
        val baselineKey = "journal_baseline_initialized_$accountMode"
        val baselineReady = prefs.getBoolean(baselineKey, false)
        val editor = prefs.edit()

        for (i in 0 until requests.length()) {
            val item = requests.optJSONObject(i) ?: continue
            val key = item.optString("idempotency_key")
                .ifBlank { item.optString("operation_id") }
                .ifBlank { item.optString("instrument") + ":" + item.optString("created_at") }
            if (key.isBlank()) continue

            val status = item.optString("status", "unknown").lowercase()
            val prefKey = "journal_status_" + accountMode + "_" + key.hashCode()
            val previous = prefs.getString(prefKey, null)

            if (baselineReady && previous != null && previous != status) {
                showJournalStatusNotification(item, status, key)
            } else if (baselineReady && previous == null) {
                // A newly appearing journal record is announced once.
                showJournalStatusNotification(item, status, key)
            }
            editor.putString(prefKey, status)
        }
        editor.putBoolean(baselineKey, true).apply()
    }

    private fun showJournalStatusNotification(item: JSONObject, status: String, key: String) {
        val instrument = item.optString("instrument", "أداة غير محددة")
        val side = item.optString("side", "").uppercase()
        val idempotencyKey = item.optString("idempotency_key")
        val account = if (idempotencyKey.startsWith("real:")) "الحساب الحقيقي" else if (idempotencyKey.startsWith("demo:")) "الحساب التجريبي" else "حساب غير محدد"
        val label = when (status) {
            "confirmed" -> "تم تأكيد تنفيذ الطلب"
            "closed" -> "تم إغلاق العملية"
            "rejected" -> "تم رفض الطلب"
            "failed" -> "فشل تنفيذ الطلب"
            "pending" -> "العملية قيد الانتظار"
            "accepted" -> "تم قبول الطلب"
            "reserved" -> "تم تسجيل طلب العملية"
            else -> "تغيرت حالة العملية إلى $status"
        }
        val open = PendingIntent.getActivity(
            this, 8803,
            Intent(this, MainActivity::class.java)
                .putExtra("open_screen", "trades")
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val notification = NotificationCompat.Builder(this, CHANNEL_JOURNAL)
            .setSmallIcon(R.drawable.ic_trade_notification)
            .setContentTitle(label)
            .setSubText("Exness • $account")
            .setContentText("$instrument • $side")
            .setStyle(NotificationCompat.BigTextStyle().bigText("$label\nالحساب: $account\nالأداة: $instrument\nالاتجاه: $side\nتحقق من الحالة النهائية داخل Exness عند الحاجة."))
            .setContentIntent(open)
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setColor(0xFF20C997.toInt())
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .build()
        getSystemService(NotificationManager::class.java)
            .notify(("journal:" + key + ":" + status).hashCode(), notification)
    }

    private fun showOpportunity(c: JSONObject) {
        val id = c.optString("candidate_id")
        val side = when (c.optString("direction").ifBlank { c.optString("side") }.uppercase()) {
            "BUY" -> "شراء"
            "SELL" -> "بيع"
            else -> ""
        }
        val instrument = c.optString("instrument").ifBlank { "زوج" }
        val accountMode = c.optString("account_mode").lowercase()
        val validAccountMode = accountMode in setOf("demo", "real")
        val selectedAccountMode = getSharedPreferences("trade_signal_settings", Context.MODE_PRIVATE)
            .getString("live_account_mode", "").orEmpty().lowercase()
        val accountLabel = if (accountMode == "real") "حقيقي" else "تجريبي"
        val title = "$instrument $side · $accountLabel"
        val lines = mutableListOf<String>()
        val volume = c.optString("volume").takeIf { it.isNotBlank() }
        val entry = c.optString("entry").takeIf { it.isNotBlank() }
        if (volume != null || entry != null) {
            lines += listOfNotNull(volume?.let { "الحجم $it" }, entry?.let { "الدخول $it" }).joinToString(" · ")
        }
        val stop = c.optString("stop_loss").takeIf { it.isNotBlank() }
        val target = c.optString("take_profit").takeIf { it.isNotBlank() }
        if (stop != null || target != null) {
            lines += listOfNotNull(stop?.let { "وقف $it" }, target?.let { "هدف $it" }).joinToString(" · ")
        }
        // The candidate carries agreement rather than a probability, so that is what it says.
        val agreement = c.optDouble("strategy_agreement_ratio", Double.NaN)
        if (!agreement.isNaN()) {
            lines += "اتفاق الاستراتيجيات ${"%.2f".format(agreement)}"
        }
        val votes = c.optJSONObject("strategy_votes")
        if (votes != null) {
            val buy = votes.optInt("BUY", 0)
            val sell = votes.optInt("SELL", 0)
            if (buy + sell > 0) lines += "$buy شراء و$sell بيع من العائلات"
        }
        val expiresAt = c.optLong("expires_at", 0L)
        if (expiresAt > 0L) {
            val minutes = ((expiresAt - System.currentTimeMillis() / 1000L) / 60L).coerceAtLeast(0L)
            lines += if (minutes > 0) "ينتهي بعد $minutes دقيقة" else "بينتهي دلوقتي"
        }
        val body = lines.joinToString("\n")
        val yes = PendingIntent.getBroadcast(this, id.hashCode(), Intent(this, TradeOpportunityActionReceiver::class.java)
            .setAction(ACTION_APPROVE).putExtra(EXTRA_CANDIDATE_ID, id).putExtra("account_mode", accountMode), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val no = PendingIntent.getBroadcast(this, id.hashCode() xor 0x55aa, Intent(this, TradeOpportunityActionReceiver::class.java)
            .setAction(ACTION_REJECT).putExtra(EXTRA_CANDIDATE_ID, id).putExtra("account_mode", accountMode), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val open = PendingIntent.getActivity(this, 8802, Intent(this, MainActivity::class.java)
            .putExtra("open_screen", "trades")
            .putExtra("candidate_id", id)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(this, CHANNEL_OPPORTUNITY)
            .setSmallIcon(android.R.drawable.stat_notify_more).setContentTitle(title).setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setContentIntent(open).setAutoCancel(false).setOnlyAlertOnce(true)
            .setTimeoutAfter(10 * 60_000L).setPriority(NotificationCompat.PRIORITY_MAX)
            .setCategory(NotificationCompat.CATEGORY_ALARM).setColor(0xFF20C997.toInt())
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .apply {
                if (validAccountMode && accountMode == "demo" && selectedAccountMode == accountMode) {
                    addAction(android.R.drawable.checkbox_on_background, "موافقة على الصفقة", yes)
                    addAction(android.R.drawable.ic_delete, "رفض الصفقة", no)
                }
            }.build()
        getSystemService(NotificationManager::class.java).notify(id.hashCode(), n)
    }

    private fun createChannels() {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL_SERVICE, "مراقبة التداول بالخلفية", NotificationManager.IMPORTANCE_LOW))
        nm.createNotificationChannel(NotificationChannel(CHANNEL_OPPORTUNITY, "فرص التداول والموافقة", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "موافقة أو رفض فرص التداول"
            enableVibration(true)
        })
        nm.createNotificationChannel(NotificationChannel(CHANNEL_JOURNAL, "تحديثات سجل الصفقات", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "تحديثات تنفيذ وإغلاق الصفقات"
            enableVibration(true)
        })
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        const val CHANNEL_SERVICE = "tsl_background_service"
        const val CHANNEL_OPPORTUNITY = "tsl_trade_opportunities"
        const val CHANNEL_JOURNAL = "tsl_trade_journal"
        const val ACTION_APPROVE = "com.example.tradesignallab.APPROVE_TRADE"
        const val ACTION_REJECT = "com.example.tradesignallab.REJECT_TRADE"
        const val EXTRA_CANDIDATE_ID = "candidate_id"
        fun start(context: Context) {
            val i = Intent(context, TradeOpportunityService::class.java)
            context.startForegroundService(i)
        }
        fun stop(context: Context) { context.stopService(Intent(context, TradeOpportunityService::class.java)) }
    }
}

class TradeOpportunityActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val pendingResult = goAsync()
        CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            try {
                val id = intent.getStringExtra(TradeOpportunityService.EXTRA_CANDIDATE_ID).orEmpty()
                val accountMode = intent.getStringExtra("account_mode").orEmpty().lowercase()
                if (accountMode !in setOf("demo", "real")) throw IllegalStateException("حساب الفرصة غير محدد؛ افتح التطبيق للمراجعة")
                if (accountMode != "demo") {
                    throw IllegalStateException("قرارات الإشعار والويدجت متاحة للحساب التجريبي فقط؛ افتح التطبيق للمراجعة")
                }
                val prefs = context.getSharedPreferences("trade_signal_settings", Context.MODE_PRIVATE)
                val base = prefs.getString("backend_url", "").orEmpty()
                TradeApiClient.setApiToken(SecureTokenStore.readApiToken(context))
                if (base.isNotBlank()) TradeApiClient.checkServerHealth(base)
                val manager = context.getSystemService(NotificationManager::class.java)
                when (intent.action) {
                    TradeOpportunityService.ACTION_APPROVE -> {
                        // Same rule as the in-app path: a Demo approval needs the app key and
                        // the explicit confirm, a Real approval still needs the saved token.
                        val confirmation = SecureTokenStore.readTradeConfirmation(context)
                        if (base.isBlank()) throw IllegalStateException("مفيش اتصال بالخادم؛ افتح التطبيق")
                        if (accountMode == "real" && confirmation.length < 32) {
                            throw IllegalStateException("الحساب الحقيقي يحتاج رمز تأكيد التنفيذ؛ افتح التطبيق")
                        }
                        val result = TradeApiClient.autoLiveApprove(base, confirmation, id, accountMode)
                        manager.cancel(id.hashCode())
                        prefs.edit().remove("widget_pending_candidate").apply()
                        TradeDashboardWidget.updateAll(context)
                        postLiveTradingNotification(context, "تم إرسال طلب الصفقة بعد موافقتك", "${result.optString("decision")} • تحقق من حالة التنفيذ النهائية في Exness")
                    }
                    TradeOpportunityService.ACTION_REJECT -> {
                        if (base.isNotBlank()) TradeApiClient.autoLiveReject(base, id, accountMode)
                        manager.cancel(id.hashCode())
                        prefs.edit().remove("widget_pending_candidate").apply()
                        TradeDashboardWidget.updateAll(context)
                    }
                }
            } catch (e: Exception) {
                postLiveTradingNotification(context, "تعذر تنفيذ قرار الصفقة", e.message ?: "افتح التطبيق للتحقق")
            } finally { pendingResult.finish() }
        }
    }
}
