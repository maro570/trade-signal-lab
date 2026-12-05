package com.example.tradesignallab

import android.content.Context
import android.content.Intent
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.os.Build
import android.os.Bundle
import android.net.Uri
import android.provider.Settings as AndroidSettings
import androidx.core.content.FileProvider
import java.io.FileOutputStream
import java.security.MessageDigest
import android.os.Environment
import android.content.ContentValues
import android.provider.MediaStore
import java.io.File
import androidx.activity.ComponentActivity
import androidx.core.app.NotificationCompat
import androidx.activity.compose.setContent
import androidx.activity.compose.BackHandler
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.background
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.animateContentSize
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.graphics.Brush
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.ShowChart
import androidx.compose.material.icons.filled.QueryStats
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.SystemUpdate
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

class MainActivity : ComponentActivity() {
    private lateinit var eventsNotificationPermissionLauncher: ActivityResultLauncher<String>
    private var navigateHomeOnNewIntent: (() -> Unit)? = null
    private var returnedFromBackground = false

    fun setHomeNavigationHandler(handler: (() -> Unit)?) {
        navigateHomeOnNewIntent = handler
    }

    override fun onPause() {
        returnedFromBackground = true
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        if (returnedFromBackground) {
            returnedFromBackground = false
            navigateHomeOnNewIntent?.invoke()
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        navigateHomeOnNewIntent?.invoke()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Persistently schedule best-effort health probes even when the dashboard is not open.
        BackendKeepAliveWorker.ensureScheduled(this)
        TradeDashboardWidget.updateAll(this)
        eventsNotificationPermissionLauncher = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }
        // Fail-safe on a fresh launch only; do not stop an active session during configuration recreation.
        // A process restart requires a fresh user action before monitoring or execution resumes.
        if (savedInstanceState == null) {
            getSharedPreferences("trade_signal_settings", MODE_PRIVATE).edit()
                .putBoolean("live_auto_monitor_enabled", false).apply()
            TradeOpportunityService.stop(this)
        }
        window.statusBarColor = android.graphics.Color.rgb(7, 17, 31)
        window.navigationBarColor = android.graphics.Color.rgb(7, 17, 31)
        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    primary = Color(0xFF38DDAA),
                    onPrimary = Color(0xFF00281E),
                    primaryContainer = Color(0xFF0B4D3E),
                    onPrimaryContainer = Color(0xFFBFF5E3),
                    secondary = Color(0xFFA9BEFF),
                    onSecondary = Color(0xFF0B1B4D),
                    secondaryContainer = Color(0xFF22406B),
                    onSecondaryContainer = Color(0xFFE4EDFF),
                    tertiary = Color(0xFFFFD27A),
                    onTertiary = Color(0xFF3B2A00),
                    background = Color(0xFF06101E),
                    onBackground = Color(0xFFF3F7FC),
                    surface = Color(0xFF101E30),
                    onSurface = Color(0xFFF3F7FC),
                    surfaceVariant = Color(0xFF1B2B40),
                    onSurfaceVariant = Color(0xFFD2DFEC),
                    surfaceContainerLowest = Color(0xFF050D17),
                    surfaceContainerLow = Color(0xFF0D2032),
                    surfaceContainer = Color(0xFF0F2033),
                    surfaceContainerHigh = Color(0xFF142840),
                    surfaceContainerHighest = Color(0xFF1B3350),
                    error = Color(0xFFFF6B81),
                    onError = Color(0xFF3D0010),
                    errorContainer = Color(0xFF5C1A29),
                    onErrorContainer = Color(0xFFFFD9DF),
                    outline = Color(0xFF8CA3BA),
                    outlineVariant = Color(0xFF34506C)
                )
            ) { TradeDashboard() }
        }
    }

    fun requestTradeEventNotifications() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            eventsNotificationPermissionLauncher.launch(android.Manifest.permission.POST_NOTIFICATIONS)
        }
    }

}

