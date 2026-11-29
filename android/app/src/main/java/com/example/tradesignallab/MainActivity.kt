package com.example.tradesignallab

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Base64
import java.io.ByteArrayOutputStream
import android.content.ContentValues
import android.provider.MediaStore
import java.io.File
import androidx.activity.ComponentActivity
import androidx.core.app.NotificationCompat
import androidx.activity.compose.setContent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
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
    private lateinit var captureLauncher: ActivityResultLauncher<Intent>
    private lateinit var notificationPermissionLauncher: ActivityResultLauncher<String>
    private lateinit var eventsNotificationPermissionLauncher: ActivityResultLauncher<String>

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        notificationPermissionLauncher = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            getSharedPreferences(ScreenCaptureService.PREFS, MODE_PRIVATE).edit()
                .putBoolean(ScreenCaptureService.KEY_NOTIFICATIONS_ALLOWED, granted).apply()
            launchScreenCaptureConsent()
        }
        eventsNotificationPermissionLauncher = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }
        captureLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
            val data = result.data
            if (result.resultCode == RESULT_OK && data != null) {
                getSharedPreferences(ScreenCaptureService.PREFS, MODE_PRIVATE).edit()
                    .putBoolean(ScreenCaptureService.KEY_MONITORING, true).apply()
                val service = Intent(this, ScreenCaptureService::class.java).apply {
                    action = ScreenCaptureService.ACTION_START
                    putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, result.resultCode)
                    putExtra(ScreenCaptureService.EXTRA_RESULT_DATA, data)
                }
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(service) else startService(service)
            } else {
                getSharedPreferences(ScreenCaptureService.PREFS, MODE_PRIVATE).edit()
                    .putBoolean(ScreenCaptureService.KEY_MONITORING, false).apply()
                sendBroadcast(Intent(ScreenCaptureService.ACTION_STATUS).setPackage(packageName)
                    .putExtra(ScreenCaptureService.EXTRA_STATUS, "لم يتم منح إذن مشاركة الشاشة؛ المراقبة متوقفة."))
            }
        }
        // Fail-safe: every fresh app launch starts stopped; the user must press Start.
        if (getSharedPreferences("trade_signal_settings", MODE_PRIVATE).getBoolean("live_auto_monitor_enabled", false)) {
            TradeOpportunityService.start(this)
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
                    surfaceContainerLow = Color(0xFF0B1B2B),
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

    fun requestScreenCapture() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            notificationPermissionLauncher.launch(android.Manifest.permission.POST_NOTIFICATIONS)
            return
        }
        launchScreenCaptureConsent()
    }

    private fun launchScreenCaptureConsent() {
        val manager = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        captureLauncher.launch(manager.createScreenCaptureIntent())
    }

    fun stopScreenCapture() {
        getSharedPreferences(ScreenCaptureService.PREFS, MODE_PRIVATE).edit()
            .putBoolean(ScreenCaptureService.KEY_MONITORING, false).apply()
        startService(Intent(this, ScreenCaptureService::class.java).setAction(ScreenCaptureService.ACTION_STOP))
    }
}

