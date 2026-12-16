package com.example.tradesignallab

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import org.json.JSONArray
import org.json.JSONObject
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.Response
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.concurrent.TimeUnit
import java.time.Instant
import java.time.temporal.ChronoUnit
import java.net.URLEncoder
import java.nio.charset.StandardCharsets

object SecureTokenStore {
    private fun preferences(context: Context) = EncryptedSharedPreferences.create(
        context,
        "tsl_secure_tokens",
        MasterKey.Builder(context).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )

    fun readApiToken(context: Context): String = runCatching {
        preferences(context.applicationContext).getString("backend_api_token", "").orEmpty()
    }.getOrDefault("")

    fun saveApiToken(context: Context, token: String) {
        preferences(context.applicationContext).edit().putString("backend_api_token", token.trim()).apply()
    }

    // The mobile credential is an admin token, never the backend encryption master key.
    // Read the legacy preference once for compatibility with existing installations.
    fun readAdminToken(context: Context): String = runCatching {
        val prefs = preferences(context.applicationContext)
        prefs.getString("admin_token", "").orEmpty().ifBlank {
            prefs.getString("app_config_token", "").orEmpty()
        }
    }.getOrDefault("")

    fun saveAdminToken(context: Context, token: String) {
        preferences(context.applicationContext).edit()
            .putString("admin_token", token.trim())
            .remove("app_config_token")
            .apply()
    }

    // Compatibility aliases for existing screens and call sites.
    fun readAppConfigToken(context: Context): String = readAdminToken(context)

    fun saveAppConfigToken(context: Context, token: String) = saveAdminToken(context, token)

    fun readTradeConfirmation(context: Context): String = runCatching {
        preferences(context.applicationContext).getString("trade_confirmation_token", "").orEmpty()
    }.getOrDefault("")

    fun saveTradeConfirmation(context: Context, token: String) {
        preferences(context.applicationContext).edit().putString("trade_confirmation_token", token.trim()).apply()
    }
}

internal object BlitzSleepGate {
    const val USER_MESSAGE = "بجهز السيرفر، ثانية"
    const val DEFAULT_RETRY_AFTER_SECONDS = 15L
    const val MAX_RETRY_AFTER_SECONDS = 60L

    fun isAsleep(header: String?): Boolean = header.equals("asleep", ignoreCase = true)

    fun retryAfterSeconds(value: String?): Long =
        value?.trim()?.toLongOrNull()?.coerceIn(1L, MAX_RETRY_AFTER_SECONDS)
            ?: DEFAULT_RETRY_AFTER_SECONDS
}

class BlitzServerAsleepException(
    message: String = BlitzSleepGate.USER_MESSAGE,
    val retryAfterSeconds: Long = BlitzSleepGate.DEFAULT_RETRY_AFTER_SECONDS
) : IllegalStateException(message)

internal class BlitzSleepGateInterceptor(
    private val wakeAndWait: (Request, Long) -> Unit
) : okhttp3.Interceptor {
    override fun intercept(chain: okhttp3.Interceptor.Chain): okhttp3.Response {
        val request = chain.request()
        val response = chain.proceed(request)
        if (!BlitzSleepGate.isAsleep(response.header("x-blitz-gate"))) return response

        val retryAfter = BlitzSleepGate.retryAfterSeconds(response.header("retry-after"))
        response.close()
        try {
            wakeAndWait(request, retryAfter)
        } catch (error: Exception) {
            throw java.io.IOException(BlitzSleepGate.USER_MESSAGE, error)
        }

        val retried = try {
            chain.proceed(request)
        } catch (error: java.io.IOException) {
            throw java.io.IOException(BlitzSleepGate.USER_MESSAGE, error)
        }
        if (BlitzSleepGate.isAsleep(retried.header("x-blitz-gate")) || retried.code >= 500) {
            retried.close()
            throw java.io.IOException(BlitzSleepGate.USER_MESSAGE)
        }
        return retried
    }
}

object TradeApiClient {
    /**
     * Prefer the public edge only after it is configured. An empty edge setting must
     * preserve an existing Blitz origin instead of blanking the installed app's URL.
     */
    fun resolveBackendBaseUrl(savedBaseUrl: String, configuredEdgeUrl: String): String {
        val saved = savedBaseUrl.trim()
        val edge = configuredEdgeUrl.trim()
        if (edge.isBlank()) return saved
        if (saved.isBlank()) return edge
        val savedHost = runCatching { java.net.URI(saved).host?.lowercase().orEmpty() }.getOrDefault("")
        return if (savedHost == "bakar.prod.page" || savedHost.endsWith(".bakar.prod.page")) edge else saved
    }
    @Volatile private var apiToken: String = ""

    fun setApiToken(token: String?) {
        apiToken = token?.trim().orEmpty()
    }

    private val wakeLock = Any()
    @Volatile private var blitzWakeSessionFactory: ((String, Long) -> AutoCloseable?)? = null
    @Volatile private var blitzWakeFallbackHandler: (() -> Unit)? = null

    fun setBlitzWakeHandlers(
        sessionFactory: ((String, Long) -> AutoCloseable?)?,
        fallbackHandler: (() -> Unit)?
    ) {
        blitzWakeSessionFactory = sessionFactory
        blitzWakeFallbackHandler = fallbackHandler
    }
    private val sharedConnectionPool = okhttp3.ConnectionPool(4, 5, TimeUnit.MINUTES)

    // The gate wait is bounded to one minute, followed by exactly one retry.
    // Socket connect/read timeouts still apply; the total budget covers that retry.
    private val http = OkHttpClient.Builder()
        .retryOnConnectionFailure(true)
        .connectionPool(sharedConnectionPool)
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(75, TimeUnit.SECONDS)
        .callTimeout(150, TimeUnit.SECONDS)
        .addInterceptor(BlitzSleepGateInterceptor { request, retryAfter ->
            wakeAndWaitForBlitz(request, retryAfter)
            Unit
        })
        .build()

    // A separate probe client deliberately has no sleep-gate interceptor, avoiding
    // recursive interception while checking whether the wake completed.
    private val healthHttp = OkHttpClient.Builder()
        .connectionPool(sharedConnectionPool)
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(5, TimeUnit.SECONDS)
        .callTimeout(8, TimeUnit.SECONDS)
        .build()
    // Eight isolated CPU engines run sequentially; this explicit research call needs a longer budget.
    private val researchHttp = http.newBuilder()
        .readTimeout(35, TimeUnit.MINUTES)
        .callTimeout(35, TimeUnit.MINUTES)
        .build()

    /** Returns the health-check round-trip time in milliseconds or throws on an unhealthy response. */
    fun serverHealth(baseUrl: String): JSONObject = getJson(baseUrl, "/health")

