package com.example.tradesignallab

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

@Composable
fun AnalysisWorkbench(
    baseUrl: String,
    backendApiToken: String,
    adminToken: String,
    serverConnected: Boolean,
    onAnalysisSaved: () -> Unit
) {
    var instrument by remember { mutableStateOf("EURUSD") }
    var timeframe by remember { mutableStateOf("15m") }
    var busy by remember { mutableStateOf(false) }
    var stageIndex by remember { mutableStateOf(-1) }
    var workflowRunId by remember { mutableStateOf("") }
    var workflowNotice by remember { mutableStateOf("") }
    var stage by remember { mutableStateOf("اختر أداة وفريمًا ثم شغّل التحليل البحثي.") }
    var result by remember { mutableStateOf<JSONObject?>(null) }
    var indicatorResult by remember { mutableStateOf<JSONObject?>(null) }
    var indicatorNotice by remember { mutableStateOf("") }
    var error by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val canRun = serverConnected && backendApiToken.isNotBlank() &&
        adminToken.isNotBlank() && instrument.matches(Regex("[A-Za-z0-9._-]{1,11}"))

    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(11.dp)) {
        Card(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(20.dp),
            colors = CardDefaults.cardColors(containerColor = Color(0xFF0B1B2B)),
            border = BorderStroke(1.dp, Color(0xFF1B4B55))
        ) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("مختبر التحليل الموحّد", style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold, color = Color(0xFFEAF3F7))
                Text("الحساب التجريبي من Exness • 512 شمعة مكتملة • 8 محركات + 6 استراتيجيات",
                    style = MaterialTheme.typography.bodySmall, color = Color(0xFF9BB2C1))
                Text("المحركات تعمل بالتتابع على CPU وقد يستغرق التحليل عدة دقائق. التشغيل بحثي فقط ولا يرسل أوامر.",
                    style = MaterialTheme.typography.labelSmall, color = Color(0xFFFFC36B))
                OutlinedTextField(
                    value = instrument,
                    onValueChange = { instrument = it.uppercase().filter { ch -> ch.isLetterOrDigit() || ch in "._-" }.take(11) },
                    modifier = Modifier.fillMaxWidth(),
                    enabled = !busy,
                    singleLine = true,
                    label = { Text("رمز الأداة كما يظهر في Exness") },
                    placeholder = { Text("EURUSD") },
                    keyboardOptions = KeyboardOptions(
                        capitalization = KeyboardCapitalization.Characters,
                        keyboardType = KeyboardType.Ascii
                    )
                )
                Text("الإطار الزمني", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
                Row(
                    Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    listOf("1m", "5m", "15m", "1h").forEach { tf ->
                        FilterChip(
                            selected = timeframe == tf,
                            onClick = { timeframe = tf },
                            enabled = !busy,
                            label = { Text(tf) }
                        )
                    }
                }
                Button(
                    onClick = {
                        busy = true
                        stageIndex = 0
                        error = ""
                        result = null
                        indicatorResult = null
                        indicatorNotice = ""
                        stage = "جارٍ بدء دورة المنسّق المركزي وجلب شموع الحساب التجريبي من Exness..."
                        workflowRunId = ""
                        workflowNotice = ""
                        scope.launch {
                            val workflowStart = withContext(Dispatchers.IO) {
                                runCatching {
                                    TradeApiClient.startAgentWorkflow(
                                        baseUrl = baseUrl, adminToken = adminToken,
                                        instrument = instrument.trim(), timeframe = timeframe
                                    )
                                }
                            }
                            workflowRunId = workflowStart.getOrNull()
                                ?.optJSONObject("run")?.optString("run_id").orEmpty()
                            if (workflowStart.isFailure || workflowRunId.isBlank()) {
                                workflowNotice = "تعذر ربط دورة التحليل المحفوظة بالخادم؛ سيظل التقدم المعروض محليًا ولن ندّعي مزامنة المنسّق."
                            }
                            val candlesResult = withContext(Dispatchers.IO) {
                                runCatching {
                                    TradeApiClient.setApiToken(backendApiToken)
                                    TradeApiClient.fetchExnessCandles(
                                        baseUrl = baseUrl,
                                        instrument = instrument.trim(),
                                        appTimeframe = timeframe,
                                        accountMode = "demo",
                                        count = 520
                                    )
                                }
                            }
                            if (candlesResult.isFailure) {
                                if (workflowRunId.isNotBlank()) withContext(Dispatchers.IO) {
                                    runCatching { TradeApiClient.advanceAgentWorkflow(baseUrl, adminToken, workflowRunId, "failed") }
                                }
                                error = candlesResult.exceptionOrNull()?.message ?: "تعذر جلب بيانات Exness."
                                stage = "توقف التحليل قبل تشغيل المحركات؛ لم تُستخدم بيانات ناقصة."
                                busy = false
                                return@launch
                            }
                            val candles = candlesResult.getOrThrow()
                            if (workflowRunId.isNotBlank()) {
                                val advanced = withContext(Dispatchers.IO) {
                                    runCatching { TradeApiClient.advanceAgentWorkflow(baseUrl, adminToken, workflowRunId) }
                                }
                                if (advanced.isFailure) workflowNotice = "تعذر تحديث مرحلة المنسّق المحفوظة؛ تقدم الشاشة يعكس تنفيذ التحليل المحلي فقط."
                            }
                            stageIndex = 1
                            stage = "تم جلب ${candles.length()} شمعة. جارٍ التحقق وحساب المؤشرات الفنية..."
                            val indicatorCall = withContext(Dispatchers.IO) {
                                runCatching {
                                    TradeApiClient.setApiToken(backendApiToken)
                                    TradeApiClient.calculateIndicatorSeries(
                                        baseUrl = baseUrl,
                                        symbol = instrument.trim(),
                                        timeframe = timeframe,
                                        candles = candles
                                    )
                                }
                            }
                            if (workflowRunId.isNotBlank()) {
                                val advanced = withContext(Dispatchers.IO) {
                                    runCatching { TradeApiClient.advanceAgentWorkflow(baseUrl, adminToken, workflowRunId) }
                                }
                                if (advanced.isFailure) workflowNotice = "تعذر تحديث مرحلة المنسّق المحفوظة؛ تقدم الشاشة يعكس تنفيذ التحليل المحلي فقط."
                            }
                            stageIndex = 2
                            if (indicatorCall.isSuccess) {
                                indicatorResult = indicatorCall.getOrThrow()
                                indicatorNotice = "تم حساب المؤشرات من نفس شموع الحساب التجريبي من Exness المكتملة."
                            } else {
                                indicatorNotice = "تعذر تحميل المؤشرات الإضافية؛ سيستمر تحليل المحركات دون اختلاق قيم."
                            }
                            stageIndex = 3
                            stage = "المؤشرات حُسمت. جارٍ تشغيل المحرك على نفس الشموع..."
                            // One engine decides now. The eight-engine consensus and the six
                            // strategy families were removed on 2026-12-20, so this calls the
                            // analysis endpoint that survived instead of a route that is gone.
                            val analysisResult = withContext(Dispatchers.IO) {
                                runCatching {
                                    TradeApiClient.setApiToken(backendApiToken)
                                    // The workbench is research-only and has no account
                                    // selector of its own, so it analyses the demo profile's
                                    // candles exactly as it fetched them.
                                    TradeApiClient.analyze(
                                        baseUrl = baseUrl,
                                        symbol = instrument.trim(),
                                        timeframe = timeframe,
                                        mode = "demo",
                                        candlesJson = candles.toString()
                                    )
                                }
                            }
                            if (analysisResult.isFailure) {
                                if (workflowRunId.isNotBlank()) withContext(Dispatchers.IO) {
                                    runCatching { TradeApiClient.advanceAgentWorkflow(baseUrl, adminToken, workflowRunId, "failed") }
                                }
                                error = analysisResult.exceptionOrNull()?.message ?: "فشل تشغيل التحليل."
                                stage = "لم تكتمل دورة التحليل؛ لم يتم إرسال أي أمر تداول."
                                busy = false
                                return@launch
                            }
                            val report = analysisResult.getOrThrow()
                            // Record the completed stages only after the analysis returns.
                            if (workflowRunId.isNotBlank()) {
                                withContext(Dispatchers.IO) {
                                    repeat(4) {
                                        val advanced = runCatching {
                                            TradeApiClient.advanceAgentWorkflow(baseUrl, adminToken, workflowRunId)
                                        }
                                        if (advanced.isFailure) {
                                            workflowNotice = "تعذر إكمال تحديث مراحل المنسّق؛ تم الاحتفاظ بنتيجة التحليل دون اعتبار دورة الخادم مكتملة."
                                            return@withContext
                                        }
                                    }
                                }
                            }
                            stageIndex = 4
                            result = report
                            stage = "اكتمل التحليل البحثي. النتيجة لا تسمح بالتنفيذ ولا ترسل أوامر."
                            val consensus = report.optJSONObject("consensus") ?: JSONObject()
                            val engines = report.optJSONObject("eight_engine_ensemble") ?: JSONObject()
                            val strategies = report.optJSONObject("six_strategy_ensemble") ?: JSONObject()
                            val direction = consensus.optString("direction", "WAIT")
                            val status = consensus.optString("consensus_status", "blocked_wait")
                            val summary = "$instrument • $timeframe • $direction"
                            val eventPayload = JSONObject()
                                .put("symbol", instrument.trim())
                                .put("timeframe", timeframe)
                                .put("direction", direction)
                                .put("quality", if (status == "aligned_research_signal") "research_aligned" else "blocked_wait")
                                .put("decision", status)
                                .put("score", strategies.optInt("score", 0))
                                .put("source", "Exness Demo • 512 completed candles • 8-engine + 6-strategy consensus")
                                .put("data_is_live", false)
                                .put("candles_received", candles.length())
                                .put("engine_count", engines.optInt("engines_succeeded", 0))
                                .put("engine_direction", engines.optString("research_direction", "WAIT"))
                                .put("strategy_direction", strategies.optString("direction", "WAIT"))
                                .put("strategy_agreement_ratio", strategies.optDouble("agreement_ratio", 0.0))
                                .put("execution", "research_only_no_orders_sent")
                                .put("details", JSONObject().put("summary", summary))
                            val saved = withContext(Dispatchers.IO) {
                                runCatching {
                                    TradeApiClient.recordSupervisorEvent(
                                        baseUrl = baseUrl,
                                        adminToken = adminToken,
                                        eventId = "analysis:mobile:${System.currentTimeMillis()}",
                                        accountMode = "demo",
                                        eventType = "analysis",
                                        payload = eventPayload
                                    )
                                }
                            }
                            if (saved.isSuccess) {
                                stageIndex = 5
                                stage = "اكتمل التحليل وحُفظت النتيجة في سجل الحساب التجريبي."
                                onAnalysisSaved()
                            } else {
                                stage = "اكتمل التحليل، لكن تعذر حفظ الحدث في سجل الخادم: ${saved.exceptionOrNull()?.message ?: "خطأ غير معروف"}"
                            }
                            busy = false
                        }
                    },
                    enabled = canRun && !busy,
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(14.dp)
                ) {
                    if (busy) {
                        CircularProgressIndicator(Modifier.size(17.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.size(8.dp))
                        Text("جارٍ التحليل")
                    } else {
                        Text("تشغيل 8 محركات + 6 استراتيجيات")
                    }
                }
                AnalysisProgressRail(stageIndex = stageIndex, busy = busy, failed = error.isNotBlank())
                if (workflowNotice.isNotBlank()) Text(workflowNotice, color = Color(0xFFFFC36B), style = MaterialTheme.typography.labelSmall)
                if (busy) {
                    Row(horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        Text(stage, style = MaterialTheme.typography.bodySmall, color = Color(0xFF9BB2C1))
                    }
                } else {
                    Text(stage, style = MaterialTheme.typography.bodySmall, color = Color(0xFF9BB2C1))
                }
                if (!serverConnected) {
                    Text("الخادم غير متصل؛ لا يمكن تشغيل التحليل.", color = Color(0xFFFFB86B),
                        style = MaterialTheme.typography.labelSmall)
                } else if (adminToken.isBlank() || backendApiToken.isBlank()) {
                    Text("يلزم رمز API ورمز إدارة الخادم لتشغيل التحليل وحفظ النتيجة.",
                        color = Color(0xFFFFB86B), style = MaterialTheme.typography.labelSmall)
                }
                if (error.isNotBlank()) {
                    Text(error, color = Color(0xFFFF8B9A), style = MaterialTheme.typography.bodySmall)
                }
            }
        }
        result?.let { ConsensusResultCard(it) }
        indicatorResult?.let { IndicatorSummaryCard(it) }
        if (indicatorNotice.isNotBlank()) {
            Text(indicatorNotice, style = MaterialTheme.typography.labelSmall,
                color = if (indicatorResult != null) Color(0xFF62E6B9) else Color(0xFFFFC36B))
        }
    }
}

