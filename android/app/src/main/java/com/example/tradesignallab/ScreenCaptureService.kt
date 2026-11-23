package com.example.tradesignallab

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.Image
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.SystemClock
import android.util.DisplayMetrics
import android.view.WindowManager
import androidx.core.app.NotificationCompat
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.TextRecognizer
import com.google.mlkit.vision.text.latin.TextRecognizerOptions
import java.util.concurrent.atomic.AtomicBoolean

class ScreenCaptureService : Service() {
    private var projection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var workerThread: HandlerThread? = null
    private var workerHandler: Handler? = null
    private var recognizer: TextRecognizer? = null
    private val processing = AtomicBoolean(false)
    private var lastOcrAt = 0L
    private var lastLiveParseAt = 0L
    private var lastTextHash = 0
    private var lastAlertSymbol = ""
    private var lastAlertAt = 0L
    private var monitorThread: HandlerThread? = null
    private var monitorHandler: Handler? = null
    private var lastSignalKey = ""
    private var lastSignalAlertAt = 0L

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopCapture()
            stopSelf()
            return START_NOT_STICKY
        }
        if (projection != null) return START_STICKY
        startForegroundCompat()
        val resultCode = intent?.getIntExtra(EXTRA_RESULT_CODE, 0) ?: 0
        val resultData = if (Build.VERSION.SDK_INT >= 33) {
            intent?.getParcelableExtra(EXTRA_RESULT_DATA, Intent::class.java)
        } else {
            @Suppress("DEPRECATION")
            intent?.getParcelableExtra(EXTRA_RESULT_DATA)
        }
        if (resultData == null || resultCode == 0) {
            stopSelf()
            return START_NOT_STICKY
        }
        startProjection(resultCode, resultData)
        return START_NOT_STICKY
    }

    private fun startForegroundCompat() {
        val manager = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(NotificationChannel(CHANNEL_ID, "Screen analysis", NotificationManager.IMPORTANCE_LOW))
            manager.createNotificationChannel(NotificationChannel(ALERT_CHANNEL_ID, "Market screen observations", NotificationManager.IMPORTANCE_DEFAULT))
            val signalChannel = NotificationChannel(SIGNAL_CHANNEL_ID, "Trading signal alerts", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "تنبيهات مرشحات التداول التجريبية بصوت واهتزاز وظهور منبثق"
                enableVibration(true)
                vibrationPattern = longArrayOf(0, 350, 180, 350)
                enableLights(true)
                lightColor = android.graphics.Color.GREEN
                setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION),
                    AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build())
                lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            }
            manager.createNotificationChannel(signalChannel)
        }
        val stopIntent = Intent(this, ScreenCaptureService::class.java).setAction(ACTION_STOP)
        val stopPending = PendingIntent.getService(this, 22, stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val notification: Notification = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .setContentTitle("Trade Signal Lab")
            .setContentText("قراءة الشاشة مفعّلة بموافقتك — اضغط إيقاف لإنهاء الالتقاط")
            .setOngoing(true)
            .addAction(android.R.drawable.ic_media_pause, "إيقاف", stopPending)
            .build()
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIFICATION_ID, notification, android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun startProjection(resultCode: Int, data: Intent) {
        try {
            val manager = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            val mediaProjection = manager.getMediaProjection(resultCode, data)
            projection = mediaProjection
            recognizer = TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS)
            workerThread = HandlerThread("TradeScreenOCR").also { it.start() }
            workerHandler = Handler(workerThread!!.looper)
            mediaProjection.registerCallback(object : MediaProjection.Callback() {
                override fun onStop() {
                    stopCapture()
                    stopSelf()
                }
            }, workerHandler)

            val metrics = DisplayMetrics()
            @Suppress("DEPRECATION")
            (getSystemService(WINDOW_SERVICE) as WindowManager).defaultDisplay.getRealMetrics(metrics)
            val width = metrics.widthPixels.coerceAtLeast(1)
            val height = metrics.heightPixels.coerceAtLeast(1)
            val density = metrics.densityDpi
            imageReader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2)
            imageReader!!.setOnImageAvailableListener({ reader -> processLatestImage(reader.acquireLatestImage()) }, workerHandler)
            virtualDisplay = mediaProjection.createVirtualDisplay(
                "TradeSignalLabScreen", width, height, density,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                imageReader!!.surface, null, workerHandler
            )
            broadcastStatus("بدأ التقاط الشاشة. تتم معالجة OCR محليًا على الهاتف.")
            startMarketMonitor()
        } catch (e: Exception) {
            broadcastStatus("تعذر بدء مشاركة الشاشة: ${e.javaClass.simpleName}")
            stopCapture()
            stopSelf()
        }
    }

    private fun processLatestImage(image: Image?) {
        if (image == null) return
        // Capture remains user-consented, but OCR is processed only while the
        // approved broker app is the foreground package; broker-screen capture is disabled in this Exness MT5 build.
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        if (!prefs.getBoolean(KEY_BROKER_FOREGROUND, false) || !prefs.getBoolean(KEY_MONITORING, false)) {
            image.close()
            return
        }
        val now = SystemClock.elapsedRealtime()
        if (now - lastOcrAt < LIVE_FRAME_ANALYSIS_INTERVAL_MS || !processing.compareAndSet(false, true)) {
            image.close(); return
        }
        lastOcrAt = now
        val bitmap = try { imageToBitmap(image) } catch (_: Exception) { null } finally { image.close() }
        if (bitmap == null) { processing.set(false); return }
        val frameAnalysisStartedAt = SystemClock.elapsedRealtime()
        processLiveCandles(bitmap)
        val activeRecognizer = recognizer
        if (activeRecognizer == null) { bitmap.recycle(); processing.set(false); return }
        activeRecognizer.process(InputImage.fromBitmap(bitmap, 0))
            .addOnSuccessListener { result ->
                val text = result.text.trim()
                if (text.isNotBlank() && text.hashCode() != lastTextHash) {
                    lastTextHash = text.hashCode()
                    val clipped = text.take(12000)
                    getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString(KEY_LAST_OCR, clipped).apply()
                    val update = Intent(ACTION_OCR_UPDATE).setPackage(packageName).putExtra(EXTRA_OCR_TEXT, clipped)
                    sendBroadcast(update)
                    notifyScreenObservation(clipped)
                }
            }
            .addOnFailureListener { broadcastStatus("تعذر التعرف على النص في هذه اللقطة.") }
            .addOnCompleteListener {
                val elapsed = (SystemClock.elapsedRealtime() - frameAnalysisStartedAt).coerceAtLeast(0L)
                getSharedPreferences(PREFS, MODE_PRIVATE).edit()
                    .putLong(KEY_LAST_FRAME_ANALYSIS_MS, elapsed)
                    .putLong(KEY_LAST_FRAME_ANALYSIS_AT, System.currentTimeMillis())
                    .apply()
                broadcastStatus("اكتمل تحليل إطار الشاشة محليًا خلال ${elapsed} مللي ثانية. بيانات الشموع تظل مرشحة وتحتاج تحققًا.")
                bitmap.recycle()
                processing.set(false)
            }
    }


    /** Reconstructs unverified candle candidates locally from the live frame; no image is uploaded. */
    private fun processLiveCandles(bitmap: Bitmap) {
        val now = SystemClock.elapsedRealtime()
        if (now - lastLiveParseAt < LIVE_CANDLE_PARSE_INTERVAL_MS) return
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        val top = prefs.getString(KEY_LIVE_PRICE_TOP, "")?.toDoubleOrNull() ?: return
        val bottom = prefs.getString(KEY_LIVE_PRICE_BOTTOM, "")?.toDoubleOrNull() ?: return
        val timeframe = when (prefs.getString(KEY_MONITOR_TIMEFRAME, "1m")) {
            "1m" -> 60L; "5m" -> 300L; "15m" -> 900L; "1h" -> 3600L; else -> return
        }
        val roiX = prefs.getString(KEY_LIVE_ROI_X, "0.08")?.toDoubleOrNull() ?: return
        val roiY = prefs.getString(KEY_LIVE_ROI_Y, "0.12")?.toDoubleOrNull() ?: return
        val roiW = prefs.getString(KEY_LIVE_ROI_W, "0.84")?.toDoubleOrNull() ?: return
        val roiH = prefs.getString(KEY_LIVE_ROI_H, "0.68")?.toDoubleOrNull() ?: return
        val upColor = runCatching { android.graphics.Color.parseColor(prefs.getString(KEY_LIVE_BULL_COLOR, "#00C878")) }.getOrNull() ?: return
        val downColor = runCatching { android.graphics.Color.parseColor(prefs.getString(KEY_LIVE_BEAR_COLOR, "#FF5050")) }.getOrNull() ?: return
        lastLiveParseAt = now
        val parseStartedAt = SystemClock.elapsedRealtime()
        var crop: Bitmap? = null
        try {
            require(listOf(roiX, roiY, roiW, roiH).all { it.isFinite() } && roiX >= 0.0 && roiY >= 0.0 &&
                roiW > 0.0 && roiH > 0.0 && roiX + roiW <= 1.0 && roiY + roiH <= 1.0) { "قيم منطقة الشارت يجب أن تكون نسبًا صحيحة بين 0 و1" }
            val left = (roiX * bitmap.width).toInt().coerceIn(0, bitmap.width - 1)
            val topPx = (roiY * bitmap.height).toInt().coerceIn(0, bitmap.height - 1)
            val width = (roiW * bitmap.width).toInt().coerceIn(1, bitmap.width - left)
            val height = (roiH * bitmap.height).toInt().coerceIn(1, bitmap.height - topPx)
            val cropBitmap = Bitmap.createBitmap(bitmap, left, topPx, width, height)
            crop = cropBitmap
            val pixels = IntArray(width * height)
            cropBitmap.getPixels(pixels, 0, width, 0, 0, width, height)
            val config = LiveCandleReconstructor.Config(
                roiX = 0.0, roiY = 0.0, roiWidth = 1.0, roiHeight = 1.0,
                priceAtTop = top, priceAtBottom = bottom, timeframeSeconds = timeframe,
                bullishColor = upColor, bearishColor = downColor
            )
            val candles = LiveCandleReconstructor.reconstruct(pixels, width, height, config, System.currentTimeMillis() / 1000L)
            val json = org.json.JSONArray()
            candles.forEach { c -> json.put(org.json.JSONObject().put("timestamp", c.timestamp).put("open", c.open)
                .put("high", c.high).put("low", c.low).put("close", c.close)) }
            val parseElapsed = (SystemClock.elapsedRealtime() - parseStartedAt).coerceAtLeast(0L)
            prefs.edit().putString(KEY_LIVE_CANDLES_JSON, json.toString())
                .putLong(KEY_LIVE_CANDLES_AT, System.currentTimeMillis())
                .putLong(KEY_LAST_CANDLE_PARSE_MS, parseElapsed).apply()
            sendBroadcast(Intent(ACTION_LIVE_CANDLES_UPDATE).setPackage(packageName)
                .putExtra(EXTRA_LIVE_CANDLES_JSON, json.toString()))
            broadcastStatus("تم استخراج ${candles.size} شمعة مرشحة محليًا خلال ${parseElapsed} مللي ثانية. القيم غير موثقة وتحتاج مراجعة قبل التحليل.")
        } catch (e: Exception) {
            val parseElapsed = (SystemClock.elapsedRealtime() - parseStartedAt).coerceAtLeast(0L)
            prefs.edit().putLong(KEY_LAST_CANDLE_PARSE_MS, parseElapsed).apply()
            broadcastStatus("فشل استخراج الشموع بعد ${parseElapsed} مللي ثانية: ${e.message ?: "تحقق من معايرة الشارت"}")
        } finally {
            runCatching { if (crop != null && crop !== bitmap) crop?.recycle() }
        }
    }

    private fun startMarketMonitor() {
        // External market-price polling is intentionally disabled. The selected
        // project mode is screen-derived observations only; OCR text is not OHLC
        // and must never be promoted into a trade signal without validated candles.
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        if (!prefs.getBoolean(KEY_MONITORING, false)) return
        broadcastStatus("خدمة قراءة الشاشة القديمة غير مفعلة في إصدار Exness MT5. استخدم جسر MT5 للحصول على شموع الوسيط مباشرة.")
    }

    private fun notifyMarketCandidate(result: org.json.JSONObject) {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) return
        val symbol = result.optString("symbol", "أصل غير معروف")
        val direction = result.optString("direction", "WAIT")
        val timeframe = result.optString("timeframe", "")
        val key = "$symbol|$direction|$timeframe"
        val now = SystemClock.elapsedRealtime()
        if (key == lastSignalKey && now - lastSignalAlertAt < SIGNAL_COOLDOWN_MS) return
        lastSignalKey = key
        lastSignalAlertAt = now
        val reasons = result.optJSONArray("reasons")
        val reasonText = if (reasons != null && reasons.length() > 0) reasons.optString(0) else "توافق قواعد المحرك"
        val openApp = PendingIntent.getActivity(this, 72, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val directionLabel = when (direction) {
            "BUY", "CALL" -> "صعود / شراء"
            "SELL", "PUT" -> "هبوط / بيع"
            else -> "انتظار"
        }
        val price = result.optDouble("latest_price", Double.NaN)
        val priceLine = if (price.isFinite()) "السعر المرجعي: ${"%.6f".format(java.util.Locale.US, price)}" else "السعر المرجعي غير متاح"
        val age = result.optLong("latest_candle_age_seconds", -1L)
        val ageLine = if (age >= 0) "عمر آخر شمعة: ${age} ثانية" else "عمر البيانات غير معروف"
        val title = "${if (direction in setOf("BUY", "CALL")) "🟢" else "🔴"} $direction — $directionLabel"
        val aiStatus = result.optJSONObject("ai_gate")?.optString("status", "not_requested") ?: "not_requested"
        val details = "$symbol • $timeframe\n$priceLine • $ageLine\n$reasonText\nمراجعة AI: $aiStatus\nالمصدر: بيانات خارجية للمقارنة فقط وليست أسعار Exness المؤكدة. Paper Trading فقط؛ لا تنفيذ تلقائي."
        val builder = NotificationCompat.Builder(this, SIGNAL_CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(title)
            .setContentText("$symbol • $timeframe • $priceLine")
            .setStyle(NotificationCompat.BigTextStyle().bigText(details))
            .setContentIntent(openApp)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setCategory(NotificationCompat.CATEGORY_RECOMMENDATION)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setAutoCancel(true)
            .setOnlyAlertOnce(false)
        getSystemService(NotificationManager::class.java).notify(MARKET_SIGNAL_NOTIFICATION_ID, builder.build())
    }

    private fun notifyScreenObservation(text: String) {
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        if (!prefs.getBoolean(KEY_MONITORING, false)) return
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) return
        val pairMatch = Regex("(?i)\\b[A-Z]{3}\\s*/\\s*[A-Z]{3}\\b").find(text)
        // OTC symbols on the platform are not always written as FX pairs (e.g. BNB OTC).
        // Keep the OTC suffix out of the provider symbol, but preserve the market class.
        val otcSingleMatch = Regex("(?i)\\b([A-Z][A-Z0-9._-]{1,14})\\s*\\(?OTC\\)?\\b").find(text)
        val symbol = pairMatch?.value?.replace(Regex("\\s+"), "")
            ?: otcSingleMatch?.groupValues?.getOrNull(1)?.uppercase(java.util.Locale.US)
        val detectedSpecialClass = when {
            Regex("\\bOTC\\b", RegexOption.IGNORE_CASE).containsMatchIn(text) -> "otc"
            Regex("quickler|boom|crash|composite|synthetic", RegexOption.IGNORE_CASE).containsMatchIn(text) -> "composite"
            else -> null
        }
        val timeframeMatch = Regex("(?i)\\b(1m|5m|15m|1h|1\\s*min(?:ute)?s?|5\\s*min(?:ute)?s?|15\\s*min(?:ute)?s?|1\\s*hour)\\b").find(text)
        val detectedTimeframe = timeframeMatch?.value?.lowercase()?.replace(Regex("\\s+"), "")?.let {
            when (it) { "1min", "1minute", "1minutes" -> "1m"; "5min", "5minute", "5minutes" -> "5m"; "15min", "15minute", "15minutes" -> "15m"; "1hour" -> "1h"; else -> it }
        }
        val detectedMode = when {
            Regex("fixed\\s*time|وقت\\s*ثابت", RegexOption.IGNORE_CASE).containsMatchIn(text) -> "fixed_time"
            Regex("forex|فوركس", RegexOption.IGNORE_CASE).containsMatchIn(text) -> "forex"
            else -> null
        }
        val edit = prefs.edit()
        if (symbol != null) edit.putString(KEY_MONITOR_SYMBOL, symbol)
        if (detectedTimeframe in setOf("1m", "5m", "15m", "1h")) edit.putString(KEY_MONITOR_TIMEFRAME, detectedTimeframe)
        if (detectedMode != null) edit.putString(KEY_MONITOR_MODE, detectedMode)
        // Never downgrade a user-selected OTC/composite class to real-market without explicit confirmation.
        if (detectedSpecialClass != null) edit.putString(KEY_MARKET_CLASS, detectedSpecialClass)
        edit.apply()
        if (symbol == null) return
        val now = SystemClock.elapsedRealtime()
        if (symbol.equals(lastAlertSymbol, ignoreCase = true) && now - lastAlertAt < ALERT_COOLDOWN_MS) return
        lastAlertSymbol = symbol
        lastAlertAt = now
        val openApp = PendingIntent.getActivity(this, 71, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val notification = NotificationCompat.Builder(this, ALERT_CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("تم رصد أصل على شاشة التداول")
            .setContentText("$symbol — لا توجد إشارة دخول مؤكدة؛ يلزم تحليل OHLC موثوق.")
            .setStyle(NotificationCompat.BigTextStyle().bigText("تم رصد نص $symbol من الشاشة. هذه ملاحظة OCR غير معتمدة وليست بيانات أسعار Exness. استخدم جسر MT5 للتحليل."))
            .setContentIntent(openApp)
            .setAutoCancel(true)
            .build()
        getSystemService(NotificationManager::class.java).notify(ALERT_NOTIFICATION_ID, notification)
    }

    private fun imageToBitmap(image: Image): Bitmap? {
        val plane = image.planes.firstOrNull() ?: return null
        val buffer = plane.buffer
        val pixelStride = plane.pixelStride
        val rowStride = plane.rowStride
        val rowPadding = rowStride - pixelStride * image.width
        val paddedWidth = image.width + rowPadding / pixelStride
        val padded = Bitmap.createBitmap(paddedWidth, image.height, Bitmap.Config.ARGB_8888)
        buffer.rewind()
        padded.copyPixelsFromBuffer(buffer)
        val cropped = Bitmap.createBitmap(padded, 0, 0, image.width, image.height)
        padded.recycle()
        return cropped
    }

    private fun broadcastStatus(message: String) {
        sendBroadcast(Intent(ACTION_STATUS).setPackage(packageName).putExtra(EXTRA_STATUS, message))
    }

    private fun stopCapture() {
        getSharedPreferences(PREFS, MODE_PRIVATE).edit()
            .putBoolean(KEY_MONITORING, false)
            .putBoolean(KEY_BROKER_FOREGROUND, false)
            .apply()
        runCatching { virtualDisplay?.release() }
        virtualDisplay = null
        runCatching { imageReader?.setOnImageAvailableListener(null, null); imageReader?.close() }
        imageReader = null
        val oldProjection = projection
        projection = null
        runCatching { oldProjection?.stop() }
        val oldRecognizer = recognizer
        recognizer = null
        runCatching { oldRecognizer?.close() }
        runCatching { workerThread?.quitSafely() }
        workerThread = null
        workerHandler = null
        processing.set(false)
        runCatching { monitorHandler?.removeCallbacksAndMessages(null); monitorThread?.quitSafely() }
        monitorHandler = null
        monitorThread = null
        broadcastStatus("تم إيقاف التقاط الشاشة ومراقبة السوق وتنظيف الموارد.")
    }

    override fun onDestroy() {
        stopCapture()
        super.onDestroy()
    }

    companion object {
        const val ACTION_START = "com.example.tradesignallab.CAPTURE_START"
        const val ACTION_STOP = "com.example.tradesignallab.CAPTURE_STOP"
        const val ACTION_OCR_UPDATE = "com.example.tradesignallab.OCR_UPDATE"
        const val ACTION_STATUS = "com.example.tradesignallab.CAPTURE_STATUS"
        const val ACTION_LIVE_CANDLES_UPDATE = "com.example.tradesignallab.LIVE_CANDLES_UPDATE"
        const val EXTRA_RESULT_CODE = "capture_result_code"
        const val EXTRA_RESULT_DATA = "capture_result_data"
        const val EXTRA_OCR_TEXT = "ocr_text"
        const val EXTRA_STATUS = "capture_status"
        const val EXTRA_LIVE_CANDLES_JSON = "live_candles_json"
        const val CHANNEL_ID = "trade_screen_capture"
        const val ALERT_CHANNEL_ID = "trade_market_observations"
        const val SIGNAL_CHANNEL_ID = "market_signal_alerts_v2"
        const val NOTIFICATION_ID = 7201
        const val ALERT_NOTIFICATION_ID = 7202
        const val MARKET_SIGNAL_NOTIFICATION_ID = 7203
        const val ALERT_COOLDOWN_MS = 10 * 60 * 1000L
        const val SIGNAL_COOLDOWN_MS = 10 * 60 * 1000L
        const val MONITOR_INTERVAL_MS = 60 * 1000L
        const val PREFS = "trade_screen_state"
        const val KEY_LAST_OCR = "last_ocr_text"
        const val KEY_LIVE_PRICE_TOP = "live_price_at_top"
        const val KEY_LIVE_PRICE_BOTTOM = "live_price_at_bottom"
        const val KEY_LIVE_ROI_X = "live_roi_x"
        const val KEY_LIVE_ROI_Y = "live_roi_y"
        const val KEY_LIVE_ROI_W = "live_roi_width"
        const val KEY_LIVE_ROI_H = "live_roi_height"
        const val KEY_LIVE_BULL_COLOR = "live_bullish_color"
        const val KEY_LIVE_BEAR_COLOR = "live_bearish_color"
        const val KEY_LIVE_CANDLES_JSON = "live_candles_json"
        const val KEY_LIVE_CANDLES_AT = "live_candles_at"
        const val KEY_LAST_FRAME_ANALYSIS_MS = "last_frame_analysis_ms"
        const val KEY_LAST_FRAME_ANALYSIS_AT = "last_frame_analysis_at"
        const val KEY_LAST_CANDLE_PARSE_MS = "last_candle_parse_ms"
        // Process at most one eligible frame per second to bound CPU/battery use.
        const val LIVE_FRAME_ANALYSIS_INTERVAL_MS = 1000L
        const val LIVE_CANDLE_PARSE_INTERVAL_MS = 1000L
        const val KEY_MONITORING = "monitoring_enabled"
        const val KEY_BROKER_FOREGROUND = "legacy_broker_foreground_disabled"
        const val KEY_NOTIFICATIONS_ALLOWED = "notifications_allowed"
        const val KEY_BACKEND_URL = "monitor_backend_url"
        const val KEY_MONITOR_SYMBOL = "monitor_symbol"
        const val KEY_MONITOR_TIMEFRAME = "monitor_timeframe"
        const val KEY_MONITOR_MODE = "monitor_mode"
        const val KEY_MARKET_CLASS = "monitor_market_class"
        const val KEY_AUTO_AI_REVIEW = "monitor_auto_ai_review"
    }
}
