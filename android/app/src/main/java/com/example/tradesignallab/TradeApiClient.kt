package com.example.tradesignallab

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import org.json.JSONArray
import org.json.JSONObject
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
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

    fun readAppConfigToken(context: Context): String = runCatching {
        preferences(context.applicationContext).getString("app_config_token", "").orEmpty()
    }.getOrDefault("")

    fun saveAppConfigToken(context: Context, token: String) {
        preferences(context.applicationContext).edit().putString("app_config_token", token.trim()).apply()
    }

    fun readTradeConfirmation(context: Context): String = runCatching {
        preferences(context.applicationContext).getString("trade_confirmation_token", "").orEmpty()
    }.getOrDefault("")

    fun saveTradeConfirmation(context: Context, token: String) {
        preferences(context.applicationContext).edit().putString("trade_confirmation_token", token.trim()).apply()
    }
}

class BlitzServerAsleepException(message: String) : IllegalStateException(message)

object TradeApiClient {
    @Volatile private var apiToken: String = ""

    fun setApiToken(token: String?) {
        apiToken = token?.trim().orEmpty()
    }

    private val http = OkHttpClient.Builder()
        .retryOnConnectionFailure(true)
        .connectionPool(okhttp3.ConnectionPool(4, 5, TimeUnit.MINUTES))
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(75, TimeUnit.SECONDS)
        .callTimeout(90, TimeUnit.SECONDS)
        .build()
    // A short, independent timeout keeps the dashboard responsive while a free host wakes up.
    // newBuilder() shares the connection pool and dispatcher with the main client (fewer sockets, faster reuse).
    private val healthHttp = http.newBuilder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(5, TimeUnit.SECONDS)
        .callTimeout(8, TimeUnit.SECONDS)
        .build()

