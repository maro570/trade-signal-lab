package com.example.tradesignallab

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.json.JSONArray
import org.json.JSONObject

private data class StrategyChoice(val id: String, val title: String, val description: String)

private val strategyChoices = listOf(
    StrategyChoice("bollinger_rsi_mean_reversion", "الارتداد للمتوسط", "بولنجر + RSI"),
    StrategyChoice("donchian_atr_breakout", "اختراق القنوات", "Donchian + ATR"),
    StrategyChoice("ema_directional_efficiency_trend", "اتجاه المتوسطات", "EMA + كفاءة الاتجاه"),
    StrategyChoice("liquidity_sweep_reversal", "انعكاس السيولة", "Liquidity sweep"),
    StrategyChoice("macd_roc_momentum", "زخم السوق", "MACD + ROC"),
    StrategyChoice("volatility_expansion", "اتساع التذبذب", "Volatility expansion")
)

private val strategyMarkets = listOf("forex" to "فوركس", "metals" to "معادن", "indices" to "مؤشرات", "energies" to "طاقة", "crypto" to "عملات رقمية")
private val strategyRegimes = listOf("trend" to "اتجاه", "range" to "عرضي", "transition" to "انتقالي", "high_volatility" to "تذبذب مرتفع")
private val strategyFrames = listOf("1m", "5m", "15m", "30m", "1h", "4h")

