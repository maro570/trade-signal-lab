package com.example.tradesignallab

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.ui.Modifier
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

@Composable
internal fun HistorySyncControlsCard(
    demoStatus: String,
    realStatus: String,
    demoBusy: Boolean,
    realBusy: Boolean,
    enabled: Boolean,
    onSyncDemo: () -> Unit,
    onSyncReal: () -> Unit,
) {
    Surface(
        shape = RoundedCornerShape(20.dp),
        color = Color(0xFF0B1B2B),
        border = BorderStroke(1.dp, Color(0xFF6A5830)),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text("الأداء المالي للحسابات", fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                Text("قيد التحقق", color = Color(0xFFFFC36B), style = MaterialTheme.typography.labelMedium)
            }
            Text(
                "صافي الربح ونسبة الفوز ومنحنى الرصيد غير معروضة حاليًا؛ سجل الإغلاق وحده لا يكفي لإثبات صافي النتيجة.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
            Text(
                "يلزم التحقق من العمولة والرسوم والسواب وعملة الحساب ومطابقة كل إغلاق بصفقته. يظل التجريبي والحقيقي منفصلين، ولا تُستخدم أرقام تقديرية.",
                style = MaterialTheme.typography.labelSmall,
                color = Color(0xFFB8C9D8)
            )
            Text("حالة الحساب التجريبي: $demoStatus", style = MaterialTheme.typography.labelSmall, color = Color(0xFF9CB5C4))
            Text("حالة الحساب الحقيقي: $realStatus", style = MaterialTheme.typography.labelSmall, color = Color(0xFF9CB5C4))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(
                    onClick = onSyncDemo,
                    enabled = enabled && !demoBusy && !realBusy,
                    modifier = Modifier.weight(1f)
                ) {
                    if (demoBusy) CircularProgressIndicator(Modifier.size(15.dp), strokeWidth = 2.dp)
                    else Text("مزامنة الحساب التجريبي")
                }
                OutlinedButton(
                    onClick = onSyncReal,
                    enabled = enabled && !realBusy && !demoBusy,
                    modifier = Modifier.weight(1f)
                ) {
                    if (realBusy) CircularProgressIndicator(Modifier.size(15.dp), strokeWidth = 2.dp)
                    else Text("مزامنة الحساب الحقيقي • قراءة فقط")
                }
            }
        }
    }
}
