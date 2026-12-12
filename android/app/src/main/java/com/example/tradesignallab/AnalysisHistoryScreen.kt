package com.example.tradesignallab

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.json.JSONArray
import org.json.JSONObject

@Composable
fun AnalysisHistoryScreen(
    events: JSONArray,
    loading: Boolean,
    status: String,
    onRefresh: () -> Unit
) {
    var accountFilter by remember { mutableStateOf("all") }
    var typeFilter by remember { mutableStateOf("all") }
    var timeframeFilter by remember { mutableStateOf("all") }
    val rows = remember(events, accountFilter, typeFilter, timeframeFilter) {
        (0 until events.length()).mapNotNull { events.optJSONObject(it) }
            .filter { event ->
                val account = event.optString("account_mode", "system").lowercase()
                val type = event.optString("event_type")
                val payload = event.optJSONObject("payload") ?: JSONObject()
                val timeframe = payload.optString("timeframe").lowercase()
                (accountFilter == "all" || account == accountFilter) &&
                    (typeFilter == "all" || type == typeFilter) &&
                    (timeframeFilter == "all" || timeframe == timeframeFilter)
            }
    }
    val analysisCount = rows.count { it.optString("event_type") == "analysis" }
    val riskCount = rows.count { it.optString("event_type") == "risk_gate" }
    val executionCount = rows.count { it.optString("event_type") == "execution_status" }

    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text("سجل التحليل والفرص", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                Text("أحداث محفوظة على الخادم؛ ليست قائمة صفقات منفذة.", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            OutlinedButton(onClick = onRefresh, enabled = !loading) {
                Text(if (loading) "جارٍ التحديث" else "تحديث")
            }
        }

        Surface(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(18.dp),
            color = Color(0xFF0B1B2B),
            border = BorderStroke(1.dp, Color(0xFF173F55))
        ) {
            Column(modifier = Modifier.padding(13.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(status, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (loading) {
                    Row(horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                        CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                        Text("جارٍ جلب سجل الأحداث...", style = MaterialTheme.typography.labelMedium)
                    }
                }
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                    Metric("تحليلات", analysisCount.toString(), Modifier.weight(1f))
                    Metric("بوابات مخاطر", riskCount.toString(), Modifier.weight(1f))
                    Metric("حالات تنفيذ", executionCount.toString(), Modifier.weight(1f))
                }
            }
        }

        Text("الحساب", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.Bold)
        Row(modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf("all" to "الكل", "system" to "النظام", "demo" to "Demo", "real" to "Real").forEach { (key, label) ->
                FilterChip(selected = accountFilter == key, onClick = { accountFilter = key }, label = { Text(label) })
            }
        }
        Text("نوع الحدث", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.Bold)
        Row(modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf("all" to "الكل", "analysis" to "تحليل", "risk_gate" to "مخاطر", "execution_status" to "تنفيذ").forEach { (key, label) ->
                FilterChip(selected = typeFilter == key, onClick = { typeFilter = key }, label = { Text(label) })
            }
        }
        Text("الإطار الزمني", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.Bold)
        Row(modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf("all" to "كل الأطر", "1m" to "1m", "5m" to "5m", "15m" to "15m", "30m" to "30m", "1h" to "1h", "4h" to "4h").forEach { (key, label) ->
                FilterChip(selected = timeframeFilter == key, onClick = { timeframeFilter = key }, label = { Text(label) })
            }
        }

        if (rows.isEmpty()) {
            Surface(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(18.dp),
                color = Color(0xFF0B1B2B),
                border = BorderStroke(1.dp, Color(0xFF173F55))
            ) {
                Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                    Text(if (loading) "يتم تحميل السجل" else "لا توجد أحداث مطابقة", fontWeight = FontWeight.Bold)
                    Text(
                        if (status.contains("APP_CONFIG_TOKEN")) "يلزم رمز إدارة الخادم لقراءة السجل."
                        else "غيّر مرشح الحساب أو نوع الحدث، أو حدّث السجل لاحقًا.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            }
        } else {
            rows.forEach { event -> EventCard(event) }
        }
        Text(
            "المعروض هو آخر 200 حدث متاح من سجل الخادم. عدم ظهور حدث لا يثبت عدم حدوث تحليل؛ كما أن المرشح أو بوابة المخاطر لا يعنيان تنفيذ صفقة.",
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
    }
}

@Composable
private fun Metric(label: String, value: String, modifier: Modifier = Modifier) {
    Surface(modifier = modifier, shape = RoundedCornerShape(12.dp), color = Color(0xFF102A3A)) {
        Column(modifier = Modifier.padding(9.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(value, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold, color = Color(0xFF62E6B9))
            Text(label, style = MaterialTheme.typography.labelSmall, color = Color(0xFF9CB5C4))
        }
    }
}

@Composable
private fun EventCard(event: JSONObject) {
    val payload = event.optJSONObject("payload") ?: JSONObject()
    val type = event.optString("event_type")
    val account = event.optString("account_mode", "system").uppercase()
    val instrument = payload.optString("instrument").ifBlank { payload.optString("symbol", "—") }
    val timeframe = payload.optString("timeframe", "—")
    val rawDirection = payload.optString("direction", "—").uppercase()
    val direction = when (rawDirection) {
        "BUY", "CALL" -> "شراء"
        "SELL", "PUT" -> "بيع"
        "WAIT" -> "انتظار"
        else -> rawDirection
    }
    val decision = payload.optString("decision", "—")
    val quality = payload.optString("quality", "—")
    val reason = payload.optString("reason").ifBlank {
        payload.optString("status").ifBlank { payload.optString("diagnostic_summary") }
    }
    val eventLabel = when (type) {
        "analysis" -> "تحليل"
        "risk_gate" -> "بوابة مخاطر"
        "execution_status" -> "حالة تنفيذ"
        else -> type
    }
    val occurredAt = event.optString("occurred_at").replace("T", " ").let {
        if (it.length > 19) it.take(19) else it
    }
    val isRejected = type == "risk_gate" || quality.equals("rejected", true) ||
        direction == "انتظار" || decision.contains("reject", true) || decision == "WAIT"
    val accent = if (isRejected) Color(0xFFFFB86B) else Color(0xFF62E6B9)

    Card(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(17.dp),
        colors = CardDefaults.cardColors(containerColor = Color(0xFF0B1B2B)),
        border = BorderStroke(1.dp, Color(0xFF173F55))
    ) {
        Column(modifier = Modifier.padding(13.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("$eventLabel • $account", fontWeight = FontWeight.Bold, color = accent)
                Text(occurredAt, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Text(if (instrument == "—") "حدث عام" else "$instrument • $timeframe",
                style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Text("الاتجاه: $direction", style = MaterialTheme.typography.bodySmall)
                if (payload.has("score")) Text("القوة: ${payload.optInt("score")}", style = MaterialTheme.typography.bodySmall)
                if (quality != "—") Text("الجودة: $quality", style = MaterialTheme.typography.bodySmall)
            }
            if (decision != "—") Text("القرار: $decision", style = MaterialTheme.typography.bodySmall)
            if (reason.isNotBlank()) Text(reason, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            val source = payload.optString("source")
            if (source.isNotBlank()) {
                Text(
                    "$source • بيانات مباشرة: ${if (payload.has("data_is_live")) if (payload.optBoolean("data_is_live")) "نعم" else "لا" else "غير محدد"}",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        }
    }
}