@Composable
private fun TradeDashboard() {
    val context = LocalContext.current
    val activity = context as? MainActivity
    val scope = rememberCoroutineScope()
    val prefs = remember { context.getSharedPreferences("trade_signal_settings", Context.MODE_PRIVATE) }
    val monitorPrefs = remember { context.getSharedPreferences(ScreenCaptureService.PREFS, Context.MODE_PRIVATE) }
    var baseUrl by remember { mutableStateOf(prefs.getString("backend_url", "https://bakar.prod.page") ?: "https://bakar.prod.page") }
    var backendApiToken by remember { mutableStateOf(SecureTokenStore.readApiToken(context)) }
    var symbol by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_MONITOR_SYMBOL, "EURUSD") ?: "EURUSD") }
    var timeframe by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_MONITOR_TIMEFRAME, "1m") ?: "1m") }
    var mode by remember { mutableStateOf("forex") }
    var marketClass by remember { mutableStateOf("unverified") }
    var autoAiReview by remember { mutableStateOf(monitorPrefs.getBoolean(ScreenCaptureService.KEY_AUTO_AI_REVIEW, false)) }
    var candlesJson by remember { mutableStateOf("[]") }
    var backendStatus by remember { mutableStateOf("لم يتم الاتصال بالمحرك بعد") }
    var serverStatusTitle by remember { mutableStateOf("لم يتم فحص الخادم") }
    var serverStatusDetail by remember { mutableStateOf("سيبدأ فحص الاتصال تلقائيًا.") }
    var serverLatencyMs by remember { mutableStateOf<Long?>(null) }
    var serverLastCheck by remember { mutableStateOf("") }
    var serverConnected by remember { mutableStateOf(false) }
    var serverProbeTrigger by remember { mutableIntStateOf(0) }
    var analysisText by remember { mutableStateOf("لا توجد نتيجة تحليل بعد") }
    var aiReviewText by remember { mutableStateOf("يمكن مراجعة التحليل بواسطة OpenAI وGemini وAnthropic بشكل مستقل.") }
    var geminiApiKey by remember { mutableStateOf("") }
    var openAiApiKey by remember { mutableStateOf("") }
    var anthropicApiKey by remember { mutableStateOf("") }
    var anthropicModel by remember { mutableStateOf("claude-sonnet-4-6") }
    var geminiModel by remember { mutableStateOf("gemini-3.8-flash") }
    var openAiModel by remember { mutableStateOf("gpt-6.2-astra") }
    var appConfigToken by remember { mutableStateOf(SecureTokenStore.readAppConfigToken(context)) }
    var aiConnectionText by remember { mutableStateOf("أدخل رمز إعداد الخادم ومفتاح المزود لحفظه على الخادم بأمان.") }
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
    var ocrText by remember { mutableStateOf(context.getSharedPreferences(ScreenCaptureService.PREFS, Context.MODE_PRIVATE).getString(ScreenCaptureService.KEY_LAST_OCR, "") ?: "") }
    var captureStatus by remember { mutableStateOf("مشاركة الشاشة متوقفة") }
    var monitoringEnabled by remember { mutableStateOf(monitorPrefs.getBoolean(ScreenCaptureService.KEY_MONITORING, false)) }
    var busy by remember { mutableStateOf(false) }
    var sendOcrConfirm by remember { mutableStateOf(false) }
    var ocrServerResult by remember { mutableStateOf("") }
    var visionTopPrice by remember { mutableStateOf("") }
    var visionBottomPrice by remember { mutableStateOf("") }
    var visionRightTimestamp by remember { mutableStateOf("") }
    var visionResultText by remember { mutableStateOf("لم يتم إرسال صورة مخطط إلى قارئ الشموع بعد.") }
    var visionCandlesJson by remember { mutableStateOf("[]") }
    var liveCandlesJson by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_LIVE_CANDLES_JSON, "[]") ?: "[]") }
    var livePriceTop by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_LIVE_PRICE_TOP, "") ?: "") }
    var livePriceBottom by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_LIVE_PRICE_BOTTOM, "") ?: "") }
    var liveRoiX by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_LIVE_ROI_X, "0.08") ?: "0.08") }
    var liveRoiY by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_LIVE_ROI_Y, "0.12") ?: "0.12") }
    var liveRoiW by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_LIVE_ROI_W, "0.84") ?: "0.84") }
    var liveRoiH by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_LIVE_ROI_H, "0.68") ?: "0.68") }
    var liveBullColor by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_LIVE_BULL_COLOR, "#00C878") ?: "#00C878") }
    var liveBearColor by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_LIVE_BEAR_COLOR, "#FF5050") ?: "#FF5050") }
    var recordForecastObservation by remember { mutableStateOf(false) }
    var lastAnalysis by remember { mutableStateOf<JSONObject?>(null) }
    var payoutInput by remember { mutableStateOf("0.80") }
    var observedWinInput by remember { mutableStateOf("") }
    var economicsText by remember { mutableStateOf("أدخل نسبة العائد لحساب نقطة التعادل والقيمة المتوقعة.") }
    var dayPnlInput by remember { mutableStateOf("0") }
    var lossStreakInput by remember { mutableStateOf("0") }
    var tradesTodayInput by remember { mutableStateOf("0") }
    var riskText by remember { mutableStateOf("حد الخسارة اليومي 10 وحدات، 3 خسائر متتالية، 20 صفقة يوميًا.") }
    var journalText by remember { mutableStateOf("لا توجد بيانات سجل محملة.") }
    var mtfCandlesJson by remember { mutableStateOf("{}") }
    var mtfText by remember { mutableStateOf("لم يتم فحص توافق الفريمات بعد.") }
    var connectionNotificationState by remember { mutableStateOf<Boolean?>(null) }
    var exnessDataConnected by remember { mutableStateOf(false) }
    var startStopMessage by remember { mutableStateOf("جاهز. اضغط تشغيل لتهيئة محرك التداول.") }
    var showAccountSettings by remember { mutableStateOf(false) }
    var showLiveTradingSettings by remember { mutableStateOf(false) }
    var showLiveActivationConfirm by remember { mutableStateOf(false) }
    var liveAccountMode by remember { mutableStateOf(prefs.getString("live_account_mode", "demo") ?: "demo") }
    var liveConfirmToken by remember { mutableStateOf(SecureTokenStore.readAppConfigToken(context).ifBlank { SecureTokenStore.readTradeConfirmation(context) }) }
    var activeScreen by remember { mutableStateOf("home") }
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
    var liveBusy by remember { mutableStateOf(false) }
    var liveArmed by remember { mutableStateOf(false) }
    var accountSaveBusy by remember { mutableStateOf(false) }
    var accountSaveStatus by remember { mutableStateOf("بيانات الحساب تُحفظ على الخادم المشفر.") }
    var realAccountSummary by remember { mutableStateOf("لم يتم تحميل رصيد الحساب الحقيقي بعد.") }
    var demoAccountSummary by remember { mutableStateOf("لم يتم تحميل رصيد الحساب التجريبي بعد.") }
    var realOpenPositions by remember { mutableStateOf(listOf<JSONObject>()) }
    var demoOpenPositions by remember { mutableStateOf(listOf<JSONObject>()) }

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
                    "$symbolName | $category | $tradeLabel | شموع تاريخية: $history"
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
                "\nالفئات: " + (payload.optJSONObject("category_counts")?.toString() ?: "{}") +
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
                    realAccountSummary = real?.let { "${it.optString("account_name", "Exness Real")} • الرصيد ${it.optString("balance")} ${it.optString("currency")} • حقوق الملكية ${it.optString("equity")} • الهامش المستخدم ${it.optString("used_margin")}" } ?: "الحساب الحقيقي غير محفوظ أو تعذر جلب الرصيد."
                    demoAccountSummary = demo?.let { "${it.optString("account_name", "Exness Demo")} • الرصيد ${it.optString("balance")} ${it.optString("currency")} • حقوق الملكية ${it.optString("equity")}" } ?: "الحساب التجريبي غير محفوظ أو تعذر جلب الرصيد."
                    realOpenPositions = real?.optJSONArray("open_positions")?.let { array ->
                        buildList { for (index in 0 until array.length()) array.optJSONObject(index)?.let { add(it) } }
                    } ?: emptyList()
                    demoOpenPositions = demo?.optJSONArray("open_positions")?.let { array ->
                        buildList { for (index in 0 until array.length()) array.optJSONObject(index)?.let { add(it) } }
                    } ?: emptyList()
                    liveAccountCurrency = if (liveAccountMode == "real")
                        real?.optString("currency", "—") ?: "—"
                    else demo?.optString("currency", "—") ?: "—"
                    prefs.edit().putString("live_account_currency", liveAccountCurrency).apply()
                    live?.let {
                        liveArmed = it.optBoolean("armed", false)
                        if (it.optString("account_mode", "demo") == "real") {
                            realAutoExecuteWithoutApproval = !it.optBoolean("require_trade_approval", true)
                            prefs.edit().putBoolean("real_auto_execute_without_approval", realAutoExecuteWithoutApproval).apply()
                        }
                    }
                }
            }
        }
    }


    DisposableEffect(context) {
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(ctx: Context?, intent: Intent?) {
                when (intent?.action) {
                    ScreenCaptureService.ACTION_OCR_UPDATE -> ocrText = intent.getStringExtra(ScreenCaptureService.EXTRA_OCR_TEXT).orEmpty()
                    ScreenCaptureService.ACTION_LIVE_CANDLES_UPDATE -> {
                        liveCandlesJson = intent.getStringExtra(ScreenCaptureService.EXTRA_LIVE_CANDLES_JSON).orEmpty().ifBlank { "[]" }
                    }
                    ScreenCaptureService.ACTION_STATUS -> {
                        captureStatus = intent.getStringExtra(ScreenCaptureService.EXTRA_STATUS).orEmpty()
                        monitoringEnabled = context.getSharedPreferences(ScreenCaptureService.PREFS, Context.MODE_PRIVATE)
                            .getBoolean(ScreenCaptureService.KEY_MONITORING, false)
                    }
                }
            }
        }
        val filter = IntentFilter().apply {
            addAction(ScreenCaptureService.ACTION_OCR_UPDATE)
            addAction(ScreenCaptureService.ACTION_LIVE_CANDLES_UPDATE)
            addAction(ScreenCaptureService.ACTION_STATUS)
        }
        if (Build.VERSION.SDK_INT >= 33) {
            context.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("DEPRECATION")
            context.registerReceiver(receiver, filter)
        }
        onDispose { runCatching { context.unregisterReceiver(receiver) } }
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
                    val mode = status.optString("account_mode", "demo")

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
                    realAccountSummary = accounts.first?.let {
                        "${it.optString("account_name", "Exness Real")} • الرصيد ${it.optString("balance")} ${it.optString("currency")} • حقوق الملكية ${it.optString("equity")} • الهامش المستخدم ${it.optString("used_margin")}"
                    } ?: "تعذر تحديث رصيد الحساب الحقيقي."

                    demoAccountSummary = accounts.second?.let {
                    liveAccountCurrency = if (liveAccountMode == "real")
                        accounts.first?.optString("currency", liveAccountCurrency) ?: liveAccountCurrency
                    else accounts.second?.optString("currency", liveAccountCurrency) ?: liveAccountCurrency
                    prefs.edit().putString("live_account_currency", liveAccountCurrency).apply()
                        "${it.optString("account_name", "Exness Demo")} • الرصيد ${it.optString("balance")} ${it.optString("currency")} • حقوق الملكية ${it.optString("equity")}"
                    } ?: "تعذر تحديث رصيد الحساب التجريبي."
                    realOpenPositions = accounts.first?.optJSONArray("open_positions")?.let { array ->
                        buildList { for (index in 0 until array.length()) array.optJSONObject(index)?.let { add(it) } }
                    } ?: emptyList()
                    demoOpenPositions = accounts.second?.optJSONArray("open_positions")?.let { array ->
                        buildList { for (index in 0 until array.length()) array.optJSONObject(index)?.let { add(it) } }
                    } ?: emptyList()
                }
            }

            pollCount++
            delay(30_000L)
        }
    }


    // Historical broker deals are fetched separately for the currently selected
    // account profile. This is not the execution-request journal.
    LaunchedEffect(serverConnected, baseUrl, backendApiToken, liveAccountMode) {
        while (true) {
            if (serverConnected && baseUrl.isNotBlank() && backendApiToken.isNotBlank()) {
                val mode = if (liveAccountMode == "real") "real" else "demo"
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

    fun runIo(block: suspend () -> String) {
        if (busy) return
        TradeApiClient.setApiToken(backendApiToken)
        busy = true
        scope.launch {
            backendStatus = "جارٍ تنفيذ الطلب..."
            val result = withContext(Dispatchers.IO) { runCatching { block() }.fold({ it }, { "فشل: ${it.message ?: it.javaClass.simpleName}" }) }
            backendStatus = result
            busy = false
        }
    }


    val chartImagePicker = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri != null) runIo {
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
                ?: error("تعذر فتح الصورة المحددة")
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0 || bounds.outWidth > 12000 || bounds.outHeight > 12000) {
                error("أبعاد الصورة غير مدعومة")
            }
            var sample = 1
            while (maxOf(bounds.outWidth, bounds.outHeight) / sample > 1800) sample *= 2
            val options = BitmapFactory.Options().apply { inSampleSize = sample }
            val original = context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, options) }
                ?: error("صيغة الصورة غير مدعومة")
            val bytes = ByteArrayOutputStream()
            original.compress(Bitmap.CompressFormat.JPEG, 86, bytes)
            original.recycle()
            // Match the backend's decoded-image cap (8 MiB) before Base64 expansion.
            require(bytes.size() in 1..(8 * 1024 * 1024)) {
                "حجم الصورة بعد الضغط يتجاوز 8 ميجابايت؛ قص منطقة الشموع فقط ثم أعد المحاولة."
            }
            val encoded = Base64.encodeToString(bytes.toByteArray(), Base64.NO_WRAP)
            require(encoded.length <= 12_000_000) {
                "الصورة المشفرة أكبر من الحد المسموح؛ قص منطقة الشموع فقط ثم أعد المحاولة."
            }
            val response = TradeApiClient.reconstructVision(baseUrl, encoded,
                visionTopPrice.toDouble(), visionBottomPrice.toDouble(), timeframe,
                visionRightTimestamp.toLong())
            visionCandlesJson = response.optJSONArray("candles")?.toString(2) ?: "[]"
            visionResultText = "أعاد الخادم ${response.optInt("count")} شمعة مرشحة. الثقة: ${response.optString("confidence")}\nلا توجد إشارة دخول تلقائية. راجع OHLC يدويًا قبل اعتمادها.\n${response.optJSONArray("limitations")?.toString(2).orEmpty()}"
            "تم إرسال الصورة بعد اختيارك، وأعاد قارئ الشموع ملاحظات تحتاج مراجعة."
        }
    }

    Scaffold(
        containerColor = Color(0xFF050D17),
        // Without an explicit content color, Compose falls back to Color.Black for any Text that has no color.
        contentColor = MaterialTheme.colorScheme.onBackground,
        topBar = {
            Surface(color = Color(0xFF061321), tonalElevation = 6.dp, shadowElevation = 8.dp) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 22.dp, vertical = 18.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(14.dp), color = Color(0xFF063B32), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF00D98A))) {
                            Text("↗", modifier = Modifier.padding(horizontal = 12.dp, vertical = 5.dp), color = Color(0xFF20F0A2), fontSize = 25.sp, fontWeight = FontWeight.Black)
                        }
                        Column {
                            Text("TRADE SIGNAL LAB", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.ExtraBold, letterSpacing = 1.2.sp)
                            Text("SMART TRADING ASSISTANT", style = MaterialTheme.typography.labelSmall, color = Color(0xFF39D9B0), letterSpacing = .8.sp)
                        }
                    }
                    }
                    Surface(shape = MaterialTheme.shapes.large, color = if (serverConnected) MaterialTheme.colorScheme.primary.copy(alpha = .14f) else MaterialTheme.colorScheme.error.copy(alpha = .12f)) {
                        Text(if (serverConnected) "متصل" else "غير متصل", modifier = Modifier.padding(horizontal = 13.dp, vertical = 8.dp), color = if (serverConnected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error, fontWeight = FontWeight.Bold, style = MaterialTheme.typography.labelMedium)
                    }
                    TextButton(onClick = { showAccountSettings = true }) { Text("الإعدادات") }
                    TextButton(onClick = {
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
                                liveStatusText = "الحالة: ${if (liveArmed) "مفعّل" else "متوقف"} • الحساب: ${if (liveAccountMode == "real") "حقيقي" else "تجريبي"} • ${if (status.optBoolean("scan_all_assets")) "فحص جميع الأصول: ${status.optInt("scan_cursor")}/${status.optInt("scan_total")}" else "أصل وفريم محددان"} • آخر قرار: ${status.optString("last_decision", "—")} • ${status.optString("last_reason", "")}".take(500)
                            }.onFailure { liveStatusText = "تعذر جلب الحالة: ${it.message ?: "خطأ اتصال"}" }
                            liveBusy = false
                        }
                    }) { Text("التداول") }
                }
            }
        }
    ) { padding ->
        Column(
            Modifier.fillMaxSize().padding(padding).padding(horizontal = 16.dp, vertical = 14.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(16.dp),
            horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally
        ) {
            when (activeScreen) {
                "home" -> {
            Spacer(Modifier.height(10.dp))
            Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(26.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF126052)), tonalElevation = 5.dp, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(22.dp), horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(if (liveArmed) "النظام يعمل" else "النظام متوقف", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold,
                        color = if (liveArmed) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface)
                    Text(if (liveArmed) "تحليل السوق وتنفيذ صفقات الحساب المختار ومراقبتها" else "اضغط لتهيئة وتشغيل محرك التداول الآلي", style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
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
                        Text(if (liveArmed) "إيقاف البرنامج" else "تشغيل البرنامج", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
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
                    Text(
                        "هذه القيمة هي إجمالي قيمة المركز لكل صفقة، وليست الهامش المستخدم. يرفض الخادم التنفيذ إذا لم تسمح شروط Exness بتحقيق القيمة المطلوبة دون تجاوز حدود الحماية.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                    Text(startStopMessage, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF12C995)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("حسابات Exness المحفوظة", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                    Text("الحساب الحقيقي • متاح بعد فتح قفل Real", color = MaterialTheme.colorScheme.primary, fontWeight = FontWeight.SemiBold)
                    Text(realAccountSummary, style = MaterialTheme.typography.bodySmall)
                    HorizontalDivider()
                    Text("الحساب التجريبي • اختبار وتنفيذ Demo", color = MaterialTheme.colorScheme.secondary, fontWeight = FontWeight.SemiBold)
                    Text(demoAccountSummary, style = MaterialTheme.typography.bodySmall)
                    Text("يعمل محرك التحليل نفسه مع الحساب المحدد من إعدادات المحرك. لكل نوع حساب ملف Exness مستقل ومفتاح سماح مستقل على الخادم.", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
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
            Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Text("الصفقات", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                                    Text("Exness ${liveAccountMode.uppercase()} • ${if (liveArmed) "المحرك مفعّل" else "المحرك متوقف"}", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelMedium)
                    }
                    Text(liveStatusText, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (liveJournalItems.isEmpty()) {
                        Text("لا توجد صفقات مسجلة حتى الآن.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    } else {
                        liveJournalItems.take(3).forEach { item ->
                            val journalStatus = item.optString("status", "unknown").lowercase()
                            val journalStatusLabel = when (journalStatus) {
                                "confirmed" -> "تم التنفيذ"
                                "closed" -> "مغلقة"
                                "pending", "accepted", "reserved" -> "قيد المعالجة"
                                "rejected" -> "مرفوضة"
                                "failed" -> "فشلت"
                                else -> "غير محسومة"
                            }
                            val journalAccount = if (item.optString("idempotency_key").startsWith("real:")) "Real" else if (item.optString("idempotency_key").startsWith("demo:")) "Demo" else "Exness"
                            Row(
                                Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = androidx.compose.ui.Alignment.CenterVertically
                            ) {
                                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                    Text("${item.optString("instrument", "—")} • ${item.optString("side", "—").uppercase()}", fontWeight = FontWeight.SemiBold)
                                    Text(journalAccount, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                                Text(
                                    journalStatusLabel,
                                    style = MaterialTheme.typography.labelMedium,
                                    color = when (journalStatus) {
                                        "confirmed", "closed" -> MaterialTheme.colorScheme.primary
                                        "failed", "rejected" -> MaterialTheme.colorScheme.error
                                        else -> MaterialTheme.colorScheme.onSurfaceVariant
                                    }
                                )
                            }
                            HorizontalDivider()
                        }
                    }
                    Text("آخر 3 عمليات من سجل Exness. التفاصيل الكاملة في شاشة الصفقات؛ الحالات غير المؤكدة لا تُعرض كتنفيذ ناجح.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            Text("SMART ANALYSIS  •  EXNESS CONNECTIVITY  •  CONTROLLED EXECUTION", style = MaterialTheme.typography.labelSmall, color = Color(0xFF42CDAA), letterSpacing = .5.sp)                }
                "trades" -> {
                    Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Text("سجل صفقات Demo وReal", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                            Text(if (liveArmed) "محرك التداول مفعّل على الخادم" else "محرك التداول متوقف", color = if (liveArmed) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
                            Text(liveStatusText, style = MaterialTheme.typography.bodyMedium)
                            val selectedOpenPositions = if (liveAccountMode == "real") realOpenPositions else demoOpenPositions
                            Text(
                                if (liveAccountMode == "real") realAccountSummary else demoAccountSummary,
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                            Text("المراكز المفتوحة (${selectedOpenPositions.size})", fontWeight = FontWeight.Bold)
                            if (selectedOpenPositions.isEmpty()) {
                                Text("لا توجد مراكز مفتوحة في حساب ${liveAccountMode.uppercase()}.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else {
                                selectedOpenPositions.take(5).forEach { position ->
                                    val direction = position.optString("direction", "—").uppercase()
                                    val positionId = position.optString("position_id", "—")
                                    Column(Modifier.fillMaxWidth().padding(vertical = 5.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                        Text(
                                            "${position.optString("instrument", "—")} • $direction • ${position.optString("volume", "—")} lot",
                                            fontWeight = FontWeight.SemiBold
                                        )
                                        Text(
                                            "سعر الفتح: ${position.optString("open_price", "—")} • عمولة: ${position.optString("commission", "0")} • Swap: ${position.optString("swap", "0")}",
                                            style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant
                                        )
                                        Text("رقم المركز: ${if (positionId.length > 6) positionId.takeLast(6) else positionId}", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    HorizontalDivider()
                                }
                            }
                            Text(liveJournalMessage, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            HorizontalDivider()
                            if (liveJournalItems.isEmpty()) {
                                Text("لا توجد عمليات معروضة حالياً. يتم تحديث السجل تلقائياً عند اتصال الخادم.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else {
                                liveJournalItems.forEach { item ->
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
                                        "unknown" -> "الحالة غير معروفة"
                                        else -> status
                                    }
                                    Column(
                                        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
                                        verticalArrangement = Arrangement.spacedBy(4.dp)
                                    ) {
                                        Text(
                                            "${item.optString("instrument", "—")} • ${item.optString("side", "—").uppercase()}",
                                            fontWeight = FontWeight.Bold,
                                            color = MaterialTheme.colorScheme.onSurface
                                        )
                                        Text(
                                            "الحساب: $account  |  الحالة: $statusArabic",
                                            color = when (status) {
                                                "confirmed", "closed" -> MaterialTheme.colorScheme.primary
                                                "failed", "rejected" -> MaterialTheme.colorScheme.error
                                                else -> MaterialTheme.colorScheme.onSurfaceVariant
                                            },
                                            style = MaterialTheme.typography.bodyMedium
                                        )
                                        Text(
                                            "الحجم: ${item.optString("volume", "—")}  •  رقم العملية: ${item.optString("operation_id", "—")}",
                                            style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant
                                        )
                                        Text(
                                            item.optString("detail", ""),
                                            style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant
                                        )
                                    }
                                    HorizontalDivider()
                                }
                            }
                            Text(
                                "السجل يعرض حالات الطلبات التي يرجعها الخادم، ولا يمثل وحده أرباحًا أو خسائر مؤكدة.",
                                style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )

                            HorizontalDivider()
                            Text(
                                "السجل التاريخي من Exness • ${liveAccountMode.uppercase()}",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.Bold
                            )
                            Text(
                                brokerDealsMessage,
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                            if (brokerDealItems.isEmpty()) {
                                Text(
                                    "لا توجد أحداث تاريخية محملة. تأكد من حفظ بيانات هذا الحساب ومن صلاحية القراءة التاريخية في مفتاح Exness.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                            } else {
                                brokerDealItems.take(30).forEach { event ->
                                    val deal = event.optJSONObject("deal") ?: JSONObject()
                                    val instrument = deal.optString("instrument", "")
                                    val dealType = deal.optString("type", "حدث")
                                    val direction = deal.optString("direction", "")
                                    val eventTime = event.optString("event_time", "—")
                                    val profit = deal.optJSONObject("profit")
                                    val profitText = if (profit != null) {
                                        "${profit.optString("amount", "—")} ${profit.optString("currency", "")}".trim()
                                    } else {
                                        "غير متاح في رد Exness"
                                    }
                                    val isTradeEvent = instrument.isNotBlank()
                                    Column(
                                        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
                                        verticalArrangement = Arrangement.spacedBy(3.dp)
                                    ) {
                                        Text(
                                            if (isTradeEvent) {
                                                "$instrument • ${direction.uppercase()} • $dealType"
                                            } else {
                                                "حدث حساب / تسوية • $dealType"
                                            },
                                            fontWeight = FontWeight.Bold,
                                            color = MaterialTheme.colorScheme.onSurface
                                        )
                                        Text(
                                            "الوقت: $eventTime",
                                            style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant
                                        )
                                        if (isTradeEvent) {
                                            Text(
                                                "الحجم: ${deal.optString("volume", "—")} • السعر: ${deal.optString("price", "—")}",
                                                style = MaterialTheme.typography.bodySmall,
                                                color = MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                            Text(
                                                "الربح كما أعاده الوسيط: $profitText • العمولة: ${deal.optString("commission", "—")}",
                                                style = MaterialTheme.typography.bodySmall,
                                                color = MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                        } else {
                                            Text(
                                                "لا يُصنّف هذا الحدث كصفقة تداول.",
                                                style = MaterialTheme.typography.bodySmall,
                                                color = MaterialTheme.colorScheme.onSurfaceVariant
                                            )
                                        }
                                        Text(
                                            "Deal ID: ${deal.optString("deal_id", "—")} • Position ID: ${deal.optString("position_id", "—")}",
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant
                                        )
                                    }
                                    HorizontalDivider()
                                }
                            }
                            Text(
                                "هذه بيانات تاريخية من Exness للحساب المحدد فقط. لا يتم دمجها مع سجل طلبات التنفيذ، ولا يتم احتساب صافي ربح أو خسارة غير موجود في رد الوسيط.",
                                style = MaterialTheme.typography.labelSmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                    }
                }
                "stats" -> {
                    Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Text("الإحصائيات", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                            Text("حالة الخادم: ${if (serverConnected) "متصل" else "غير متصل"}")
                            Text("حالة Exness: ${if (exnessDataConnected) "متصل" else "غير متحقق"}")
                            Text("حالة محرك التداول: ${if (liveArmed) "يعمل" else "متوقف"}")
                            Text("آخر نتيجة: $analysisText", style = MaterialTheme.typography.bodySmall)
                            Text("ملاحظة: لا تعرض هذه الشاشة أرباحًا مؤكدة؛ بيانات النتائج تعتمد على السجل الذي يرجعه الخادم.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
                "notifications" -> {
                    Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Text("الإشعارات", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                            Text("ستصلك إشعارات عند تغير اتصال الخادم أو Exness وعند فتح أو إغلاق صفقة. قد يقيّد Android الإشعارات إذا أوقفت الإذن من إعدادات الهاتف.", style = MaterialTheme.typography.bodyMedium)
                            Button(onClick = { activity?.requestTradeEventNotifications() }, modifier = Modifier.fillMaxWidth()) { Text("تفعيل إذن الإشعارات") }
                            Button(onClick = { postLiveTradingNotification(context, "إشعار تجريبي", "إشعارات Trade Signal Lab تعمل على هذا الجهاز.") }, modifier = Modifier.fillMaxWidth()) { Text("إرسال إشعار تجريبي") }
                        }
                    }
                }
                else -> {
                    Surface(shape = androidx.compose.foundation.shape.RoundedCornerShape(24.dp), color = Color(0xFF0B1B2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF173F55)), tonalElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Text("الإعدادات", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                            Button(onClick = { showAccountSettings = true }, modifier = Modifier.fillMaxWidth()) { Text("الخادم وحسابات Exness وواجهات AI") }
                            Button(onClick = { activeScreen = "notifications" }, modifier = Modifier.fillMaxWidth()) { Text("إعدادات الإشعارات") }
                            Text("احفظ رابط الخادم وBearer Token وبيانات Exness ومفاتيح AI من شاشة الحسابات. لا تضع المفاتيح في رسائل أو ملفات عامة.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
            }
            NavigationBar(containerColor = Color(0xFF071624), tonalElevation = 8.dp) {
                listOf("home" to "الرئيسية", "trades" to "الصفقات", "stats" to "الإحصائيات", "notifications" to "الإشعارات", "settings" to "الإعدادات").forEach { (key, label) ->
                    NavigationBarItem(selected = activeScreen == key, onClick = { activeScreen = key }, icon = { Text(when (key) { "home" -> "⌂"; "trades" -> "↗"; "stats" -> "▥"; "notifications" -> "♢"; else -> "⚙" }, fontSize = 20.sp) }, label = { Text(label, fontSize = 10.sp) })
                }
            }

        }
    }

    if (showAccountSettings) {
        AlertDialog(
            onDismissRequest = { if (!accountSaveBusy) showAccountSettings = false },
            title = { Text("الحسابات والاتصال") },
            text = {
                Column(Modifier.heightIn(max = 520.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                    Text("رمز Bearer يصادق التطبيق مع الخادم، أما APP_CONFIG_TOKEN فيسمح بحفظ مفاتيح Exness. يجب أن يكونا مختلفين. مفاتيح Exness تحفظ مشفرة على الخادم.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = exnessAccountMode == "demo", onClick = { exnessAccountMode = "demo"; exnessUniverseNextCursor = prefs.getInt("exness_universe_cursor_demo", 0); exnessUniverseAuditTrigger++ }, label = { Text("Demo") })
                        FilterChip(selected = exnessAccountMode == "real", onClick = { exnessAccountMode = "real"; exnessUniverseNextCursor = prefs.getInt("exness_universe_cursor_real", 0); exnessUniverseAuditTrigger++ }, label = { Text("حقيقي") })
                    }
                    OutlinedTextField(value = baseUrl, onValueChange = { baseUrl = it; prefs.edit().putString("backend_url", it.trim()).apply() }, label = { Text("Backend URL") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = backendApiToken, onValueChange = { backendApiToken = it; SecureTokenStore.saveApiToken(context, it); TradeApiClient.setApiToken(it) }, label = { Text("Bearer Token للخادم") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    Divider()
                    Text("بيانات Exness API", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
                    OutlinedTextField(value = exnessApiKeyInput, onValueChange = { exnessApiKeyInput = it }, label = { Text("API Key") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessPrivateKeyInput, onValueChange = { exnessPrivateKeyInput = it }, label = { Text("Private Key (الصق المفتاح كاملًا)") }, minLines = 3, maxLines = 6, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessAccountIdInput, onValueChange = { exnessAccountIdInput = it }, label = { Text("Account ID") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessGatewayInput, onValueChange = { exnessGatewayInput = it }, label = { Text("Exness Gateway") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Text(exnessUniverseAuditText, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    OutlinedTextField(value = appConfigToken, onValueChange = { appConfigToken = it; SecureTokenStore.saveAppConfigToken(context, it) }, label = { Text("APP_CONFIG_TOKEN (مختلف عن Bearer Token)") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    Button(
                        enabled = !accountSaveBusy && appConfigToken.isNotBlank() && exnessApiKeyInput.isNotBlank() &&
                            exnessPrivateKeyInput.isNotBlank() && exnessAccountIdInput.isNotBlank() && exnessGatewayInput.isNotBlank(),
                        onClick = {
                            accountSaveBusy = true
                            accountSaveStatus = "جارٍ حفظ واختبار ملف Exness ${exnessAccountMode.uppercase()}..."
                            scope.launch {
                                val result = withContext(Dispatchers.IO) {
                                    runCatching {
                                        TradeApiClient.configureExnessAccountProfile(
                                            baseUrl, appConfigToken, exnessAccountMode,
                                            exnessApiKeyInput, exnessPrivateKeyInput, exnessAccountIdInput, exnessGatewayInput
                                        )
                                        runCatching { TradeApiClient.testExnessAccountProfile(baseUrl, exnessAccountMode) }
                                    }
                                }
                                result.onSuccess { connectionResult ->
                                    exnessApiKeyInput = ""
                                    exnessPrivateKeyInput = ""
                                    exnessUniverseNextCursor = 0
                                    prefs.edit().remove("exness_universe_cursor_${exnessAccountMode}").apply()
                                    exnessUniverseAuditTrigger++
                                    accountSaveStatus = if (connectionResult.isSuccess) {
                                        "تم حفظ ملف ${if (exnessAccountMode == "demo") "Demo" else "Real"} ونجح اختبار الاتصال للقراءة فقط."
                                    } else {
                                        "تم حفظ ملف الحساب، لكن اختبار الاتصال لم ينجح: ${connectionResult.exceptionOrNull()?.message ?: "راجع إعدادات Exness"}"
                                    }
                                }.onFailure { error ->
                                    accountSaveStatus = "تعذر حفظ ملف Exness: ${error.message ?: error.javaClass.simpleName}"
                                }
                                accountSaveBusy = false
                            }
                        },
                        modifier = Modifier.fillMaxWidth()
                    ) { Text("حفظ واختبار ملف Exness ${exnessAccountMode.uppercase()}") }
                    Divider()
                    Text("مفاتيح خدمات الذكاء الاصطناعي (تُحفظ على الخادم)", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
                    OutlinedTextField(value = openAiApiKey, onValueChange = { openAiApiKey = it }, label = { Text("OpenAI API Key") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = openAiModel, onValueChange = { openAiModel = it }, label = { Text("OpenAI Model") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Button(enabled = !accountSaveBusy && openAiApiKey.isNotBlank(), onClick = {
                        accountSaveBusy = true
                        scope.launch {
                            val result = withContext(Dispatchers.IO) { runCatching { TradeApiClient.configureAIProvider(baseUrl, "openai", openAiApiKey, appConfigToken, openAiModel); TradeApiClient.testAIProvider(baseUrl, "openai") } }
                            aiConnectionText = result.fold({ "OpenAI: ${if (it.optBoolean("connected")) "متصل" else "تم الحفظ لكن الاختبار لم ينجح"}" }, { "OpenAI: ${it.message}" })
                            if (result.isSuccess) openAiApiKey = ""
                            accountSaveBusy = false
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("حفظ واختبار OpenAI") }
                    OutlinedTextField(value = geminiApiKey, onValueChange = { geminiApiKey = it }, label = { Text("Gemini API Key") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = geminiModel, onValueChange = { geminiModel = it }, label = { Text("Gemini Model") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Button(enabled = !accountSaveBusy && geminiApiKey.isNotBlank(), onClick = {
                        accountSaveBusy = true
                        scope.launch {
                            val result = withContext(Dispatchers.IO) { runCatching { TradeApiClient.configureAIProvider(baseUrl, "gemini", geminiApiKey, appConfigToken, geminiModel); TradeApiClient.testAIProvider(baseUrl, "gemini") } }
                            aiConnectionText = result.fold({ "Gemini: ${if (it.optBoolean("connected")) "متصل" else "تم الحفظ لكن الاختبار لم ينجح"}" }, { "Gemini: ${it.message}" })
                            if (result.isSuccess) geminiApiKey = ""
                            accountSaveBusy = false
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("حفظ واختبار Gemini") }
                    OutlinedTextField(value = anthropicApiKey, onValueChange = { anthropicApiKey = it }, label = { Text("Anthropic API Key") }, singleLine = true, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = anthropicModel, onValueChange = { anthropicModel = it }, label = { Text("Anthropic Model") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Button(enabled = !accountSaveBusy && anthropicApiKey.isNotBlank(), onClick = {
                        accountSaveBusy = true
                        scope.launch {
                            val result = withContext(Dispatchers.IO) { runCatching { TradeApiClient.configureAIProvider(baseUrl, "anthropic", anthropicApiKey, appConfigToken, anthropicModel); TradeApiClient.testAIProvider(baseUrl, "anthropic") } }
                            aiConnectionText = result.fold({ "Anthropic: ${if (it.optBoolean("connected")) "متصل" else "تم الحفظ لكن الاختبار لم ينجح"}" }, { "Anthropic: ${it.message}" })
                            if (result.isSuccess) anthropicApiKey = ""
                            accountSaveBusy = false
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("حفظ واختبار Anthropic") }
                    Text(aiConnectionText, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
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
                        accountSaveStatus = "تم حفظ عنوان الخادم ورموز الوصول محليًا بشكل مشفر. حفظ ملف Exness يتم من زر الملف المستقل."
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
                Column(Modifier.heightIn(max = 560.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("محرك تحليل واحد مشترك لـ Demo وReal؛ يختار BUY أو SELL أو WAIT، ثم يرسل التنفيذ إلى ملف الحساب الذي تختاره. يلزم تأكيد صريح عند كل تفعيل للمحرك.", style = MaterialTheme.typography.bodySmall)
                    Surface(shape = MaterialTheme.shapes.large, color = Color(0xFF082A2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF12C995))) {
                        Column(Modifier.fillMaxWidth().padding(12.dp)) {
                            Text("حساب التنفيذ", fontWeight = FontWeight.Bold, color = Color(0xFF35E6A7))
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                FilterChip(selected = liveAccountMode == "demo", onClick = { liveAccountMode = "demo"; prefs.edit().putString("live_account_mode", "demo").apply() }, enabled = !liveArmed, label = { Text("Exness Demo") })
                                FilterChip(selected = liveAccountMode == "real", onClick = { liveAccountMode = "real"; prefs.edit().putString("live_account_mode", "real").apply() }, enabled = !liveArmed, label = { Text("Exness Real") })
                            }
                            Text(if (liveAccountMode == "demo") "يستخدم ملف Exness Demo المحفوظ. لا يبدأ التنفيذ الآلي إلا بعد اجتياز فحوص جاهزية الخادم والمحركات." else "يستخدم ملف Exness Real المحفوظ. يظل التنفيذ الحقيقي محظورًا حتى اجتياز جميع بوابات الجاهزية وتفعيل الحماية.", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    if (liveAccountMode == "real") {
                        Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text("تنفيذ صفقات Real دون تأكيد", fontWeight = FontWeight.SemiBold)
                                Text(if (realAutoExecuteWithoutApproval) "مفعّل: ينفذ الفرص المؤهلة تلقائيًا بعد تفعيل الجلسة." else "مغلق: ينتظر موافقتك قبل كل صفقة حقيقية.", style = MaterialTheme.typography.bodySmall)
                            }
                            Switch(checked = realAutoExecuteWithoutApproval, onCheckedChange = { enabled ->
                                val previous = realAutoExecuteWithoutApproval
                                realAutoExecuteWithoutApproval = enabled
                                prefs.edit().putBoolean("real_auto_execute_without_approval", enabled).apply()
                                if (liveArmed && liveAccountMode == "real") {
                                    scope.launch {
                                        val result = withContext(Dispatchers.IO) { runCatching {
                                            TradeApiClient.setApiToken(backendApiToken)
                                            TradeApiClient.autoLiveSetApprovalMode(baseUrl, liveConfirmToken,
                                                requireTradeApproval = !enabled)
                                        } }
                                        result.onFailure {
                                            realAutoExecuteWithoutApproval = previous
                                            prefs.edit().putBoolean("real_auto_execute_without_approval", previous).apply()
                                            liveStatusText = "تعذر تحديث إعداد تأكيد صفقات Real: ${it.message ?: "خطأ اتصال"}"
                                        }.onSuccess {
                                            liveStatusText = if (enabled) "تم اختيار التنفيذ التلقائي لصفقات Real الجديدة." else "سيطلب المحرك موافقتك قبل كل صفقة Real جديدة."
                                        }
                                    }
                                }
                            })
                        }
                    } else {
                        Text("حساب Demo: يستخدم الرصيد الافتراضي. يظل إرسال الأوامر الآلي متوقفًا حتى يجتاز الخادم اختبارات المحركات ودورة التنفيذ وإدارة المراكز.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                    }
                    Surface(shape = MaterialTheme.shapes.large, color = Color(0xFF082A2B), border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFF12C995))) {
                        Row(Modifier.fillMaxWidth().padding(12.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                            Checkbox(checked = scanAllAssets, onCheckedChange = { scanAllAssets = it; prefs.edit().putBoolean("live_scan_all_assets", it).apply() })
                            Column(Modifier.weight(1f)) {
                                Text("فحص جميع أصول Exness تلقائيًا", fontWeight = FontWeight.Bold, color = Color(0xFF35E6A7))
                                Text("يقارن 1m و5m و15m و1h لكل أصل، ويمسح الأصول على دفعات لتجنب تجاوز حدود Exness؛ قد تستغرق الدورة الكاملة وقتًا حسب عدد الأصول.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                    }
                    if (!scanAllAssets) {
                        OutlinedTextField(value = liveInstrument, onValueChange = { liveInstrument = it.uppercase().filter { ch -> ch.isLetterOrDigit() || ch in "._-" }.take(11) }, label = { Text("رمز الأصل في Exness") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                        OutlinedTextField(value = liveTimeframe, onValueChange = { liveTimeframe = it }, label = { Text("الفريم: 1m / 5m / 15m / 1h") }, singleLine = true, modifier = Modifier.fillMaxWidth())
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
                    Button(enabled = !liveBusy && !liveArmed && liveConfirmToken.length >= 32 && (scanAllAssets || (liveInstrument.isNotBlank() && liveTimeframe in setOf("1m", "5m", "15m", "1h"))), onClick = {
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
                                TradeApiClient.autoLiveStart(baseUrl, liveConfirmToken, liveAccountMode, liveInstrument, liveTimeframe, score, liveVolume, scanAllAssets = scanAllAssets, requireTradeApproval = if (liveAccountMode == "demo") true else !realAutoExecuteWithoutApproval)
                            } }
                            result.onSuccess { status ->
                                liveArmed = status.optBoolean("armed", false)
                                liveStatusText = if (liveArmed)  "تم تفعيل محرك ${liveAccountMode.uppercase()}. ${if (scanAllAssets) "فحص جميع الأصول مفعّل" else "الفحص اليدوي مفعّل"}." else "لم يؤكد الخادم تفعيل المحرك."
                                if (liveArmed) {
                                    SecureTokenStore.saveTradeConfirmation(context, liveConfirmToken)
                                    prefs.edit().putBoolean("live_auto_monitor_enabled", true).putBoolean("live_scan_all_assets", scanAllAssets).apply()
                                    TradeOpportunityService.start(context)
                                    postLiveTradingNotification(context, "تم تفعيل محرك ${liveAccountMode.uppercase()}", "تم تفعيل جلسة الحساب المختار بعد موافقة الخادم.")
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
                Text(
                    "أنت على وشك تفعيل محرك حساب Exness ${liveAccountMode.uppercase()}. لن يبدأ أي تنفيذ إلا بعد تحقق الخادم من الحساب وبيانات السوق والمحركات والمخاطر. لا يتم فتح صفقة بمجرد ظهور هذه النافذة."
                )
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
                                TradeApiClient.autoLiveStart(baseUrl, liveConfirmToken, liveAccountMode, liveInstrument, liveTimeframe, score, liveVolume, scanAllAssets = scanAllAssets, requireTradeApproval = if (liveAccountMode == "demo") true else !realAutoExecuteWithoutApproval)
                            } }
                            result.onSuccess { status ->
                                liveArmed = status.optBoolean("armed", false)
                                liveStatusText = if (liveArmed) "تم تفعيل محرك ${liveAccountMode.uppercase()}. ${if (scanAllAssets) "فحص جميع الأصول مفعّل" else "الفحص اليدوي مفعّل"}." else "لم يؤكد الخادم تفعيل المحرك."
                                if (liveArmed) {
                                    SecureTokenStore.saveTradeConfirmation(context, liveConfirmToken)
                                    prefs.edit().putBoolean("live_auto_monitor_enabled", true).putBoolean("live_scan_all_assets", scanAllAssets).apply()
                                    TradeOpportunityService.start(context)
                                    postLiveTradingNotification(context, "تم تفعيل محرك ${liveAccountMode.uppercase()}", "تم تفعيل جلسة الحساب المختار بعد موافقة الخادم.")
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

    if (sendOcrConfirm) {
        AlertDialog(
            onDismissRequest = { sendOcrConfirm = false },
            title = { Text("إرسال نص OCR إلى الخادم؟") },
            text = { Text("سيتم إرسال النص الذي تعرّف عليه OCR إلى عنوان Backend المحدد. قد يحتوي النص على معلومات ظاهرة أخرى؛ لا ترسله إذا كان يتضمن بيانات خاصة.") },
            confirmButton = {
                Button(onClick = {
                    sendOcrConfirm = false
                    runIo {
                        val response = TradeApiClient.sendOcrObservation(baseUrl, ocrText)
                        ocrServerResult = "تم استلام الملاحظة. مرشحات الأصول: ${response.optJSONArray("symbol_candidates")?.joinStrings()} • جاهز للتحليل: ${response.optBoolean("analysis_ready")}. يلزم إدخال OHLC يدويًا أو مصدر بيانات موثوق."
                        "تم إرسال نص OCR بعد موافقتك."
                    }
                }) { Text("إرسال بموافقتي") }
            },
            dismissButton = { TextButton(onClick = { sendOcrConfirm = false }) { Text("إلغاء") } }
        )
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