@Composable
private fun TradeDashboard() {
    val context = LocalContext.current
    val activity = context as? MainActivity
    val scope = rememberCoroutineScope()
    val prefs = remember { context.getSharedPreferences("trade_signal_settings", Context.MODE_PRIVATE) }
    var baseUrl by remember { mutableStateOf(prefs.getString("backend_url", null)?.trim()?.takeIf { it.isNotEmpty() } ?: "https://bakar.prod.page") }
    var backendApiToken by remember { mutableStateOf(SecureTokenStore.readApiToken(context)) }
    var backendStatus by remember { mutableStateOf("لم يتم الاتصال بالمحرك بعد") }
    var serverStatusTitle by remember { mutableStateOf("لم يتم فحص الخادم") }
    var serverStatusDetail by remember { mutableStateOf("سيبدأ فحص الاتصال تلقائيًا.") }
    var serverLatencyMs by remember { mutableStateOf<Long?>(null) }
    var serverLastCheck by remember { mutableStateOf("") }
    var serverConnected by remember { mutableStateOf(false) }
    val connectionAccent by animateColorAsState(
        targetValue = if (serverConnected) Color(0xFF42E6AE) else Color(0xFFFF7187),
        label = "connection-accent"
    )
    var serverProbeTrigger by remember { mutableIntStateOf(0) }
    var analysisText by remember { mutableStateOf("لا توجد نتيجة تحليل بعد") }
    var aiReviewText by remember { mutableStateOf("يختار الخادم مزود AI واحدًا للمراجعة، مع تدوير الاستخدام والانتقال إلى بديل عند نفاد الحصة أو فشل الاتصال.") }
    var appConfigToken by remember { mutableStateOf(SecureTokenStore.readAppConfigToken(context)) }
    var appUpdateStatus by remember { mutableStateOf("تحقق من وجود إصدار أحدث للتطبيق.") }
    var appUpdateInfo by remember { mutableStateOf<JSONObject?>(null) }
    var appUpdateBusy by remember { mutableStateOf(false) }
    var mlResearchText by remember { mutableStateOf("نموذج ML المحلي اختياري ويتطلب 320 شمعة وتثبيت requirements-ml.txt على الخادم.") }
    var chronosForecastText by remember { mutableStateOf("Chronos-2 اختياري ويتطلب تثبيت requirements-ml-chronos2.txt وتنزيل أوزان النموذج عند أول طلب.") }
    var ttmForecastText by remember { mutableStateOf("TinyTimeMixer اختياري ويتطلب تثبيت requirements-ml-ttm.txt وتنزيل checkpoint عند أول طلب، ويحتاج 512 شمعة.") }
    var unifiedComparisonText by remember { mutableStateOf("المقارنة الموحدة تفصل نماذج تصنيف الاتجاه عن نماذج توقع السعر، ولا تخلط مقاييسهما.") }
    var forecastEvaluationText by remember { mutableStateOf("تقييم rolling-origin يقارن التوقع بالسعر الذي تحقق لاحقًا باستخدام MAE وsMAPE ودقة الاتجاه.") }
    var exnessApiStatusText by remember { mutableStateOf("لم يتم فحص Exness Trading API بعد.") }
    var exnessUniverseAuditText by remember { mutableStateOf("احفظ بيانات حساب Exness أولاً، ثم افحص الأدوات المتاحة عبر API.") }
    var exnessUniverseNextCursor by remember { mutableStateOf(prefs.getInt("exness_universe_cursor_demo", 0)) }
    var exnessUniverseAuditTrigger by remember { mutableIntStateOf(0) }
    var exnessAccountMode by remember { mutableStateOf(prefs.getString("exness_account_mode", "demo") ?: "demo") }
    var exnessApiKeyInput by remember { mutableStateOf("") }
    var exnessPrivateKeyInput by remember { mutableStateOf("") }
    var exnessAccountIdInput by remember { mutableStateOf("") }
    var exnessGatewayInput by remember { mutableStateOf("https://api.exness.com") }
    var exnessCredentialSaveText by remember { mutableStateOf("أدخل بيانات API من Exness لحفظها على الخادم.") }
    var autoLiveStatusText by remember { mutableStateOf("التداول التلقائي الحي متوقف.") }
    var autoLiveRealAck by remember { mutableStateOf(false) }
    var autoLiveAiProvider by remember { mutableStateOf(prefs.getString("auto_live_ai_provider", "") ?: "") }
    var recordForecastObservation by remember { mutableStateOf(false) }
    var lastAnalysis by remember { mutableStateOf<JSONObject?>(null) }
    var connectionNotificationState by remember { mutableStateOf<Boolean?>(null) }
    var exnessDataConnected by remember { mutableStateOf(false) }
    var startStopMessage by remember { mutableStateOf("جاهز. اضغط تشغيل لتهيئة محرك التداول.") }
    var showAccountSettings by remember { mutableStateOf(false) }
    var showLiveTradingSettings by remember { mutableStateOf(false) }
    var showLiveActivationConfirm by remember { mutableStateOf(false) }
    var liveAccountMode by remember { mutableStateOf(prefs.getString("live_account_mode", "demo") ?: "demo") }
    var liveConfirmToken by remember { mutableStateOf(SecureTokenStore.readAppConfigToken(context).ifBlank { SecureTokenStore.readTradeConfirmation(context) }) }
    var activeScreen by remember { mutableStateOf("home") }
    DisposableEffect(activity) {
        activity?.setHomeNavigationHandler { activeScreen = "home" }
        onDispose { activity?.setHomeNavigationHandler(null) }
    }
    BackHandler(
        enabled = activeScreen != "home" || showAccountSettings || showLiveTradingSettings || showLiveActivationConfirm
    ) {
        when {
            showLiveActivationConfirm -> showLiveActivationConfirm = false
            showLiveTradingSettings -> showLiveTradingSettings = false
            showAccountSettings -> showAccountSettings = false
            activeScreen != "home" -> activeScreen = "home"
        }
    }
    var liveInstrument by remember { mutableStateOf("EURUSD") }
    var liveTimeframe by remember { mutableStateOf("5m") }
    var scanAllAssets by remember { mutableStateOf(prefs.getBoolean("live_scan_all_assets", true)) }
    var liveMinScore by remember { mutableStateOf("90") }
    var liveVolume by remember { mutableStateOf(prefs.getString("live_position_value", "100.00") ?: "100.00") }
    var liveAccountCurrency by remember { mutableStateOf(prefs.getString("live_account_currency", "—") ?: "—") }
    var realAutoExecuteWithoutApproval by remember { mutableStateOf(prefs.getBoolean("real_auto_execute_without_approval", false)) }
    var liveStatusText by remember { mutableStateOf("لم يتم فحص حالة التداول الحقيقي بعد.") }
    var liveJournalItems by remember { mutableStateOf(listOf<JSONObject>()) }
    var liveJournalMessage by remember { mutableStateOf("يتم تحديث سجل طلبات التنفيذ تلقائياً.") }
    var brokerDealItems by remember { mutableStateOf(listOf<JSONObject>()) }
    var brokerDealsMessage by remember { mutableStateOf("سجل Exness التاريخي لم يتم تحميله بعد.") }
    var historyAccountMode by remember { mutableStateOf(prefs.getString("history_account_mode", "demo") ?: "demo") }
    var historyInstrumentFilter by remember { mutableStateOf("الكل") }
    var historyTimeframeFilter by remember { mutableStateOf("الكل") }
    var liveBusy by remember { mutableStateOf(false) }
    var liveArmed by remember { mutableStateOf(false) }
    var accountSaveBusy by remember { mutableStateOf(false) }
    var accountSaveStatus by remember { mutableStateOf("بيانات الحساب تُحفظ على الخادم المشفر.") }
    var realAccountSummary by remember { mutableStateOf("لم يتم تحميل رصيد الحساب الحقيقي بعد.") }
    var demoAccountSummary by remember { mutableStateOf("لم يتم تحميل رصيد الحساب التجريبي بعد.") }
    var supervisorStatusText by remember { mutableStateOf("مراقبة الذكاء الاصطناعي لم تبدأ بعد.") }
    var supervisorJournalText by remember { mutableStateOf("سجل التعلم لم يتم تحميله بعد.") }
    var supervisorReviewText by remember { mutableStateOf("ستظهر هنا مراجعة مزودي AI المجهزين لحالة الخادم والمحركات والتجارب.") }
    var supervisorReviewBusy by remember { mutableStateOf(false) }
    var chatProvider by remember { mutableStateOf(prefs.getString("ai_chat_provider", "local")?.takeIf { it in setOf("local", "gemini", "groq", "cloudflare", "zai") } ?: "local") }
    var eligibleAiProviders by remember { mutableStateOf(emptySet<String>()) }
    var aiProviderSnapshot by remember { mutableStateOf<JSONObject?>(null) }
    var chatInput by remember { mutableStateOf("") }
    var chatBusy by remember { mutableStateOf(false) }
    var chatStatus by remember { mutableStateOf("المحادثة تبدأ بالعقل المحلي على الخادم. يمكنك اختيار مزود خارجي يدويًا عند الحاجة؛ لا يمتلك المساعد صلاحية تنفيذ الصفقات أو تغيير الإعدادات.") }
    var statsForecast by remember { mutableStateOf<JSONObject?>(null) }
    var statsRuntime by remember { mutableStateOf<JSONObject?>(null) }
    var statsProviders by remember { mutableStateOf<JSONObject?>(null) }
    var statsStrategies by remember { mutableStateOf<JSONArray?>(null) }
    var strategyConfig by remember { mutableStateOf<JSONObject?>(null) }
    var strategyConfigHistory by remember { mutableStateOf(JSONArray()) }
    var strategyConfigStatus by remember { mutableStateOf("إعدادات الاستراتيجيات لم تُحمّل بعد.") }
    var strategyConfigBusy by remember { mutableStateOf(false) }
    var engineConfig by remember { mutableStateOf<JSONObject?>(null) }
    var engineConfigHistory by remember { mutableStateOf(JSONArray()) }
    var engineConfigStatus by remember { mutableStateOf("إعدادات المحركات لم تُحمّل بعد.") }
    var engineConfigBusy by remember { mutableStateOf(false) }
    var demoOptimization by remember { mutableStateOf<JSONObject?>(null) }
    var demoOptimizationStatus by remember { mutableStateOf("اقتراحات التحسين لم تُحمّل بعد.") }
    var learningProposalItems by remember { mutableStateOf(JSONArray()) }
    var learningProposalBusy by remember { mutableStateOf(false) }
    var learningProposalStatus by remember { mutableStateOf("لم يتم تحميل مقترحات التعلم بعد.") }
    var realHistorySnapshot by remember { mutableStateOf<JSONObject?>(null) }
    var realHistoryStatusText by remember { mutableStateOf("سجل Real لم يُفحص بعد.") }
    var realHistoryBusy by remember { mutableStateOf(false) }
    var localRealReviewText by remember { mutableStateOf("لم تُشغّل مراجعة Real بالعقل المحلي بعد.") }
    var localRealReviewBusy by remember { mutableStateOf(false) }
    var localProjectReviewText by remember { mutableStateOf("لم تُشغّل مراجعة المشروع الشاملة بعد.") }
    var localProjectReviewBusy by remember { mutableStateOf(false) }
    var localStrategyReviewText by remember { mutableStateOf("لم تُشغّل مراجعة العقل المحلي لنتائج Demo بعد.") }
    var localStrategyReviewBusy by remember { mutableStateOf(false) }
    var localStrategyReviewCompleted by remember { mutableStateOf(false) }
    var statsAiEvents by remember { mutableStateOf<JSONArray?>(null) }
    var supervisorEvents by remember { mutableStateOf(JSONArray()) }
    var statsLoadText by remember { mutableStateOf("لم يتم تحميل تقارير الأداء بعد.") }
    var statsLoading by remember { mutableStateOf(false) }
    var statsRefreshTrigger by remember { mutableIntStateOf(0) }
    var chatMessages by remember {
        mutableStateOf(runCatching {
            val saved = JSONArray(prefs.getString("ai_chat_messages", "[]") ?: "[]")
            (0 until saved.length()).mapNotNull { saved.optJSONObject(it)?.let { item -> JSONObject(item.toString()) } }
        }.getOrDefault(emptyList()))
    }

    LaunchedEffect(activeScreen, baseUrl, backendApiToken) {
        if (activeScreen == "ai_chat") {
            while (true) {
                val snapshot = withContext(Dispatchers.IO) {
                    runCatching {
                        TradeApiClient.setApiToken(backendApiToken)
                        TradeApiClient.aiProviderStatus(baseUrl)
                    }
                }
                snapshot.onSuccess { payload ->
                    aiProviderSnapshot = payload
                    val policy = payload.optJSONObject("free_tier_policy") ?: JSONObject()
                    val allowed = policy.optJSONArray("eligible_providers") ?: JSONArray()
                    val providerRows = payload.optJSONObject("providers") ?: JSONObject()
                    val primary = setOf("local", "gemini", "groq", "cloudflare", "zai")
                    eligibleAiProviders = (0 until allowed.length()).mapNotNull { allowed.optString(it) }
                        .filter { it in primary && providerRows.optJSONObject(it)?.optBoolean("configured", false) == true }
                        .toSet()
                    if (chatProvider != "auto" && chatProvider != "local" && chatProvider !in eligibleAiProviders) {
                        chatProvider = "auto"
                        prefs.edit().putString("ai_chat_provider", "auto").apply()
                    }
                }
                delay(30_000L)
            }
        }
    }

    LaunchedEffect(liveAccountMode, liveArmed, serverConnected) {
        prefs.edit()
            .putString("live_account_mode", liveAccountMode)
            .putBoolean("live_auto_monitor_enabled", liveArmed)
            .putBoolean("last_server_connected", serverConnected)
            .apply()
        TradeDashboardWidget.updateAll(context)
    }

    LaunchedEffect(baseUrl, backendApiToken, appConfigToken) {
        while (true) {
            var supervisorStatusLoaded = false
            if (appConfigToken.isBlank()) {
                supervisorStatusText = "أدخل رمز إدارة الخادم في الإعدادات لتفعيل المراقبة."
            } else {
                val result = withContext(Dispatchers.IO) {
                    runCatching {
                        TradeApiClient.setApiToken(backendApiToken)
                        TradeApiClient.aiSupervisorStatus(baseUrl, appConfigToken)
                    }
                }
                supervisorStatusLoaded = result.isSuccess
                result.onSuccess { payload ->
                    val journal = payload.optJSONObject("supervisor") ?: JSONObject()
                    val automaticReview = payload.optJSONObject("automatic_review") ?: JSONObject()
                    val configuredProviders = automaticReview.optJSONObject("providers") ?: JSONObject()
                    val chatProviders = payload.optJSONObject("chat_providers") ?: configuredProviders
                    eligibleAiProviders = chatProviders.keys().asSequence()
                        .filter { key -> chatProviders.optJSONObject(key)?.optBoolean("configured", false) == true }
                        .toSet()
                    val allProviders = payload.optJSONObject("providers") ?: JSONObject()
                    val localProvider = allProviders.optJSONObject("local") ?: JSONObject()
                    val localReady = localProvider.optBoolean("ready", localProvider.optBoolean("configured", false))
                    val localEnabled = localProvider.optBoolean("enabled", false)
                    val localWebSearch = localProvider.optBoolean("internet_search_enabled", false)
                    val localReason = localProvider.optString("reason", "فحص الجاهزية لم يكتمل")
                    val hasConfiguredProvider = configuredProviders.keys().asSequence().any { key ->
                        configuredProviders.optJSONObject(key)?.optBoolean("configured", false) == true
                    }
                    val hasAnyConfiguredProvider = allProviders.keys().asSequence().any { key ->
                        allProviders.optJSONObject(key)?.optBoolean("configured", false) == true
                    }
                    val demoSync = payload.optJSONObject("demo_history_sync") ?: JSONObject()
                    val demoSyncLabel = if (demoSync.optBoolean("enabled", false) && demoSync.optBoolean("demo_profile_configured", false)) "مزامنة سجل Demo مفعلة" else "مزامنة Demo بانتظار إعداد الحساب"
                    supervisorStatusText = when {
                        localReady -> "العقل المحلي جاهز على الخادم • llama.cpp • ${if (localWebSearch) "بحث إنترنت مباشر" else "بحث الإنترنت غير متاح"} • مراجعة استشارية وقراءة فقط • $demoSyncLabel"
                        localEnabled -> "العقل المحلي مفعّل لكنه غير جاهز حاليًا: $localReason • $demoSyncLabel"
                        hasConfiguredProvider && automaticReview.optBoolean("enabled", false) ->
                            "مراجعة AI بمزود واحد مع تدوير الاستخدام والبدائل • كل ${automaticReview.optInt("interval_seconds", 900) / 60} دقيقة • $demoSyncLabel"
                        hasAnyConfiguredProvider ->
                            "مزودات AI مُعدة، لكن لا يوجد مزود مسموح للمراجعة التلقائية حاليًا. تحقق من سياسة الحصة المجانية • $demoSyncLabel"
                        else -> "سجل المراقبة يعمل • العقل المحلي غير مفعّل ولم يتم إعداد مزود AI • $demoSyncLabel"
                    }
                    supervisorJournalText = "الأحداث: ${journal.optInt("events_recorded")} • إشارات Demo المرتبطة: ${journal.optInt("demo_candidate_attributions_recorded")} • صفقات Demo المغلقة: ${journal.optInt("demo_closed_trades_recorded")} • الاستراتيجيات: ${journal.optInt("strategies_tracked")} • التخزين الدائم: ${if (journal.optBoolean("durability_confirmed")) "مؤكد" else "غير مؤكد"}"
                }
                if (result.isSuccess) {
                    withContext(Dispatchers.IO) {
                        runCatching {
                            TradeApiClient.recordAISupervisorEvent(
                                baseUrl, appConfigToken, "server-health:${System.currentTimeMillis()}",
                                "system", "server_health", JSONObject().put("status", "ok")
                            )
                        }
                    }
                } else {
                    supervisorStatusText = "تعذر تحميل حالة وكيل AI: ${result.exceptionOrNull()?.message ?: "خطأ اتصال"}"
                }
            }
            if (appConfigToken.isNotBlank() && supervisorStatusLoaded) {
                val notificationBatch = withContext(Dispatchers.IO) {
                    runCatching { TradeApiClient.aiSupervisorEvents(baseUrl, appConfigToken, "all", 200) }
                }
                notificationBatch.onSuccess { payload ->
                    val rows = payload.optJSONArray("items") ?: JSONArray()
                    supervisorEvents = rows
                    val statePrefs = context.getSharedPreferences("trade_signal_settings", Context.MODE_PRIVATE)
                    val previousId = statePrefs.getString("last_ai_supervisor_notification_event", "").orEmpty()
                    var newestId = if (rows.length() > 0) rows.optJSONObject(0)?.optString("event_id").orEmpty() else ""
                    if (previousId.isBlank()) {
                        if (newestId.isNotBlank()) statePrefs.edit().putString("last_ai_supervisor_notification_event", newestId).apply()
                    } else {
                        val fresh = mutableListOf<JSONObject>()
                        var reachedPrevious = false
                        for (index in 0 until rows.length()) {
                            val item = rows.optJSONObject(index) ?: continue
                            if (item.optString("event_id") == previousId) { reachedPrevious = true; break }
                            fresh.add(item)
                        }
                        if (fresh.any { it.optString("event_type") == "exception" } && appConfigToken.length >= 32) {
                            val diagnosis = withContext(Dispatchers.IO) {
                                runCatching { TradeApiClient.runLocalErrorDiagnosis(baseUrl, appConfigToken) }
                            }
                            diagnosis.onSuccess { result ->
                                newestId = result.optString("event_id").ifBlank { newestId }
                                val reply = result.optString("reply").take(900)
                                if (reply.isNotBlank()) {
                                    postAISupervisorEventNotification(
                                        context, "local-ai-error-diagnosis:$newestId",
                                        "تشخيص خطأ بواسطة العقل المحلي", reply
                                    )
                                }
                            }
                        }
                        // Notify for every new actionable journal event. Periodic server-health
                        // heartbeats are intentionally excluded to avoid a notification every minute.
                        // Deliver oldest-first and do not silently discard bursts of learning/review events.
                        fresh.asReversed().filter { it.optString("event_type") != "server_health" }
                            .takeLast(40).forEach { item ->
                                val kind = item.optString("event_type")
                                val data = item.optJSONObject("payload") ?: JSONObject()
                                val details = data.optJSONObject("details") ?: JSONObject()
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
                                    context, item.optString("event_id"), title, summary
                                )
                            }
                        if (newestId.isNotBlank()) statePrefs.edit().putString("last_ai_supervisor_notification_event", newestId).apply()
                    }
                }
            }
            delay(60_000L)
        }
    }

    LaunchedEffect(activeScreen, baseUrl, backendApiToken, appConfigToken, statsRefreshTrigger) {
        if (activeScreen == "stats") {
            statsLoading = true
            statsLoadText = "جارٍ تحميل تقارير الأداء من الخادم..."
            val result = withContext(Dispatchers.IO) {
                runCatching {
                    TradeApiClient.setApiToken(backendApiToken)
                    val forecast = TradeApiClient.forecastPerformance(baseUrl)
                    val runtime = TradeApiClient.modelRuntimeStatus(baseUrl)
                    val providers = TradeApiClient.aiProviderStatus(baseUrl)
                    var strategies: JSONArray? = null
                    var events: JSONArray? = null
                    var controls: JSONObject? = null
                    var controlHistory = JSONArray()
                    var engines: JSONObject? = null
                    var engineHistory = JSONArray()
                    var optimization: JSONObject? = null
                    var realHistory: JSONObject? = null
                    if (appConfigToken.isNotBlank()) {
                        runCatching { TradeApiClient.aiSupervisorStrategyFamilyPerformance(baseUrl, appConfigToken) }
                            .onSuccess { strategies = it.optJSONArray("results") ?: JSONArray() }
                        runCatching { TradeApiClient.aiSupervisorEvents(baseUrl, appConfigToken, "system", 100) }
                            .onSuccess { events = it.optJSONArray("items") ?: JSONArray() }
                        runCatching { TradeApiClient.getStrategyConfig(baseUrl, appConfigToken) }
                            .onSuccess { controls = it }
                        runCatching { TradeApiClient.getStrategyConfigHistory(baseUrl, appConfigToken) }
                            .onSuccess { controlHistory = it.optJSONArray("items") ?: JSONArray() }
                        runCatching { TradeApiClient.getEngineConfig(baseUrl, appConfigToken) }
                            .onSuccess { engines = it }
                        runCatching { TradeApiClient.getEngineConfigHistory(baseUrl, appConfigToken) }
                            .onSuccess { engineHistory = it.optJSONArray("items") ?: JSONArray() }
                        runCatching { TradeApiClient.getDemoOptimizationProposals(baseUrl, appConfigToken) }
                            .onSuccess { optimization = it }
                        runCatching { TradeApiClient.pendingLearningProposals(baseUrl, appConfigToken) }
                            .onSuccess { learningProposalItems = it.optJSONArray("items") ?: JSONArray() }
                            .onFailure { learningProposalStatus = "تعذر تحميل مقترحات Demo: ${it.message}" }
                        runCatching { TradeApiClient.realHistoryStatus(baseUrl, appConfigToken) }
                            .onSuccess { realHistory = it }
                            .onFailure { realHistoryStatusText = "تعذر تحميل سجل Real: ${it.message}" }
                    }
                    arrayOf(forecast, runtime, providers, strategies, events, controls, controlHistory, engines, engineHistory, optimization, realHistory)
                }
            }
            result.onSuccess { values ->
                statsForecast = values[0] as JSONObject
                statsRuntime = values[1] as JSONObject
                statsProviders = values[2] as JSONObject
                statsStrategies = values[3] as? JSONArray
                statsAiEvents = values[4] as? JSONArray
                strategyConfig = values[5] as? JSONObject
                strategyConfigHistory = values[6] as? JSONArray ?: JSONArray()
                strategyConfigStatus = if (strategyConfig != null) "تم تحميل الإعدادات المحفوظة • الإصدار ${strategyConfig?.optInt("revision", 0)}" else "تعذر تحميل إعدادات الاستراتيجيات؛ تحقق من APP_CONFIG_TOKEN."
                engineConfig = values[7] as? JSONObject
                engineConfigHistory = values[8] as? JSONArray ?: JSONArray()
                engineConfigStatus = if (engineConfig != null) "تم تحميل إعدادات المحركات • الإصدار ${engineConfig?.optInt("revision", 0)}" else "تعذر تحميل إعدادات المحركات؛ تحقق من APP_CONFIG_TOKEN."
                demoOptimization = values[9] as? JSONObject
                realHistorySnapshot = values[10] as? JSONObject
                if (realHistorySnapshot != null) realHistoryStatusText = if (realHistorySnapshot?.optString("status") == "skipped_no_real_profile") "حساب Real غير مربوط بعد." else "تم تحميل سجل Real المنفصل؛ المزامنة للقراءة فقط."
                demoOptimizationStatus = if (demoOptimization != null) "اقتراحات مبنية على صفقات Demo المغلقة فقط • لا تغييرات تلقائية" else "لا توجد بيانات كافية أو تعذر تحميل الاقتراحات."
                statsLoadText = if (appConfigToken.isBlank()) {
                    "تم تحميل أداء المحركات ومزودي AI. أدخل APP_CONFIG_TOKEN لعرض نتائج الاستراتيجيات وسجل مراجعات AI."
                } else {
                    "تم تحديث تقارير الأداء • ${java.text.SimpleDateFormat("HH:mm", java.util.Locale.getDefault()).format(java.util.Date())}"
                }
            }.onFailure { error ->
                statsLoadText = "تعذر تحميل بعض تقارير الأداء: ${error.message ?: "خطأ اتصال"}"
            }
            statsLoading = false
        }
    }

    LaunchedEffect(baseUrl, backendApiToken, exnessAccountMode, exnessUniverseAuditTrigger) {
        TradeApiClient.setApiToken(backendApiToken)
        var cursor = prefs.getInt("exness_universe_cursor_$exnessAccountMode", 0)
        var refresh = cursor == 0
        exnessUniverseNextCursor = cursor
        exnessUniverseAuditText = if (cursor > 0) "استكمال فحص أدوات Exness تلقائيًا من الرمز $cursor..." else "بدء فحص أدوات Exness تلقائيًا..."
        while (true) {
            val result = withContext(Dispatchers.IO) {
                runCatching {
                    TradeApiClient.exnessInstrumentUniverse(
                        baseUrl, exnessAccountMode, cursor = cursor,
                        batchSize = 10, refresh = refresh,
                        probeHistoricalData = true
                    )
                }
            }
            refresh = false
            val payload = result.getOrNull()
            if (payload == null) {
                val error = result.exceptionOrNull()
                exnessUniverseAuditText = "تعذر فحص أدوات Exness تلقائيًا: ${error?.message ?: "خطأ اتصال"}. سيعاد الفحص عند فتح التطبيق أو تغيير الحساب."
                break
            }
            val instruments = payload.optJSONArray("instruments") ?: JSONArray()
            val complete = payload.optBoolean("audit_complete", false)
            val rateLimited = payload.optBoolean("rate_limited", false)
            val nextCursor = payload.optInt("next_cursor", cursor)
            val rows = (0 until instruments.length()).mapNotNull { index ->
                instruments.optJSONObject(index)?.let { item ->
                    val symbolName = item.optString("instrument", "?")
                    val category = item.optString("category", "unknown")
                    val tradeOk = item.optBoolean("trade_supported_by_conditions", false)
                    val history = item.opt("historical_data_supported")
                    val tradeLabel = if (tradeOk) "الشروط الأساسية متاحة - تحتاج preflight" else "مستبعد: ${item.optString("trade_reason", "غير معروف")}"
                    "$symbolName | ${item.optString("market_class", "unverified")} | $category | $tradeLabel | شموع تاريخية: $history"
                }
            }
            val state = when {
                complete -> "اكتمل الفحص التلقائي لجميع الرموز"
                rateLimited -> "حد طلبات Exness؛ سيستأنف تلقائيًا بعد 60 ثانية"
                else -> "الفحص التلقائي مستمر"
            }
            val pageText = state + "\nالحساب " + payload.optString("account_mode") +
                " • الأدوات: " + payload.optInt("universe_count") +
                " • الدفعة: " + cursor + " → " + nextCursor +
                "\nالفئات: " + (payload.optJSONObject("category_counts")?.toString() ?: "{}") + "\nتصنيف السوق (منفصل): " + (payload.optJSONObject("market_class_counts")?.toString() ?: "{}") +
                "\n" + rows.joinToString("\n") +
                "\n\nالأسهم والمؤشرات غير مدعومة في Trader API الحالية. نجاح الشموع التاريخية لا يثبت بث ticks الحي. الفحص للقراءة فقط ولا يرسل أوامر تداول."
            exnessUniverseAuditText = if (cursor == 0) pageText else exnessUniverseAuditText + "\n\n" + pageText
            if (complete) {
                prefs.edit().remove("exness_universe_cursor_$exnessAccountMode").apply()
                exnessUniverseNextCursor = 0
                break
            }
            if (nextCursor < cursor || (nextCursor == cursor && !rateLimited)) {
                exnessUniverseAuditText += "\nتوقف تلقائي للحماية: لم يتقدم مؤشر الفحص."
                break
            }
            cursor = nextCursor
            exnessUniverseNextCursor = cursor
            prefs.edit().putInt("exness_universe_cursor_$exnessAccountMode", cursor).apply()
            if (rateLimited) delay(60_000L)
        }
    }

    LaunchedEffect(Unit) { activity?.requestTradeEventNotifications() }

    LaunchedEffect(serverConnected, baseUrl, backendApiToken) {
        if (serverConnected && backendApiToken.isNotBlank()) {
            TradeApiClient.setApiToken(backendApiToken)
            withContext(Dispatchers.IO) {
                val real = runCatching { TradeApiClient.exnessAccountSnapshot(baseUrl, "real") }.getOrNull()
                val demo = runCatching { TradeApiClient.exnessAccountSnapshot(baseUrl, "demo") }.getOrNull()
                val live = runCatching { TradeApiClient.autoLiveStatus(baseUrl) }.getOrNull()
                withContext(Dispatchers.Main) {
                    realAccountSummary = real?.let { payload ->
                        if (!payload.optBoolean("configured", true)) "ملف Exness Real غير مهيأ. Demo يعمل بصورة مستقلة."
                        else "${payload.optString("account_name", "Exness Real")} • الرصيد ${payload.optString("balance")} ${payload.optString("currency")} • حقوق الملكية ${payload.optString("equity")} • الهامش المستخدم ${payload.optString("used_margin")}"
                    } ?: "تعذر تحديث حساب Real؛ تحقق من اتصال الخادم."
                    demoAccountSummary = demo?.let { payload ->
                        if (!payload.optBoolean("configured", true)) "ملف Exness Demo غير مهيأ."
                        else "${payload.optString("account_name", "Exness Demo")} • الرصيد ${payload.optString("balance")} ${payload.optString("currency")} • حقوق الملكية ${payload.optString("equity")}"
                    } ?: "تعذر تحديث حساب Demo؛ تحقق من اتصال الخادم."
                    prefs.edit()
                        .putString("widget_balance_demo", demo?.takeIf { it.optBoolean("configured", true) }?.let { "${it.optString("balance")} ${it.optString("currency")}" } ?: "—")
                        .putString("widget_balance_real", real?.takeIf { it.optBoolean("configured", true) }?.let { "${it.optString("balance")} ${it.optString("currency")}" } ?: "—")
                        .apply()
                    val realCurrency = real?.optString("currency", "")?.takeIf { it.isNotBlank() }
                    val demoCurrency = demo?.optString("currency", "")?.takeIf { it.isNotBlank() }
                    realCurrency?.let { prefs.edit().putString("real_account_currency", it).apply() }
                    demoCurrency?.let { prefs.edit().putString("demo_account_currency", it).apply() }
                    liveAccountCurrency = if (liveAccountMode == "real") realCurrency ?: prefs.getString("real_account_currency", "—") ?: "—"
                    else demoCurrency ?: prefs.getString("demo_account_currency", "—") ?: "—"
                    prefs.edit().putString("live_account_currency", liveAccountCurrency).apply()
                    live?.let {
                        liveArmed = it.optBoolean("armed", false)
                        realAutoExecuteWithoutApproval = !it.optBoolean("require_trade_approval", true)
                        prefs.edit().putBoolean("real_auto_execute_without_approval", realAutoExecuteWithoutApproval).apply()
                    }
                }
            }
        }
    }


    // Automatically wake/check the backend on app launch and keep its status visible.
    // Render Free may need time to wake; retry every 5 seconds for 90 seconds, then back off.
    LaunchedEffect(baseUrl, backendApiToken, serverProbeTrigger) {
        var wakeStartedAt = System.currentTimeMillis()
        var retryDelayMs = 5_000L
        var browserWakeAttempted = false
        while (true) {
            serverStatusTitle = if (serverConnected) "الخادم متصل" else "جارٍ الاتصال بالخادم"
            serverStatusDetail = if (serverConnected) "يتم التحقق من استمرار الاتصال…" else "قد يكون الخادم نائمًا ويحتاج بعض الوقت للاستيقاظ."
            val result = withContext(Dispatchers.IO) {
                runCatching { TradeApiClient.checkServerHealth(baseUrl) }
            }
            result.onSuccess { latency ->
                val hadConnectionState = prefs.contains("last_server_connected")
                val wasConnected = prefs.getBoolean("last_server_connected", false)
                serverConnected = true
                browserWakeAttempted = false
                prefs.edit().putBoolean("blitz_wake_notification_shown", false).apply()
                if (!hadConnectionState || !wasConnected) postConnectionNotification(context, true)
                prefs.edit().putBoolean("last_server_connected", true).apply()
                connectionNotificationState = true
                serverLatencyMs = latency
                serverStatusTitle = "الخادم يعمل"
                serverStatusDetail = "استجابة فحص الصحة ناجحة. هذا لا يؤكد اتصال Exness أو جاهزية التداول."
                serverLastCheck = java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.getDefault()).format(java.util.Date())
                retryDelayMs = 30_000L
                wakeStartedAt = System.currentTimeMillis()
            }.onFailure { error ->
                if (serverConnected) wakeStartedAt = System.currentTimeMillis()
                val isBlitzAsleep = error is BlitzServerAsleepException || (error.message?.contains("Blitz.cloud نائم", ignoreCase = true) == true)
                if (isBlitzAsleep) {
                    serverStatusTitle = "خادم Blitz نائم"
                    serverStatusDetail = "نحاول إيقاظه بفتح صفحة الصحة في المتصفح. لا يمكن إيقاظه بطلب API على الخطة الحالية."
                    if (!browserWakeAttempted) {
                        browserWakeAttempted = true
                        val opened = runCatching { TradeApiClient.openBlitzWakePage(context, baseUrl) }.isSuccess
                        if (!opened) postServerWakeRequiredNotification(context, baseUrl)
                    }
                }
                if (prefs.getBoolean("last_server_connected", false)) postConnectionNotification(context, false)
                prefs.edit().putBoolean("last_server_connected", false).apply()
                if (connectionNotificationState != null) connectionNotificationState = false
                serverConnected = false
                serverLatencyMs = null
                val waking = System.currentTimeMillis() - wakeStartedAt < 90_000L
                if (!isBlitzAsleep) {
                    serverStatusTitle = if (waking) "الخادم يستيقظ، يرجى الانتظار" else "الخادم غير متصل"
                    serverStatusDetail = if (waking) {
                        "نحاول الاتصال تلقائيًا. قد يستغرق تشغيل الاستضافة المجانية قرابة دقيقة. (${error.message ?: "لا توجد استجابة"})"
                    } else {
                        "تعذر الوصول إلى الخادم. تحقق من عنوان Backend والإنترنت، أو اضغط إعادة الفحص."
                    }
                }
                retryDelayMs = if (waking) 5_000L else 30_000L
            }
            delay(retryDelayMs)
        }
    }

    // Automatic refresh: engine and journal every 30s, balances every 60s.
    LaunchedEffect(serverConnected, baseUrl, backendApiToken) {
        var pollCount = 0
        while (true) {
            if (serverConnected && baseUrl.isNotBlank() && backendApiToken.isNotBlank()) {
                val cycle = withContext(Dispatchers.IO) {
                    TradeApiClient.setApiToken(backendApiToken)

                    val status = runCatching {
                        TradeApiClient.autoLiveStatus(baseUrl)
                    }.getOrNull()

                    val journal = runCatching {
                        TradeApiClient.exnessLiveJournal(baseUrl, 100)
                    }

                    val accounts = if (pollCount % 2 == 0) {
                        Pair(
                            runCatching {
                                TradeApiClient.exnessAccountSnapshot(baseUrl, "real")
                            }.getOrNull(),
                            runCatching {
                                TradeApiClient.exnessAccountSnapshot(baseUrl, "demo")
                            }.getOrNull()
                        )
                    } else null

                    Triple(status, journal, accounts)
                }

                val status = cycle.first
                if (status != null) {
                    val orders = status.optInt("orders_sent", 0)
                    val previous = prefs.getInt("last_live_orders_sent", -1)
                    val mode = status.optString("account_mode", "real")

                    liveArmed = status.optBoolean("armed", false)
                    if (liveArmed && mode in setOf("demo", "real")) {
                        liveAccountMode = mode
                        prefs.edit().putString("live_account_mode", liveAccountMode).apply()
                    } else {
                        liveAccountMode = prefs.getString("live_account_mode", "demo") ?: "demo"
                    }

                    if (liveArmed && mode == "real") {
                        realAutoExecuteWithoutApproval =
                            !status.optBoolean("require_trade_approval", true)
                        prefs.edit().putBoolean(
                            "real_auto_execute_without_approval",
                            realAutoExecuteWithoutApproval
                        ).apply()
                    }

                    if (previous >= 0 && orders > previous) {
                        postLiveTradingNotification(
                            context,
                            "تم قبول طلب تداول من Exness",
                            "الحساب: ${if (mode == "real") "حقيقي" else "Demo"} • ${status.optString("instrument")} • راجع حالة التنفيذ النهائية في Exness."
                        )
                    }
                    prefs.edit().putInt("last_live_orders_sent", orders).apply()
                } else {
                    liveStatusText = "تعذر تحديث حالة المحرك. ستتم إعادة المحاولة تلقائياً."
                }

                cycle.second.onSuccess { response ->
                    val requests = response.optJSONArray("requests") ?: JSONArray()
                    val loaded = mutableListOf<JSONObject>()
                    for (i in 0 until requests.length()) {
                        requests.optJSONObject(i)?.let { loaded.add(it) }
                    }
                    liveJournalItems = loaded
                    liveJournalMessage = if (loaded.isEmpty()) {
                        "لا توجد عمليات مسجلة حتى الآن."
                    } else {
                        "آخر تحديث تلقائي: ${loaded.size} عملية."
                    }
                }.onFailure {
                    liveJournalMessage =
                        "تعذر تحديث السجل؛ ستتم إعادة المحاولة تلقائياً."
                }

                cycle.third?.let { accounts ->
                    realAccountSummary = accounts.first?.let { payload ->
                        if (!payload.optBoolean("configured", true)) "ملف Exness Real غير مهيأ. Demo يعمل بصورة مستقلة."
                        else "${payload.optString("account_name", "Exness Real")} • الرصيد ${payload.optString("balance")} ${payload.optString("currency")} • حقوق الملكية ${payload.optString("equity")} • الهامش المستخدم ${payload.optString("used_margin")}"
                    } ?: "تعذر تحديث حساب Real؛ تحقق من اتصال الخادم."

                    accounts.second?.let {
                    accounts.first?.optString("currency", "")?.takeIf { it.isNotBlank() }?.let { prefs.edit().putString("real_account_currency", it).apply() }
                    accounts.second?.optString("currency", "")?.takeIf { it.isNotBlank() }?.let { prefs.edit().putString("demo_account_currency", it).apply() }
                    liveAccountCurrency = if (liveAccountMode == "real") accounts.first?.optString("currency", prefs.getString("real_account_currency", liveAccountCurrency) ?: liveAccountCurrency) ?: liveAccountCurrency
                    else accounts.second?.optString("currency", prefs.getString("demo_account_currency", liveAccountCurrency) ?: liveAccountCurrency) ?: liveAccountCurrency
                    prefs.edit().putString("live_account_currency", liveAccountCurrency).apply()
                        demoAccountSummary = if (!it.optBoolean("configured", true)) "ملف Exness Demo غير مهيأ."
                        else "${it.optString("account_name", "Exness Demo")} • الرصيد ${it.optString("balance")} ${it.optString("currency")} • حقوق الملكية ${it.optString("equity")}"
                    } ?: run { demoAccountSummary = "تعذر تحديث حساب Demo؛ تحقق من اتصال الخادم." }
                }
            }

            pollCount++
            delay(30_000L)
        }
    }


    // Historical broker deals are fetched separately for the currently selected
    // account profile. This is not the execution-request journal.
    LaunchedEffect(serverConnected, baseUrl, backendApiToken, historyAccountMode) {
        while (true) {
            if (serverConnected && baseUrl.isNotBlank() && backendApiToken.isNotBlank()) {
                val mode = if (historyAccountMode == "real") "real" else "demo"
                val result = withContext(Dispatchers.IO) {
                    runCatching {
                        TradeApiClient.setApiToken(backendApiToken)
                        val from = java.time.Instant.now().minusSeconds(30L * 24L * 60L * 60L).toString()
                        TradeApiClient.exnessDeals(baseUrl, mode, from, 100)
                    }
                }
                result.onSuccess { response ->
                    val items = response.optJSONArray("items") ?: JSONArray()
                    val loaded = mutableListOf<JSONObject>()
                    for (i in 0 until items.length()) {
                        items.optJSONObject(i)?.let { loaded.add(it) }
                    }
                    brokerDealItems = loaded
                    brokerDealsMessage = if (loaded.isEmpty()) {
                        "لا توجد أحداث تاريخية في الفترة المعروضة لحساب ${mode.uppercase()}."
                    } else {
                        "حساب ${mode.uppercase()} • ${loaded.size} حدثًا • آخر 30 يومًا."
                    }
                }.onFailure { error ->
                    brokerDealsMessage = "تعذر تحميل سجل Exness التاريخي: ${error.message ?: "خطأ اتصال"}"
                }
            }
            delay(60_000L)
        }
    }

    Scaffold(
        containerColor = Color(0xFF050D17),
        // Without an explicit content color, Compose falls back to Color.Black for any Text that has no color.
        contentColor = MaterialTheme.colorScheme.onBackground,
        topBar = {
            Surface(color = Color.Transparent, tonalElevation = 0.dp, shadowElevation = 10.dp) {
                Column(
                    Modifier.fillMaxWidth().background(
                        Brush.horizontalGradient(listOf(Color(0xFF071A2A), Color(0xFF0A302D), Color(0xFF071A2A)))
                    ).padding(horizontal = 18.dp, vertical = 14.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Spacer(Modifier.weight(1f))
                        Surface(shape = RoundedCornerShape(50), color = connectionAccent.copy(alpha = .13f), border = androidx.compose.foundation.BorderStroke(1.dp, connectionAccent.copy(alpha = .42f))) {
                            Row(Modifier.padding(horizontal = 11.dp, vertical = 8.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                Box(Modifier.size(7.dp).clip(RoundedCornerShape(50)).background(connectionAccent))
                                Text(if (serverConnected) "متصل" else "غير متصل", color = connectionAccent, fontWeight = FontWeight.Bold, style = MaterialTheme.typography.labelMedium)
                            }
                        }
                        if (activeScreen != "home") {
                            IconButton(onClick = { activeScreen = "home" }) {
                                Icon(Icons.Filled.Home, contentDescription = "العودة للرئيسية", tint = Color(0xFFBFF5E3))
                            }
                        }
                        IconButton(onClick = { activeScreen = "settings" }) {
                            Icon(Icons.Filled.Settings, contentDescription = "الإعدادات", tint = Color(0xFFBFF5E3))
                        }
                        TextButton(onClick = { activeScreen = "ai_chat" }) {
                            Icon(Icons.Filled.AutoAwesome, contentDescription = null, tint = Color(0xFF5AF0BC), modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("المساعد", color = Color(0xFFBFF5E3), fontWeight = FontWeight.SemiBold)
                        }
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        OutlinedButton(onClick = { showAccountSettings = true }, modifier = Modifier.weight(1f), shape = RoundedCornerShape(13.dp)) {
                            Icon(Icons.Filled.Settings, contentDescription = null, modifier = Modifier.size(17.dp))
                            Spacer(Modifier.width(7.dp))
                            Text("الحساب")
                        }
                        Button(
                            onClick = {
                                showLiveTradingSettings = true
                                scope.launch {
                                    liveBusy = true
                                    liveStatusText = "جارٍ فحص حالة التداول على الخادم…"
                                    val result = withContext(Dispatchers.IO) { runCatching {
                                        TradeApiClient.setApiToken(backendApiToken)
                                        TradeApiClient.autoLiveStatus(baseUrl)
                                    } }
                                    result.onSuccess { status ->
                                        liveArmed = status.optBoolean("armed", false)
                                        if (liveArmed) {
                                            liveAccountMode = status.optString("account_mode", liveAccountMode).takeIf { it in setOf("demo", "real") } ?: liveAccountMode
                                            prefs.edit().putString("live_account_mode", liveAccountMode).apply()
                                        } else {
                                            liveAccountMode = prefs.getString("live_account_mode", "demo") ?: "demo"
                                        }
                                        liveStatusText = "الحالة: " + (if (liveArmed) "مفعّل" else "متوقف") + " • الحساب: " + (if (liveAccountMode == "real") "حقيقي" else "تجريبي") + " • آخر قرار: " + status.optString("last_decision", "—")
                                    }.onFailure { liveStatusText = "تعذر جلب الحالة: " + (it.message ?: "خطأ اتصال") }
                                    liveBusy = false
                                }
                            },
                            modifier = Modifier.weight(1f),
                            shape = RoundedCornerShape(13.dp)
                        ) {
                            Icon(Icons.Filled.ShowChart, contentDescription = null, modifier = Modifier.size(17.dp))
                            Spacer(Modifier.width(7.dp))
                            Text("التداول")
                        }
                    }
                }
            }
        },
        bottomBar = {
            NavigationBar(
                containerColor = Color(0xFF081827),
                contentColor = Color(0xFFEAF5F4),
                tonalElevation = 8.dp
            ) {
                val destinations = listOf(
                    Triple("home", "الرئيسية", Icons.Filled.Home),
                    Triple("trades", "الصفقات", Icons.Filled.ShowChart),
                    Triple("ai_chat", "محادثة AI", Icons.Filled.AutoAwesome),
                    Triple("stats", "الأداء", Icons.Filled.QueryStats),
                    Triple("notifications", "الإشعارات", Icons.Filled.Notifications)
                )
                destinations.forEach { (route, label, destinationIcon) ->
                    NavigationBarItem(
                        selected = activeScreen == route,
                        onClick = { activeScreen = route },
                        icon = { Icon(destinationIcon, contentDescription = label) },
                        label = { Text(label, maxLines = 1, fontSize = 10.sp) },
                        alwaysShowLabel = true,
                        colors = NavigationBarItemDefaults.colors(
                            selectedIconColor = Color(0xFF06251E),
                            selectedTextColor = Color(0xFF55E7B8),
                            indicatorColor = Color(0xFF39DDAA),
                            unselectedIconColor = Color(0xFF9BB2C7),
                            unselectedTextColor = Color(0xFF9BB2C7)
                        )
                    )
                }
            }
        },
    ) { padding ->
        SelectionContainer {
        Column(
            Modifier.fillMaxSize()
                .background(Brush.verticalGradient(listOf(Color(0xFF061321), Color(0xFF071827), Color(0xFF050D17))))
                .padding(padding)
                .padding(horizontal = 16.dp, vertical = 16.dp)
                .verticalScroll(rememberScrollState())
                .animateContentSize(),
            verticalArrangement = Arrangement.spacedBy(18.dp),
            horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally
        ) {
            WorkspaceScreenHero(activeScreen = activeScreen, accountMode = liveAccountMode)
            when (activeScreen) {
                "home" -> {
            UiSectionHeading("لوحة المتابعة", "ملخص مباشر لحالة الحساب والخادم والمحركات")
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                UiMetricCard("الحساب", if (liveAccountMode == "demo") "DEMO" else "REAL",
                    if (liveAccountMode == "demo") "وضع تجريبي" else "حساب حقيقي",
                    if (liveAccountMode == "demo") Color(0xFF63B8FF) else Color(0xFFFFC36B), Modifier.weight(1f))
                UiMetricCard("المحرك", if (liveArmed) "نشط" else "متوقف",
                    if (liveArmed) "المراقبة تعمل" else "بانتظار التشغيل",
                    if (liveArmed) Color(0xFF35DDA8) else Color(0xFFFFB86B), Modifier.weight(1f))
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                UiMetricCard("الخادم", if (serverConnected) "متصل" else "غير متصل",
                    serverLatencyMs?.let { "${it} ms" } ?: "لا توجد قراءة",
                    if (serverConnected) Color(0xFF35DDA8) else Color(0xFFFF7187), Modifier.weight(1f))
                UiMetricCard("المحركات", "${statsRuntime?.optJSONArray("active_eight_engines")?.length() ?: 0}/8",
                    "محركات معروفة للخادم", Color(0xFF9DADFF), Modifier.weight(1f))
            }
            Spacer(Modifier.height(4.dp))
            Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(26.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF126052)), tonalElevation = 5.dp, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(22.dp), horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(if (liveArmed && liveAccountMode == "demo") "دورة Demo البحثية تعمل" else if (liveArmed) "جلسة Real نشطة" else "النظام متوقف", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold,
                        color = if (liveArmed) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface)
                    Text(if (liveArmed && liveAccountMode == "demo") "تحليل ومراقبة فقط • دون إرسال أوامر تداول" else if (liveArmed) "مراقبة جلسة Real وفق بوابات الأمان" else "جاهز للتشغيل بعد التحقق من الحساب", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.height(14.dp))
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                        verticalAlignment = androidx.compose.ui.Alignment.CenterVertically
                    ) {
                        FilterChip(selected = liveAccountMode == "demo", onClick = { liveAccountMode = "demo"; prefs.edit().putString("live_account_mode", "demo").apply() }, enabled = !liveArmed && !liveBusy, label = { Text("Demo") }, modifier = Modifier.weight(1f))
                        FilterChip(selected = liveAccountMode == "real", onClick = { liveAccountMode = "real"; prefs.edit().putString("live_account_mode", "real").apply() }, enabled = !liveArmed && !liveBusy, label = { Text("Real") }, modifier = Modifier.weight(1f))
                    }
                    Button(
                        enabled = !liveBusy,
                        onClick = {
                            if (liveArmed) {
                                liveBusy = true
                                startStopMessage = "جارٍ إيقاف فتح صفقات جديدة…"
                                scope.launch {
                                    val stopped = withContext(Dispatchers.IO) { runCatching {
                                        TradeApiClient.setApiToken(backendApiToken)
                                        TradeApiClient.autoLiveStop(baseUrl)
                                    } }
                                    stopped.onSuccess {
                                        liveArmed = false
                                        prefs.edit().putBoolean("live_auto_monitor_enabled", false).apply()
                                        TradeOpportunityService.stop(context)
                                        startStopMessage = "تم إيقاف فتح صفقات جديدة. الصفقات المفتوحة تظل محمية بوقف الخسارة وجني الأرباح."
                                    }.onFailure { startStopMessage = "تعذر تأكيد الإيقاف من الخادم: ${it.message ?: "خطأ اتصال"}" }
                                    liveBusy = false
                                }
                            } else {
                                if (liveAccountMode == "real") showLiveActivationConfirm = true
                                else showLiveTradingSettings = true
                                startStopMessage = "راجع إعدادات حساب ${liveAccountMode.uppercase()} قبل التشغيل."
                                if (!serverConnected) serverProbeTrigger++
                            }
                        },
                        modifier = Modifier.fillMaxWidth().height(66.dp),
                        shape = MaterialTheme.shapes.extraLarge,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = if (liveArmed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary,
                            contentColor = if (liveArmed) MaterialTheme.colorScheme.onError else MaterialTheme.colorScheme.onPrimary
                        )
                    ) {
                        Text(if (liveArmed && liveAccountMode == "demo") "إيقاف بحث Demo" else if (liveArmed) "إيقاف التداول" else if (liveAccountMode == "demo") "تشغيل بحث Demo" else "تشغيل Real", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                    }
                    OutlinedTextField(
                        value = liveVolume,
                        onValueChange = { value ->
                            liveVolume = value.filter { it.isDigit() || it == '.' }.take(12)
                            prefs.edit().putString("live_position_value", liveVolume).apply()
                        },
                        label = { Text("قيمة كل صفقة (${liveAccountCurrency})") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal)
                    )
                    Text(startStopMessage, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF12C995)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("حساب Exness المختار", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = liveAccountMode == "demo", onClick = {
                            liveAccountMode = "demo"
                            liveAccountCurrency = prefs.getString("demo_account_currency", liveAccountCurrency) ?: liveAccountCurrency
                            prefs.edit().putString("live_account_mode", "demo").putString("live_account_currency", liveAccountCurrency).apply()
                        }, enabled = !liveArmed && !liveBusy, label = { Text("Exness Demo") }, modifier = Modifier.weight(1f))
                        FilterChip(selected = liveAccountMode == "real", onClick = {
                            liveAccountMode = "real"
                            liveAccountCurrency = prefs.getString("real_account_currency", liveAccountCurrency) ?: liveAccountCurrency
                            prefs.edit().putString("live_account_mode", "real").putString("live_account_currency", liveAccountCurrency).apply()
                        }, enabled = !liveArmed && !liveBusy, label = { Text("Exness Real") }, modifier = Modifier.weight(1f))
                    }
                    Text(if (liveAccountMode == "real") "الحساب الحقيقي" else "الحساب التجريبي", color = if (liveAccountMode == "real") MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.secondary, fontWeight = FontWeight.SemiBold)
                    Text(if (liveAccountMode == "real") realAccountSummary else demoAccountSummary, style = MaterialTheme.typography.bodyMedium)
                    Text("الرصيد للحساب المحدد.", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Text("حالة الاتصال", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                                    Text(if (serverConnected) "● متصل بالخادم" else "● جارٍ الاتصال / غير متصل", color = if (serverConnected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error, style = MaterialTheme.typography.labelLarge)
                    }
                    Text(serverStatusDetail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(if (exnessDataConnected) "بيانات Exness: متصلة" else "بيانات Exness: لم يتم التحقق منها بعد", style = MaterialTheme.typography.labelMedium, color = if (exnessDataConnected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(serverLatencyMs?.let { "زمن الاستجابة ${it} ms" } ?: "زمن الاستجابة —", style = MaterialTheme.typography.labelSmall)
                        Text(if (serverLastCheck.isBlank()) "لم يتم الاتصال بعد" else "آخر اتصال $serverLastCheck", style = MaterialTheme.typography.labelSmall)
                    }
                }
            }
            Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF126052)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Text("مراقب الذكاء الاصطناعي", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                        Spacer(Modifier.weight(1f))
                        Text("AI", color = MaterialTheme.colorScheme.primary, fontWeight = FontWeight.Bold)
                    }
                    Text(supervisorStatusText, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(supervisorJournalText, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Button(
                        enabled = !supervisorReviewBusy && appConfigToken.isNotBlank() && serverConnected,
                        onClick = {
                            supervisorReviewBusy = true
                            scope.launch {
                                val result = withContext(Dispatchers.IO) {
                                    runCatching {
                                        TradeApiClient.setApiToken(backendApiToken)
                                        TradeApiClient.runLocalDemoStrategyReview(baseUrl, appConfigToken)
                                    }
                                }
                                result.onSuccess { payload ->
                                    supervisorReviewText = "العقل المحلي • ${payload.optString("model", "llama.cpp")}\n" +
                                        payload.optString("summary", "لم يُرجع العقل المحلي ملخصًا.") +
                                        "\nتغييرات تلقائية: لا • أوامر مرسلة: لا • الحساب: Demo فقط"
                                }.onFailure { supervisorReviewText = "تعذرت مراجعة العقل المحلي: ${it.message ?: "تحقق من جاهزية النموذج المحلي وبيانات Demo"}" }
                                supervisorReviewBusy = false
                            }
                        },
                        modifier = Modifier.fillMaxWidth()
                    ) { Text(if (supervisorReviewBusy) "جارٍ فحص النظام..." else "اطلب مراجعة العقل المحلي لنتائج Demo") }
                    Text(supervisorReviewText, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    
                }
            }
            
                            }
                "trades" -> {
                    UiSectionHeading("مركز الصفقات", "سجل Demo وReal مع فصل الحسابات")
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        UiMetricCard("طلبات التنفيذ", liveJournalItems.size.toString(), "كل الحالات", Color(0xFF6BBEFF), Modifier.weight(1f))
                        UiMetricCard("صفقات الوسيط", brokerDealItems.size.toString(), "سجل Exness", Color(0xFF42DDAA), Modifier.weight(1f))
                        UiMetricCard("الحساب", historyAccountMode.uppercase(), "الفلاتر الحالية", Color(0xFFFFC36B), Modifier.weight(1f))
                    }
                    val availableHistoryInstruments = (liveJournalItems.map { it.optString("instrument", "").uppercase() } +
                        brokerDealItems.map { (it.optJSONObject("deal") ?: JSONObject()).optString("instrument", "").uppercase() })
                        .filter { it.isNotBlank() }.distinct().sorted()
                    val historyInstrumentOptions = listOf("الكل") + availableHistoryInstruments
                    val filteredJournal = liveJournalItems.filter { item ->
                        val key = item.optString("idempotency_key")
                        val account = if (key.startsWith("real:")) "real" else if (key.startsWith("demo:")) "demo" else ""
                        val instrument = item.optString("instrument", "").uppercase()
                        val timeframe = item.optString("timeframe", item.optString("time_frame", "")).lowercase()
                        (account.isBlank() || account == historyAccountMode) &&
                            (historyInstrumentFilter == "الكل" || instrument == historyInstrumentFilter) &&
                            (historyTimeframeFilter == "الكل" || timeframe == historyTimeframeFilter)
                    }
                    val filteredBrokerDeals = brokerDealItems.filter { event ->
                        val deal = event.optJSONObject("deal") ?: JSONObject()
                        val instrument = deal.optString("instrument", "").uppercase()
                        val timeframe = deal.optString("timeframe", deal.optString("time_frame", "")).lowercase()
                        (historyInstrumentFilter == "الكل" || instrument == historyInstrumentFilter) &&
                            (historyTimeframeFilter == "الكل" || timeframe == historyTimeframeFilter)
                    }
                    Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Text("سجل الصفقات", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                            Text("حدد الحساب والفلاتر.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                FilterChip(selected = historyAccountMode == "demo", onClick = {
                                    historyAccountMode = "demo"
                                    prefs.edit().putString("history_account_mode", "demo").apply()
                                }, label = { Text("Demo") }, modifier = Modifier.weight(1f))
                                FilterChip(selected = historyAccountMode == "real", onClick = {
                                    historyAccountMode = "real"
                                    prefs.edit().putString("history_account_mode", "real").apply()
                                }, label = { Text("Real") }, modifier = Modifier.weight(1f))
                            }
                            Text("زوج التداول", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.secondary)
                            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                historyInstrumentOptions.forEach { symbol ->
                                    FilterChip(selected = historyInstrumentFilter == symbol, onClick = { historyInstrumentFilter = symbol }, label = { Text(symbol, fontSize = 11.sp) })
                                }
                            }
                            Text("الفريم الزمني", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.secondary)
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                listOf("الكل", "1m", "5m", "15m", "30m", "1h", "4h").forEach { frame ->
                                    FilterChip(selected = historyTimeframeFilter == frame, onClick = { historyTimeframeFilter = frame }, label = { Text(frame) })
                                }
                            }
                            OutlinedButton(onClick = {
                                historyInstrumentFilter = "الكل"
                                historyTimeframeFilter = "الكل"
                            }, modifier = Modifier.fillMaxWidth()) { Text("مسح الفلاتر") }
                            HorizontalDivider()
                            Text("سجل طلبات التنفيذ • ${historyAccountMode.uppercase()}", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                            Text(liveJournalMessage, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            if (filteredJournal.isEmpty()) {
                                Text("لا توجد نتائج مطابقة.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else {
                                filteredJournal.forEach { item ->
                                    val key = item.optString("idempotency_key")
                                    val account = if (key.startsWith("real:")) "Real" else if (key.startsWith("demo:")) "Demo" else "غير محدد"
                                    val status = item.optString("status", "unknown").lowercase()
                                    val statusArabic = when (status) {
                                        "confirmed" -> "تم تأكيد التنفيذ"
                                        "closed" -> "أُغلقت العملية"
                                        "rejected" -> "مرفوضة"
                                        "failed" -> "فشلت"
                                        "pending" -> "قيد الانتظار"
                                        "accepted" -> "قُبل الطلب"
                                        "reserved" -> "محجوزة"
                                        else -> "الحالة غير معروفة"
                                    }
                                    Surface(shape = RoundedCornerShape(15.dp), color = Color(0xFF102238),
                                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                                        modifier = Modifier.fillMaxWidth()) {
                                    Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                            Text("${item.optString("instrument", "—")} • ${item.optString("side", "—").uppercase()}", fontWeight = FontWeight.Bold)
                                            Surface(shape = RoundedCornerShape(50), color = when (status) {
                                                "confirmed", "closed" -> Color(0xFF123F35)
                                                "failed", "rejected" -> Color(0xFF4A202B)
                                                else -> Color(0xFF3A321E)
                                            }) {
                                                Text(statusArabic, modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                                                    style = MaterialTheme.typography.labelSmall,
                                                    color = when (status) { "confirmed", "closed" -> Color(0xFF5AE6B7); "failed", "rejected" -> Color(0xFFFF8B9A); else -> Color(0xFFFFD27A) })
                                            }
                                        }
                                        Text("الحساب: $account • الفريم: ${item.optString("timeframe", item.optString("time_frame", "غير مسجل"))} • الحالة: $statusArabic", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        Text("الحجم: ${item.optString("volume", "—")} • رقم العملية: ${item.optString("operation_id", "—")}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        Text(item.optString("detail", ""), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    }
                                    HorizontalDivider()
                                }
                            }
                            Text("سجل Exness التاريخي • ${historyAccountMode.uppercase()}", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                            Text(brokerDealsMessage, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            if (filteredBrokerDeals.isEmpty()) {
                                Text("لا توجد صفقات تاريخية مطابقة في البيانات المحملة.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else {
                                filteredBrokerDeals.take(100).forEach { event ->
                                    val deal = event.optJSONObject("deal") ?: JSONObject()
                                    val instrument = deal.optString("instrument", "")
                                    val dealType = deal.optString("type", "حدث")
                                    val direction = deal.optString("direction", "")
                                    val eventTime = event.optString("event_time", "—")
                                    val profit = deal.optJSONObject("profit")
                                    val profitText = if (profit != null) "${profit.optString("amount", "—")} ${profit.optString("currency", "")}".trim() else "غير متاح"
                                    Surface(shape = RoundedCornerShape(15.dp), color = Color(0xFF102238),
                                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                                        modifier = Modifier.fillMaxWidth()) {
                                    Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                                        Text(if (instrument.isNotBlank()) "$instrument • ${direction.uppercase()} • $dealType" else "حدث حساب • $dealType", fontWeight = FontWeight.Bold)
                                        Text("الوقت: $eventTime • الفريم: ${deal.optString("timeframe", deal.optString("time_frame", "غير متاح من الوسيط"))}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        Text("الحجم: ${deal.optString("volume", "—")} • السعر: ${deal.optString("price", "—")}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        Text("الربح/الخسارة حسب Exness: $profitText • العمولة: ${deal.optString("commission", "—")}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        Text("Deal ID: ${deal.optString("deal_id", "—")} • Position ID: ${deal.optString("position_id", "—")}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    }
                                    HorizontalDivider()
                                }
                            }
                            if (historyTimeframeFilter != "الكل") {
                                Text("الصفقات التي لا تتضمن فريمًا لن تظهر عند التصفية بالفريم.", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.tertiary)
                            }
                            Text("سجلات Demo وReal منفصلة؛ الربح من بيانات Exness فقط.", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
                "ai_chat" -> {
                    Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF12C995)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text("محادثة الذكاء الاصطناعي", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                                    Text("مساعد محلي على الخادم أو مزود خارجي • لا ينفذ صفقات ولا يغيّر الإعدادات", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.secondary)
                                }
                                TextButton(enabled = !chatBusy && chatMessages.isNotEmpty(), onClick = {
                                    chatMessages = emptyList()
                                    prefs.edit().putString("ai_chat_messages", "[]").apply()
                                    chatStatus = "تم مسح سجل المحادثة من هذا الجهاز."
                                }) { Text("مسح") }
                            }
                            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                listOf("auto" to "تلقائي", "local" to "AI المحلي (الخادم)", "gemini" to "Gemini", "groq" to "GroqCloud", "cloudflare" to "Cloudflare AI", "zai" to "Z.AI").forEach { (providerId, providerTitle) ->
                                    FilterChip(selected = chatProvider == providerId, onClick = {
                                        chatProvider = providerId
                                        prefs.edit().putString("ai_chat_provider", providerId).apply()
                                    }, enabled = !chatBusy && (providerId == "local" || (providerId == "auto" && eligibleAiProviders.isNotEmpty()) || providerId in eligibleAiProviders), label = { Text(providerTitle) })
                                }
                            }
                            Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(18.dp), color = Color(0xFF101F30), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)), modifier = Modifier.fillMaxWidth()) {
                                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                        Text("حالة مزودي AI والحصص", fontWeight = FontWeight.Bold)
                                        Text("تحديث تلقائي 30ث", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.secondary)
                                    }
                                    val providerRows = aiProviderSnapshot?.optJSONObject("providers") ?: JSONObject()
                                    val routerRows = aiProviderSnapshot?.optJSONObject("provider_router") ?: JSONObject()
                                    val eligibleRows = aiProviderSnapshot?.optJSONObject("free_tier_policy")?.optJSONArray("eligible_providers") ?: JSONArray()
                                    val displayProviders = listOf(
                                        "local" to "العقل المحلي • llama.cpp",
                                        "gemini" to "Gemini", "groq" to "GroqCloud",
                                        "cloudflare" to "Cloudflare AI", "zai" to "Z.AI",
                                        "fortytwo" to "FortyTwo • مراجعة فقط",
                                        "deepseek" to "DeepSeek • مدفوع"
                                    )
                                    displayProviders.forEach { (providerId, providerTitle) ->
                                        val provider = providerRows.optJSONObject(providerId) ?: JSONObject()
                                        val usage = routerRows.optJSONObject(providerId) ?: JSONObject()
                                        val allowed = (0 until eligibleRows.length()).any { eligibleRows.optString(it) == providerId }
                                        val configured = provider.optBoolean("configured", false)
                                        val circuitOpen = usage.optBoolean("circuit_open", false)
                                        val limited = usage.optBoolean("quota_limited", false)
                                        val requestsRemaining = usage.opt("requests_remaining")
                                        val requestCap = usage.opt("daily_request_cap")
                                        val tokensRemaining = usage.opt("tokens_remaining")
                                        val tokenCap = usage.opt("daily_token_cap")
                                        val hasLocalCap = (requestCap != null && requestCap != JSONObject.NULL) || (tokenCap != null && tokenCap != JSONObject.NULL)
                                        val quotaText = if (hasLocalCap) {
                                            "متبقي طلبات: " + (if (requestsRemaining == null || requestsRemaining == JSONObject.NULL) "—" else requestsRemaining.toString()) +
                                                " • رموز: " + (if (tokensRemaining == null || tokensRemaining == JSONObject.NULL) "—" else tokensRemaining.toString())
                                        } else "السقف المحلي غير مضبوط"
                                        val state = when {
                                            !configured -> "المفتاح/الإعداد غير مكتمل"
                                            circuitOpen -> "تهدئة مؤقتة"
                                            limited -> "بلغ السقف المحلي"
                                            allowed -> "جاهز للتوجيه"
                                            providerId == "fortytwo" -> "يتطلب موافقة مشاركة البيانات"
                                            providerId == "deepseek" -> "مدفوع ويتطلب موافقة وسقفًا ماليًا"
                                            else -> "غير مؤهل حسب سياسة الاستخدام"
                                        }
                                        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                                Text(providerTitle, style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.SemiBold)
                                                Text(state, style = MaterialTheme.typography.labelSmall, color = if (allowed && !circuitOpen && !limited) Color(0xFF12C995) else MaterialTheme.colorScheme.tertiary)
                                            }
                                            Text(quotaText + " • اليوم: " + usage.optInt("requests_today", 0) + " طلب • " +
                                                usage.optInt("tokens_today", 0) + " رمز • " +
                                                (usage.opt("last_latency_ms")?.toString() ?: "—") + " ms",
                                                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        }
                                        if (providerId != "deepseek") HorizontalDivider(color = Color(0xFF24394D))
                                    }
                                    Text("التوجيه التلقائي يستخدم المزود المؤهل الأقل استهلاكًا والأكثر جاهزية، وينتقل لبديل عند الحصة أو الخطأ. DeepSeek وFortyTwo لا يدخلان في المحادثة.", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                            if (eligibleAiProviders.isEmpty()) {
                                Text("لا يوجد مزود جاهز. راجع إعدادات الخادم.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                            } else {
                                Text("المزودون المؤهلون: ${eligibleAiProviders.joinToString("، ")}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.secondary)
                            }
                            if (chatMessages.isEmpty()) {
                                Text("اسأل عن السوق أو الاستراتيجيات أو إدارة المخاطر.", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else {
                                chatMessages.takeLast(60).forEach { message ->
                                    val isUser = message.optString("role") == "user"
                                    Surface(
                                        modifier = Modifier.fillMaxWidth(),
                                        shape = androidx.compose.foundation.shape.RoundedCornerShape(16.dp),
                                        color = if (isUser) Color(0xFF123D3A) else Color(0xFF142840)
                                    ) {
                                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                            Text(if (isUser) "أنت" else "AI • ${message.optString("provider", chatProvider).uppercase()}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary, fontWeight = FontWeight.Bold)
                                            Text(message.optString("content"), style = MaterialTheme.typography.bodyMedium)
                                        }
                                    }
                                }
                            }
                            if (chatStatus.isNotBlank()) Text(chatStatus, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Text("ابدأ بسؤال سريع", style = MaterialTheme.typography.labelMedium, color = Color(0xFF73DDBD), fontWeight = FontWeight.Bold)
                            Row(
                                Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                                horizontalArrangement = Arrangement.spacedBy(8.dp)
                            ) {
                                listOf(
                                    "ما سبب آخر قرار WAIT؟",
                                    "راجع أداء المحركات الثمانية",
                                    "حلل نتائج Demo",
                                    "اشرح حالة بيانات Exness"
                                ).forEach { prompt ->
                                    SuggestionChip(
                                        onClick = { if (!chatBusy) chatInput = prompt },
                                        label = { Text(prompt, fontSize = 11.sp) },
                                        enabled = !chatBusy
                                    )
                                }
                            }
                            OutlinedTextField(
                                value = chatInput,
                                onValueChange = { chatInput = it.take(4000) },
                                modifier = Modifier.fillMaxWidth(),
                                placeholder = { Text("اكتب سؤالك هنا…") },
                                minLines = 2,
                                maxLines = 5,
                                enabled = !chatBusy
                            )
                            Button(
                                modifier = Modifier.fillMaxWidth(),
                                enabled = !chatBusy && chatInput.isNotBlank() && appConfigToken.length >= 32 && (chatProvider == "local" || chatProvider in eligibleAiProviders),
                                onClick = {
                                    val question = chatInput.trim()
                                    if (question.isNotEmpty()) {
                                        val updated = chatMessages + JSONObject().put("role", "user").put("content", question)
                                        chatMessages = updated
                                        prefs.edit().putString("ai_chat_messages", JSONArray(updated).toString()).apply()
                                        chatInput = ""
                                        chatBusy = true
                                        chatStatus = "جارٍ انتظار رد ${chatProvider.uppercase()}…"
                                        val requestMessages = JSONArray().apply {
                                            updated.takeLast(16).forEach { item ->
                                                put(JSONObject().put("role", item.optString("role")).put("content", item.optString("content")))
                                            }
                                        }
                                        scope.launch {
                                            val result = withContext(Dispatchers.IO) {
                                                runCatching {
                                                    TradeApiClient.setApiToken(backendApiToken)
                                                    TradeApiClient.chatWithAI(baseUrl, appConfigToken, chatProvider, requestMessages)
                                                }
                                            }
                                            result.onSuccess { payload ->
                                                val answer = payload.optString("reply", "").trim()
                                                if (answer.isNotBlank()) {
                                                    val next = chatMessages + JSONObject().put("role", "assistant").put("provider", payload.optString("provider", chatProvider)).put("content", answer)
                                                    chatMessages = next
                                                    prefs.edit().putString("ai_chat_messages", JSONArray(next).toString()).apply()
                                                    val usedProviders = payload.optJSONArray("attempted_providers") ?: JSONArray()
                                                    val routeLabel = (0 until usedProviders.length()).joinToString(" ← ") { usedProviders.optString(it).uppercase() }
                                                    chatStatus = "وصل الرد عبر ${payload.optString("provider", chatProvider).uppercase()} • ${payload.optString("model", chatProvider)}" +
                                                        (if (usedProviders.length() > 1) " • تحويل تلقائي: $routeLabel" else "")
                                                } else {
                                                    chatStatus = "لم يصل رد صالح من مزود AI."
                                                }
                                            }.onFailure { error ->
                                                chatStatus = "تعذر إرسال الرسالة: ${error.message ?: "تحقق من اتصال الخادم ومفتاح المزود في Blitz."}"
                                            }
                                            chatBusy = false
                                        }
                                    }
                                }
                            ) { Text(if (chatBusy) "جارٍ الرد…" else "إرسال الرسالة") }
                            if (appConfigToken.length < 32) {
                                Text("أدخل APP_CONFIG_TOKEN. مفاتيح مزودي AI تبقى على الخادم.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                            }
                        }
                    }
                }
                "stats" -> {
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.fillMaxWidth()) {
                        UiSectionHeading("لوحة الأداء", "مؤشرات قابلة للقياس من بيانات الخادم")
                        val headlineMetrics = statsForecast?.optJSONObject("metrics")
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            UiMetricCard("العينات", (headlineMetrics?.optInt("samples", 0) ?: 0).toString(),
                                "توقعات مكتملة", Color(0xFF6BBEFF), Modifier.weight(1f))
                            UiMetricCard("دقة الاتجاه", headlineMetrics?.opt("directional_accuracy_pct")?.toString()?.plus("%") ?: "—",
                                "Rolling origin", Color(0xFF42DDAA), Modifier.weight(1f))
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            UiMetricCard("قيد التحقق", (statsForecast?.optInt("pending_observations", 0) ?: 0).toString(),
                                "توقعات معلقة", Color(0xFFFFC36B), Modifier.weight(1f))
                            UiMetricCard("المحركات", "${statsRuntime?.optJSONArray("active_eight_engines")?.length() ?: 0}/8",
                                "حالة runtime", Color(0xFFB39DFF), Modifier.weight(1f))
                        }
                        Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                    Text("مركز مراقبة الأداء", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                                    TextButton(onClick = { statsRefreshTrigger++ }, enabled = !statsLoading) { Text(if (statsLoading) "جارٍ التحديث…" else "تحديث") }
                                }
                                Text("حالة الخادم: ${if (serverConnected) "متصل" else "غير متصل"} • Exness: ${if (exnessDataConnected) "متصل" else "غير متحقق"} • محرك التداول: ${if (liveArmed) "يعمل" else "متوقف"}")
                                Text(statsLoadText, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                Text("آخر نتيجة تحليل: $analysisText", style = MaterialTheme.typography.bodySmall)
                            }
                        }
                        Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                Text("أداء محركات التنبؤ", fontWeight = FontWeight.Bold)
                                val metrics = statsForecast?.optJSONObject("metrics")
                                Text("العينات المكتملة: ${metrics?.optInt("samples", 0) ?: 0} • MAE: ${metrics?.opt("mae")?.toString() ?: "—"} • sMAPE: ${metrics?.opt("smape_pct")?.toString() ?: "—"}% • دقة الاتجاه: ${metrics?.opt("directional_accuracy_pct")?.toString() ?: "—"}%")
                                Text("توقعات بانتظار تحقق السعر: ${statsForecast?.optInt("pending_observations", 0) ?: 0}")
                                val byModel = statsForecast?.optJSONObject("breakdowns")?.optJSONArray("by_model")
                                if (byModel != null && byModel.length() > 0) {
                                    for (i in 0 until byModel.length()) {
                                        val row = byModel.optJSONObject(i) ?: continue
                                        val m = row.optJSONObject("metrics") ?: JSONObject()
                                        Surface(shape = RoundedCornerShape(15.dp), color = Color(0xFF102238),
                                    border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                                    modifier = Modifier.fillMaxWidth()) {
                                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                        Text(row.optString("group"), fontWeight = FontWeight.Bold, color = Color(0xFFEAF5FC))
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                            UiMetricCard("العينات", m.optInt("samples").toString(), "مكتملة", Color(0xFF6BBEFF), Modifier.weight(1f))
                                            UiMetricCard("MAE", m.opt("mae")?.toString() ?: "—", "خطأ مطلق", Color(0xFFFFC36B), Modifier.weight(1f))
                                            UiMetricCard("sMAPE", m.opt("smape_pct")?.toString()?.plus("%") ?: "—", "خطأ نسبي", Color(0xFFB39DFF), Modifier.weight(1f))
                                        }
                                        UiPerformanceBar("دقة الاتجاه", m.optDouble("directional_accuracy_pct", 0.0).toFloat(),
                                            "${m.opt("directional_accuracy_pct")?.toString() ?: "—"}%", Color(0xFF42DDAA))
                                    }
                                }
                                    }
                                } else {
                                    Text("لا توجد نتائج تنبؤ مكتملة كافية للعرض بعد.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                                Text("لا ترتيب قبل اكتمال العينة المطلوبة؛ الأداء السابق لا يضمن الربح.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                            }
                        }
                        Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                Text("حالة المحركات والاعتمادات", fontWeight = FontWeight.Bold)
                                Text("بيانات التشخيص: ${statsRuntime?.optString("status", "تم الاستعلام") ?: "لم يتم التحميل"}")
                                val activeEight = statsRuntime?.optJSONArray("active_eight_engines")
                                if (activeEight != null && activeEight.length() > 0) {
                                    for (i in 0 until activeEight.length()) {
                                        val item = activeEight.optJSONObject(i) ?: continue
                                        Surface(shape = RoundedCornerShape(14.dp), color = Color(0xFF102238),
                                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                                            modifier = Modifier.fillMaxWidth()) {
                                            Row(Modifier.fillMaxWidth().padding(11.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
                                                horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                                                Box(Modifier.size(9.dp).clip(RoundedCornerShape(50)).background(
                                                    if (item.optString("status").contains("PASS", true) || item.optString("status").contains("READY", true)) Color(0xFF42DDAA) else Color(0xFFFFC36B)))
                                                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                                    Text(item.optString("id", "محرك"), fontWeight = FontWeight.SemiBold)
                                                    Text("أوزان: ${item.optInt("weight_file_count")} • Python: ${if (item.optBoolean("environment_python_present")) "جاهزة" else "غير متاحة"}",
                                                        style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                                }
                                                Text(item.optString("status", "غير محدد"), style = MaterialTheme.typography.labelSmall,
                                                    color = Color(0xFF55E7B5), fontWeight = FontWeight.Bold)
                                            }
                                        }
                                    }
                                } else {
                                    Text("قائمة المحركات الثمانية غير متاحة في استجابة الخادم.", style = MaterialTheme.typography.bodySmall)
                                }
                                val optionalModels = statsRuntime?.optJSONArray("models")
                                if (optionalModels != null && optionalModels.length() > 0) {
                                    Text("نماذج إضافية اختيارية:", fontWeight = FontWeight.SemiBold)
                                    for (i in 0 until optionalModels.length()) {
                                        val item = optionalModels.optJSONObject(i) ?: continue
                                        Text("• ${item.optString("model_id", item.optString("name", "نموذج"))} — الحزم: ${if (item.optBoolean("packages_ready")) "جاهزة" else "ناقصة"} | الأوزان: ${if (item.optBoolean("checkpoint_files_present")) "موجودة" else "غير موجودة"}", style = MaterialTheme.typography.bodySmall)
                                    }
                                }
                            }
                        }
                        Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                Text("أداء الاستراتيجيات", fontWeight = FontWeight.Bold)
                                if (statsStrategies != null && statsStrategies!!.length() > 0) {
                                    for (i in 0 until statsStrategies!!.length()) {
                                        val item = statsStrategies!!.optJSONObject(i) ?: continue
                                        Surface(shape = RoundedCornerShape(15.dp), color = Color(0xFF102238),
                                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                                            modifier = Modifier.fillMaxWidth()) {
                                            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                                Text(item.optString("strategy_key"), fontWeight = FontWeight.Bold)
                                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                                                    UiMetricCard("صفقات مغلقة", item.optInt("closed_demo_trades").toString(), "Demo", Color(0xFF6BBEFF), Modifier.weight(1f))
                                                    UiMetricCard("صافي النتيجة", "${item.opt("net_profit")?.toString() ?: "—"} ${item.optString("currency")}", "بعد التكاليف المسجلة", Color(0xFF42DDAA), Modifier.weight(1f))
                                                }
                                                val rawWin = item.optDouble("win_rate", 0.0)
                                                val winPct = if (rawWin in 0.0..1.0) rawWin * 100.0 else rawWin
                                                UiPerformanceBar("معدل النجاح", winPct.toFloat(),
                                                    item.opt("win_rate")?.toString() ?: "—", Color(0xFF42DDAA))
                                                Text("PF ${item.opt("profit_factor")?.toString() ?: "—"} • أقصى تراجع ${item.opt("max_drawdown_currency")?.toString() ?: "—"} • ${item.optString("status")}",
                                                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                            }
                                        }
                                        val segments = item.optJSONArray("by_instrument_timeframe")
                                        if (segments != null) {
                                            for (j in 0 until segments.length()) {
                                                val segment = segments.optJSONObject(j) ?: continue
                                                Text("  ${segment.optString("instrument_timeframe")} • ${segment.optInt("closed_demo_trades")} صفقة • WR ${segment.opt("win_rate") ?: "—"} • PF ${segment.opt("profit_factor") ?: "—"} • صافي ${segment.opt("net_profit") ?: "—"}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                            }
                                        }
                                    }
                                } else {
                                    Text("لا توجد نتائج Demo مغلقة كافية بعد. نتائج Real لا تدخل التعلم.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                        Surface(shape = RoundedCornerShape(22.dp), color = Color(0xFF0B1B2B),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF26765F)),
                            modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                Text("التعلم والتحسين بموافقتك", fontWeight = FontWeight.Bold,
                                    style = MaterialTheme.typography.titleMedium, color = Color(0xFF65E5B7))
                                Text("المصدر: صفقات Demo المغلقة بعد احتساب التكاليف. لا تُستخدم بيانات Real، ولا تُرسل أوامر تداول.",
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                Text(learningProposalStatus, style = MaterialTheme.typography.bodySmall)
                                Button(onClick = {
                                    if (!learningProposalBusy && appConfigToken.length >= 32) {
                                        learningProposalBusy = true
                                        scope.launch {
                                            val result = withContext(Dispatchers.IO) { runCatching {
                                                TradeApiClient.setApiToken(backendApiToken)
                                                TradeApiClient.createLearningProposal(baseUrl, appConfigToken)
                                            } }
                                            result.onSuccess { proposal ->
                                                learningProposalStatus = "تم إنشاء مقترح محفوظ • بانتظار قرارك"
                                                val pending = withContext(Dispatchers.IO) { runCatching {
                                                    TradeApiClient.pendingLearningProposals(baseUrl, appConfigToken)
                                                } }
                                                pending.onSuccess { learningProposalItems = it.optJSONArray("items") ?: JSONArray() }
                                            }.onFailure { learningProposalStatus = "تعذر إنشاء المقترح: ${it.message}" }
                                            learningProposalBusy = false
                                        }
                                    }
                                }, enabled = !learningProposalBusy && appConfigToken.length >= 32,
                                    modifier = Modifier.fillMaxWidth()) {
                                    Text(if (learningProposalBusy) "جارٍ تحليل نتائج Demo…" else "إنشاء مقترح تعلم جديد")
                                }
                                if (learningProposalItems.length() == 0) {
                                    Text("لا توجد مقترحات معلّقة. أنشئ مقترحًا بعد توافر نتائج Demo كافية.",
                                        style = MaterialTheme.typography.bodySmall)
                                } else {
                                    for (i in 0 until learningProposalItems.length()) {
                                        val item = learningProposalItems.optJSONObject(i) ?: continue
                                        if (item.optString("status") == "pending") {
                                            Surface(shape = RoundedCornerShape(15.dp), color = Color(0xFF102238),
                                                border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF31536A)),
                                                modifier = Modifier.fillMaxWidth()) {
                                                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                                    Text("مقترح ${item.optString("proposal_id").take(8)}", fontWeight = FontWeight.SemiBold)
                                                    Text("إصدار الاستراتيجيات ${item.optInt("base_strategy_revision")} • المحركات ${item.optInt("base_engine_revision")}",
                                                        style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                                    val evidence = item.optJSONObject("evidence") ?: JSONObject()
                                                    Text("الصفقات/التوقعات المؤهلة: ${evidence.optInt("forward_forecast_samples")} توقعًا مستقبليًا مكتملًا",
                                                        style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                                    val engineSuggestions = evidence.optJSONArray("engine_suggestions") ?: JSONArray()
                                                    for (j in 0 until engineSuggestions.length()) {
                                                        val suggestion = engineSuggestions.optJSONObject(j) ?: continue
                                                        Text("${suggestion.optString("engine")}: ${suggestion.optString("current_weight")} ← ${suggestion.optString("suggested_weight")} • ${suggestion.optString("action")}",
                                                            style = MaterialTheme.typography.labelSmall)
                                                    }
                                                    val strategySuggestions = evidence.optJSONArray("strategy_suggestions") ?: JSONArray()
                                                    for (j in 0 until strategySuggestions.length()) {
                                                        val suggestion = strategySuggestions.optJSONObject(j) ?: continue
                                                        Text("${suggestion.optString("strategy_key")}: ${suggestion.optString("current_weight")} ← ${suggestion.optString("suggested_weight")} • ${suggestion.optString("action")}",
                                                            style = MaterialTheme.typography.labelSmall)
                                                    }
                                                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                                        Button(onClick = {
                                                            learningProposalBusy = true
                                                            scope.launch {
                                                                val result = withContext(Dispatchers.IO) { runCatching {
                                                                    TradeApiClient.setApiToken(backendApiToken)
                                                                    TradeApiClient.decideLearningProposal(baseUrl, appConfigToken, item.optString("proposal_id"), true)
                                                                } }
                                                                result.onSuccess { learningProposalStatus = if (it.optBoolean("settings_changed")) "تم تطبيق التغييرات التي وافقت عليها." else "تمت الموافقة؛ لا توجد تغييرات مؤهلة للتطبيق." }
                                                                    .onFailure { learningProposalStatus = "لم يُطبق المقترح: ${it.message}" }
                                                                val pending = withContext(Dispatchers.IO) { runCatching { TradeApiClient.pendingLearningProposals(baseUrl, appConfigToken) } }
                                                                pending.onSuccess { learningProposalItems = it.optJSONArray("items") ?: JSONArray() }
                                                                statsRefreshTrigger++
                                                                learningProposalBusy = false
                                                            }
                                                        }, enabled = !learningProposalBusy, modifier = Modifier.weight(1f)) { Text("موافقة وتطبيق") }
                                                        OutlinedButton(onClick = {
                                                            learningProposalBusy = true
                                                            scope.launch {
                                                                val result = withContext(Dispatchers.IO) { runCatching {
                                                                    TradeApiClient.setApiToken(backendApiToken)
                                                                    TradeApiClient.decideLearningProposal(baseUrl, appConfigToken, item.optString("proposal_id"), false)
                                                                } }
                                                                result.onSuccess { learningProposalStatus = "تم رفض المقترح دون تغيير الإعدادات." }
                                                                    .onFailure { learningProposalStatus = "تعذر رفض المقترح: ${it.message}" }
                                                                val pending = withContext(Dispatchers.IO) { runCatching { TradeApiClient.pendingLearningProposals(baseUrl, appConfigToken) } }
                                                                pending.onSuccess { learningProposalItems = it.optJSONArray("items") ?: JSONArray() }
                                                                learningProposalBusy = false
                                                            }
                                                        }, enabled = !learningProposalBusy, modifier = Modifier.weight(1f)) { Text("رفض") }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                                Text("أوزان المحركات لا تتغير دون بيانات توقعات مستقبلية مؤهلة. لا يمكن اعتماد مقترح قديم بعد تغير الإعدادات.",
                                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.tertiary)
                            }
                        }
                        Surface(shape = RoundedCornerShape(22.dp), color = Color(0xFF0B1B2B),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF8A6330)),
                            modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                                Text("حساب Real • سجل ومراجعة منفصلان", fontWeight = FontWeight.Bold,
                                    style = MaterialTheme.typography.titleMedium, color = Color(0xFFFFD27A))
                                Text(realHistoryStatusText, style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                                val realReport = realHistorySnapshot?.optJSONObject("evidence_report") ?: JSONObject()
                                val lifecycle = realReport.optJSONObject("position_lifecycle_summary") ?: JSONObject()
                                val gaps = realReport.optJSONObject("close_cost_completeness_gaps") ?: JSONObject()
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    UiMetricCard("مراكز مغلقة ومطابقة", lifecycle.optInt("closed_positions_reconciled").toString(),
                                        "Real فقط", Color(0xFFFFD27A), Modifier.weight(1f))
                                    UiMetricCard("مراكز غير مكتملة", lifecycle.optInt("unmatched_or_partial_positions").toString(),
                                        "تحتاج مصالحة", Color(0xFFFF9B71), Modifier.weight(1f))
                                }
                                Text("فجوات التكاليف: ${gaps.toString().take(500)}",
                                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                Text("تعلم Real وصافي الربح غير مفعّلين حتى التحقق من عملة العمولة وإشارات الرسوم وربط الاستراتيجية. لا تُستخدم بيانات Real في Demo.",
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                                Button(onClick = {
                                    if (!realHistoryBusy && appConfigToken.length >= 32) {
                                        realHistoryBusy = true
                                        scope.launch {
                                            val result = withContext(Dispatchers.IO) { runCatching {
                                                TradeApiClient.setApiToken(backendApiToken)
                                                TradeApiClient.syncRealHistory(baseUrl, appConfigToken)
                                            } }
                                            result.onSuccess {
                                                realHistorySnapshot = it
                                                realHistoryStatusText = "اكتملت دفعة مزامنة Real للقراءة فقط • ${it.optInt("pages_read")} صفحات • ${it.optInt("items_scanned")} أحداث"
                                            }.onFailure { realHistoryStatusText = "فشلت مزامنة Real: ${it.message}" }
                                            realHistoryBusy = false
                                        }
                                    }
                                }, enabled = !realHistoryBusy && appConfigToken.length >= 32,
                                    modifier = Modifier.fillMaxWidth()) {
                                    Text(if (realHistoryBusy) "جارٍ مزامنة سجل Real…" else "مزامنة سجل صفقات Real المغلقة")
                                }
                                Button(onClick = {
                                    if (!localRealReviewBusy && appConfigToken.length >= 32) {
                                        localRealReviewBusy = true
                                        scope.launch {
                                            val review = withContext(Dispatchers.IO) { runCatching {
                                                TradeApiClient.setApiToken(backendApiToken)
                                                TradeApiClient.runLocalRealReview(baseUrl, appConfigToken)
                                            } }
                                            review.onSuccess {
                                                localRealReviewText = it.optString("reply").ifBlank { "لم يُنتج العقل المحلي ملخص مراجعة." }
                                            }.onFailure { localRealReviewText = "تعذرت مراجعة Real: ${it.message}" }
                                            localRealReviewBusy = false
                                        }
                                    }
                                }, enabled = !localRealReviewBusy && appConfigToken.length >= 32,
                                    modifier = Modifier.fillMaxWidth()) {
                                    Text(if (localRealReviewBusy) "العقل المحلي يراجع Real…" else "مراجعة حساب Real بالعقل المحلي")
                                }
                                Text(localRealReviewText, style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                                Button(onClick = {
                                    if (!localProjectReviewBusy && appConfigToken.length >= 32) {
                                        localProjectReviewBusy = true
                                        scope.launch {
                                            val review = withContext(Dispatchers.IO) { runCatching {
                                                TradeApiClient.setApiToken(backendApiToken)
                                                TradeApiClient.runLocalProjectReview(baseUrl, appConfigToken)
                                            } }
                                            review.onSuccess {
                                                localProjectReviewText = it.optString("reply").ifBlank { "لم يُنتج العقل المحلي ملخصًا للمراجعة." }
                                            }.onFailure { localProjectReviewText = "تعذرت مراجعة المشروع: ${it.message}" }
                                            localProjectReviewBusy = false
                                        }
                                    }
                                }, enabled = !localProjectReviewBusy && appConfigToken.length >= 32,
                                    modifier = Modifier.fillMaxWidth()) {
                                    Text(if (localProjectReviewBusy) "العقل المحلي يفحص المشروع كله…" else "مراجعة المشروع بالكامل بالعقل المحلي")
                                }
                                Text(localProjectReviewText, style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                        Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                                Text("مركز التحكم بالاستراتيجيات", fontWeight = FontWeight.Bold)
                                Text(strategyConfigStatus, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary)
                                val config = strategyConfig
                                val strategyRows = listOf(
                                    "ema_directional_efficiency_trend" to "اتجاه EMA والكفاءة",
                                    "donchian_atr_breakout" to "اختراق Donchian وATR",
                                    "bollinger_rsi_mean_reversion" to "ارتداد Bollinger وRSI",
                                    "macd_roc_momentum" to "زخم MACD وROC",
                                    "volatility_expansion" to "توسع التقلب",
                                    "liquidity_sweep_reversal" to "استرداد القمم والقيعان"
                                )
                                if (config != null) {
                                    val revision = config.optInt("revision", 0)
                                    val rules = config.optJSONObject("strategies") ?: JSONObject()
                                    strategyRows.forEach { (key, label) ->
                                        val rule = rules.optJSONObject(key) ?: JSONObject()
                                        Surface(
                                            shape = RoundedCornerShape(17.dp),
                                            color = Color(0xFF102238),
                                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                                            modifier = Modifier.fillMaxWidth()
                                        ) {
                                        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                            Column(Modifier.weight(1f)) {
                                                Text(label, fontWeight = FontWeight.SemiBold)
                                                Text("الوزن: ${"%.1f".format(rule.optDouble("weight", 1.0))} / 5", style = MaterialTheme.typography.labelSmall)
                                            }
                                            Switch(
                                                checked = rule.optBoolean("enabled", true),
                                                onCheckedChange = { enabled ->
                                                    val copy = JSONObject((strategyConfig ?: config).toString())
                                                    copy.optJSONObject("strategies")?.optJSONObject(key)?.put("enabled", enabled)
                                                    strategyConfig = copy
                                                },
                                                enabled = !strategyConfigBusy
                                            )
                                        }
                                        Slider(
                                            value = rule.optDouble("weight", 1.0).toFloat().coerceIn(0f, 5f),
                                            onValueChange = { weight ->
                                                val copy = JSONObject((strategyConfig ?: config).toString())
                                                copy.optJSONObject("strategies")?.optJSONObject(key)?.put("weight", weight.toDouble())
                                                strategyConfig = copy
                                            },
                                            valueRange = 0f..5f,
                                            enabled = !strategyConfigBusy
                                        )
                                        Text("الأسواق", style = MaterialTheme.typography.labelSmall)
                                        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState())) {
                                            listOf("forex" to "فوركس", "metals" to "معادن", "energies" to "طاقة", "indices" to "مؤشرات", "crypto" to "عملات رقمية").forEach { (marketId, marketLabel) ->
                                                val selected = (0 until (rule.optJSONArray("markets")?.length() ?: 0)).any { rule.optJSONArray("markets")?.optString(it) == marketId }
                                                FilterChip(selected = selected, onClick = {
                                                    val copy = JSONObject((strategyConfig ?: config).toString())
                                                    val target = copy.optJSONObject("strategies")?.optJSONObject(key) ?: JSONObject()
                                                    val old = target.optJSONArray("markets") ?: JSONArray()
                                                    val values = (0 until old.length()).map { old.optString(it) }.toMutableList()
                                                    if (selected) values.remove(marketId) else values.add(marketId)
                                                    if (values.isNotEmpty()) target.put("markets", JSONArray(values))
                                                    strategyConfig = copy
                                                }, enabled = !strategyConfigBusy, label = { Text(marketLabel) })
                                            }
                                        }
                                        Text("ظروف السوق", style = MaterialTheme.typography.labelSmall)
                                        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState())) {
                                            listOf("trend" to "اتجاه", "range" to "عرضي", "transition" to "انتقالي", "high_volatility" to "تقلب مرتفع").forEach { (regimeId, regimeLabel) ->
                                                val selected = (0 until (rule.optJSONArray("regimes")?.length() ?: 0)).any { rule.optJSONArray("regimes")?.optString(it) == regimeId }
                                                FilterChip(selected = selected, onClick = {
                                                    val copy = JSONObject((strategyConfig ?: config).toString())
                                                    val target = copy.optJSONObject("strategies")?.optJSONObject(key) ?: JSONObject()
                                                    val old = target.optJSONArray("regimes") ?: JSONArray()
                                                    val values = (0 until old.length()).map { old.optString(it) }.toMutableList()
                                                    if (selected) values.remove(regimeId) else values.add(regimeId)
                                                    if (values.isNotEmpty()) target.put("regimes", JSONArray(values))
                                                    strategyConfig = copy
                                                }, enabled = !strategyConfigBusy, label = { Text(regimeLabel) })
                                            }
                                        }
                                        Text("الأطر الزمنية", style = MaterialTheme.typography.labelSmall)
                                        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState())) {
                                            listOf("1m", "5m", "15m", "30m", "1h", "4h").forEach { frame ->
                                                val selected = (0 until (rule.optJSONArray("timeframes")?.length() ?: 0)).any { rule.optJSONArray("timeframes")?.optString(it) == frame }
                                                FilterChip(selected = selected, onClick = {
                                                    val copy = JSONObject((strategyConfig ?: config).toString())
                                                    val target = copy.optJSONObject("strategies")?.optJSONObject(key) ?: JSONObject()
                                                    val old = target.optJSONArray("timeframes") ?: JSONArray()
                                                    val values = (0 until old.length()).map { old.optString(it) }.toMutableList()
                                                    if (selected) values.remove(frame) else values.add(frame)
                                                    if (values.isNotEmpty()) target.put("timeframes", JSONArray(values))
                                                    strategyConfig = copy
                                                }, enabled = !strategyConfigBusy, label = { Text(frame) })
                                            }
                                        }
                                        Text("الحد الأدنى لقوة الإشارة: ${rule.optInt("minimum_strength", 1)}", style = MaterialTheme.typography.labelSmall)
                                        Slider(value = rule.optInt("minimum_strength", 1).toFloat().coerceIn(0f, 5f),
                                            onValueChange = { value ->
                                                val copy = JSONObject((strategyConfig ?: config).toString())
                                                copy.optJSONObject("strategies")?.optJSONObject(key)?.put("minimum_strength", value.toInt())
                                                strategyConfig = copy
                                            }, valueRange = 0f..5f, steps = 4, enabled = !strategyConfigBusy)
                                        Divider(color = MaterialTheme.colorScheme.outlineVariant)
                                        }
                                        }
                                    }
                                    val strategyGlobal = config.optJSONObject("global") ?: JSONObject()
                                    Text("الحد الأدنى لاتفاق الاستراتيجيات: ${"%.2f".format(strategyGlobal.optDouble("minimum_agreement", 0.67))}", style = MaterialTheme.typography.labelSmall)
                                    Slider(value = strategyGlobal.optDouble("minimum_agreement", 0.67).toFloat().coerceIn(0.5f, 1f),
                                        onValueChange = { value ->
                                            val copy = JSONObject((strategyConfig ?: config).toString())
                                            copy.optJSONObject("global")?.put("minimum_agreement", value.toDouble())
                                            strategyConfig = copy
                                        }, valueRange = 0.5f..1f, steps = 49, enabled = !strategyConfigBusy)
                                    Text("الحد الأدنى لمجموع النقاط الموزونة: ${"%.1f".format(strategyGlobal.optDouble("minimum_weighted_score", 3.0))}", style = MaterialTheme.typography.labelSmall)
                                    Slider(value = strategyGlobal.optDouble("minimum_weighted_score", 3.0).toFloat().coerceIn(1f, 20f),
                                        onValueChange = { value ->
                                            val copy = JSONObject((strategyConfig ?: config).toString())
                                            copy.optJSONObject("global")?.put("minimum_weighted_score", value.toDouble())
                                            strategyConfig = copy
                                        }, valueRange = 1f..20f, enabled = !strategyConfigBusy)
                                    Text("الأسواق والأطر الزمنية قابلة للتخصيص. تظل ظروف الانتقال والتقلب المرتفع في حالة WAIT بقيد أمان ثابت حتى اعتماد اختبار مستقل.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    Button(
                                        modifier = Modifier.fillMaxWidth(),
                                        enabled = !strategyConfigBusy && appConfigToken.isNotBlank() && serverConnected,
                                        onClick = {
                                            strategyConfigBusy = true
                                            scope.launch {
                                                val payload = JSONObject()
                                                    .put("global", config.optJSONObject("global") ?: JSONObject())
                                                    .put("strategies", config.optJSONObject("strategies") ?: JSONObject())
                                                val result = withContext(Dispatchers.IO) {
                                                    runCatching { TradeApiClient.saveStrategyConfig(baseUrl, appConfigToken, payload, revision) }
                                                }
                                                result.onSuccess {
                                                    strategyConfig = it
                                                    strategyConfigStatus = "تم حفظ الإصدار ${it.optInt("revision")} على الخادم."
                                                    statsRefreshTrigger++
                                                }.onFailure { strategyConfigStatus = "تعذر الحفظ: ${it.message ?: "خطأ اتصال"}" }
                                                strategyConfigBusy = false
                                            }
                                        }
                                    ) { Text(if (strategyConfigBusy) "جارٍ الحفظ..." else "حفظ إعدادات الاستراتيجيات") }
                                    val priorRevision = (0 until strategyConfigHistory.length())
                                        .mapNotNull { strategyConfigHistory.optJSONObject(it)?.optInt("revision") }
                                        .filter { it < revision }.maxOrNull()
                                    OutlinedButton(
                                        modifier = Modifier.fillMaxWidth(),
                                        enabled = !strategyConfigBusy && priorRevision != null && serverConnected,
                                        onClick = {
                                            val target = priorRevision ?: return@OutlinedButton
                                            strategyConfigBusy = true
                                            scope.launch {
                                                val result = withContext(Dispatchers.IO) {
                                                    runCatching { TradeApiClient.rollbackStrategyConfig(baseUrl, appConfigToken, target, revision) }
                                                }
                                                result.onSuccess {
                                                    strategyConfig = it
                                                    strategyConfigStatus = "تم إنشاء إصدار جديد بالتراجع إلى إعدادات الإصدار $target."
                                                    statsRefreshTrigger++
                                                }.onFailure { strategyConfigStatus = "فشل التراجع: ${it.message ?: "خطأ اتصال"}" }
                                                strategyConfigBusy = false
                                            }
                                        }
                                    ) { Text("التراجع إلى آخر إصدار محفوظ") }
                                    Text("الإصدار الحالي: $revision • عدد الإصدارات المسجلة: ${strategyConfigHistory.length()} • التنفيذ: بحثي فقط", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.secondary)
                                } else {
                                    Text("أدخل APP_CONFIG_TOKEN ثم حدّث تقارير الأداء لتحميل إعدادات الاستراتيجيات.", style = MaterialTheme.typography.bodySmall)
                                }
                            }
                        }
                        Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                                Text("مركز التحكم بالمحركات الثمانية", fontWeight = FontWeight.Bold)
                                Text(engineConfigStatus, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary)
                                val config = engineConfig
                                val engineRows = listOf(
                                    "chronos_bolt_tiny" to "Chronos Bolt Tiny",
                                    "chronos_2" to "Chronos-2",
                                    "granite_ttm_r2" to "Granite TTM R2",
                                    "kronos_mini" to "Kronos Mini",
                                    "toto_2_22m" to "Toto 2.0 22M",
                                    "toto_2_4m" to "Toto 2.0 4M",
                                    "tirex" to "TiRex",
                                    "sundial_base_128m" to "Sundial Base 128M"
                                )
                                if (config != null) {
                                    val revision = config.optInt("revision", 0)
                                    val rules = config.optJSONObject("engines") ?: JSONObject()
                                    engineRows.forEach { (key, label) ->
                                        val rule = rules.optJSONObject(key) ?: JSONObject()
                                        Surface(
                                            shape = RoundedCornerShape(17.dp),
                                            color = Color(0xFF102238),
                                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                                            modifier = Modifier.fillMaxWidth()
                                        ) {
                                        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                            Column(Modifier.weight(1f)) {
                                                Text(label, fontWeight = FontWeight.SemiBold)
                                                Text("الوزن: ${"%.1f".format(rule.optDouble("weight", 1.0))} / 5", style = MaterialTheme.typography.labelSmall)
                                            }
                                            Switch(checked = rule.optBoolean("enabled", true), onCheckedChange = { enabled ->
                                                val copy = JSONObject((engineConfig ?: config).toString())
                                                copy.optJSONObject("engines")?.optJSONObject(key)?.put("enabled", enabled)
                                                engineConfig = copy
                                            }, enabled = !engineConfigBusy)
                                        }
                                        Slider(value = rule.optDouble("weight", 1.0).toFloat().coerceIn(0f, 5f),
                                            onValueChange = { weight ->
                                                val copy = JSONObject((engineConfig ?: config).toString())
                                                copy.optJSONObject("engines")?.optJSONObject(key)?.put("weight", weight.toDouble())
                                                engineConfig = copy
                                            }, valueRange = 0f..5f, enabled = !engineConfigBusy)
                                        Text("الأطر الزمنية", style = MaterialTheme.typography.labelSmall)
                                        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState())) {
                                            listOf("1m", "5m", "15m", "30m", "1h", "4h").forEach { frame ->
                                                val selected = (0 until (rule.optJSONArray("timeframes")?.length() ?: 0)).any { rule.optJSONArray("timeframes")?.optString(it) == frame }
                                                FilterChip(selected = selected, onClick = {
                                                    val copy = JSONObject((engineConfig ?: config).toString())
                                                    val target = copy.optJSONObject("engines")?.optJSONObject(key) ?: JSONObject()
                                                    val old = target.optJSONArray("timeframes") ?: JSONArray()
                                                    val values = (0 until old.length()).map { old.optString(it) }.toMutableList()
                                                    if (selected) values.remove(frame) else values.add(frame)
                                                    if (values.isNotEmpty()) target.put("timeframes", JSONArray(values))
                                                    engineConfig = copy
                                                }, enabled = !engineConfigBusy, label = { Text(frame) })
                                            }
                                        }
                                        Divider(color = MaterialTheme.colorScheme.outlineVariant)
                                        }
                                        }
                                    }
                                    val global = config.optJSONObject("global") ?: JSONObject()
                                    Text("الحد الأدنى للمحركات الفعالة: ${global.optInt("minimum_active_engines", 5)} من 8", style = MaterialTheme.typography.labelSmall)
                                    Slider(value = global.optInt("minimum_active_engines", 5).toFloat().coerceIn(4f, 8f),
                                        onValueChange = { value ->
                                            val copy = JSONObject((engineConfig ?: config).toString())
                                            copy.optJSONObject("global")?.put("minimum_active_engines", value.toInt())
                                            engineConfig = copy
                                        }, valueRange = 4f..8f, steps = 3, enabled = !engineConfigBusy)
                                    Text("أقصى تشتت مسموح: ${"%.1f".format(global.optDouble("maximum_dispersion_pct", 2.0))}%", style = MaterialTheme.typography.labelSmall)
                                    Slider(value = global.optDouble("maximum_dispersion_pct", 2.0).toFloat().coerceIn(0.1f, 20f),
                                        onValueChange = { value ->
                                            val copy = JSONObject((engineConfig ?: config).toString())
                                            copy.optJSONObject("global")?.put("maximum_dispersion_pct", value.toDouble())
                                            engineConfig = copy
                                        }, valueRange = 0.1f..20f, enabled = !engineConfigBusy)
                                    Button(modifier = Modifier.fillMaxWidth(),
                                        enabled = !engineConfigBusy && appConfigToken.isNotBlank() && serverConnected,
                                        onClick = {
                                            engineConfigBusy = true
                                            scope.launch {
                                                val payload = JSONObject()
                                                    .put("global", config.optJSONObject("global") ?: JSONObject())
                                                    .put("engines", config.optJSONObject("engines") ?: JSONObject())
                                                val result = withContext(Dispatchers.IO) {
                                                    runCatching { TradeApiClient.saveEngineConfig(baseUrl, appConfigToken, payload, revision) }
                                                }
                                                result.onSuccess {
                                                    engineConfig = it
                                                    engineConfigStatus = "تم حفظ إعدادات المحركات بالإصدار ${it.optInt("revision")}."
                                                    statsRefreshTrigger++
                                                }.onFailure { engineConfigStatus = "تعذر الحفظ: ${it.message ?: "خطأ اتصال"}" }
                                                engineConfigBusy = false
                                            }
                                        }
                                    ) { Text(if (engineConfigBusy) "جارٍ الحفظ..." else "حفظ إعدادات المحركات") }
                                    val priorRevision = (0 until engineConfigHistory.length())
                                        .mapNotNull { engineConfigHistory.optJSONObject(it)?.optInt("revision") }
                                        .filter { it < revision }.maxOrNull()
                                    OutlinedButton(modifier = Modifier.fillMaxWidth(),
                                        enabled = !engineConfigBusy && priorRevision != null && serverConnected,
                                        onClick = {
                                            val target = priorRevision ?: return@OutlinedButton
                                            engineConfigBusy = true
                                            scope.launch {
                                                val result = withContext(Dispatchers.IO) {
                                                    runCatching { TradeApiClient.rollbackEngineConfig(baseUrl, appConfigToken, target, revision) }
                                                }
                                                result.onSuccess {
                                                    engineConfig = it
                                                    engineConfigStatus = "تم التراجع إلى إعدادات الإصدار $target بإنشاء إصدار جديد."
                                                    statsRefreshTrigger++
                                                }.onFailure { engineConfigStatus = "فشل التراجع: ${it.message ?: "خطأ اتصال"}" }
                                                engineConfigBusy = false
                                            }
                                        }
                                    ) { Text("التراجع إلى آخر إعدادات محفوظة") }
                                    Text("الإصدار الحالي: $revision • أقل عدد للمحركات الفعالة: ${global.optInt("minimum_active_engines", 5)} • الاستدلال بحثي فقط؛ لا أوامر تداول.", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.secondary)
                                } else {
                                    Text("أدخل APP_CONFIG_TOKEN ثم حدّث تقارير الأداء لتحميل إعدادات المحركات.", style = MaterialTheme.typography.bodySmall)
                                }
                            }
                        }
                        Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text("تحسين الإعدادات من نتائج Demo", fontWeight = FontWeight.Bold)
                                Text(demoOptimizationStatus, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary)
                                Button(
                                    modifier = Modifier.fillMaxWidth(),
                                    enabled = !localStrategyReviewBusy && appConfigToken.isNotBlank() && serverConnected,
                                    onClick = {
                                        localStrategyReviewBusy = true
                                        scope.launch {
                                            val result = withContext(Dispatchers.IO) {
                                                runCatching {
                                                    TradeApiClient.setApiToken(backendApiToken)
                                                    TradeApiClient.runLocalDemoStrategyReview(baseUrl, appConfigToken)
                                                }
                                            }
                                            result.onSuccess { payload ->
                                                localStrategyReviewText = payload.optString("summary", "اكتملت المراجعة دون ملخص.")
                                                localStrategyReviewCompleted = payload.optBoolean("advisory_only", false) && payload.optBoolean("automatic_changes_applied", false).not()
                                                statsRefreshTrigger++
                                            }.onFailure { error ->
                                                localStrategyReviewText = "تعذرت مراجعة العقل المحلي: ${error.message ?: "الخادم غير جاهز"}"
                                                localStrategyReviewCompleted = false
                                            }
                                            localStrategyReviewBusy = false
                                        }
                                    }
                                ) { Text(if (localStrategyReviewBusy) "العقل المحلي يحلل نتائج Demo..." else "اطلب مراجعة العقل المحلي للاستراتيجيات الست") }
                                Text(localStrategyReviewText, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                OutlinedButton(
                                    modifier = Modifier.fillMaxWidth(),
                                    enabled = localStrategyReviewCompleted && !strategyConfigBusy &&
                                        appConfigToken.isNotBlank() && serverConnected &&
                                        strategyConfig != null && demoOptimization?.optJSONObject("proposed_config") != null,
                                    onClick = {
                                        val current = strategyConfig ?: return@OutlinedButton
                                        val proposed = demoOptimization?.optJSONObject("proposed_config") ?: return@OutlinedButton
                                        strategyConfigBusy = true
                                        scope.launch {
                                            val result = withContext(Dispatchers.IO) {
                                                runCatching {
                                                    TradeApiClient.saveStrategyConfig(
                                                        baseUrl, appConfigToken, proposed,
                                                        current.optInt("revision", 0),
                                                        "demo_evidence_local_ai_review_user_approved"
                                                    )
                                                }
                                            }
                                            result.onSuccess {
                                                strategyConfig = it
                                                strategyConfigStatus = "تم اعتماد الأوزان المقترحة من دليل Demo بقرارك • الإصدار ${it.optInt("revision")}."
                                                localStrategyReviewCompleted = false
                                                statsRefreshTrigger++
                                            }.onFailure { error ->
                                                strategyConfigStatus = "لم تُحفظ توصيات Demo: ${error.message ?: "تعارض إصدار أو خطأ اتصال"}"
                                            }
                                            strategyConfigBusy = false
                                        }
                                    }
                                ) { Text("اعتماد أوزان Demo المقترحة بعد مراجعة العقل المحلي") }
                                val suggestions = demoOptimization?.optJSONArray("suggestions")
                                if (suggestions != null && suggestions.length() > 0) {
                                    for (i in 0 until suggestions.length()) {
                                        val item = suggestions.optJSONObject(i) ?: continue
                                        Text(item.optString("strategy_key"), fontWeight = FontWeight.SemiBold)
                                        Text("الوزن الحالي: ${item.optDouble("current_weight")} • المقترح: ${item.optDouble("suggested_weight")} • ${item.optString("action")}", style = MaterialTheme.typography.bodySmall)
                                        Text(item.optString("reason"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        val segments = item.optJSONArray("by_instrument_timeframe")
                                        if (segments != null) {
                                            for (j in 0 until segments.length()) {
                                                val segment = segments.optJSONObject(j) ?: continue
                                                Text("  ${segment.optString("instrument_timeframe")}: ${segment.optInt("closed_demo_trades")} صفقات • WR ${segment.opt("win_rate") ?: "—"} • PF ${segment.opt("profit_factor") ?: "—"} • صافي ${segment.opt("net_profit") ?: "—"}", style = MaterialTheme.typography.labelSmall)
                                            }
                                        }
                                        Divider(color = MaterialTheme.colorScheme.outlineVariant)
                                    }
                                } else {
                                    Text("لا توجد نتائج موثقة كافية لاقتراح تغيير آمن. يجب أن تكون الصفقات مغلقة ومطابقة مع Exness وتشمل التكاليف.", style = MaterialTheme.typography.bodySmall)
                                }
                                Text("اقتراحات فقط؛ التعديل والحفظ يدويان، ونتائج Real مستبعدة.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                            }
                        }
                        Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                Text("مزودو الذكاء الاصطناعي عبر API", fontWeight = FontWeight.Bold)
                                val providers = statsProviders?.optJSONObject("providers")
                                val providerRouter = statsProviders?.optJSONObject("provider_router") ?: JSONObject()
                                val providerUsagePolicy = statsProviders?.optJSONObject("provider_usage_policy") ?: JSONObject()
                                val eligibleProviders = providerUsagePolicy.optJSONArray("eligible_providers") ?: JSONArray()
                                val eligibleLabels = (0 until eligibleProviders.length()).joinToString("، ") { eligibleProviders.optString(it) }
                                Text("المزودون المؤهلون وفق موافقات الخصوصية والفوترة والحصص: ${eligibleLabels.ifBlank { "لا يوجد" }}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.secondary)
                                if (providers != null) {
                                    val providerNames = providers.keys()
                                    while (providerNames.hasNext()) {
                                        val provider = providerNames.next()
                                        val item = providers.optJSONObject(provider) ?: continue
                                        val providerLabel = when (provider) {
                                            "gemini" -> "Gemini"
                                            "groq" -> "GroqCloud"
                                            "cloudflare" -> "Cloudflare Workers AI"
                                            "zai" -> "Z.AI"
                                            "local" -> "العقل المحلي على الخادم (llama.cpp)"
                                            "deepseek" -> "DeepSeek (مدفوع)"
                                            "fortytwo" -> "Fortytwo (مجاني/مراجعة فقط)"
                                            else -> provider
                                        }
                                        val metrics = item.optJSONObject("metrics") ?: JSONObject()
                                        val configured = item.optBoolean("configured", false)
                                        val requests = metrics.optInt("requests")
                                        val successes = metrics.optInt("successes")
                                        val failures = metrics.optInt("failures")
                                        val successRate = if (requests > 0) successes.toFloat() * 100f / requests.toFloat() else 0f
                                        Surface(shape = RoundedCornerShape(16.dp), color = Color(0xFF102238),
                                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                                            modifier = Modifier.fillMaxWidth()) {
                                            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                                Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
                                                    horizontalArrangement = Arrangement.SpaceBetween) {
                                                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                                        Text(providerLabel, fontWeight = FontWeight.Bold)
                                                        Text("النموذج: ${item.optString("model", "غير معلن")}",
                                                            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                                    }
                                                    Text(if (configured) "مُعدّ" else "بانتظار الإعداد",
                                                        color = if (configured) Color(0xFF55E7B5) else Color(0xFFFFC36B),
                                                        style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold)
                                                }
                                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                                                    UiMetricCard("الطلبات", requests.toString(), "إجمالي مسجل", Color(0xFF6BBEFF), Modifier.weight(1f))
                                                    UiMetricCard("ناجحة", successes.toString(), "استجابات", Color(0xFF42DDAA), Modifier.weight(1f))
                                                    UiMetricCard("فاشلة", failures.toString(), "أخطاء", Color(0xFFFF8798), Modifier.weight(1f))
                                                }
                                                UiPerformanceBar("معدل نجاح الطلبات", successRate,
                                                    if (requests > 0) "${"%.1f".format(successRate)}%" else "لا توجد عينات", Color(0xFF42DDAA))
                                                Text("آخر استجابة: ${metrics.opt("last_latency_ms")?.toString() ?: "—"} ms • آخر حالة: ${metrics.optString("last_status", "لم يُختبر")}",
                                                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                                Text("Tokens: إدخال ${metrics.optInt("input_tokens")} • إخراج ${metrics.optInt("output_tokens")} • الإجمالي ${metrics.optInt("total_tokens")}",
                                                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        val routed = providerRouter.optJSONObject(provider)
                                        if (routed != null) {
                                            Text("عداد الراوتر المحفوظ اليوم: ${routed.optInt("requests_today")} طلب • نجاح ${routed.optInt("successes")} • فشل ${routed.optInt("failures")} • القاطع: ${if (routed.optBoolean("circuit_open")) "مفتوح مؤقتًا" else "مغلق"}", style = MaterialTheme.typography.bodySmall)
                                            val dailyTokenCap = routed.optInt("daily_token_cap", 0)
                                            val dailyRequestCap = routed.optInt("daily_request_cap", 0)
                                            val tokenUsage = if (dailyTokenCap > 0) "${routed.optInt("tokens_today")}/$dailyTokenCap رمز محتسب • متبقي ${routed.optInt("tokens_remaining")}" else "${routed.optInt("tokens_today")} رمز محتسب • السقف غير مضبوط"
                                            val requestUsage = if (dailyRequestCap > 0) "${routed.optInt("requests_today")}/$dailyRequestCap طلب • متبقي ${routed.optInt("requests_remaining")}" else "${routed.optInt("requests_today")} طلب • السقف غير مضبوط"
                                            val quotaStatus = when {
                                                routed.optBoolean("quota_limited") -> "بلغ الحد"
                                                dailyTokenCap <= 0 && dailyRequestCap <= 0 -> "السقف غير مضبوط"
                                                else -> "ضمن السقف"
                                            }
                                            Text("ميزانية اليوم: $tokenUsage | $requestUsage | $quotaStatus", style = MaterialTheme.typography.bodySmall, color = if (routed.optBoolean("quota_limited")) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.secondary)
                                            Text("دوام سجل الراوتر: ${if (routed.optBoolean("durability_confirmed")) "مؤكد على التخزين الدائم" else "غير مؤكد؛ تحقق من وحدة التخزين على Blitz"}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                                        }
                                        if (provider == "fortytwo") {
                                            Text("تنبيه خصوصية: طلبات النموذج المجاني تُجمع وتُستخدم لتحسين الخدمة؛ لا تُرسل بيانات شخصية أو سرية أو بيانات حساب Exness.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                                            val rolling = routed?.optJSONObject("rolling_limits")
                                            if (rolling != null) Text("حدود Fortytwo المحلية: ${rolling.optInt("requests_last_minute")}/${rolling.optInt("local_requests_per_minute_cap")} طلب/دقيقة • ${rolling.optInt("requests_last_hour")}/${rolling.optInt("local_requests_per_hour_cap")} طلب/ساعة • ${rolling.optInt("estimated_tokens_last_hour")}/${rolling.optInt("local_hourly_token_cap")} رمز/ساعة", style = MaterialTheme.typography.bodySmall)
                                        }
                                        if (provider == "deepseek") {
                                            val deepseekEligible = (0 until eligibleProviders.length()).any { eligibleProviders.optString(it) == "deepseek" }
                                            val demoReviewOptIn = providerUsagePolicy.optBoolean("deepseek_demo_review_opt_in", false)
                                            Text(if (deepseekEligible) "DeepSeek API مدفوع ومؤهل ضمن سقفي الطلبات والرموز اليوميين المضبوطين." else "DeepSeek API مدفوع؛ يلزم مفتاح API وموافقة الاستخدام المدفوع وسقفا يوميان موجبان قبل التفعيل.", style = MaterialTheme.typography.bodySmall, color = if (deepseekEligible) MaterialTheme.colorScheme.secondary else MaterialTheme.colorScheme.tertiary)
                                            Text(if (demoReviewOptIn) "مراجعة نتائج Demo بواسطة DeepSeek مفعّلة بعد موافقة الخصوصية." else "مراجعة نتائج Demo بواسطة DeepSeek متوقفة حتى تفعيل موافقة الخصوصية المنفصلة.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                                        }
                                        if (provider == "cloudflare") {
                                            Text("معرّف الحساب: ${if (item.optBoolean("account_id_configured")) "مُعدّ" else "مفقود"}", style = MaterialTheme.typography.bodySmall)
                                        }
                                            }
                                        }
                                    }
                                    Text("عدادات Tokens مؤقتة؛ لا تمثل إجمالي الفوترة لدى المزود.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                                } else {
                                    Text("تعذر قراءة حالة مزودي API من الخادم.", style = MaterialTheme.typography.bodySmall)
                                }
                                val aiReviewCount = (0 until (statsAiEvents?.length() ?: 0)).count { index ->
                                    statsAiEvents?.optJSONObject(index)?.optString("event_type") == "ai_review"
                                }
                                Text("مراجعات AI: $aiReviewCount • الأحداث: ${statsAiEvents?.length() ?: 0}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                
                            }
                        }
                        Text("مقاييس Demo لا تضمن أداء Real. هذه الشاشة للقراءة فقط.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                "notifications" -> {
                    UiSectionHeading("مركز التنبيهات", "متابعة أحداث النظام ومراجعات العقل المحلي")
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        UiMetricCard("أحداث حديثة", supervisorEvents.length().toString(), "من الخادم", Color(0xFF6BBEFF), Modifier.weight(1f))
                        UiMetricCard("مشرف AI", if (supervisorReviewBusy) "يفحص" else "مراقبة",
                            if (supervisorReviewBusy) "جارٍ التحليل" else "حالة المشرف", Color(0xFF42DDAA), Modifier.weight(1f))
                    }
                    Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Text("الإشعارات", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                            Text("تنبيهات الصفقات والاتصال وقرارات مشرف الذكاء المحلي وأخطاء المحركات.", style = MaterialTheme.typography.bodyMedium)
                            Text(supervisorStatusText, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Text(supervisorJournalText, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.secondary)
                            Button(onClick = { activeScreen = "ai_chat" }, modifier = Modifier.fillMaxWidth()) { Text("فتح محادثة العقل المحلي") }
                            Text("أحدث أحداث المشرف", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                            if (supervisorEvents.length() == 0) {
                                Text("لا توجد أحداث مشرف محفوظة حتى الآن. ستظهر هنا بعد وصولها من الخادم.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else {
                                for (index in 0 until minOf(12, supervisorEvents.length())) {
                                    val event = supervisorEvents.optJSONObject(index) ?: continue
                                    val payload = event.optJSONObject("payload") ?: JSONObject()
                                    val details = payload.optJSONObject("details") ?: JSONObject()
                                    val kind = event.optString("event_type", "system")
                                    val title = when {
                                        payload.optString("component").startsWith("local_ai_") -> "العقل المحلي • مراجعة"
                                        kind == "risk_gate" -> "بوابة المخاطر"
                                        kind == "engine_health" -> "صحة المحركات"
                                        kind == "analysis" -> "إشارة بحثية"
                                        kind == "exception" -> "خطأ بالنظام"
                                        else -> "حدث من المشرف"
                                    }
                                    val summary = details.optString("summary").ifBlank { payload.optString("reason").ifBlank { payload.optString("status", "تم تسجيل الحدث") } }
                                    Surface(shape = RoundedCornerShape(16.dp), color = Color(0xFF101F30), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)), modifier = Modifier.fillMaxWidth()) {
                                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                            Text(title, fontWeight = FontWeight.Bold, color = MaterialTheme.colorScheme.primary)
                                            Text("${event.optString("account_mode", "system").uppercase()} • $kind", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.secondary)
                                            Text(summary, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        }
                                    }
                                }
                            }
                            Divider(color = Color(0xFF24465B))
                            Text("إذن إشعارات Android", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
                            Button(onClick = { activity?.requestTradeEventNotifications() }, modifier = Modifier.fillMaxWidth()) { Text("تفعيل إذن الإشعارات") }
                            Button(onClick = { postLiveTradingNotification(context, "إشعار تجريبي", "إشعارات Trade Signal Lab تعمل على هذا الجهاز.") }, modifier = Modifier.fillMaxWidth()) { Text("إرسال إشعار تجريبي") }
                        }
                    }
                }
                else -> {
                    UiSectionHeading("مركز الإعدادات", "تحكم واضح في الحساب والاتصال والتنبيهات")
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        UiMetricCard("حساب التداول", liveAccountMode.uppercase(),
                            if (liveAccountMode == "demo") "تجريبي" else "حقيقي",
                            if (liveAccountMode == "demo") Color(0xFF6BBEFF) else Color(0xFFFFC36B), Modifier.weight(1f))
                        UiMetricCard("المراقبة", if (liveArmed) "نشطة" else "متوقفة",
                            "حالة المحرك", if (liveArmed) Color(0xFF42DDAA) else Color(0xFFFFB86B), Modifier.weight(1f))
                    }
                    Surface(shape = RoundedCornerShape(22.dp), color = Color(0xFF0B1B2B),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF12C995)),
                        modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                Icon(Icons.Filled.ShowChart, contentDescription = null, tint = Color(0xFF35E6A7))
                                Spacer(Modifier.width(8.dp))
                                Text("إدارة التداول", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                                Spacer(Modifier.weight(1f))
                                Surface(shape = RoundedCornerShape(50), color = if (liveArmed) Color(0xFF123F35) else Color(0xFF3A2C1C)) {
                                    Text(if (liveArmed) "نشط" else "متوقف", modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
                                        color = if (liveArmed) Color(0xFF5AE6B7) else Color(0xFFFFC36B), style = MaterialTheme.typography.labelSmall)
                                }
                            }
                            Text("Real لا يبدأ بمجرد فتح الإعدادات؛ يتطلب فحص الجاهزية وتأكيدًا منفصلًا.", style = MaterialTheme.typography.bodySmall, color = Color(0xFFA9BECE))
                            Button(enabled = !liveBusy && (!liveArmed || liveAccountMode == "real"), onClick = {
                                liveAccountMode = "real"
                                prefs.edit().putString("live_account_mode", "real").apply()
                                showLiveTradingSettings = true
                            }, modifier = Modifier.fillMaxWidth()) {
                                Text(if (liveArmed && liveAccountMode == "real") "إدارة / إيقاف التداول الحقيقي" else "إعداد تداول Exness Real")
                            }
                            if (liveArmed && liveAccountMode == "demo") {
                                Text("أوقف جلسة Demo أولًا قبل الانتقال إلى Real.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                            }
                        }
                    }
                    Surface(shape = RoundedCornerShape(22.dp), color = Color(0xFF0B1B2B),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                        modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                            Text("الحساب والاتصال", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                            Text("بيانات Exness المشفرة ورموز الوصول محفوظة في أماكنها المخصصة.", style = MaterialTheme.typography.bodySmall, color = Color(0xFFA9BECE))
                            Button(onClick = { showAccountSettings = true }, modifier = Modifier.fillMaxWidth()) {
                                Icon(Icons.Filled.Settings, contentDescription = null)
                                Spacer(Modifier.width(7.dp))
                                Text("فتح إعدادات حساب Exness والخادم")
                            }
                        }
                    }
                    Surface(shape = RoundedCornerShape(22.dp), color = Color(0xFF0B1B2B),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF19A77F)),
                        modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                Icon(Icons.Filled.SystemUpdate, contentDescription = null, tint = Color(0xFF35E6A7))
                                Spacer(Modifier.width(8.dp))
                                Text("تحديث التطبيق", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                                Spacer(Modifier.weight(1f))
                                Surface(shape = RoundedCornerShape(50), color = Color(0xFF123F35)) {
                                    Text("v${BuildConfig.VERSION_NAME}", modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
                                        color = Color(0xFF5AE6B7), style = MaterialTheme.typography.labelSmall)
                                }
                            }
                            Text(appUpdateStatus, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            appUpdateInfo?.let { info ->
                                Text("الإصدار المتاح: ${info.optString("version_name", "—")} • رقم ${info.optInt("version_code", 0)}",
                                    style = MaterialTheme.typography.bodyMedium, color = Color(0xFFBFF5E3))
                                Text(info.optString("release_notes", "تحسينات وإصلاحات."), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                                OutlinedButton(
                                    enabled = !appUpdateBusy,
                                    onClick = {
                                        appUpdateBusy = true
                                        appUpdateStatus = "جارٍ فحص الإصدار من الخادم…"
                                        scope.launch {
                                            val result = withContext(Dispatchers.IO) { runCatching {
                                                TradeApiClient.setApiToken(backendApiToken)
                                                TradeApiClient.getAppUpdateInfo(baseUrl, appConfigToken)
                                            } }
                                            result.onSuccess { info ->
                                                appUpdateInfo = info
                                                val available = info.optInt("version_code", 0) > BuildConfig.VERSION_CODE
                                                appUpdateStatus = if (available) "يتوفر تحديث جديد. سيحتفظ Android بالبيانات إذا كان توقيع الإصدار مطابقًا." else "أنت تستخدم أحدث إصدار منشور."
                                            }.onFailure { appUpdateStatus = "تعذر فحص التحديث: ${it.message ?: "خطأ اتصال"}" }
                                            appUpdateBusy = false
                                        }
                                    },
                                    modifier = Modifier.weight(1f)
                                ) { Text(if (appUpdateBusy) "جارٍ الفحص…" else "فحص التحديث") }
                                Button(
                                    enabled = !appUpdateBusy && (appUpdateInfo?.optInt("version_code", 0) ?: 0) > BuildConfig.VERSION_CODE,
                                    onClick = {
                                        appUpdateBusy = true
                                        appUpdateStatus = "جارٍ تنزيل التحديث والتحقق منه…"
                                        scope.launch {
                                            val result = withContext(Dispatchers.IO) { runCatching {
                                                TradeApiClient.setApiToken(backendApiToken)
                                                val info = appUpdateInfo ?: error("افحص التحديث أولاً.")
                                                val bytes = TradeApiClient.downloadAppUpdate(baseUrl, appConfigToken)
                                                require(bytes.size > 1024 * 1024) { "ملف التحديث غير مكتمل." }
                                                val expectedHash = info.optString("sha256").lowercase()
                                                val actualHash = MessageDigest.getInstance("SHA-256").digest(bytes)
                                                    .joinToString("") { "%02x".format(it.toInt() and 0xff) }
                                                require(expectedHash.length == 64 && actualHash == expectedHash) { "فشل التحقق من SHA-256؛ لن يتم فتح ملف التثبيت." }
                                                val file = File(context.cacheDir, "updates/trade-signal-lab-update.apk")
                                                file.parentFile?.mkdirs()
                                                FileOutputStream(file).use { it.write(bytes); it.fd.sync() }
                                                file
                                            } }
                                            result.onSuccess { file ->
                                                appUpdateBusy = false
                                                val uri = FileProvider.getUriForFile(context, context.packageName + ".fileprovider", file)
                                                if (android.os.Build.VERSION.SDK_INT >= 26 && !context.packageManager.canRequestPackageInstalls()) {
                                                    appUpdateStatus = "تم تنزيل الملف. اسمح بتثبيت التطبيقات من هذا المصدر، ثم ارجع واضغط «تنزيل وتثبيت» مرة أخرى."
                                                    val settingsIntent = Intent(AndroidSettings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                                        Uri.parse("package:" + context.packageName)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                                                    context.startActivity(settingsIntent)
                                                } else {
                                                    appUpdateStatus = "تم التنزيل. افتح مُثبّت Android وأكّد التحديث."
                                                    val installIntent = Intent(Intent.ACTION_VIEW)
                                                        .setDataAndType(uri, "application/vnd.android.package-archive")
                                                        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
                                                    context.startActivity(installIntent)
                                                }
                                            }.onFailure {
                                                appUpdateStatus = "فشل التحديث: ${it.message ?: "خطأ غير معروف"}"
                                                appUpdateBusy = false
                                            }
                                        }
                                    },
                                    modifier = Modifier.weight(1f)
                                ) { Text(if (appUpdateBusy) "جارٍ التنزيل…" else "تنزيل وتثبيت") }
                            }
                            Text("يتطلب توقيعاً ثابتاً مطابقاً للنسخة المثبتة. سيطلب Android تأكيد التثبيت؛ لا يتم التحديث بصمت.",
                                style = MaterialTheme.typography.labelSmall, color = Color(0xFFA9BECE))
                        }
                    }
                    Surface(shape = RoundedCornerShape(22.dp), color = Color(0xFF0B1B2B),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                        modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                            Text("التنبيهات والمساعد", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                            OutlinedButton(onClick = { activeScreen = "notifications" }, modifier = Modifier.fillMaxWidth()) {
                                Icon(Icons.Filled.Notifications, contentDescription = null)
                                Spacer(Modifier.width(7.dp))
                                Text("مركز التنبيهات")
                            }
                            OutlinedButton(onClick = { activeScreen = "ai_chat" }, modifier = Modifier.fillMaxWidth()) {
                                Icon(Icons.Filled.AutoAwesome, contentDescription = null)
                                Spacer(Modifier.width(7.dp))
                                Text("محادثة الذكاء الاصطناعي")
                            }
                        }
                    }
                }
            }
        }
        }
    }

    if (showAccountSettings) {
        AlertDialog(
            onDismissRequest = { if (!accountSaveBusy) showAccountSettings = false },
            title = { Text("الحسابات والاتصال") },
            text = {
                Column(Modifier.heightIn(max = 520.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(11.dp)) {
                    UiSectionHeading("اتصال آمن", "إدارة ملف Exness والخادم من نافذة واحدة")
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        UiMetricCard("الملف", exnessAccountMode.uppercase(), "ملف الحساب المحدد", Color(0xFF6BBEFF), Modifier.weight(1f))
                        UiMetricCard("الخادم", if (serverConnected) "متصل" else "غير متصل", "اتصال التطبيق", if (serverConnected) Color(0xFF42DDAA) else Color(0xFFFF7187), Modifier.weight(1f))
                    }
                    Text("بيانات الاتصال وحساب Exness.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = exnessAccountMode == "demo", onClick = { exnessAccountMode = "demo"; exnessUniverseNextCursor = prefs.getInt("exness_universe_cursor_demo", 0); exnessUniverseAuditTrigger++ }, label = { Text("Demo") })
                        FilterChip(selected = exnessAccountMode == "real", onClick = { exnessAccountMode = "real"; exnessUniverseNextCursor = prefs.getInt("exness_universe_cursor_real", 0); exnessUniverseAuditTrigger++ }, label = { Text("حقيقي") })
                    }
                    Text("الخادم الافتراضي: bakar.prod.page", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                    OutlinedTextField(value = baseUrl, onValueChange = { baseUrl = it; prefs.edit().putString("backend_url", it.trim()).apply() }, label = { Text("رابط خادم Blitz") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = backendApiToken, onValueChange = { backendApiToken = it; SecureTokenStore.saveApiToken(context, it); TradeApiClient.setApiToken(it) }, label = { Text("TSL_API_TOKEN") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    Divider()
                    Text("بيانات Exness API", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
                    OutlinedTextField(value = exnessApiKeyInput, onValueChange = { exnessApiKeyInput = it }, label = { Text("API Key") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessPrivateKeyInput, onValueChange = { exnessPrivateKeyInput = it }, label = { Text("Private Key (الصق المفتاح كاملًا)") }, minLines = 3, maxLines = 6, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessAccountIdInput, onValueChange = { exnessAccountIdInput = it }, label = { Text("Account ID") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessGatewayInput, onValueChange = { exnessGatewayInput = it }, label = { Text("Exness Gateway") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Text(exnessUniverseAuditText, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    OutlinedTextField(value = appConfigToken, onValueChange = { appConfigToken = it; SecureTokenStore.saveAppConfigToken(context, it) }, label = { Text("APP_CONFIG_TOKEN (مختلف عن TSL_API_TOKEN)") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    Button(
                        enabled = !accountSaveBusy && appConfigToken.isNotBlank() && exnessApiKeyInput.isNotBlank() &&
                            exnessPrivateKeyInput.isNotBlank() && exnessAccountIdInput.isNotBlank() && exnessGatewayInput.isNotBlank(),
                        onClick = {
                            accountSaveBusy = true
                            accountSaveStatus = "جارٍ حفظ ملف Exness ${exnessAccountMode.uppercase()} على الخادم..."
                            scope.launch {
                                val result = withContext(Dispatchers.IO) {
                                    runCatching {
                                        TradeApiClient.configureExnessAccountProfile(
                                            baseUrl, appConfigToken, exnessAccountMode,
                                            exnessApiKeyInput, exnessPrivateKeyInput, exnessAccountIdInput, exnessGatewayInput
                                        )
                                    }
                                }
                                result.onSuccess {
                                    exnessApiKeyInput = ""
                                    exnessPrivateKeyInput = ""
                                    exnessUniverseNextCursor = 0
                                    prefs.edit().remove("exness_universe_cursor_${exnessAccountMode}").apply()
                                    exnessUniverseAuditTrigger++
                                    accountSaveStatus = "تم حفظ ملف ${if (exnessAccountMode == "demo") "Demo" else "Real"} مشفرًا على الخادم. اختبر الاتصال من الزر المنفصل دون إعادة إدخال المفاتيح."
                                }.onFailure { error ->
                                    accountSaveStatus = "تعذر حفظ ملف Exness: ${error.message ?: error.javaClass.simpleName}"
                                }
                                accountSaveBusy = false
                            }
                        },
                        modifier = Modifier.fillMaxWidth()
                    ) { Text("حفظ ملف Exness ${exnessAccountMode.uppercase()}") }
                    OutlinedButton(
                        enabled = !accountSaveBusy && backendApiToken.isNotBlank(),
                        onClick = {
                            accountSaveBusy = true
                            accountSaveStatus = "جارٍ إعادة اختبار اتصال Exness ${exnessAccountMode.uppercase()} دون إعادة إدخال المفاتيح..."
                            scope.launch {
                                val result = withContext(Dispatchers.IO) {
                                    runCatching {
                                        TradeApiClient.setApiToken(backendApiToken)
                                        TradeApiClient.testExnessAccountProfile(baseUrl, exnessAccountMode)
                                    }
                                }
                                accountSaveStatus = result.fold(
                                    onSuccess = { "اتصال Exness ${exnessAccountMode.uppercase()} ناجح. قراءة الحساب تمت دون إرسال أوامر." },
                                    onFailure = { "الملف المحفوظ لم يتغير. فشل اختبار الاتصال فقط: ${it.message ?: "تحقق من الخادم وGateway وبيانات Exness"}" }
                                )
                                accountSaveBusy = false
                            }
                        },
                        modifier = Modifier.fillMaxWidth()
                    ) { Text("اختبار اتصال Exness ${exnessAccountMode.uppercase()}") }
                    Text(accountSaveStatus, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            },
            confirmButton = {
                Button(enabled = !accountSaveBusy, onClick = {
                    val cleanUrl = baseUrl.trim()
                    if (!cleanUrl.startsWith("https://") &&
                        !cleanUrl.startsWith("http://127.0.0.1") &&
                        !cleanUrl.startsWith("http://localhost")) {
                        accountSaveStatus = "عنوان الخادم يجب أن يبدأ بـ HTTPS."
                    } else {
                        baseUrl = cleanUrl
                        prefs.edit()
                            .putString("backend_url", cleanUrl)
                            .putString("exness_account_mode", exnessAccountMode)
                            .apply()
                        SecureTokenStore.saveApiToken(context, backendApiToken)
                        SecureTokenStore.saveAppConfigToken(context, appConfigToken)
                        TradeApiClient.setApiToken(backendApiToken)
                        accountSaveStatus = "تم حفظ عنوان الخادم ورموز الوصول محليًا بشكل آمن. ملف Exness محفوظ مشفرًا على الخادم."
                    }
                }) { Text("حفظ إعدادات الاتصال") }
            },
            dismissButton = { TextButton(onClick = { showAccountSettings = false }, enabled = !accountSaveBusy) { Text("إغلاق") } }
        )
    }

    if (showLiveTradingSettings) {
        AlertDialog(
            onDismissRequest = { if (!liveBusy) showLiveTradingSettings = false },
            title = { Text("محرك التداول الآلي") },
            text = {
                Column(Modifier.heightIn(max = 560.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    UiSectionHeading("إعداد دورة التداول", "اختر الحساب وطريقة الموافقة وحدود البحث")
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        UiMetricCard("الحساب", liveAccountMode.uppercase(), "Exness", if (liveAccountMode == "demo") Color(0xFF6BBEFF) else Color(0xFFFFC36B), Modifier.weight(1f))
                        UiMetricCard("الموافقة", if (realAutoExecuteWithoutApproval) "تلقائي" else "يدوي", "قبل التنفيذ", if (realAutoExecuteWithoutApproval) Color(0xFFFFC36B) else Color(0xFF42DDAA), Modifier.weight(1f))
                    }
                    Text("محرك واحد لـ Demo وReal؛ يتطلب تأكيدًا عند التشغيل.", style = MaterialTheme.typography.bodySmall)
                    Surface(shape = MaterialTheme.shapes.large, color = Color(0xFF082A2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF12C995))) {
                        Column(Modifier.fillMaxWidth().padding(12.dp)) {
                            Text("حساب التنفيذ", fontWeight = FontWeight.Bold, color = Color(0xFF35E6A7))
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                FilterChip(selected = liveAccountMode == "demo", onClick = { liveAccountMode = "demo"; prefs.edit().putString("live_account_mode", "demo").apply() }, enabled = !liveArmed, label = { Text("Exness Demo") })
                                FilterChip(selected = liveAccountMode == "real", onClick = { liveAccountMode = "real"; prefs.edit().putString("live_account_mode", "real").apply() }, enabled = !liveArmed, label = { Text("Exness Real") })
                            }
                            Text(if (liveAccountMode == "demo") "حساب Exness Demo" else "حساب Exness Real • فحوص أمان إلزامية", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("طريقة تنفيذ الصفقات", fontWeight = FontWeight.SemiBold)
                            Text(if (realAutoExecuteWithoutApproval) "تنفيذ تلقائي للفرص المؤهلة." else "يتطلب موافقتك على كل صفقة.", style = MaterialTheme.typography.bodySmall)
                        }
                        Switch(checked = realAutoExecuteWithoutApproval, onCheckedChange = { enabled ->
                            val previous = realAutoExecuteWithoutApproval
                            realAutoExecuteWithoutApproval = enabled
                            prefs.edit().putBoolean("real_auto_execute_without_approval", enabled).apply()
                            if (liveArmed) {
                                scope.launch {
                                    val result = withContext(Dispatchers.IO) { runCatching {
                                        TradeApiClient.setApiToken(backendApiToken)
                                        TradeApiClient.autoLiveSetApprovalMode(baseUrl, liveConfirmToken,
                                            requireTradeApproval = !enabled)
                                    } }
                                    result.onFailure {
                                        realAutoExecuteWithoutApproval = previous
                                        prefs.edit().putBoolean("real_auto_execute_without_approval", previous).apply()
                                        liveStatusText = "تعذر تحديث طريقة تنفيذ الصفقات: ${it.message ?: "خطأ اتصال"}"
                                    }.onSuccess {
                                        liveStatusText = if (enabled) "تم تفعيل الدخول التلقائي للفرص الجديدة بعد اجتياز الحماية." else "تم تفعيل طلب الموافقة قبل كل صفقة جديدة."
                                    }
                                }
                            }
                        })
                    }
                    Text(if (liveAccountMode == "real") "Real محمي بفحوص الخادم والمخاطر." else "Demo يخضع لفحوص الخادم والمخاطر.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                    Surface(shape = MaterialTheme.shapes.large, color = Color(0xFF082A2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF12C995))) {
                        Row(Modifier.fillMaxWidth().padding(12.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                            Checkbox(checked = scanAllAssets, onCheckedChange = { scanAllAssets = it; prefs.edit().putBoolean("live_scan_all_assets", it).apply() })
                            Column(Modifier.weight(1f)) {
                                Text("فحص جميع أصول Exness تلقائيًا", fontWeight = FontWeight.Bold, color = Color(0xFF35E6A7))
                                Text("الفريمات: 1m • 5m • 15m • 30m • 1h • 4h", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                    }
                    if (!scanAllAssets) {
                        OutlinedTextField(value = liveInstrument, onValueChange = { liveInstrument = it.uppercase().filter { ch -> ch.isLetterOrDigit() || ch in "._-" }.take(11) }, label = { Text("رمز الأصل في Exness") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                        OutlinedTextField(value = liveTimeframe, onValueChange = { liveTimeframe = it }, label = { Text("الفريم: 1m / 5m / 15m / 30m / 1h / 4h") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    }
                    OutlinedTextField(value = liveMinScore, onValueChange = { liveMinScore = it.filter(Char::isDigit).take(3) }, label = { Text("الحد الأدنى لقوة الإشارة (50–100)") }, singleLine = true, modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                    OutlinedTextField(value = liveVolume, onValueChange = { liveVolume = it.filter { ch -> ch.isDigit() || ch == '.' }.take(8) }, label = { Text("قيمة الصفقة المستهدفة بعملة الحساب (لا تتجاوزها قيمة التنفيذ)") }, singleLine = true, modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal))
                    Text("حدود الحماية المطبقة على الخادم: صفقة مفتوحة واحدة، 3 أوامر يوميًا كحد أقصى، سقف حجم 0.01 لوت، وقف خسارة وهدف ربح إلزاميان، وإيقاف عند تجاوز خسارة اليوم المضبوطة بالخادم. إيقاف التشغيل يمنع الصفقات الجديدة ولا يغلق الصفقات المفتوحة.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(
                        "يستخدم التطبيق رمز إعداد الخادم المحفوظ. احفظ إعدادات الخادم أولًا إذا لم يكن الرمز محفوظًا.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    Text(liveStatusText, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                }
            },
            confirmButton = {
                Column(horizontalAlignment = androidx.compose.ui.Alignment.End) {
                    Button(enabled = !liveBusy && liveArmed, onClick = {
                        liveBusy = true
                        liveStatusText = "جارٍ إرسال أمر الإيقاف إلى الخادم…"
                        scope.launch {
                            val result = withContext(Dispatchers.IO) { runCatching { TradeApiClient.setApiToken(backendApiToken); TradeApiClient.autoLiveStop(baseUrl) } }
                            result.onSuccess { liveArmed = false; prefs.edit().putBoolean("live_auto_monitor_enabled", false).apply(); TradeOpportunityService.stop(context); liveStatusText = "تم إيقاف فتح صفقات جديدة على الخادم." }
                                .onFailure { liveStatusText = "فشل الإيقاف: ${it.message ?: "خطأ اتصال"}" }
                            liveBusy = false
                        }
                    }) { Text("إيقاف التداول") }
                    Button(enabled = !liveBusy && !liveArmed && liveConfirmToken.length >= 32 && (scanAllAssets || (liveInstrument.isNotBlank() && liveTimeframe in setOf("1m", "5m", "15m", "30m", "1h", "4h"))), onClick = {
                        if (liveAccountMode == "real") {
                            showLiveActivationConfirm = true
                        } else {

                        liveBusy = true
                        liveStatusText = "جارٍ فحص جاهزية الحساب قبل التفعيل…"
                        scope.launch {
                            TradeApiClient.setApiToken(backendApiToken)
                            val serverInitiallyReady = withContext(Dispatchers.IO) {
                                runCatching { TradeApiClient.checkServerHealth(baseUrl) }.isSuccess
                            }
                            if (!serverInitiallyReady) {
                                liveStatusText = "الخادم لا يستجيب؛ جارٍ فتح عنوان Blitz لإيقاظه ثم انتظار الجاهزية…"
                                runCatching { TradeApiClient.openBlitzWakePage(context, baseUrl) }
                            }
                            val result = withContext(Dispatchers.IO) { runCatching {
                                if (!serverInitiallyReady) TradeApiClient.waitForServerHealth(baseUrl, 120_000L)
                                else TradeApiClient.checkServerHealth(baseUrl)
                                val score = liveMinScore.toIntOrNull()?.coerceIn(50, 100) ?: error("أدخل حد إشارة بين 50 و100")
                                val vol = liveVolume.toBigDecimalOrNull() ?: error("أدخل قيمة صفقة صحيحة")
                                require(vol > java.math.BigDecimal.ZERO) { "قيمة الصفقة يجب أن تكون أكبر من صفر" }
                                if (!scanAllAssets) {
                                    val preflight = TradeApiClient.exnessLivePreflight(baseUrl, liveInstrument, liveAccountMode)
                                    if (!preflight.optBoolean("connection_read_verified", false)) error("لم ينجح فحص الحساب للقراءة فقط")
                                    val blockers = preflight.optJSONArray("readiness_blockers")
                                    if (blockers != null && blockers.length() > 0) error("الحساب غير جاهز: ${blockers.toString()}")
                                }
                                // In all-assets mode the backend validates the selected account's first available instrument.
                                if (!canPostTradeNotifications(context)) error("فعّل إذن إشعارات Android حتى تتمكن من قبول أو رفض فرص التداول؛ لم يتم تفعيل المحرك.")
                                if (liveAccountMode == "demo") {
                                    TradeApiClient.autoLiveResearchStart(
                                        baseUrl, appConfigToken, liveAccountMode, liveInstrument, liveTimeframe,
                                        scanAllAssets = scanAllAssets
                                    )
                                } else {
                                    TradeApiClient.autoLiveStart(
                                        baseUrl, liveConfirmToken, liveAccountMode, liveInstrument, liveTimeframe,
                                        score, liveVolume, scanAllAssets = scanAllAssets,
                                        requireTradeApproval = !realAutoExecuteWithoutApproval
                                    )
                                }
                            } }
                            result.onSuccess { status ->
                                liveArmed = status.optBoolean("armed", false)
                                liveStatusText = if (liveArmed && liveAccountMode == "demo") {
                                    "تم تشغيل دورة Demo البحثية للقراءة فقط. لا تُرسل أوامر تداول؛ تُجمع النتائج للتعلم."
                                } else if (liveArmed) {
                                    "تم تفعيل محرك ${liveAccountMode.uppercase()}. ${if (scanAllAssets) "فحص جميع الأصول مفعّل" else "الفحص اليدوي مفعّل"}."
                                } else "لم يؤكد الخادم تفعيل المحرك."
                                if (liveArmed) {
                                    SecureTokenStore.saveTradeConfirmation(context, liveConfirmToken)
                                    prefs.edit().putBoolean("live_auto_monitor_enabled", true).putBoolean("live_scan_all_assets", scanAllAssets).apply()
                                    TradeOpportunityService.start(context)
                                    postLiveTradingNotification(context, if (liveAccountMode == "demo") "بدأت دورة Demo البحثية" else "تم تفعيل محرك Real", if (liveAccountMode == "demo") "وضع قراءة فقط للتعلم؛ لا يتم إرسال أوامر تداول." else "تم تفعيل جلسة الحساب الحقيقي بعد اجتياز موافقات الخادم.")
                                }
                            }.onFailure { liveStatusText = "لم يتم التفعيل: ${it.message ?: "راجع إعدادات الخادم"}. لم نرسل أمر صفقة من شاشة الإعداد." }
                            liveBusy = false
                        }
                        }
                    }) { Text("تفعيل محرك ${if (liveAccountMode == "real") "Real" else "Demo"}") }
                }
            },
            dismissButton = { TextButton(onClick = { showLiveTradingSettings = false }, enabled = !liveBusy) { Text("إغلاق") } }
        )
    }

    if (showLiveActivationConfirm) {
        AlertDialog(
            onDismissRequest = { if (!liveBusy) showLiveActivationConfirm = false },
            title = { Text("تأكيد تفعيل حساب Exness ${liveAccountMode.uppercase()}") },
            text = {
                Column(
                    Modifier.heightIn(max = 440.dp).verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(11.dp)
                ) {
                    UiSectionHeading("مراجعة قبل التشغيل", "لن يتم إرسال صفقة بمجرد تأكيد هذه النافذة")
                    Surface(shape = RoundedCornerShape(16.dp), color = Color(0xFF102238),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFFFFC36B)),
                        modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text("حساب Exness ${liveAccountMode.uppercase()}", fontWeight = FontWeight.Bold, color = Color(0xFFFFD27A))
                            Text(if (liveAccountMode == "demo") "تشغيل بحث Demo للقراءة والتعلم فقط." else "تشغيل Real بعد اجتياز جميع بوابات الخادم والمخاطر.",
                                style = MaterialTheme.typography.bodySmall, color = Color(0xFFD8E5F0))
                        }
                    }
                    listOf(
                        "التحقق من اتصال الحساب وبيانات السوق",
                        "التأكد من جاهزية المحركات والاستراتيجيات",
                        "اجتياز بوابات المخاطر والموافقة",
                        "عدم فتح أي صفقة من نافذة التأكيد نفسها"
                    ).forEach { item ->
                        Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Icon(Icons.Filled.CheckCircle, contentDescription = null, tint = Color(0xFF42DDAA), modifier = Modifier.size(17.dp))
                            Text(item, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            },
            confirmButton = {
                Button(enabled = !liveBusy, onClick = {
                    showLiveActivationConfirm = false

                        liveBusy = true
                        liveStatusText = "جارٍ فحص جاهزية الحساب قبل التفعيل…"
                        scope.launch {
                            TradeApiClient.setApiToken(backendApiToken)
                            val serverInitiallyReady = withContext(Dispatchers.IO) {
                                runCatching { TradeApiClient.checkServerHealth(baseUrl) }.isSuccess
                            }
                            if (!serverInitiallyReady) {
                                liveStatusText = "الخادم لا يستجيب؛ جارٍ فتح عنوان Blitz لإيقاظه ثم انتظار الجاهزية…"
                                runCatching { TradeApiClient.openBlitzWakePage(context, baseUrl) }
                            }
                            val result = withContext(Dispatchers.IO) { runCatching {
                                if (!serverInitiallyReady) TradeApiClient.waitForServerHealth(baseUrl, 120_000L)
                                else TradeApiClient.checkServerHealth(baseUrl)
                                val score = liveMinScore.toIntOrNull()?.coerceIn(50, 100) ?: error("أدخل حد إشارة بين 50 و100")
                                val vol = liveVolume.toBigDecimalOrNull() ?: error("أدخل قيمة صفقة صحيحة")
                                require(vol > java.math.BigDecimal.ZERO) { "قيمة الصفقة يجب أن تكون أكبر من صفر" }
                                if (!scanAllAssets) {
                                    val preflight = TradeApiClient.exnessLivePreflight(baseUrl, liveInstrument, liveAccountMode)
                                    if (!preflight.optBoolean("connection_read_verified", false)) error("لم ينجح فحص الحساب للقراءة فقط")
                                    val blockers = preflight.optJSONArray("readiness_blockers")
                                    if (blockers != null && blockers.length() > 0) error("الحساب غير جاهز: ${blockers.toString()}")
                                }
                                // In all-assets mode the backend validates the selected account's first available instrument.
                                if (!canPostTradeNotifications(context)) error("فعّل إذن إشعارات Android حتى تتمكن من قبول أو رفض فرص التداول؛ لم يتم تفعيل المحرك.")
                                if (liveAccountMode == "demo") {
                                    TradeApiClient.autoLiveResearchStart(baseUrl, appConfigToken, liveAccountMode, liveInstrument, liveTimeframe, scanAllAssets)
                                } else {
                                    TradeApiClient.autoLiveStart(baseUrl, liveConfirmToken, liveAccountMode, liveInstrument, liveTimeframe, score, liveVolume, scanAllAssets = scanAllAssets, requireTradeApproval = !realAutoExecuteWithoutApproval)
                                }
                            } }
                            result.onSuccess { status ->
                                liveArmed = status.optBoolean("armed", false)
                                liveStatusText = if (liveArmed && liveAccountMode == "demo") "تم تشغيل دورة Demo البحثية للقراءة فقط. لا تُرسل أوامر تداول؛ تُجمع النتائج للتعلم." else if (liveArmed) "تم تفعيل محرك Real. ${if (scanAllAssets) "فحص جميع الأصول مفعّل" else "الفحص اليدوي مفعّل"}." else "لم يؤكد الخادم تفعيل المحرك."
                                if (liveArmed) {
                                    SecureTokenStore.saveTradeConfirmation(context, liveConfirmToken)
                                    prefs.edit().putBoolean("live_auto_monitor_enabled", true).putBoolean("live_scan_all_assets", scanAllAssets).apply()
                                    TradeOpportunityService.start(context)
                                    postLiveTradingNotification(context, if (liveAccountMode == "demo") "بدأت دورة Demo البحثية" else "تم تفعيل محرك Real", if (liveAccountMode == "demo") "وضع قراءة فقط للتعلم؛ لا يتم إرسال أوامر تداول." else "تم تفعيل جلسة الحساب الحقيقي بعد اجتياز موافقات الخادم.")
                                }
                            }.onFailure { liveStatusText = "لم يتم التفعيل: ${it.message ?: "راجع إعدادات الخادم"}. لم نرسل أمر صفقة من شاشة الإعداد." }
                            liveBusy = false
                        }

                }) { Text("أؤكد تفعيل ${liveAccountMode.uppercase()}") }
            },
            dismissButton = {
                TextButton(onClick = { showLiveActivationConfirm = false }, enabled = !liveBusy) {
                    Text("إلغاء")
                }
            }
        )
    }


}


@Composable
private fun WorkspaceScreenHero(activeScreen: String, accountMode: String) {
    val title = when (activeScreen) {
        "home" -> "لوحة التحكم"
        "trades" -> "الصفقات والسجل"
        "ai_chat" -> "محادثة العقل المحلي"
        "stats" -> "الأداء والمحركات"
        "notifications" -> "مركز التنبيهات"
        else -> "إعدادات النظام"
    }
    val subtitle = when (activeScreen) {
        "home" -> "نظرة مباشرة على حالة الحساب ودورة البحث"
        "trades" -> "متابعة الصفقات والنتائج وسجل Exness"
        "ai_chat" -> "مراجعة محلية مساعدة • دون صلاحية تنفيذ الصفقات"
        "stats" -> "قياس المحركات والاستراتيجيات ومزودي الذكاء الاصطناعي"
        "notifications" -> "أحداث النظام ومراجعات المخاطر والتنبيهات"
        else -> "إدارة الاتصال والحساب وضوابط التشغيل"
    }
    val icon = when (activeScreen) {
        "home" -> Icons.Filled.Home
        "trades" -> Icons.Filled.ShowChart
        "ai_chat" -> Icons.Filled.AutoAwesome
        "stats" -> Icons.Filled.QueryStats
        "notifications" -> Icons.Filled.Notifications
        else -> Icons.Filled.Settings
    }
    val accent = if (accountMode == "real") Color(0xFFFF8798) else Color(0xFF55E7B5)
    Surface(
        shape = RoundedCornerShape(23.dp),
        color = Color(0xFF0B1D2D),
        border = androidx.compose.foundation.BorderStroke(1.dp, accent.copy(alpha = .34f)),
        shadowElevation = 7.dp,
        modifier = Modifier.fillMaxWidth()
    ) {
        Row(
            Modifier.background(
                Brush.linearGradient(
                    listOf(Color(0xFF102B3E), Color(0xFF0B292B), Color(0xFF0A1928))
                )
            ).padding(horizontal = 17.dp, vertical = 17.dp),
            verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            Surface(
                shape = RoundedCornerShape(17.dp),
                color = accent.copy(alpha = .13f),
                border = androidx.compose.foundation.BorderStroke(1.dp, accent.copy(alpha = .45f))
            ) {
                Box(Modifier.size(54.dp), contentAlignment = androidx.compose.ui.Alignment.Center) {
                    Icon(icon, contentDescription = null, tint = accent, modifier = Modifier.size(27.dp))
                }
            }
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(title, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.ExtraBold,
                    color = Color(0xFFF3F8FC))
                Text(subtitle, style = MaterialTheme.typography.bodySmall,
                    color = Color(0xFFB1C4D5), lineHeight = 17.sp)
            }
            Surface(
                shape = RoundedCornerShape(50),
                color = accent.copy(alpha = .12f),
                border = androidx.compose.foundation.BorderStroke(1.dp, accent.copy(alpha = .42f))
            ) {
                Text(if (accountMode == "real") "REAL" else "DEMO",
                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 7.dp),
                    color = accent, style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.ExtraBold)
            }
        }
    }
}


private fun tradeAppPendingIntent(context: Context): PendingIntent {
    val intent = Intent(context, MainActivity::class.java).apply {
        flags = Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
    }
    return PendingIntent.getActivity(
        context, 7401, intent,
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
    )
}

private fun ensureTradeNotificationsChannel(context: Context) {
    val manager = context.getSystemService(NotificationManager::class.java)
    if (Build.VERSION.SDK_INT >= 26) {
        val channel = NotificationChannel("tsl_events", "حالة النظام والصفقات", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "إشعارات الاتصال وفتح وإغلاق الصفقات فقط"
            enableVibration(true)
        }
        manager.createNotificationChannel(channel)
    }
}

private fun canPostTradeNotifications(context: Context): Boolean =
    Build.VERSION.SDK_INT < 33 || context.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) == android.content.pm.PackageManager.PERMISSION_GRANTED

fun postServerWakeRequiredNotification(context: Context, baseUrl: String) {
    val statePrefs = context.getSharedPreferences("trade_signal_settings", Context.MODE_PRIVATE)
    if (statePrefs.getBoolean("blitz_wake_notification_shown", false)) return
    if (!canPostTradeNotifications(context)) return
    statePrefs.edit().putBoolean("blitz_wake_notification_shown", true).apply()
    ensureTradeNotificationsChannel(context)
    val wakeUri = android.net.Uri.parse(baseUrl.trim().trimEnd('/') + "/health")
    val wakeIntent = Intent(Intent.ACTION_VIEW, wakeUri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    val pending = PendingIntent.getActivity(context, 7303, wakeIntent,
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    val notification = NotificationCompat.Builder(context, "tsl_events")
        .setSmallIcon(android.R.drawable.stat_notify_sync)
        .setContentTitle("خادم Blitz يحتاج إلى إيقاظ")
        .setContentText("اضغط لفتح صفحة الخادم في المتصفح. سيستأنف التطبيق الفحص تلقائيًا بعد عودته.")
        .setStyle(NotificationCompat.BigTextStyle().bigText("خطة Blitz الحالية لا تسمح بإيقاظ الخادم بطلب برمجي. افتح صفحة الصحة في المتصفح، وسيواصل التطبيق التحقق من الجاهزية."))
        .setContentIntent(pending).setAutoCancel(true).setPriority(NotificationCompat.PRIORITY_HIGH).build()
    context.getSystemService(NotificationManager::class.java).notify(7303, notification)
}

fun postConnectionNotification(context: Context, connected: Boolean) {
    if (!canPostTradeNotifications(context)) return
    ensureTradeNotificationsChannel(context)
    val manager = context.getSystemService(NotificationManager::class.java)
    val title = if (connected) "تم الاتصال بالخادم" else "انقطع الاتصال بالخادم"
    val body = if (connected) "عاد الاتصال بمحرك Trade Signal Lab." else "فقد التطبيق الاتصال بمحرك Trade Signal Lab. تم تعليق الاعتماد على بيانات السوق حتى عودة الاتصال."
    val notification = NotificationCompat.Builder(context, "tsl_events")
        .setSmallIcon(android.R.drawable.stat_notify_sync)
        .setContentTitle(title).setContentText(body).setContentIntent(tradeAppPendingIntent(context)).setAutoCancel(true)
        .setPriority(NotificationCompat.PRIORITY_HIGH).build()
    manager.notify(7302, notification)
}

fun postLiveTradingNotification(context: Context, title: String, body: String) {
    if (!canPostTradeNotifications(context)) return
    ensureTradeNotificationsChannel(context)
    val notification = NotificationCompat.Builder(context, "tsl_events")
        .setSmallIcon(android.R.drawable.stat_notify_sync_noanim)
        .setContentTitle(title).setContentText(body)
        .setStyle(NotificationCompat.BigTextStyle().bigText(body))
        .setContentIntent(tradeAppPendingIntent(context)).setAutoCancel(true)
        .setPriority(NotificationCompat.PRIORITY_HIGH).build()
    context.getSystemService(NotificationManager::class.java).notify(7501, notification)
}

fun postAISupervisorEventNotification(context: Context, eventId: String, title: String, body: String) {
    if (!canPostTradeNotifications(context)) return
    ensureTradeNotificationsChannel(context)
    val notification = NotificationCompat.Builder(context, "tsl_events")
        .setSmallIcon(android.R.drawable.stat_notify_sync)
        .setContentTitle(title.take(90)).setContentText(body.take(180))
        .setStyle(NotificationCompat.BigTextStyle().bigText(body.take(900)))
        .setContentIntent(tradeAppPendingIntent(context)).setAutoCancel(true)
        .setPriority(NotificationCompat.PRIORITY_HIGH).build()
    context.getSystemService(NotificationManager::class.java)
        .notify(7600 + (eventId.hashCode() and 0x0fffffff), notification)
}

private fun saveExportToDownloads(context: Context, bytes: ByteArray, filename: String, mimeType: String): String {
    require(bytes.isNotEmpty()) { "الملف المُصدّر فارغ." }
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, filename)
            put(MediaStore.MediaColumns.MIME_TYPE, mimeType)
            put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/TradeSignalLab")
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = context.contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
            ?: error("تعذر إنشاء الملف في مجلد التنزيلات.")
        try {
            context.contentResolver.openOutputStream(uri)?.use { it.write(bytes) }
                ?: error("تعذر كتابة الملف.")
            val ready = ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }
            context.contentResolver.update(uri, ready, null, null)
            return "Downloads/TradeSignalLab/$filename"
        } catch (error: Exception) {
            context.contentResolver.delete(uri, null, null)
            throw error
        }
    }
    val directory = File(context.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), "TradeSignalLab")
    if (!directory.exists() && !directory.mkdirs()) error("تعذر إنشاء مجلد التصدير.")
    val file = File(directory, filename)
    file.writeBytes(bytes)
    return file.absolutePath
}

private fun JSONArray.joinStrings(): String = (0 until length()).joinToString("، ") { optString(it) }

@Composable
private fun UiPerformanceBar(label: String, value: Float, valueLabel: String, accent: Color) {
    val progress = (value.coerceIn(0f, 100f) / 100f)
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(5.dp)) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(label, style = MaterialTheme.typography.labelMedium, color = Color(0xFFB9CADA))
            Text(valueLabel, style = MaterialTheme.typography.labelMedium, color = accent, fontWeight = FontWeight.Bold)
        }
        LinearProgressIndicator(
            progress = progress,
            modifier = Modifier.fillMaxWidth().height(8.dp).clip(RoundedCornerShape(50)),
            color = accent,
            trackColor = Color(0xFF20364A)
        )
    }
}

@Composable
private fun UiSectionHeading(title: String, subtitle: String) {
    Column(Modifier.fillMaxWidth().padding(top = 2.dp, bottom = 2.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
        Text(title, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.ExtraBold, color = Color(0xFFF1F7FC))
        Text(subtitle, style = MaterialTheme.typography.bodySmall, color = Color(0xFF9DB4C9))
    }
}

@Composable
private fun UiMetricCard(label: String, value: String, detail: String, accent: Color, modifier: Modifier = Modifier) {
    Surface(modifier = modifier, shape = RoundedCornerShape(18.dp), color = Color(0xFF0D2032),
        border = androidx.compose.foundation.BorderStroke(1.dp, accent.copy(alpha = .34f)), tonalElevation = 2.dp) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 11.dp, vertical = 13.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
            Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Box(Modifier.size(7.dp).clip(RoundedCornerShape(50)).background(accent))
                Text(label, style = MaterialTheme.typography.labelSmall, color = Color(0xFFAAC0D2), maxLines = 1)
            }
            Text(value, style = MaterialTheme.typography.titleLarge, color = accent, fontWeight = FontWeight.ExtraBold, maxLines = 1)
            Text(detail, style = MaterialTheme.typography.labelSmall, color = Color(0xFF91A9BD), maxLines = 2)
        }
    }
}
