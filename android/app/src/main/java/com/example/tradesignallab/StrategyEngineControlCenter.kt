package com.example.tradesignallab

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import org.json.JSONArray
import org.json.JSONObject

private val TSL_FRAMES = listOf("1m", "5m", "15m", "30m", "1h", "4h")
private val TSL_MARKETS = listOf("forex", "metals", "indices", "energies", "crypto")
private val TSL_REGIMES = listOf("trend", "range", "transition", "high_volatility")
private val TSL_MARKET_LABELS = mapOf(
    "forex" to "الفوركس", "metals" to "المعادن", "indices" to "المؤشرات",
    "energies" to "الطاقة", "crypto" to "الأصول الرقمية"
)
private val TSL_REGIME_LABELS = mapOf(
    "trend" to "اتجاه", "range" to "عرضي", "transition" to "انتقالي",
    "high_volatility" to "تذبذب مرتفع"
)
private val TSL_STRATEGIES = listOf(
    "ema_directional_efficiency_trend" to "اتجاه المتوسطات",
    "donchian_atr_breakout" to "اختراق القنوات",
    "bollinger_rsi_mean_reversion" to "الارتداد للمتوسط",
    "macd_roc_momentum" to "زخم السوق",
    "volatility_expansion" to "اتساع التذبذب",
    "liquidity_sweep_reversal" to "انعكاس السيولة"
)
private val TSL_ENGINES = listOf(
    "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
    "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m"
)