@Composable
internal fun StrategyCenterDialog(
    config: JSONObject?,
    history: JSONArray,
    busy: Boolean,
    status: String,
    onDismiss: () -> Unit,
    onRefresh: () -> Unit,
    onSave: (JSONObject) -> Unit,
    onRollback: (Int) -> Unit
) {
    var draft by remember(config?.toString()) {
        mutableStateOf(config?.let { JSONObject(it.toString()) }
            ?: JSONObject().put("global", JSONObject().put("minimum_agreement", 0.67).put("minimum_weighted_score", 3.0))
                .put("strategies", JSONObject()))
    }
    val ready = config?.optJSONObject("strategies") != null
    val global = draft.optJSONObject("global") ?: JSONObject()

    fun updateGlobal(key: String, value: Double) {
        val next = JSONObject(draft.toString())
        next.getJSONObject("global").put(key, value)
        draft = next
    }

    fun updateStrategy(id: String, field: String, value: Any) {
        val next = JSONObject(draft.toString())
        next.getJSONObject("strategies").getJSONObject(id).put(field, value)
        draft = next
    }

    fun toggleArray(id: String, field: String, value: String) {
        val current = draft.getJSONObject("strategies").getJSONObject(id).optJSONArray(field) ?: JSONArray()
        val values = (0 until current.length()).map { current.optString(it) }.toMutableList()
        if (value in values) {
            if (values.size > 1) values.remove(value)
        } else values.add(value)
        updateStrategy(id, field, JSONArray(values))
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text("مركز الاستراتيجيات", fontWeight = FontWeight.ExtraBold)
                Text("تحكم مستقل في التفعيل والأوزان والأسواق والفريمات وشروط السوق",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        },
        text = {
            Column(
                Modifier.fillMaxWidth().heightIn(max = 590.dp).verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Surface(shape = RoundedCornerShape(14.dp), color = Color(0xFF0D2B2A), modifier = Modifier.weight(1f)) {
                        Column(Modifier.padding(10.dp)) {
                            Text("المراجعة الحالية", style = MaterialTheme.typography.labelSmall, color = Color(0xFFA9BECE))
                            Text(config?.optInt("revision", 0)?.toString() ?: "—", color = Color(0xFF55E7B5), fontWeight = FontWeight.Bold)
                        }
                    }
                    Surface(shape = RoundedCornerShape(14.dp), color = Color(0xFF142840), modifier = Modifier.weight(1f)) {
                        Column(Modifier.padding(10.dp)) {
                            Text("نطاق التحكم", style = MaterialTheme.typography.labelSmall, color = Color(0xFFA9BECE))
                            Text("بحثي فقط • لا ينفذ صفقات", style = MaterialTheme.typography.labelMedium, color = Color(0xFFD2DFEC))
                        }
                    }
                }
                Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                    Text("شروط الاتفاق العامة", fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                    TextButton(onClick = onRefresh, enabled = !busy) { Text("إعادة تحميل") }
                }
                Text("الحد الأدنى لاتفاق الاستراتيجيات: ${"%.0f".format(global.optDouble("minimum_agreement", 0.67) * 100)}%",
                    style = MaterialTheme.typography.bodySmall)
                Slider(
                    value = global.optDouble("minimum_agreement", 0.67).toFloat().coerceIn(0.5f, 1f),
                    onValueChange = { updateGlobal("minimum_agreement", it.toDouble()) },
                    valueRange = 0.5f..1f, steps = 9, enabled = ready && !busy
                )
                Text("الحد الأدنى للنقاط الموزونة: ${"%.1f".format(global.optDouble("minimum_weighted_score", 3.0))}",
                    style = MaterialTheme.typography.bodySmall)
                Slider(
                    value = global.optDouble("minimum_weighted_score", 3.0).toFloat().coerceIn(1f, 20f),
                    onValueChange = { updateGlobal("minimum_weighted_score", it.toDouble()) },
                    valueRange = 1f..20f, steps = 18, enabled = ready && !busy
                )
                HorizontalDivider()
                Text("الاستراتيجيات الست", fontWeight = FontWeight.Bold)
                if (!ready) {
                    Text("إعدادات الاستراتيجيات لم تصل من الخادم بعد. اضغط إعادة تحميل بعد توفر رمز إدارة الخادم.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                } else {
                    strategyChoices.forEach { choice ->
                        val item = draft.getJSONObject("strategies").getJSONObject(choice.id)
                        val enabled = item.optBoolean("enabled", true)
                        val weight = item.optDouble("weight", 1.0).toFloat().coerceIn(0f, 5f)
                        val strength = item.optInt("minimum_strength", 1).toFloat().coerceIn(0f, 5f)
                        Surface(
                            shape = RoundedCornerShape(18.dp),
                            color = Color(0xFF0B1B2B),
                            border = androidx.compose.foundation.BorderStroke(1.dp, if (enabled) Color(0xFF24624F) else Color(0xFF34506C)),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                        Text(choice.title, fontWeight = FontWeight.Bold)
                                        Text(choice.description, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                    Switch(checked = enabled, onCheckedChange = { updateStrategy(choice.id, "enabled", it) }, enabled = !busy)
                                }
                                Text("وزن الاستراتيجية: ${"%.1f".format(weight)} / 5", style = MaterialTheme.typography.bodySmall)
                                Slider(value = weight, onValueChange = { updateStrategy(choice.id, "weight", it.toDouble()) },
                                    valueRange = 0f..5f, steps = 9, enabled = enabled && !busy)
                                Text("أقل قوة للإشارة: ${strength.toInt()} / 5", style = MaterialTheme.typography.bodySmall)
                                Slider(value = strength, onValueChange = { updateStrategy(choice.id, "minimum_strength", it.toInt()) },
                                    valueRange = 0f..5f, steps = 4, enabled = enabled && !busy)
                                Text("الأسواق", style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold)
                                val markets = item.optJSONArray("markets") ?: JSONArray()
                                FlowRow(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                    strategyMarkets.forEach { (key, label) ->
                                        FilterChip(selected = (0 until markets.length()).any { markets.optString(it) == key },
                                            onClick = { toggleArray(choice.id, "markets", key) }, enabled = enabled && !busy,
                                            label = { Text(label) })
                                    }
                                }
                                Text("ظروف السوق", style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold)
                                val regimes = item.optJSONArray("regimes") ?: JSONArray()
                                FlowRow(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                    strategyRegimes.forEach { (key, label) ->
                                        FilterChip(selected = (0 until regimes.length()).any { regimes.optString(it) == key },
                                            onClick = { toggleArray(choice.id, "regimes", key) }, enabled = enabled && !busy,
                                            label = { Text(label) })
                                    }
                                }
                                Text("الأطر الزمنية", style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold)
                                val frames = item.optJSONArray("timeframes") ?: JSONArray()
                                FlowRow(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                    strategyFrames.forEach { frame ->
                                        FilterChip(selected = (0 until frames.length()).any { frames.optString(it) == frame },
                                            onClick = { toggleArray(choice.id, "timeframes", frame) }, enabled = enabled && !busy,
                                            label = { Text(frame) })
                                    }
                                }
                            }
                        }
                    }
                }
                HorizontalDivider()
                Text("سجل الإعدادات السابقة", fontWeight = FontWeight.Bold)
                if (history.length() == 0) {
                    Text("لا توجد مراجعات سابقة محمّلة.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                } else {
                    for (index in 0 until minOf(history.length(), 8)) {
                        val row = history.optJSONObject(index) ?: continue
                        Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text("مراجعة ${row.optInt("revision")}", fontWeight = FontWeight.SemiBold)
                                Text(row.optString("reason"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            TextButton(enabled = !busy && row.optInt("revision") != config?.optInt("revision", 0),
                                onClick = { onRollback(row.optInt("revision")) }) { Text("استعادة") }
                        }
                    }
                }
                Text(status, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                Text("حفظ الإعدادات ينشئ إصدارًا جديدًا قابلًا للتراجع. كل القيم تخضع لتحقق الخادم، ولا تمنح أي صلاحية تنفيذ Real.",
                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        },
        confirmButton = {
            Button(enabled = ready && !busy, onClick = {
                onSave(JSONObject().put("global", JSONObject(draft.getJSONObject("global").toString()))
                    .put("strategies", JSONObject(draft.getJSONObject("strategies").toString())))
            }) { Text(if (busy) "جارٍ الحفظ..." else "حفظ إعدادات الاستراتيجيات") }
        },
        dismissButton = { TextButton(onClick = onDismiss, enabled = !busy) { Text("إغلاق") } }
    )
}