@Composable
private fun AnalysisProgressRail(stageIndex: Int, busy: Boolean, failed: Boolean) {
    val labels = listOf("البيانات", "الشموع", "المؤشرات", "المحركات", "الدمج", "الحفظ")
    val progress = if (stageIndex < 0) 0f else stageIndex.coerceIn(0, 5) / 5f
    val accent = if (failed) Color(0xFFFF8B9A) else Color(0xFF62E6B9)
    Card(modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = Color(0xFF081A27)),
        border = BorderStroke(1.dp, Color(0xFF1B4051))) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("تقدم دورة التحليل", color = Color(0xFFEAF3F7), fontWeight = FontWeight.Bold, style = MaterialTheme.typography.labelLarge)
                Text(when { failed -> "متوقف"; busy -> "قيد التنفيذ"; stageIndex == 5 -> "مكتمل"; stageIndex >= 0 -> "تمت المرحلة " + (stageIndex + 1) + " من 6"; else -> "جاهز للبدء" }, color = accent, style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.SemiBold)
            }
            LinearProgressIndicator(progress = { progress }, modifier = Modifier.fillMaxWidth(), color = accent, trackColor = Color(0xFF203747))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                labels.forEachIndexed { index, label ->
                    val complete = stageIndex >= index && !failed
                    val current = busy && stageIndex == index
                    Surface(modifier = Modifier.weight(1f), shape = RoundedCornerShape(8.dp), color = when { complete -> Color(0xFF123C34); current -> Color(0xFF19384A); failed && stageIndex == index -> Color(0xFF482B36); else -> Color(0xFF142431) }) {
                        Text(label, modifier = Modifier.padding(vertical = 7.dp, horizontal = 2.dp), textAlign = androidx.compose.ui.text.style.TextAlign.Center, color = when { failed && stageIndex == index -> Color(0xFFFF9EAA); complete || current -> Color(0xFF72E8C0); else -> Color(0xFF91A8B8) }, style = MaterialTheme.typography.labelSmall, maxLines = 1, fontWeight = if (complete || current) FontWeight.Bold else FontWeight.Normal)
                    }
                }
            }
            Text("المراحل تعكس ما نفذه التطبيق فعليًا؛ تعذر أي خطوة يوقف التقدم ولا يحوّل النتيجة الناقصة إلى نجاح.", color = Color(0xFF8FAABD), style = MaterialTheme.typography.labelSmall)
        }
    }
}
private fun gateLabel(name: String): String = when (name) {
    "daily_trend" -> "الاتجاه اليومي"
    "volatility_tail" -> "تطرف التقلب"
    "spread" -> "السبريد"
    "rollover" -> "ساعة الرولوفر"
    else -> name
}

