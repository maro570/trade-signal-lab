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
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.ProcessLifecycleOwner
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.ui.input.pointer.pointerInput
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
import androidx.compose.material.icons.filled.Refresh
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
    private var notificationNavigationHandler: ((String, String) -> Unit)? = null
    private var returnedFromBackground = false

    fun setNotificationNavigationHandler(handler: ((String, String) -> Unit)?) {
        notificationNavigationHandler = handler
        if (handler != null) dispatchNavigationIntent(intent)
    }

    private fun dispatchNavigationIntent(source: Intent?) {
        val screen = source?.getStringExtra("open_screen") ?: return
        val handler = notificationNavigationHandler ?: return
        val eventId = source.getStringExtra("event_id").orEmpty()
        handler(screen, eventId)
        source.removeExtra("open_screen")
        source.removeExtra("event_id")
        source.removeExtra("candidate_id")
    }

    override fun onPause() {
        returnedFromBackground = true
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        if (returnedFromBackground) {
            returnedFromBackground = false
            dispatchNavigationIntent(intent)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        dispatchNavigationIntent(intent)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Persistently schedule best-effort health probes even when the dashboard is not open.
        BackendKeepAliveWorker.ensureScheduled(this)
        TradeDashboardWidget.updateAll(this)
        eventsNotificationPermissionLauncher = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }
        // A process restart clears the persisted monitor flag. Configuration recreation in the
        // same process preserves it; a dead process must never silently resume monitoring/execution.
        val safetyPrefs = getSharedPreferences("trade_signal_settings", MODE_PRIVATE)
        val monitorEnabled = ProcessRestartSafety.liveMonitorEnabledAfterProcessStart(
            safetyPrefs.getBoolean("live_auto_monitor_enabled", false)
        )
        safetyPrefs.edit().putBoolean("live_auto_monitor_enabled", monitorEnabled).apply()
        if (!monitorEnabled) TradeOpportunityService.stop(this)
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
                ),
                shapes = Shapes(
                    small = RoundedCornerShape(12.dp),
                    medium = RoundedCornerShape(18.dp),
                    large = RoundedCornerShape(24.dp)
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

@Suppress("DEPRECATION")
private fun verifyUpdatePackageIdentity(context: Context, apk: File) {
    val packageManager = context.packageManager
    val flags = if (Build.VERSION.SDK_INT >= 28) {
        android.content.pm.PackageManager.GET_SIGNING_CERTIFICATES
    } else {
        android.content.pm.PackageManager.GET_SIGNATURES
    }
    val candidate = packageManager.getPackageArchiveInfo(apk.absolutePath, flags)
        ?: error("تعذر قراءة هوية حزمة التحديث.")
    require(candidate.packageName == context.packageName) {
        "معرّف التطبيق في ملف التحديث لا يطابق التطبيق المثبت."
    }
    val installed = packageManager.getPackageInfo(context.packageName, flags)
    if (Build.VERSION.SDK_INT >= 28) {
        val candidateSigning = candidate.signingInfo
            ?: error("ملف التحديث لا يحتوي على بيانات توقيع قابلة للتحقق.")
        val installedSigning = installed.signingInfo
            ?: error("تعذر قراءة شهادة توقيع التطبيق المثبت.")
        val candidateSigners = candidateSigning.apkContentsSigners.orEmpty()
        val installedSigners = installedSigning.apkContentsSigners.orEmpty()
        require(candidateSigners.isNotEmpty() && installedSigners.isNotEmpty()) {
            "شهادة توقيع التطبيق غير متاحة؛ تم إلغاء التثبيت الآمن."
        }
        val matches = if (candidateSigning.hasMultipleSigners() || installedSigning.hasMultipleSigners()) {
            candidateSigners.map { it.toByteArray().toList() }.toSet() ==
                installedSigners.map { it.toByteArray().toList() }.toSet()
        } else {
            val installedHistory = installedSigning.signingCertificateHistory.orEmpty()
            candidateSigners.all { candidateSigner ->
                installedHistory.any { installedSigner ->
                    candidateSigner.toByteArray().contentEquals(installedSigner.toByteArray())
                }
            }
        }
        require(matches) {
            "شهادة توقيع التحديث لا تطابق النسخة المثبتة؛ تم إلغاء التثبيت لحماية بياناتك."
        }
    } else {
        val candidateSigners = candidate.signatures.orEmpty()
        val installedSigners = installed.signatures.orEmpty()
        require(candidateSigners.isNotEmpty() && installedSigners.isNotEmpty() &&
            candidateSigners.map { it.toByteArray().toList() }.toSet() ==
            installedSigners.map { it.toByteArray().toList() }.toSet()) {
            "شهادة توقيع التحديث لا تطابق النسخة المثبتة؛ تم إلغاء التثبيت لحماية بياناتك."
        }
    }
}

@Composable
private fun TradeDashboard() {
    val context = LocalContext.current
    val activity = context as? MainActivity
    val scope = rememberCoroutineScope()
    val prefs = remember { context.getSharedPreferences("trade_signal_settings", Context.MODE_PRIVATE) }
    val savedBackendUrl = prefs.getString("backend_url", null)?.trim().orEmpty()
    val defaultBackendUrl = BuildConfig.TSL_PUBLIC_EDGE_URL.trim()
    val savedBackendHost = runCatching { java.net.URI(savedBackendUrl).host?.lowercase().orEmpty() }.getOrDefault("")
    val initialBackendUrl = if (savedBackendUrl.isBlank() || savedBackendHost == "bakar.prod.page" || savedBackendHost.endsWith(".bakar.prod.page")) defaultBackendUrl else savedBackendUrl
    if (savedBackendUrl != initialBackendUrl && initialBackendUrl.isNotBlank()) prefs.edit().putString("backend_url", initialBackendUrl).apply()
    var baseUrl by remember { mutableStateOf(initialBackendUrl) }
    var backendApiToken by remember { mutableStateOf(SecureTokenStore.readApiToken(context)) }
    var backendStatus by remember { mutableStateOf("لم يتم الاتصال بالمحرك بعد") }
    var serverStatusTitle by remember { mutableStateOf("لم يتم فحص الخادم") }
    var serverStatusDetail by remember { mutableStateOf("سيبدأ فحص الاتصال تلقائيًا.") }
    var serverLatencyMs by remember { mutableStateOf<Long?>(null) }
    var serverLastCheck by remember { mutableStateOf("") }
    var serverConnected by remember { mutableStateOf(false) }
    var appForeground by remember { mutableStateOf(ProcessLifecycleOwner.get().lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) }
    val connectionAccent by animateColorAsState(
        targetValue = if (serverConnected) Color(0xFF42E6AE) else Color(0xFFFF7187),
        label = "connection-accent"
    )
    var serverProbeTrigger by remember { mutableIntStateOf(0) }
    var manualRefreshTrigger by remember { mutableIntStateOf(0) }
    var aiReviewText by remember { mutableStateOf("يختار الخادم مزود AI واحدًا للمراجعة، مع تدوير الاستخدام والانتقال إلى بديل عند نفاد الحصة أو فشل الاتصال.") }
    var adminToken by remember { mutableStateOf(SecureTokenStore.readAdminToken(context)) }
    var appUpdateStatus by remember { mutableStateOf("تحقق من وجود إصدار أحدث للتطبيق.") }
    var appUpdateInfo by remember { mutableStateOf<JSONObject?>(null) }
    var appUpdateBusy by remember { mutableStateOf(false) }
    var mlResearchText by remember { mutableStateOf("نموذج ML المحلي اختياري ويتطلب 320 شمعة وتثبيت requirements-ml.txt على الخادم.") }
    var chronosForecastText by remember { mutableStateOf("Chronos-2 اختياري ويتطلب تثبيت requirements-ml-chronos2.txt وتنزيل أوزان النموذج عند أول طلب.") }
    var ttmForecastText by remember { mutableStateOf("TinyTimeMixer اختياري ويتطلب تثبيت requirements-ml-ttm.txt وتنزيل checkpoint عند أول طلب، ويحتاج 512 شمعة.") }
    var unifiedComparisonText by remember { mutableStateOf("المقارنة الموحدة تفصل نماذج تصنيف الاتجاه عن نماذج توقع السعر، ولا تخلط مقاييسهما.") }
    var forecastEvaluationText by remember { mutableStateOf("تقييم rolling-origin يقارن التوقع بالسعر الذي تحقق لاحقًا باستخدام MAE وsMAPE ودقة الاتجاه.") }
    var exnessApiStatusText by remember { mutableStateOf("لم يتم فحص Exness Trading API بعد.") }
    var serverHealthPayload by remember { mutableStateOf<JSONObject?>(null) }
    var exnessLiveStatusPayload by remember { mutableStateOf<JSONObject?>(null) }
    var autoLiveStatusPayload by remember { mutableStateOf<JSONObject?>(null) }
    var monitorStatusMessage by remember { mutableStateOf("في انتظار أول تحديث من الخادم.") }
    var monitorUpdatedAt by remember { mutableLongStateOf(0L) }
    var monitorRefreshTrigger by remember { mutableIntStateOf(0) }
    var exnessUniverseAuditText by remember { mutableStateOf("احفظ بيانات حساب Exness أولاً، ثم افحص الأدوات المتاحة عبر API.") }
    var exnessUniverseNextCursor by remember { mutableIntStateOf(prefs.getInt("exness_universe_cursor_demo", 0)) }
    var exnessUniverseAuditTrigger by remember { mutableIntStateOf(0) }
    var exnessAccountMode by remember { mutableStateOf(prefs.getString("exness_account_mode", "demo") ?: "demo") }
    var exnessApiKeyInput by remember { mutableStateOf("") }
    var exnessPrivateKeyInput by remember { mutableStateOf("") }
    var exnessAccountIdInput by remember { mutableStateOf("") }
    var exnessGatewayInput by remember { mutableStateOf(prefs.getString("exness_gateway_$exnessAccountMode", "") ?: "") }
    var exnessCredentialSaveText by remember { mutableStateOf("أدخل بيانات API من Exness لحفظها على الخادم.") }
    var autoLiveStatusText by remember { mutableStateOf("التداول التلقائي الحي متوقف.") }
    var autoLiveRealAck by remember { mutableStateOf(false) }
    var autoLiveAiProvider by remember { mutableStateOf(prefs.getString("auto_live_ai_provider", "") ?: "") }
    var recordForecastObservation by remember { mutableStateOf(false) }
    var connectionNotificationState by remember { mutableStateOf<Boolean?>(null) }
    var exnessDataConnected by remember { mutableStateOf(false) }
    var exnessStreamStatusText by remember { mutableStateOf("بث Exness غير متصل.") }
    var latestExnessTick by remember { mutableStateOf("") }
    var latestExnessEvent by remember { mutableStateOf("") }
    var latestExnessAccountState by remember { mutableStateOf<Pair<String, JSONObject>?>(null) }
    var exnessStreamReconnectTrigger by remember { mutableIntStateOf(0) }
    var startStopMessage by remember { mutableStateOf("جاهز. اضغط تشغيل لتهيئة محرك التداول.") }
    var showAccountSettings by remember { mutableStateOf(false) }
    var showLiveTradingSettings by remember { mutableStateOf(false) }
    var showLiveActivationConfirm by remember { mutableStateOf(false) }
    var showAutoExecutionConfirm by remember { mutableStateOf(false) }
    var liveAccountMode by remember { mutableStateOf(prefs.getString("live_account_mode", "demo") ?: "demo") }
    var liveConfirmToken by remember { mutableStateOf(SecureTokenStore.readTradeConfirmation(context)) }
    var activeScreen by remember {
        mutableStateOf(activity?.intent?.getStringExtra("open_screen")
            ?.takeIf { it in setOf("home", "trades", "stats", "analysis", "ai", "notifications", "settings") } ?: "home")
    }
    var selectedNotificationEventId by remember { mutableStateOf(activity?.intent?.getStringExtra("event_id").orEmpty()) }
    DisposableEffect(activity) {
        activity?.setNotificationNavigationHandler { screen, eventId ->
            activeScreen = if (screen in setOf("home", "trades", "stats", "analysis", "ai", "notifications", "settings")) screen else "home"
            if (eventId.isNotBlank()) selectedNotificationEventId = eventId
        }
        onDispose { activity?.setNotificationNavigationHandler(null) }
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
    var statsConfigScope by remember { mutableStateOf("") }

    // Keep the read-only Exness live feeds tied to the visible dashboard lifecycle.
    DisposableEffect(serverConnected, baseUrl, backendApiToken, liveInstrument, liveAccountMode, activeScreen, exnessStreamReconnectTrigger) {
        if (!serverConnected || backendApiToken.isBlank() || activeScreen != "home") {
            exnessStreamStatusText = "بث Exness متوقف حتى اتصال الخادم وفتح الشاشة الرئيسية."
            onDispose { }
        } else {
            TradeApiClient.setApiToken(backendApiToken)
            val tickSocket = TradeApiClient.openExnessTicksStream(
                baseUrl, liveInstrument, liveAccountMode,
                object : okhttp3.WebSocketListener() {
                    override fun onOpen(webSocket: okhttp3.WebSocket, response: okhttp3.Response) {
                        exnessStreamStatusText = "بث الأسعار متصل عبر Cloudflare وExness (${liveAccountMode.uppercase()})."
                    }
                    override fun onMessage(webSocket: okhttp3.WebSocket, text: String) {
                        latestExnessTick = text.take(1200)
                    }
                    override fun onFailure(webSocket: okhttp3.WebSocket, t: Throwable, response: okhttp3.Response?) {
                        exnessStreamStatusText = "تعذر بث الأسعار: ${t.javaClass.simpleName}؛ إعادة المحاولة بعد 5 ثوانٍ."
                        scope.launch { delay(5_000); exnessStreamReconnectTrigger++ }
                    }
                    override fun onClosed(webSocket: okhttp3.WebSocket, code: Int, reason: String) {
                        if (reason != "Dashboard closed") {
                            exnessStreamStatusText = "انقطع بث الأسعار؛ إعادة الاتصال تلقائيًا."
                            scope.launch { delay(5_000); exnessStreamReconnectTrigger++ }
                        }
                    }
                }
            )
            val eventsSocket = TradeApiClient.openExnessEventsStream(
                baseUrl, liveAccountMode,
                object : okhttp3.WebSocketListener() {
                    override fun onOpen(webSocket: okhttp3.WebSocket, response: okhttp3.Response) {
                        exnessStreamStatusText = "بث Exness للأسعار والأحداث متصل (${liveAccountMode.uppercase()})."
                    }
                    override fun onMessage(webSocket: okhttp3.WebSocket, text: String) {
                        val accountState = runCatching {
                            val event = JSONObject(text)
                            val payload = event.optJSONObject("payload") ?: event
                            payload.optJSONObject("account_state")
                        }.getOrNull()
                        scope.launch(Dispatchers.Main) {
                            latestExnessEvent = text.take(1200)
                            if (accountState != null) {
                                latestExnessAccountState = liveAccountMode to accountState
                            }
                        }
                    }
                    override fun onFailure(webSocket: okhttp3.WebSocket, t: Throwable, response: okhttp3.Response?) {
                        exnessStreamStatusText = "تعذر بث أحداث Exness: ${t.javaClass.simpleName}؛ إعادة المحاولة بعد 5 ثوانٍ."
                        scope.launch { delay(5_000); exnessStreamReconnectTrigger++ }
                    }
                    override fun onClosed(webSocket: okhttp3.WebSocket, code: Int, reason: String) {
                        if (reason != "Dashboard closed") {
                            exnessStreamStatusText = "انقطع بث أحداث Exness؛ إعادة الاتصال تلقائيًا."
                            scope.launch { delay(5_000); exnessStreamReconnectTrigger++ }
                        }
                    }
                }
            )
            onDispose {
                tickSocket.close(1000, "Dashboard closed")
                eventsSocket.close(1000, "Dashboard closed")
            }
        }
    }
    var scanAllAssets by remember { mutableStateOf(true) }
    var liveMinScore by remember { mutableStateOf("90") }
    var liveVolume by remember { mutableStateOf("100.00") }
    var liveAccountCurrency by remember { mutableStateOf(prefs.getString("live_account_currency", "—") ?: "—") }
    var realAutoExecuteWithoutApproval by remember { mutableStateOf(prefs.getBoolean("real_auto_execute_without_approval", TradeSafetyDefaults.REAL_AUTO_EXECUTE_WITHOUT_APPROVAL_DEFAULT)) }
    var liveStatusText by remember { mutableStateOf("لم يتم فحص حالة التداول الحقيقي بعد.") }
    var liveJournalItems by remember { mutableStateOf(listOf<JSONObject>()) }
    var liveJournalMessage by remember { mutableStateOf("يتم تحديث سجل طلبات التنفيذ تلقائياً.") }
    var pendingTradeCandidate by remember { mutableStateOf<JSONObject?>(null) }
    var approvalCandidate by remember { mutableStateOf<JSONObject?>(null) }
    var showCandidateApprovalConfirm by remember { mutableStateOf(false) }
    var pendingTradeMessage by remember { mutableStateOf("لا توجد فرصة تنتظر الموافقة حالياً.") }
    var tradeDecisionBusy by remember { mutableStateOf(false) }
    var brokerDealItems by remember { mutableStateOf(listOf<JSONObject>()) }
    var brokerDealsMessage by remember { mutableStateOf("سجل Exness التاريخي لم يتم تحميله بعد.") }
    var historyAccountMode by remember { mutableStateOf(prefs.getString("history_account_mode", "demo") ?: "demo") }
    var liveBusy by remember { mutableStateOf(false) }
    var liveArmed by remember { mutableStateOf(false) }
    var liveResearchOnly by remember { mutableStateOf(false) }
    var liveExecutionBlocker by remember { mutableStateOf("") }
    var accountSaveBusy by remember { mutableStateOf(false) }
    var accountSaveStatus by remember { mutableStateOf("بيانات الحساب تُحفظ على الخادم المشفر.") }
    var realAccountSummary by remember { mutableStateOf("لم يتم تحميل رصيد الحساب الحقيقي بعد.") }
    var demoAccountSummary by remember { mutableStateOf("لم يتم تحميل رصيد الحساب التجريبي بعد.") }
    var realAccountSnapshot by remember { mutableStateOf<JSONObject?>(null) }
    var demoAccountSnapshot by remember { mutableStateOf<JSONObject?>(null) }
    var realAccountSnapshotUpdatedAt by remember { mutableStateOf("") }
    var demoAccountSnapshotUpdatedAt by remember { mutableStateOf("") }

    fun setAutomaticApproval(enabled: Boolean) {
        val previous = realAutoExecuteWithoutApproval
        realAutoExecuteWithoutApproval = enabled
        prefs.edit().putBoolean("real_auto_execute_without_approval", enabled).apply()
        if (liveArmed) {
            scope.launch {
                val result = withContext(Dispatchers.IO) { runCatching {
                    TradeApiClient.setApiToken(backendApiToken)
                    TradeApiClient.autoLiveSetApprovalMode(baseUrl, liveConfirmToken, requireTradeApproval = !enabled)
                } }
                result.onFailure {
                    realAutoExecuteWithoutApproval = previous
                    prefs.edit().putBoolean("real_auto_execute_without_approval", previous).apply()
                    liveStatusText = "تعذر تحديث طريقة تنفيذ الصفقات: ${it.message ?: "خطأ اتصال"}"
                }.onSuccess {
                    liveStatusText = if (enabled) "تم تفعيل التنفيذ التلقائي لحساب ${liveAccountMode.uppercase()} بعد التأكيد." else "تم تفعيل طلب الموافقة قبل كل صفقة جديدة."
                }
            }
        }
    }

    LaunchedEffect(latestExnessAccountState) {
        val update = latestExnessAccountState ?: return@LaunchedEffect
        val (accountMode, accountState) = update
        val balance = accountState.optString("balance")
        val equity = accountState.optString("equity")
        val margin = accountState.optString("used_margin")
        val freeMargin = accountState.optString("free_margin", "—")
        if (balance.isNotBlank() && equity.isNotBlank()) {
            val summary = "Exness ${accountMode.uppercase()} • الرصيد $balance $liveAccountCurrency • حقوق الملكية $equity • الهامش المستخدم $margin • الهامش الحر $freeMargin"
            if (accountMode == "demo") demoAccountSummary = summary
            else if (accountMode == "real") realAccountSummary = summary
        }
    }
    var supervisorStatusText by remember { mutableStateOf("مراقبة الذكاء الاصطناعي لم تبدأ بعد.") }
    var supervisorJournalText by remember { mutableStateOf("سجل التعلم لم يتم تحميله بعد.") }
    var supervisorReviewText by remember { mutableStateOf("ستظهر هنا مراجعة مزودي AI المجهزين لحالة الخادم والمحركات والتجارب.") }
    var supervisorReviewBusy by remember { mutableStateOf(false) }
    var supervisorReviewStage by remember { mutableStateOf("لم يبدأ التحليل بعد.") }
    var statsForecast by remember { mutableStateOf<JSONObject?>(null) }
    var statsRuntime by remember { mutableStateOf<JSONObject?>(null) }
    var statsProviders by remember { mutableStateOf<JSONObject?>(null) }
    var localAiRuntimeStatus by remember { mutableStateOf<JSONObject?>(null) }
    var localAiStatusLoading by remember { mutableStateOf(false) }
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
    var researchEvidence by remember { mutableStateOf<JSONObject?>(null) }
    var learningProposalItems by remember { mutableStateOf(JSONArray()) }
    var learningProposalBusy by remember { mutableStateOf(false) }
    var learningProposalStatus by remember { mutableStateOf("لم يتم تحميل مقترحات التعلم بعد.") }
    var centralControllerStatus by remember { mutableStateOf<JSONObject?>(null) }
    var aiChatProvider by remember { mutableStateOf("local") }
    var aiChatMessages by remember { mutableStateOf(listOf<Pair<String, String>>()) }
    var aiChatInput by remember { mutableStateOf("") }
    var aiChatBusy by remember { mutableStateOf(false) }
    var aiChatStatus by remember { mutableStateOf("العقل المحلي على الخادم هو الاختيار الافتراضي. المحادثة استشارية فقط.") }
    var demoHistorySnapshot by remember { mutableStateOf<JSONObject?>(null) }
    var demoHistoryStatusText by remember { mutableStateOf("سجل Demo لم يُفحص بعد.") }
    var demoHistoryBusy by remember { mutableStateOf(false) }
    var realHistorySnapshot by remember { mutableStateOf<JSONObject?>(null) }
    var realHistoryStatusText by remember { mutableStateOf("سجل Real لم يُفحص بعد.") }
    var realHistoryBusy by remember { mutableStateOf(false) }
    var historyStatusGeneration by remember { mutableIntStateOf(0) }

    DisposableEffect(Unit) {
        val lifecycle = ProcessLifecycleOwner.get().lifecycle
        val observer = LifecycleEventObserver { _, _ ->
            appForeground = lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)
        }
        lifecycle.addObserver(observer)
        appForeground = lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)
        onDispose { lifecycle.removeObserver(observer) }
    }

    LaunchedEffect(activeScreen, serverConnected, baseUrl, adminToken) {
        val requestGeneration = historyStatusGeneration + 1
        historyStatusGeneration = requestGeneration
        if (activeScreen == "stats" && serverConnected && adminToken.isNotBlank()) {
            val demoStatus = withContext(Dispatchers.IO) {
                runCatching { TradeApiClient.demoHistoryStatus(baseUrl, adminToken) }
            }
            if (requestGeneration != historyStatusGeneration) return@LaunchedEffect
            demoStatus.onSuccess { snapshot ->
                demoHistorySnapshot = snapshot
                val status = historyStatusCode(
                    snapshot.optString("history_state"),
                    snapshot.optString("status"),
                    snapshot.optJSONObject("sync_state")?.optString("status").orEmpty(),
                    "demo",
                )
                demoHistoryStatusText = localizedHistoryStatus(
                    "demo", status,
                    pages = snapshot.optInt("pages_total", snapshot.optInt("pages_read", 0)),
                    items = snapshot.optInt("items_total", snapshot.optInt("items_scanned", 0)),
                    outcomesImported = snapshot.optInt("outcomes_imported", 0),
                    outcomesSkipped = snapshot.optInt("outcomes_skipped", 0),
                    dealsStored = snapshot.optInt("deals_stored", 0),
                )
            }.onFailure {
                if (requestGeneration == historyStatusGeneration) {
                    demoHistoryStatusText = localizedHistoryFailure("demo")
                }
            }

            if (requestGeneration != historyStatusGeneration) return@LaunchedEffect
            val realStatus = withContext(Dispatchers.IO) {
                runCatching { TradeApiClient.realHistoryStatus(baseUrl, adminToken) }
            }
            if (requestGeneration != historyStatusGeneration) return@LaunchedEffect
            realStatus.onSuccess { snapshot ->
                realHistorySnapshot = snapshot
                val status = historyStatusCode(
                    snapshot.optString("history_state"),
                    snapshot.optString("status"),
                    snapshot.optJSONObject("sync_state")?.optString("status").orEmpty(),
                    "real",
                )
                realHistoryStatusText = localizedHistoryStatus(
                    "real", status,
                    pages = snapshot.optInt("pages_total", snapshot.optInt("pages_read", 0)),
                    items = snapshot.optInt("items_total", snapshot.optInt("items_scanned", 0)),
                    outcomesImported = snapshot.optInt("outcomes_imported", 0),
                    outcomesSkipped = snapshot.optInt("outcomes_skipped", 0),
                    dealsStored = snapshot.optInt("deals_stored", 0),
                )
            }.onFailure {
                if (requestGeneration == historyStatusGeneration) {
                    realHistoryStatusText = localizedHistoryFailure("real")
                }
            }
        }
    }
    var localRealReviewText by remember { mutableStateOf("لم تُشغّل مراجعة Real بالعقل المحلي بعد.") }
    var localRealReviewBusy by remember { mutableStateOf(false) }
    var localProjectReviewText by remember { mutableStateOf("لم تُشغّل مراجعة المشروع الشاملة بعد.") }
    var localProjectReviewBusy by remember { mutableStateOf(false) }
    var localStrategyReviewText by remember { mutableStateOf("لم تُشغّل مراجعة العقل المحلي لنتائج Demo بعد.") }
    var localStrategyReviewBusy by remember { mutableStateOf(false) }
    var localStrategyReviewCompleted by remember { mutableStateOf(false) }
    var statsAiEvents by remember { mutableStateOf<JSONArray?>(null) }
    var analysisHistoryItems by remember { mutableStateOf(JSONArray()) }
    var analysisHistoryStatus by remember { mutableStateOf("سجل التحليل لم يتم تحميله بعد.") }
    var analysisHistoryLoading by remember { mutableStateOf(false) }
    var analysisHistoryRefreshTrigger by remember { mutableIntStateOf(0) }
    var supervisorEvents by remember { mutableStateOf(JSONArray()) }
    var statsLoadText by remember { mutableStateOf("لم يتم تحميل تقارير الأداء بعد.") }
    var statsLoading by remember { mutableStateOf(false) }
    var statsRefreshTrigger by remember { mutableIntStateOf(0) }
    LaunchedEffect(activeScreen, baseUrl, adminToken, manualRefreshTrigger) {
        if (activeScreen in setOf("notifications", "stats") && adminToken.isNotBlank()) {
            while (true) {
                val pending = withContext(Dispatchers.IO) {
                    runCatching {
                        TradeApiClient.pendingLearningProposals(baseUrl, adminToken, liveAccountMode)
                    }
                }
                pending.onSuccess {
                    learningProposalItems = it.optJSONArray("items") ?: JSONArray()
                    learningProposalStatus = if (learningProposalItems.length() > 0)
                        "توجد ${learningProposalItems.length()} موافقة تعلم بانتظار قرارك."
                    else "لا توجد موافقات تعلم معلقة حالياً."
                }.onFailure {
                    learningProposalStatus = "تعذر تحديث الموافقات: ${it.message ?: "خطأ اتصال"}"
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

    LaunchedEffect(baseUrl, backendApiToken, adminToken, manualRefreshTrigger) {
        while (true) {
            var supervisorStatusLoaded = false
            if (adminToken.isBlank()) {
                supervisorStatusText = "أدخل رمز إدارة الخادم في الإعدادات لتفعيل المراقبة."
            } else {
                val result = withContext(Dispatchers.IO) {
                    runCatching {
                        TradeApiClient.setApiToken(backendApiToken)
                        TradeApiClient.aiSupervisorStatus(baseUrl, adminToken)
                    }
                }
                supervisorStatusLoaded = result.isSuccess
                result.onSuccess { payload ->
                    statsProviders = JSONObject(payload.toString())
                    val journal = payload.optJSONObject("supervisor") ?: JSONObject()
                    val automaticReview = payload.optJSONObject("automatic_review") ?: JSONObject()
                    val configuredProviders = automaticReview.optJSONObject("providers") ?: JSONObject()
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
                        localReady -> "العقل المحلي جاهز على الخادم • llama.cpp • ${if (localWebSearch) "بحث إنترنت مباشر" else "بحث الإنترنت غير متاح"} • تحليل ومقترحات • التنفيذ بعد موافقتك • $demoSyncLabel"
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
                                baseUrl, adminToken, "server-health:${System.currentTimeMillis()}",
                                "system", "server_health", JSONObject().put("status", "ok")
                            )
                        }
                    }
                } else {
                    supervisorStatusText = "تعذر تحميل حالة وكيل AI: ${result.exceptionOrNull()?.message ?: "خطأ اتصال"}"
                }
            }
            if (adminToken.isNotBlank() && supervisorStatusLoaded) {
                val notificationBatch = withContext(Dispatchers.IO) {
                    runCatching { TradeApiClient.aiSupervisorEvents(baseUrl, adminToken, "all", 200) }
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
                        if (fresh.any { it.optString("event_type") == "exception" } && adminToken.length >= 32) {
                            val diagnosis = withContext(Dispatchers.IO) {
                                runCatching { TradeApiClient.runLocalErrorDiagnosis(baseUrl, adminToken) }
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

    LaunchedEffect(activeScreen, baseUrl, backendApiToken, adminToken, statsRefreshTrigger, liveAccountMode) {
        if (activeScreen == "stats") {
            statsLoading = true
            statsLoadText = "جارٍ تحميل تقارير الأداء للحساب المحدد..."
            // Clear account-scoped values only when Demo/Real changes, not on the
            // periodic refresh. This prevents stale cross-account data without UI flicker.
            val currentStatsConfigScope = "$baseUrl|${backendApiToken.hashCode()}|${adminToken.hashCode()}|$liveAccountMode"
            if (statsConfigScope != currentStatsConfigScope) {
                statsConfigScope = currentStatsConfigScope
                statsForecast = null
                statsStrategies = null
                statsAiEvents = null
                strategyConfig = null
                strategyConfigHistory = JSONArray()
                engineConfig = null
                engineConfigHistory = JSONArray()
                demoOptimization = null
                researchEvidence = null
                centralControllerStatus = null
                learningProposalItems = JSONArray()
                strategyConfigStatus = "جارٍ تحميل إعدادات الحساب المحدد..."
                engineConfigStatus = "جارٍ تحميل إعدادات المحركات للحساب المحدد..."
                demoOptimizationStatus = "جارٍ تحميل مقترحات الحساب المحدد..."
            }
            val result = withContext(Dispatchers.IO) {
                runCatching {
                    TradeApiClient.setApiToken(backendApiToken)
                    val forecast = TradeApiClient.forecastPerformance(baseUrl, liveAccountMode)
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
                    var researchBundle: JSONObject? = null
                    var centralController: JSONObject? = null
                    if (adminToken.isNotBlank()) {
                        runCatching { TradeApiClient.aiSupervisorStrategyFamilyPerformance(baseUrl, adminToken) }
                            .onSuccess { strategies = it.optJSONArray("results") ?: JSONArray() }
                        runCatching { TradeApiClient.aiSupervisorEvents(baseUrl, adminToken, "system", 100) }
                            .onSuccess { events = it.optJSONArray("items") ?: JSONArray() }
                        runCatching { TradeApiClient.getStrategyConfig(baseUrl, adminToken, liveAccountMode) }
                            .onSuccess { controls = it }
                        runCatching { TradeApiClient.getStrategyConfigHistory(baseUrl, adminToken, liveAccountMode) }
                            .onSuccess { controlHistory = it.optJSONArray("items") ?: JSONArray() }
                        runCatching { TradeApiClient.getEngineConfig(baseUrl, adminToken, liveAccountMode) }
                            .onSuccess { engines = it }
                        runCatching { TradeApiClient.getEngineConfigHistory(baseUrl, adminToken, liveAccountMode) }
                            .onSuccess { engineHistory = it.optJSONArray("items") ?: JSONArray() }
                        runCatching { TradeApiClient.getDemoOptimizationProposals(baseUrl, adminToken, liveAccountMode) }
                            .onSuccess { optimization = it }
                        runCatching { TradeApiClient.centralAiControllerStatus(baseUrl, adminToken, liveAccountMode) }
                            .onSuccess { centralController = it }
                        runCatching { TradeApiClient.pendingLearningProposals(baseUrl, adminToken, liveAccountMode) }
                            .onSuccess { learningProposalItems = it.optJSONArray("items") ?: JSONArray() }
                            .onFailure { learningProposalStatus = "تعذر تحميل مقترحات الحساب: ${it.message}" }
                        runCatching { TradeApiClient.realHistoryStatus(baseUrl, adminToken) }
                            .onSuccess { realHistory = it }
                            .onFailure { realHistoryStatusText = "تعذر تحميل سجل Real: ${it.message}" }
                        runCatching { TradeApiClient.latestResearchEvidence(baseUrl, adminToken, liveAccountMode) }
                            .onSuccess { researchBundle = it }
                    }
                    arrayOf(forecast, runtime, providers, strategies, events, controls, controlHistory, engines, engineHistory, optimization, realHistory, researchBundle, centralController)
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
                strategyConfigStatus = if (strategyConfig != null) "تم تحميل الإعدادات المحفوظة • الإصدار ${strategyConfig?.optInt("revision", 0)}" else "تعذر تحميل إعدادات الاستراتيجيات؛ تحقق من TSL_ADMIN_TOKEN."
                engineConfig = values[7] as? JSONObject
                engineConfigHistory = values[8] as? JSONArray ?: JSONArray()
                engineConfigStatus = if (engineConfig != null) "تم تحميل إعدادات المحركات • الإصدار ${engineConfig?.optInt("revision", 0)}" else "تعذر تحميل إعدادات المحركات؛ تحقق من TSL_ADMIN_TOKEN."
                demoOptimization = values[9] as? JSONObject
                realHistorySnapshot = values[10] as? JSONObject
                researchEvidence = values[11] as? JSONObject
                centralControllerStatus = values[12] as? JSONObject
                realHistorySnapshot?.let { snapshot ->
                    realHistoryStatusText = when (snapshot.optString("status")) {
                        "skipped_no_real_profile" -> "حساب Real غير مربوط بعد."
                        "blocked_gateway_update_required" -> "مزامنة سجل Real متوقفة: يلزم تحديث Exness Gateway المحفوظ."
                        "disabled" -> "مزامنة سجل Real معطلة من إعدادات الخادم."
                        else -> "تم تحميل حالة سجل Real المنفصل؛ المزامنة للقراءة فقط."
                    }
                }
                demoOptimizationStatus = if (demoOptimization != null) "مقترحات تحسين منفصلة للحساب المحدد • لا تغييرات تلقائية" else "لا توجد بيانات كافية أو تعذر تحميل الاقتراحات."
                statsLoadText = if (adminToken.isBlank()) {
                    "تم تحميل أداء المحركات ومزودي AI. أدخل TSL_ADMIN_TOKEN لعرض نتائج الاستراتيجيات وسجل مراجعات AI."
                } else {
                    "تم تحديث تقارير الأداء • ${java.text.SimpleDateFormat("HH:mm", java.util.Locale.getDefault()).format(java.util.Date())}"
                }
            }.onFailure { error ->
                statsLoadText = "تعذر تحميل بعض تقارير الأداء: ${error.message ?: "خطأ اتصال"}"
                strategyConfigStatus = if (strategyConfig != null) "تعذر التحديث؛ المعروض آخر إعدادات تم تحميلها ضمن نفس اتصال الخادم والحساب." else "تعذر تحميل إعدادات الحساب المحدد؛ لا توجد إعدادات معروضة."
                engineConfigStatus = "تعذر تحديث إعدادات المحركات؛ أعد المحاولة عند عودة الاتصال."
                demoOptimizationStatus = "تعذر تحديث مقترحات الحساب؛ أعد المحاولة عند عودة الاتصال."
            }
            statsLoading = false
        }
    }

    LaunchedEffect(activeScreen, serverConnected, baseUrl, backendApiToken, adminToken, liveAccountMode) {
        if (activeScreen in setOf("home", "ai") && serverConnected && backendApiToken.isNotBlank()) {
            // Clear account-scoped UI state before loading the selected account. If the
            // request fails, never leave the previous account's strategy config visible.
            strategyConfig = null
            if (adminToken.isNotBlank()) {
                strategyConfigStatus = "جارٍ تحميل إعدادات الحساب المحدد..."
            }
            if (activeScreen == "ai" && adminToken.isNotBlank()) localAiStatusLoading = true
            val dashboardData = withContext(Dispatchers.IO) {
                TradeApiClient.setApiToken(backendApiToken)
                Triple(
                    runCatching { TradeApiClient.modelRuntimeStatus(baseUrl) }.getOrNull(),
                    runCatching { TradeApiClient.aiProviderStatus(baseUrl) }.getOrNull(),
                    if (adminToken.isNotBlank()) runCatching {
                        TradeApiClient.getStrategyConfig(baseUrl, adminToken, liveAccountMode)
                    }.getOrNull() else null
                )
            }
            dashboardData.first?.let { statsRuntime = it }
            dashboardData.second?.let { statsProviders = it }
            if (adminToken.isNotBlank()) {
                dashboardData.third?.let {
                    strategyConfig = it
                    strategyConfigStatus = "تم تحميل إعدادات الحساب المحدد • الإصدار ${it.optInt("revision", 0)}"
                } ?: run {
                    strategyConfigStatus = "تعذر تحميل إعدادات الحساب المحدد؛ لم يتم عرض إعدادات الحساب السابق."
                }
            }
            if (activeScreen == "ai" && adminToken.isNotBlank()) {
                try {
                    localAiRuntimeStatus = withContext(Dispatchers.IO) {
                        runCatching { TradeApiClient.localAIStatus(baseUrl, adminToken) }.getOrNull()
                    }
                } finally {
                    localAiStatusLoading = false
                }
            }
        } else if (activeScreen in setOf("home", "ai")) {
            // If the selected account cannot be queried (offline or missing auth),
            // hide any previously loaded account-scoped configuration.
            strategyConfig = null
            if (adminToken.isNotBlank()) {
                strategyConfigStatus = if (backendApiToken.isBlank()) "أدخل مفتاح اتصال التطبيق أولاً." else "تعذر تحميل إعدادات الحساب المحدد؛ تحقق من الاتصال بالخادم."
            }
            if (activeScreen == "ai") {
                localAiStatusLoading = false
                localAiRuntimeStatus = null
            }
        }
    }

    LaunchedEffect(activeScreen, baseUrl, adminToken, analysisHistoryRefreshTrigger) {
        if (activeScreen == "analysis") {
            if (adminToken.isBlank()) {
                analysisHistoryStatus = "أدخل TSL_ADMIN_TOKEN لقراءة سجل التحليل المحفوظ على الخادم."
            } else {
                analysisHistoryLoading = true
                analysisHistoryStatus = "جارٍ تحميل آخر 200 حدث محفوظ..."
                val result = withContext(Dispatchers.IO) { runCatching {
                    TradeApiClient.aiSupervisorEvents(baseUrl, adminToken, "all", 200)
                } }
                result.onSuccess { response ->
                    analysisHistoryItems = response.optJSONArray("items") ?: JSONArray()
                    analysisHistoryStatus = "تم تحميل ${analysisHistoryItems.length()} حدثًا من سجل الخادم."
                }.onFailure { error ->
                    analysisHistoryStatus = "تعذر تحميل سجل التحليل: ${error.message ?: "خطأ اتصال"}"
                }
                analysisHistoryLoading = false
            }
        }
    }

    LaunchedEffect(activeScreen) {
        if (activeScreen == "stats") {
            while (true) {
                delay(60_000L)
                statsRefreshTrigger++
            }
        }
    }

    LaunchedEffect(serverConnected, baseUrl, adminToken, exnessAccountMode) {
        if (!serverConnected || adminToken.isBlank()) return@LaunchedEffect
        if (exnessGatewayInput.isNotBlank()) return@LaunchedEffect
        val savedGateway = withContext(Dispatchers.IO) {
            runCatching { TradeApiClient.exnessAccountGateway(baseUrl, adminToken, exnessAccountMode) }
        }.getOrNull()
        val gateway = savedGateway?.takeIf { it.optBoolean("gateway_valid") }
            ?.optString("gateway").orEmpty().trim()
        if (gateway.isNotBlank() && exnessGatewayInput.isBlank()) {
            exnessGatewayInput = gateway
            prefs.edit().putString("exness_gateway_$exnessAccountMode", gateway).apply()
        }
    }

    LaunchedEffect(activeScreen, serverConnected, baseUrl, backendApiToken, liveAccountMode, monitorRefreshTrigger, appForeground) {
        if (activeScreen != "home" || !appForeground || !serverConnected || baseUrl.isBlank() || backendApiToken.isBlank()) {
            monitorStatusMessage = "مركز المتابعة يحتاج اتصال الخادم ورمز TSL_API_TOKEN."
            return@LaunchedEffect
        }
        while (true) {
            val result = withContext(Dispatchers.IO) { runCatching {
                TradeApiClient.setApiToken(backendApiToken)
                val health = TradeApiClient.serverHealth(baseUrl)
                val execution = TradeApiClient.exnessLiveStatus(baseUrl)
                Pair(health, execution)
            } }
            result.onSuccess { (health, execution) ->
                serverHealthPayload = health
                exnessLiveStatusPayload = execution
                monitorUpdatedAt = System.currentTimeMillis()
                monitorStatusMessage = "تم تحديث صحة الخادم وضوابط Exness. حالة المحرك تُحدّث من دورة المتابعة المستقلة."
            }.onFailure { error ->
                monitorStatusMessage = "تعذر تحديث مركز المتابعة: ${error.message ?: "خطأ اتصال"}"
            }
            delay(60_000L)
        }
    }
    LaunchedEffect(serverConnected, baseUrl, backendApiToken, exnessAccountMode, exnessUniverseAuditTrigger) {
        if (!serverConnected || backendApiToken.isBlank()) return@LaunchedEffect
        TradeApiClient.setApiToken(backendApiToken)
        var cursor = prefs.getInt("exness_universe_cursor_$exnessAccountMode", 0)
        var refresh = cursor == 0
        exnessUniverseNextCursor = cursor
        exnessUniverseAuditText = if (cursor > 0) "استكمال فحص أدوات Exness تلقائيًا من الرمز $cursor..." else "بدء فحص اتصال Exness واكتشاف الحساب والأسواق..."
        val discoveryText = withContext(Dispatchers.IO) {
            runCatching { TradeApiClient.exnessAccountConnectivity(baseUrl, exnessAccountMode) }
        }.fold(
            onSuccess = { info ->
                val checks = info.optJSONObject("checks")?.toString() ?: "{}"
                val account = info.optJSONObject("account")?.toString() ?: "{}"
                val names = info.optJSONArray("instruments") ?: JSONArray()
                val preview = (0 until minOf(names.length(), 30)).map { names.optString(it) }.joinToString(", ")
                "اتصال Exness الأولي: ${info.optString("status")} | تم التحقق من الحساب: ${info.optBoolean("connection_verified")} | " +
                    "عدد الأدوات: ${info.optInt("instrument_count")} | الحساب: $account | الفحوصات: $checks | " +
                    "عينة الأدوات: $preview | ${info.optString("execution")}"
            },
            onFailure = { "تعذر جرد اتصال Exness الأولي: ${it.message ?: "خطأ اتصال"}" }
        )
        exnessUniverseAuditText = discoveryText
        while (true) {
            val result = withContext(Dispatchers.IO) {
                runCatching {
                    TradeApiClient.exnessInstrumentUniverse(
                        baseUrl, exnessAccountMode, cursor = cursor,
                        batchSize = 1, refresh = refresh,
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
            val retryAfterSeconds = payload.optInt("retry_after_seconds", 60).coerceIn(1, 900)
            val state = when {
                complete -> "اكتمل الفحص التلقائي لجميع الرموز والفريمات"
                rateLimited -> "حد طلبات Exness؛ سيستأنف تلقائيًا بعد $retryAfterSeconds ثانية"
                else -> "الفحص التلقائي مستمر"
            }
            val pageText = state + "\nالحساب " + payload.optString("account_mode") +
                " • الأدوات: " + payload.optInt("universe_count") +
                " • الدفعة: " + cursor + " → " + nextCursor +
                "\nالفئات: " + (payload.optJSONObject("category_counts")?.toString() ?: "{}") + "\nتصنيف السوق (منفصل): " + (payload.optJSONObject("market_class_counts")?.toString() ?: "{}") +
                "\n" + rows.joinToString("\n") +
                "\n\nالأسهم والمؤشرات غير مدعومة في Trader API الحالية. نجاح الشموع التاريخية لا يثبت بث ticks الحي. الفحص للقراءة فقط ولا يرسل أوامر تداول."
            exnessUniverseAuditText = if (cursor == 0) discoveryText + "\n\n" + pageText else exnessUniverseAuditText + "\n\n" + pageText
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
            if (rateLimited) delay(retryAfterSeconds * 1_000L)
            else if (!complete) delay(2_000L)
        }
    }

    LaunchedEffect(Unit) { activity?.requestTradeEventNotifications() }

    LaunchedEffect(serverConnected, baseUrl, backendApiToken, manualRefreshTrigger, liveAccountMode, appForeground) {
        if (appForeground && serverConnected && backendApiToken.isNotBlank()) {
            TradeApiClient.setApiToken(backendApiToken)
            withContext(Dispatchers.IO) {
                val real = runCatching { TradeApiClient.exnessAccountSnapshot(baseUrl, "real") }.getOrNull()
                val demo = runCatching { TradeApiClient.exnessAccountSnapshot(baseUrl, "demo") }.getOrNull()
                val live = runCatching { TradeApiClient.autoLiveStatus(baseUrl, liveAccountMode) }.getOrNull()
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
                        // The server's active engine profile is not user consent to switch the UI account.
                        // Keep the explicitly selected profile local; server mode is diagnostic only.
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
    LaunchedEffect(serverConnected, baseUrl, backendApiToken, manualRefreshTrigger, liveAccountMode, appForeground) {
        if (!appForeground || !serverConnected || baseUrl.isBlank() || backendApiToken.isBlank()) return@LaunchedEffect
        var pollCount = 0
        while (true) {
            if (appForeground && serverConnected && baseUrl.isNotBlank() && backendApiToken.isNotBlank()) {
                val cycle = withContext(Dispatchers.IO) {
                    TradeApiClient.setApiToken(backendApiToken)

                    val status = runCatching {
                        TradeApiClient.autoLiveStatus(baseUrl, liveAccountMode)
                    }.getOrNull()

                    val journal = runCatching {
                        TradeApiClient.exnessLiveJournal(baseUrl, liveAccountMode, 100)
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

                val pendingTrade = withContext(Dispatchers.IO) {
                    runCatching { TradeApiClient.autoLivePending(baseUrl) }
                }
                pendingTrade.onSuccess { payload ->
                    pendingTradeCandidate = payload.optJSONObject("candidate")?.let { JSONObject(it.toString()) }
                    pendingTradeMessage = when {
                        payload.optBoolean("pending", false) && pendingTradeCandidate != null -> "فرصة جديدة تتطلب قرارك قبل انتهاء صلاحيتها."
                        payload.optBoolean("research_only", false) -> "جلسة Demo بحثية للقراءة فقط؛ لا توجد موافقات تنفيذ."
                        payload.optBoolean("expired", false) -> "انتهت صلاحية الفرصة؛ لم يتم إرسال أمر."
                        else -> "لا توجد فرصة تنتظر الموافقة حالياً."
                    }
                }.onFailure { pendingTradeMessage = "تعذر تحديث فرصة الصفقة: ${it.message ?: "خطأ اتصال"}" }

                val status = cycle.first
                if (status != null) {
                    val orders = status.optInt("orders_sent", 0)
                    val mode = liveAccountMode
                    val orderCounterKey = if (mode == "demo") {
                        "last_live_orders_sent_demo"
                    } else {
                        "last_live_orders_sent_real"
                    }
                    val previous = prefs.getInt(orderCounterKey, -1)

                    liveArmed = status.optBoolean("armed", false)
                    autoLiveStatusPayload = status
                    if (liveArmed) {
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
                    if (mode in setOf("demo", "real")) {
                        prefs.edit().putInt(orderCounterKey, orders).apply()
                    }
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
                    accounts.first?.let {
                        realAccountSnapshot = JSONObject(it.toString())
                        realAccountSnapshotUpdatedAt = java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.getDefault())
                            .format(java.util.Date())
                    }
                    accounts.second?.let {
                        demoAccountSnapshot = JSONObject(it.toString())
                        demoAccountSnapshotUpdatedAt = java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.getDefault())
                            .format(java.util.Date())
                    }
                    realAccountSummary = accounts.first?.let { payload ->
                        if (!payload.optBoolean("configured", true)) "ملف Exness Real غير مهيأ. Demo يعمل بصورة مستقلة."
                        else "${payload.optString("account_name", "Exness Real")} • الرصيد ${payload.optString("balance")} ${payload.optString("currency")} • حقوق الملكية ${payload.optString("equity")} • الهامش المستخدم ${payload.optString("used_margin")}"
                    } ?: "تعذر تحديث حساب Real؛ تحقق من اتصال الخادم."

                    accounts.first?.optString("currency", "")?.takeIf { it.isNotBlank() }?.let {
                        prefs.edit().putString("real_account_currency", it).apply()
                    }
                    accounts.second?.optString("currency", "")?.takeIf { it.isNotBlank() }?.let {
                        prefs.edit().putString("demo_account_currency", it).apply()
                    }
                    liveAccountCurrency = if (liveAccountMode == "real") {
                        accounts.first?.optString("currency", "")?.takeIf { it.isNotBlank() }
                            ?: prefs.getString("real_account_currency", liveAccountCurrency) ?: liveAccountCurrency
                    } else {
                        accounts.second?.optString("currency", "")?.takeIf { it.isNotBlank() }
                            ?: prefs.getString("demo_account_currency", liveAccountCurrency) ?: liveAccountCurrency
                    }
                    prefs.edit().putString("live_account_currency", liveAccountCurrency).apply()
                    accounts.second?.let {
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
    LaunchedEffect(serverConnected, baseUrl, backendApiToken, historyAccountMode, manualRefreshTrigger, activeScreen) {
        var historyRetryDelayMs = 60_000L
        while (true) {
            if (activeScreen == "trades" && serverConnected && baseUrl.isNotBlank() && backendApiToken.isNotBlank()) {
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
                    val range = response.optJSONObject("range")
                    val rangeLabel = if (range?.optBoolean("clamped_to_exness_limits") == true) {
                        "الفترة المتاحة وفق حدود Exness"
                    } else {
                        "آخر 30 يومًا"
                    }
                    brokerDealsMessage = if (loaded.isEmpty()) {
                        "لا توجد أحداث تاريخية في الفترة المعروضة لحساب ${mode.uppercase()}."
                    } else {
                        "حساب ${mode.uppercase()} • ${loaded.size} حدثًا • $rangeLabel."
                    }
                    historyRetryDelayMs = 60_000L
                }.onFailure { error ->
                    historyRetryDelayMs = (historyRetryDelayMs * 2L).coerceAtMost(15L * 60L * 1000L)
                    brokerDealsMessage = "تعذر تحميل سجل Exness التاريخي: ${error.message ?: "خطأ اتصال"}؛ ستتم إعادة المحاولة بعد ${historyRetryDelayMs / 60_000L} دقيقة."
                }
            }
            delay(if (activeScreen == "trades") historyRetryDelayMs else 60_000L)
        }
    }

    Scaffold(
        containerColor = Color(0xFF050D17),
        // Without an explicit content color, Compose falls back to Color.Black for any Text that has no color.
        contentColor = MaterialTheme.colorScheme.onBackground,
        topBar = {
            Surface(color = Color(0xFF071321), shadowElevation = 8.dp) {
                Column(
                    Modifier.fillMaxWidth()
                        .background(Brush.horizontalGradient(listOf(Color(0xFF071321), Color(0xFF0B292A), Color(0xFF071321))))
                        .padding(horizontal = 16.dp, vertical = 11.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Surface(
                            shape = RoundedCornerShape(13.dp),
                            color = Color(0xFF123D36),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF2ACB9B).copy(alpha = .45f))
                        ) {
                            Icon(Icons.Filled.ShowChart, contentDescription = null, tint = Color(0xFF63E7BD),
                                modifier = Modifier.padding(9.dp).size(23.dp))
                        }
                        Spacer(Modifier.width(10.dp))
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(1.dp)) {
                            Text("TRADE SIGNAL LAB", style = MaterialTheme.typography.labelLarge,
                                color = Color(0xFFF1F8FC), fontWeight = FontWeight.ExtraBold, letterSpacing = 1.1.sp)
                            Text("منصة التداول والتحليل الذكي", style = MaterialTheme.typography.labelSmall,
                                color = Color(0xFF8FAEBD))
                        }
                        Surface(
                            shape = RoundedCornerShape(50),
                            color = connectionAccent.copy(alpha = .12f),
                            border = androidx.compose.foundation.BorderStroke(1.dp, connectionAccent.copy(alpha = .38f))
                        ) {
                            Row(Modifier.padding(horizontal = 9.dp, vertical = 7.dp),
                                verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                Box(Modifier.size(7.dp).clip(RoundedCornerShape(50)).background(connectionAccent))
                                Text(if (serverConnected) "متصل" else "غير متصل",
                                    color = connectionAccent, fontWeight = FontWeight.Bold,
                                    style = MaterialTheme.typography.labelSmall)
                            }
                        }
                        IconButton(onClick = {
                            manualRefreshTrigger++
                            serverProbeTrigger++
                            statsRefreshTrigger++
                        }) { Icon(Icons.Filled.Refresh, contentDescription = "تحديث البيانات", tint = Color(0xFFB8D4D6)) }
                        IconButton(onClick = { activeScreen = "settings" }) {
                            Icon(Icons.Filled.Settings, contentDescription = "الإعدادات", tint = Color(0xFFB8D4D6))
                        }
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                        OutlinedButton(onClick = { showAccountSettings = true },
                            modifier = Modifier.weight(1f).height(42.dp), shape = RoundedCornerShape(13.dp)) {
                            Icon(Icons.Filled.Settings, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("حساب Exness")
                        }
                        Button(
                            onClick = {
                                showLiveTradingSettings = true
                                scope.launch {
                                    liveBusy = true
                                    liveStatusText = "جارٍ فحص حالة التداول على الخادم…"
                                    val result = withContext(Dispatchers.IO) { runCatching {
                                        TradeApiClient.setApiToken(backendApiToken)
                                        TradeApiClient.autoLiveStatus(baseUrl, liveAccountMode)
                                    } }
                                    result.onSuccess { status ->
    liveArmed = status.optBoolean("armed", false)
    liveResearchOnly = status.optBoolean("research_only", false)
    liveExecutionBlocker = status.optString("execution_blocker").ifBlank { status.optString("halted_reason").ifBlank { status.optString("last_reason") } }
    prefs.edit().putBoolean("live_research_only", liveResearchOnly).putString("live_execution_blocker", liveExecutionBlocker).apply()
    TradeDashboardWidget.updateAll(context)
    if (liveResearchOnly) {
        liveStatusText = "المحرك يعمل في وضع البحث فقط؛ لا توجد أوامر تداول. السبب: ${liveExecutionBlocker.ifBlank { "بوابة التنفيذ غير مستوفاة" }}"
    } else {
        liveStatusText = "الحالة: " + (if (liveArmed) "مفعّل" else "متوقف") + " • الحساب: " + (if (liveAccountMode == "real") "حقيقي" else "تجريبي") + " • آخر قرار: " + status.optString("last_decision", "—")
    }
}.onFailure { liveStatusText = "تعذر جلب الحالة: " + (it.message ?: "خطأ اتصال") }
                                    liveBusy = false
                                }
                            },
                            modifier = Modifier.weight(1f).height(42.dp),
                            shape = RoundedCornerShape(13.dp)
                        ) {
                            Icon(Icons.Filled.ShowChart, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("إدارة التداول")
                        }
                    }
                }
            }
        },
        bottomBar = {
            NavigationBar(
                containerColor = Color(0xFF071521),
                contentColor = Color(0xFFEAF5F4),
                tonalElevation = 0.dp
            ) {
                val destinations = listOf(
                    Triple("home", "الرئيسية", Icons.Filled.Home),
                    Triple("trades", "الصفقات", Icons.Filled.ShowChart),
                    Triple("stats", "الأداء", Icons.Filled.QueryStats),
                    Triple("ai", "الذكاء", Icons.Filled.AutoAwesome),
                    Triple("notifications", "التنبيهات", Icons.Filled.Notifications)
                )
                destinations.forEach { (route, label, destinationIcon) ->
                    NavigationBarItem(
                        selected = activeScreen == route,
                        onClick = { activeScreen = route },
                        icon = { Icon(destinationIcon, contentDescription = label, modifier = Modifier.size(21.dp)) },
                        label = { Text(label, maxLines = 1, fontSize = 9.sp, fontWeight = if (activeScreen == route) FontWeight.Bold else FontWeight.Medium) },
                        alwaysShowLabel = true,
                        colors = NavigationBarItemDefaults.colors(
                            selectedIconColor = Color(0xFF06251E),
                            selectedTextColor = Color(0xFF62E6B9),
                            indicatorColor = Color(0xFF4ADCB0),
                            unselectedIconColor = Color(0xFF829BAE),
                            unselectedTextColor = Color(0xFF829BAE)
                        )
                    )
                }
            }
        },
    ) { padding ->
        SelectionContainer {
        Column(
            Modifier.fillMaxSize()
                .background(Brush.verticalGradient(listOf(Color(0xFF050C16), Color(0xFF081A27), Color(0xFF050D17))))
                .padding(padding)
                .padding(horizontal = 15.dp, vertical = 12.dp)
                .verticalScroll(rememberScrollState())
                .animateContentSize(),
            verticalArrangement = Arrangement.spacedBy(13.dp),
            horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally
        ) {
            WorkspaceScreenHero(activeScreen = activeScreen, accountMode = liveAccountMode)
            when (activeScreen) {
                "home" -> {
                    val health = serverHealthPayload ?: JSONObject()
                    val executionStatus = exnessLiveStatusPayload ?: JSONObject()
                    val automaticStatus = autoLiveStatusPayload ?: JSONObject()
                    val healthJournal = health.optJSONObject("journal") ?: JSONObject()
                    val accountReconciliation = health.optJSONObject("last_reconciliation")?.optJSONObject(liveAccountMode) ?: JSONObject()
                    val executionLimits = executionStatus.optJSONObject("limits") ?: JSONObject()
                    val executionControls = executionStatus.optJSONObject("live_controls") ?: JSONObject()
                    val configuredProfiles = executionStatus.optJSONObject("account_profiles_configured") ?: JSONObject()
                    val autoByAccount = executionStatus.optJSONObject("automatic_execution_by_account") ?: JSONObject()
                    val blockersByAccount = executionStatus.optJSONObject("automatic_execution_blocker_by_account") ?: JSONObject()
                    val selectedExecutionBlocker = blockersByAccount.optString(liveAccountMode)
                    val uptimeSeconds = health.optLong("uptime_seconds", -1L)
                    val uptimeLabel = if (uptimeSeconds >= 0) "${uptimeSeconds / 3600}س ${uptimeSeconds % 3600 / 60}د" else "غير متاح"
                    val commitLabel = health.optString("git_commit").takeIf { it.isNotBlank() && it != "unknown" }?.take(8) ?: "غير معروف"
                    val maxLoss = executionLimits.optString("max_daily_loss_pct").takeIf { it.isNotBlank() && it != "null" } ?: "غير متاح"
                    val dailyLossVerified = executionStatus.optBoolean("daily_loss_guard_verified", false)
                    val dailyLossStatus = if (dailyLossVerified) "موثّق" else "غير موثّق"
                    val maxRequests = executionControls.optString("max_daily_requests_default").takeIf { it.isNotBlank() && it != "null" } ?: "غير محدد"
                    val profileConfigured = configuredProfiles.optBoolean(liveAccountMode, false)
                    val autoAllowed = autoByAccount.optBoolean(liveAccountMode, false)
                    val reconciliationStatus = accountReconciliation.optString("status", "not_checked")
                    val journalWritable = healthJournal.optBoolean("writable", false)
                    Surface(shape = RoundedCornerShape(20.dp), color = Color(0xFF0B1B29),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF285044).copy(alpha = .75f))) {
                        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                            Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text("مركز المتابعة المباشر", color = Color(0xFFEAF6F3), fontWeight = FontWeight.Bold)
                                    Text("حالة الخادم والحساب وضوابط التنفيذ • ${liveAccountMode.uppercase()}", color = Color(0xFF91B5B0), style = MaterialTheme.typography.labelSmall)
                                }
                                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Text(if (health.optString("status") == "ok") "API سليم" else "غير متحقق", color = if (health.optString("status") == "ok") Color(0xFF57E6B4) else Color(0xFFFFC36B), fontWeight = FontWeight.Bold, style = MaterialTheme.typography.labelSmall)
                                    TextButton(onClick = { monitorRefreshTrigger++ }, contentPadding = PaddingValues(horizontal = 5.dp, vertical = 0.dp)) {
                                        Text("تحديث", style = MaterialTheme.typography.labelSmall)
                                    }
                                }
                            }
                            Text("الإصدار ${health.optString("version", "—")} • Commit $commitLabel • مدة التشغيل $uptimeLabel", color = Color(0xFFB8CBD6), style = MaterialTheme.typography.bodySmall)
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                MonitorMetric("ملف الجورنال", if (journalWritable) "قابل للكتابة" else "غير مؤكد", Modifier.weight(1f), if (journalWritable) Color(0xFF57E6B4) else Color(0xFFFFC36B))
                                MonitorMetric("ملف الحساب", if (profileConfigured) "مُعدّ" else "غير مُعدّ", Modifier.weight(1f), if (profileConfigured) Color(0xFF57E6B4) else Color(0xFFFFC36B))
                            }
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                MonitorMetric("المصالحة", reconciliationStatus, Modifier.weight(1f), if (reconciliationStatus == "healthy") Color(0xFF57E6B4) else Color(0xFFFFC36B))
                                MonitorMetric("المراكز المرصودة", accountReconciliation.optInt("open_positions_observed", 0).toString(), Modifier.weight(1f))
                            }
                            Text("حدود الخادم: حجم أقصى ${executionControls.optString("max_volume_hard_cap", "غير متاح")} • مراكز ${executionControls.optString("max_open_positions_default", "غير متاح")} • طلبات يومية $maxRequests • حد الخسارة $maxLoss% • حالة بيانات الخسارة: $dailyLossStatus", color = Color(0xFFB8CBD6), style = MaterialTheme.typography.bodySmall)
                            Text("التنفيذ التلقائي: ${if (autoAllowed) "مسموح بالبوابات" else "محجوب"} • حالة المحرك: ${if (automaticStatus.optBoolean("research_only", false)) "بحث فقط" else if (automaticStatus.optBoolean("armed", false)) "مراقبة" else "متوقف"} • آخر قرار: ${automaticStatus.optString("last_decision", "—")}", color = Color(0xFFB8CBD6), style = MaterialTheme.typography.bodySmall)
                            if (selectedExecutionBlocker.isNotBlank() && !autoAllowed) {
                                Text("سبب المنع: $selectedExecutionBlocker", color = Color(0xFFFFC36B), style = MaterialTheme.typography.bodySmall)
                            }
                            Text(monitorStatusMessage + if (monitorUpdatedAt > 0L) " • آخر تحديث ${android.text.format.DateFormat.format("HH:mm:ss", monitorUpdatedAt)}" else "", color = Color(0xFF7797A9), style = MaterialTheme.typography.labelSmall)
                        }
                    }
                    val latestAnalysisEvent = (0 until supervisorEvents.length())
                        .mapNotNull { supervisorEvents.optJSONObject(it) }
                        .filter { it.optString("event_type") == "analysis" }
                        .maxByOrNull { it.optString("occurred_at") }
                    val latestAnalysisPayload = latestAnalysisEvent?.optJSONObject("payload") ?: JSONObject()
                    val latestAnalysisDetails = latestAnalysisPayload.optJSONObject("details") ?: JSONObject()
                    val latestAnalysisSymbol = latestAnalysisPayload.optString("symbol", "—")
                    val latestAnalysisTimeframe = latestAnalysisPayload.optString("timeframe", "—")
                    val latestAnalysisDirection = when (latestAnalysisPayload.optString("direction").uppercase()) {
                        "BUY", "CALL" -> "شراء"
                        "SELL", "PUT" -> "بيع"
                        "WAIT" -> "انتظار"
                        else -> "غير محدد"
                    }
                    val latestAnalysisSummary = latestAnalysisDetails.optString("summary").ifBlank {
                        latestAnalysisPayload.optString("reason").ifBlank {
                            latestAnalysisPayload.optString("status").ifBlank {
                                if (latestAnalysisEvent == null) "" else buildString {
                                    append("$latestAnalysisSymbol • $latestAnalysisTimeframe • $latestAnalysisDirection")
                                    if (latestAnalysisPayload.has("score")) append(" • القوة ${latestAnalysisPayload.optInt("score")}")
                                    val quality = latestAnalysisPayload.optString("quality")
                                    if (quality.isNotBlank()) append(" • الجودة $quality")
                                }
                            }
                        }
                    }
                    val latestAnalysisSourceLabel = when {
                        latestAnalysisEvent == null -> "لا توجد نتيجة تحليل محفوظة"
                        latestAnalysisPayload.optBoolean("data_is_live", false) -> "مصدر البيانات: مباشر"
                        else -> "مصدر البيانات: غير مباشر أو غير مؤكد"
                    }
                    Column(
                        modifier = Modifier.fillMaxWidth(),
                        verticalArrangement = Arrangement.spacedBy(12.dp)
                    ) {
                        UiSectionHeading("الحساب المختار", "حالة Exness والرصيد والتشغيل")
                        Surface(
                            shape = RoundedCornerShape(24.dp),
                            color = Color(0xFF0B1B2B),
                            border = androidx.compose.foundation.BorderStroke(
                                1.dp, if (liveAccountMode == "real") Color(0xFFFFB86B) else Color(0xFF12C995)
                            ),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                        Text("Exness ${liveAccountMode.uppercase()}", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                                        Text(if (liveAccountMode == "real") "الحساب الحقيقي المحدد" else "الحساب التجريبي المحدد",
                                            color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
                                    }
                                    Surface(shape = RoundedCornerShape(50), color = if (liveAccountMode == "real") Color(0xFF49331E) else Color(0xFF123F35)) {
                                        Text(if (liveArmed) "يعمل" else if (exnessDataConnected) "متصل" else "غير متصل",
                                            modifier = Modifier.padding(horizontal = 12.dp, vertical = 7.dp),
                                            color = if (liveArmed || exnessDataConnected) Color(0xFF55E7B5) else Color(0xFFFFC36B),
                                            fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.labelMedium)
                                    }
                                }
                                Text(
                                    if (liveAccountMode == "real") realAccountSummary else demoAccountSummary,
                                    style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold,
                                    color = Color(0xFFEAF5FC)
                                )
                                Text(exnessStreamStatusText, style = MaterialTheme.typography.bodySmall, color = Color(0xFF9CB6C9))
                                if (latestExnessTick.isNotBlank()) {
                                    Text("آخر تحديث لحظي: ${latestExnessTick.take(180)}", style = MaterialTheme.typography.labelSmall, color = Color(0xFF55E7B5))
                                }
                                if (latestExnessEvent.isNotBlank()) {
                                    Text("آخر حدث حساب: ${latestExnessEvent.take(180)}", style = MaterialTheme.typography.labelSmall, color = Color(0xFFB8C9D8))
                                }
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    FilterChip(
                                        selected = liveAccountMode == "demo",
                                        onClick = {
                                            if (liveAccountMode != "demo" && !liveBusy) scope.launch {
                                                liveBusy = true
                                                startStopMessage = "جارٍ تبديل الحساب بأمان بعد انتهاء دورة الحساب الحالية…"
                                                val switched = withContext(Dispatchers.IO) { runCatching {
                                                    TradeApiClient.setApiToken(backendApiToken)
                                                    TradeApiClient.autoLiveSelectAccount(baseUrl, "demo")
                                                } }
                                                switched.onSuccess { status ->
                                                    liveAccountMode = "demo"
                                                    liveArmed = status.optBoolean("armed", false)
                                                    realAutoExecuteWithoutApproval = !status.optBoolean("require_trade_approval", true)
                                                    liveAccountCurrency = prefs.getString("demo_account_currency", liveAccountCurrency) ?: liveAccountCurrency
                                                    prefs.edit().putString("live_account_mode", "demo")
                                                        .putString("live_account_currency", liveAccountCurrency)
                                                        .putBoolean("real_auto_execute_without_approval", realAutoExecuteWithoutApproval).apply()
                                                    startStopMessage = "تم التبديل إلى Demo بأمان. تم إيقاف جلسة التداول للحسابين وحفظ التقدم؛ أعد التشغيل يدويًا بعد المراجعة."
                                                }.onFailure { startStopMessage = "فشل تبديل الحساب؛ ظل الحساب السابق محددًا: ${it.message ?: "خطأ اتصال"}" }
                                                liveBusy = false
                                            }
                                        },
                                        enabled = serverConnected && backendApiToken.isNotBlank() && !liveBusy,
                                        label = { Text("Demo") }, modifier = Modifier.weight(1f)
                                    )
                                    FilterChip(
                                        selected = liveAccountMode == "real",
                                        onClick = {
                                            if (liveAccountMode != "real" && !liveBusy) scope.launch {
                                                liveBusy = true
                                                startStopMessage = "جارٍ تبديل الحساب بأمان بعد انتهاء دورة الحساب الحالية…"
                                                val switched = withContext(Dispatchers.IO) { runCatching {
                                                    TradeApiClient.setApiToken(backendApiToken)
                                                    TradeApiClient.autoLiveSelectAccount(baseUrl, "real")
                                                } }
                                                switched.onSuccess { status ->
                                                    liveAccountMode = "real"
                                                    liveArmed = status.optBoolean("armed", false)
                                                    realAutoExecuteWithoutApproval = !status.optBoolean("require_trade_approval", true)
                                                    liveAccountCurrency = prefs.getString("real_account_currency", liveAccountCurrency) ?: liveAccountCurrency
                                                    prefs.edit().putString("live_account_mode", "real")
                                                        .putString("live_account_currency", liveAccountCurrency)
                                                        .putBoolean("real_auto_execute_without_approval", realAutoExecuteWithoutApproval).apply()
                                                    startStopMessage = "تم التبديل إلى Real بأمان. تم إيقاف جلسة التداول للحسابين وحفظ التقدم؛ أعد التشغيل يدويًا بعد المراجعة."
                                                }.onFailure { startStopMessage = "فشل تبديل الحساب؛ ظل الحساب السابق محددًا: ${it.message ?: "خطأ اتصال"}" }
                                                liveBusy = false
                                            }
                                        },
                                        enabled = serverConnected && backendApiToken.isNotBlank() && !liveBusy,
                                        label = { Text("Real") }, modifier = Modifier.weight(1f)
                                    )
                                }
                                Text(
                                    if (liveAccountMode == "real") "بيانات الحساب الحقيقي للعرض والمتابعة فقط حتى اجتياز بوابات الأمان."
                                    else "نتائج هذا الحساب تُستخدم في التعلم والتحسين التجريبي.",
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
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
                                                    startStopMessage = "تم إيقاف فتح صفقات جديدة."
                                                }.onFailure { startStopMessage = "تعذر تأكيد الإيقاف: ${it.message ?: "خطأ اتصال"}" }
                                                liveBusy = false
                                            }
                                        } else {
                                            if (liveAccountMode == "real") showLiveActivationConfirm = true
                                            else showLiveTradingSettings = true
                                            if (!serverConnected) serverProbeTrigger++
                                        }
                                    },
                                    modifier = Modifier.fillMaxWidth().height(56.dp),
                                    shape = RoundedCornerShape(17.dp),
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = if (liveArmed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary
                                    )
                                ) {
                                    Text(
                                        if (liveArmed) "إيقاف التشغيل" else if (liveAccountMode == "demo") "بدء التعلم على Demo" else "إعداد تشغيل Real",
                                        fontWeight = FontWeight.Bold
                                    )
                                }
                                if (startStopMessage.isNotBlank()) {
                                    Text(startStopMessage, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                            UiMetricCard("الخادم", if (serverConnected) "متصل" else "غير متصل",
                                serverLatencyMs?.let { "${it} ms • ${serverLastCheck.ifBlank { "—" }}" }
                                    ?: serverLastCheck.takeIf { it.isNotBlank() }?.let { "آخر فحص $it" } ?: "لم يُفحص",
                                if (serverConnected) Color(0xFF35DDA8) else Color(0xFFFF7187), Modifier.weight(1f))
                            val registeredEngineCount = statsRuntime?.optJSONArray("active_eight_engines")?.length()
                            UiMetricCard("المحركات", "${registeredEngineCount?.toString() ?: "—"}/8",
                                if (registeredEngineCount == null) "لم يتم فحص الحالة" else "مسجلة على الخادم",
                                Color(0xFF9DADFF), Modifier.weight(1f))
                        }
                        OperationalPipelineCard(
                            serverConnected = serverConnected,
                            brokerConnected = exnessDataConnected,
                            engineCount = statsRuntime?.optJSONArray("active_eight_engines")?.length(),
                            strategyCount = strategyConfig?.optJSONObject("strategies")?.length(),
                            analysisReady = latestAnalysisEvent != null,
                            accountMode = liveAccountMode,
                            liveArmed = liveArmed,
                            onOpenPerformance = { activeScreen = "stats" },
                            onOpenTrades = { activeScreen = "trades" }
                        )
                        Surface(
                            modifier = Modifier.fillMaxWidth(),
                            shape = RoundedCornerShape(20.dp),
                            color = Color(0xFF0B1B29),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF1D4051))
                        ) {
                            Row(
                                Modifier.padding(15.dp),
                                verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(11.dp)
                            ) {
                                Surface(shape = RoundedCornerShape(13.dp), color = Color(0xFF123B37)) {
                                    Icon(Icons.Filled.AutoAwesome, contentDescription = null,
                                        tint = Color(0xFF63E7BD), modifier = Modifier.padding(10.dp).size(21.dp))
                                }
                                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                    Text("آخر تحليل مسجل", fontWeight = FontWeight.Bold,
                                        color = Color(0xFFEAF3F7), style = MaterialTheme.typography.titleSmall)
                                    Text(
                                        latestAnalysisSummary.ifBlank { "لا توجد نتيجة تحليل مسجلة حتى الآن." }.take(180),
                                        color = Color(0xFF9BB2C1), style = MaterialTheme.typography.bodySmall,
                                        maxLines = 3, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis
                                    )
                                    Text(
                                        "$latestAnalysisSourceLabel • " + (latestAnalysisEvent?.optString("occurred_at")?.takeIf { it.isNotBlank() }
                                            ?.let { "آخر حدث: $it" } ?: "بانتظار أول نتيجة تحليل محفوظة"),
                                        color = Color(0xFF7894A8), style = MaterialTheme.typography.labelSmall,
                                        maxLines = 2, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis
                                    )
                                }
                                TextButton(onClick = { activeScreen = "analysis" }) { Text("التفاصيل") }
                            }
                        }
                        Surface(
                            shape = RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Row(Modifier.padding(15.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                    Text("مراقبة الذكاء الاصطناعي", fontWeight = FontWeight.SemiBold)
                                    Text(if (supervisorStatusText.isBlank()) "مراقبة التعلم والخادم" else supervisorStatusText,
                                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2)
                                }
                                TextButton(onClick = { activeScreen = "stats" }) { Text("الأداء") }
                            }
                        }
                    }
                }
                "ai" -> {
                    UiSectionHeading("محادثة الذكاء الاصطناعي", "العقل المحلي أولاً • مزودو AI الاحتياطيون • استشارة بلا صلاحية تداول")
                    val providerStatus = statsProviders?.optJSONObject("providers") ?: JSONObject()
                    Surface(
                        shape = RoundedCornerShape(20.dp),
                        color = Color(0xFF0B1B2B),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF1B4B55)),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                            Text("حالة مزودي الذكاء الاصطناعي", fontWeight = FontWeight.Bold)
                            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                                horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                                listOf("local" to "العقل المحلي", "gemini" to "Gemini", "groq" to "Groq",
                                    "cloudflare" to "Cloudflare", "zai" to "Z.AI",
                                    "freellmapi" to "FreeLLMAPI").forEach { (id, label) ->
                                    val state = providerStatus.optJSONObject(id)
                                    val configured = state?.optBoolean("configured", false) == true
                                    val metrics = state?.optJSONObject("metrics")
                                    val lastStatus = metrics?.optString("last_status", "not_called") ?: "not_called"
                                    val ready = serverConnected && if (id == "local") {
                                        state?.optBoolean("ready", false) == true
                                    } else {
                                        configured && lastStatus == "ok"
                                    }
                                    val statusLabel = when {
                                        !serverConnected -> "الخادم غير متصل"
                                        state == null -> "لم يُفحص"
                                        id == "local" && ready -> "صحة الخادم ناجحة"
                                        id == "local" && state.optBoolean("enabled", false) -> "مفعّل • غير جاهز"
                                        id == "local" -> "غير مفعّل"
                                        !configured -> "غير مُعدّ"
                                        lastStatus == "ok" -> "استجاب آخر مرة"
                                        lastStatus == "not_called" -> "مُعدّ • لم يُختبر"
                                        else -> "آخر محاولة فشلت"
                                    }
                                    val statusColor = when {
                                        ready -> Color(0xFF65E8B9)
                                        !serverConnected -> Color(0xFFB4C2CF)
                                        configured && lastStatus == "not_called" -> Color(0xFFFFD27A)
                                        configured && lastStatus != "not_called" -> Color(0xFFFF8B9A)
                                        else -> Color(0xFFB4C2CF)
                                    }
                                    val latency = metrics?.optLong("last_latency_ms", -1L)?.takeIf { it >= 0L }
                                    Surface(shape = RoundedCornerShape(50),
                                        color = statusColor.copy(alpha = .12f),
                                        border = androidx.compose.foundation.BorderStroke(1.dp, statusColor.copy(alpha = .28f))) {
                                        Text("$label • $statusLabel" + (latency?.let { " • ${it}ms" } ?: ""),
                                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 7.dp),
                                            style = MaterialTheme.typography.labelSmall,
                                            color = statusColor)
                                    }
                                }
                            }
                            Text("اختر مسار الرد", fontWeight = FontWeight.SemiBold)
                            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                                horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                listOf("local" to "محلي", "auto" to "تلقائي", "gemini" to "Gemini",
                                    "groq" to "Groq", "cloudflare" to "Cloudflare", "zai" to "Z.AI",
                                    "freellmapi" to "FreeLLMAPI").forEach { (id, label) ->
                                    val providerConfigured = id in setOf("local", "auto")
                                        || providerStatus.optJSONObject(id)?.optBoolean("configured", false) == true
                                    FilterChip(selected = aiChatProvider == id, onClick = { aiChatProvider = id },
                                        enabled = !aiChatBusy && providerConfigured, label = { Text(label) })
                                }
                            }
                            val localStatus = localAiRuntimeStatus
                            val localHealthLabel = when {
                                !serverConnected -> "الخادم غير متصل"
                                localAiStatusLoading -> "جارٍ الفحص"
                                localStatus == null && adminToken.isBlank() -> "يتطلب رمز الإدارة"
                                localStatus == null -> "لم يصل تقرير الفحص"
                                localStatus.optBoolean("ready", false) -> "فحص الصحة ناجح"
                                else -> "غير جاهز"
                            }
                            val internetSearchLabel = when {
                                !serverConnected -> "الخادم غير متصل"
                                localAiStatusLoading -> "جارٍ الفحص"
                                localStatus == null && adminToken.isBlank() -> "يتطلب رمز الإدارة"
                                localStatus == null -> "لم يصل تقرير الفحص"
                                localStatus.optString("internet_search_status") == "available" -> "متاح"
                                localStatus.optString("internet_search_status") == "unavailable" -> "غير متاح"
                                else -> "لم يُتحقق"
                            }
                            val internetCheckedAt = localStatus?.optLong("internet_search_checked_at", 0L)?.takeIf { it > 0L }
                                ?.let { java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.getDefault()).format(java.util.Date(it * 1000L)) }
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                UiMetricCard("llama.cpp", localHealthLabel,
                                    when {
                                        localStatus == null -> "لا يوجد تقرير فحص"
                                        localStatus.optBoolean("memory_guard_passed", false) -> "حاجز الذاكرة اجتاز"
                                        else -> "حاجز الذاكرة لم يجتز"
                                    },
                                    if (serverConnected && localStatus?.optBoolean("ready", false) == true) Color(0xFF42DDAA) else Color(0xFFFFC36B),
                                    Modifier.weight(1f))
                                UiMetricCard("بحث الإنترنت", internetSearchLabel,
                                    internetCheckedAt?.let { "DuckDuckGo • $it" } ?: "DuckDuckGo • غير مفحوص",
                                    if (serverConnected && localStatus?.optString("internet_search_status") == "available") Color(0xFF42DDAA) else Color(0xFFFFC36B),
                                    Modifier.weight(1f))
                            }
                            Text("حالة llama.cpp هنا هي فحص صحة الخادم وليست اختبار توليد نص. اختبار الإنترنت يفحص نقطة DuckDuckGo الفعلية. التلقائي يستخدم التوجيه المتاح ثم يحاول المحلي عند تعذر المزودين. لا يستطيع أي مزود تنفيذ صفقة أو تغيير إعدادات.",
                                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                    Surface(shape = RoundedCornerShape(20.dp), color = Color(0xFF081522),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)),
                        modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            if (aiChatMessages.isEmpty()) {
                                Text("ابدأ بسؤال عن حالة المحركات أو نتائج Demo أو تفسير إشارة. لن تُرسل بيانات اعتماد Exness إلى المحادثة.",
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else {
                                aiChatMessages.takeLast(16).forEach { (role, message) ->
                                    Surface(shape = RoundedCornerShape(14.dp),
                                        color = if (role == "user") Color(0xFF123A37) else Color(0xFF14283A),
                                        modifier = Modifier.fillMaxWidth()) {
                                        Column(Modifier.padding(11.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                            Text(if (role == "user") "أنت" else "الذكاء الاصطناعي",
                                                style = MaterialTheme.typography.labelSmall,
                                                color = if (role == "user") Color(0xFF6AE7BD) else Color(0xFF82C7FF))
                                            SelectionContainer {
                                                Text(message, style = MaterialTheme.typography.bodyMedium,
                                                    color = Color(0xFFE7F1F7))
                                            }
                                        }
                                    }
                                }
                            }
                            OutlinedTextField(
                                value = aiChatInput,
                                onValueChange = { aiChatInput = it.take(4000) },
                                modifier = Modifier.fillMaxWidth(),
                                enabled = !aiChatBusy,
                                label = { Text("اكتب رسالتك") },
                                placeholder = { Text("مثال: راجع أداء المحركات الثمانية من بيانات Demo…") },
                                minLines = 2,
                                maxLines = 5
                            )
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Button(
                                    enabled = !aiChatBusy && aiChatInput.isNotBlank() && adminToken.isNotBlank() && serverConnected,
                                    onClick = {
                                        val prompt = aiChatInput.trim()
                                        val nextMessages = aiChatMessages + ("user" to prompt)
                                        aiChatMessages = nextMessages
                                        aiChatInput = ""
                                        aiChatBusy = true
                                        aiChatStatus = "جارٍ إرسال الرسالة إلى ${aiChatProvider}…"
                                        scope.launch {
                                            val payload = JSONArray().apply {
                                                nextMessages.takeLast(14).forEach { (role, message) ->
                                                    put(JSONObject().put("role", role).put("content", message))
                                                }
                                            }
                                            val result = withContext(Dispatchers.IO) {
                                                runCatching { TradeApiClient.chatWithAI(baseUrl, adminToken, aiChatProvider, payload) }
                                            }
                                            result.onSuccess { response ->
                                                val reply = response.optString("reply").ifBlank { "لم يصل نص رد من المزود." }
                                                aiChatMessages = aiChatMessages + ("assistant" to reply)
                                                val provider = response.optString("provider", aiChatProvider)
                                                val model = response.optString("model")
                                                aiChatStatus = "ردّ: $provider" + if (model.isNotBlank()) " • $model" else ""
                                            }.onFailure { error ->
                                                aiChatStatus = "فشل الرد: ${error.message ?: "خطأ اتصال"}"
                                            }
                                            aiChatBusy = false
                                        }
                                    },
                                    modifier = Modifier.weight(1f)
                                ) {
                                    if (aiChatBusy) CircularProgressIndicator(Modifier.size(17.dp), strokeWidth = 2.dp)
                                    else Text("إرسال")
                                }
                                OutlinedButton(enabled = !aiChatBusy, onClick = {
                                    aiChatMessages = emptyList()
                                    aiChatStatus = "تم مسح المحادثة من الشاشة فقط."
                                }) { Text("محادثة جديدة") }
                            }
                            Text(aiChatStatus, style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
                "trades" -> {
                    val filteredJournal = liveJournalItems.filter { item ->
                        val key = item.optString("idempotency_key")
                        val account = if (key.startsWith("real:")) "real" else if (key.startsWith("demo:")) "demo" else ""
                        account.isBlank() || account == historyAccountMode
                    }
                    val filteredBrokerDeals = brokerDealItems.filter { event ->
                        event.optString("account_mode", historyAccountMode).lowercase() == historyAccountMode
                    }
                    val selectedAccountSnapshot = if (historyAccountMode == "real") realAccountSnapshot else demoAccountSnapshot
                    val selectedAccountSnapshotUpdatedAt = if (historyAccountMode == "real") realAccountSnapshotUpdatedAt else demoAccountSnapshotUpdatedAt
                    val selectedOpenPositions = selectedAccountSnapshot?.optJSONArray("open_positions")
                    UiSectionHeading("الصفقات", "سجل مختصر ومنفصل لكل حساب")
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
                    Surface(
                        shape = RoundedCornerShape(20.dp),
                        color = Color(0xFF0B1B2B),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF1B4B55)),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                            Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                Text("المراكز المفتوحة لدى Exness", fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                                Text(
                                    selectedOpenPositions?.length()?.toString() ?: "—",
                                    color = Color(0xFF62E6B9), fontWeight = FontWeight.Bold
                                )
                            }
                            Text(
                                "الحساب ${historyAccountMode.uppercase()} • آخر لقطة ناجحة: ${selectedAccountSnapshotUpdatedAt.ifBlank { "لم تُحمّل بعد" }}",
                                style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                            when {
                                selectedAccountSnapshot == null ->
                                    Text("لم يتم تحميل لقطة الحساب بعد.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                !selectedAccountSnapshot.optBoolean("configured", false) ->
                                    Text("ملف Exness ${historyAccountMode.uppercase()} غير مهيأ.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                !selectedAccountSnapshot.optBoolean("connection_verified", false) ->
                                    Text("لم يؤكد Exness اتصال هذا الحساب؛ لا يمكن عرض مراكز موثوقة.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                selectedOpenPositions == null ->
                                    Text("لم تُرجع لقطة الحساب قائمة مراكز صالحة.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                selectedOpenPositions.length() == 0 ->
                                    Text("لا توجد مراكز مفتوحة حاليًا في هذا الحساب.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                else -> {
                                    for (index in 0 until selectedOpenPositions.length()) {
                                        val position = selectedOpenPositions.optJSONObject(index) ?: continue
                                        val direction = when (position.optString("direction").uppercase()) {
                                            "BUY", "LONG" -> "شراء"
                                            "SELL", "SHORT" -> "بيع"
                                            else -> position.optString("direction", "—")
                                        }
                                        Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                            Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                                Text("${position.optString("instrument", "—")} • $direction",
                                                    fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                                                Text(position.optString("volume", "—"), color = Color(0xFF62E6B9),
                                                    style = MaterialTheme.typography.labelMedium)
                                            }
                                            Text(
                                                "سعر الفتح: ${position.optString("open_price", "—")} • العمولة: ${position.optString("commission", "—")} • السواب: ${position.optString("swap", "—")}",
                                                style = MaterialTheme.typography.labelSmall,
                                                color = MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                            Text("معرّف المركز: ${position.optString("position_id", "—")} • ${position.optString("create_time", "—")}",
                                                style = MaterialTheme.typography.labelSmall, color = Color(0xFF7894A8))
                                        }
                                        if (index < selectedOpenPositions.length() - 1) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                                    }
                                }
                            }
                            Text("البيانات للقراءة فقط. لا يتم تقدير الربح العائم إذا لم يقدمه مصدر Exness.",
                                style = MaterialTheme.typography.labelSmall, color = Color(0xFF8FAABD))
                        }
                    }
                    Surface(shape = RoundedCornerShape(22.dp), color = Color(0xFF0B1B2B),
                        border = androidx.compose.foundation.BorderStroke(1.dp, if (pendingTradeCandidate != null) Color(0xFFFFC36B) else Color(0xFF173F55)),
                        modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text("تذكرة الصفقة والموافقة", fontWeight = FontWeight.Bold)
                                    Text(pendingTradeMessage, style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                                if (tradeDecisionBusy) CircularProgressIndicator(modifier = Modifier.size(22.dp), strokeWidth = 2.dp)
                            }
                            val candidate = pendingTradeCandidate
                            if (candidate == null) {
                                Text("عند ظهور فرصة مؤهلة ستظهر هنا تفاصيل الدخول ووقف الخسارة والهدف، مع زري الموافقة والرفض.",
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else {
                                val candidateMode = candidate.optString("account_mode").lowercase()
                                val approvalDisabledReason = when {
                                    candidateMode !in setOf("demo", "real") -> "لا يمكن تحديد حساب الفرصة؛ الموافقة متوقفة لحمايتك."
                                    candidateMode != liveAccountMode -> "الفرصة تخص ${candidateMode.uppercase()} بينما الحساب المحدد ${liveAccountMode.uppercase()}. بدّل الحساب صراحةً قبل القرار."
                                    liveResearchOnly -> "المحرك في وضع البحث فقط؛ لا توجد موافقات أو أوامر تداول. السبب: ${liveExecutionBlocker.ifBlank { "بوابة التنفيذ غير مستوفاة" }}"
                                    !liveArmed -> "المحرك غير مفعّل؛ لا يمكن الموافقة على فرصة غير مسموح بها من الخادم."
                                    !serverConnected -> "الموافقة متوقفة لأن الخادم غير متصل."
                                    backendApiToken.isBlank() -> "أدخل TSL_API_TOKEN في إعدادات الاتصال."
                                    liveConfirmToken.length < 32 -> "أدخل رمز تأكيد التداول لتمكين الموافقة."
                                    else -> ""
                                }
                                val entry = candidate.optString("entry", "—")
                                val stop = candidate.optString("stop_loss", "—")
                                val target = candidate.optString("take_profit", "—")
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    UiMetricCard("الحساب", if (candidateMode in setOf("demo", "real")) candidateMode.uppercase() else "غير محدد", "Exness", if (candidateMode == "real") Color(0xFFFFC36B) else Color(0xFF6BBEFF), Modifier.weight(1f))
                                    UiMetricCard("الاتجاه", candidate.optString("side", "—").uppercase(), candidate.optString("timeframe", "—"), Color(0xFF42DDAA), Modifier.weight(1f))
                                    UiMetricCard("قوة الإشارة", "${candidate.optInt("score", 0)}/100", "تقييم المحرك", Color(0xFF9DADFF), Modifier.weight(1f))
                                }
                                Text("الأداة: ${candidate.optString("instrument", "—")} • الحجم: ${candidate.optString("volume", "—")}",
                                    style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold)
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    UiMetricCard("الدخول", entry, "سعر الإشارة", Color(0xFF6BBEFF), Modifier.weight(1f))
                                    UiMetricCard("وقف الخسارة", stop, "SL", Color(0xFFFF8B9A), Modifier.weight(1f))
                                    UiMetricCard("الهدف", target, "TP", Color(0xFF42DDAA), Modifier.weight(1f))
                                }
                                Text("تنتهي صلاحية الفرصة: ${candidate.optString("expires_at", "حسب الخادم")}. سيعيد الخادم فحص الشمعة والسعر والحماية قبل التنفيذ.",
                                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Button(enabled = !tradeDecisionBusy && approvalDisabledReason.isBlank(),
                                        onClick = {
                                            approvalCandidate = candidate
                                            showCandidateApprovalConfirm = true
                                        }, modifier = Modifier.weight(1f)) { Text("مراجعة ثم موافقة") }
                                    OutlinedButton(enabled = !tradeDecisionBusy && candidateMode in setOf("demo", "real") && candidateMode == liveAccountMode && serverConnected && backendApiToken.isNotBlank(),
                                        onClick = {
                                            tradeDecisionBusy = true
                                            scope.launch {
                                                val result = withContext(Dispatchers.IO) { runCatching {
                                                    TradeApiClient.setApiToken(backendApiToken)
                                                    TradeApiClient.autoLiveReject(baseUrl, candidate.optString("candidate_id"), candidate.optString("account_mode"))
                                                } }
                                                result.onSuccess {
                                                    pendingTradeCandidate = null
                                                    pendingTradeMessage = "تم رفض الفرصة؛ لم يتم إرسال أمر."
                                                }.onFailure { pendingTradeMessage = "تعذر رفض الفرصة: ${it.message}" }
                                                tradeDecisionBusy = false
                                            }
                                        }, modifier = Modifier.weight(1f)) { Text("رفض الفرصة") }
                                }
                                if (approvalDisabledReason.isNotBlank()) {
                                    Text(approvalDisabledReason, style = MaterialTheme.typography.bodySmall, color = Color(0xFFFFC36B))
                                    if (approvalDisabledReason.contains("TSL_API_TOKEN") || approvalDisabledReason.contains("رمز تأكيد")) {
                                        TextButton(onClick = { if (approvalDisabledReason.contains("TSL_API_TOKEN")) showAccountSettings = true else showLiveTradingSettings = true }) { Text("فتح مكان إدخال الرمز المطلوب") }
                                    }
                                }
                            }
                        }
                    }
                    val closedExnessDeals = filteredBrokerDeals.count { event ->
                        val deal = event.optJSONObject("deal") ?: event
                        deal.optString("type").equals("close", ignoreCase = true)
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                        UiMetricCard("طلبات التطبيق", filteredJournal.size.toString(), "سجل الطلبات", Color(0xFF6BBEFF), Modifier.weight(1f))
                        UiMetricCard("أحداث الوسيط", filteredBrokerDeals.size.toString(), "سجل Exness", Color(0xFF42DDAA), Modifier.weight(1f))
                        UiMetricCard("إغلاقات", closedExnessDeals.toString(), "أحداث close", Color(0xFFFFC36B), Modifier.weight(1f))
                    }
                    Text("عدد الإغلاقات المرصودة لا يمثل صافي الربح؛ تفاصيل التكلفة والعملة ومطابقة الصفقة ما زالت قيد التحقق.",
                        style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    val confirmedRequests = filteredJournal.count {
                        it.optString("status").lowercase() in setOf("confirmed", "closed")
                    }
                    val rejectedRequests = filteredJournal.count {
                        it.optString("status").lowercase() in setOf("failed", "rejected")
                    }
                    val pendingRequests = filteredJournal.count {
                        it.optString("status").lowercase() in setOf("pending", "reserved", "submitted", "accepted")
                    }
                    Surface(
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(18.dp),
                        color = Color(0xFF0B1B29),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF1B4051))
                    ) {
                        Column(Modifier.padding(13.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                            Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                Text("ملخص حالة الطلبات", fontWeight = FontWeight.Bold,
                                    color = Color(0xFFEAF3F7), modifier = Modifier.weight(1f))
                                Text(historyAccountMode.uppercase(),
                                    color = if (historyAccountMode == "real") Color(0xFFFFC36B) else Color(0xFF75C7FF),
                                    style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold)
                            }
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                                UiMetricCard("مؤكدة", confirmedRequests.toString(), "بحسب سجل التطبيق",
                                    Color(0xFF55E7B5), Modifier.weight(1f))
                                UiMetricCard("مرفوضة", rejectedRequests.toString(), "فشل أو رفض",
                                    Color(0xFFFF8B9A), Modifier.weight(1f))
                                UiMetricCard("معلّقة", pendingRequests.toString(), "بانتظار الحالة",
                                    Color(0xFFFFC36B), Modifier.weight(1f))
                            }
                            Text("الأرقام تلخص حالات طلبات التطبيق لهذا الحساب، ولا تعتبر تأكيدًا لصفقات الوسيط إلا عند ظهورها في سجل Exness.",
                                style = MaterialTheme.typography.labelSmall, color = Color(0xFF8FAABD))
                        }
                    }
                    var showTradeHistoryDetails by remember { mutableStateOf(false) }
                    OutlinedButton(onClick = { showTradeHistoryDetails = !showTradeHistoryDetails },
                        modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(14.dp)) {
                        Text(if (showTradeHistoryDetails) "إخفاء السجلات" else "عرض سجل التنفيذ وExness")
                    }
                    if (showTradeHistoryDetails) {
                    Surface(shape = RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)),
                        modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            Text("سجل التنفيذ", fontWeight = FontWeight.Bold)
                            if (filteredJournal.isEmpty()) {
                                Text(liveJournalMessage.ifBlank { "لا توجد صفقات مسجلة بعد." },
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else filteredJournal.take(30).forEach { item ->
                                val status = item.optString("status", "pending").lowercase()
                                val statusLabel = when (status) {
                                    "confirmed", "closed" -> "مكتملة"
                                    "failed", "rejected" -> "مرفوضة"
                                    "pending", "reserved" -> "قيد التنفيذ"
                                    else -> "تم الاستلام"
                                }
                                Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                        Text("${item.optString("instrument", "—")} • ${item.optString("side", "—").uppercase()}",
                                            fontWeight = FontWeight.SemiBold)
                                        Text(item.optString("timeframe", item.optString("time_frame", "—")) + " • " +
                                            item.optString("volume", "—"), style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    Text(statusLabel, style = MaterialTheme.typography.labelSmall,
                                        color = if (status == "confirmed" || status == "closed") Color(0xFF55E7B5)
                                        else if (status == "failed" || status == "rejected") Color(0xFFFF8B9A)
                                        else Color(0xFFFFD27A))
                                }
                                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                            }
                        }
                    }
                    Surface(shape = RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)),
                        modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                            Text("سجل Exness", fontWeight = FontWeight.Bold)
                            if (filteredBrokerDeals.isEmpty()) {
                                Text(brokerDealsMessage.ifBlank { "لا توجد صفقات تاريخية متاحة لهذا الحساب." },
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else filteredBrokerDeals.take(40).forEach { event ->
                                val deal = event.optJSONObject("deal") ?: JSONObject()
                                val profit = deal.optJSONObject("profit")
                                val profitText = if (profit != null) "${profit.optString("amount", "—")} ${profit.optString("currency", "")}".trim() else "—"
                                Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                        Text("${deal.optString("instrument", "حركة حساب")} • ${deal.optString("direction", deal.optString("type", "—")).uppercase()}",
                                            fontWeight = FontWeight.SemiBold)
                                        Text(event.optString("event_time", "—") + " • " + deal.optString("volume", "—"),
                                            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    Text(profitText, style = MaterialTheme.typography.labelMedium,
                                        color = if ((profit?.optDouble("amount") ?: 0.0) >= 0) Color(0xFF55E7B5) else Color(0xFFFF8B9A))
                                }
                                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                            }
                        }
                    }
                    }
                }
                "stats" -> {
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.fillMaxWidth()) {
                        val headline = statsForecast?.optJSONObject("metrics")
                        val engines = statsRuntime?.optJSONArray("active_eight_engines")
                        val providerNames = listOf("gemini", "groq", "cloudflare", "zai", "freellmapi")
                        val statsProviderRows = statsProviders?.optJSONObject("providers") ?: JSONObject()
                        val configuredProviders = providerNames.count { statsProviderRows.optJSONObject(it)?.optBoolean("configured", false) == true }
                        UiSectionHeading("الأداء والتعلّم", "متابعة تلقائية مختصرة للمحركات والاستراتيجيات ومزودي AI")
                        centralControllerStatus?.let { controller ->
                            val engineBlock = controller.optJSONObject("engines") ?: JSONObject()
                            val strategyBlock = controller.optJSONObject("strategies") ?: JSONObject()
                            val forward = controller.optJSONObject("forward_engine_evidence") ?: JSONObject()
                            Card(modifier = Modifier.fillMaxWidth(),
                                colors = CardDefaults.cardColors(containerColor = Color(0xFF0B1B2B)),
                                border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF245344))) {
                                Column(Modifier.padding(13.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                    Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                        Text("المنسّق المركزي للذكاء الاصطناعي", fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                                        Text(if (controller.optString("status") == "active_read_only_coordinator") "متصل بالبيانات" else "تحقق مطلوب",
                                            color = if (controller.optString("status") == "active_read_only_coordinator") Color(0xFF65DDB0) else Color(0xFFFFC36B),
                                            style = MaterialTheme.typography.labelSmall)
                                    }
                                    Text("إشراف " + controller.optInt("engine_count") + " محركات و" + controller.optInt("strategy_count") + " استراتيجيات • إصدارات المحركات " + engineBlock.optInt("revision") + " والاستراتيجيات " + strategyBlock.optInt("revision"), style = MaterialTheme.typography.bodySmall)
                                    Text("توقعات Demo المحسومة: " + forward.optInt("records_scanned") + " • موافقات التعلم المعلقة: " + controller.optInt("pending_approval_count"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    Text("التعلم من Demo فقط • لا تغييرات تلقائية • لا تنفيذ أوامر • Real معطل", style = MaterialTheme.typography.labelSmall, color = Color(0xFF65DDB0))
                                }
                            }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(onClick = { activeScreen = "analysis" }, modifier = Modifier.weight(1f)) {
                                Icon(Icons.Filled.QueryStats, contentDescription = null)
                                Spacer(Modifier.width(5.dp))
                                Text("سجل التحليل")
                            }
                            OutlinedButton(onClick = { activeScreen = "notifications" }, modifier = Modifier.weight(1f)) {
                                Icon(Icons.Filled.Notifications, contentDescription = null)
                                Spacer(Modifier.width(5.dp))
                                Text("الموافقات • ${learningProposalItems.length()}")
                            }
                        }
                        HistorySyncControlsCard(
                            demoStatus = demoHistoryStatusText,
                            realStatus = realHistoryStatusText,
                            demoBusy = demoHistoryBusy,
                            realBusy = realHistoryBusy,
                            enabled = serverConnected && adminToken.isNotBlank(),
                            onSyncDemo = {
                                val syncGeneration = historyStatusGeneration + 1
                                historyStatusGeneration = syncGeneration
                                demoHistoryBusy = true
                                scope.launch {
                                    try {
                                        val synced = withContext(Dispatchers.IO) {
                                            runCatching { TradeApiClient.syncDemoHistory(baseUrl, adminToken) }
                                        }
                                        if (syncGeneration == historyStatusGeneration) synced.onSuccess { snapshot ->
                                            demoHistorySnapshot = snapshot
                                            demoHistoryStatusText = localizedHistoryStatus(
                                                "demo", snapshot.optString("status"),
                                                pages = snapshot.optInt("pages_read", 0),
                                                items = snapshot.optInt("items_scanned", 0),
                                                outcomesImported = snapshot.optInt("outcomes_imported", 0),
                                                outcomesSkipped = snapshot.optInt("outcomes_skipped", 0),
                                                dealsStored = snapshot.optInt("items_total", 0),
                                            )
                                        }.onFailure {
                                            if (syncGeneration == historyStatusGeneration) {
                                                demoHistoryStatusText = localizedHistoryFailure("demo")
                                            }
                                        }
                                    } finally {
                                        demoHistoryBusy = false
                                    }
                                }
                            },
                            onSyncReal = {
                                val syncGeneration = historyStatusGeneration + 1
                                historyStatusGeneration = syncGeneration
                                realHistoryBusy = true
                                scope.launch {
                                    try {
                                        val synced = withContext(Dispatchers.IO) {
                                            runCatching { TradeApiClient.syncRealHistory(baseUrl, adminToken) }
                                        }
                                        if (syncGeneration == historyStatusGeneration) synced.onSuccess { snapshot ->
                                            realHistorySnapshot = snapshot
                                            realHistoryStatusText = localizedHistoryStatus(
                                                "real", snapshot.optString("status"),
                                                pages = snapshot.optInt("pages_read", 0),
                                                items = snapshot.optInt("items_scanned", 0),
                                                outcomesImported = snapshot.optInt("outcomes_imported", 0),
                                                outcomesSkipped = snapshot.optInt("outcomes_skipped", 0),
                                                dealsStored = snapshot.optInt("items_total", 0),
                                            )
                                        }.onFailure {
                                            if (syncGeneration == historyStatusGeneration) {
                                                realHistoryStatusText = localizedHistoryFailure("real")
                                            }
                                        }
                                    } finally {
                                        realHistoryBusy = false
                                    }
                                }
                            },
                        )
                        Surface(
                            shape = RoundedCornerShape(20.dp),
                            color = Color(0xFF0B1B2B),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF1B4B55)),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text("الإدارة التلقائية للمحركات والاستراتيجيات", fontWeight = FontWeight.Bold)
                                Text(
                                    "محرك التعلّم يراجع نتائج Demo والتوقعات المحسومة ويقترح التغييرات المؤهلة. لا توجد منزلقات أو تعديلات يدوية هنا؛ كل تغيير محفوظ ينتظر موافقتك أولاً.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    UiMetricCard("المحركات", "${engines?.length() ?: 0}/8", "شرط اكتمال التحليل", Color(0xFF6BBEFF), Modifier.weight(1f))
                                    UiMetricCard("الاستراتيجيات", "${strategyConfig?.optJSONObject("strategies")?.length() ?: 0}/6", "إدارة بالتعلّم", Color(0xFF42DDAA), Modifier.weight(1f))
                                }
                                Text("إصدار المحركات: ${engineConfig?.optInt("revision", 0) ?: "—"} • إصدار الاستراتيجيات: ${strategyConfig?.optInt("revision", 0) ?: "—"}",
                                    style = MaterialTheme.typography.labelSmall, color = Color(0xFF9CB5C4))
                                Text(strategyConfigStatus, style = MaterialTheme.typography.labelSmall,
                                    color = if (strategyConfigStatus.startsWith("تعذر")) Color(0xFFFFC36B) else Color(0xFF9CB5C4))
                                Text(engineConfigStatus, style = MaterialTheme.typography.labelSmall,
                                    color = if (engineConfigStatus.startsWith("تعذر")) Color(0xFFFFC36B) else Color(0xFF9CB5C4))
                                OutlinedButton(onClick = { activeScreen = "notifications" }, modifier = Modifier.fillMaxWidth()) {
                                    Text("مراجعة مقترحات التعديل والموافقة عليها")
                                }
                            }
                        }
                        run {
                            val optimizerEnvelope = researchEvidence?.optJSONObject("reports")?.optJSONObject("strategy_parameter_optimizer")
                            val optimizerStatus = optimizerEnvelope?.optString("status", "not_provided") ?: "not_provided"
                            val optimizerReport = optimizerEnvelope?.optJSONObject("summary")
                            Surface(shape = RoundedCornerShape(18.dp), color = Color(0xFF0B1B2B),
                                border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF1B4B55)),
                                modifier = Modifier.fillMaxWidth()) {
                                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                    Text("محرك تحسين إعدادات الاستراتيجيات", fontWeight = FontWeight.Bold)
                                    Text(
                                        when (optimizerStatus) {
                                            "available" -> "وصل تقرير البحث المنفصل. راجع نتائج الاختبار قبل أي اعتماد."
                                            "invalid" -> "آخر تقرير بحث غير صالح؛ لم يتم استخدامه."
                                            else -> "لم يصل تقرير تحسين المعلمات من عامل البحث بعد."
                                        },
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    if (optimizerReport != null) {
                                        Text("الحالة: " + optimizerReport.optString("status", "غير محدد") +
                                            " • تغييرات اجتازت اختبار البحث: " +
                                            (optimizerReport.optJSONArray("changes")?.let { rows ->
                                                (0 until rows.length()).count { rows.optJSONObject(it)?.optString("status") == "candidate_passed_holdout_research_only" }
                                            } ?: 0),
                                            style = MaterialTheme.typography.bodySmall)
                                        val changes = optimizerReport.optJSONArray("changes") ?: JSONArray()
                                        for (j in 0 until minOf(changes.length(), 6)) {
                                            val item = changes.optJSONObject(j) ?: continue
                                            Text(item.optString("strategy_key") + " • قوة الإشارة: " +
                                                item.optInt("current_minimum_strength", 0) + " ← " +
                                                item.optInt("candidate_minimum_strength", 0) + " • " +
                                                item.optString("status"),
                                                style = MaterialTheme.typography.labelSmall)
                                        }
                                        Text("النتيجة بحثية فقط: مصدر الشموع وتكلفة التداول غير مثبتين من Exness، ولذلك الاعتماد معطّل.",
                                            style = MaterialTheme.typography.labelSmall, color = Color(0xFFFFC36B))
                                    } else {
                                        Text("عند رفع تقرير عامل البحث سيظهر هنا. لا تُعرض إعدادات على أنها الأفضل دون اختبار زمني وتكاليف موثقة.",
                                            style = MaterialTheme.typography.labelSmall, color = Color(0xFFFFC36B))
                                    }
                                }
                            }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            val accuracy = headline?.optDouble("directional_accuracy_pct", Double.NaN)
                            val accuracyAccent = if (accuracy == null || !accuracy.isFinite()) Color(0xFF6BBEFF)
                                else if (accuracy >= 50.0) Color(0xFF42DDAA) else Color(0xFFFF7187)
                            val engineCount = engines?.length() ?: 0
                            val engineAccent = if (engineCount == 8) Color(0xFF42DDAA) else Color(0xFFFFB86B)
                            val totalForecastSamples = headline?.optInt("samples", 0) ?: 0
                            val directionalForecastSamples = headline?.optInt("directional_samples", 0) ?: 0
                            UiMetricCard("دقة الاتجاه", if (accuracy != null && accuracy.isFinite()) "${"%.1f".format(accuracy)}%" else "—",
                                "$directionalForecastSamples عينة اتجاهية من $totalForecastSamples", accuracyAccent, Modifier.weight(1f),
                                progress = accuracy?.takeIf { it.isFinite() }?.toFloat()?.div(100f))
                            UiMetricCard("المحركات", "$engineCount/8",
                                "جاهزية المجموعة", engineAccent, Modifier.weight(1f),
                                progress = engineCount / 8f)
                        }
                        val unverifiedForecasts = statsForecast?.optInt("unverified_legacy_observations", 0) ?: 0
                        if (unverifiedForecasts > 0) {
                            Text(
                                "تم الاحتفاظ بـ $unverifiedForecasts سجل توقع تاريخي غير موثق اكتمال المحركات الثمانية؛ لا يدخل في التعلم أو ترتيب المحركات.",
                                style = MaterialTheme.typography.labelSmall,
                                color = Color(0xFFFFC36B)
                            )
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            UiMetricCard("مزودو AI", "$configuredProviders/5",
                                "مهيأون", Color(0xFF6BBEFF), Modifier.weight(1f),
                                progress = configuredProviders / 5f)
                            UiMetricCard("توقعات معلقة", (statsForecast?.optInt("pending_observations", 0) ?: 0).toString(),
                                "تنتظر التحقق", Color(0xFFFFC36B), Modifier.weight(1f))
                        }
                        Surface(
                            shape = RoundedCornerShape(22.dp), color = Color(0xFF0B1B2B),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF1B4B55)),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                UiSectionHeading("حالة التشغيل المباشرة", "المحركات • الاستراتيجيات • مزودو AI • مسار الصفقة")
                                val expectedEngines = listOf(
                                    "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
                                    "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m"
                                )
                                val activeEngineNames = (0 until (engines?.length() ?: 0)).mapNotNull { index ->
                                    val item = engines?.opt(index)
                                    when (item) {
                                        is JSONObject -> item.optString("engine_id").ifBlank { item.optString("name") }.takeIf { it.isNotBlank() }
                                        is String -> item
                                        else -> null
                                    }
                                }.toSet()
                                val engineLeaderboard = statsForecast?.optJSONObject("model_diagnostics")?.optJSONArray("leaderboard") ?: JSONArray()
                                expectedEngines.forEach { engine ->
                                    val isActive = activeEngineNames.any { it.equals(engine, ignoreCase = true) }
                                    val modelRow = (0 until engineLeaderboard.length()).mapNotNull { engineLeaderboard.optJSONObject(it) }
                                        .firstOrNull { it.optString("model").equals(engine, ignoreCase = true) }
                                    val modelMetrics = modelRow?.optJSONObject("metrics")
                                    val engineEvidence = if (modelMetrics != null) {
                                        val accuracy = modelMetrics.optDouble("directional_accuracy_pct", Double.NaN)
                                        val accuracyText = if (accuracy.isFinite()) "${"%.1f".format(accuracy)}%" else "غير متاح"
                                        val directionalSamples = modelMetrics.optInt("directional_samples", 0)
                                        val resolvedSamples = modelMetrics.optInt("samples", 0)
                                        "دقة الاتجاه $accuracyText • $directionalSamples عينة اتجاهية من $resolvedSamples"
                                    } else if (isActive) "بانتظار شموع لاحقة للتحقق" else "غير ظاهر ضمن المجموعة"
                                    val engineError = if (modelMetrics != null) {
                                        "MAE ${modelMetrics.optString("mae", "—")} • sMAPE ${modelMetrics.optString("smape_pct", "—")}%"
                                    } else "لا توجد معايرة أمامية كافية"
                                    Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                        Box(Modifier.size(8.dp).clip(RoundedCornerShape(50)).background(if (isActive) Color(0xFF42DDAA) else Color(0xFFFFB86B)))
                                        Spacer(Modifier.width(9.dp))
                                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(1.dp)) {
                                            Text(engine, style = MaterialTheme.typography.bodySmall, color = Color(0xFFDCE8F0), maxLines = 1)
                                            Text(engineEvidence, style = MaterialTheme.typography.labelSmall, color = Color(0xFF8FAABD), maxLines = 1)
                                            Text(engineError, style = MaterialTheme.typography.labelSmall, color = Color(0xFF8FAABD), maxLines = 1)
                                            if (modelMetrics != null) {
                                                val measuredAccuracy = modelMetrics.optDouble("directional_accuracy_pct", Double.NaN)
                                                if (measuredAccuracy.isFinite()) {
                                                    UiPerformanceBar(
                                                        "دقة الاتجاه المرصودة",
                                                        measuredAccuracy.toFloat(),
                                                        "${"%.1f".format(measuredAccuracy)}%",
                                                        if (measuredAccuracy >= 50.0) Color(0xFF42DDAA) else Color(0xFFFFB86B)
                                                    )
                                                }
                                            }
                                        }
                                        Text(if (isActive) "ضمن المجموعة" else "غير ظاهر",
                                            color = if (isActive) Color(0xFF42DDAA) else Color(0xFFFFB86B),
                                            style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold)
                                    }
                                }
                                Text("معايرة المحركات مبنية على توقعات سُجلت ثم قورنت بشموع لاحقة؛ لا تعني ربحية أو ضمانًا للأداء.", style = MaterialTheme.typography.labelSmall, color = Color(0xFF8FAABD))
                                HorizontalDivider(color = Color(0xFF254457))
                                Text("مزودو الذكاء الاصطناعي", fontWeight = FontWeight.Bold)
                                Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                    providerNames.forEach { provider ->
                                        val providerData = statsProviderRows.optJSONObject(provider) ?: JSONObject()
                                        val ready = providerData.optBoolean("configured", false)
                                        val metrics = providerData.optJSONObject("metrics") ?: JSONObject()
                                        val requests = metrics.optInt("requests", 0)
                                        val successes = metrics.optInt("successes", 0)
                                        val failures = metrics.optInt("failures", 0)
                                        val latency = metrics.optInt("last_latency_ms", -1)
                                        val tokens = metrics.optInt("total_tokens", 0)
                                        Surface(Modifier.width(156.dp), shape = RoundedCornerShape(12.dp),
                                            color = if (ready) Color(0xFF10382F) else Color(0xFF332B25)) {
                                            Column(Modifier.padding(vertical = 8.dp, horizontal = 4.dp),
                                                horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally) {
                                                Text(provider.uppercase(), style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold,
                                                    color = Color(0xFFEAF4F5), maxLines = 1)
                                                Text(if (ready) "مهيأ" else "غير مهيأ",
                                                    style = MaterialTheme.typography.labelSmall,
                                                    color = if (ready) Color(0xFF55E7B5) else Color(0xFFFFC36B))
                                                Text("طلبات $requests • نجاح $successes • فشل $failures",
                                                    style = MaterialTheme.typography.labelSmall, color = Color(0xFFB6CBD8), maxLines = 2)
                                                Text(if (latency >= 0) "آخر زمن $latency ms" else "لم يُسجل طلب بعد",
                                                    style = MaterialTheme.typography.labelSmall, color = Color(0xFF8FAABD), maxLines = 1)
                                                Text("استهلاك $tokens token", style = MaterialTheme.typography.labelSmall,
                                                    color = Color(0xFF8FAABD), maxLines = 1)
                                            }
                                        }
                                    }
                                }
                                Text("مقاييس المزودين تبدأ من آخر تشغيل للخادم؛ لا تعني التهيئة نجاح الطلب. الأسهم والمؤشرات غير المدعومة في Trader API لا تظهر كأدوات قابلة للتداول.", style = MaterialTheme.typography.labelSmall, color = Color(0xFF8FAABD))
                                HorizontalDivider(color = Color(0xFF254457))
                                Text("مسار تحليل وإرسال الصفقة", fontWeight = FontWeight.Bold)
                                val pipelineSteps = listOf(
                                    "اتصال الخادم" to serverConnected,
                                    "المراقبة" to liveArmed,
                                    "فرصة بانتظار القرار" to (pendingTradeCandidate != null),
                                    "سجل تنفيذ محمّل" to liveJournalItems.isNotEmpty()
                                )
                                pipelineSteps.forEach { (label, ready) ->
                                    Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                        Icon(if (ready) Icons.Filled.CheckCircle else Icons.Filled.Refresh, contentDescription = null,
                                            tint = if (ready) Color(0xFF42DDAA) else Color(0xFF8EA4B5), modifier = Modifier.size(16.dp))
                                        Spacer(Modifier.width(8.dp))
                                        Text(label, modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                                        Text(if (ready) "متاح" else "بانتظار البيانات",
                                            style = MaterialTheme.typography.labelSmall,
                                            color = if (ready) Color(0xFF42DDAA) else Color(0xFF9CB1C1))
                                    }
                                }
                                HorizontalDivider(color = Color(0xFF254457))
                                Text("آخر نتيجة تحليل", fontWeight = FontWeight.SemiBold)
                                val latestAnalysisText = (0 until supervisorEvents.length())
                                    .mapNotNull { supervisorEvents.optJSONObject(it) }
                                    .filter { it.optString("event_type") == "analysis" }
                                    .maxByOrNull { it.optString("occurred_at") }
                                    ?.let { event ->
                                        val payload = event.optJSONObject("payload") ?: JSONObject()
                                        val details = payload.optJSONObject("details") ?: JSONObject()
                                        details.optString("summary").ifBlank {
                                            payload.optString("reason").ifBlank {
                                                buildString {
                                                    append(payload.optString("symbol", "—"))
                                                    append(" • ")
                                                    append(payload.optString("timeframe", "—"))
                                                    append(" • ")
                                                    append(payload.optString("direction", "WAIT"))
                                                    if (payload.has("score")) append(" • القوة ${payload.optInt("score")}")
                                                }
                                            }
                                        }
                                    }.orEmpty()
                                Text(latestAnalysisText.take(260).ifBlank { "لا توجد نتيجة تحليل مسجلة بعد." },
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    maxLines = 3)
                                val latestExecutionRequest = liveJournalItems.firstOrNull()
                                Text("سجل إرسال الأوامر: ${liveJournalItems.size} طلب مسجل",
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                if (latestExecutionRequest != null) {
                                    val latestExecutionState = latestExecutionRequest.optString("status")
                                        .ifBlank { latestExecutionRequest.optString("state") }
                                        .ifBlank { "حالة غير محددة" }
                                    Text("آخر حالة تنفيذ مسجلة: $latestExecutionState",
                                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                } else {
                                    Text(liveJournalMessage, style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                                Text("لا يتم اعتبار الصفقة مرسلة إلا بعد تأكيد الخادم والوسيط؛ لا توجد صفقات افتراضية في المؤشرات.",
                                    style = MaterialTheme.typography.labelSmall, color = Color(0xFF8FAABD))
                            }
                        }
                        var showPerformanceDetails by remember { mutableStateOf(true) }
                        OutlinedButton(onClick = { showPerformanceDetails = !showPerformanceDetails },
                            modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(14.dp)) {
                            Text(if (showPerformanceDetails) "إخفاء التفاصيل" else "عرض التفاصيل والتحليلات")
                            Spacer(Modifier.width(6.dp))
                            Text(if (showPerformanceDetails) "⌃" else "⌄")
                        }
                        if (showPerformanceDetails) {
                        Surface(
                            shape = RoundedCornerShape(22.dp), color = Color(0xFF0B1B2B),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Text("التعلّم والتحسين", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                                    Spacer(Modifier.weight(1f))
                                    TextButton(onClick = { statsRefreshTrigger++ }, enabled = !statsLoading) {
                                        Text(if (statsLoading) "جارٍ التحديث" else "تحديث")
                                    }
                                }
                                Text(
                                    if (statsLoading) "جارٍ مزامنة مؤشرات الأداء…"
                                    else if (statsLoadText.startsWith("تعذر")) "تعذر تحديث البيانات"
                                    else "آخر مزامنة: ${java.text.SimpleDateFormat("HH:mm", java.util.Locale.getDefault()).format(java.util.Date())}",
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                                Divider(color = MaterialTheme.colorScheme.outlineVariant)
                                Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f)) {
                                        Text("Demo", fontWeight = FontWeight.SemiBold)
                                        Text("مصدر التعلم الأساسي للنتائج المغلقة", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    Text(
                                        if ((statsStrategies == null || statsStrategies!!.length() == 0)) "تجميع البيانات" else "${statsStrategies?.length() ?: 0} استراتيجية",
                                        color = Color(0xFF55E7B5), style = MaterialTheme.typography.labelMedium
                                    )
                                }
                                Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f)) {
                                        Text("Real", fontWeight = FontWeight.SemiBold)
                                        Text("متابعة مستقلة للنتائج الفعلية دون خلط السجلات", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    Text(
                                        when (realHistorySnapshot?.optString("status")) {
                                            "skipped_no_real_profile" -> "غير مربوط"
                                            null -> "بانتظار المزامنة"
                                            else -> "تمت المزامنة"
                                        },
                                        color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.labelMedium
                                    )
                                }
                                Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f)) {
                                        Text("مراجعة AI", fontWeight = FontWeight.SemiBold)
                                        Text("Gemini • Groq • Cloudflare • Z.AI • FreeLLMAPI", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    Text("$configuredProviders/5", color = Color(0xFF55E7B5), fontWeight = FontWeight.Bold)
                                }
                            }
                        }
                        Surface(
                            shape = RoundedCornerShape(22.dp), color = Color(0xFF0B1B2B),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                                Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f)) {
                                        Text("نتائج الاستراتيجيات", fontWeight = FontWeight.Bold)
                                        Text("الأداء الفعلي لصفقات Demo المغلقة", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                }
                                if (statsStrategies != null && statsStrategies!!.length() > 0) {
                                    for (i in 0 until minOf(statsStrategies!!.length(), 6)) {
                                        val item = statsStrategies!!.optJSONObject(i) ?: continue
                                        Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                                val strategyName = when (item.optString("strategy_key")) {
                                                    "bollinger_rsi_mean_reversion" -> "الارتداد للمتوسط"
                                                    "donchian_atr_breakout" -> "اختراق القنوات"
                                                    "ema_directional_efficiency_trend" -> "اتجاه المتوسطات"
                                                    "liquidity_sweep_reversal" -> "انعكاس السيولة"
                                                    "macd_roc_momentum" -> "زخم السوق"
                                                    "volatility_expansion" -> "اتساع التذبذب"
                                                    else -> "استراتيجية"
                                                }
                                                Text(strategyName, fontWeight = FontWeight.SemiBold)
                                                Text("${item.optInt("closed_demo_trades")} صفقة مغلقة • ${item.optString("status", "بانتظار الدليل")}",
                                                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                                Text("صافي ${item.opt("net_profit")?.toString() ?: "—"} ${item.optString("currency")}",
                                                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                                val segments = item.optJSONArray("by_instrument_timeframe") ?: JSONArray()
                                                for (segmentIndex in 0 until minOf(segments.length(), 3)) {
                                                    val segment = segments.optJSONObject(segmentIndex) ?: continue
                                                    Text("${segment.optString("instrument_timeframe")} • ${segment.optInt("closed_demo_trades")} صفقة • صافي ${segment.opt("net_profit")?.toString() ?: "—"}",
                                                        style = MaterialTheme.typography.labelSmall, color = Color(0xFF8FAABD))
                                                }
                                            }
                                            val raw = item.optDouble("win_rate", 0.0)
                                            val pct = if (raw in 0.0..1.0) raw * 100.0 else raw
                                            Text(if (item.has("win_rate")) "${"%.0f".format(pct)}%" else "—",
                                                color = Color(0xFF55E7B5), fontWeight = FontWeight.Bold)
                                        }
                                        if (i < minOf(statsStrategies!!.length(), 6) - 1) Divider(color = MaterialTheme.colorScheme.outlineVariant)
                                    }
                                } else {
                                    Text("ستظهر النتائج بعد مزامنة صفقات Demo المغلقة والتحقق من تكاليفها.",
                                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                        Surface(
                            shape = RoundedCornerShape(22.dp), color = Color(0xFF0B1B2B),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {

                                HorizontalDivider()
                                Text("التحليل والتعلّم وموافقاتك", fontWeight = FontWeight.Bold)
                                Text("المحركات والاستراتيجيات ومؤشرات الحسابات ومراجعة AI كلها ضمن لوحة الأداء. التعلم يقترح فقط، والتطبيق بعد موافقتك.",
                                    style = MaterialTheme.typography.bodySmall, color = Color(0xFF70E8C0))
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    OutlinedButton(enabled = !supervisorReviewBusy && adminToken.isNotBlank() && serverConnected,
                                        onClick = {
                                            supervisorReviewBusy = true
                                            supervisorReviewStage = "تم إرسال طلب التحليل إلى الخادم؛ جارٍ انتظار النتيجة."
                                            supervisorReviewText = "التحليل قيد التنفيذ؛ ستظهر النتيجة فور استجابة الخادم."
                                            scope.launch {
                                                val result = withContext(Dispatchers.IO) { runCatching { TradeApiClient.runAISupervisorReview(baseUrl, adminToken) } }
                                                result.onSuccess {
                                                    supervisorReviewStage = "اكتمل التحليل واستُلمت النتيجة."
                                                    supervisorReviewText = "اكتمل التحليل؛ راجع التفاصيل في سجل الأحداث."
                                                    statsRefreshTrigger++
                                                }.onFailure {
                                                    supervisorReviewStage = "توقف التحليل بسبب خطأ في الطلب أو استجابة الخادم."
                                                    supervisorReviewText = "تعذر التحليل: " + it.message
                                                }
                                                supervisorReviewBusy = false
                                            }
                                        }, modifier = Modifier.weight(1f)) { Text(if (supervisorReviewBusy) "جارٍ التحليل..." else "تحليل شامل") }
                                    OutlinedButton(onClick = { activeScreen = "notifications" },
                                        modifier = Modifier.weight(1f)) {
                                        Text("مركز الإشعارات والموافقات")
                                    }
                                }
                                Surface(shape = RoundedCornerShape(14.dp), color = Color(0xFF102238),
                                    border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF294B63)),
                                    modifier = Modifier.fillMaxWidth()) {
                                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                        Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                            Text("تقدم التحليل", fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                                            Text(if (supervisorReviewBusy) "قيد التنفيذ" else if (supervisorReviewStage.startsWith("اكتمل")) "مكتمل" else "متوقف",
                                                color = if (supervisorReviewBusy) Color(0xFF70C7FF) else if (supervisorReviewStage.startsWith("اكتمل")) Color(0xFF55E7B5) else MaterialTheme.colorScheme.onSurfaceVariant,
                                                style = MaterialTheme.typography.labelSmall)
                                        }
                                        if (supervisorReviewBusy) LinearProgressIndicator(Modifier.fillMaxWidth(), color = Color(0xFF42DDAA))
                                        Text(supervisorReviewStage, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        Text(supervisorReviewText, style = MaterialTheme.typography.bodySmall)
                                        Text("المؤشر يوضح حالة الطلب والرد؛ المراحل الداخلية لا تُعرض لحظيًا من واجهة الخادم الحالية.",
                                            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.outline)
                                    }
                                }
                                Text(learningProposalStatus, style = MaterialTheme.typography.bodySmall)
                                OutlinedButton(
                                    enabled = !learningProposalBusy && serverConnected && adminToken.isNotBlank(),
                                    onClick = {
                                        learningProposalBusy = true
                                        learningProposalStatus = "جارٍ تقييم أدلة Demo المغلقة والتوقعات المحققة؛ لن تتغير الإعدادات تلقائيًا."
                                        scope.launch {
                                            val created = withContext(Dispatchers.IO) {
                                                runCatching { TradeApiClient.createLearningProposal(baseUrl, adminToken, liveAccountMode) }
                                            }
                                            created.onSuccess { response ->
                                                learningProposalStatus = when (response.optString("status")) {
                                                    "pending" -> "تم إنشاء اقتراح جديد. راجع الأدلة والتغييرات المقترحة ثم وافق أو ارفض."
                                                    "not_eligible" -> "لا توجد أدلة Demo كافية لتغيير آمن • صفقات مغلقة: " +
                                                        response.optInt("closed_demo_samples") + " • توقعات محققة: " +
                                                        response.optInt("forward_forecast_samples")
                                                    else -> "انتهى تقييم Demo: " + response.optString("status", "نتيجة غير معروفة")
                                                }
                                            }.onFailure {
                                                learningProposalStatus = "تعذر إنشاء الاقتراح: " + (it.message ?: "خطأ اتصال")
                                            }
                                            val latest = withContext(Dispatchers.IO) {
                                                runCatching { TradeApiClient.pendingLearningProposals(baseUrl, adminToken, liveAccountMode) }
                                            }
                                            latest.onSuccess { learningProposalItems = it.optJSONArray("items") ?: JSONArray() }
                                                .onFailure { learningProposalStatus += " • تعذر تحديث قائمة الموافقات." }
                                            learningProposalBusy = false
                                            statsRefreshTrigger++
                                        }
                                    },
                                    modifier = Modifier.fillMaxWidth()
                                ) {
                                    Text(if (learningProposalBusy) "جارٍ تقييم الأدلة..." else if (liveAccountMode == "demo") "حلّل Demo وأنشئ اقتراح تحسين للموافقة" else "حلّل Real وأنشئ اقتراح تحسين للموافقة")
                                }
                                if (learningProposalItems.length() == 0) {
                                    Text("لا توجد اقتراحات معلقة.", style = MaterialTheme.typography.bodySmall)
                                } else {
                                    for (i in 0 until minOf(learningProposalItems.length(), 8)) {
                                        val proposal = learningProposalItems.optJSONObject(i) ?: continue
                                        val pending = proposal.optString("status", "pending") == "pending"
                                        Text("اقتراح " + proposal.optString("account_mode", liveAccountMode).uppercase() + ": " + proposal.optString("proposal_id", "—"), fontWeight = FontWeight.SemiBold)
                                        val evidence = proposal.optJSONObject("evidence") ?: JSONObject()
                                        val strategyRows = evidence.optJSONArray("strategy_suggestions") ?: JSONArray()
                                        val parameterRows = evidence.optJSONArray("strategy_parameter_suggestions") ?: JSONArray()
                                        val engineRows = evidence.optJSONArray("engine_suggestions") ?: JSONArray()
                                        Text((if (liveAccountMode == "demo") "أدلة Demo" else "أدلة Real الأمامية؛ نتائج الصفقات غير مستخدمة") + " • " + evidence.optInt("forward_forecast_samples") + " توقعًا أماميًا • " + evidence.optInt("forward_strategy_samples") + " إشارة استراتيجية محسومة • " + evidence.optInt("qualified_comparable_engine_groups") + " مجموعات محركات قابلة للمقارنة",
                                            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                        for (j in 0 until minOf(strategyRows.length(), 6)) {
                                            val item = strategyRows.optJSONObject(j) ?: continue
                                            val current = item.optDouble("current_weight", Double.NaN)
                                            val suggested = item.optDouble("suggested_weight", Double.NaN)
                                            Text("استراتيجية " + item.optString("strategy_key") + ": " + (if (current.isFinite()) "%.2f".format(current) else "—") + " ← " + (if (suggested.isFinite()) "%.2f".format(suggested) else "—") + " • " + item.optString("reason"),
                                                style = MaterialTheme.typography.bodySmall)
                                        }
                                        for (j in 0 until minOf(parameterRows.length(), 6)) {
                                            val item = parameterRows.optJSONObject(j) ?: continue
                                            if (item.optString("action") == "suggest_minimum_strength_increase") {
                                                val baseline = item.optJSONObject("baseline") ?: JSONObject()
                                                val candidate = item.optJSONObject("candidate") ?: JSONObject()
                                                Text("تحسين " + item.optString("strategy_key") + ": الحد الأدنى للقوة " +
                                                    item.optInt("current_minimum_strength") + " ← " +
                                                    item.optInt("suggested_minimum_strength") + " • " +
                                                    baseline.optInt("closed_demo_trades") + " إلى " +
                                                    candidate.optInt("closed_demo_trades") + " صفقة • توقع " +
                                                    candidate.optDouble("expectancy_per_trade", 0.0),
                                                    style = MaterialTheme.typography.bodySmall)
                                                Text(item.optString("reason"), style = MaterialTheme.typography.labelSmall,
                                                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                                            }
                                        }
                                        for (j in 0 until minOf(engineRows.length(), 8)) {
                                            val item = engineRows.optJSONObject(j) ?: continue
                                            val current = item.optDouble("current_weight", Double.NaN)
                                            val suggested = item.optDouble("suggested_weight", Double.NaN)
                                            Text("محرك " + item.optString("engine") + ": " + (if (current.isFinite()) "%.2f".format(current) else "—") + " ← " + (if (suggested.isFinite()) "%.2f".format(suggested) else "—") + " • " + item.optString("reason"),
                                                style = MaterialTheme.typography.bodySmall)
                                        }
                                        Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                            Spacer(Modifier.weight(1f))
                                            TextButton(enabled = pending && !learningProposalBusy, onClick = {
                                                learningProposalBusy = true
                                                scope.launch {
                                                    val decision = withContext(Dispatchers.IO) { runCatching {
                                                        TradeApiClient.decideLearningProposal(baseUrl, adminToken, proposal.optString("proposal_id"), true)
                                                    } }
                                                    decision.onSuccess { learningProposalStatus = "تمت الموافقة على التغيير المقترح." }
                                                        .onFailure { learningProposalStatus = "تعذرت الموافقة: " + it.message }
                                                    val latest = withContext(Dispatchers.IO) { runCatching { TradeApiClient.pendingLearningProposals(baseUrl, adminToken, liveAccountMode) } }
                                                    latest.onSuccess { learningProposalItems = it.optJSONArray("items") ?: JSONArray() }
                                                    learningProposalBusy = false
                                                    statsRefreshTrigger++
                                                }
                                            }) { Text("موافقة") }
                                            TextButton(enabled = pending && !learningProposalBusy, onClick = {
                                                learningProposalBusy = true
                                                scope.launch {
                                                    val decision = withContext(Dispatchers.IO) { runCatching {
                                                        TradeApiClient.decideLearningProposal(baseUrl, adminToken, proposal.optString("proposal_id"), false)
                                                    } }
                                                    decision.onSuccess { learningProposalStatus = "تم رفض الاقتراح؛ لم تتغير الإعدادات." }
                                                        .onFailure { learningProposalStatus = "تعذر الرفض: " + it.message }
                                                    val latest = withContext(Dispatchers.IO) { runCatching { TradeApiClient.pendingLearningProposals(baseUrl, adminToken, liveAccountMode) } }
                                                    latest.onSuccess { learningProposalItems = it.optJSONArray("items") ?: JSONArray() }
                                                    learningProposalBusy = false
                                                }
                                            }) { Text("رفض") }
                                        }
                                    }
                                }

                                Text("حالة المحركات", fontWeight = FontWeight.Bold)
                                if (engines != null && engines.length() > 0) {
                                    for (i in 0 until engines.length()) {
                                        val engine = engines.optJSONObject(i) ?: continue
                                        Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                            Box(Modifier.size(8.dp).clip(RoundedCornerShape(50)).background(
                                                if (engine.optString("status").contains("PASS", true) || engine.optString("status").contains("READY", true)) Color(0xFF42DDAA) else Color(0xFFFFC36B)))
                                            Spacer(Modifier.width(9.dp))
                                            val engineName = when (engine.optString("id")) {
                                                "chronos_bolt_tiny" -> "Chronos Bolt"
                                                "chronos_2" -> "Chronos 2"
                                                "granite_ttm_r2" -> "Granite TTM"
                                                "kronos_mini" -> "Kronos"
                                                "toto_2_22m" -> "Toto 22M"
                                                "toto_2_4m" -> "Toto 4M"
                                                "tirex" -> "TiRex"
                                                "sundial_base_128m" -> "Sundial"
                                                else -> "محرك"
                                            }
                                            val engineReady = engine.optString("status").contains("PASS", true) || engine.optString("status").contains("READY", true)
                                            Text(engineName, modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                                            Text(if (engineReady) "جاهز" else "يفحص", style = MaterialTheme.typography.labelSmall,
                                                color = if (engineReady) Color(0xFF55E7B5) else Color(0xFFFFD27A))
                                        }
                                    }
                                } else {
                                    Text("بيانات المحركات غير متاحة حالياً.", style = MaterialTheme.typography.bodySmall)
                                }
                            }
                        }
                        }
                        Surface(
                            shape = RoundedCornerShape(20.dp),
                            color = Color(0xFF0B1B2B),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Row(
                                Modifier.fillMaxWidth().clickable { activeScreen = "analysis" }.padding(15.dp),
                                verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(12.dp)
                            ) {
                                Icon(Icons.Filled.QueryStats, contentDescription = null, tint = Color(0xFF65E8B9))
                                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                    Text("سجل التحليل والفرص", fontWeight = FontWeight.Bold)
                                    Text("الإشارات وقرارات النظام وبوابات المخاطر", style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                                Text("فتح", color = Color(0xFF65E8B9), fontWeight = FontWeight.Bold)
                            }
                        }
                    }
                }
                "analysis" -> {
                    UiSectionHeading("سجل التحليل والفرص", "الإشارات المرصودة وقرارات النظام وبوابات المخاطر من سجل الخادم")
                    OutlinedButton(
                        onClick = { activeScreen = "stats" },
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Icon(Icons.Filled.QueryStats, contentDescription = null)
                        Spacer(Modifier.width(7.dp))
                        Text("العودة إلى مركز الأداء")
                    }
                    AnalysisWorkbench(
                        baseUrl = baseUrl,
                        backendApiToken = backendApiToken,
                        adminToken = adminToken,
                        serverConnected = serverConnected,
                        onAnalysisSaved = { analysisHistoryRefreshTrigger++ }
                    )
                    AnalysisHistoryScreen(
                        events = analysisHistoryItems,
                        loading = analysisHistoryLoading,
                        status = analysisHistoryStatus,
                        onRefresh = { analysisHistoryRefreshTrigger++ }
                    )
                }
                "notifications" -> {
                    UiSectionHeading("مركز التنبيهات", "فلتر التنبيهات وافتح تفاصيل الحدث أو انتقل للقسم المرتبط")
                    var notificationFilter by remember { mutableStateOf("all") }
                    var notificationPage by remember { mutableIntStateOf(0) }
                    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                        listOf(
                            "all" to "الكل", "issues" to "الأخطاء والمخاطر",
                            "trades" to "الصفقات", "ai" to "مراجعات AI",
                            "engines" to "المحركات", "analysis" to "التحليل", "system" to "النظام"
                        ).forEach { (key, label) ->
                            FilterChip(selected = notificationFilter == key, onClick = {
                                notificationFilter = key
                                notificationPage = 0
                            }, label = { Text(label) })
                        }
                    }
                    val allSupervisorEvents = (0 until supervisorEvents.length()).mapNotNull { supervisorEvents.optJSONObject(it) }
                    val visibleSupervisorEvents = allSupervisorEvents
                        .filterNot { event ->
                            val payload = event.optJSONObject("payload") ?: JSONObject()
                            val kind = event.optString("event_type")
                            val reason = payload.optString("reason")
                            (kind == "ai_review" && payload.optString("status") == "unavailable") ||
                                (kind == "execution_status" && reason in setOf(
                                    "broker_read_only_history_poll",
                                    "isolated_broker_read_only_real_history_poll"
                                ))
                        }
                        .distinctBy { event ->
                            val payload = event.optJSONObject("payload") ?: JSONObject()
                            val details = payload.optJSONObject("details") ?: JSONObject()
                            listOf(
                                event.optString("event_type"),
                                payload.optString("component"),
                                payload.optString("reason"),
                                payload.optString("http_status"),
                                details.optString("error_type")
                            ).joinToString("|")
                        }
                    val filteredSupervisorEvents = visibleSupervisorEvents.filter { event ->
                        val payload = event.optJSONObject("payload") ?: JSONObject()
                        when (notificationFilter) {
                            "issues" -> event.optString("event_type") in setOf("exception", "risk_gate")
                            "ai" -> event.optString("event_type") == "ai_review" || payload.optString("component").startsWith("local_ai_")
                            "trades" -> event.optString("event_type") in setOf("execution_status", "trade")
                            "engines" -> event.optString("event_type") == "engine_health"
                            "analysis" -> event.optString("event_type") == "analysis"
                            "system" -> event.optString("event_type") in setOf("server_health", "reconciliation")
                            else -> true
                        }
                    }
                    val notificationPageSize = 6
                    val notificationPageCount = maxOf(1, (filteredSupervisorEvents.size + notificationPageSize - 1) / notificationPageSize)
                    val safeNotificationPage = notificationPage.coerceIn(0, notificationPageCount - 1)
                    val pageStart = safeNotificationPage * notificationPageSize
                    val pageEvents = filteredSupervisorEvents.drop(pageStart).take(notificationPageSize)
                    val selectedEvent = allSupervisorEvents
                        .firstOrNull { it.optString("event_id") == selectedNotificationEventId }
                    val selectedVisibleIndex = filteredSupervisorEvents.indexOfFirst {
                        it.optString("event_id") == selectedNotificationEventId
                    }
                    if (selectedEvent != null) {
                        var showRawNotificationPayload by remember(selectedNotificationEventId) { mutableStateOf(false) }
                        val eventPayload = selectedEvent.optJSONObject("payload") ?: JSONObject()
                        val eventDetails = eventPayload.optJSONObject("details") ?: JSONObject()
                        Surface(shape = RoundedCornerShape(20.dp), color = Color(0xFF102238),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF25C995)),
                            modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text("التفاصيل الكاملة • ${selectedEvent.optString("event_type")}", fontWeight = FontWeight.Bold)
                                Text("الحساب: ${selectedEvent.optString("account_mode")} • الوقت: ${selectedEvent.optString("occurred_at")}",
                                    style = MaterialTheme.typography.labelSmall, color = Color(0xFF62DDB4))
                                val detailReason = eventDetails.optString("summary").ifBlank {
                                    eventPayload.optString("reason").ifBlank { eventPayload.optString("status", "لا يوجد ملخص") }
                                }
                                val detailReasonArabic = when {
                                    detailReason.startsWith("exness_market_data_rate_limited") ->
                                        "Exness فرضت حدًا مؤقتًا على طلبات بيانات السوق. أوقف النظام إعادة الطلبات وينتظر قبل المحاولة التالية."
                                    detailReason == "server_returned_http_5xx" ->
                                        "الخادم أعاد خطأ داخليًا (HTTP 5xx). راجع مسار الطلب ونوع الاستثناء أدناه لتحديد نقطة العطل."
                                    detailReason.startsWith("market_data_unavailable_for_instrument") ->
                                        "بيانات هذه الأداة أو هذا الفريم غير متاحة لحساب Exness الحالي. راجع رمز HTTP والأداة والفريم أدناه."
                                    else -> detailReason
                                }
                                Text(detailReasonArabic, style = MaterialTheme.typography.bodyLarge)
                                listOf(
                                    "component" to "المكوّن",
                                    "request_method" to "طريقة الطلب",
                                    "request_path" to "مسار الطلب",
                                    "http_status" to "HTTP",
                                    "error_type" to "نوع الاستثناء",
                                    "stack_signature" to "بصمة موضع الخطأ",
                                    "retry_after_seconds" to "مهلة إعادة المحاولة بالثواني",
                                    "reason" to "السبب المسجل",
                                    "instrument" to "الأداة",
                                    "timeframe" to "الفريم",
                                    "decision" to "القرار",
                                    "status" to "الحالة"
                                ).forEach { (key, label) ->
                                    val value = eventPayload.optString(key)
                                    if (value.isNotBlank() && value != "null") {
                                        Text("$label: $value", style = MaterialTheme.typography.bodyMedium)
                                    }
                                }
                                TextButton(
                                    onClick = { showRawNotificationPayload = !showRawNotificationPayload },
                                    modifier = Modifier.fillMaxWidth()
                                ) {
                                    Text(if (showRawNotificationPayload) "إخفاء التفاصيل التقنية" else "عرض التفاصيل التقنية")
                                }
                                if (showRawNotificationPayload) {
                                    Surface(
                                        shape = RoundedCornerShape(12.dp),
                                        color = Color(0xFF071521),
                                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF24465B)),
                                        modifier = Modifier.fillMaxWidth()
                                    ) {
                                        SelectionContainer {
                                            Text(
                                                eventPayload.toString(2),
                                                modifier = Modifier.padding(11.dp),
                                                style = MaterialTheme.typography.bodySmall,
                                                color = MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                        }
                                    }
                                }
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    OutlinedButton(onClick = { selectedNotificationEventId = "" }, modifier = Modifier.weight(1f)) { Text("إغلاق التفاصيل") }
                                    OutlinedButton(
                                        enabled = selectedVisibleIndex > 0,
                                        onClick = { selectedNotificationEventId = filteredSupervisorEvents[selectedVisibleIndex - 1].optString("event_id") },
                                        modifier = Modifier.weight(1f)
                                    ) { Text("الأحدث") }
                                    OutlinedButton(
                                        enabled = selectedVisibleIndex >= 0 && selectedVisibleIndex < filteredSupervisorEvents.lastIndex,
                                        onClick = { selectedNotificationEventId = filteredSupervisorEvents[selectedVisibleIndex + 1].optString("event_id") },
                                        modifier = Modifier.weight(1f)
                                    ) { Text("الأقدم") }
                                }
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Button(onClick = {
                                        activeScreen = when (selectedEvent.optString("event_type")) {
                                            "execution_status", "trade" -> "trades"
                                            "engine_health" -> "stats"
                                            "exception", "risk_gate" -> "notifications"
                                            else -> "stats"
                                        }
                                        selectedNotificationEventId = ""
                                    }, modifier = Modifier.weight(1f)) { Text("فتح القسم المرتبط") }
                                }
                            }
                        }
                    }
                    Surface(shape = RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)),
                        modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                            Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text(if (supervisorReviewBusy) "المشرف يفحص النظام" else "مراقبة النظام", fontWeight = FontWeight.Bold)
                                    Text(supervisorStatusText.ifBlank { "لا توجد مشكلة حالية مسجلة." }, style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2)
                                }
                                Text(filteredSupervisorEvents.size.toString(), color = Color(0xFF55E7B5), fontWeight = FontWeight.Bold)
                            }
                            if (visibleSupervisorEvents.isEmpty()) {
                                Text("ستظهر التنبيهات عند حدوث تغيير مهم.", style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else {
                                if (filteredSupervisorEvents.size > notificationPageSize) {
                                    Text(
                                        "التنبيهات ${pageStart + 1}–${minOf(pageStart + notificationPageSize, filteredSupervisorEvents.size)} من ${filteredSupervisorEvents.size}",
                                        modifier = Modifier.fillMaxWidth(),
                                        style = MaterialTheme.typography.labelSmall,
                                        color = Color(0xFF62DDB4)
                                    )
                                }
                                pageEvents.forEachIndexed { eventIndex, event ->
                                    val payload = event.optJSONObject("payload") ?: JSONObject()
                                    val details = payload.optJSONObject("details") ?: JSONObject()
                                    val kind = event.optString("event_type", "system")
                                    val title = when {
                                        payload.optString("component").startsWith("local_ai_") -> "مراجعة الذكاء الاصطناعي"
                                        kind == "risk_gate" -> "تنبيه مخاطر"
                                        kind == "engine_health" -> "حالة المحركات"
                                        kind == "exception" -> "خطأ بالنظام"
                                        else -> "تحديث النظام"
                                    }
                                    val rawSummary = details.optString("summary").ifBlank {
                                        payload.optString("reason").ifBlank {
                                            payload.optString("status").ifBlank {
                                                payload.optString("error_type").ifBlank { payload.optString("component") }
                                            }
                                        }
                                    }
                                    val summary = when {
                                        rawSummary.startsWith("exness_market_data_rate_limited") ->
                                            "تحديد مؤقت لمعدل طلبات بيانات السوق من Exness؛ تم تفعيل فترة انتظار آمنة"
                                        rawSummary == "server_returned_http_5xx" ->
                                            "خطأ داخلي من الخادم؛ اضغط لعرض المسار ونوع الاستثناء"
                                        rawSummary.startsWith("market_data_unavailable_for_instrument") ->
                                            "بيانات الأداة أو الفريم غير متاحة لهذا الحساب"
                                        else -> rawSummary
                                    }
                                    Surface(shape = RoundedCornerShape(13.dp),
                                        color = if (event.optString("event_id") == selectedNotificationEventId) Color(0xFF153B39) else Color(0xFF102238),
                                        modifier = Modifier.fillMaxWidth().clickable { selectedNotificationEventId = event.optString("event_id") }) {
                                        Row(Modifier.padding(10.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                                Text(title, fontWeight = FontWeight.SemiBold)
                                                if (summary.isNotBlank()) Text(summary, style = MaterialTheme.typography.bodySmall,
                                                    color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2)
                                                Text(event.optString("account_mode").uppercase() + " • " + event.optString("occurred_at"),
                                                    style = MaterialTheme.typography.labelSmall, color = Color(0xFF62DDB4))
                                            }
                                            Text("›", style = MaterialTheme.typography.titleLarge, color = Color(0xFF62DDB4))
                                        }
                                    }
                                    if (eventIndex < pageEvents.size - 1) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                                }
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp),
                                    verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    OutlinedButton(
                                        enabled = safeNotificationPage > 0,
                                        onClick = { notificationPage = safeNotificationPage - 1 },
                                        modifier = Modifier.weight(1f)
                                    ) { Text("الأحدث ←") }
                                    Text("${safeNotificationPage + 1} / ${notificationPageCount}",
                                        style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    OutlinedButton(
                                        enabled = safeNotificationPage < notificationPageCount - 1,
                                        onClick = { notificationPage = safeNotificationPage + 1 },
                                        modifier = Modifier.weight(1f)
                                    ) { Text("→ الأقدم") }
                                }
                            }
                        }
                    }
                    if (learningProposalItems.length() > 0) {
                        Surface(shape = RoundedCornerShape(20.dp), color = Color(0xFF102238),
                            border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFFFFC36B)),
                            modifier = Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                                Text("قرارات مطلوبة • مقترحات تعديل الإعدادات", fontWeight = FontWeight.Bold)
                                for (index in 0 until minOf(learningProposalItems.length(), 10)) {
                                    val proposal = learningProposalItems.optJSONObject(index) ?: continue
                                    val evidence = proposal.optJSONObject("evidence") ?: JSONObject()
                                    Text("اقتراح " + (proposal.optString("account_mode", liveAccountMode).uppercase()) + ": " + proposal.optString("proposal_id", "—"), fontWeight = FontWeight.SemiBold)
                                    Text((if (liveAccountMode == "demo") "أدلة Demo" else "توقعات Real الأمامية فقط؛ نتائج الصفقات غير مستخدمة") + " • " + evidence.optInt("forward_forecast_samples") +
                                        " توقعًا أماميًا • " + evidence.optInt("qualified_comparable_engine_groups") + " مجموعات محركات مؤهلة",
                                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    val strategyRows = evidence.optJSONArray("strategy_suggestions") ?: JSONArray()
                                    val parameterRows = evidence.optJSONArray("strategy_parameter_suggestions") ?: JSONArray()
                                    val engineRows = evidence.optJSONArray("engine_suggestions") ?: JSONArray()
                                    for (j in 0 until minOf(strategyRows.length(), 6)) {
                                        val item = strategyRows.optJSONObject(j) ?: continue
                                        Text("استراتيجية " + item.optString("strategy_key") + ": " + item.optDouble("current_weight", 0.0) + " ← " + item.optDouble("suggested_weight", 0.0) + " • " + item.optString("reason"),
                                            style = MaterialTheme.typography.bodySmall)
                                    }
                                    for (j in 0 until minOf(parameterRows.length(), 6)) {
                                        val item = parameterRows.optJSONObject(j) ?: continue
                                        if (item.optString("action") == "suggest_minimum_strength_increase") {
                                            val baseline = item.optJSONObject("baseline") ?: JSONObject()
                                            val candidate = item.optJSONObject("candidate") ?: JSONObject()
                                            Text("إعداد " + item.optString("strategy_key") + ": قوة " +
                                                item.optInt("current_minimum_strength") + " ← " +
                                                item.optInt("suggested_minimum_strength") + " • " +
                                                baseline.optInt("closed_demo_trades") + " إلى " +
                                                candidate.optInt("closed_demo_trades") + " صفقة • صافي متوسط " +
                                                candidate.optDouble("expectancy_per_trade", 0.0),
                                                style = MaterialTheme.typography.bodySmall)
                                            Text(item.optString("reason"), style = MaterialTheme.typography.labelSmall)
                                        }
                                    }
                                    for (j in 0 until minOf(engineRows.length(), 8)) {
                                        val item = engineRows.optJSONObject(j) ?: continue
                                        Text("محرك " + item.optString("engine") + ": " + item.optDouble("current_weight", 0.0) + " ← " + item.optDouble("suggested_weight", 0.0) + " • " + item.optString("reason"),
                                            style = MaterialTheme.typography.bodySmall)
                                    }
                                    val optimizer = evidence.optJSONObject("research_optimizer") ?: JSONObject()
                                    val optimizerStatus = optimizer.optString("status", "not_provided")
                                    Text(
                                        "محرك تحسين المعلمات: " + optimizerStatus +
                                            " • مرشحو البحث: " + optimizer.optInt("candidate_count") +
                                            " • اجتازوا الاختبار المحجوز: " + optimizer.optInt("holdout_passed_research_candidates"),
                                        style = MaterialTheme.typography.bodySmall,
                                        color = Color(0xFF9CCEFF)
                                    )
                                    val engineResearch = optimizer.optJSONObject("engine_weight_research") ?: JSONObject()
                                    Text(
                                        "بحث أوزان المحركات: " + engineResearch.optString("status", "not_provided") +
                                            " • مجموعات المقارنة: " + engineResearch.optInt("cohort_count"),
                                        style = MaterialTheme.typography.bodySmall,
                                        color = Color(0xFF9CCEFF)
                                    )
                                    if (optimizerStatus != "not_provided") {
                                        Text(
                                            "نتيجة المحرك البحثي للعرض والتحليل فقط؛ لا تدخل في الإعدادات المعتمدة قبل تحقق خادم Exness Demo من مصدر البيانات والتكاليف.",
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant
                                        )
                                        val optimizerCandidates = optimizer.optJSONArray("candidates") ?: JSONArray()
                                        for (k in 0 until minOf(optimizerCandidates.length(), 6)) {
                                            val candidate = optimizerCandidates.optJSONObject(k) ?: continue
                                            Text(
                                                "بحث " + candidate.optString("strategy_key") + ": " +
                                                    candidate.optInt("current_minimum_strength", -1) + " ← " +
                                                    candidate.optInt("candidate_minimum_strength", -1) +
                                                    " • " + candidate.optString("status"),
                                                style = MaterialTheme.typography.labelSmall
                                            )
                                        }
                                        Text("سبب الحظر: " + optimizer.optString("block_reason"),
                                            style = MaterialTheme.typography.labelSmall,
                                            color = Color(0xFFFFC36B))
                                    }
                                    Text("الموافقة تحفظ إعدادات البحث فقط؛ لا ترسل أوامر تداول ولا تفعّل Real.",
                                        style = MaterialTheme.typography.labelSmall, color = Color(0xFF70E8C0))
                                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                        Button(enabled = !learningProposalBusy, onClick = {
                                            learningProposalBusy = true
                                            scope.launch {
                                                val result = withContext(Dispatchers.IO) { runCatching {
                                                    TradeApiClient.decideLearningProposal(baseUrl, adminToken, proposal.optString("proposal_id"), true)
                                                } }
                                                result.onSuccess { learningProposalStatus = "تم اعتماد التعديل بعد موافقتك." }
                                                    .onFailure { learningProposalStatus = "تعذرت الموافقة: " + it.message }
                                                val pending = withContext(Dispatchers.IO) { runCatching { TradeApiClient.pendingLearningProposals(baseUrl, adminToken, liveAccountMode) } }
                                                pending.onSuccess { learningProposalItems = it.optJSONArray("items") ?: JSONArray() }
                                                learningProposalBusy = false
                                            }
                                        }, modifier = Modifier.weight(1f)) { Text("موافقة على التعديل") }
                                        OutlinedButton(enabled = !learningProposalBusy, onClick = {
                                            learningProposalBusy = true
                                            scope.launch {
                                                val result = withContext(Dispatchers.IO) { runCatching {
                                                    TradeApiClient.decideLearningProposal(baseUrl, adminToken, proposal.optString("proposal_id"), false)
                                                } }
                                                result.onSuccess { learningProposalStatus = "تم رفض التعديل دون تغيير الإعدادات." }
                                                    .onFailure { learningProposalStatus = "تعذر الرفض: " + it.message }
                                                val pending = withContext(Dispatchers.IO) { runCatching { TradeApiClient.pendingLearningProposals(baseUrl, adminToken, liveAccountMode) } }
                                                pending.onSuccess { learningProposalItems = it.optJSONArray("items") ?: JSONArray() }
                                                learningProposalBusy = false
                                            }
                                        }, modifier = Modifier.weight(1f)) { Text("رفض التعديل") }
                                    }
                                    if (index < learningProposalItems.length() - 1) HorizontalDivider()
                                }
                            }
                        }
                    }
                    Surface(shape = RoundedCornerShape(20.dp), color = Color(0xFF0B1B2B),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text("إشعارات الهاتف", fontWeight = FontWeight.Bold)
                            Button(onClick = { activity?.requestTradeEventNotifications() }, modifier = Modifier.fillMaxWidth()) {
                                Text("تفعيل الإشعارات")
                            }
                        }
                    }
                }
                else -> {
                    UiSectionHeading("الإعدادات", "الحساب والتحديثات والأمان")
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
                                                TradeApiClient.getAppUpdateInfo(baseUrl, adminToken)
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
                                                val bytes = TradeApiClient.downloadAppUpdate(baseUrl, adminToken)
                                                require(bytes.size > 1024 * 1024) { "ملف التحديث غير مكتمل." }
                                                val expectedHash = info.optString("sha256").lowercase()
                                                val actualHash = MessageDigest.getInstance("SHA-256").digest(bytes)
                                                    .joinToString("") { "%02x".format(it.toInt() and 0xff) }
                                                require(expectedHash.length == 64 && actualHash == expectedHash) { "فشل التحقق من SHA-256؛ لن يتم فتح ملف التثبيت." }
                                                val file = File(context.cacheDir, "updates/trade-signal-lab-update.apk")
                                                file.parentFile?.mkdirs()
                                                FileOutputStream(file).use { it.write(bytes); it.fd.sync() }
                                                verifyUpdatePackageIdentity(context, file)
                                                file
                                            } }
                                            result.onSuccess { file ->
                                                appUpdateBusy = false
                                                val uri = FileProvider.getUriForFile(context, context.packageName + ".fileprovider", file)
                                                if (!context.packageManager.canRequestPackageInstalls()) {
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
                            Text("التنبيهات ومراقبة النظام", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                            OutlinedButton(onClick = { activeScreen = "notifications" }, modifier = Modifier.fillMaxWidth()) {
                                Icon(Icons.Filled.Notifications, contentDescription = null)
                                Spacer(Modifier.width(7.dp))
                                Text("مركز التنبيهات")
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
                        FilterChip(selected = exnessAccountMode == "demo", onClick = { exnessAccountMode = "demo"; exnessGatewayInput = prefs.getString("exness_gateway_demo", "") ?: ""; exnessUniverseNextCursor = prefs.getInt("exness_universe_cursor_demo", 0); exnessUniverseAuditTrigger++ }, label = { Text("Demo") })
                        FilterChip(selected = exnessAccountMode == "real", onClick = { exnessAccountMode = "real"; exnessGatewayInput = prefs.getString("exness_gateway_real", "") ?: ""; exnessUniverseNextCursor = prefs.getInt("exness_universe_cursor_real", 0); exnessUniverseAuditTrigger++ }, label = { Text("حقيقي") })
                    }
                    Text("الخادم الافتراضي: Cloudflare Worker", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                    OutlinedTextField(value = baseUrl, onValueChange = { baseUrl = it; prefs.edit().putString("backend_url", it.trim()).apply() }, label = { Text("رابط خادم API") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = backendApiToken, onValueChange = { backendApiToken = it; SecureTokenStore.saveApiToken(context, it); TradeApiClient.setApiToken(it) }, label = { Text("TSL_API_TOKEN") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    Divider()
                    Text("بيانات Exness API", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
                    OutlinedTextField(value = exnessApiKeyInput, onValueChange = { exnessApiKeyInput = it }, label = { Text("API Key") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessPrivateKeyInput, onValueChange = { exnessPrivateKeyInput = it }, label = { Text("Private Key (الصق المفتاح كاملًا)") }, minLines = 3, maxLines = 6, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessAccountIdInput, onValueChange = { exnessAccountIdInput = it }, label = { Text("Account ID") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessGatewayInput, onValueChange = { exnessGatewayInput = it; prefs.edit().putString("exness_gateway_$exnessAccountMode", it.trim()).apply() }, label = { Text("Exness Gateway من DNS widget") },
                        placeholder = { Text("الصق عنوان Gateway من Exness Key Management") },
                        singleLine = true, modifier = Modifier.fillMaxWidth())
                    Text("يُسترجع Gateway المحفوظ لهذا الحساب تلقائيًا. عند الإعداد لأول مرة فقط، انسخ عنوان Gateway الظاهر حرفيًا لمفتاحك من Exness Key Management → DNS widget، سواء كان api.exness.com أو api.exness-api.com أو عنوانًا آخر يعرضه Exness. لا تخمّن عنوانًا من أمثلة التوثيق.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(exnessUniverseAuditText, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    OutlinedTextField(value = adminToken, onValueChange = { adminToken = it; SecureTokenStore.saveAdminToken(context, it) }, label = { Text("TSL_ADMIN_TOKEN (مختلف عن TSL_API_TOKEN)") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    Button(
                        enabled = !accountSaveBusy && adminToken.isNotBlank() && exnessApiKeyInput.isNotBlank() &&
                            exnessPrivateKeyInput.isNotBlank() && exnessAccountIdInput.isNotBlank() && exnessGatewayInput.isNotBlank(),
                        onClick = {
                            accountSaveBusy = true
                            accountSaveStatus = "جارٍ حفظ ملف Exness ${exnessAccountMode.uppercase()} على الخادم..."
                            scope.launch {
                                val result = withContext(Dispatchers.IO) {
                                    runCatching {
                                        TradeApiClient.configureExnessAccountProfile(
                                            baseUrl, adminToken, exnessAccountMode,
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
                        SecureTokenStore.saveAdminToken(context, adminToken)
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
                    Text("جلسة واحدة نشطة بالتبادل؛ إعدادات وتقدم Demo وReal محفوظة بشكل مستقل.", style = MaterialTheme.typography.bodySmall)
                    Surface(shape = MaterialTheme.shapes.large, color = Color(0xFF082A2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF12C995))) {
                        Column(Modifier.fillMaxWidth().padding(12.dp)) {
                            Text("حساب التنفيذ", fontWeight = FontWeight.Bold, color = Color(0xFF35E6A7))
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                FilterChip(selected = liveAccountMode == "demo", onClick = {
                                    if (liveAccountMode != "demo" && !liveBusy) scope.launch {
                                        liveBusy = true
                                        val switched = withContext(Dispatchers.IO) { runCatching {
                                            TradeApiClient.setApiToken(backendApiToken)
                                            TradeApiClient.autoLiveSelectAccount(baseUrl, "demo")
                                        } }
                                        switched.onSuccess { status ->
                                            liveAccountMode = "demo"
                                            liveArmed = status.optBoolean("armed", false)
                                            realAutoExecuteWithoutApproval = !status.optBoolean("require_trade_approval", true)
                                            liveAccountCurrency = prefs.getString("demo_account_currency", liveAccountCurrency) ?: liveAccountCurrency
                                            prefs.edit().putString("live_account_mode", "demo")
                                                .putString("live_account_currency", liveAccountCurrency)
                                                .putBoolean("real_auto_execute_without_approval", realAutoExecuteWithoutApproval).apply()
                                            liveStatusText = "تم اختيار Demo بأمان. أُوقفت جلستا Demo وReal وحُفظ التقدم؛ أعد التشغيل يدويًا بعد المراجعة. لم تُرسل أي صفقة."
                                        }.onFailure {
                                            liveStatusText = "تعذر التبديل إلى DEMO: ${it.message ?: "تحقق من إعداد الحساب"}"
                                        }
                                        liveBusy = false
                                    }
                                }, enabled = serverConnected && backendApiToken.isNotBlank() && !liveBusy, label = { Text("Exness Demo") })
                                FilterChip(selected = liveAccountMode == "real", onClick = {
                                    if (liveAccountMode != "real" && !liveBusy) scope.launch {
                                        liveBusy = true
                                        val switched = withContext(Dispatchers.IO) { runCatching {
                                            TradeApiClient.setApiToken(backendApiToken)
                                            TradeApiClient.autoLiveSelectAccount(baseUrl, "real")
                                        } }
                                        switched.onSuccess { status ->
                                            liveAccountMode = "real"
                                            liveArmed = status.optBoolean("armed", false)
                                            realAutoExecuteWithoutApproval = !status.optBoolean("require_trade_approval", true)
                                            liveAccountCurrency = prefs.getString("real_account_currency", liveAccountCurrency) ?: liveAccountCurrency
                                            prefs.edit().putString("live_account_mode", "real")
                                                .putString("live_account_currency", liveAccountCurrency)
                                                .putBoolean("real_auto_execute_without_approval", realAutoExecuteWithoutApproval).apply()
                                            liveStatusText = "تم اختيار Real بأمان. أُوقفت جلستا Demo وReal وحُفظ التقدم؛ أعد التشغيل يدويًا بعد المراجعة. لم تُرسل أي صفقة."
                                        }.onFailure {
                                            liveStatusText = "تعذر التبديل إلى REAL: ${it.message ?: "تحقق من إعداد الحساب"}"
                                        }
                                        liveBusy = false
                                    }
                                }, enabled = serverConnected && backendApiToken.isNotBlank() && !liveBusy, label = { Text("Exness Real") })
                            }
                            Text(if (liveAccountMode == "demo") "حساب Exness Demo" else "حساب Exness Real • فحوص أمان إلزامية", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("طريقة تنفيذ الصفقات", fontWeight = FontWeight.SemiBold)
                            Text("حساب Exness ${liveAccountMode.uppercase()} • " + if (realAutoExecuteWithoutApproval) "تنفيذ تلقائي للفرص المؤهلة بعد التأكيد." else "يتطلب موافقتك على كل صفقة.", style = MaterialTheme.typography.bodySmall)
                        }
                        Switch(checked = realAutoExecuteWithoutApproval, enabled = !liveResearchOnly, onCheckedChange = { enabled -> if (enabled) showAutoExecutionConfirm = true else setAutomaticApproval(false) })
                    }
                    Text(if (liveAccountMode == "real") "Real محمي بفحوص الخادم والمخاطر." else "Demo يخضع لفحوص الخادم والمخاطر.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                    Surface(shape = MaterialTheme.shapes.large, color = Color(0xFF082A2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF12C995))) {
                        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                            Text("المسح والتحسين التلقائي", fontWeight = FontWeight.Bold, color = Color(0xFF35E6A7))
                            Text("كل أدوات Exness المدعومة عبر Trader API • 1m، 5m، 15m، 30m، 1h، 4h", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Text("تُراجع نتائج Demo ومراجعات AI تلقائيًا. تبقى تغييرات الإعدادات خاضعة لشروط التعلّم والتحقق قبل اعتمادها.",
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                    Text("الحماية تُفرض من الخادم ولا يستطيع AI تجاوزها. إيقاف المحرك يمنع الصفقات الجديدة ولا يغلق الصفقات المفتوحة.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    OutlinedTextField(
                        value = liveConfirmToken,
                        onValueChange = {
                            liveConfirmToken = it
                            SecureTokenStore.saveTradeConfirmation(context, it)
                        },
                        label = { Text("TSL_LIVE_CONFIRMATION_TOKEN") },
                        singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        modifier = Modifier.fillMaxWidth()
                    )
                    Text(
                        "رمز تأكيد التداول منفصل عن TSL_ADMIN_TOKEN وTSL_API_TOKEN، ولا يُستخدم لإدارة إعدادات الخادم.",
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
                                TradeApiClient.autoLiveStart(
                                    baseUrl, liveConfirmToken, liveAccountMode, liveInstrument, liveTimeframe,
                                    score, liveVolume, scanAllAssets = scanAllAssets,
                                    requireTradeApproval = !realAutoExecuteWithoutApproval
                                )
                            } }
                            result.onSuccess { status ->
    liveArmed = status.optBoolean("armed", false)
    liveResearchOnly = status.optBoolean("research_only", false)
    liveExecutionBlocker = status.optString("execution_blocker").ifBlank { status.optString("start_notice").ifBlank { status.optString("halted_reason") } }
    prefs.edit().putBoolean("live_research_only", liveResearchOnly).putString("live_execution_blocker", liveExecutionBlocker).apply()
    TradeDashboardWidget.updateAll(context)
    liveStatusText = when {
        liveResearchOnly -> "تم تشغيل ${liveAccountMode.uppercase()} للبحث فقط؛ لا توجد صفقات أو أوامر تداول. ${liveExecutionBlocker.ifBlank { "بوابة التنفيذ غير مستوفاة" }}"
        liveArmed -> "تم تشغيل ${liveAccountMode.uppercase()}. ${if (realAutoExecuteWithoutApproval) "التنفيذ تلقائي للفرص المؤهلة" else "كل صفقة تنتظر موافقتك قبل الإرسال"}. ${if (scanAllAssets) "فحص جميع الأصول مفعّل" else "الفحص المحدد مفعّل"}."
        else -> "لم يؤكد الخادم تفعيل المحرك."
    }
    if (liveArmed) {
        SecureTokenStore.saveTradeConfirmation(context, liveConfirmToken)
        prefs.edit().putBoolean("live_auto_monitor_enabled", true).putBoolean("live_scan_all_assets", scanAllAssets).apply()
        TradeOpportunityService.start(context)
        val notificationBody = if (liveResearchOnly) "وضع بحث فقط؛ لا توجد أوامر تداول. السبب: ${liveExecutionBlocker.ifBlank { "بوابة التنفيذ غير مستوفاة" }}" else if (realAutoExecuteWithoutApproval) "التنفيذ تلقائي للفرص المؤهلة بعد اجتياز جميع فحوص الخادم." else "كل صفقة تنتظر موافقتك قبل إرسالها."
        postLiveTradingNotification(context, "حالة محرك ${liveAccountMode.uppercase()}", notificationBody)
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

    if (showCandidateApprovalConfirm && approvalCandidate != null) {
        val candidate = approvalCandidate!!
        AlertDialog(
            onDismissRequest = { if (!tradeDecisionBusy) showCandidateApprovalConfirm = false },
            title = { Text("مراجعة الصفقة قبل الموافقة") },
            text = {
                Column(Modifier.heightIn(max = 480.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("حساب Exness: ${candidate.optString("account_mode").uppercase()}", fontWeight = FontWeight.Bold, color = Color(0xFFFFC36B))
                    Text("الأداة: ${candidate.optString("instrument")} • الاتجاه: ${candidate.optString("side").uppercase()}")
                    Text("الحجم: ${candidate.optString("volume", "—")} • الدخول: ${candidate.optString("entry", "—")}")
                    Text("وقف الخسارة: ${candidate.optString("stop_loss", "—")} • الهدف: ${candidate.optString("take_profit", "—")}")
                    Text("انتهاء الفرصة: ${candidate.optString("expires_at", "غير محدد")}")
                    Text("مهم: الوصول إلى سعر الهدف لا يعني إغلاق المركز تلقائيًا؛ راقب إدارة المركز من Exness.", color = Color(0xFFFFC36B), style = MaterialTheme.typography.bodySmall)
                    Text("سيعيد الخادم التحقق من الحساب والسعر والشمعة وحدود المخاطر قبل قبول القرار.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            },
            confirmButton = {
                Button(enabled = !tradeDecisionBusy, onClick = {
                    tradeDecisionBusy = true
                    scope.launch {
                        val result = withContext(Dispatchers.IO) { runCatching {
                            TradeApiClient.setApiToken(backendApiToken)
                            TradeApiClient.autoLiveApprove(baseUrl, liveConfirmToken, candidate.optString("candidate_id"), candidate.optString("account_mode"))
                        } }
                        result.onSuccess { payload ->
                            pendingTradeCandidate = null
                            pendingTradeMessage = "تم إرسال قرار الموافقة للخادم: ${payload.optString("decision")}. تابع حالة التنفيذ النهائية."
                            showCandidateApprovalConfirm = false
                            approvalCandidate = null
                        }.onFailure { pendingTradeMessage = "لم تتم الموافقة: ${it.message ?: "فشل التحقق"}؛ لم يتم اعتبار الصفقة منفذة." }
                        val refreshed = withContext(Dispatchers.IO) { runCatching { TradeApiClient.autoLivePending(baseUrl) } }
                        refreshed.onSuccess { pendingTradeCandidate = it.optJSONObject("candidate") }
                        tradeDecisionBusy = false
                    }
                }) { Text(if (tradeDecisionBusy) "جارٍ التحقق…" else "أؤكد الموافقة") }
            },
            dismissButton = { TextButton(enabled = !tradeDecisionBusy, onClick = { showCandidateApprovalConfirm = false }) { Text("إلغاء") } }
        )
    }
    if (showAutoExecutionConfirm) {
        AlertDialog(
            onDismissRequest = { showAutoExecutionConfirm = false },
            title = { Text("تأكيد التنفيذ التلقائي") },
            text = { Text("أنت على وشك إلغاء الموافقة اليدوية للفرص الجديدة على حساب Exness ${liveAccountMode.uppercase()}. لن يتجاوز ذلك بوابات الخادم والمخاطر، لكنه يسمح بإرسال الأوامر المؤهلة دون مراجعة كل فرصة. هل تؤكد؟") },
            confirmButton = { Button(onClick = { showAutoExecutionConfirm = false; setAutomaticApproval(true) }) { Text("أؤكد تفعيل التنفيذ التلقائي") } },
            dismissButton = { TextButton(onClick = { showAutoExecutionConfirm = false }) { Text("إبقاء الموافقة اليدوية") } }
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
                            Text(if (liveAccountMode == "demo") "تشغيل حساب Demo الفعلي على وسيط Exness التجريبي مع موافقة قبل كل صفقة." else "تشغيل Real بعد اجتياز جميع بوابات الخادم والمخاطر.",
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
                                TradeApiClient.autoLiveStart(
                                    baseUrl, liveConfirmToken, liveAccountMode, liveInstrument, liveTimeframe,
                                    score, liveVolume, scanAllAssets = scanAllAssets,
                                    requireTradeApproval = !realAutoExecuteWithoutApproval
                                )
                            } }
                            result.onSuccess { status ->
    liveArmed = status.optBoolean("armed", false)
    liveResearchOnly = status.optBoolean("research_only", false)
    liveExecutionBlocker = status.optString("execution_blocker").ifBlank { status.optString("start_notice").ifBlank { status.optString("halted_reason") } }
    prefs.edit().putBoolean("live_research_only", liveResearchOnly).putString("live_execution_blocker", liveExecutionBlocker).apply()
    TradeDashboardWidget.updateAll(context)
    liveStatusText = when {
        liveResearchOnly -> "تم تشغيل ${liveAccountMode.uppercase()} للبحث فقط؛ لا توجد صفقات أو أوامر تداول. ${liveExecutionBlocker.ifBlank { "بوابة التنفيذ غير مستوفاة" }}"
        liveArmed -> "تم تشغيل ${liveAccountMode.uppercase()}. ${if (realAutoExecuteWithoutApproval) "التنفيذ تلقائي للفرص المؤهلة" else "كل صفقة تنتظر موافقتك قبل الإرسال"}. ${if (scanAllAssets) "فحص جميع الأصول مفعّل" else "الفحص المحدد مفعّل"}."
        else -> "لم يؤكد الخادم تفعيل المحرك."
    }
    if (liveArmed) {
        SecureTokenStore.saveTradeConfirmation(context, liveConfirmToken)
        prefs.edit().putBoolean("live_auto_monitor_enabled", true).putBoolean("live_scan_all_assets", scanAllAssets).apply()
        TradeOpportunityService.start(context)
        val notificationBody = if (liveResearchOnly) "وضع بحث فقط؛ لا توجد أوامر تداول. السبب: ${liveExecutionBlocker.ifBlank { "بوابة التنفيذ غير مستوفاة" }}" else "تم تفعيل المحرك بعد اجتياز موافقات الخادم."
        postLiveTradingNotification(context, "حالة محرك ${liveAccountMode.uppercase()}", notificationBody)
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
private fun MonitorMetric(label: String, value: String, modifier: Modifier = Modifier, valueColor: Color = Color(0xFFB8CBD6)) {
    Column(modifier.clip(RoundedCornerShape(12.dp)).background(Color(0xFF102635)).padding(horizontal = 10.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(3.dp)) {
        Text(label, color = Color(0xFF7797A9), style = MaterialTheme.typography.labelSmall)
        Text(value, color = valueColor, style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.Bold, maxLines = 1)
    }
}
@Composable
private fun WorkspaceScreenHero(activeScreen: String, accountMode: String) {
    val title = when (activeScreen) {
        "home" -> "نظرة عامة"
        "trades" -> "الصفقات والتنفيذ"
        "stats" -> "مركز الأداء"
        "analysis" -> "سجل التحليل والفرص"
        "ai" -> "محادثة الذكاء الاصطناعي"
        "notifications" -> "مركز التنبيهات"
        else -> "إعدادات المنصة"
    }
    val subtitle = when (activeScreen) {
        "home" -> "الحساب والمحركات وحالة التشغيل"
        "trades" -> "الفرص المفتوحة وسجل Exness"
        "stats" -> "المحركات والاستراتيجيات والتعلم"
        "analysis" -> "الإشارات وقرارات النظام والمخاطر"
        "ai" -> "العقل المحلي ومزودو الذكاء الاصطناعي"
        "notifications" -> "الأحداث المهمة والقرارات المطلوبة"
        else -> "الاتصال والحساب وضوابط الأمان"
    }
    val accent = if (accountMode == "real") Color(0xFFFFB86B) else Color(0xFF55E7B5)
    Row(
        modifier = Modifier.fillMaxWidth().padding(horizontal = 2.dp, vertical = 2.dp),
        verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(11.dp)
    ) {
        Box(
            Modifier.width(3.dp).height(34.dp).clip(RoundedCornerShape(50))
                .background(Brush.verticalGradient(listOf(Color(0xFF6AF0C4), Color(0xFF168B75))))
        )
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.Bold, color = Color(0xFFF1F7FA), maxLines = 1)
            Text(subtitle, style = MaterialTheme.typography.labelSmall,
                color = Color(0xFF8FAABD), maxLines = 1,
                overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
        }
        Surface(
            shape = RoundedCornerShape(50),
            color = accent.copy(alpha = .12f),
            border = androidx.compose.foundation.BorderStroke(1.dp, accent.copy(alpha = .38f))
        ) {
            Text(
                if (accountMode == "real") "REAL" else "DEMO",
                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                color = accent, style = MaterialTheme.typography.labelSmall,
                fontWeight = FontWeight.ExtraBold
            )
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
    val channel = NotificationChannel("tsl_events", "حالة النظام والصفقات", NotificationManager.IMPORTANCE_HIGH).apply {
        description = "إشعارات الاتصال وفتح وإغلاق الصفقات فقط"
        enableVibration(true)
    }
    manager.createNotificationChannel(channel)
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
        .setContentIntent(PendingIntent.getActivity(
            context, 7600 + (eventId.hashCode() and 0x0fffffff),
            Intent(context, MainActivity::class.java)
                .putExtra("open_screen", "notifications")
                .putExtra("event_id", eventId)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )).setAutoCancel(true)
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
    Column(
        Modifier.fillMaxWidth().padding(top = 3.dp, bottom = 1.dp),
        verticalArrangement = Arrangement.spacedBy(5.dp)
    ) {
        Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(9.dp)) {
            Box(Modifier.width(4.dp).height(23.dp).clip(RoundedCornerShape(50))
                .background(Brush.verticalGradient(listOf(Color(0xFF6AF0C4), Color(0xFF168B75)))))
            Text(title, style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.ExtraBold, color = Color(0xFFF0F7FA), maxLines = 1)
        }
        if (subtitle.isNotBlank()) {
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = Color(0xFF8FAABD),
                maxLines = 2, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun UiMetricCard(
    label: String,
    value: String,
    detail: String,
    accent: Color,
    modifier: Modifier = Modifier,
    progress: Float? = null
) {
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(21.dp),
        color = Color(0xFF0B1B29),
        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF244151)),
        tonalElevation = 1.dp
    ) {
        Column(
            Modifier.fillMaxWidth()
                .background(Brush.verticalGradient(listOf(Color(0xFF102638), Color(0xFF0A1926))))
                .padding(horizontal = 13.dp, vertical = 13.dp),
            verticalArrangement = Arrangement.spacedBy(7.dp)
        ) {
            Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                Box(Modifier.size(8.dp).clip(RoundedCornerShape(50)).background(accent))
                Text(label, style = MaterialTheme.typography.labelMedium, color = Color(0xFFA9BECC), maxLines = 1)
            }
            Text(value, style = MaterialTheme.typography.headlineSmall, color = Color(0xFFF0F8F8),
                fontWeight = FontWeight.ExtraBold, maxLines = 1)
            Text(detail, style = MaterialTheme.typography.labelSmall, color = accent,
                maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
            if (progress != null) {
                LinearProgressIndicator(progress = progress.coerceIn(0f, 1f),
                    modifier = Modifier.fillMaxWidth().height(5.dp).clip(RoundedCornerShape(50)),
                    color = accent, trackColor = Color(0xFF203748))
            }
        }
    }
}

@Composable
private fun OperationalPipelineCard(
    serverConnected: Boolean,
    brokerConnected: Boolean,
    engineCount: Int?,
    strategyCount: Int?,
    analysisReady: Boolean,
    accountMode: String,
    liveArmed: Boolean,
    onOpenPerformance: () -> Unit,
    onOpenTrades: () -> Unit
) {
    val stages = listOf(
        Triple("الخادم", serverConnected, if (serverConnected) "متصل ويستجيب" else "بانتظار الاتصال"),
        Triple("Exness", brokerConnected, if (brokerConnected) "بيانات الوسيط متاحة" else "لم يثبت اتصال البيانات"),
        Triple("المحركات", engineCount == 8, engineCount?.let { "$it من 8 محركات مسجلة" } ?: "لم يتم تحميل حالة المحركات"),
        Triple("الاستراتيجيات", strategyCount == 6, strategyCount?.let { "$it من 6 عائلات محمّلة" } ?: "لم يتم تحميل إعدادات الاستراتيجيات"),
        Triple("آخر تحليل", analysisReady, if (analysisReady) "توجد نتيجة محفوظة في السجل" else "لم تُسجل نتيجة بعد")
    )
    val completed = stages.count { it.second }
    val progress = completed / stages.size.toFloat()
    val accent = if (completed == stages.size) Color(0xFF55E7B5) else Color(0xFFFFC36B)
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(22.dp),
        color = Color(0xFF0A1B29),
        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF214354))
    ) {
        Column(
            Modifier.background(Brush.verticalGradient(listOf(Color(0xFF102638), Color(0xFF091824))))
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text("جاهزية المنظومة", style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.ExtraBold, color = Color(0xFFF1F7FA))
                    Text("حالة الاتصال والمكونات والنتائج المسجلة — وليست مؤشرًا على تنفيذ صفقة",
                        style = MaterialTheme.typography.bodySmall, color = Color(0xFF91AFC0))
                }
                Surface(shape = RoundedCornerShape(50), color = accent.copy(alpha = .13f)) {
                    Text("$completed/${stages.size}",
                        modifier = Modifier.padding(horizontal = 11.dp, vertical = 6.dp),
                        color = accent, fontWeight = FontWeight.Bold,
                        style = MaterialTheme.typography.labelLarge)
                }
            }
            LinearProgressIndicator(
                progress = progress,
                modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(50)),
                color = accent, trackColor = Color(0xFF20384A)
            )
            stages.forEachIndexed { index, stage ->
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Box(
                        Modifier.size(27.dp).clip(RoundedCornerShape(9.dp))
                            .background(if (stage.second) Color(0xFF123F35) else Color(0xFF243342)),
                        contentAlignment = androidx.compose.ui.Alignment.Center
                    ) {
                        Text(if (stage.second) "✓" else "${index + 1}",
                            color = if (stage.second) Color(0xFF63E6B9) else Color(0xFF9BB0C0),
                            fontWeight = FontWeight.Bold, style = MaterialTheme.typography.labelMedium)
                    }
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        Text(stage.first, color = Color(0xFFEAF3F7),
                            fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.bodyMedium)
                        Text(stage.third, color = if (stage.second) Color(0xFF65DDB5) else Color(0xFFA4B5C2),
                            style = MaterialTheme.typography.labelSmall)
                    }
                    Text(if (stage.second) "تم" else "انتظار",
                        color = if (stage.second) Color(0xFF65DDB5) else Color(0xFFFFC36B),
                        style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.SemiBold)
                }
            }
            HorizontalDivider(color = Color(0xFF203A4B))
            Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text("حالة التنفيذ", color = Color(0xFFEAF3F7), fontWeight = FontWeight.SemiBold)
                    Text(
                        when {
                            accountMode == "real" && liveArmed -> "Real مفعّل — تظل موافقات التنفيذ وضوابط الخادم سارية"
                            accountMode == "real" -> "Real للمتابعة — التنفيذ غير مفعّل"
                            liveArmed -> "مراقبة Demo مفعّلة"
                            else -> "Demo — بانتظار بدء المراقبة"
                        },
                        color = Color(0xFF9FB6C5), style = MaterialTheme.typography.labelSmall
                    )
                }
                TextButton(onClick = onOpenPerformance) { Text("الأداء") }
                TextButton(onClick = onOpenTrades) { Text("الصفقات") }
            }
        }
    }
}