@Composable
fun StrategyEngineControlCenter(
    strategyConfig: JSONObject?,
    engineConfig: JSONObject?,
    strategyHistory: JSONArray,
    engineHistory: JSONArray,
    busy: Boolean,
    strategyStatus: String,
    engineStatus: String,
    onSaveStrategy: (JSONObject) -> Unit,
    onSaveEngine: (JSONObject) -> Unit,
    onRollbackStrategy: (Int) -> Unit,
    onRollbackEngine: (Int) -> Unit
) {
    var strategyDraft by remember(strategyConfig?.toString()) {
        mutableStateOf(strategyConfig?.let { JSONObject(it.toString()) })
    }
    var engineDraft by remember(engineConfig?.toString()) {
        mutableStateOf(engineConfig?.let { JSONObject(it.toString()) })
    }

    fun updateStrategy(id: String, change: (JSONObject) -> Unit) {
        val current = strategyDraft ?: return
        val updated = JSONObject(current.toString())
        val rows = updated.optJSONObject("strategies") ?: return
        val row = JSONObject(rows.optJSONObject(id)?.toString() ?: return)
        change(row)
        rows.put(id, row)
        strategyDraft = updated
    }
    fun updateStrategyGlobal(key: String, value: Double) {
        val current = strategyDraft ?: return
        val updated = JSONObject(current.toString())
        updated.optJSONObject("global")?.put(key, value)
        strategyDraft = updated
    }
    fun updateEngine(id: String, change: (JSONObject) -> Unit) {
        val current = engineDraft ?: return
        val updated = JSONObject(current.toString())
        val rows = updated.optJSONObject("engines") ?: return
        val row = JSONObject(rows.optJSONObject(id)?.toString() ?: return)
        change(row)
        rows.put(id, row)
        engineDraft = updated
    }
    fun updateEngineGlobal(value: Double) {
        val current = engineDraft ?: return
        val updated = JSONObject(current.toString())
        updated.optJSONObject("global")?.put("maximum_dispersion_pct", value)
        engineDraft = updated
    }
    fun toggleArrayValue(row: JSONObject, key: String, value: String, allowed: List<String>) {
        val current = row.optJSONArray(key) ?: JSONArray()
        val values = (0 until current.length()).map { current.optString(it) }.toMutableSet()
        if (value in values) values.remove(value) else values.add(value)
        if (values.isEmpty()) return
        row.put(key, JSONArray().also { array -> allowed.filter { it in values }.forEach { array.put(it) } })
    }

    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = androidx.compose.ui.graphics.Color(0xFF0B1B2B))) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(11.dp)) {
            Text("مركز التحكم في الاستراتيجيات الست", fontWeight = androidx.compose.ui.text.font.FontWeight.Bold)
            Text("تغيير التفعيل والأوزان والأسواق والظروف والفريمات وحد القوة. الحفظ ينشئ إصدارًا جديدًا قابلًا للتراجع؛ الإعدادات بحثية ولا تفتح صفقات.", style = androidx.compose.material3.MaterialTheme.typography.bodySmall)
            val draft = strategyDraft
            if (draft == null) {
                Text("تعذر تحميل إعدادات الاستراتيجيات. أدخل APP_CONFIG_TOKEN ثم حدّث لوحة الأداء.")
            } else {
                val global = draft.optJSONObject("global") ?: JSONObject()
                Text("حد الاتفاق: ${"%.0f".format(global.optDouble("minimum_agreement", .67) * 100)}%")
                Slider(
                    value = global.optDouble("minimum_agreement", .67).toFloat().coerceIn(.5f, 1f),
                    onValueChange = { updateStrategyGlobal("minimum_agreement", it.toDouble()) },
                    valueRange = .5f..1f
                )
                Text("الحد الأدنى للنقاط الموزونة: ${"%.1f".format(global.optDouble("minimum_weighted_score", 3.0))}")
                Slider(
                    value = global.optDouble("minimum_weighted_score", 3.0).toFloat().coerceIn(1f, 20f),
                    onValueChange = { updateStrategyGlobal("minimum_weighted_score", it.toDouble()) },
                    valueRange = 1f..20f
                )
                TSL_STRATEGIES.forEach { (id, label) ->
                    val row = draft.optJSONObject("strategies")?.optJSONObject(id) ?: JSONObject()
                    HorizontalDivider()
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(label, fontWeight = androidx.compose.ui.text.font.FontWeight.SemiBold)
                            Text(id, style = androidx.compose.material3.MaterialTheme.typography.labelSmall)
                        }
                        Switch(
                            checked = row.optBoolean("enabled", true),
                            onCheckedChange = { enabled -> updateStrategy(id) { it.put("enabled", enabled) }
                            }
                        )
                    }
                    Text("الوزن: ${"%.2f".format(row.optDouble("weight", 1.0))}")
                    Slider(value = row.optDouble("weight", 1.0).toFloat().coerceIn(0f, 5f),
                        onValueChange = { weight -> updateStrategy(id) { it.put("weight", weight.toDouble()) } },
                        valueRange = 0f..5f)
                    Text("أقل قوة للإشارة: ${row.optInt("minimum_strength", 1)}")
                    Slider(value = row.optInt("minimum_strength", 1).toFloat().coerceIn(0f, 5f),
                        onValueChange = { strength -> updateStrategy(id) { it.put("minimum_strength", strength.toInt()) } },
                        valueRange = 0f..5f, steps = 4)
                    Text("الأسواق")
                    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        TSL_MARKETS.forEach { market ->
                            FilterChip(selected = (0 until (row.optJSONArray("markets")?.length() ?: 0)).any { row.optJSONArray("markets")?.optString(it) == market },
                                onClick = { updateStrategy(id) { toggleArrayValue(it, "markets", market, TSL_MARKETS) } },
                                label = { Text(TSL_MARKET_LABELS[market] ?: market) })
                        }
                    }
                    Text("ظروف السوق")
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        TSL_REGIMES.forEach { regime ->
                            FilterChip(selected = (0 until (row.optJSONArray("regimes")?.length() ?: 0)).any { row.optJSONArray("regimes")?.optString(it) == regime },
                                onClick = { updateStrategy(id) { toggleArrayValue(it, "regimes", regime, TSL_REGIMES) } },
                                label = { Text(TSL_REGIME_LABELS[regime] ?: regime) })
                        }
                    }
                    Text("الفريمات")
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        TSL_FRAMES.forEach { frame ->
                            FilterChip(selected = (0 until (row.optJSONArray("timeframes")?.length() ?: 0)).any { row.optJSONArray("timeframes")?.optString(it) == frame },
                                onClick = { updateStrategy(id) { toggleArrayValue(it, "timeframes", frame, TSL_FRAMES) } },
                                label = { Text(frame) })
                        }
                    }
                }
                Button(enabled = !busy, onClick = {
                    val payload = JSONObject()
                        .put("global", JSONObject(draft.optJSONObject("global")?.toString() ?: "{}"))
                        .put("strategies", JSONObject(draft.optJSONObject("strategies")?.toString() ?: "{}"))
                    onSaveStrategy(payload)
                }, modifier = Modifier.fillMaxWidth()) { Text(if (busy) "جارٍ الحفظ…" else "حفظ إعدادات الاستراتيجيات") }
            }
            Text(strategyStatus, style = androidx.compose.material3.MaterialTheme.typography.bodySmall)
            if (strategyHistory.length() > 0) {
                Text("الإصدارات السابقة", fontWeight = androidx.compose.ui.text.font.FontWeight.SemiBold)
                for (i in 0 until minOf(strategyHistory.length(), 5)) {
                    val item = strategyHistory.optJSONObject(i) ?: continue
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text("إصدار ${item.optInt("revision")} • ${item.optString("reason")}", modifier = Modifier.weight(1f),
                            style = androidx.compose.material3.MaterialTheme.typography.labelSmall)
                        TextButton(enabled = !busy, onClick = { onRollbackStrategy(item.optInt("revision")) }) { Text("استعادة") }
                    }
                }
            }
        }
    }

    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = androidx.compose.ui.graphics.Color(0xFF0B1B2B))) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("إعدادات المحركات الثمانية", fontWeight = androidx.compose.ui.text.font.FontWeight.Bold)
            Text("المحركات الثمانية تظل مفعلة كشرط للقرار الكامل. يمكنك ضبط الأوزان وتغطية الفريمات فقط.", style = androidx.compose.material3.MaterialTheme.typography.bodySmall)
            val draftEngines = engineDraft
            if (draftEngines == null) {
                Text("تعذر تحميل إعدادات المحركات.")
            } else {
                val global = draftEngines.optJSONObject("global") ?: JSONObject()
                Text("أقصى تشتت مسموح: ${"%.1f".format(global.optDouble("maximum_dispersion_pct", 2.0))}%")
                Slider(value = global.optDouble("maximum_dispersion_pct", 2.0).toFloat().coerceIn(.1f, 20f),
                    onValueChange = { updateEngineGlobal(it.toDouble()) }, valueRange = .1f..20f)
                TSL_ENGINES.forEach { id ->
                    val row = draftEngines.optJSONObject("engines")?.optJSONObject(id) ?: JSONObject()
                    HorizontalDivider()
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(id, fontWeight = androidx.compose.ui.text.font.FontWeight.SemiBold)
                            Text("مفعّل إجباريًا • بحث فقط", style = androidx.compose.material3.MaterialTheme.typography.labelSmall)
                        }
                        Text("الوزن ${"%.2f".format(row.optDouble("weight", 1.0))}")
                    }
                    Slider(value = row.optDouble("weight", 1.0).toFloat().coerceIn(.1f, 5f),
                        onValueChange = { weight -> updateEngine(id) { it.put("weight", weight.toDouble()).put("enabled", true) } },
                        valueRange = .1f..5f)
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        TSL_FRAMES.forEach { frame ->
                            FilterChip(selected = (0 until (row.optJSONArray("timeframes")?.length() ?: 0)).any { row.optJSONArray("timeframes")?.optString(it) == frame },
                                onClick = { updateEngine(id) { row -> toggleArrayValue(row, "timeframes", frame, TSL_FRAMES); row.put("enabled", true) } },
                                label = { Text(frame) })
                        }
                    }
                }
                Button(enabled = !busy, onClick = {
                    val payload = JSONObject()
                        .put("global", JSONObject(draftEngines.optJSONObject("global")?.toString() ?: "{}"))
                        .put("engines", JSONObject(draftEngines.optJSONObject("engines")?.toString() ?: "{}"))
                    onSaveEngine(payload)
                }, modifier = Modifier.fillMaxWidth()) { Text(if (busy) "جارٍ الحفظ…" else "حفظ إعدادات المحركات") }
            }
            Text(engineStatus, style = androidx.compose.material3.MaterialTheme.typography.bodySmall)
            if (engineHistory.length() > 0) {
                Text("إصدارات المحركات السابقة", fontWeight = androidx.compose.ui.text.font.FontWeight.SemiBold)
                for (i in 0 until minOf(engineHistory.length(), 5)) {
                    val item = engineHistory.optJSONObject(i) ?: continue
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        Text("إصدار ${item.optInt("revision")} • ${item.optString("reason")}", modifier = Modifier.weight(1f),
                            style = androidx.compose.material3.MaterialTheme.typography.labelSmall)
                        TextButton(enabled = !busy, onClick = { onRollbackEngine(item.optInt("revision")) }) { Text("استعادة") }
                    }
                }
            }
        }
    }
}