    /** Returns the health-check round-trip time in milliseconds or throws on an unhealthy response. */
    fun checkServerHealth(baseUrl: String): Long {
        val startedAt = System.nanoTime()
        val req = Request.Builder().url(normalizedBase(baseUrl) + "/health").get().build()
        healthHttp.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            val blitzGate = response.header("x-blitz-gate").orEmpty()
            val status = runCatching { JSONObject(body).optString("status") }.getOrDefault("")
            if (blitzGate.equals("asleep", ignoreCase = true) || status.equals("asleep", ignoreCase = true)) {
                throw BlitzServerAsleepException("خادم Blitz.cloud نائم. يجب فتح صفحة الخادم في المتصفح لإيقاظه؛ الطلبات البرمجية لا تستطيع إيقاظه على الخطة الحالية.")
            }
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(240)}")
            if (status != "ok") throw IllegalStateException("استجابة الصحة غير جاهزة: ${status.ifBlank { "unknown" }}")
        }
        return TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startedAt)
    }

    /** Opens the Blitz app address in a real browser navigation. On the free plan,
     * programmatic API/uptime requests do not wake a sleeping app; a browser visit does. */
    fun openBlitzWakePage(context: Context, baseUrl: String) {
        val wakeUrl = normalizedBase(baseUrl) + "/health"
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(wakeUrl)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        context.startActivity(intent)
    }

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

    private fun normalizedBase(baseUrl: String): String {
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

    private fun request(baseUrl: String, path: String): Request.Builder {
        val builder = Request.Builder().url(normalizedBase(baseUrl) + path)
        val token = apiToken
        if (token.isNotBlank()) builder.header("Authorization", "Bearer $token")
        return builder
    }

    /** Fail closed: no market analysis, status mutation, or trade command is sent unless /health is ready. */
    private fun requireServerReady(baseUrl: String) {
        checkServerHealth(baseUrl)
    }

    fun getJson(baseUrl: String, path: String): JSONObject {
        requireServerReady(baseUrl)
        val req = request(baseUrl, path).get().build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            return JSONObject(body)
        }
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
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(500)}")
            return JSONObject(body)
        }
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


    fun analyzeScreenCandidates(baseUrl: String, symbol: String, timeframe: String, mode: String, candlesJson: String): JSONObject {
        val candles = JSONArray(candlesJson)
        require(symbol.isNotBlank()) { "أدخل رمز الأصل قبل التحليل." }
        require(candles.length() >= 60) { "يلزم مراجعة 60 شمعة مرشحة على الأقل." }
        val payload = JSONObject().put("symbol", symbol.trim()).put("timeframe", timeframe)
            .put("mode", mode).put("candles", candles).put("capture_confirmed", true)
        return postJson(baseUrl, "/analyze-screen", payload)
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
                              screenCandidates: Boolean = false, otcValidationConfirmed: Boolean = false): JSONObject {
        val raw = if (screenCandidates) {
            analyzeScreenCandidates(baseUrl, symbol, timeframe, mode, candlesJson)
        } else {
            analyze(baseUrl, symbol, timeframe, mode, candlesJson)
        }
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
        raw.put("execution", "paper_only")
        if (safety.optString("decision") == "PAPER_CANDIDATE") {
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

    fun configureExnessApi(baseUrl: String, adminToken: String, apiKey: String,
                           privateKey: String, accountId: String, gateway: String): JSONObject {
        require(adminToken.isNotBlank() && apiKey.isNotBlank() && privateKey.isNotBlank() &&
            accountId.isNotBlank() && gateway.isNotBlank()) { "أكمل بيانات Exness ورمز إدارة الخادم." }
        val payload = JSONObject().put("api_key", apiKey.trim())
            .put("private_key", privateKey.trim()).put("account_id", accountId.trim())
            .put("gateway", gateway.trim())
        val req = request(baseUrl, "/exness/api/configure")
            .header("X-Admin-Token", adminToken.trim())
            .post(payload.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            return JSONObject(body)
        }
    }

    fun configureExnessAccountProfile(baseUrl: String, adminToken: String, accountMode: String,
                                      apiKey: String, privateKey: String, accountId: String, gateway: String): JSONObject {
        require(accountMode in setOf("demo", "real")) { "اختر حساب Exness Demo أو Real." }
        require(adminToken.isNotBlank() && apiKey.isNotBlank() && privateKey.isNotBlank() &&
            accountId.isNotBlank() && gateway.isNotBlank()) { "أكمل بيانات الحساب ورمز إدارة الخادم." }
        val payload = JSONObject().put("api_key", apiKey.trim())
            .put("private_key", privateKey.trim()).put("account_id", accountId.trim())
            .put("gateway", gateway.trim())
        val req = request(baseUrl, "/exness/accounts/$accountMode/configure")
            .header("X-Admin-Token", adminToken.trim())
            .post(payload.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(300)}")
            return JSONObject(body)
        }
    }

    fun exnessAccountProfilesStatus(baseUrl: String): JSONObject = getJson(baseUrl, "/exness/accounts/status")

    fun autoLiveStatus(baseUrl: String): JSONObject = getJson(baseUrl, "/exness/live/auto/status")

    fun autoLivePending(baseUrl: String): JSONObject = getJson(baseUrl, "/exness/live/auto/pending")

    fun exnessLiveJournal(baseUrl: String, limit: Int = 100): JSONObject =
        getJson(baseUrl, "/exness/live/journal?limit=${limit.coerceIn(1, 100)}")

    fun autoLiveApprove(baseUrl: String, confirmToken: String, candidateId: String): JSONObject {
        val payload = JSONObject().put("candidate_id", candidateId)
        val req = request(baseUrl, "/exness/live/auto/approve")
            .header("X-Live-Trade-Confirm", confirmToken.trim())
            .post(payload.toString().toRequestBody(jsonType)).build()
        http.newCall(req).execute().use { response ->
            val body = response.body?.string().orEmpty()
            if (!response.isSuccessful) throw IllegalStateException("HTTP ${response.code}: ${body.take(400)}")
            return JSONObject(body)
        }
    }

    fun autoLiveReject(baseUrl: String, candidateId: String): JSONObject =
        postJson(baseUrl, "/exness/live/auto/reject", JSONObject().put("candidate_id", candidateId))

    fun autoLiveStart(baseUrl: String, confirmToken: String, accountMode: String, instrument: String,
                      timeframe: String, minScore: Int, positionValue: String = "100.00", aiProvider: String = "",
                      scanAllAssets: Boolean = false, requireTradeApproval: Boolean = true): JSONObject {
        require(confirmToken.isNotBlank()) { "أدخل APP_CONFIG_TOKEN لتأكيد التشغيل." }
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

    private fun recentExnessStart(appTimeframe: String): String {
        val seconds = mapOf("1m" to 60L, "5m" to 300L, "15m" to 900L, "1h" to 3600L)[appTimeframe]
            ?: throw IllegalArgumentException("الفريم غير مدعوم من Exness API")
        return Instant.now().minusSeconds(seconds * 301L).toString()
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

    fun fetchExnessCandles(baseUrl: String, instrument: String, appTimeframe: String, accountMode: String? = null): JSONArray {
        val tf = when (appTimeframe) {
            "1m" -> "M1"
            "5m" -> "M5"
            "15m" -> "M15"
            "1h" -> "H1"
            else -> throw IllegalArgumentException("الفريم غير مدعوم من Exness API")
        }
        val start = recentExnessStart(appTimeframe)
        val encodedStart = URLEncoder.encode(start, StandardCharsets.UTF_8.toString())
        val encodedInstrument = URLEncoder.encode(instrument.trim(), StandardCharsets.UTF_8.toString())
        val profile = accountMode?.let { "&account_mode=$it" }.orEmpty()
        val path = "/exness/api/candles?instrument=$encodedInstrument&timeframe=$tf&start=$encodedStart&count=300&price_type=bid$profile"
        val response = getJson(baseUrl, path)
        val source = response.optJSONArray("candles") ?: JSONArray()
        val normalized = JSONArray()
        for (i in 0 until source.length()) {
            val candle = source.optJSONObject(i) ?: continue
            val time = candle.optString("time")
            val epoch = runCatching { Instant.parse(time).epochSecond }.getOrDefault(0L)
            normalized.put(JSONObject().put("datetime", time).put("timestamp", epoch)
                .put("open", candle.optDouble("open")).put("high", candle.optDouble("high"))
                .put("low", candle.optDouble("low")).put("close", candle.optDouble("close")))
        }
        require(normalized.length() >= 30) { "Exness أعادت أقل من 30 شمعة صالحة لهذا الأصل والفريم." }
        return normalized
    }


    /** Runs one Exness paper-only analysis step through the backend. */
    fun runExnessPaperStep(
        baseUrl: String,
        instrument: String,
        timeframe: String,
        minScore: Int = 90,
        maxTrades: Int = 5,
        sessionStartedAt: Long? = null,
        sessionDurationMinutes: Int = 240,
        lossAction: String = "stop_session",
        accountMode: String = "demo"
    ): JSONObject {
        require(instrument.matches(Regex("[A-Za-z0-9._-]{1,11}"))) {
            "رمز أداة Exness غير صالح."
        }
        require(timeframe in setOf("1m", "5m", "15m", "1h")) {
            "الفريم غير مدعوم."
        }
        require(accountMode in setOf("demo", "real")) {
            "اختر حساب Exness Demo أو Real."
        }
        require(minScore in 50..100) {
            "درجة الحد الأدنى يجب أن تكون بين 50 و100."
        }
        require(maxTrades in 1..100) {
            "عدد الصفقات يجب أن يكون بين 1 و100."
        }
        require(sessionDurationMinutes in 1..1440) {
            "مدة الجلسة يجب أن تكون بين 1 و1440 دقيقة."
        }
        require(lossAction in setOf("stop_session", "pause_one_candle", "half_stake")) {
            "إجراء الخسارة غير مدعوم."
        }

        val params = linkedMapOf(
            "instrument" to instrument.trim(),
            "timeframe" to timeframe,
            "mode" to "forex",
            "count" to "300",
            "min_score" to minScore.toString(),
            "max_trades_per_session" to maxTrades.toString(),
            "session_duration_minutes" to sessionDurationMinutes.toString(),
            "loss_action" to lossAction,
            "account_mode" to accountMode
        )

        if (sessionStartedAt != null && sessionStartedAt > 0L) {
            params["session_started_at"] = sessionStartedAt.toString()
        }

        val query = params.entries.joinToString("&") { (key, value) ->
            URLEncoder.encode(key, StandardCharsets.UTF_8.toString()) + "=" +
                URLEncoder.encode(value, StandardCharsets.UTF_8.toString())
        }

        return getJson(baseUrl, "/exness/paper/auto-step?$query")
    }

    fun aiProviderStatus(baseUrl: String): JSONObject = getJson(baseUrl, "/ai/providers")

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

    fun reviewWithAI(baseUrl: String, symbol: String, timeframe: String, mode: String, candlesJson: String,
                     providers: List<String> = listOf("gemini", "openai")): JSONObject {
        val candles = JSONArray(candlesJson)
        require(candles.length() >= 60) { "أدخل 60 شمعة OHLC على الأقل قبل مراجعة AI." }
        val analysis = JSONObject().put("symbol", symbol.trim()).put("timeframe", timeframe)
            .put("mode", mode).put("candles", candles)
        val selected = JSONArray()
        providers.distinct().forEach { selected.put(it) }
        require(selected.length() > 0) { "اختر مزود ذكاء اصطناعي واحدًا على الأقل." }
        return postJson(baseUrl, "/ai/review", JSONObject().put("analysis", analysis)
            .put("providers", selected))
    }

    fun analyzeMultiTimeframe(baseUrl: String, symbol: String, mode: String, primaryTimeframe: String, candlesByTimeframeJson: String): JSONObject {
        val frames = JSONObject(candlesByTimeframeJson)
        return postJson(baseUrl, "/analysis/multi-timeframe", JSONObject()
            .put("symbol", symbol.trim()).put("mode", mode)
            .put("primary_timeframe", primaryTimeframe).put("candles_by_timeframe", frames))
    }

    fun updatePaperTradeOutcome(baseUrl: String, tradeId: Int, outcome: String, pnl: Double): JSONObject =
        postJson(baseUrl, "/journal/trades/$tradeId/outcome", JSONObject()
            .put("outcome", outcome).put("pnl", pnl))

    fun checkRisk(baseUrl: String, dayPnl: Double, lossStreak: Int, tradesToday: Int): JSONObject =
        postJson(baseUrl, "/risk/check", JSONObject()
            .put("day_pnl", dayPnl).put("loss_streak", lossStreak).put("trades_today", tradesToday)
            .put("daily_loss_limit", 10.0).put("max_loss_streak", 3).put("max_trades", 20))

    fun payoutEconomics(baseUrl: String, payoutRate: Double, observedWinRate: Double?): JSONObject {
        val payload = JSONObject().put("payout_rate", payoutRate).put("stake", 1.0)
        if (observedWinRate != null) payload.put("observed_win_rate", observedWinRate)
        return postJson(baseUrl, "/analysis/payout-economics", payload)
    }

    fun savePaperTrade(baseUrl: String, symbol: String, timeframe: String, mode: String,
                       direction: String, otc: Boolean, regime: String, reasons: String): JSONObject =
        postJson(baseUrl, "/journal/trades", JSONObject()
            .put("symbol", symbol).put("timeframe", timeframe).put("mode", mode)
            .put("direction", direction).put("otc", otc).put("regime", regime)
            .put("accepted_reason", reasons).put("outcome", "pending"))

    fun journalSummary(baseUrl: String): JSONObject = getJson(baseUrl, "/journal/summary")

    fun monitorAnalyze(baseUrl: String, symbol: String, timeframe: String, mode: String,
                       marketClass: String = "real_market", aiReview: Boolean = false): JSONObject =
        postJson(baseUrl, "/monitor/analyze", JSONObject()
            .put("symbol", symbol.trim()).put("timeframe", timeframe)
            .put("mode", mode).put("market_class", marketClass).put("ai_review", aiReview))

    fun reconstructVision(baseUrl: String, imageBase64: String, priceAtTop: Double,
                          priceAtBottom: Double, timeframe: String, rightmostTimestamp: Long,
                          bullishColor: String = "#00C878", bearishColor: String = "#FF5050"): JSONObject {
        require(imageBase64.isNotBlank() && imageBase64.length <= 12_000_000) { "صورة المخطط فارغة أو أكبر من الحد المسموح." }
        require(priceAtTop > priceAtBottom && rightmostTimestamp > 0) { "معايرة السعر أو وقت آخر شمعة غير صحيحة." }
        return postJson(baseUrl, "/vision/reconstruct", JSONObject()
            .put("capture_confirmed", true)
            .put("image_base64", imageBase64)
            .put("roi", JSONObject().put("x", 0.0).put("y", 0.0).put("width", 1.0).put("height", 1.0))
            .put("price_at_top", priceAtTop).put("price_at_bottom", priceAtBottom)
            .put("timeframe", timeframe).put("rightmost_timestamp", rightmostTimestamp)
            .put("bullish_color", bullishColor).put("bearish_color", bearishColor)
            .put("max_candles", 120).put("color_tolerance", 65.0))
    }

    fun sendOcrObservation(baseUrl: String, text: String): JSONObject {
        require(text.isNotBlank()) { "لا يوجد نص OCR لإرساله." }
        return postJson(baseUrl, "/screen/ocr-observation", JSONObject()
            .put("capture_confirmed", true)
            .put("ocr_text", text.take(12000))
            .put("captured_at", System.currentTimeMillis() / 1000L))
    }
}
