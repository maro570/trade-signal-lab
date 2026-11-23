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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

class MainActivity : ComponentActivity() {
    private lateinit var captureLauncher: ActivityResultLauncher<Intent>
    private lateinit var notificationPermissionLauncher: ActivityResultLauncher<String>

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        notificationPermissionLauncher = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            getSharedPreferences(ScreenCaptureService.PREFS, MODE_PRIVATE).edit()
                .putBoolean(ScreenCaptureService.KEY_NOTIFICATIONS_ALLOWED, granted).apply()
            launchScreenCaptureConsent()
        }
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
        setContent { MaterialTheme { TradeDashboard() } }
    }

    override fun onStart() {
        super.onStart()
        // Foreground dashboard owns the faster polling loop; avoid duplicate background requests.
        ExnessBackgroundWorker.cancel(this)
    }

    override fun onStop() {
        val settings = getSharedPreferences("trade_signal_settings", MODE_PRIVATE)
        if (settings.getBoolean("auto_exness_monitor", false)) ExnessBackgroundWorker.schedule(this)
        else ExnessBackgroundWorker.cancel(this)
        super.onStop()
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
    var baseUrl by remember { mutableStateOf(prefs.getString("backend_url", "http://127.0.0.1:8000") ?: "http://127.0.0.1:8000") }
    var backendApiToken by remember { mutableStateOf(SecureTokenStore.readApiToken(context)) }
    var symbol by remember { mutableStateOf(monitorPrefs.getString(ScreenCaptureService.KEY_MONITOR_SYMBOL, "EUR/USD") ?: "EUR/USD") }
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
    var appConfigToken by remember { mutableStateOf("") }
    var aiConnectionText by remember { mutableStateOf("أدخل رمز إعداد الخادم ومفتاح المزود لحفظه على الخادم بأمان.") }
    var mlResearchText by remember { mutableStateOf("نموذج ML المحلي اختياري ويتطلب 320 شمعة وتثبيت requirements-ml.txt على الخادم.") }
    var chronosForecastText by remember { mutableStateOf("Chronos-2 اختياري ويتطلب تثبيت requirements-ml-chronos2.txt وتنزيل أوزان النموذج عند أول طلب.") }
    var ttmForecastText by remember { mutableStateOf("TinyTimeMixer اختياري ويتطلب تثبيت requirements-ml-ttm.txt وتنزيل checkpoint عند أول طلب، ويحتاج 512 شمعة.") }
    var unifiedComparisonText by remember { mutableStateOf("المقارنة الموحدة تفصل نماذج تصنيف الاتجاه عن نماذج توقع السعر، ولا تخلط مقاييسهما.") }
    var forecastEvaluationText by remember { mutableStateOf("تقييم rolling-origin يقارن التوقع بالسعر الذي تحقق لاحقًا باستخدام MAE وsMAPE ودقة الاتجاه.") }
    var exnessApiStatusText by remember { mutableStateOf("لم يتم فحص Exness Trading API بعد.") }
    var exnessAccountMode by remember { mutableStateOf(prefs.getString("exness_account_mode", "demo") ?: "demo") }
    var exnessApiKeyInput by remember { mutableStateOf("") }
    var exnessPrivateKeyInput by remember { mutableStateOf("") }
    var exnessAccountIdInput by remember { mutableStateOf("") }
    var exnessGatewayInput by remember { mutableStateOf("https://api.exness.com") }
    var exnessCredentialSaveText by remember { mutableStateOf("أدخل بيانات API من Exness لحفظها على الخادم.") }
    var autoExnessMonitor by remember { mutableStateOf(prefs.getBoolean("auto_exness_monitor", true)) }
    var autoMinScore by remember { mutableStateOf(prefs.getInt("auto_paper_min_score", 90).coerceIn(50, 100).toString()) }
    var autoMaxTrades by remember { mutableStateOf(prefs.getInt("auto_paper_max_trades", 5).toString()) }
    var autoDurationMinutes by remember { mutableStateOf(prefs.getInt("auto_paper_duration_minutes", 240).toString()) }
    var autoLossAction by remember { mutableStateOf(prefs.getString("auto_paper_loss_action", "stop_session") ?: "stop_session") }
    var activeAutoMinScore by remember { mutableIntStateOf(prefs.getInt("auto_paper_min_score", 90).coerceIn(50, 100)) }
    var activeAutoMaxTrades by remember { mutableIntStateOf(prefs.getInt("auto_paper_max_trades", 5)) }
    var activeAutoDurationMinutes by remember { mutableIntStateOf(prefs.getInt("auto_paper_duration_minutes", 240)) }
    var activeAutoLossAction by remember { mutableStateOf(prefs.getString("auto_paper_loss_action", "stop_session") ?: "stop_session") }
    var autoSessionStartedAt by remember { mutableLongStateOf(prefs.getLong("auto_paper_session_started_at", System.currentTimeMillis()/1000L).also { prefs.edit().putLong("auto_paper_session_started_at", it).apply() }) }
    var autoLiveStatusText by remember { mutableStateOf("التداول التلقائي الحي متوقف.") }
    var autoLiveRealAck by remember { mutableStateOf(false) }
    var autoLiveAiProvider by remember { mutableStateOf(prefs.getString("auto_live_ai_provider", "") ?: "") }
    var autoExnessStatusText by remember { mutableStateOf(prefs.getString("auto_exness_bg_status", "المراقبة التلقائية متوقفة.") ?: "المراقبة التلقائية متوقفة.") }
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
    var journalTradeId by remember { mutableStateOf("") }
    var journalOutcome by remember { mutableStateOf("win") }
    var journalPnl by remember { mutableStateOf("0.8") }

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
        while (true) {
            serverStatusTitle = if (serverConnected) "الخادم متصل" else "جارٍ الاتصال بالخادم"
            serverStatusDetail = if (serverConnected) "يتم التحقق من استمرار الاتصال…" else "قد يكون الخادم نائمًا ويحتاج بعض الوقت للاستيقاظ."
            val result = withContext(Dispatchers.IO) {
                runCatching { TradeApiClient.checkServerHealth(baseUrl) }
            }
            result.onSuccess { latency ->
                serverConnected = true
                serverLatencyMs = latency
                serverStatusTitle = "الخادم يعمل"
                serverStatusDetail = "استجابة فحص الصحة ناجحة. هذا لا يؤكد اتصال Exness أو جاهزية التداول."
                serverLastCheck = java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.getDefault()).format(java.util.Date())
                retryDelayMs = 30_000L
                wakeStartedAt = System.currentTimeMillis()
            }.onFailure { error ->
                if (serverConnected) wakeStartedAt = System.currentTimeMillis()
                serverConnected = false
                serverLatencyMs = null
                val waking = System.currentTimeMillis() - wakeStartedAt < 90_000L
                serverStatusTitle = if (waking) "الخادم يستيقظ، يرجى الانتظار" else "الخادم غير متصل"
                serverStatusDetail = if (waking) {
                    "نحاول الاتصال تلقائيًا. قد يستغرق تشغيل الاستضافة المجانية قرابة دقيقة. (${error.message ?: "لا توجد استجابة"})"
                } else {
                    "تعذر الوصول إلى الخادم. تحقق من عنوان Backend والإنترنت، أو اضغط إعادة الفحص."
                }
                retryDelayMs = if (waking) 5_000L else 30_000L
            }
            delay(retryDelayMs)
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

    // Automatic Exness-fed paper execution while the dashboard is active.
    // It simulates positions locally on the backend and never sends broker orders.
    LaunchedEffect(autoExnessMonitor, baseUrl, backendApiToken, symbol, timeframe, mode, exnessAccountMode, activeAutoMinScore, activeAutoMaxTrades, activeAutoDurationMinutes, activeAutoLossAction, autoSessionStartedAt) {
        if (autoExnessMonitor) {
            while (true) {
                val intervalMs = when (timeframe) {
                    "1m" -> 60_000L
                    "5m" -> 300_000L
                    "15m" -> 900_000L
                    "1h" -> 3_600_000L
                    else -> 300_000L
                }
                autoExnessStatusText = "جارٍ جلب بيانات Exness وتحليلها تلقائياً…"
                TradeApiClient.setApiToken(backendApiToken)
                val result = withContext(Dispatchers.IO) {
                    runCatching { TradeApiClient.runExnessPaperStep(
                        baseUrl, symbol, timeframe,
                        minScore = activeAutoMinScore,
                        maxTrades = activeAutoMaxTrades,
                        sessionStartedAt = autoSessionStartedAt,
                        sessionDurationMinutes = activeAutoDurationMinutes,
                        lossAction = activeAutoLossAction,
                        accountMode = exnessAccountMode
                    ) }
                }
                result.onSuccess { report ->
                    val analysis = report.optJSONObject("analysis") ?: JSONObject()
                    val paper = report.optJSONObject("paper_execution") ?: JSONObject()
                    val reasons = analysis.optJSONArray("reasons")?.joinStrings().orEmpty()
                    val paperRisk = paper.optJSONObject("risk") ?: JSONObject()
                    analysisText = "${analysis.optString("symbol", symbol)} • ${analysis.optString("timeframe", timeframe)}\nالاتجاه: ${analysis.optString("direction", "WAIT")} • Score ${analysis.optInt("score")}/100 (الحد ${activeAutoMinScore})\nالجودة: ${analysis.optString("quality")} • النظام: ${analysis.optString("regime")}\nقرار المحاكي: ${paper.optString("decision", "غير متاح")}\nسبب القرار: ${paper.optString("reason", "")}\nصفقات الجلسة: ${paperRisk.optInt("trades_this_session", 0)}/${activeAutoMaxTrades} • المتبقي: ${paperRisk.optInt("session_remaining_minutes", activeAutoDurationMinutes)} دقيقة\nسعر الدخول الافتراضي: ${paper.optString("entry", "—")}\nوقف افتراضي: ${paper.optString("stop_loss", "—")} • هدف افتراضي: ${paper.optString("take_profit", "—")}\nالأسباب: $reasons\nمحاكاة فقط — لم يتم إرسال أوامر إلى Exness."
                    autoExnessStatusText = "آخر تشغيل تلقائي ناجح: ${java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.getDefault()).format(java.util.Date())}. قرار Paper: ${paper.optString("decision")}. التحديث التالي بعد ${intervalMs / 60_000} دقيقة."
                }.onFailure { error ->
                    autoExnessStatusText = "تعذر التحديث التلقائي: ${error.message ?: error.javaClass.simpleName}. ستتم إعادة المحاولة."
                }
                delay(intervalMs)
            }
        } else {
            autoExnessStatusText = "المراقبة التلقائية متوقفة."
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

    Scaffold(topBar = {
        Surface(tonalElevation = 2.dp) {
            Column(Modifier.fillMaxWidth().padding(16.dp)) {
                Text("Trade Signal Lab", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                Text("تحليل تجريبي • Paper Trading فقط", style = MaterialTheme.typography.bodySmall)
            }
        }
    }) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("حالة الخادم", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                    Text(
                        "● $serverStatusTitle",
                        color = if (serverConnected) MaterialTheme.colorScheme.primary else if (serverStatusTitle.contains("يستيقظ") || serverStatusTitle.contains("الاتصال")) MaterialTheme.colorScheme.tertiary else MaterialTheme.colorScheme.error,
                        fontWeight = FontWeight.Bold
                    )
                    Text(serverStatusDetail, style = MaterialTheme.typography.bodySmall)
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(serverLatencyMs?.let { "زمن الاستجابة: ${it} ms" } ?: "زمن الاستجابة: —", style = MaterialTheme.typography.bodySmall)
                        Text(if (serverLastCheck.isBlank()) "لم ينجح الفحص بعد" else "آخر نجاح: $serverLastCheck", style = MaterialTheme.typography.bodySmall)
                    }
                    OutlinedButton(onClick = {
                        serverConnected = false
                        serverStatusTitle = "جارٍ إعادة الفحص"
                        serverStatusDetail = "يتم إرسال طلب جديد إلى الخادم…"
                        serverProbeTrigger++
                    }) { Text("إعادة فحص الخادم") }
                }
            }
            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("إعداد محرك التحليل", style = MaterialTheme.typography.titleLarge)
                    Text("الفريمات: 1m • 5m • 15m • 1h")
                    Text("المخاطرة: Low | Fixed Time: CALL/PUT | Forex: BUY/SELL")
                    Text("سيتم جلب بيانات الحساب والسوق عبر Exness Trading API بعد نجاح إعداد Backend.")
                    AssistChip(onClick = {}, label = { Text("لا يوجد تنفيذ صفقات") })
                }
            }

            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("ربط محرك التحليل", style = MaterialTheme.typography.titleLarge)
                    OutlinedTextField(value = baseUrl, onValueChange = {
                        baseUrl = it
                        monitorPrefs.edit().putString(ScreenCaptureService.KEY_BACKEND_URL, it.trim()).apply()
                    }, label = { Text("عنوان Backend API") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = backendApiToken, onValueChange = { backendApiToken = it },
                        label = { Text("رمز API للخادم (Bearer Token)") }, singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        modifier = Modifier.fillMaxWidth())
                    Text("أدخل الرمز الذي أنشأته منصة الاستضافة في TSL_API_TOKEN. لا تشاركه مع أحد، واستخدم HTTPS دائمًا للخادم الخارجي.", style = MaterialTheme.typography.bodySmall)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(enabled = !busy, onClick = {
                            prefs.edit().putString("backend_url", baseUrl.trim()).apply()
                            SecureTokenStore.saveApiToken(context, backendApiToken)
                            TradeApiClient.setApiToken(backendApiToken)
                            runIo {
                                val health = TradeApiClient.getJson(baseUrl, "/health")
                                val authCheck = TradeApiClient.getJson(baseUrl, "/engine/info")
                                "اتصال ومصادقة ناجحان: ${health.optString("status")} • ${authCheck.optString("version")}"
                            }
                        }) { Text("حفظ واختبار") }
                        OutlinedButton(enabled = !busy, onClick = {
                            runIo {
                                val report = TradeApiClient.getJson(baseUrl, "/engine/info")
                                "المحرك: ${report.optString("version")} • مؤشرات التحليل الفني مفعّلة"
                            }
                        }) { Text("معلومات المحرك") }
                    }
                    Text(backendStatus, style = MaterialTheme.typography.bodySmall)
                }
            }

            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("ربط ChatGPT وGemini", style = MaterialTheme.typography.titleLarge)
                    Text("أدخل رمز الإدارة الذي ضبطته في APP_CONFIG_TOKEN على الخادم، ثم اسم النموذج ومفتاح OpenAI أو Gemini. المفاتيح تُرسل إلى Backend عبر HTTPS وتُحفظ فيه فقط؛ لا تُحفظ في الهاتف أو APK.", style = MaterialTheme.typography.bodySmall)
                    OutlinedTextField(value = appConfigToken, onValueChange = { appConfigToken = it },
                        label = { Text("رمز إعداد الخادم APP_CONFIG_TOKEN") }, singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = geminiModel, onValueChange = { geminiModel = it },
                        label = { Text("نموذج Gemini") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = geminiApiKey, onValueChange = { geminiApiKey = it },
                        label = { Text("مفتاح Gemini API") }, singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), modifier = Modifier.fillMaxWidth())
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(enabled = !busy && geminiApiKey.isNotBlank() && appConfigToken.isNotBlank(), onClick = {
                            val key = geminiApiKey
                            runIo {
                                TradeApiClient.configureAIProvider(baseUrl, "gemini", key, appConfigToken, geminiModel)
                                geminiApiKey = ""
                                aiConnectionText = "تم حفظ مفتاح Gemini على الخادم. المفتاح لم يُعرض مجددًا. اضغط اختبار الاتصال للتحقق من طلب حي."
                                "تم حفظ إعداد Gemini."
                            }
                        }, modifier = Modifier.weight(1f)) { Text("حفظ Gemini") }
                        OutlinedButton(enabled = !busy, onClick = {
                            runIo {
                                val j = TradeApiClient.testAIProvider(baseUrl, "gemini")
                                aiConnectionText = "Gemini: ${j.optString("status")} • متصل: ${j.optBoolean("connected")} • ${j.optString("model")}\n${j.optString("message")}"
                                if (!j.optBoolean("connected")) error(j.optString("message"))
                                "نجح اختبار Gemini الحقيقي."
                            }
                        }, modifier = Modifier.weight(1f)) { Text("اختبار Gemini") }
                    }
                    OutlinedTextField(value = openAiModel, onValueChange = { openAiModel = it },
                        label = { Text("نموذج OpenAI") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = openAiApiKey, onValueChange = { openAiApiKey = it },
                        label = { Text("مفتاح OpenAI API") }, singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), modifier = Modifier.fillMaxWidth())
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(enabled = !busy && openAiApiKey.isNotBlank() && appConfigToken.isNotBlank(), onClick = {
                            val key = openAiApiKey
                            runIo {
                                TradeApiClient.configureAIProvider(baseUrl, "openai", key, appConfigToken, openAiModel)
                                openAiApiKey = ""
                                aiConnectionText = "تم حفظ مفتاح OpenAI على الخادم. المفتاح لم يُعرض مجددًا. اضغط اختبار الاتصال للتحقق من طلب حي."
                                "تم حفظ إعداد OpenAI."
                            }
                        }, modifier = Modifier.weight(1f)) { Text("حفظ OpenAI") }
                        OutlinedButton(enabled = !busy, onClick = {
                            runIo {
                                val j = TradeApiClient.testAIProvider(baseUrl, "openai")
                                aiConnectionText = "OpenAI: ${j.optString("status")} • متصل: ${j.optBoolean("connected")} • ${j.optString("model")}\n${j.optString("message")}"
                                if (!j.optBoolean("connected")) error(j.optString("message"))
                                "نجح اختبار OpenAI الحقيقي."
                            }
                        }, modifier = Modifier.weight(1f)) { Text("اختبار OpenAI") }
                    }
                    OutlinedTextField(value = anthropicModel, onValueChange = { anthropicModel = it },
                        label = { Text("نموذج Anthropic Claude") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = anthropicApiKey, onValueChange = { anthropicApiKey = it },
                        label = { Text("مفتاح Anthropic API") }, singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), modifier = Modifier.fillMaxWidth())
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(enabled = !busy && anthropicApiKey.isNotBlank() && appConfigToken.isNotBlank(), onClick = {
                            val key = anthropicApiKey
                            runIo {
                                TradeApiClient.configureAIProvider(baseUrl, "anthropic", key, appConfigToken, anthropicModel)
                                anthropicApiKey = ""
                                aiConnectionText = "تم حفظ مفتاح Anthropic على الخادم. المفتاح لم يُعرض مجددًا. اضغط اختبار الاتصال للتحقق من طلب حي."
                                "تم حفظ إعداد Anthropic."
                            }
                        }, modifier = Modifier.weight(1f)) { Text("حفظ Anthropic") }
                        OutlinedButton(enabled = !busy, onClick = {
                            runIo {
                                val j = TradeApiClient.testAIProvider(baseUrl, "anthropic")
                                aiConnectionText = "Anthropic: ${j.optString("status")} • متصل: ${j.optBoolean("connected")} • ${j.optString("model")}\n${j.optString("message")}"
                                if (!j.optBoolean("connected")) error(j.optString("message"))
                                "نجح اختبار Anthropic الحقيقي."
                            }
                        }, modifier = Modifier.weight(1f)) { Text("اختبار Anthropic") }
                    }
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val status = TradeApiClient.aiProviderStatus(baseUrl)
                            val providers = status.optJSONObject("providers")
                            aiConnectionText = "OpenAI: ${providers?.optJSONObject("openai")?.optBoolean("configured")} • Gemini: ${providers?.optJSONObject("gemini")?.optBoolean("configured")} • Anthropic: ${providers?.optJSONObject("anthropic")?.optBoolean("configured")}\nرمز الإعداد متاح: ${status.optBoolean("configuration_available")}"
                            "تم تحديث حالة مزودي الذكاء الاصطناعي."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("تحديث حالة الربط") }
                    Text(aiConnectionText, style = MaterialTheme.typography.bodySmall)
                    Text("ملاحظة: استخدام OpenAI API منفصل عن اشتراك ChatGPT وقد يترتب عليه احتساب تكلفة API من حساب OpenAI.", style = MaterialTheme.typography.bodySmall)
                }
            }

            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("إعدادات Exness API", style = MaterialTheme.typography.titleLarge)
                    Text("أضف ملفًا مستقلًا لكل حساب. Trading Full key مرتبط بحساب واحد فقط؛ احفظ Demo وReal كلًّا على حدة. تُرسل البيانات عبر HTTPS وتُحفظ مشفرة على الخادم.", style = MaterialTheme.typography.bodySmall)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(onClick = { exnessAccountMode = "demo"; prefs.edit().putString("exness_account_mode", "demo").apply() }, enabled = exnessAccountMode != "demo") { Text("إعداد Demo") }
                        Button(onClick = { exnessAccountMode = "real"; prefs.edit().putString("exness_account_mode", "real").apply() }, enabled = exnessAccountMode != "real") { Text("إعداد Real") }
                    }
                    Text("الملف الجاري إعداده: ${if (exnessAccountMode == "demo") "Demo" else "Real"}", fontWeight = FontWeight.SemiBold)
                    OutlinedTextField(value = exnessApiKeyInput, onValueChange = { exnessApiKeyInput = it },
                        label = { Text("Exness API Key / Public ID") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessPrivateKeyInput, onValueChange = { exnessPrivateKeyInput = it },
                        label = { Text("Exness Private Signing Key") }, minLines = 2, maxLines = 4,
                        visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessAccountIdInput, onValueChange = { exnessAccountIdInput = it.filter(Char::isDigit) },
                        label = { Text("Exness Account ID") }, singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = exnessGatewayInput, onValueChange = { exnessGatewayInput = it },
                        label = { Text("Gateway URL من DNS Widget") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = appConfigToken, onValueChange = { appConfigToken = it },
                        label = { Text("رمز إدارة الخادم APP_CONFIG_TOKEN") }, singleLine = true,
                        visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password), modifier = Modifier.fillMaxWidth())
                    Button(enabled = !busy && exnessApiKeyInput.isNotBlank() && exnessPrivateKeyInput.isNotBlank() &&
                        exnessAccountIdInput.isNotBlank() && appConfigToken.isNotBlank(), onClick = {
                        val apiKey = exnessApiKeyInput; val privateKey = exnessPrivateKeyInput
                        val account = exnessAccountIdInput; val gateway = exnessGatewayInput
                        val profileMode = exnessAccountMode; val adminToken = appConfigToken
                        runIo {
                            TradeApiClient.configureExnessAccountProfile(baseUrl, adminToken, profileMode, apiKey, privateKey, account, gateway)
                            exnessApiKeyInput = ""; exnessPrivateKeyInput = ""
                            exnessCredentialSaveText = "تم حفظ ملف ${if (profileMode == "demo") "Demo" else "Real"} دون إرجاع الأسرار. اختبر الاتصال قبل الاستخدام."
                            "تم حفظ ملف حساب Exness."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("حفظ ملف ${if (exnessAccountMode == "demo") "Demo" else "Real"}") }
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val profiles = TradeApiClient.exnessAccountProfilesStatus(baseUrl).optJSONObject("profiles")
                            exnessCredentialSaveText = "Demo محفوظ: ${profiles?.optJSONObject("demo")?.optBoolean("configured")} • Real محفوظ: ${profiles?.optJSONObject("real")?.optBoolean("configured")}"
                            "تم تحديث حالة ملفات Demo وReal."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("عرض حالة الحسابين") }
                    Text(exnessCredentialSaveText, style = MaterialTheme.typography.bodySmall)
                    Text("مهم: يجب حفظ مفتاح Trading Full مستقل لكل حساب تريد التداول عليه. اسم الملف Demo/Real تختاره أنت؛ اختبار API يتحقق من رقم الحساب والمصادقة لكنه لا يستنتج نوع الحساب من الاسم. لا ترسل المفاتيح أو APP_CONFIG_TOKEN لأي شخص.", style = MaterialTheme.typography.bodySmall)
                }
            }

            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("التداول التلقائي الحي (${if (exnessAccountMode == "demo") "Demo" else "Real"})", style = MaterialTheme.typography.titleLarge)
                    Text("عند التشغيل يحلل الخادم ${symbol} على فريم ${timeframe} عند إغلاق كل شمعة، ويرسل صفقة بوقف وهدف إذا تحققت الشروط (Score ≥ ${autoMinScore.toIntOrNull() ?: 90}). حجم 0.01 كحد أقصى، صفقة واحدة مفتوحة، وإيقاف تلقائي عند خسارة يومية أو 3 أخطاء متتالية. يعمل على الخادم حتى لو أغلقت التطبيق. يتطلب تفعيل المتغيرات الخاصة على الخادم ورمز APP_CONFIG_TOKEN.", style = MaterialTheme.typography.bodySmall)
                    if (exnessAccountMode == "real") {
                        Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                            Checkbox(checked = autoLiveRealAck, onCheckedChange = { autoLiveRealAck = it })
                            Text("أدرك أن هذا حساب حقيقي وقد أخسر رأس المال.", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    Text("مراجعة الذكاء الاصطناعي (تمنع الصفقة فقط ولا تفتح صفقات؛ تتطلب مفتاح المزوّد على الخادم)", style = MaterialTheme.typography.bodySmall)
                    listOf("" to "بدون", "gemini" to "Gemini", "openai" to "OpenAI", "anthropic" to "Claude").forEach { (id, label) ->
                        Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                            RadioButton(selected = autoLiveAiProvider == id, onClick = {
                                autoLiveAiProvider = id; prefs.edit().putString("auto_live_ai_provider", id).apply() })
                            Text(label, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    Button(enabled = !busy && symbol.matches(Regex("[A-Za-z0-9._-]{1,11}")) && (exnessAccountMode == "demo" || autoLiveRealAck),
                        onClick = {
                            val m = exnessAccountMode; val tok = appConfigToken; val sc = (autoMinScore.toIntOrNull() ?: 90).coerceIn(50, 100)
                            runIo {
                                val r = TradeApiClient.autoLiveStart(baseUrl, tok, m, symbol, timeframe, sc, aiProvider = autoLiveAiProvider)
                                autoLiveStatusText = "يعمل ✅ ${r.optString("account_mode")} • ${r.optString("instrument")} • ${r.optString("timeframe")}"
                                "تم تشغيل التداول التلقائي."
                            }
                        }, modifier = Modifier.fillMaxWidth()) { Text("▶ تشغيل التداول التلقائي") }
                    Button(enabled = !busy, colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                        onClick = {
                            runIo {
                                TradeApiClient.autoLiveStop(baseUrl)
                                autoLiveStatusText = "متوقف ⛔ (المراكز المفتوحة تبقى بوقفها وهدفها)"
                                "تم الإيقاف الطارئ."
                            }
                        }, modifier = Modifier.fillMaxWidth()) { Text("⛔ إيقاف طارئ") }
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val r = TradeApiClient.autoLiveStatus(baseUrl)
                            val lim = r.optJSONObject("limits")
                            autoLiveStatusText = "الحالة: ${if (r.optBoolean("armed")) "يعمل" else "متوقف"} • الحساب: ${r.optString("account_mode")} • AI: ${r.optString("ai_provider").ifBlank { "بدون" }}\nآخر قرار: ${r.optString("last_decision")} — ${r.optString("last_reason")}\nأوامر أُرسلت: ${r.optInt("orders_sent")} • أخطاء متتالية: ${r.optInt("consecutive_failures")}\nسبب الإيقاف: ${r.optString("halted_reason").ifBlank { "—" }}\nحد الخسارة اليومية: ${lim?.optDouble("max_daily_equity_loss_pct")}%"
                            "تم تحديث حالة التداول التلقائي."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("تحديث الحالة") }
                    Text(autoLiveStatusText, style = MaterialTheme.typography.bodySmall)
                    Text("تنبيه: لا يوجد ضمان للربح. جرّب على Demo لأسابيع قبل التفكير في الحقيقي.", style = MaterialTheme.typography.bodySmall)
                }
            }

            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Exness API — التحليل والتنفيذ التجريبي التلقائي", style = MaterialTheme.typography.titleLarge)
                    Text("يحلل بيانات Exness ثم يدير مراكز Paper افتراضية تلقائياً مع وقف وهدف وحدود خسارة. لا يرسل هذا المحاكي أي أوامر تداول إلى الوسيط، ولا يحتاج Windows أو MT5.", style = MaterialTheme.typography.bodySmall)
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Column(Modifier.weight(1f)) {
                            Text("التحليل التلقائي من Exness", fontWeight = FontWeight.SemiBold)
                            Text("يفحص ويُحدّث سجل Paper تلقائياً أثناء فتح التطبيق، ويستخدم WorkManager بالخلفية (بحد أدنى 15 دقيقة وفق قيود Android).", style = MaterialTheme.typography.bodySmall)
                        }
                        Switch(checked = autoExnessMonitor, onCheckedChange = {
                            autoExnessMonitor = it
                            prefs.edit().putBoolean("auto_exness_monitor", it).apply()
                            if (!it) ExnessBackgroundWorker.cancel(context)
                        })
                    }
                    Text("إعدادات جلسة التداول التجريبي", style = MaterialTheme.typography.titleMedium)
                    OutlinedTextField(value = autoMaxTrades, onValueChange = { autoMaxTrades = it.filter(Char::isDigit).take(3) },
                        label = { Text("أقصى عدد صفقات في الجلسة (1–100)") }, singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = autoDurationMinutes, onValueChange = { autoDurationMinutes = it.filter(Char::isDigit).take(4) },
                        label = { Text("مدة الجلسة بالدقائق (1–1440)") }, singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = autoMinScore, onValueChange = { autoMinScore = it.filter(Char::isDigit).take(3) },
                        label = { Text("أقل درجة لقبول الإشارة (50–100، الافتراضي 90)") }, singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.fillMaxWidth())
                    Text("ماذا يحدث بعد خسارة صفقة؟", fontWeight = FontWeight.SemiBold)
                    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        RadioButton(selected = autoLossAction == "stop_session", onClick = { autoLossAction = "stop_session" })
                        Text("إيقاف الجلسة")
                    }
                    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        RadioButton(selected = autoLossAction == "pause_one_candle", onClick = { autoLossAction = "pause_one_candle" })
                        Text("توقف شمعة واحدة ثم استئناف")
                    }
                    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        RadioButton(selected = autoLossAction == "half_stake", onClick = { autoLossAction = "half_stake" })
                        Text("متابعة بنصف حجم الصفقة")
                    }
                    Button(enabled = (autoMaxTrades.toIntOrNull()?.let { it in 1..100 } == true) && (autoDurationMinutes.toIntOrNull()?.let { it in 1..1440 } == true) && (autoMinScore.toIntOrNull()?.let { it in 50..100 } == true),
                        onClick = {
                            prefs.edit().putInt("auto_paper_max_trades", autoMaxTrades.toInt())
                                .putInt("auto_paper_duration_minutes", autoDurationMinutes.toInt())
                                .putInt("auto_paper_min_score", autoMinScore.toInt())
                                .putString("auto_paper_loss_action", autoLossAction).apply()
                            activeAutoMinScore = autoMinScore.toInt()
                            activeAutoMaxTrades = autoMaxTrades.toInt()
                            activeAutoDurationMinutes = autoDurationMinutes.toInt()
                            activeAutoLossAction = autoLossAction
                            autoExnessStatusText = "تم حفظ حدود الجلسة. يبدأ تطبيقها في التشغيل التلقائي التالي."
                        }, modifier = Modifier.fillMaxWidth()) { Text("حفظ إعدادات الجلسة") }
                    OutlinedButton(onClick = {
                        autoSessionStartedAt = System.currentTimeMillis()/1000L
                        prefs.edit().putLong("auto_paper_session_started_at", autoSessionStartedAt).apply()
                        autoExnessStatusText = "بدأت جلسة Paper جديدة بالحدود الحالية."
                    }, modifier = Modifier.fillMaxWidth()) { Text("بدء جلسة جديدة / إعادة ضبط المؤقت") }
                    Text("الحد الافتراضي 90/100 وقابل للتعديل من 50 إلى 100. Score درجة داخلية لترتيب الإشارات وليست احتمال ربح أو ضمانًا للفوز؛ لا تدخل إلا عند تحقق بقية شروط الجودة والمخاطر.", style = MaterialTheme.typography.bodySmall)
                    Text(autoExnessStatusText, style = MaterialTheme.typography.bodySmall)
                    Text(prefs.getString("auto_exness_bg_status", "") ?: "", style = MaterialTheme.typography.bodySmall)
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val status = TradeApiClient.exnessLiveStatus(baseUrl)
                            val gates = status.optJSONObject("account_execution")
                            exnessApiStatusText = "بوابات التنفيذ اليدوي على الخادم: Demo=${gates?.optBoolean("demo")} • Real=${gates?.optBoolean("real")}\nالتداول الآلي الحقيقي: ${status.optBoolean("automatic_execution")}\nحدود الحماية: حجم أقصى ${status.optJSONObject("live_controls")?.optString("max_volume_hard_cap")} لوت • مراكز ${status.optJSONObject("live_controls")?.optInt("max_open_positions_default")} • طلبات يومية ${status.optJSONObject("live_controls")?.optInt("max_daily_requests_default")}\nلم يتم إرسال أي أمر."
                            "تم فحص بوابات التداول وحالة الحماية."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("فحص بوابات Demo وReal للتداول الحقيقي") }
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val status = TradeApiClient.exnessApiStatus(baseUrl)
                            val missing = status.optJSONArray("missing_settings")?.joinStrings().orEmpty()
                            exnessApiStatusText = "الإعداد مكتمل: ${status.optBoolean("configured")}\nالاتصال المؤكد: ${status.optBoolean("connection_verified")}\nالإعدادات الناقصة: ${if (missing.isBlank()) "لا يوجد" else missing}\nالتنفيذ: ${status.optString("execution", "disabled")}"
                            "تم فحص إعدادات Exness API."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("فحص إعدادات Exness API") }
                    Button(enabled = !busy, onClick = {
                        val profileMode = exnessAccountMode
                        runIo {
                            val result = TradeApiClient.testExnessAccountProfile(baseUrl, profileMode)
                            exnessApiStatusText = "الحساب: ${result.optString("account_mode")} • آخر 4 أرقام: ${result.optString("account_id_suffix")}\nالاتصال المؤكد: ${result.optBoolean("connection_verified")}\nقراءة الحساب: ${result.optBoolean("account_read_succeeded")}\nاسم الحساب: ${result.optString("account_name")} • العملة: ${result.optString("currency")}\nAccess Point: ${result.optString("access_point_host")}\nلم يتم إرسال أي أمر."
                            require(result.optBoolean("connection_verified") && result.optBoolean("account_read_succeeded")) { "لم يكتمل اختبار القراءة من Exness." }
                            "نجح اختبار Exness API للقراءة فقط."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("اختبار اتصال Exness للقراءة فقط") }
                    OutlinedButton(enabled = !busy && symbol.matches(Regex("[A-Za-z0-9._-]{1,11}")), onClick = {
                        val profileMode = exnessAccountMode
                        runIo {
                            val result = TradeApiClient.exnessAccountPreflight(baseUrl, profileMode, symbol)
                            val conditions = result.optJSONObject("instrument_conditions")
                            val blockers = result.optJSONArray("readiness_blockers")?.joinStrings().orEmpty()
                            exnessApiStatusText = "فحص جاهزية Exness (قراءة فقط): ${result.optBoolean("connection_read_verified")}\nالأداة: ${result.optString("instrument")} • وضع التداول: ${conditions?.optString("trade_mode", "غير معروف")}\nحجم الصفقة: ${conditions?.optString("volume_min", "—")} إلى ${conditions?.optString("volume_max", "—")} • خطوة ${conditions?.optString("volume_step", "—")}\nدقة السعر: ${conditions?.optInt("point_digits", -1)} • المراكز المفتوحة: ${result.optInt("open_positions_count", -1)}\nحدود API تمت قراءتها: ${result.optBoolean("connection_read_verified")} • Live enabled: ${result.optBoolean("live_trading_enabled")}\nموانع الفحص: ${if (blockers.isBlank()) "لا يوجد مانع ظاهر في بيانات القراءة" else blockers}\nلم يتم إرسال أي أمر."
                            "اكتمل فحص شروط الأداة والحساب للقراءة فقط."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("فحص شروط الأداة والمراكز والحدود — دون تداول") }
                    Text(exnessApiStatusText, style = MaterialTheme.typography.bodySmall)
                    Text("تنبيه: محاكي Paper يعتمد على الشموع التاريخية ويستبعد السبريد والانزلاق والعمولات؛ لا يعكس نتائج تنفيذ الوسيط. التداول الحقيقي مغلق وغير متاح في هذه النسخة.", style = MaterialTheme.typography.bodySmall)
                }
            }

            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("تحليل بيانات الشموع", style = MaterialTheme.typography.titleLarge)
                    OutlinedTextField(value = symbol, onValueChange = {
                        symbol = it
                        monitorPrefs.edit().putString(ScreenCaptureService.KEY_MONITOR_SYMBOL, it).apply()
                    }, label = { Text("رمز الأصل كما يظهر في Exness") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Text("مصدر البيانات: Exness Trading API فقط. يمكنك جلب شموع تاريخية مباشرة إلى محرر التحليل.", style = MaterialTheme.typography.bodySmall)
                    OutlinedButton(enabled = !busy && symbol.isNotBlank(), onClick = {
                        runIo {
                            val fetched = TradeApiClient.fetchExnessCandles(baseUrl, symbol, timeframe, exnessAccountMode)
                            candlesJson = fetched.toString()
                            "تم جلب ${fetched.length()} شمعة من Exness عبر REST."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("جلب 300 شمعة من Exness") }
                    Button(enabled = !busy && symbol.isNotBlank(), onClick = {
                        runIo {
                            val result = TradeApiClient.analyzeExnessCandles(baseUrl, symbol, timeframe, mode, exnessAccountMode)
                            val reasons = result.optJSONArray("reasons")?.joinStrings().orEmpty()
                            analysisText = "${result.optString("symbol")} • ${result.optString("timeframe")}\nالنتيجة: ${result.optString("direction")}\nScore: ${result.optInt("score")}/100\nالجودة: ${result.optString("quality")}\nالنظام: ${result.optString("regime")}\nالشموع: ${result.optInt("candles_received")}\nالمصدر: ${result.optString("data_source")}\nالأسباب: $reasons\n${result.optString("disclaimer")}\nبيانات تاريخية فقط — لا تنفيذ حقيقي."
                            "اكتمل تحليل الشموع التاريخية مباشرة من Exness."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("تحليل Exness مباشرة دون تحرير JSON") }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        var tfExpanded by remember { mutableStateOf(false) }
                        Box(Modifier.weight(1f)) {
                            OutlinedButton(onClick = { tfExpanded = true }, modifier = Modifier.fillMaxWidth()) { Text("الفريم: $timeframe") }
                            DropdownMenu(expanded = tfExpanded, onDismissRequest = { tfExpanded = false }) {
                                listOf("1m", "5m", "15m", "1h").forEach { tf -> DropdownMenuItem(text = { Text(tf) }, onClick = { timeframe = tf; monitorPrefs.edit().putString(ScreenCaptureService.KEY_MONITOR_TIMEFRAME, tf).apply(); tfExpanded = false }) }
                            }
                        }
                    }
                    OutlinedTextField(
                        value = candlesJson, onValueChange = { candlesJson = it },
                        label = { Text("مصفوفة JSON لشموع OHLC") },
                        placeholder = { Text("[{\"timestamp\":1700000000,\"open\":1.1,\"high\":1.2,\"low\":1.0,\"close\":1.15}, ...]") },
                        minLines = 4, maxLines = 8, modifier = Modifier.fillMaxWidth()
                    )
                    Text("أدخل 60 شمعة صحيحة على الأقل، مرتبة زمنيًا، مع timestamp وopen/high/low/close لكل شمعة.", style = MaterialTheme.typography.bodySmall)
                    Button(enabled = !busy, onClick = {
                        runIo {
                            val result = TradeApiClient.analyzeWithSafetyGate(baseUrl, symbol, timeframe, mode,
                                candlesJson, marketClass, prefs)
                            lastAnalysis = result
                            postAnalysisNotification(context, result)
                            val reasons = result.optJSONArray("reasons")?.joinStrings().orEmpty()
                            val safety = result.optJSONObject("safety_gate")
                            analysisText = "${result.optString("symbol")} • ${result.optString("timeframe")}\nالاتجاه بعد فحص السلامة: ${result.optString("direction")}\nالقرار: ${safety?.optString("decision", "غير متاح")}\nأسباب المنع: ${safety?.optJSONArray("reasons")?.joinStrings().orEmpty()}\nScore: ${result.optInt("score")}/100\nالجودة: ${result.optString("quality")}\nالمصدر: ${result.optString("data_source")}\nالأسباب: $reasons\nPaper Trading فقط — لا تنفيذ حقيقي."
                            "اكتمل التحليل التجريبي."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("تحليل الشموع") }
                    Text(analysisText, style = MaterialTheme.typography.bodyMedium)
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.reviewWithAI(baseUrl, symbol, timeframe, mode, candlesJson, listOf("openai", "gemini", "anthropic"))
                            val consensus = j.optJSONObject("ai_consensus")
                            val reviews = j.optJSONArray("ai_reviews")
                            aiReviewText = "مراجعة OpenAI وGemini وAnthropic:\n${reviews?.toString(2).orEmpty()}\n\nتحفظ المحرك: ${consensus?.optBoolean("advisory_stop") == true} • اختلاف مع المحرك: ${consensus?.optBoolean("engine_disagreement") == true}\n${j.optString("disclaimer")}"
                            "اكتملت مراجعة OpenAI وGemini وAnthropic. لم تتغير إشارة المحرك."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("مراجعة مشتركة: OpenAI + Gemini + Claude") }
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.reviewWithAI(baseUrl, symbol, timeframe, mode, candlesJson, listOf("gemini"))
                            aiReviewText = "Gemini فقط:\n${j.optJSONArray("ai_reviews")?.toString(2).orEmpty()}\n${j.optString("disclaimer")}"
                            "اكتملت مراجعة Gemini."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("مراجعة Gemini فقط") }
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.reviewWithAI(baseUrl, symbol, timeframe, mode, candlesJson, listOf("openai"))
                            aiReviewText = "OpenAI فقط:\n${j.optJSONArray("ai_reviews")?.toString(2).orEmpty()}\n${j.optString("disclaimer")}"
                            "اكتملت مراجعة OpenAI."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("مراجعة OpenAI فقط") }
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.reviewWithAI(baseUrl, symbol, timeframe, mode, candlesJson, listOf("anthropic"))
                            aiReviewText = "Anthropic Claude فقط:\n${j.optJSONArray("ai_reviews")?.toString(2).orEmpty()}\n${j.optString("disclaimer")}"
                            "اكتملت مراجعة Anthropic."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("مراجعة Anthropic فقط") }
                    Text(aiReviewText, style = MaterialTheme.typography.bodySmall)
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.runMlResearch(baseUrl, symbol, timeframe, mode, candlesJson)
                            val report = j.optJSONObject("research")
                            mlResearchText = "اتجاه بحثي غير معاير: ${report?.optString("experimental_bias")}\nدرجة الصعود غير المعايرة: ${report?.optDouble("ensemble_up_score_uncalibrated_pct")}٪\nنتائج الاختبار: ${report?.optJSONArray("models")?.toString(2).orEmpty()}\n${report?.optString("warning")}"
                            "اكتمل اختبار ML ببيانات زمنية منفصلة."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("اختبار نماذج ML على البيانات التاريخية") }
                    Text(mlResearchText, style = MaterialTheme.typography.bodySmall)
                    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Switch(checked = recordForecastObservation, onCheckedChange = { recordForecastObservation = it })
                        Text("تسجيل التوقع اختياريًا لقياسه لاحقًا مقابل السعر الفعلي")
                    }
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.runChronos2Forecast(baseUrl, symbol, timeframe, mode, candlesJson, 3, recordForecastObservation)
                            val report = j.optJSONObject("research")
                            chronosForecastText = "Chronos-2 • الانحياز البحثي: ${report?.optString("forecast_bias")} • التغير الوسيط: ${report?.optDouble("final_median_change_pct")}٪\nالتوقعات: ${report?.optJSONArray("forecast")?.toString(2).orEmpty()}\n${report?.optString("warning")}"
                            "اكتمل توقع Chronos-2 البحثي؛ لا يمثل إشارة دخول."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("تجربة توقع السعر بـ Chronos-2") }
                    Text(chronosForecastText, style = MaterialTheme.typography.bodySmall)
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.runTtmForecast(baseUrl, symbol, timeframe, mode, candlesJson, 3, recordForecastObservation)
                            val report = j.optJSONObject("research")
                            ttmForecastText = "TinyTimeMixer • الانحياز البحثي: ${report?.optString("forecast_bias")} • التغير: ${report?.optDouble("final_median_change_pct")}٪\nالتوقعات: ${report?.optJSONArray("forecast")?.toString(2).orEmpty()}\n${report?.optString("warning")}"
                            "اكتمل توقع TinyTimeMixer البحثي؛ لا يمثل إشارة دخول."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("تجربة توقع السعر بـ TinyTimeMixer") }
                    Text(ttmForecastText, style = MaterialTheme.typography.bodySmall)
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.runUnifiedModelComparison(baseUrl, symbol, timeframe, mode, candlesJson, 5)
                            val classification = j.optJSONObject("classification_track")
                            val forecast = j.optJSONObject("price_forecast_track")
                            unifiedComparisonText = "التصنيف: ${classification?.toString(2).orEmpty()}\nتوقع السعر: ${forecast?.toString(2).orEmpty()}\n${j.optString("comparison_policy")}"
                            "اكتملت المقارنة الموحدة؛ تحقق من توفر كل نموذج في النتيجة."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("مقارنة موحدة: TTM + Chronos + RF + Optuna + Baselines") }
                    Text(unifiedComparisonText, style = MaterialTheme.typography.bodySmall)
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.runForecastEvaluation(baseUrl, symbol, timeframe, mode,
                                candlesJson, horizon = 1, maxOrigins = 8, includeFoundationModels = false)
                            val report = j.optJSONObject("research")
                            forecastEvaluationText = "Rolling-origin • عدد النقاط: ${report?.optInt("origin_count")}\nالمقاييس: ${report?.optJSONObject("metrics")?.toString(2).orEmpty()}\nالترتيب حسب MAE: ${report?.optJSONArray("mae_ranking")?.toString().orEmpty()}\n${report?.optString("warning")}"
                            "اكتمل تقييم التوقعات على شموع لاحقة؛ النتائج بحثية فقط."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("تقييم التوقعات على بيانات لاحقة (Rolling-Origin)") }
                    Text(forecastEvaluationText, style = MaterialTheme.typography.bodySmall)
                }
            }

            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("تأكيد متعدد الأطر الزمنية", style = MaterialTheme.typography.titleLarge)
                    Text("أدخل كائن JSON يحتوي على شموع 60+ لكل فريم متاح. مثال: {\"1m\":[...],\"5m\":[...],\"15m\":[...],\"1h\":[...]}", style = MaterialTheme.typography.bodySmall)
                    OutlinedTextField(value = mtfCandlesJson, onValueChange = { mtfCandlesJson = it }, label = { Text("شموع كل فريم بصيغة JSON") }, minLines = 3, maxLines = 6, modifier = Modifier.fillMaxWidth())
                    Button(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.analyzeMultiTimeframe(baseUrl, symbol, mode, timeframe, mtfCandlesJson)
                            mtfText = "القرار: ${j.optString("decision")}\nالاتجاه: ${j.optString("direction")}\nتضارب: ${j.optBoolean("conflict")}\nالأسباب: ${j.optJSONArray("reasons")?.joinStrings().orEmpty()}"
                            "اكتمل فحص توافق الفريمات."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("افحص توافق الفريمات") }
                    Text(mtfText, style = MaterialTheme.typography.bodySmall)
                }
            }

            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("اقتصاديات العائد ونقطة التعادل", style = MaterialTheme.typography.titleLarge)
                    OutlinedTextField(value = payoutInput, onValueChange = { payoutInput = it }, label = { Text("نسبة العائد كرقم عشري (80% = 0.80)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = observedWinInput, onValueChange = { observedWinInput = it }, label = { Text("نسبة الفوز التاريخية الاختيارية (مثلاً 0.60)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Button(enabled = !busy, onClick = {
                        runIo {
                            val winRate = observedWinInput.trim().takeIf { it.isNotEmpty() }?.toDouble()
                            val j = TradeApiClient.payoutEconomics(baseUrl, payoutInput.toDouble(), winRate)
                            economicsText = "التعادل: ${j.optDouble("break_even_win_rate_pct")}٪\nالقيمة المتوقعة: ${if (j.isNull("expected_value_per_trade")) "غير محسوبة" else j.optDouble("expected_value_per_trade")}\nميزة إيجابية: ${if (j.isNull("edge_positive")) "غير معروفة" else j.optBoolean("edge_positive")}\n${j.optString("warning")}"
                            "تم حساب اقتصاديات العائد."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("احسب التعادل والقيمة المتوقعة") }
                    Text(economicsText, style = MaterialTheme.typography.bodySmall)
                }
            }

            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("إدارة المخاطر وسجل Paper Trading", style = MaterialTheme.typography.titleLarge)
                    OutlinedTextField(value = dayPnlInput, onValueChange = { dayPnlInput = it }, label = { Text("صافي نتيجة اليوم") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = lossStreakInput, onValueChange = { lossStreakInput = it }, label = { Text("الخسائر المتتالية") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = tradesTodayInput, onValueChange = { tradesTodayInput = it }, label = { Text("عدد صفقات اليوم") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    Button(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.checkRisk(baseUrl, dayPnlInput.toDouble(), lossStreakInput.toInt(), tradesTodayInput.toInt())
                            riskText = "القرار: ${j.optString("decision")}\nالأسباب: ${j.optJSONArray("reasons")?.joinStrings().orEmpty()}\nMartingale: ${j.optString("martingale")}"
                            "تم فحص حدود المخاطر."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("افحص حدود المخاطر") }
                    OutlinedButton(enabled = !busy && lastAnalysis != null, onClick = {
                        runIo {
                            val a = lastAnalysis ?: error("حلّل الشموع أولاً")
                            val j = TradeApiClient.savePaperTrade(baseUrl, symbol, timeframe, mode, a.optString("direction"), false, a.optString("regime"), a.optJSONArray("reasons")?.joinStrings().orEmpty())
                            journalText = "تم حفظ سجل تجريبي رقم ${j.optInt("id")} • الحالة pending"
                            "تم حفظ نتيجة التحليل في السجل التجريبي."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("احفظ آخر تحليل في سجل Paper") }
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.journalSummary(baseUrl)
                            journalText = "عدد السجلات: ${j.optInt("count")}\nالتجميع حسب الأصل والفريم والاستراتيجية: ${j.optJSONArray("groups")?.toString(2).orEmpty()}"
                            "تم تحميل ملخص سجل الصفقات."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("تحميل ملخص السجل") }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedButton(enabled = !busy, onClick = {
                            runIo {
                                val bytes = TradeApiClient.getBytes(baseUrl, "/journal/export.csv")
                                val saved = saveExportToDownloads(context, bytes, "trade_signal_lab_journal.csv", "text/csv")
                                journalText = "تم حفظ CSV في: $saved"
                                "تم تصدير سجل الصفقات CSV."
                            }
                        }, modifier = Modifier.weight(1f)) { Text("تصدير CSV") }
                        OutlinedButton(enabled = !busy, onClick = {
                            runIo {
                                val bytes = TradeApiClient.getBytes(baseUrl, "/journal/export.pdf")
                                val saved = saveExportToDownloads(context, bytes, "trade_signal_lab_journal.pdf", "application/pdf")
                                journalText = "تم حفظ PDF في: $saved"
                                "تم تصدير سجل الصفقات PDF."
                            }
                        }, modifier = Modifier.weight(1f)) { Text("تصدير PDF") }
                    }
                    OutlinedTextField(value = journalTradeId, onValueChange = { journalTradeId = it }, label = { Text("رقم السجل لتحديث النتيجة") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = journalOutcome, onValueChange = { journalOutcome = it }, label = { Text("النتيجة: win / loss / tie / rejected") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(value = journalPnl, onValueChange = { journalPnl = it }, label = { Text("صافي الربح/الخسارة الافتراضي") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedButton(enabled = !busy, onClick = {
                        runIo {
                            val j = TradeApiClient.updatePaperTradeOutcome(baseUrl, journalTradeId.toInt(), journalOutcome.trim(), journalPnl.toDouble())
                            journalText = "تم تحديث السجل ${j.optInt("id")} إلى ${j.optString("outcome")} • PnL ${j.optDouble("pnl")}"
                            "تم تحديث نتيجة السجل التجريبي."
                        }
                    }, modifier = Modifier.fillMaxWidth()) { Text("تحديث نتيجة صفقة Paper") }
                    Text(riskText, style = MaterialTheme.typography.bodySmall)
                    Text(journalText, style = MaterialTheme.typography.bodySmall)
                    Text("الحفظ محلي في SQLite افتراضيًا أو PostgreSQL عند ضبط DATABASE_URL. مصدر الأسعار المستهدف هو Exness Trading API؛ لم يُفعّل بث الأسعار بعد. حدود المخاطر الافتراضية قابلة للتخصيص في إعدادات Backend لاحقًا.", style = MaterialTheme.typography.bodySmall)
                }
            }

            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("حدود النسخة الحالية", style = MaterialTheme.typography.titleMedium)
                    Text("• OCR يقرأ النص الظاهر فقط؛ لا يعيد بناء OHLC من شكل الشموع تلقائيًا.")
                    Text("• تحليل الإشارات يتطلب 60 شمعة OHLC صالحة على الأقل.")
                    Text("• لا يوجد اتصال بنقاط WebSocket خاصة أو غير موثقة.")
                    Text("• لا يوجد تنفيذ صفقات أو نقر آلي. الوضع Paper Trading فقط.")
                    Text("• مصدر بيانات السوق المعتمد هو Exness فقط؛ لا تعتمد على أسعار وسيط آخر.")
                }
            }
        }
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

private fun postAnalysisNotification(context: Context, result: JSONObject) {
    if (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) return
    val channelId = "trade_signal_results_v2"
    val manager = context.getSystemService(NotificationManager::class.java)
    if (Build.VERSION.SDK_INT >= 26) {
        val channel = NotificationChannel(channelId, "Trading analysis alerts", NotificationManager.IMPORTANCE_HIGH).apply {
            description = "تنبيهات نتائج التحليل التجريبي بصوت واهتزاز وظهور منبثق"
            enableVibration(true)
            vibrationPattern = longArrayOf(0, 350, 180, 350)
            enableLights(true)
            lightColor = android.graphics.Color.GREEN
            setSound(android.media.RingtoneManager.getDefaultUri(android.media.RingtoneManager.TYPE_NOTIFICATION),
                android.media.AudioAttributes.Builder().setUsage(android.media.AudioAttributes.USAGE_NOTIFICATION).setContentType(android.media.AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
            lockscreenVisibility = android.app.Notification.VISIBILITY_PUBLIC
        }
        manager.createNotificationChannel(channel)
    }
    val symbol = result.optString("symbol", "الأصل المحدد")
    val direction = result.optString("direction", "WAIT")
    val score = result.optInt("score", 0)
    val quality = result.optString("quality", "unknown")
    val isEntryCandidate = direction in setOf("CALL", "PUT", "BUY", "SELL") && quality == "accepted"
    val headline = if (isEntryCandidate) "إشارة تحليل تجريبية: $direction" else "لا توجد إشارة دخول مؤكدة"
    val details = "$symbol • ${result.optString("timeframe")} • Score $score/100. Paper Trading فقط؛ تحقق من مصدر بيانات Exness وحداثتها قبل أي قرار."
    val openApp = PendingIntent.getActivity(context, 7301, Intent(context, MainActivity::class.java),
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    val notification = NotificationCompat.Builder(context, channelId)
        .setSmallIcon(android.R.drawable.ic_dialog_info)
        .setContentTitle(headline)
        .setContentText(details)
        .setStyle(NotificationCompat.BigTextStyle().bigText(details + "\nالمصدر: ${result.optString("data_source", "غير محدد")}. هذه ليست توصية مضمونة ولا تنفيذًا آليًا."))
        .setContentIntent(openApp)
        .setPriority(NotificationCompat.PRIORITY_MAX)
        .setCategory(NotificationCompat.CATEGORY_RECOMMENDATION)
        .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
        .setAutoCancel(true)
        .build()
    manager.notify(7301, notification)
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