    fun checkServerHealth(baseUrl: String): Long {
        val startedAt = System.nanoTime()
        val req = Request.Builder().url(normalizedBase(baseUrl) + "/health").get().build()
        healthHttp.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            val status = runCatching { JSONObject(body).optString("status") }.getOrDefault("")
            if (BlitzSleepGate.isAsleep(response.header("x-blitz-gate")) || status.equals("asleep", ignoreCase = true)) {
                throw BlitzServerAsleepException(
                    retryAfterSeconds = BlitzSleepGate.retryAfterSeconds(response.header("retry-after"))
                )
            }
            if (!response.isSuccessful) throw IllegalStateException("تعذر الاتصال بالخادم الآن.")
            if (status != "ok") throw IllegalStateException("الخادم غير جاهز حاليًا.")
        }
        return TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startedAt)
    }

    /** Wake once through a real browser visit, honor Retry-After, then make one health retry. */
    fun ensureServerReady(baseUrl: String, onWaking: (() -> Unit)? = null): Long {
        try {
            return checkServerHealth(baseUrl)
        } catch (asleep: BlitzServerAsleepException) {
            synchronized(wakeLock) {
                // Another request may already have completed the shared wake sequence.
                try {
                    return checkServerHealth(baseUrl)
                } catch (_: BlitzServerAsleepException) {
                    onWaking?.invoke()
                    return wakeAndWaitForBlitz(
                        Request.Builder().url(normalizedBase(baseUrl) + "/health").get().build(),
                        asleep.retryAfterSeconds
                    )
                }
            }
        }
    }

    private fun wakeAndWaitForBlitz(request: Request, retryAfterSeconds: Long): Long {
        synchronized(wakeLock) {
            val baseUrl = request.url.newBuilder()
                .encodedPath("/")
                .query(null)
                .fragment(null)
                .build()
                .toString()
                .trimEnd('/')
            val waitSeconds = retryAfterSeconds.coerceAtMost(BlitzSleepGate.MAX_RETRY_AFTER_SECONDS)
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(waitSeconds)
            val pageWaitMillis = minOf(20_000L, TimeUnit.SECONDS.toMillis(waitSeconds))
            var wakeSession: AutoCloseable? = runCatching {
                blitzWakeSessionFactory?.invoke(baseUrl, pageWaitMillis)
            }.getOrNull()
            try {
                while (true) {
                    try {
                        return checkServerHealth(baseUrl)
                    } catch (_: Exception) {
                        // Keep probing only within this single bounded wake window.
                    }
                    val remainingNanos = deadline - System.nanoTime()
                    if (remainingNanos <= 0) {
                        wakeSession?.close()
                        wakeSession = null
                        runCatching { blitzWakeFallbackHandler?.invoke() }
                        throw java.io.IOException(BlitzSleepGate.USER_MESSAGE)
                    }
                    try {
                        val pauseMillis = minOf(5_000L, TimeUnit.NANOSECONDS.toMillis(remainingNanos).coerceAtLeast(1L))
                        Thread.sleep(pauseMillis)
                    } catch (interrupted: InterruptedException) {
                        Thread.currentThread().interrupt()
                        wakeSession?.close()
                        wakeSession = null
                        runCatching { blitzWakeFallbackHandler?.invoke() }
                        throw java.io.IOException(BlitzSleepGate.USER_MESSAGE, interrupted)
                    }
                }
            } finally {
                runCatching { wakeSession?.close() }
            }
        }
    }

    /** Opens the Blitz app address in a real browser navigation. On the free plan,
     * programmatic API/uptime requests do not wake a sleeping app; a browser visit does. */
    /** Polls readiness after the browser-triggered wake; never treats the wake request itself as success. */
    fun waitForServerHealth(baseUrl: String, timeoutMs: Long = 120_000L): Long {
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs)
        var lastError: Throwable? = null
        while (System.nanoTime() < deadline) {
            try { return checkServerHealth(baseUrl) } catch (t: Throwable) { lastError = t }
            Thread.sleep(3_000L)
        }
        throw IllegalStateException("لم يصبح خادم Blitz جاهزًا خلال دقيقتين. آخر خطأ: ${lastError?.message ?: "لا توجد استجابة"}")
    }
    private val jsonType = "application/json; charset=utf-8".toMediaType()

    internal fun normalizedBase(baseUrl: String): String {
        val base = baseUrl.trim().trimEnd('/')
        val uri = java.net.URI(base)
        val isHttps = uri.scheme.equals("https", ignoreCase = true)
        val isLoopbackHttp = uri.scheme.equals("http", ignoreCase = true) &&
            uri.host?.lowercase() in setOf("127.0.0.1", "localhost")
        require(isHttps || isLoopbackHttp) {
            "استخدم HTTPS للخادم الخارجي، أو http://127.0.0.1 عند تشغيل المحرك على الهاتف."
        }
        require(uri.userInfo == null && uri.query == null && uri.fragment == null) {
            "عنوان الخادم لا يجب أن يحتوي على بيانات دخول أو query أو fragment."
        }
        return base
    }

    internal fun request(baseUrl: String, path: String): Request.Builder {
        val builder = Request.Builder().url(normalizedBase(baseUrl) + path)
        val token = apiToken
        require(token.isNotBlank()) {
            "أدخل TSL_API_TOKEN المطابق لقيمة TSL_API_TOKEN على الخادم قبل استدعاء واجهات API المحمية."
        }
        builder.header("Authorization", "Bearer $token")
        return builder
    }

    internal fun adminRequest(baseUrl: String, path: String, adminToken: String): Request.Builder {
        require(adminToken.isNotBlank()) { "Admin token is required." }
        return request(baseUrl, path).header("X-Admin-Token", adminToken.trim())
    }

    /** Fail closed: no market analysis, status mutation, or trade command is sent unless /health is ready. */
    private fun requireServerReady(baseUrl: String) {
        ensureServerReady(baseUrl)
    }

    /**
     * Opens an authenticated read-only Exness tick stream through the Cloudflare Worker.
     * The Worker forwards the WebSocket upgrade to the Blitz backend; credentials stay server-side.
     */
    fun openExnessTicksStream(
        baseUrl: String,
        instrument: String,
        accountMode: String,
        listener: WebSocketListener
    ): WebSocket {
        require(accountMode in setOf("demo", "real")) { "account_mode must be demo or real" }
        require(instrument.matches(Regex("[A-Za-z0-9._-]{1,11}"))) { "Invalid Exness instrument" }
        val token = apiToken
        require(token.isNotBlank()) { "TSL_API_TOKEN is required for the Exness stream." }
        val wsBase = normalizedBase(baseUrl).replaceFirst(Regex("^https://"), "wss://")
            .replaceFirst(Regex("^http://"), "ws://")
        val request = Request.Builder()
            .url("$wsBase/exness/api/stream/ticks/${URLEncoder.encode(instrument, StandardCharsets.UTF_8.name())}?account_mode=$accountMode")
            .header("Authorization", "Bearer $token")
            .build()
        return http.newWebSocket(request, listener)
    }

    /** Opens the authenticated read-only Exness transaction/event stream for Demo or Real. */
    fun openExnessEventsStream(
        baseUrl: String,
        accountMode: String,
        listener: WebSocketListener
    ): WebSocket {
        require(accountMode in setOf("demo", "real")) { "account_mode must be demo or real" }
        val token = apiToken
        require(token.isNotBlank()) { "TSL_API_TOKEN is required for the Exness stream." }
        val wsBase = normalizedBase(baseUrl).replaceFirst(Regex("^https://"), "wss://")
            .replaceFirst(Regex("^http://"), "ws://")
        val request = Request.Builder()
            .url("$wsBase/exness/api/stream/events?account_mode=$accountMode")
            .header("Authorization", "Bearer $token")
            .build()
        return http.newWebSocket(request, listener)
    }


    fun getAppUpdateInfo(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لفحص تحديثات التطبيق." }
        requireServerReady(baseUrl)
        val req = adminRequest(baseUrl, "/app-update/latest", adminToken).get().build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            return JSONObject(body)
        }
    }

    fun downloadAppUpdate(baseUrl: String, adminToken: String): ByteArray {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لتنزيل تحديث التطبيق." }
        requireServerReady(baseUrl)
        val req = adminRequest(baseUrl, "/app-update/download", adminToken).get().build()
        http.newCall(req).execute().use { response ->
            if (!response.isSuccessful) {
                val body = response.body?.string().orEmpty()
                throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            }
            return response.body?.bytes() ?: throw IllegalStateException("ملف APK فارغ.")
        }
    }

    internal fun exnessErrorMessage(statusCode: Int, body: String): String {
        // Parse the error envelope without Android's org.json implementation so this
        // formatter behaves identically in local JVM tests and on-device.
        val detail = Regex("""["'](?:detail|message)["']\s*:\s*["']([^"']*)["']""", RegexOption.IGNORE_CASE)
            .find(body)?.groupValues?.getOrNull(1).orEmpty().lowercase()
        if (detail.contains("gateway_missing") || detail.contains("gateway") && detail.contains("missing") ||
            body.contains("بوابة Exness غير محفوظ")) {
            return "عنوان بوابة Exness غير محفوظ لهذا الحساب على الخادم. أضِفه في إعدادات الخادم."
        }
        if (statusCode >= 500) return "تعذر الاتصال بخدمة Exness الآن. حاول مرة أخرى لاحقًا."
        return when {
            detail.contains("auth_invalid_signature") || detail.contains("invalid signature") ->
                "رفضت Exness التوقيع الرقمي للطلب. راجع المفتاح الخاص المرتبط بمفتاح API."
            detail.contains("approval") && (detail.contains("missing") || detail.contains("not found") || detail.contains("pending")) ||
                detail.contains("no pending candidate") || detail.contains("no pending approval") ||
                detail.contains("explicit trade approval") ->
                "لا توجد موافقة معلّقة صالحة لهذا الطلب. حدّث قائمة الموافقات."
            detail.contains("duplicate") ->
                "هذا الطلب مكرر بالفعل؛ لم يتم إرسال عملية جديدة."
            detail.contains("candidate changed") || detail.contains("opportunity expired") ->
                "انتهت صلاحية فرصة التداول أو تغيرت. حدّث الفرص قبل اتخاذ القرار."
            detail.contains("requested account does not match") || detail.contains("candidate account does not match") ->
                "الحساب المحدد لا يطابق الحساب المرتبط بهذه الفرصة. اختر الحساب الصحيح وحدّث القائمة."
            detail.contains("trading is stopped") || detail.contains("trading blocked") || detail.contains("research-only") ->
                "التداول متوقف أو محظور لهذا الحساب؛ لم يتم إرسال أي أمر."
            detail.contains("insufficient") || detail.contains("not enough") ->
                "الرصيد أو الهامش المتاح غير كافٍ لتنفيذ الطلب."
            detail.contains("risk") || detail.contains("limit") || detail.contains("blocked") ->
                "تم رفض الطلب بسبب أحد حدود أو ضوابط المخاطر. راجع تفاصيل التنبيه."
            detail.contains("account") && (detail.contains("mismatch") || detail.contains("invalid") || detail.contains("not configured")) ->
                "بيانات حساب Exness لا تطابق الحساب المحدد. راجع الحساب المختار وإعداداته."
            statusCode == 401 || statusCode == 403 ->
                "رفض الخادم الطلب بسبب صلاحيات أو بيانات اعتماد غير صالحة."
            statusCode == 404 ->
                "العملية أو الموافقة المطلوبة غير موجودة، أو انتهت صلاحيتها."
            statusCode == 409 ->
                "تعذر تنفيذ الطلب بسبب تعارض أو تغيّر حالته. حدّث البيانات ثم أعد المحاولة."
            statusCode == 422 ->
                "بيانات الطلب غير صالحة أو لا تستوفي شروط التنفيذ."
            statusCode == 400 ->
                "بيانات الطلب غير مكتملة أو غير صحيحة."
            else -> "رفض الخادم طلب Exness. راجع تفاصيل الطلب ثم حاول مرة أخرى."
        }
    }

    private fun exnessJsonResponse(response: okhttp3.Response, path: String): JSONObject {
        val body = response.body?.string().orEmpty()
        if (!response.isSuccessful) {
            if (path.startsWith("/exness/")) {
                throw IllegalStateException(exnessErrorMessage(response.code, body))
            }
            throw IllegalStateException("HTTP ${response.code}: ${body.take(500)}")
        }
        return JSONObject(body)
    }

    private fun executeJsonRequest(request: Request, path: String): JSONObject {
        return try {
            http.newCall(request).execute().use { response -> exnessJsonResponse(response, path) }
        } catch (error: java.io.IOException) {
            if (path.startsWith("/exness/")) {
                throw IllegalStateException("تعذر الاتصال بخدمة Exness الآن. تحقق من اتصال الإنترنت وحاول مرة أخرى.")
            }
            throw error
        }
    }

    fun getJson(baseUrl: String, path: String): JSONObject {
        requireServerReady(baseUrl)
        val req = request(baseUrl, path).get().build()
        return executeJsonRequest(req, path)
    }

    fun getBytes(baseUrl: String, path: String): ByteArray {
        requireServerReady(baseUrl)
        val req = request(baseUrl, path).get().build()
        http.newCall(req).execute().use { response ->
            if (!response.isSuccessful) {
                val detail = response.body?.string().orEmpty().take(300)
                throw IllegalStateException("HTTP ${response.code}: $detail")
            }
            return response.body?.bytes() ?: throw IllegalStateException("الخادم أعاد ملفًا فارغًا")
        }
    }

    fun postJson(baseUrl: String, path: String, payload: JSONObject): JSONObject {
        requireServerReady(baseUrl)
        val req = request(baseUrl, path)
            .post(payload.toString().toRequestBody(jsonType)).build()
        return executeJsonRequest(req, path)
    }

    fun analyze(baseUrl: String, symbol: String, timeframe: String, mode: String, candlesJson: String): JSONObject {
        val candles = JSONArray(candlesJson)
        require(candles.length() >= 60) { "أدخل 60 شمعة OHLC على الأقل." }
        val payload = JSONObject()
            .put("symbol", symbol.trim())
            .put("timeframe", timeframe)
            .put("mode", mode)
            .put("candles", candles)
        return postJson(baseUrl, "/analyze", payload)
    }


    fun evaluateSignalSafety(baseUrl: String, symbol: String, timeframe: String, direction: String,
                             marketClass: String, candlesJson: String, lastCandleClosed: Boolean,
                             otcValidationConfirmed: Boolean = false, eventsJson: String = "[]",
                             previousFingerprint: String? = null, signalCreatedAt: Long? = null): JSONObject {
        val candles = JSONArray(candlesJson)
        require(candles.length() >= 60) { "فحص السلامة يحتاج 60 شمعة OHLC على الأقل." }
        val payload = JSONObject().put("symbol", symbol.trim()).put("timeframe", timeframe)
            .put("direction", direction).put("market_class", marketClass).put("candles", candles)
            .put("now_ts", System.currentTimeMillis() / 1000L)
            .put("last_candle_closed", lastCandleClosed)
            .put("otc_validation_confirmed", otcValidationConfirmed)
            .put("events", JSONArray(eventsJson))
        if (!previousFingerprint.isNullOrBlank()) payload.put("previous_fingerprint", previousFingerprint)
        if (signalCreatedAt != null) payload.put("signal_created_at", signalCreatedAt)
        return postJson(baseUrl, "/safety/evaluate-signal", payload)
    }

    /** Applies the backend safety gate to every user-requested analysis before exposing a candidate. */
    fun analyzeWithSafetyGate(baseUrl: String, symbol: String, timeframe: String, mode: String,
                              candlesJson: String, marketClass: String, prefs: SharedPreferences,
                              otcValidationConfirmed: Boolean = false): JSONObject {
        val raw = analyze(baseUrl, symbol, timeframe, mode, candlesJson)
        val now = System.currentTimeMillis() / 1000L
        val interval = mapOf("1m" to 60L, "5m" to 300L, "15m" to 900L, "1h" to 3600L)[timeframe]
            ?: throw IllegalArgumentException("الفريم غير مدعوم في فحص السلامة")
        val rows = JSONArray(candlesJson)
        val lastTimestamp = if (rows.length() > 0) rows.getJSONObject(rows.length() - 1).optLong("timestamp", 0L) else 0L
        // Treat timestamps as candle-open times; never assume a candle is closed before its interval ends.
        val closed = lastTimestamp > 0L && now >= lastTimestamp + interval
        val direction = raw.optString("direction", "WAIT").uppercase()
        val previous = prefs.getString("last_safety_signal_fingerprint", null)
        val safety = evaluateSignalSafety(
            baseUrl = baseUrl,
            symbol = symbol,
            timeframe = timeframe,
            direction = direction,
            marketClass = marketClass,
            candlesJson = candlesJson,
            lastCandleClosed = closed,
            otcValidationConfirmed = otcValidationConfirmed,
            previousFingerprint = previous,
            signalCreatedAt = now
        )
        raw.put("safety_gate", safety)
        raw.put("base_direction", direction)
        raw.put("direction", safety.optString("direction", "WAIT"))
        raw.put("execution", "analysis_only")
        if (safety.optString("decision") == "RESEARCH_CANDIDATE") {
            prefs.edit().putString("last_safety_signal_fingerprint", safety.optString("signal_fingerprint")).apply()
        }
        return raw
    }

    fun runMlResearch(baseUrl: String, symbol: String, timeframe: String, mode: String, candlesJson: String): JSONObject {
        val candles = JSONArray(candlesJson)
        require(candles.length() >= 320) { "اختبار ML يحتاج 320 شمعة على الأقل." }
        val payload = JSONObject().put("symbol", symbol.trim()).put("timeframe", timeframe)
            .put("mode", mode).put("candles", candles)
        return postJson(baseUrl, "/research/ml-ensemble", payload)
    }

    fun runChronos2Forecast(baseUrl: String, symbol: String, timeframe: String, mode: String,
                            candlesJson: String, predictionLength: Int = 3, recordObservation: Boolean = false): JSONObject {
        val candles = JSONArray(candlesJson)
        require(candles.length() >= 64) { "يحتاج Chronos-2 إلى 64 شمعة OHLC على الأقل." }
        val payload = JSONObject().put("symbol", symbol.trim()).put("timeframe", timeframe)
            .put("mode", mode).put("candles", candles).put("prediction_length", predictionLength)
            .put("record_observation", recordObservation)
        return postJson(baseUrl, "/research/chronos2-forecast", payload)
    }

    fun runTtmForecast(baseUrl: String, symbol: String, timeframe: String, mode: String,
                       candlesJson: String, predictionLength: Int = 3, recordObservation: Boolean = false): JSONObject {
        val candles = JSONArray(candlesJson)
        require(candles.length() >= 512) { "يحتاج TinyTimeMixer إلى 512 شمعة OHLC على الأقل." }
        val payload = JSONObject().put("symbol", symbol.trim()).put("timeframe", timeframe)
            .put("mode", mode).put("candles", candles).put("prediction_length", predictionLength)
            .put("record_observation", recordObservation)
        return postJson(baseUrl, "/research/ttm-forecast", payload)
    }

    fun runUnifiedModelComparison(baseUrl: String, symbol: String, timeframe: String, mode: String,
                                  candlesJson: String, trials: Int = 5): JSONObject {
        val candles = JSONArray(candlesJson)
        require(candles.length() >= 520) { "المقارنة الموحدة تحتاج 520 شمعة OHLC على الأقل." }
        val payload = JSONObject().put("symbol", symbol.trim()).put("timeframe", timeframe)
            .put("mode", mode).put("candles", candles).put("trials", trials)
            .put("prediction_length", 3)
        return postJson(baseUrl, "/research/model-comparison", payload)
    }

    fun runForecastEvaluation(baseUrl: String, symbol: String, timeframe: String, mode: String,
                              candlesJson: String, horizon: Int = 1, maxOrigins: Int = 8,
                              includeFoundationModels: Boolean = false): JSONObject {
        val candles = JSONArray(candlesJson)
        val minimum = if (includeFoundationModels) 512 + horizon + 3 else 40 + horizon + 3
        require(candles.length() >= minimum) { "تقييم التوقعات يحتاج $minimum شمعة على الأقل." }
        val payload = JSONObject().put("symbol", symbol.trim()).put("timeframe", timeframe)
            .put("mode", mode).put("candles", candles).put("horizon", horizon)
            .put("max_origins", maxOrigins).put("include_foundation_models", includeFoundationModels)
        return postJson(baseUrl, "/research/forecast-evaluation", payload)
    }

    fun configureExnessAccountProfile(baseUrl: String, adminToken: String, accountMode: String,
                                      apiKey: String, privateKey: String, accountId: String): JSONObject {
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness Demo أو Real." }
        require(adminToken.isNotBlank() && apiKey.isNotBlank() && privateKey.isNotBlank() &&
            accountId.isNotBlank()) { "أكمل بيانات الحساب ورمز إدارة الخادم." }
        val payload = JSONObject().put("api_key", apiKey.trim())
            .put("private_key", privateKey.trim()).put("account_id", accountId.trim())
        val req = request(baseUrl, "/exness/accounts/$accountMode/configure")
            .header("X-Admin-Token", adminToken.trim())
            .post(payload.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) {
                if (response.code == 409) {
                    throw IllegalStateException("عنوان بوابة Exness غير محفوظ لهذا الحساب. أضِفه من إعدادات الخادم أولاً.")
                }
                throw IllegalStateException("تعذر حفظ إعدادات حساب Exness. تحقق من البيانات وحاول مرة أخرى.")
            }
            return JSONObject(body)
        }
    }

    fun exnessInstrumentUniverse(
        baseUrl: String,
        accountMode: String,
        cursor: Int = 0,
        batchSize: Int = 10,
        refresh: Boolean = true,
        probeHistoricalData: Boolean = true
    ): JSONObject {
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness Demo أو Real." }
        require(cursor >= 0 && batchSize in 1..50) { "بيانات تقسيم فحص الأدوات غير صالحة." }
        val query = "?refresh=$refresh&probe_historical_data=$probeHistoricalData&cursor=$cursor&batch_size=$batchSize"
        return getJson(baseUrl, "/exness/accounts/$accountMode/universe$query")
    }

    fun exnessAccountConnectivity(baseUrl: String, accountMode: String): JSONObject {
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness Demo أو Real." }
        return getJson(baseUrl, "/exness/accounts/$accountMode/connectivity")
    }

    fun exnessAccountProfilesStatus(baseUrl: String): JSONObject = getJson(baseUrl, "/exness/accounts/status")

    fun autoLiveStatus(baseUrl: String, accountMode: String): JSONObject {
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness Demo أو Real." }
        return getJson(baseUrl, "/exness/live/auto/status?account_mode=$accountMode")
    }

    /** Switch accounts through the server; both sessions are disarmed while saved progress is retained. */
    fun autoLiveSelectAccount(baseUrl: String, accountMode: String): JSONObject {
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness Demo أو Real." }
        return postJson(baseUrl, "/exness/live/auto/select", JSONObject().put("account_mode", accountMode))
    }

    fun autoLivePending(baseUrl: String): JSONObject = getJson(baseUrl, "/exness/live/auto/pending")

    fun exnessLiveJournal(baseUrl: String, accountMode: String, limit: Int = 100): JSONObject {
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness قبل قراءة سجل العمليات." }
        return getJson(baseUrl, "/exness/live/journal?account_mode=$accountMode&limit=${limit.coerceIn(1, 100)}")
    }

    fun exnessLiveOperationStatus(baseUrl: String, operationId: String, accountMode: String): JSONObject {
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness الصحيح لمصالحة العملية." }
        require(operationId.matches(Regex("[0-9]{1,20}"))) { "معرف عملية Exness غير صالح." }
        return getJson(baseUrl, "/exness/live/operations/$operationId?account_mode=$accountMode")
    }

    fun autoLiveApprove(baseUrl: String, confirmToken: String, candidateId: String, accountMode: String): JSONObject {
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness الصحيح قبل الموافقة." }
        val payload = JSONObject().put("candidate_id", candidateId).put("account_mode", accountMode)
        val req = request(baseUrl, "/exness/live/auto/approve")
            .header("X-Live-Trade-Confirm", confirmToken.trim())
            .post(payload.toString().toRequestBody(jsonType)).build()
        return executeJsonRequest(req, "/exness/live/auto/approve")
    }

    fun autoLiveReject(baseUrl: String, candidateId: String, accountMode: String): JSONObject {
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness الصحيح قبل الرفض." }
        return postJson(baseUrl, "/exness/live/auto/reject", JSONObject().put("candidate_id", candidateId).put("account_mode", accountMode))
    }

    /** Demo learning/research is read-only and must not pass through the live-order readiness gates. */
    fun autoLiveResearchStart(baseUrl: String, adminToken: String, accountMode: String, instrument: String,
                              timeframe: String, scanAllAssets: Boolean = true): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لتأكيد دورة البحث." }
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness Demo أو Real." }
        val payload = JSONObject().put("account_mode", accountMode).put("instrument", instrument.trim())
            .put("timeframe", timeframe).put("scan_all_assets", scanAllAssets)
        val req = request(baseUrl, "/exness/live/auto/research/start")
            .header("X-Admin-Token", adminToken.trim())
            .post(payload.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun autoLiveStart(baseUrl: String, confirmToken: String, accountMode: String, instrument: String,
                      timeframe: String, minScore: Int, positionValue: String = "100.00", aiProvider: String = "",
                      scanAllAssets: Boolean = false, requireTradeApproval: Boolean = true): JSONObject {
        require(confirmToken.isNotBlank()) { "أدخل TSL_LIVE_CONFIRMATION_TOKEN لتأكيد التشغيل." }
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness Demo أو Real." }
        val payload = JSONObject().put("account_mode", accountMode).put("instrument", instrument.trim())
            .put("timeframe", timeframe).put("min_score", minScore).put("position_value", positionValue).put("ai_provider", aiProvider)
            .put("scan_all_assets", scanAllAssets).put("require_trade_approval", requireTradeApproval)
        val req = request(baseUrl, "/exness/live/auto/start")
            .header("X-Live-Trade-Confirm", confirmToken.trim())
            .post(payload.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun autoLiveSetApprovalMode(baseUrl: String, confirmToken: String, requireTradeApproval: Boolean): JSONObject {
        val payload = JSONObject().put("require_trade_approval", requireTradeApproval)
        val req = request(baseUrl, "/exness/live/auto/approval-mode")
            .header("X-Live-Trade-Confirm", confirmToken.trim())
            .post(payload.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    /** Kill switch: stops new orders immediately. Open positions keep their exchange-side SL/TP. */
    fun autoLiveStop(baseUrl: String): JSONObject = postJson(baseUrl, "/exness/live/auto/stop", JSONObject())

    fun testExnessAccountProfile(baseUrl: String, accountMode: String): JSONObject {
        require(accountMode in setOf("demo", "real"))
        return postJson(baseUrl, "/exness/accounts/$accountMode/test-connection", JSONObject())
    }

    fun exnessAccountPreflight(baseUrl: String, accountMode: String, instrument: String): JSONObject {
        require(accountMode in setOf("demo", "real"))
        require(instrument.matches(Regex("[A-Za-z0-9._-]{1,11}"))) { "رمز أداة Exness غير صالح." }
        val encoded = URLEncoder.encode(instrument, StandardCharsets.UTF_8.toString())
        return getJson(baseUrl, "/exness/accounts/$accountMode/preflight?instrument=$encoded")
    }


    fun exnessDeals(
        baseUrl: String,
        accountMode: String,
        fromTime: String,
        limit: Int = 100,
        cursor: String? = null
    ): JSONObject {
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness Demo أو Real." }
        require(limit in 1..200) { "حد سجل الصفقات يجب أن يكون بين 1 و200." }
        val params = mutableListOf("limit=$limit")
        if (!cursor.isNullOrBlank()) {
            params.add("cursor=" + URLEncoder.encode(cursor, StandardCharsets.UTF_8.toString()))
        } else {
            require(fromTime.isNotBlank()) { "تاريخ بداية سجل الصفقات مطلوب." }
            params.add("from_time=" + URLEncoder.encode(fromTime, StandardCharsets.UTF_8.toString()))
        }
        return getJson(
            baseUrl,
            "/exness/accounts/$accountMode/deals?" + params.joinToString("&")
        )
    }

    fun exnessAccountSnapshot(baseUrl: String, accountMode: String): JSONObject {
        require(accountMode in setOf("demo", "real"))
        return getJson(baseUrl, "/exness/accounts/$accountMode/snapshot")
    }

    fun exnessApiStatus(baseUrl: String): JSONObject = getJson(baseUrl, "/exness/api/status")

    fun exnessLiveStatus(baseUrl: String): JSONObject = getJson(baseUrl, "/exness/live/status")

    fun testExnessApiConnection(baseUrl: String): JSONObject =
        postJson(baseUrl, "/exness/api/test-connection", JSONObject())

    fun exnessLivePreflight(baseUrl: String, instrument: String, accountMode: String? = null): JSONObject {
        require(instrument.matches(Regex("[A-Za-z0-9._-]{1,11}"))) { "رمز أداة Exness غير صالح." }
        val encoded = URLEncoder.encode(instrument, StandardCharsets.UTF_8.toString())
        val profile = accountMode?.let { "&account_mode=$it" }.orEmpty()
        return getJson(baseUrl, "/exness/live/preflight?instrument=$encoded$profile")
    }

    private fun recentExnessStart(appTimeframe: String, candleCount: Int = 300): String {
        require(candleCount in 60..1000) { "عدد الشموع المطلوب خارج حدود Exness." }
        val seconds = mapOf(
            "1m" to 60L, "5m" to 300L, "15m" to 900L,
            "30m" to 1800L, "1h" to 3600L, "4h" to 14400L
        )[appTimeframe] ?: throw IllegalArgumentException("الفريم غير مدعوم من Exness API")
        return Instant.now().minusSeconds(seconds * (candleCount + 2L)).toString()
    }

    fun analyzeExnessCandles(baseUrl: String, instrument: String, appTimeframe: String, mode: String, accountMode: String? = null): JSONObject {
        require(instrument.isNotBlank()) { "أدخل رمز الأصل كما يظهر في Exness." }
        val start = recentExnessStart(appTimeframe)
        val params = listOf(
            "instrument" to instrument.trim(), "timeframe" to appTimeframe,
            "start" to start, "count" to "300", "price_type" to "bid", "mode" to mode
        ).plus(if (accountMode != null) listOf("account_mode" to accountMode) else emptyList()).joinToString("&") { (key, value) ->
            URLEncoder.encode(key, StandardCharsets.UTF_8.toString()) + "=" +
                URLEncoder.encode(value, StandardCharsets.UTF_8.toString())
        }
        return getJson(baseUrl, "/exness/api/analyze?$params")
    }

    fun fetchExnessCandles(
        baseUrl: String,
        instrument: String,
        appTimeframe: String,
        accountMode: String? = null,
        count: Int = 520
    ): JSONArray {
        require(instrument.matches(Regex("[A-Za-z0-9._-]{1,11}"))) { "رمز أداة Exness غير صالح." }
        require(count in 512..1000) { "يتطلب التحليل 512 شمعة على الأقل." }
        val (tf, intervalSeconds) = when (appTimeframe) {
            "1m" -> "M1" to 60L
            "5m" -> "M5" to 300L
            "15m" -> "M15" to 900L
            "30m" -> "M30" to 1800L
            "1h" -> "H1" to 3600L
            "4h" -> "H4" to 14400L
            else -> throw IllegalArgumentException("الفريم غير مدعوم من Exness API")
        }
        val start = recentExnessStart(appTimeframe, count)
        val encodedStart = URLEncoder.encode(start, StandardCharsets.UTF_8.toString())
        val encodedInstrument = URLEncoder.encode(instrument.trim(), StandardCharsets.UTF_8.toString())
        val profile = accountMode?.let { "&account_mode=$it" }.orEmpty()
        val path = "/exness/api/candles?instrument=$encodedInstrument&timeframe=$tf&start=$encodedStart&count=$count&price_type=bid$profile"
        val response = getJson(baseUrl, path)
        val source = response.optJSONArray("candles") ?: JSONArray()
        val nowEpoch = Instant.now().epochSecond
        val completed = mutableListOf<JSONObject>()
        for (i in 0 until source.length()) {
            val candle = source.optJSONObject(i) ?: continue
            val rawTime = candle.opt("timestamp") ?: candle.opt("time") ?: candle.opt("datetime")
            val epoch = when (rawTime) {
                is Number -> {
                    val value = rawTime.toLong()
                    if (value > 10_000_000_000L) value / 1000L else value
                }
                is String -> runCatching { Instant.parse(rawTime).epochSecond }
                    .getOrElse { rawTime.toLongOrNull() ?: 0L }
                else -> 0L
            }
            if (epoch <= 0L || epoch + intervalSeconds > nowEpoch) continue
            val time = (rawTime as? String)?.takeIf { it.isNotBlank() } ?: Instant.ofEpochSecond(epoch).toString()
            completed.add(JSONObject().put("datetime", time).put("timestamp", epoch)
                .put("open", candle.optDouble("open")).put("high", candle.optDouble("high"))
                .put("low", candle.optDouble("low")).put("close", candle.optDouble("close")))
        }
        val ordered = completed.sortedBy { it.optLong("timestamp") }
        require(ordered.size >= 512) {
            "Exness أعادت ${ordered.size} شمعة مكتملة فقط؛ يلزم 512 شمعة مكتملة. لن يتم تشغيل المحركات ببيانات ناقصة."
        }
        return JSONArray().apply { ordered.takeLast(512).forEach { put(it) } }
    }


    fun aiProviderStatus(baseUrl: String): JSONObject = getJson(baseUrl, "/ai/providers")

    fun localAIStatus(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لفحص جاهزية العقل المحلي والبحث على الإنترنت." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/local/status")
            .header("X-Admin-Token", adminToken.trim())
            .get()
            .build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            return JSONObject(body)
        }
    }

    fun forecastPerformance(baseUrl: String, accountMode: String): JSONObject {
        require(accountMode in setOf("demo", "real")) { "حدد حساب Demo أو Real لعرض دقة التوقعات." }
        return getJson(baseUrl, "/research/forecast-performance?account_mode=$accountMode&limit=500&minimum_samples=30")
    }

    fun modelRuntimeStatus(baseUrl: String): JSONObject =
        getJson(baseUrl, "/research/model-runtime/status")

    fun aiSupervisorStrategyFamilyPerformance(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لعرض أداء عائلات الاستراتيجيات." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/strategy-family-performance")
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            return JSONObject(body)
        }
    }

    fun aiSupervisorStrategies(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لعرض أداء الاستراتيجيات." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/strategies")
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            return JSONObject(body)
        }
    }

    fun aiSupervisorEvents(baseUrl: String, adminToken: String, accountMode: String, limit: Int): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لعرض سجل مراجعات AI." }
        require(accountMode in setOf("all", "system", "demo", "real"))
        require(limit in 1..200)
        requireServerReady(baseUrl)
        val filter = if (accountMode == "all") "" else "&account_mode=$accountMode"
        val req = request(baseUrl, "/ai/supervisor/events?limit=$limit$filter")
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            return JSONObject(body)
        }
    }

    fun configureAIProvider(baseUrl: String, provider: String, apiKey: String, adminToken: String, model: String): JSONObject {
        require(apiKey.isNotBlank() && adminToken.isNotBlank() && model.isNotBlank()) { "أدخل مفتاح المزود ورمز إدارة الخادم واسم النموذج." }
        val payload = JSONObject().put("provider", provider).put("api_key", apiKey.trim()).put("model", model.trim())
        val req = request(baseUrl, "/ai/configure")
            .header("X-Admin-Token", adminToken.trim())
            .post(payload.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            return JSONObject(body)
        }
    }

    fun testAIProvider(baseUrl: String, provider: String): JSONObject = postJson(
        baseUrl, "/ai/test", JSONObject().put("provider", provider)
    )

    fun aiSupervisorStatus(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لعرض مراقبة الذكاء الاصطناعي." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/status")
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            return JSONObject(body)
        }
    }

    fun recordAISupervisorEvent(
        baseUrl: String, adminToken: String, eventId: String,
        accountMode: String, eventType: String, payload: JSONObject
    ): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لتسجيل حدث المراقبة." }
        require(accountMode in setOf("system", "demo", "real"))
        require(eventType in setOf("analysis", "ai_review", "server_health", "engine_health", "execution_status", "risk_gate", "reconciliation", "exception"))
        val body = JSONObject().put("event_id", eventId).put("account_mode", accountMode)
            .put("event_type", eventType).put("payload", payload)
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/events")
            .header("X-Admin-Token", adminToken.trim())
            .post(body.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(300)}")
            return JSONObject(text)
        }
    }

    fun getStrategyConfig(baseUrl: String, adminToken: String, accountMode: String = "demo"): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لعرض إعدادات الاستراتيجيات." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/research/strategy-config?account_mode=$accountMode")
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            return JSONObject(body)
        }
    }

    fun saveStrategyConfig(baseUrl: String, adminToken: String, config: JSONObject,
                           expectedRevision: Int, reason: String = "android_strategy_center",
                           accountMode: String = "demo"): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لحفظ إعدادات الاستراتيجيات." }
        requireServerReady(baseUrl)
        val body = JSONObject(config.toString())
            .put("expected_revision", expectedRevision).put("reason", reason)
        val req = request(baseUrl, "/research/strategy-config?account_mode=$accountMode")
            .header("X-Admin-Token", adminToken.trim())
            .put(body.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(300)}")
            return JSONObject(text)
        }
    }

    fun getStrategyConfigHistory(baseUrl: String, adminToken: String, accountMode: String = "demo"): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لعرض سجل الإعدادات." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/research/strategy-config/history?account_mode=$accountMode")
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(300)}")
            return JSONObject(text)
        }
    }

    fun rollbackStrategyConfig(baseUrl: String, adminToken: String,
                               revision: Int, expectedRevision: Int, accountMode: String = "demo"): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم للتراجع عن الإعدادات." }
        requireServerReady(baseUrl)
        val body = JSONObject().put("revision", revision).put("expected_revision", expectedRevision)
        val req = request(baseUrl, "/research/strategy-config/rollback?account_mode=$accountMode")
            .header("X-Admin-Token", adminToken.trim())
            .post(body.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(300)}")
            return JSONObject(text)
        }
    }

    fun getEngineConfig(baseUrl: String, adminToken: String, accountMode: String = "demo"): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لعرض إعدادات المحركات." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/research/engine-config?account_mode=$accountMode").header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(300)}")
            return JSONObject(text)
        }
    }

    fun saveEngineConfig(baseUrl: String, adminToken: String, config: JSONObject,
                         expectedRevision: Int, accountMode: String = "demo"): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لحفظ إعدادات المحركات." }
        requireServerReady(baseUrl)
        val body = JSONObject(config.toString()).put("expected_revision", expectedRevision)
        val req = request(baseUrl, "/research/engine-config?account_mode=$accountMode").header("X-Admin-Token", adminToken.trim())
            .put(body.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(300)}")
            return JSONObject(text)
        }
    }

    fun getEngineConfigHistory(baseUrl: String, adminToken: String, accountMode: String = "demo"): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لعرض سجل إعدادات المحركات." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/research/engine-config/history?account_mode=$accountMode").header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(300)}")
            return JSONObject(text)
        }
    }

    fun rollbackEngineConfig(baseUrl: String, adminToken: String, revision: Int,
                             expectedRevision: Int, accountMode: String = "demo"): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم للتراجع عن إعدادات المحركات." }
        requireServerReady(baseUrl)
        val body = JSONObject().put("revision", revision).put("expected_revision", expectedRevision)
        val req = request(baseUrl, "/research/engine-config/rollback?account_mode=$accountMode")
            .header("X-Admin-Token", adminToken.trim()).post(body.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(300)}")
            return JSONObject(text)
        }
    }

    fun centralAiControllerStatus(baseUrl: String, adminToken: String, accountMode: String = "demo"): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لعرض حالة المنسّق المركزي." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/central-controller?account_mode=$accountMode")
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(400)}")
            return JSONObject(text)
        }
    }

    fun getDemoOptimizationProposals(baseUrl: String, adminToken: String, accountMode: String = "demo"): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لعرض اقتراحات تحسين الحساب المحدد." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/optimization/proposals?account_mode=$accountMode")
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(300)}")
            return JSONObject(text)
        }
    }

    fun runAISupervisorReview(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لمراجعة الذكاء الاصطناعي." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/review")
            .header("X-Admin-Token", adminToken.trim())
            .post(JSONObject().toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(500)}")
            return JSONObject(text)
        }
    }

    fun createLearningProposal(baseUrl: String, adminToken: String, accountMode: String = "demo"): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لإنشاء مقترح التعلم." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/optimization/proposals?account_mode=$accountMode")
            .header("X-Admin-Token", adminToken.trim())
            .post(JSONObject().toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun pendingLearningProposals(baseUrl: String, adminToken: String, accountMode: String? = null): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لعرض المقترحات." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/optimization/proposals/pending?limit=10" + (accountMode?.let { "&account_mode=$it" } ?: ""))
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun decideLearningProposal(baseUrl: String, adminToken: String, proposalId: String,
                               confirm: Boolean): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لاتخاذ القرار." }
        require(proposalId.length == 32)
        requireServerReady(baseUrl)
        val body = JSONObject().put("proposal_id", proposalId).put("confirm", confirm)
            .put("note", if (confirm) "approved_in_android_app" else "rejected_in_android_app")
        val req = request(baseUrl, "/ai/supervisor/optimization/decision")
            .header("X-Admin-Token", adminToken.trim())
            .post(body.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(400)}")
            return JSONObject(text)
        }
    }

    fun latestResearchEvidence(baseUrl: String, adminToken: String, accountMode: String): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لعرض تقرير البحث." }
        require(accountMode in setOf("demo", "real")) { "حدد حساب Demo أو Real لعرض تقرير البحث." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/research-evidence?account_mode=$accountMode")
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun demoHistoryStatus(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لعرض سجل Demo." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/demo-history/status")
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun syncDemoHistory(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لمزامنة سجل Demo." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/demo-history/sync")
            .header("X-Admin-Token", adminToken.trim())
            .post(JSONObject().toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun realHistoryStatus(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لعرض سجل Real." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/real-history/status")
            .header("X-Admin-Token", adminToken.trim()).get().build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun syncRealHistory(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لمزامنة سجل Real." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/real-history/sync")
            .header("X-Admin-Token", adminToken.trim())
            .post(JSONObject().toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun runLocalProjectReview(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لمراجعة المشروع بالعقل المحلي." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/project-review")
            .header("X-Admin-Token", adminToken.trim())
            .post(JSONObject().toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun runLocalRealReview(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لمراجعة حساب Real." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/local-real-review")
            .header("X-Admin-Token", adminToken.trim())
            .post(JSONObject().toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun runLocalErrorDiagnosis(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لتشخيص الأخطاء." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/diagnose-errors")
            .header("X-Admin-Token", adminToken.trim())
            .post(JSONObject().toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun runLocalDemoStrategyReview(baseUrl: String, adminToken: String): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل رمز إدارة الخادم لتشغيل مراجعة العقل المحلي لنتائج Demo." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/local-demo-review")
            .header("X-Admin-Token", adminToken.trim())
            .post(JSONObject().toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun calculateIndicatorSeries(
        baseUrl: String,
        symbol: String,
        timeframe: String,
        candles: JSONArray
    ): JSONObject {
        require(timeframe in setOf("1m", "5m", "15m", "30m", "1h", "4h")) {
            "الفريم غير مدعوم."
        }
        require(symbol.matches(Regex("[A-Za-z0-9._-]{1,11}"))) { "رمز الأداة غير صالح." }
        require(candles.length() >= 50) { "حساب المؤشرات يحتاج 50 شمعة مكتملة على الأقل." }
        val body = JSONObject().put("symbol", symbol).put("timeframe", timeframe)
            .put("mode", "forex").put("candles", candles)
        return postJson(baseUrl, "/indicators/series", body)
    }

    fun runEightEngineStrategyConsensus(
        baseUrl: String,
        adminToken: String,
        symbol: String,
        timeframe: String,
        candles: JSONArray,
        accountMode: String = "demo"
    ): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لتشغيل المحركات والاستراتيجيات." }
        require(candles.length() == 512) { "يجب إرسال 512 شمعة مكتملة بالضبط إلى طبقة الدمج." }
        require(timeframe in setOf("1m", "5m", "15m", "30m", "1h", "4h")) { "الفريم غير مدعوم." }
        require(symbol.matches(Regex("[A-Za-z0-9._-]{1,11}"))) { "رمز الأداة غير صالح." }
        requireServerReady(baseUrl)
        val body = JSONObject().put("symbol", symbol).put("timeframe", timeframe)
            .put("mode", "forex").put("account_mode", accountMode).put("candles", candles)
        val req = request(baseUrl, "/research/eight-engine-strategy-consensus")
            .header("X-Admin-Token", adminToken.trim())
            .post(body.toString().toRequestBody(jsonType)).build()
        researchHttp.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(500)}")
            return JSONObject(text)
        }
    }

    fun runWalkForwardEvaluation(
        baseUrl: String,
        adminToken: String,
        symbol: String,
        timeframe: String,
        market: String,
        candles: JSONArray,
        splitRatio: Double,
        roundTripCostBps: Double,
        accountMode: String = "demo"
    ): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لتقييم Walk-forward." }
        require(symbol.matches(Regex("[A-Za-z0-9._-]{1,32}"))) { "رمز الأداة غير صالح." }
        require(timeframe in setOf("1m", "5m", "15m", "30m", "1h", "4h")) { "الفريم غير مدعوم." }
        require(market in setOf("forex", "metals", "energies", "indices", "crypto")) { "تصنيف السوق غير صالح." }
        require(candles.length() in 120..2000) { "Walk-forward يحتاج 120 إلى 2000 شمعة مؤرخة." }
        require(splitRatio in 0.5..0.85) { "نسبة التدريب خارج النطاق المسموح." }
        require(roundTripCostBps.isFinite() && roundTripCostBps in 0.0..500.0) {
            "أدخل تكلفة دورة كاملة صريحة بالنقاط الأساسية؛ لا يتم تخمينها."
        }
        requireServerReady(baseUrl)
        val body = JSONObject().put("symbol", symbol).put("timeframe", timeframe)
            .put("market", market).put("account_mode", accountMode).put("candles", candles)
            .put("split_ratio", splitRatio).put("round_trip_cost_bps", roundTripCostBps)
        val req = request(baseUrl, "/research/walk-forward")
            .header("X-Admin-Token", adminToken.trim())
            .post(body.toString().toRequestBody(jsonType)).build()
        researchHttp.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(500)}")
            return JSONObject(text)
        }
    }

    fun runDemoMonteCarloRisk(
        baseUrl: String,
        adminToken: String,
        tradeReturns: JSONArray,
        startingBalance: Double,
        simulations: Int = 1000
    ): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لاختبار Monte Carlo." }
        require(tradeReturns.length() in 1..10000) { "أدخل عوائد صفقات Demo المغلقة فقط." }
        require(startingBalance.isFinite() && startingBalance > 0) { "الرصيد الابتدائي غير صالح." }
        require(simulations in 100..5000) { "عدد المحاكاة يجب أن يكون بين 100 و5000." }
        requireServerReady(baseUrl)
        val body = JSONObject().put("account_mode", "demo")
            .put("trade_returns", tradeReturns).put("starting_balance", startingBalance)
            .put("simulations", simulations).put("seed", 42)
        val req = request(baseUrl, "/research/monte-carlo-risk")
            .header("X-Admin-Token", adminToken.trim())
            .post(body.toString().toRequestBody(jsonType)).build()
        researchHttp.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(500)}")
            return JSONObject(text)
        }
    }

    fun recordSupervisorEvent(
        baseUrl: String,
        adminToken: String,
        eventId: String,
        accountMode: String,
        eventType: String,
        payload: JSONObject
    ): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لحفظ نتيجة التحليل." }
        require(accountMode in setOf("demo", "real", "system")) { "نطاق الحساب غير صالح." }
        require(eventType in setOf("analysis", "ai_review", "server_health", "engine_health",
            "execution_status", "risk_gate", "reconciliation", "exception")) { "نوع الحدث غير صالح." }
        require(eventId.isNotBlank() && eventId.length <= 180) { "معرّف الحدث غير صالح." }
        requireServerReady(baseUrl)
        val body = JSONObject().put("event_id", eventId).put("account_mode", accountMode)
            .put("event_type", eventType).put("payload", payload)
        val req = request(baseUrl, "/ai/supervisor/events")
            .header("X-Admin-Token", adminToken.trim())
            .post(body.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(400)}")
            return JSONObject(text)
        }
    }


    fun startAgentWorkflow(
        baseUrl: String,
        adminToken: String,
        instrument: String,
        timeframe: String
    ): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب لمتابعة مراحل التحليل." }
        require(instrument.matches(Regex("[A-Za-z0-9._-]{3,20}"))) { "رمز الأداة غير صالح." }
        require(timeframe in setOf("1m", "5m", "15m", "30m", "1h", "4h")) { "الإطار الزمني غير مدعوم." }
        requireServerReady(baseUrl)
        val body = JSONObject()
            .put("account_mode", "demo")
            .put("instrument", instrument.trim().uppercase())
            .put("timeframe", timeframe)
        val req = request(baseUrl, "/ai/supervisor/workflows")
            .header("X-Admin-Token", adminToken.trim())
            .post(body.toString().toRequestBody(jsonType)).build()
        researchHttp.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(400)}")
            return JSONObject(text)
        }
    }

    fun advanceAgentWorkflow(
        baseUrl: String,
        adminToken: String,
        runId: String,
        outcome: String = "completed"
    ): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب." }
        require(runId.matches(Regex("[a-f0-9]{32}"))) { "معرّف دورة التحليل غير صالح." }
        require(outcome in setOf("completed", "failed", "blocked")) { "حالة مرحلة التحليل غير صالحة." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/workflows/$runId/step")
            .header("X-Admin-Token", adminToken.trim())
            .post(JSONObject().put("outcome", outcome).toString().toRequestBody(jsonType)).build()
        researchHttp.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(400)}")
            return JSONObject(text)
        }
    }

    fun decideAgentWorkflow(
        baseUrl: String,
        adminToken: String,
        runId: String,
        decision: String
    ): JSONObject {
        require(adminToken.isNotBlank()) { "رمز إدارة الخادم مطلوب." }
        require(runId.matches(Regex("[a-f0-9]{32}"))) { "معرّف دورة التحليل غير صالح." }
        require(decision in setOf("approved", "rejected")) { "قرار المراجعة غير صالح." }
        requireServerReady(baseUrl)
        val req = request(baseUrl, "/ai/supervisor/workflows/$runId/approval")
            .header("X-Admin-Token", adminToken.trim())
            .post(JSONObject().put("decision", decision).toString().toRequestBody(jsonType)).build()
        researchHttp.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(400)}")
            return JSONObject(text)
        }
    }

    fun chatWithAI(baseUrl: String, adminToken: String, provider: String,
                   messages: JSONArray): JSONObject {
        require(adminToken.isNotBlank()) { "أدخل TSL_ADMIN_TOKEN في إعدادات الخادم لاستخدام محادثة AI." }
        require(provider in setOf("auto", "local", "gemini", "groq", "cloudflare", "zai", "freellmapi")) { "اختر الذكاء المحلي أو التوجيه التلقائي أو أحد مزودي AI المهيئين على الخادم." }
        require(messages.length() in 1..16) { "سياق المحادثة غير صالح." }
        requireServerReady(baseUrl)
        val body = JSONObject().put("provider", provider).put("messages", messages)
        val req = request(baseUrl, "/ai/chat")
            .header("X-Admin-Token", adminToken.trim())
            .post(body.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${text.take(400)}")
            return JSONObject(text)
        }
    }


    fun reviewWithAI(baseUrl: String, symbol: String, timeframe: String, mode: String, candlesJson: String,
                     providers: List<String> = emptyList()): JSONObject {
        val candles = JSONArray(candlesJson)
        require(candles.length() >= 60) { "أدخل 60 شمعة OHLC على الأقل قبل مراجعة AI." }
        val analysis = JSONObject().put("symbol", symbol.trim()).put("timeframe", timeframe)
            .put("mode", mode).put("candles", candles)
        val selected = JSONArray()
        providers.distinct().forEach { selected.put(it) }
        // An empty provider list deliberately delegates to the server's quota-aware primary-provider router.
        return postJson(baseUrl, "/ai/review", JSONObject().put("analysis", analysis)
            .put("providers", selected))
    }

    fun analyzeMultiTimeframe(baseUrl: String, symbol: String, mode: String, primaryTimeframe: String, candlesByTimeframeJson: String): JSONObject {
        val frames = JSONObject(candlesByTimeframeJson)
        return postJson(baseUrl, "/analysis/multi-timeframe", JSONObject()
            .put("symbol", symbol.trim()).put("mode", mode)
            .put("primary_timeframe", primaryTimeframe).put("candles_by_timeframe", frames))
    }

    fun checkRisk(baseUrl: String, dayPnl: Double, lossStreak: Int, tradesToday: Int): JSONObject =
        postJson(baseUrl, "/risk/check", JSONObject()
            .put("day_pnl", dayPnl).put("loss_streak", lossStreak).put("trades_today", tradesToday)
            .put("daily_loss_limit", 10.0).put("max_loss_streak", 3).put("max_trades", 20))

}