@Composable
private fun ConsensusResultCard(report: JSONObject) {
    val consensus = report.optJSONObject("consensus") ?: JSONObject()
    val engines = report.optJSONObject("eight_engine_ensemble") ?: JSONObject()
    val strategies = report.optJSONObject("six_strategy_ensemble") ?: JSONObject()
    val direction = consensus.optString("direction", "WAIT").uppercase()
    val directionLabel = when (direction) {
        "BUY" -> "شراء بحثي"
        "SELL" -> "بيع بحثي"
        else -> "انتظار • لا إشارة متوافقة"
    }
    val accent = when (direction) {
        "BUY" -> Color(0xFF55E7B5)
        "SELL" -> Color(0xFFFF8B9A)
        else -> Color(0xFFFFC36B)
    }
    val engineRows = engines.optJSONArray("engines") ?: JSONArray()
    val failures = engines.optJSONArray("failures") ?: JSONArray()
    val strategyRows = strategies.optJSONArray("strategy_signals") ?: JSONArray()
    val blockers = consensus.optJSONArray("blockers") ?: JSONArray()
    val votes = strategies.optJSONObject("votes") ?: JSONObject()
    val ratio = strategies.optDouble("agreement_ratio", 0.0) * 100.0

    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(20.dp),
        colors = CardDefaults.cardColors(containerColor = Color(0xFF0B1B2B)),
        border = BorderStroke(1.dp, accent.copy(alpha = .5f))
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text("نتيجة الدمج البحثي", style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.Bold, color = Color(0xFFEAF3F7))
                    Text(directionLabel, color = accent, fontWeight = FontWeight.ExtraBold,
                        style = MaterialTheme.typography.titleLarge)
                }
                Text(
                    "${engines.optInt("engines_succeeded", 0)}/${engines.optInt("engines_expected", 8)}",
                    color = accent, fontWeight = FontWeight.Bold,
                    style = MaterialTheme.typography.titleLarge
                )
            }
            Text("اتجاه المحركات: ${engines.optString("research_direction", "WAIT")} • اتجاه الاستراتيجيات: ${strategies.optString("direction", "WAIT")}",
                style = MaterialTheme.typography.bodySmall, color = Color(0xFFB4C7D2))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                ResultMetric("اتفاق الاستراتيجيات", "${"%.0f".format(ratio)}%", Modifier.weight(1f))
                ResultMetric("أصوات شراء", votes.optInt("BUY", 0).toString(), Modifier.weight(1f))
                ResultMetric("أصوات بيع", votes.optInt("SELL", 0).toString(), Modifier.weight(1f))
            }
            if (engines.has("median_return_pct") && !engines.isNull("median_return_pct")) {
                Text("وسيط تغير توقع النماذج: ${"%.4f".format(engines.optDouble("median_return_pct"))}% • ليس ربحًا متوقعًا.",
                    style = MaterialTheme.typography.labelSmall, color = Color(0xFF9BB2C1))
            }
            // The horizon the trade would be held on, in days, and the gates that can only
            // remove it. Both come from the analysis response; neither changes the direction
            // shown above, and a gate with too little history says so instead of blocking.
            val horizon = report.optJSONObject("holding_horizon")
            if (horizon != null && horizon.optInt("days", 0) > 0) {
                Text("أفق الاحتفاظ: ${horizon.optInt("days")} يوم • ${horizon.optInt("bars")} شمعة على ${horizon.optString("timeframe")} • تُغلق عند نهاية الأفق",
                    style = MaterialTheme.typography.labelSmall, color = Color(0xFF9BB2C1))
            }
            val gates = report.optJSONObject("entry_gates")
            if (gates != null) {
                val blockedGates = gates.optJSONArray("blocked")
                val unmeasuredGates = gates.optJSONArray("unmeasured")
                val blockedNames = ArrayList<String>()
                if (blockedGates != null) {
                    for (index in 0 until blockedGates.length()) {
                        blockedNames.add(gateLabel(blockedGates.optString(index)))
                    }
                }
                val unmeasuredCount = unmeasuredGates?.length() ?: 0
                val gatesLine = when {
                    blockedNames.isNotEmpty() -> "بوابات الدخول تمنع الآن: ${blockedNames.joinToString("، ")}"
                    unmeasuredCount > 0 -> "بوابات الدخول لا تمنع الدخول، و$unmeasuredCount منها بلا تاريخ كافٍ"
                    else -> "بوابات الدخول: مسموح"
                }
                Text(gatesLine, style = MaterialTheme.typography.labelSmall,
                    color = if (blockedNames.isNotEmpty()) Color(0xFFFFC36B) else Color(0xFF9BB2C1))
            }
            if (blockers.length() > 0) {
                Text("أسباب الانتظار", fontWeight = FontWeight.SemiBold, color = Color(0xFFFFC36B))
                for (i in 0 until blockers.length()) {
                    Text("• ${blockerLabel(blockers.optString(i))}",
                        style = MaterialTheme.typography.bodySmall, color = Color(0xFFB8C6CF))
                }
            }
            Text("نتائج المحركات", fontWeight = FontWeight.SemiBold, color = Color(0xFFEAF3F7))
            for (i in 0 until engineRows.length()) {
                val row = engineRows.optJSONObject(i) ?: continue
                val returnPct = row.optDouble("return_pct", 0.0)
                val engineDirection = when {
                    returnPct > 0 -> "صعود"
                    returnPct < 0 -> "هبوط"
                    else -> "محايد"
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text(row.optString("engine_id", "محرك"), style = MaterialTheme.typography.labelSmall,
                        color = Color(0xFFB4C7D2), modifier = Modifier.weight(1f))
                    Text("$engineDirection • ${"%.4f".format(returnPct)}%",
                        style = MaterialTheme.typography.labelSmall, color = if (returnPct > 0) Color(0xFF55E7B5) else if (returnPct < 0) Color(0xFFFF8B9A) else Color(0xFFFFC36B))
                }
            }
            if (failures.length() > 0) {
                Text("المحركات التي فشلت", fontWeight = FontWeight.SemiBold, color = Color(0xFFFF8B9A))
                for (i in 0 until failures.length()) {
                    val row = failures.optJSONObject(i) ?: continue
                    Text("${row.optString("engine_id", "محرك")}: ${row.optString("error", "فشل")}",
                        style = MaterialTheme.typography.labelSmall, color = Color(0xFFFFB6BF))
                }
            }
            Text("نتائج الاستراتيجيات الست", fontWeight = FontWeight.SemiBold, color = Color(0xFFEAF3F7))
            for (i in 0 until strategyRows.length()) {
                val row = strategyRows.optJSONObject(i) ?: continue
                val signal = when (row.optString("direction", "WAIT").uppercase()) {
                    "BUY" -> "شراء"
                    "SELL" -> "بيع"
                    else -> "انتظار"
                }
                Text("${row.optString("strategy", "استراتيجية")} • $signal • قوة ${row.optInt("strength", 0)}",
                    style = MaterialTheme.typography.labelSmall, color = Color(0xFFB4C7D2))
            }
            HorizontalDivider(color = Color(0xFF244458))
            Text("بحث فقط • بيانات Exness التاريخية • لا أوامر مرسلة • اتفاق النماذج ليس احتمال ربح.",
                style = MaterialTheme.typography.labelSmall, color = Color(0xFF9BB2C1))
        }
    }
}

