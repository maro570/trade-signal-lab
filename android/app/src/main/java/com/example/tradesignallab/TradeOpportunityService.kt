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
    @Volatile private var serverChecked = false
    @Volatile private var engineArmed = false
    @Volatile private var approvalRequired = true
    @Volatile private var researchOnly = false
    @Volatile private var pendingLabel = ""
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
        startForeground(StatusNotification.NOTIFICATION_ID, statusNotification())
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
            serverChecked = true
            connectionPrefs.edit().putBoolean("last_server_connected", true).apply()
            readEngineState(base, connectionPrefs)
            TradeDashboardWidget.updateAll(this)
            updateStatusNotification()
        } catch (e: BlitzServerAsleepException) {
            serverHealthy = false
            serverChecked = true
            connectionPrefs.edit().putBoolean("last_server_connected", false).apply()
            TradeDashboardWidget.updateAll(this)
            updateStatusNotification()
            return
        } catch (_: Exception) {
            serverHealthy = false
            serverChecked = true
            connectionPrefs.edit().putBoolean("last_server_connected", false).apply()
            TradeDashboardWidget.updateAll(this)
            updateStatusNotification()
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
        val label = pendingLabelOf(c)
        if (label != pendingLabel) {
            pendingLabel = label
            updateStatusNotification()
        }
        if (id == lastCandidateId) return
        lastCandidateId = id
        showOpportunity(c)
    }

    /** What the status line says while a trade waits: the trade, in one short phrase. */
    private fun pendingLabelOf(c: JSONObject): String {
        val side = when (c.optString("direction").ifBlank { c.optString("side") }.uppercase()) {
            "BUY" -> "شراء"
            "SELL" -> "بيع"
            else -> ""
        }
        val instrument = c.optString("instrument").ifBlank { "زوج" }
        val volume = c.optString("volume").takeIf { it.isNotBlank() }?.let { "$it لوت" }
        return listOfNotNull(instrument, side.takeIf { it.isNotBlank() }, volume).joinToString(" ")
    }

    /** Armed, approval mode and research-only, as the server reports them. */
    private fun readEngineState(base: String, prefs: android.content.SharedPreferences) {
        val accountMode = prefs.getString("live_account_mode", "demo")
            ?.takeIf { it in setOf("demo", "real") } ?: "demo"
        runCatching { TradeApiClient.autoLiveStatus(base, accountMode) }.onSuccess { status ->
            engineArmed = status.optBoolean("armed", false)
            approvalRequired = status.optBoolean("require_trade_approval", true)
            researchOnly = status.optBoolean("research_only", false)
        }
    }

    /** The status toolbar: one line, always the current state, never a second entry. */
    private fun statusNotification(): Notification {
        val text = StatusNotification.describe(
            EngineStatus(
                serverReachable = serverHealthy,
                armed = engineArmed,
                checked = serverChecked,
                researchOnly = researchOnly,
                approvalRequired = approvalRequired,
                pendingCandidate = pendingLabel,
                note = StatusNote.read(this),
            )
        )
        val open = PendingIntent.getActivity(
            this, 8800,
            Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, CHANNEL_SERVICE)
            .setSmallIcon(R.drawable.ic_trade_notification)
            .setContentTitle(text.title)
            .setContentText(text.text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text.text))
            .setContentIntent(open)
            .setOngoing(true).setOnlyAlertOnce(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .build()
    }

    private fun updateStatusNotification() {
        getSystemService(NotificationManager::class.java)
            .notify(StatusNotification.NOTIFICATION_ID, statusNotification())
    }

    private fun clearPendingWidgetCandidate(prefs: android.content.SharedPreferences) {
        val previous = runCatching { JSONObject(prefs.getString("widget_pending_candidate", "{}") ?: "{}") }.getOrDefault(JSONObject())
        val previousId = previous.optString("candidate_id")
        if (previousId.isNotBlank()) getSystemService(NotificationManager::class.java).cancel(previousId.hashCode())
        prefs.edit().remove("widget_pending_candidate").apply()
        lastCandidateId = ""
        if (pendingLabel.isNotBlank()) {
            pendingLabel = ""
            updateStatusNotification()
        }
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
        // The last seen status of each operation is kept as a record, not as a trigger:
        // journal changes no longer produce a notification of their own.
        val editor = prefs.edit()
        for (i in 0 until requests.length()) {
            val item = requests.optJSONObject(i) ?: continue
            val key = item.optString("idempotency_key")
                .ifBlank { item.optString("operation_id") }
                .ifBlank { item.optString("instrument") + ":" + item.optString("created_at") }
            if (key.isBlank()) continue
            editor.putString("journal_status_" + accountMode + "_" + key.hashCode(),
                item.optString("status", "unknown").lowercase())
        }
        editor.apply()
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
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        const val CHANNEL_SERVICE = "tsl_background_service"
        const val CHANNEL_OPPORTUNITY = "tsl_trade_opportunities"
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
                        StatusNote.record(context, "تم إرسال طلبك · ${result.optString("decision").take(40)}")
                    }
                    TradeOpportunityService.ACTION_REJECT -> {
                        if (base.isNotBlank()) TradeApiClient.autoLiveReject(base, id, accountMode)
                        manager.cancel(id.hashCode())
                        prefs.edit().remove("widget_pending_candidate").apply()
                        TradeDashboardWidget.updateAll(context)
                    }
                }
            } catch (e: Exception) {
                StatusNote.record(context, "تعذر تنفيذ قرارك: ${(e.message ?: "افتح التطبيق").take(100)}")
            } finally { pendingResult.finish() }
        }
    }
}
