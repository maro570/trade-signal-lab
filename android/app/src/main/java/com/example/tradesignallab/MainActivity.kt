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
import com.example.tradesignallab.ui.AccountSettingsState
import com.example.tradesignallab.ui.TslAlertsScreen
import com.example.tradesignallab.ui.TslAnalysisScreen
import com.example.tradesignallab.ui.TslChatScreen
import com.example.tradesignallab.ui.TslColors
import com.example.tradesignallab.ui.TslConnectScreen
import com.example.tradesignallab.ui.TslHomeScreen
import com.example.tradesignallab.ui.TslNavBar
import com.example.tradesignallab.ui.TslSettingsScreen
import com.example.tradesignallab.ui.TslTab
import com.example.tradesignallab.ui.TslTopBar
import com.example.tradesignallab.ui.TslTradesScreen

class MainActivity : ComponentActivity() {
    private lateinit var eventsNotificationPermissionLauncher: ActivityResultLauncher<String>
    private var notificationNavigationHandler: ((String, String) -> Unit)? = null
    private var returnedFromBackground = false
    internal val blitzWakeFallbackVisible = mutableStateOf(false)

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

    override fun onDestroy() {
        TradeApiClient.setBlitzWakeHandlers(null, null)
        super.onDestroy()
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
        TradeApiClient.setBlitzWakeHandlers(
            sessionFactory = { url, timeoutMs -> BlitzWakeWebView.beginVisit(this, url, timeoutMs) },
            fallbackHandler = { runOnUiThread { blitzWakeFallbackVisible.value = true } },
        )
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
            androidx.compose.runtime.CompositionLocalProvider(
                androidx.compose.ui.platform.LocalLayoutDirection provides androidx.compose.ui.unit.LayoutDirection.Rtl
            ) {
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
    val initialBackendUrl = TradeApiClient.resolveBackendBaseUrl(savedBackendUrl, defaultBackendUrl)
    if (savedBackendUrl != initialBackendUrl && initialBackendUrl.isNotBlank()) prefs.edit().putString("backend_url", initialBackendUrl).apply()
    var baseUrl by remember { mutableStateOf(initialBackendUrl) }
    var backendApiToken by remember { mutableStateOf(SecureTokenStore.readApiToken(context)) }
    var backendStatus by remember { mutableStateOf("لم يتم الاتصال بالمحرك بعد") }
    var serverStatusTitle by remember { mutableStateOf("لم يتم فحص الخادم") }
    var serverStatusDetail by remember { mutableStateOf("سيبدأ فحص الاتصال تلقائيًا.") }
    var serverLatencyMs by remember { mutableStateOf<Long?>(null) }
    var serverLastCheck by remember { mutableStateOf("") }
    var serverConnected by remember { mutableStateOf(false) }
    // The connect form is for a missing or rejected key, not for a server that is still
    // waking up: a saved connection opens straight onto the dashboard.
    var connectionProbeDone by remember { mutableStateOf(false) }
    var connectionNeedsFix by remember { mutableStateOf(false) }
    var appForeground by remember { mutableStateOf(ProcessLifecycleOwner.get().lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) }
    val connectionAccent by animateColorAsState(
        targetValue = if (serverConnected) Color(0xFF42E6AE) else Color(0xFFFF7187),
        label = "connection-accent"
    )
    var serverProbeTrigger by remember { mutableIntStateOf(0) }
    var manualRefreshTrigger by remember { mutableIntStateOf(0) }
    var aiReviewText by remember { mutableStateOf("يختار الخادم مزود AI واحدًا للمراجعة، مع تدوير الاستخدام والانتقال إلى بديل عند نفاد الحصة أو فشل الاتصال.") }
    // The app no longer holds or asks for the server's admin token: delegated routes use
    // the app key and the server performs the privileged call itself.
    var adminToken by remember { mutableStateOf("") }
    var appUpdateStatus by remember { mutableStateOf("تحقق من وجود إصدار أحدث للتطبيق.") }
    var appUpdateInfo by remember { mutableStateOf<JSONObject?>(null) }
    var appUpdateBusy by remember { mutableStateOf(false) }
    var mlResearchText by remember { mutableStateOf("نموذج ML المحلي اختياري ويتطلب 320 شمعة وتثبيت requirements-ml.txt على الخادم.") }
    var chronosForecastText by remember { mutableStateOf("Chronos-2 اختياري ويتطلب تثبيت requirements-ml-chronos2.txt وتنزيل أوزان النموذج عند أول طلب.") }
    var ttmForecastText by remember { mutableStateOf("TinyTimeMixer اختياري ويتطلب تثبيت requirements-ml-ttm.txt وتنزيل أوزان النموذج عند أول طلب، ويحتاج 512 شمعة.") }
    var unifiedComparisonText by remember { mutableStateOf("المقارنة الموحدة تفصل نماذج تصنيف الاتجاه عن نماذج توقع السعر، ولا تخلط مقاييسهما.") }
    var forecastEvaluationText by remember { mutableStateOf("التقييم المتدرج يقارن التوقع بالسعر الذي تحقق لاحقًا باستخدام MAE وsMAPE ودقة الاتجاه.") }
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
                        exnessStreamStatusText = "بث الأسعار متصل عبر Cloudflare وExness (الحساب ${arabicModeLabel(liveAccountMode)})."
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
                        exnessStreamStatusText = "بث Exness للأسعار والأحداث متصل (الحساب ${arabicModeLabel(liveAccountMode)})."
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
    // The demo sizes for a real sweep; the funded account stays small enough that a wrong
    // lot is a lesson rather than a loss. Each mode remembers its own value.
    fun positionValueKey(mode: String) = "live_position_value_" + mode
    fun storedPositionValue(mode: String): String = prefs.getString(positionValueKey(mode), "")?.takeIf { it.isNotBlank() }
        ?: if (mode == "real") "10.00" else "5000.00"
    var liveVolume by remember { mutableStateOf(storedPositionValue(prefs.getString("live_account_mode", "demo") ?: "demo")) }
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
    var liveStateLoading by remember { mutableStateOf(false) }

    var liveResearchOnly by remember { mutableStateOf(false) }
    var liveExecutionBlocker by remember { mutableStateOf("") }
    var armWarning by remember { mutableStateOf<String?>(null) }

    fun armLiveSession() {
        val accountLabel = if (liveAccountMode == "real") "الحساب الحقيقي" else "الحساب التجريبي"
        // One path for both accounts: the card arms Demo on the tap, and the Real dialog
        // calls the same function once the token is in place.
        if (liveBusy || liveArmed) return
        if (!LiveArmingGate.canArm(liveAccountMode, liveConfirmToken, liveBusy, liveArmed,
                scanAllAssets, liveInstrument, liveTimeframe)) {
            liveStatusText = if (liveAccountMode == "real")
                "الحساب الحقيقي يحتاج رمز تأكيد التنفيذ (32 حرفًا على الأقل) قبل التشغيل."
            else "اختار أداة أو إطارًا قبل التشغيل."
            return
        }
        liveBusy = true
        armWarning = null
        if (!canPostTradeNotifications(context)) {
            // Ask here rather than in another composable's scope: the launcher lives on the
            // activity, and a missing permission must not stop the request that follows.
            if (Build.VERSION.SDK_INT >= 33) {
                (context as? android.app.Activity)?.let { activity ->
                    androidx.core.app.ActivityCompat.requestPermissions(
                        activity,
                        arrayOf(android.Manifest.permission.POST_NOTIFICATIONS),
                        NOTIFICATION_PERMISSION_REQUEST,
                    )
                }
            }
        }
        liveStatusText = "جارٍ تفعيل $accountLabel…"
        scope.launch {
            TradeApiClient.setApiToken(backendApiToken)
            val result = withContext(Dispatchers.IO) { runCatching {
                TradeApiClient.ensureServerReady(baseUrl)
                val score = liveMinScore.toIntOrNull()?.coerceIn(50, 100) ?: error("أدخل حد إشارة بين 50 و100")
                val vol = liveVolume.toBigDecimalOrNull() ?: error("أدخل قيمة صفقة صحيحة")
                require(vol > java.math.BigDecimal.ZERO) { "قيمة الصفقة يجب أن تكون أكبر من صفر" }
                if (!scanAllAssets) {
                    val preflight = TradeApiClient.exnessLivePreflight(baseUrl, liveInstrument, liveAccountMode)
                    if (!preflight.optBoolean("connection_read_verified", false)) error("لم ينجح فحص الحساب للقراءة فقط")
                    val blockers = preflight.optJSONArray("readiness_blockers")
                    if (blockers != null && blockers.length() > 0) error("الحساب غير جاهز: ${blockers.toString()}")
                }
                // Notifications are a convenience, not a precondition: a phone that cannot
                // raise one still arms, and the card says so instead of refusing the tap.
                val attempt = ArmAttempt(notificationsAllowed = canPostTradeNotifications(context)) {
                    TradeApiClient.autoLiveStart(
                        baseUrl, liveConfirmToken, liveAccountMode, liveInstrument, liveTimeframe,
                        score, liveVolume, scanAllAssets = scanAllAssets,
                        requireTradeApproval = !realAutoExecuteWithoutApproval
                    )
                }
                val startStatus = attempt.run()
                armWarning = attempt.warning
                startStatus
            } }
            result.onSuccess { status ->
                liveArmed = status.optBoolean("armed", false)
                liveResearchOnly = status.optBoolean("research_only", false)
                liveExecutionBlocker = status.optString("execution_blocker")
                    .ifBlank { status.optString("start_notice").ifBlank { status.optString("halted_reason") } }
                prefs.edit().putBoolean("live_research_only", liveResearchOnly)
                    .putString("live_execution_blocker", liveExecutionBlocker).apply()
                TradeDashboardWidget.updateAll(context)
                liveStatusText = when {
                    liveResearchOnly -> "تم تشغيل $accountLabel للبحث فقط؛ لا توجد صفقات أو أوامر تداول. ${liveExecutionBlocker.ifBlank { "بوابة التنفيذ غير مستوفاة" }}"
                    liveArmed -> "تم تشغيل $accountLabel. ${if (realAutoExecuteWithoutApproval) "التنفيذ تلقائي للفرص المؤهلة" else "كل صفقة تنتظر موافقتك قبل الإرسال"}. ${if (scanAllAssets) "فحص جميع الأصول مفعّل" else "الفحص المحدد مفعّل"}."
                    else -> "لم يؤكد الخادم تفعيل المحرك."
                }
                armWarning?.let { warning -> liveStatusText = liveStatusText + " " + warning }
                if (liveArmed) {
                    SecureTokenStore.saveTradeConfirmation(context, liveConfirmToken)
                    prefs.edit().putBoolean("live_auto_monitor_enabled", true)
                        .putBoolean("live_scan_all_assets", scanAllAssets).apply()
                    TradeOpportunityService.start(context)
                    val notificationBody = if (liveResearchOnly)
                        "وضع بحث فقط؛ لا توجد أوامر تداول. السبب: ${liveExecutionBlocker.ifBlank { "بوابة التنفيذ غير مستوفاة" }}"
                    else if (realAutoExecuteWithoutApproval) "التنفيذ تلقائي للفرص المؤهلة بعد اجتياز جميع فحوص الخادم."
                    else "كل صفقة تنتظر موافقتك قبل إرسالها."
                    postLiveTradingNotification(context, "حالة المحرك · $accountLabel", notificationBody)
                }
            }.onFailure { error ->
                liveStatusText = when {
                    error.message == BlitzSleepGate.USER_MESSAGE -> BlitzSleepGate.USER_MESSAGE
                    error is BrokerThrottledException -> error.message
                        ?: BrokerThrottledException.throttleMessage(60)
                    else -> "لم يتم التفعيل: ${error.message ?: "راجع إعدادات الخادم"}. لم نرسل أمر صفقة."
                }
            }
            liveBusy = false
        }
    }

    var accountSaveBusy by remember { mutableStateOf(false) }
    var accountSaveStatus by remember { mutableStateOf("بيانات الحساب تُحفظ على الخادم المشفر.") }
    var realAccountSummary by remember { mutableStateOf("لم يتم تحميل رصيد الحساب الحقيقي بعد.") }
    var demoAccountSummary by remember { mutableStateOf("لم يتم تحميل رصيد الحساب التجريبي بعد.") }
    var realAccountSnapshot by remember { mutableStateOf<JSONObject?>(null) }
    var demoAccountSnapshot by remember { mutableStateOf<JSONObject?>(null) }
    var realAccountSnapshotUpdatedAt by remember { mutableStateOf("") }
    var demoAccountSnapshotUpdatedAt by remember { mutableStateOf("") }

    fun stopMonitoring() {
        if (liveBusy) return
        scope.launch {
            liveBusy = true
            val result = withContext(Dispatchers.IO) { runCatching {
                TradeApiClient.setApiToken(backendApiToken)
                TradeApiClient.autoLiveStop(baseUrl)
            } }
            result.onSuccess {
                liveArmed = false
                liveStatusText = "تم إيقاف المراقبة والتنفيذ."
            }.onFailure {
                liveStatusText = "تعذر الإيقاف: " + (it.message ?: "خطأ اتصال")
            }
            liveBusy = false
        }
    }

    // One switch for the account the project runs on. While the server is reachable the
    // server owns the switch: it stops both sessions and keeps their separate progress.
    fun selectAccountMode(target: String) {
        if (target == liveAccountMode || liveBusy) return
        prefs.edit().putString(positionValueKey(liveAccountMode), liveVolume.trim()).apply()
        liveVolume = storedPositionValue(target)
        if (!serverConnected || backendApiToken.isBlank()) {
            liveAccountMode = target
            prefs.edit().putString("live_account_mode", target).apply()
            manualRefreshTrigger++
            return
        }
        scope.launch {
            liveBusy = true
            val switched = withContext(Dispatchers.IO) { runCatching {
                TradeApiClient.setApiToken(backendApiToken)
                TradeApiClient.autoLiveSelectAccount(baseUrl, target)
            } }
            switched.onSuccess { status ->
                liveAccountMode = target
                liveArmed = status.optBoolean("armed", false)
                realAutoExecuteWithoutApproval = !status.optBoolean("require_trade_approval", true)
                liveAccountCurrency = prefs.getString("${target}_account_currency", liveAccountCurrency) ?: liveAccountCurrency
                prefs.edit().putString("live_account_mode", target)
                    .putString("live_account_currency", liveAccountCurrency)
                    .putBoolean("real_auto_execute_without_approval", realAutoExecuteWithoutApproval).apply()
                liveStatusText = "تم اختيار الحساب ${arabicModeLabel(target)} بأمان. أُوقفت الجلستان وحُفظ التقدم؛ أعد التشغيل يدويًا بعد المراجعة. لم تُرسل أي صفقة."
                manualRefreshTrigger++
            }.onFailure {
                liveStatusText = "تعذر التبديل إلى الحساب ${arabicModeLabel(target)}: " + (it.message ?: "تحقق من إعداد الحساب")
            }
            liveBusy = false
        }
    }

    fun setAutomaticApproval(enabled: Boolean) {
        val previous = realAutoExecuteWithoutApproval
        realAutoExecuteWithoutApproval = enabled
        prefs.edit().putBoolean("real_auto_execute_without_approval", enabled).apply()
        scope.launch {
            liveBusy = true
            val result = withContext(Dispatchers.IO) { runCatching {
                TradeApiClient.setApiToken(backendApiToken)
                TradeApiClient.autoLiveSetApprovalMode(
                    baseUrl, liveConfirmToken,
                    requireTradeApproval = !enabled,
                    accountMode = liveAccountMode,
                )
            } }
            result.onSuccess {
                liveStatusText = if (enabled) "التنفيذ التلقائي مفعّل للحساب ${arabicModeLabel(liveAccountMode)}." else "كل صفقة بتستنى موافقتك."
            }.onFailure {
                realAutoExecuteWithoutApproval = previous
                prefs.edit().putBoolean("real_auto_execute_without_approval", previous).apply()
                liveStatusText = "تعذر تغيير طريقة التنفيذ: " + (it.message ?: "خطأ اتصال")
            }
            liveBusy = false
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
            val summary = "الحساب ${arabicModeLabel(accountMode)} • الرصيد $balance $liveAccountCurrency • حقوق الملكية $equity • الهامش المستخدم $margin • الهامش الحر $freeMargin"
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
    var demoHistoryStatusText by remember { mutableStateOf("سجل الحساب التجريبي لم يُفحص بعد.") }
    var demoHistoryBusy by remember { mutableStateOf(false) }
    var realHistorySnapshot by remember { mutableStateOf<JSONObject?>(null) }
    var realHistoryStatusText by remember { mutableStateOf("سجل الحساب الحقيقي لم يُفحص بعد.") }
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
        if (activeScreen == "stats" && serverConnected && true) {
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
    var localRealReviewText by remember { mutableStateOf("لم تُشغّل مراجعة الحساب الحقيقي بالعقل المحلي بعد.") }
    var localRealReviewBusy by remember { mutableStateOf(false) }
    var localProjectReviewText by remember { mutableStateOf("لم تُشغّل مراجعة المشروع الشاملة بعد.") }
    var localProjectReviewBusy by remember { mutableStateOf(false) }
    var localStrategyReviewText by remember { mutableStateOf("لم تُشغّل مراجعة العقل المحلي لنتائج الحساب التجريبي بعد.") }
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
        if (activeScreen in setOf("notifications", "stats") && true) {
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
                delay(RequestPacing.FOREGROUND_STATUS_POLL_MS)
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
                supervisorStatusText = "الخادم رفض القراءة: المسار ده خارج التفويض وبيحتاج رمز إدارة على الخادم."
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
                    val demoSyncLabel = if (demoSync.optBoolean("enabled", false) && demoSync.optBoolean("demo_profile_configured", false)) "مزامنة سجل الحساب التجريبي مفعلة" else "مزامنة الحساب التجريبي بانتظار إعداد الحساب"
                    supervisorStatusText = when {
                        localReady -> "العقل المحلي جاهز على الخادم • llama.cpp • ${if (localWebSearch) "بحث إنترنت مباشر" else "بحث الإنترنت غير متاح"} • تحليل ومقترحات • التنفيذ بعد موافقتك • $demoSyncLabel"
                        localEnabled -> "العقل المحلي مفعّل لكنه غير جاهز حاليًا: $localReason • $demoSyncLabel"
                        hasConfiguredProvider && automaticReview.optBoolean("enabled", false) ->
                            "مراجعة AI بمزود واحد مع تدوير الاستخدام والبدائل • كل ${automaticReview.optInt("interval_seconds", 900) / 60} دقيقة • $demoSyncLabel"
                        hasAnyConfiguredProvider ->
                            "مزودات AI مُعدة، لكن لا يوجد مزود مسموح للمراجعة التلقائية حاليًا. تحقق من سياسة الحصة المجانية • $demoSyncLabel"
                        else -> "سجل المراقبة يعمل • العقل المحلي غير مفعّل ولم يتم إعداد مزود AI • $demoSyncLabel"
                    }
                    supervisorJournalText = "الأحداث: ${journal.optInt("events_recorded")} • إشارات الحساب التجريبي المرتبطة: ${journal.optInt("demo_candidate_attributions_recorded")} • صفقات الحساب التجريبي المغلقة: ${journal.optInt("demo_closed_trades_recorded")} • الاستراتيجيات: ${journal.optInt("strategies_tracked")} • التخزين الدائم: ${if (journal.optBoolean("durability_confirmed")) "مؤكد" else "غير مؤكد"}"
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
            if (true && supervisorStatusLoaded) {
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
                                    "demo" -> "التجريبي"
                                    "real" -> "الحقيقي"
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
                    if (true) {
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
                            .onFailure { realHistoryStatusText = "تعذر تحميل سجل الحساب الحقيقي: ${it.message}" }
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
                strategyConfigStatus = if (strategyConfig != null) "تم تحميل الإعدادات المحفوظة • الإصدار ${strategyConfig?.optInt("revision", 0)}" else "تعذر تحميل إعدادات الاستراتيجيات؛ الخادم رفض الطلب أو مش متاح."
                engineConfig = values[7] as? JSONObject
                engineConfigHistory = values[8] as? JSONArray ?: JSONArray()
                engineConfigStatus = if (engineConfig != null) "تم تحميل إعدادات المحركات • الإصدار ${engineConfig?.optInt("revision", 0)}" else "تعذر تحميل إعدادات المحركات؛ الخادم رفض الطلب أو مش متاح."
                demoOptimization = values[9] as? JSONObject
                realHistorySnapshot = values[10] as? JSONObject
                researchEvidence = values[11] as? JSONObject
                centralControllerStatus = values[12] as? JSONObject
                realHistorySnapshot?.let { snapshot ->
                    realHistoryStatusText = when (snapshot.optString("status")) {
                        "skipped_no_real_profile" -> "الحساب الحقيقي غير مربوط بعد."
                        "blocked_gateway_update_required" -> "عنوان بوابة Exness غير محفوظ أو غير صالح لهذا الحساب. أضِفه من إعدادات الخادم."
                        "disabled" -> "مزامنة سجل الحساب الحقيقي معطلة من إعدادات الخادم."
                        else -> "تم تحميل حالة سجل الحساب الحقيقي المنفصل؛ المزامنة للقراءة فقط."
                    }
                }
                demoOptimizationStatus = if (demoOptimization != null) "مقترحات تحسين منفصلة للحساب المحدد • لا تغييرات تلقائية" else "لا توجد بيانات كافية أو تعذر تحميل الاقتراحات."
                statsLoadText = if (adminToken.isBlank()) {
                    "تم تحميل أداء المحركات ومزودي AI. نتائج الاستراتيجيات وسجل مراجعات AI بتظهر لو الخادم سمح بالمسار."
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
            if (true) {
                strategyConfigStatus = "جارٍ تحميل إعدادات الحساب المحدد..."
            }
            if (activeScreen == "ai" && true) localAiStatusLoading = true
            val dashboardData = withContext(Dispatchers.IO) {
                TradeApiClient.setApiToken(backendApiToken)
                Triple(
                    runCatching { TradeApiClient.modelRuntimeStatus(baseUrl) }.getOrNull(),
                    runCatching { TradeApiClient.aiProviderStatus(baseUrl) }.getOrNull(),
                    if (true) runCatching {
                        TradeApiClient.getStrategyConfig(baseUrl, adminToken, liveAccountMode)
                    }.getOrNull() else null
                )
            }
            dashboardData.first?.let { statsRuntime = it }
            dashboardData.second?.let { statsProviders = it }
            if (true) {
                dashboardData.third?.let {
                    strategyConfig = it
                    strategyConfigStatus = "تم تحميل إعدادات الحساب المحدد • الإصدار ${it.optInt("revision", 0)}"
                } ?: run {
                    strategyConfigStatus = "تعذر تحميل إعدادات الحساب المحدد؛ لم يتم عرض إعدادات الحساب السابق."
                }
            }
            if (activeScreen == "ai" && true) {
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
            if (true) {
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
                analysisHistoryStatus = "سجل التحليل بيتقرأ من الخادم؛ لو مفيش بيانات ظاهرة فالمسار مرفوض أو السجل فاضي."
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
        val cacheKey = "exness_universe_cache_$exnessAccountMode"
        val cachedText = prefs.getString(cacheKey, null)
        val cachedAt = prefs.getLong("${cacheKey}_at", 0L)
        val manual = exnessUniverseAuditTrigger > 0
        // A cached list is the list: an account's instrument universe does not change between
        // launches, and probing it one instrument at a time every two seconds is the traffic
        // that earned the broker 429.
        if (!manual && cachedText != null && RequestPacing.universeCacheFresh(cachedAt, System.currentTimeMillis())) {
            exnessUniverseAuditText = cachedText
            exnessUniverseNextCursor = 0
            return@LaunchedEffect
        }
        exnessUniverseAuditText = if (manual) "جارٍ تحديث قائمة أدوات Exness عند الطلب…" else "جارٍ تحميل أدوات Exness…"
        val result = withContext(Dispatchers.IO) {
            runCatching {
                TradeApiClient.exnessInstrumentUniverse(
                    baseUrl, exnessAccountMode, cursor = 0, batchSize = 10,
                    refresh = manual, probeHistoricalData = false,
                )
            }
        }
        result.onSuccess { payload ->
            val instruments = payload.optJSONArray("instruments") ?: JSONArray()
            val rows = (0 until instruments.length()).mapNotNull { index ->
                instruments.optJSONObject(index)?.let { item ->
                    val symbolName = item.optString("instrument", "?")
                    val category = item.optString("category", "unknown")
                    val tradeOk = item.optBoolean("trade_supported_by_conditions", false)
                    val tradeLabel = if (tradeOk) "الشروط الأساسية متاحة - تحتاج فحصًا مسبقًا"
                        else "مستبعد: ${item.optString("trade_reason", "غير معروف")}"
                    "$symbolName | ${item.optString("market_class", "unverified")} | $category | $tradeLabel"
                }
            }
            val text = "أدوات Exness: ${payload.optInt("universe_count")} أداة على الحساب · " +
                "المعروض ${payload.optInt("instrument_count")} · القائمة محفوظة محليًا وتُحدَّث عند الطلب فقط." +
                "\n" + rows.joinToString("\n") +
                "\n\nالأسهم والمؤشرات غير مدعومة في Trader API الحالية. الفحص للقراءة فقط ولا يرسل أوامر تداول."
            exnessUniverseAuditText = text
            exnessUniverseNextCursor = payload.optInt("next_cursor", 0)
            prefs.edit().putString(cacheKey, text)
                .putLong("${cacheKey}_at", System.currentTimeMillis()).apply()
        }.onFailure { error ->
            exnessUniverseAuditText = when (error) {
                is BrokerThrottledException -> error.message ?: BrokerThrottledException.throttleMessage(60)
                else -> "تعذر تحميل أدوات Exness: ${error.message ?: "خطأ اتصال"}. هيتعاد عند الطلب."
            }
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
                        if (!payload.optBoolean("configured", true)) "ملف الحساب الحقيقي من Exness غير مهيأ. الحساب التجريبي يعمل بصورة مستقلة."
                        else "${payload.optString("account_name", "الحساب الحقيقي")} • الرصيد ${payload.optString("balance")} ${payload.optString("currency")} • حقوق الملكية ${payload.optString("equity")} • الهامش المستخدم ${payload.optString("used_margin")}"
                    } ?: "تعذر تحديث الحساب الحقيقي؛ تحقق من اتصال الخادم."
                    demoAccountSummary = demo?.let { payload ->
                        if (!payload.optBoolean("configured", true)) "ملف الحساب التجريبي من Exness غير مهيأ."
                        else "${payload.optString("account_name", "الحساب التجريبي من Exness")} • الرصيد ${payload.optString("balance")} ${payload.optString("currency")} • حقوق الملكية ${payload.optString("equity")}"
                    } ?: "تعذر تحديث الحساب التجريبي؛ تحقق من اتصال الخادم."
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
        while (true) {
            serverStatusTitle = if (serverConnected) "الخادم متصل" else "جارٍ الاتصال بالخادم"
            serverStatusDetail = if (serverConnected) "يتم التحقق من استمرار الاتصال…" else "قد يكون الخادم نائمًا ويحتاج بعض الوقت للاستيقاظ."
            val result = withContext(Dispatchers.IO) {
                runCatching {
                    TradeApiClient.ensureServerReady(baseUrl) {
                        scope.launch {
                            serverStatusTitle = "جارٍ تجهيز الخادم"
                            serverStatusDetail = "بجهز السيرفر، ثانية"
                        }
                    }
                }
            }
            connectionProbeDone = true
            result.onSuccess { latency ->
                connectionNeedsFix = false
                val hadConnectionState = prefs.contains("last_server_connected")
                val wasConnected = prefs.getBoolean("last_server_connected", false)
                serverConnected = true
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
                val failureText = (error.message ?: "").lowercase()
                if (failureText.contains("401") || failureText.contains("unauthorized") || failureText.contains("authentication")) {
                    connectionNeedsFix = true
                }
                if (serverConnected) wakeStartedAt = System.currentTimeMillis()
                val isBlitzAsleep = error is BlitzServerAsleepException ||
                    error.message == BlitzSleepGate.USER_MESSAGE
                if (isBlitzAsleep) {
                    serverStatusTitle = "جارٍ تجهيز الخادم"
                    serverStatusDetail = BlitzSleepGate.USER_MESSAGE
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
                        "نحاول الاتصال بالخادم تلقائيًا. قد يستغرق تشغيل الاستضافة بعض الوقت."
                    } else {
                        "تعذر الاتصال بالخادم الآن. تحقق من الإنترنت وحاول إعادة الفحص."
                    }
                }
                retryDelayMs = if (waking) 5_000L else 30_000L
            }
            if (result.exceptionOrNull()?.message == BlitzSleepGate.USER_MESSAGE || result.exceptionOrNull() is BlitzServerAsleepException) return@LaunchedEffect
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
                        payload.optBoolean("research_only", false) -> "جلسة الحساب التجريبي بحثية للقراءة فقط؛ لا توجد موافقات تنفيذ."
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
                            "الحساب: ${if (mode == "real") "حقيقي" else "تجريبي"} • ${status.optString("instrument")} • راجع حالة التنفيذ النهائية في Exness."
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
                        if (!payload.optBoolean("configured", true)) "ملف الحساب الحقيقي من Exness غير مهيأ. الحساب التجريبي يعمل بصورة مستقلة."
                        else "${payload.optString("account_name", "الحساب الحقيقي")} • الرصيد ${payload.optString("balance")} ${payload.optString("currency")} • حقوق الملكية ${payload.optString("equity")} • الهامش المستخدم ${payload.optString("used_margin")}"
                    } ?: "تعذر تحديث الحساب الحقيقي؛ تحقق من اتصال الخادم."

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
                        demoAccountSummary = if (!it.optBoolean("configured", true)) "ملف الحساب التجريبي من Exness غير مهيأ."
                        else "${it.optString("account_name", "الحساب التجريبي من Exness")} • الرصيد ${it.optString("balance")} ${it.optString("currency")} • حقوق الملكية ${it.optString("equity")}"
                    } ?: run { demoAccountSummary = "تعذر تحديث الحساب التجريبي؛ تحقق من اتصال الخادم." }
                }
            }

            pollCount++
            delay(RequestPacing.FOREGROUND_STATUS_POLL_MS)
        }
    }


    // Historical broker deals are fetched separately for the currently selected
    // account profile. This is not the execution-request journal.
    LaunchedEffect(serverConnected, baseUrl, backendApiToken, historyAccountMode, manualRefreshTrigger, activeScreen) {
        if (activeScreen != "trades" || !serverConnected || baseUrl.isBlank() || backendApiToken.isBlank()) {
            return@LaunchedEffect
        }
        // Read once per visit and on manual refresh. Deal history on a timer is exactly the
        // polling that earns a broker throttle, and the trades screen does not change while
        // the user is not looking at it.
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
                "لا توجد أحداث تاريخية في الفترة المعروضة للحساب ${arabicModeLabel(mode)}."
            } else {
                "الحساب ${arabicModeLabel(mode)} • ${loaded.size} حدثًا • $rangeLabel."
            }
        }.onFailure { error ->
            brokerDealsMessage = when (error) {
                is BrokerThrottledException -> (error.message ?: "") + " · مش هيتبعت طلب تاني قبل كده"
                else -> "تعذر تحميل سجل Exness التاريخي: ${error.message ?: "خطأ اتصال"}؛ اضغط تحديث لإعادة المحاولة."
            }
        }
    }

    Scaffold(
        containerColor = Color(0xFF050D17),
        // Without an explicit content color, Compose falls back to Color.Black for any Text that has no color.
        contentColor = MaterialTheme.colorScheme.onBackground,
        topBar = {
            TslTopBar(
                title = tslScreenTitle(activeScreen),
                mode = liveAccountMode,
                accountSuffix = (if (liveAccountMode == "demo") demoAccountSnapshot else realAccountSnapshot)
                    ?.optString("account_id_suffix"),
                connected = serverConnected,
                onAccountClick = { activeScreen = "settings" },
            )
        },
        bottomBar = {
            TslNavBar(active = TslTab.of(activeScreen), onSelect = { activeScreen = it.route })
        },
    ) { padding ->
        Box(Modifier.fillMaxSize().background(TslColors.Background).padding(padding)) {
            val activeSnapshot = if (liveAccountMode == "demo") demoAccountSnapshot else realAccountSnapshot
            val activeCurrency = activeSnapshot?.optString("currency")
                ?.takeIf { it.isNotBlank() }
                ?: liveAccountCurrency.takeIf { it.isNotBlank() && it != "—" }
            when {
                activeScreen == "ai" -> TslChatScreen(
                    messages = aiChatMessages,
                    input = aiChatInput,
                    busy = aiChatBusy,
                    status = aiChatStatus,
                    onInputChange = { aiChatInput = it },
                    onSend = {
                        val message = aiChatInput.trim()
                        if (message.isNotEmpty() && !aiChatBusy) {
                            aiChatInput = ""
                            aiChatMessages = aiChatMessages + ("user" to message)
                            aiChatBusy = true
                            scope.launch {
                                val history = JSONArray()
                                aiChatMessages.takeLast(10).forEach { (role, body) ->
                                    history.put(JSONObject().put("role", role).put("content", body))
                                }
                                val result = withContext(Dispatchers.IO) { runCatching {
                                    TradeApiClient.setApiToken(backendApiToken)
                                    TradeApiClient.chatWithAI(baseUrl, adminToken, aiChatProvider.ifBlank { "auto" }, history)
                                } }
                                result.onSuccess { payload ->
                                    val reply = payload.optString("reply").ifBlank { payload.optString("content") }
                                    aiChatMessages = aiChatMessages + ("assistant" to reply.ifBlank { "مفيش رد من الخادم." })
                                    aiChatStatus = "الرد من حالة الخادم · مش توصية تنفيذ"
                                }.onFailure { error ->
                                    aiChatMessages = aiChatMessages + ("assistant" to ("تعذر الرد: " + (error.message ?: "خطأ اتصال")))
                                }
                                aiChatBusy = false
                            }
                        }
                    },
                )
                TslTab.of(activeScreen) == TslTab.Home -> if (backendApiToken.isBlank() || connectionNeedsFix) {
                    TslConnectScreen(
                        serverAddress = baseUrl,
                        appKey = backendApiToken,
                        status = if (backendApiToken.isBlank()) "" else serverStatusDetail,
                        busy = false,
                        onAppKeyChange = { backendApiToken = it },
                        onConnect = {
                            val typed = backendApiToken.trim()
                            if (typed.length >= 32) {
                                SecureTokenStore.saveApiToken(context, typed)
                                backendApiToken = typed
                                connectionNeedsFix = false
                                serverProbeTrigger++
                                manualRefreshTrigger++
                            } else {
                                serverStatusDetail = "مفتاح التطبيق لازم يكون 32 حرفًا على الأقل."
                            }
                        },
                    )
                } else {
                    TslHomeScreen(
                        accountMode = liveAccountMode,
                        currency = activeCurrency,
                        snapshot = activeSnapshot,
                        lastUpdate = if (liveAccountMode == "demo") demoAccountSnapshotUpdatedAt else realAccountSnapshotUpdatedAt,
                        monitorLine = if (liveArmed) "المراقبة شغالة · $monitorStatusMessage" else "المراقبة متوقفة · $monitorStatusMessage",
                        monitorHealthy = serverConnected,
                        candidate = pendingTradeCandidate,
                        candidateNotice = pendingTradeMessage,
                        candidateBusy = tradeDecisionBusy,
                        readinessConfirmed = null,
                        readinessTotal = null,
                        bestSignal = pendingTradeCandidate,
                        bestSignalNote = if (pendingTradeCandidate == null) pendingTradeMessage else "إشارة الخادم الأخيرة للحساب ${arabicModeLabel(liveAccountMode)}",
                        todayPnl = null,
                        tradesCount = brokerDealItems.size.takeIf { it > 0 },
                        chatUnread = 0,
                        sleepNote = serverStatusDetail.ifBlank { "الاتصال بيتفحص تلقائيًا." },
                        onApprove = {
                            val candidate = pendingTradeCandidate
                            if (candidate != null && !tradeDecisionBusy) {
                                tradeDecisionBusy = true
                                scope.launch {
                                    val result = withContext(Dispatchers.IO) { runCatching {
                                        TradeApiClient.setApiToken(backendApiToken)
                                        TradeApiClient.autoLiveApprove(
                                            baseUrl, liveConfirmToken,
                                            candidate.optString("candidate_id"),
                                            CandidateAccountMode.resolve(candidate.optString("account_mode"), liveAccountMode),
                                        )
                                    } }
                                    result.onSuccess {
                                        pendingTradeCandidate = null
                                        pendingTradeMessage = "تم إرسال الموافقة إلى الخادم؛ راجع سجل التنفيذ."
                                    }.onFailure {
                                        pendingTradeMessage = "تعذرت الموافقة: " + (it.message ?: "خطأ اتصال")
                                    }
                                    tradeDecisionBusy = false
                                }
                            }
                        },
                        onReject = {
                            val candidate = pendingTradeCandidate
                            if (candidate != null && !tradeDecisionBusy) {
                                tradeDecisionBusy = true
                                scope.launch {
                                    val result = withContext(Dispatchers.IO) { runCatching {
                                        TradeApiClient.setApiToken(backendApiToken)
                                        TradeApiClient.autoLiveReject(
                                            baseUrl,
                                            candidate.optString("candidate_id"),
                                            CandidateAccountMode.resolve(candidate.optString("account_mode"), liveAccountMode),
                                        )
                                    } }
                                    result.onSuccess {
                                        pendingTradeCandidate = null
                                        pendingTradeMessage = "تم رفض الفرصة؛ لم يُرسل أي أمر."
                                    }.onFailure {
                                        pendingTradeMessage = "تعذر الرفض: " + (it.message ?: "خطأ اتصال")
                                    }
                                    tradeDecisionBusy = false
                                }
                            }
                        },
                        onOpenTrades = { activeScreen = "trades" },
                        onOpenPerformance = { activeScreen = "stats" },
                        onOpenChat = { activeScreen = "ai" },
                        onOpenAlerts = { activeScreen = "notifications" },
                        armed = liveArmed,
                        armedKnown = autoLiveStatusPayload != null || liveArmed,
                        controlBusy = liveBusy,
                        controlNote = liveStatusText,
                        onSelectMode = { selectAccountMode(it) },
                        onToggleMonitoring = {
                            // Demo arms on the tap: the card already shows the account and the
                            // execution mode, so the dialog only exists where it is required,
                            // which is Real and its confirmation token.
                            when {
                                liveArmed -> stopMonitoring()
                                liveAccountMode == "real" -> showLiveTradingSettings = true
                                else -> armLiveSession()
                            }
                        },
                        onManageTrading = { showLiveTradingSettings = true },
                        autoExecute = if (autoLiveStatusPayload != null || liveArmed) !realAutoExecuteWithoutApproval else null,
                        realLocked = liveAccountMode == "real" && liveExecutionBlocker.isNotBlank(),
                        realLockNote = liveExecutionBlocker,
                        onSetAutoExecute = { enabled -> setAutomaticApproval(enabled) },
                    )
                }
                TslTab.of(activeScreen) == TslTab.Trades -> TslTradesScreen(
                    accountMode = liveAccountMode,
                    snapshot = activeSnapshot,
                    pendingCount = if (pendingTradeCandidate != null) 1 else 0,
                    openPositions = (0 until (activeSnapshot?.optJSONArray("open_positions")?.length() ?: 0))
                        .mapNotNull { activeSnapshot?.optJSONArray("open_positions")?.optJSONObject(it) },
                    closedItems = brokerDealItems,
                    historyItems = liveJournalItems,
                    staleBanner = if (serverConnected) null else serverStatusDetail.ifBlank { "الخادم مش متصل." },
                    summary = null,
                    summaryNote = brokerDealsMessage,
                    lastSync = if (liveAccountMode == "demo") demoAccountSnapshotUpdatedAt else realAccountSnapshotUpdatedAt,
                    onOpenSettings = { activeScreen = "settings" },
                )
                TslTab.of(activeScreen) == TslTab.Analysis -> TslAnalysisScreen(
                    accountMode = liveAccountMode,
                    demoAvailable = true,
                    realAvailable = true,
                    analysis = analysisHistoryItems.optJSONObject(0),
                    analysisNote = analysisHistoryStatus,
                    closedItems = brokerDealItems,
                    performanceNote = statsLoadText,
                    strategyFamilies = familyRows(strategyConfig),
                    engines = engineRows(engineConfig),
                    readiness = null,
                    readinessNote = "مفيش درجة جاهزية من الخادم لسه · الخادم بيبعت الدرجة لما فحوص الجاهزية تخلص",
                    onSelectMode = { selectAccountMode(it) },
                    onOpenChat = { activeScreen = "ai" },
                    startOnPerformance = activeScreen == "stats",
                )
                TslTab.of(activeScreen) == TslTab.Alerts -> TslAlertsScreen(
                    filters = listOf("الكل" to supervisorEvents.length()),
                    selectedFilter = 0,
                    events = (0 until supervisorEvents.length()).mapNotNull { index ->
                        supervisorEvents.optJSONObject(index)?.let { event ->
                            JSONObject()
                                .put("title", event.optString("event_type"))
                                .put("summary", event.optString("payload"))
                                .put("time", event.optString("created_at"))
                                .put("severity", event.optString("severity"))
                        }
                    },
                    note = "أحداث الخادم المحفوظة.",
                    onSelectFilter = { },
                )
                else -> TslSettingsScreen(
                    accountMode = liveAccountMode,
                    demo = AccountSettingsState(
                        suffix = demoAccountSnapshot?.optString("account_id_suffix"),
                        configured = exnessLiveStatusPayload?.optJSONObject("account_profiles_configured")?.optBoolean("demo") == true,
                        lastCheck = if (demoAccountSnapshot != null) "آخر فحص ${demoAccountSnapshotUpdatedAt.ifBlank { "—" }}" else "مفيش فحص مسجل",
                        lastCheckOk = demoAccountSnapshot?.optBoolean("connection_verified"),
                        detail = demoAccountSnapshot?.optString("status").orEmpty(),
                        executionNote = "",
                        keyHint = maskedKeyHint(demoAccountSnapshot?.optString("account_id_suffix")),
                    ),
                    real = AccountSettingsState(
                        suffix = realAccountSnapshot?.optString("account_id_suffix"),
                        configured = exnessLiveStatusPayload?.optJSONObject("account_profiles_configured")?.optBoolean("real") == true,
                        lastCheck = if (realAccountSnapshot != null) "آخر فحص ${realAccountSnapshotUpdatedAt.ifBlank { "—" }}" else "مفيش فحص مسجل",
                        lastCheckOk = realAccountSnapshot?.optBoolean("connection_verified"),
                        detail = realAccountSnapshot?.optString("status").orEmpty(),
                        executionNote = if (liveAccountMode == "real" && liveExecutionBlocker.isNotBlank()) "التنفيذ مقفول · $liveExecutionBlocker" else "التنفيذ مقفول من الخادم",
                        keyHint = maskedKeyHint(realAccountSnapshot?.optString("account_id_suffix")),
                    ),
                    limits = exnessLiveStatusPayload?.optJSONObject("live_controls"),
                    limitsNote = exnessLiveStatusPayload?.optJSONObject("limits")?.optString("max_daily_loss_pct")
                        ?.let { "حد الخسارة اليومي من الخادم: $it" }.orEmpty(),
                    stopBusy = liveBusy,
                    appInputs = emptyMap(),
                    versionLabel = "v${BuildConfig.VERSION_NAME}",
                    onEditAccount = { showAccountSettings = true },
                    onTestAccount = { mode ->
                        scope.launch {
                            liveBusy = true
                            val result = withContext(Dispatchers.IO) { runCatching {
                                TradeApiClient.setApiToken(backendApiToken)
                                TradeApiClient.testExnessAccountProfile(baseUrl, mode)
                            } }
                            result.onSuccess {
                                if (mode == "demo") demoAccountSnapshotUpdatedAt = nowClockLabel() else realAccountSnapshotUpdatedAt = nowClockLabel()
                                liveStatusText = "اختبار الاتصال: " + it.optString("status", "تم")
                            }.onFailure { liveStatusText = "تعذر اختبار الاتصال: " + (it.message ?: "خطأ اتصال") }
                            liveBusy = false
                        }
                    },
                    onStop = { stopMonitoring() },
                    onSelectMode = { selectAccountMode(it) },
                    armed = liveArmed,
                    onManageTrading = { showLiveTradingSettings = true },
                )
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
                        UiMetricCard("الملف", arabicModeLabel(exnessAccountMode), "ملف الحساب المحدد", Color(0xFF6BBEFF), Modifier.weight(1f))
                        UiMetricCard("الخادم", if (serverConnected) "متصل" else "غير متصل", "اتصال التطبيق", if (serverConnected) Color(0xFF42DDAA) else Color(0xFFFF7187), Modifier.weight(1f))
                    }
                    Text("بيانات الاتصال وحساب Exness.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = exnessAccountMode == "demo", onClick = { exnessAccountMode = "demo"; exnessUniverseNextCursor = prefs.getInt("exness_universe_cursor_demo", 0); exnessUniverseAuditTrigger++ }, label = { Text("تجريبي") })
                        FilterChip(selected = exnessAccountMode == "real", onClick = { exnessAccountMode = "real"; exnessUniverseNextCursor = prefs.getInt("exness_universe_cursor_real", 0); exnessUniverseAuditTrigger++ }, label = { Text("حقيقي") })
                    }
                    Text("الخادم الافتراضي: Cloudflare Worker", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                    OutlinedTextField(value = baseUrl, onValueChange = { baseUrl = it; prefs.edit().putString("backend_url", it.trim()).apply() }, label = { Text("رابط خادم API") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = backendApiToken, onValueChange = { backendApiToken = it; SecureTokenStore.saveApiToken(context, it); TradeApiClient.setApiToken(it) }, label = { Text("TSL_API_TOKEN") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    Divider()
                    Text("بيانات Exness API", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
                    OutlinedTextField(value = exnessApiKeyInput, onValueChange = { exnessApiKeyInput = it }, label = { Text("API Key") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessPrivateKeyInput, onValueChange = { exnessPrivateKeyInput = it }, label = { Text("Private Key (الصق المفتاح كاملًا)") }, minLines = 3, maxLines = 6, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessAccountIdInput, onValueChange = { exnessAccountIdInput = it }, label = { Text("Account ID") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Text(exnessUniverseAuditText, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Button(
                        enabled = !accountSaveBusy && exnessApiKeyInput.isNotBlank() &&
                            exnessPrivateKeyInput.isNotBlank() && exnessAccountIdInput.isNotBlank(),
                        onClick = {
                            accountSaveBusy = true
                            accountSaveStatus = "جارٍ حفظ ملف Exness للحساب ${arabicModeLabel(exnessAccountMode)} على الخادم..."
                            scope.launch {
                                val result = withContext(Dispatchers.IO) {
                                    runCatching {
                                        TradeApiClient.configureExnessAccountProfile(
                                            baseUrl, adminToken, exnessAccountMode,
                                            exnessApiKeyInput, exnessPrivateKeyInput, exnessAccountIdInput
                                        )
                                    }
                                }
                                result.onSuccess {
                                    exnessApiKeyInput = ""
                                    exnessPrivateKeyInput = ""
                                    exnessUniverseNextCursor = 0
                                    prefs.edit().remove("exness_universe_cursor_${exnessAccountMode}").apply()
                                    exnessUniverseAuditTrigger++
                                    accountSaveStatus = "تم حفظ ملف الحساب ${if (exnessAccountMode == "demo") "التجريبي" else "الحقيقي"} مشفرًا على الخادم. اختبر الاتصال من الزر المنفصل دون إعادة إدخال المفاتيح."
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
                                    onSuccess = { response ->
                                        if (response.optBoolean("connection_verified")) {
                                            "اتصال Exness ${exnessAccountMode.uppercase()} ناجح. قراءة الحساب تمت دون إرسال أوامر."
                                        } else {
                                            response.optString("message").ifBlank {
                                                "تعذر الاتصال بحساب Exness الآن. تحقق من إعدادات الحساب وحاول مرة أخرى."
                                            }
                                        }
                                    },
                                    onFailure = { it.message ?: "تعذر الاتصال بحساب Exness الآن. تحقق من إعدادات الحساب وحاول مرة أخرى." }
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

    LaunchedEffect(showLiveTradingSettings, liveAccountMode) {
        if (!showLiveTradingSettings || !serverConnected || backendApiToken.isBlank()) return@LaunchedEffect
        // Never render the buttons from an assumption: ask the server what the session is
        // doing before offering to start or stop it.
        liveStateLoading = true
        val refreshed = withContext(Dispatchers.IO) { runCatching {
            TradeApiClient.setApiToken(backendApiToken)
            TradeApiClient.autoLiveStatus(baseUrl, liveAccountMode)
        } }
        refreshed.onSuccess { status ->
            liveArmed = status.optBoolean("armed", false)
            liveResearchOnly = status.optBoolean("research_only", false)
            liveExecutionBlocker = status.optString("execution_blocker")
                .ifBlank { status.optString("halted_reason") }
        }.onFailure { error ->
            if (error is BrokerThrottledException) liveStatusText = error.message ?: ""
        }
        liveStateLoading = false
    }

    if (showLiveTradingSettings) {
        AlertDialog(
            onDismissRequest = { if (!liveBusy) showLiveTradingSettings = false },
            title = { Text("محرك التداول الآلي") },
            text = {
                Column(Modifier.heightIn(max = 560.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    UiSectionHeading("إعداد دورة التداول", "اختر الحساب وطريقة الموافقة وحدود البحث")
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        UiMetricCard("الحساب", if (liveAccountMode == "real") "حقيقي" else "تجريبي", "Exness", if (liveAccountMode == "demo") Color(0xFF6BBEFF) else Color(0xFFFFC36B), Modifier.weight(1f))
                        UiMetricCard("الموافقة", if (realAutoExecuteWithoutApproval) "تلقائي" else "يدوي", "قبل التنفيذ", if (realAutoExecuteWithoutApproval) Color(0xFFFFC36B) else Color(0xFF42DDAA), Modifier.weight(1f))
                    }
                    Text("جلسة واحدة نشطة بالتبادل؛ إعدادات وتقدم الحسابين التجريبي والحقيقي محفوظة بشكل مستقل.", style = MaterialTheme.typography.bodySmall)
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
                                            liveStatusText = "تم اختيار الحساب التجريبي بأمان. أُوقفت الجلستان وحُفظ التقدم؛ أعد التشغيل يدويًا بعد المراجعة. لم تُرسل أي صفقة."
                                        }.onFailure {
                                            liveStatusText = "تعذر التبديل إلى الحساب التجريبي: ${it.message ?: "تحقق من إعداد الحساب"}"
                                        }
                                        liveBusy = false
                                    }
                                }, enabled = serverConnected && backendApiToken.isNotBlank() && !liveBusy, label = { Text("الحساب التجريبي") })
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
                                            liveStatusText = "تم اختيار الحساب الحقيقي بأمان. أُوقفت الجلستان وحُفظ التقدم؛ أعد التشغيل يدويًا بعد المراجعة. لم تُرسل أي صفقة."
                                        }.onFailure {
                                            liveStatusText = "تعذر التبديل إلى الحساب الحقيقي: ${it.message ?: "تحقق من إعداد الحساب"}"
                                        }
                                        liveBusy = false
                                    }
                                }, enabled = serverConnected && backendApiToken.isNotBlank() && !liveBusy, label = { Text("Exness Real") })
                            }
                            Text(if (liveAccountMode == "demo") "الحساب التجريبي من Exness" else "الحساب الحقيقي من Exness • فحوص أمان إلزامية", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("طريقة تنفيذ الصفقات", fontWeight = FontWeight.SemiBold)
                            Text("حساب Exness ${liveAccountMode.uppercase()} • " + if (realAutoExecuteWithoutApproval) "تنفيذ تلقائي للفرص المؤهلة بعد التأكيد." else "يتطلب موافقتك على كل صفقة.", style = MaterialTheme.typography.bodySmall)
                        }
                        Switch(checked = realAutoExecuteWithoutApproval, enabled = !liveResearchOnly, onCheckedChange = { enabled -> if (enabled) showAutoExecutionConfirm = true else setAutomaticApproval(false) })
                    }
                    Text(if (liveAccountMode == "real") "الحساب الحقيقي محمي بفحوص الخادم والمخاطر." else "الحساب التجريبي يخضع لفحوص الخادم والمخاطر.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                    Surface(shape = MaterialTheme.shapes.large, color = Color(0xFF082A2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF12C995))) {
                        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                            Text("المسح والتحسين التلقائي", fontWeight = FontWeight.Bold, color = Color(0xFF35E6A7))
                            Text("كل أدوات Exness المدعومة عبر Trader API • 1m، 5m، 15m، 1h", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Text("تُراجع نتائج الحساب التجريبي ومراجعات الذكاء الاصطناعي تلقائيًا. تبقى تغييرات الإعدادات خاضعة لشروط التعلّم والتحقق قبل اعتمادها.",
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                    Text("الحماية تُفرض من الخادم ولا يستطيع AI تجاوزها. إيقاف المحرك يمنع الصفقات الجديدة ولا يغلق الصفقات المفتوحة.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (liveAccountMode == "real") {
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
                    } else {
                        Text("الحساب التجريبي بيشتغل بمفتاح التطبيق والتأكيد، من غير رمز تنفيذ.", style = MaterialTheme.typography.bodySmall, color = Color(0xFF70E8C0))
                    }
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
                    // Armed means stop is the live action and the engine is already on; the
                    // reverse is only true before the session starts.
                    if (liveArmed) {
                        Button(enabled = !liveBusy && !liveStateLoading, onClick = {
                            liveBusy = true
                            liveStatusText = "جارٍ إرسال أمر الإيقاف إلى الخادم…"
                            scope.launch {
                                val result = withContext(Dispatchers.IO) { runCatching {
                                    TradeApiClient.setApiToken(backendApiToken)
                                    TradeApiClient.autoLiveStop(baseUrl)
                                } }
                                result.onSuccess {
                                    liveArmed = false
                                    prefs.edit().putBoolean("live_auto_monitor_enabled", false).apply()
                                    TradeOpportunityService.stop(context)
                                    liveStatusText = "تم إيقاف فتح صفقات جديدة على الخادم."
                                }.onFailure {
                                    liveStatusText = "فشل الإيقاف: ${it.message ?: "خطأ اتصال"}"
                                }
                                liveBusy = false
                            }
                        }) { Text("إيقاف التداول") }
                        OutlinedButton(enabled = false, onClick = { }) { Text("المحرك شغال") }
                    } else {
                        Button(
                            enabled = !liveStateLoading && LiveArmingGate.canArm(
                                liveAccountMode, liveConfirmToken, liveBusy, liveArmed,
                                scanAllAssets, liveInstrument, liveTimeframe,
                            ),
                            onClick = {
                                if (liveAccountMode == "real") showLiveActivationConfirm = true
                                else armLiveSession()
                            },
                        ) { Text(if (liveAccountMode == "real") "تفعيل المحرك الحقيقي" else "تفعيل المحرك التجريبي") }
                        OutlinedButton(enabled = false, onClick = { }) { Text("المحرك متوقف") }
                    }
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
                    Text("الحجم: ${candidate.optString("volume", "—")} لوت • الدخول: ${candidate.optString("entry", "—")}")
                    Text(
                        "القيمة الفعلية: ${candidate.optString("notional", "—")} ${candidate.optString("account_currency")}" +
                            candidate.optString("margin").takeIf { it.isNotBlank() }
                                ?.let { " • الهامش المحجوز: $it ${candidate.optString("account_currency")}" }
                                .orEmpty()
                    )
                    candidate.optString("volume_clamped").takeIf { it == "minimum" || it == "cap" }?.let { clamped ->
                        // The clamp is the difference between the number he typed and the money
                        // that actually goes on the line, so it leads the dialog, not trails it.
                        Text(
                            if (clamped == "minimum")
                                "تنبيه: طلبت ${candidate.optString("requested_notional")} ${candidate.optString("account_currency")}، " +
                                    "لكن الحد الأدنى للأداة يفتح صفقة بقيمة ${candidate.optString("notional")} ${candidate.optString("account_currency")} " +
                                    "(${candidate.optString("volume")} لوت). اللي بتوافق عليه هو القيمة دي."
                            else
                                "تنبيه: طلبت ${candidate.optString("requested_notional")} ${candidate.optString("account_currency")}، " +
                                    "لكن سقف الحساب يسمح بـ ${candidate.optString("volume_cap")} لوت، فالطلب اتحسب على ${candidate.optString("notional")} ${candidate.optString("account_currency")}.",
                            style = MaterialTheme.typography.bodyMedium,
                            fontWeight = FontWeight.SemiBold,
                            color = Color(0xFFFFC36B),
                        )
                    }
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
                            TradeApiClient.autoLiveApprove(baseUrl, liveConfirmToken, candidate.optString("candidate_id"), CandidateAccountMode.resolve(candidate.optString("account_mode"), liveAccountMode))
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
    val wakeContext = LocalContext.current
    val wakeFallbackState = (wakeContext as? MainActivity)?.blitzWakeFallbackVisible
    if (wakeFallbackState != null && wakeFallbackState.value) {
        AlertDialog(
            onDismissRequest = { wakeFallbackState.value = false },
            title = { Text(BlitzSleepGate.USER_MESSAGE) },
            confirmButton = {
                TextButton(onClick = {
                    wakeFallbackState.value = false
                    val wakeUrl = baseUrl.trimEnd('/') + "/"
                    runCatching { wakeContext.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(wakeUrl))) }
                }) { Text("افتح السيرفر") }
            }
        )
    }
    if (showLiveActivationConfirm) {
        AlertDialog(
            onDismissRequest = { if (!liveBusy) showLiveActivationConfirm = false },
            title = { Text(if (liveAccountMode == "real") "تأكيد تفعيل الحساب الحقيقي" else "تأكيد تفعيل الحساب التجريبي") },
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
                            Text(if (liveAccountMode == "real") "حساب Exness الحقيقي" else "حساب Exness التجريبي", fontWeight = FontWeight.Bold, color = Color(0xFFFFD27A))
                            Text(if (liveAccountMode == "demo") "تشغيل الحساب التجريبي الفعلي على وسيط Exness التجريبي مع موافقة قبل كل صفقة." else "تشغيل الحساب الحقيقي بعد اجتياز جميع بوابات الخادم والمخاطر.",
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
                    armLiveSession()
                }) { Text(if (liveAccountMode == "real") "أؤكد تفعيل الحساب الحقيقي" else "أؤكد تفعيل الحساب التجريبي") }
            },
            dismissButton = {
                TextButton(onClick = { showLiveActivationConfirm = false }, enabled = !liveBusy) {
                    Text("إلغاء")
                }
            }
        )
    }


}


/** An account mode written in Arabic, so no status line mixes a Latin label into a sentence. */
private fun arabicModeLabel(mode: String): String =
    if (mode.trim().lowercase() == "real") "الحقيقي" else "التجريبي"

private fun tslScreenTitle(route: String): String = when (route) {
    "ai" -> "محادثة الذكاء"
    else -> when (TslTab.of(route)) {
        TslTab.Home -> "الرئيسية"
        TslTab.Trades -> "الصفقات"
        TslTab.Analysis -> "التحليل"
        TslTab.Alerts -> "التنبيهات"
        TslTab.Settings -> "الإعدادات"
    }
}

private fun engineRows(config: JSONObject?): List<JSONObject> {
    val engines = config?.optJSONObject("engines") ?: return emptyList()
    return engines.keys().asSequence().map { key ->
        val row = engines.optJSONObject(key) ?: JSONObject()
        JSONObject()
            .put("name", key)
            .put("verdict", if (row.optBoolean("enabled", true)) "سليم" else "متوقف")
    }.toList()
}

private fun familyRows(config: JSONObject?): List<JSONObject> {
    val families = config?.optJSONObject("strategies") ?: return emptyList()
    return families.keys().asSequence().map { key ->
        val row = families.optJSONObject(key) ?: JSONObject()
        JSONObject()
            .put("name", key)
            .put("weight", row.optDouble("weight", 1.0))
            .put("enabled", row.optBoolean("enabled", true))
            .put("reason", row.optString("reason"))
    }.toList()
}

private fun maskedKeyHint(suffix: String?): String =
    if (suffix.isNullOrBlank()) "••••••••" else "•••••••••" + suffix

private fun nowClockLabel(): String {
    val now = java.util.Calendar.getInstance()
    return "%02d:%02d".format(now.get(java.util.Calendar.HOUR_OF_DAY), now.get(java.util.Calendar.MINUTE))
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
                if (accountMode == "real") "حقيقي" else "تجريبي",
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

private const val NOTIFICATION_PERMISSION_REQUEST = 4101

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
                            accountMode == "real" && liveArmed -> "الحساب الحقيقي مفعّل — تظل موافقات التنفيذ وضوابط الخادم سارية"
                            accountMode == "real" -> "الحساب الحقيقي للمتابعة — التنفيذ غير مفعّل"
                            liveArmed -> "مراقبة الحساب التجريبي مفعّلة"
                            else -> "الحساب التجريبي — بانتظار بدء المراقبة"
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