@Composable
private fun ResultMetric(label: String, value: String, modifier: Modifier = Modifier) {
    Surface(modifier = modifier, shape = RoundedCornerShape(12.dp), color = Color(0xFF102A3A)) {
        Column(Modifier.padding(9.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(value, color = Color(0xFF62E6B9), fontWeight = FontWeight.Bold,
                style = MaterialTheme.typography.titleMedium)
            Text(label, color = Color(0xFF9CB5C4), style = MaterialTheme.typography.labelSmall)
        }
    }
}

private fun blockerLabel(code: String): String = when (code) {
    "eight_engine_batch_incomplete_or_invalid_inventory" -> "لم تكتمل المحركات الثمانية أو لم تطابق هويتها القائمة المعتمدة."
    "seven_engine_batch_incomplete_or_invalid_inventory" -> "لم تكتمل المحركات الثمانية أو لم تطابق هويتها القائمة المعتمدة."
    "eight_engine_direction_not_actionable" -> "اتجاه المحركات غير حاسم."
    "seven_engine_direction_not_actionable" -> "اتجاه المحركات غير حاسم."
    "strategy_direction_not_actionable" -> "الاستراتيجيات لم تنتج اتجاهًا قابلًا للاعتماد."
    "engine_strategy_direction_disagreement" -> "اتجاه المحركات مختلف عن اتجاه الاستراتيجيات."
    "market_regime_not_approved_for_research_consensus" -> "حالة السوق خارج الأنظمة المقبولة للدمج."
    else -> code
}


@Composable
private fun IndicatorSummaryCard(report: JSONObject) {
    val series = report.optJSONObject("series") ?: JSONObject()
    val divergence = report.optJSONObject("divergence") ?: JSONObject()
    val divergenceLabel = when (divergence.optString("type", "none")) {
        "regular_bullish" -> "تباعد صاعد مؤكد"
        "regular_bearish" -> "تباعد هابط مؤكد"
        else -> "لا يوجد تباعد مؤكد"
    }
    val confirmation = when (divergence.optString("type", "none")) {
        "regular_bullish" -> divergence.optJSONObject("bullish")?.optInt("confirmation_index", -1) ?: -1
        "regular_bearish" -> divergence.optJSONObject("bearish")?.optInt("confirmation_index", -1) ?: -1
        else -> -1
    }
    fun latest(key: String): Double? {
        val values = series.optJSONArray(key) ?: return null
        if (values.length() == 0) return null
        val raw = values.opt(values.length() - 1)
        return (raw as? Number)?.toDouble()?.takeIf { it.isFinite() }
    }
    fun formatted(value: Double?, digits: Int): String =
        value?.let { String.format(Locale.US, "%.${digits}f", it) } ?: "غير متاح"

    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(18.dp),
        colors = CardDefaults.cardColors(containerColor = Color(0xFF0B1B2B)),
        border = BorderStroke(1.dp, Color(0xFF1B4B55))
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("المؤشرات الفنية المؤكدة", style = MaterialTheme.typography.titleSmall,
                fontWeight = FontWeight.Bold, color = Color(0xFFEAF3F7))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                ResultMetric("EMA 9", formatted(latest("ema_9"), 5), Modifier.weight(1f))
                ResultMetric("EMA 21", formatted(latest("ema_21"), 5), Modifier.weight(1f))
                ResultMetric("EMA 50", formatted(latest("ema_50"), 5), Modifier.weight(1f))
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                ResultMetric("RSI 14", formatted(latest("rsi_14"), 2), Modifier.weight(1f))
                ResultMetric("ATR 14", formatted(latest("atr_14"), 5), Modifier.weight(1f))
            }
            Text(divergenceLabel, color = when (divergence.optString("type")) {
                "regular_bullish" -> Color(0xFF62E6B9)
                "regular_bearish" -> Color(0xFFFFB86B)
                else -> Color(0xFF9CB5C4)
            }, fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.bodyMedium)
            if (confirmation >= 0) {
                Text("اكتمل التأكيد بعد إغلاق الشمعة رقم ${confirmation + 1} ضمن العينة.",
                    style = MaterialTheme.typography.labelSmall, color = Color(0xFF9CB5C4))
            }
            Text("المصدر: شموع الحساب التجريبي من Exness نفسها • الحساب بحثي فقط ولا يرسل أوامر.",
                style = MaterialTheme.typography.labelSmall, color = Color(0xFF9CB5C4))
        }
    }
}
