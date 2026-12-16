package com.example.tradesignallab.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.Bolt
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.QueryStats
import androidx.compose.material.icons.filled.Send
import androidx.compose.material.icons.filled.ShowChart
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.json.JSONArray
import org.json.JSONObject

private fun JSONObject?.array(key: String): JSONArray? = this?.optJSONArray(key)

private fun JSONArray?.objects(): List<JSONObject> =
    (0 until (this?.length() ?: 0)).mapNotNull { this?.optJSONObject(it) }

private fun directionLabel(direction: String?): String = when (direction?.uppercase()) {
    "BUY" -> "شراء"
    "SELL" -> "بيع"
    else -> direction.orEmpty().ifBlank { TslValue.Missing }
}

private fun directionArrow(direction: String?): String = when (direction?.uppercase()) {
    "BUY" -> "↑"
    "SELL" -> "↓"
    else -> ""
}

private fun directionColor(direction: String?): Color = when (direction?.uppercase()) {
    "BUY" -> TslColors.Accent
    "SELL" -> TslColors.Danger
    else -> TslColors.TextSecondary
}

@Composable
fun TslHomeScreen(
    accountMode: String,
    currency: String?,
    snapshot: JSONObject?,
    lastUpdate: String,
    monitorLine: String,
    monitorHealthy: Boolean,
    candidate: JSONObject?,
    candidateNotice: String,
    candidateBusy: Boolean,
    readinessConfirmed: Int?,
    readinessTotal: Int?,
    bestSignal: JSONObject?,
    bestSignalNote: String,
    todayPnl: String?,
    tradesCount: Int?,
    chatUnread: Int,
    sleepNote: String,
    onApprove: () -> Unit,
    onReject: () -> Unit,
    onOpenTrades: () -> Unit,
    onOpenPerformance: () -> Unit,
    onOpenChat: () -> Unit,
    onOpenAlerts: () -> Unit,
    armed: Boolean,
    armedKnown: Boolean,
    controlBusy: Boolean,
    controlNote: String,
    onSelectMode: (String) -> Unit,
    onToggleMonitoring: () -> Unit,
    onManageTrading: () -> Unit,
) {
    Column(
        Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        TslCard {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Top) {
                Column(horizontalAlignment = Alignment.End, modifier = Modifier.weight(1f)) {
                    TslLabel("الرصيد")
                    Row(verticalAlignment = Alignment.Bottom) {
                        Text(
                            TslValue.orMissing(snapshot?.optString("equity")),
                            color = TslColors.TextPrimary,
                            fontSize = 26.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(currency?.takeIf { it.isNotBlank() } ?: "", color = TslColors.TextSecondary, fontSize = 12.sp)
                    }
                }
                Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.weight(1f)) {
                    TslLabel("هامش حر")
                    Text(
                        TslValue.orMissing(snapshot?.optString("free_margin")),
                        color = TslColors.TextPrimary,
                        fontSize = 17.sp,
                        fontWeight = FontWeight.Bold,
                    )
                }
                Column(horizontalAlignment = Alignment.Start, modifier = Modifier.weight(1f)) {
                    TslLabel("آخر تحديث")
                    Text(lastUpdate.ifBlank { TslValue.Missing }, color = TslColors.TextSecondary, fontSize = 12.sp)
                }
            }
        }

        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Box(
                Modifier.size(8.dp).background(
                    if (monitorHealthy) TslColors.Accent else TslColors.Danger,
                    RoundedCornerShape(50),
                )
            )
            Spacer(Modifier.width(8.dp))
            Text(monitorLine, color = TslColors.TextPrimary, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
        }

        TslCard {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TslCardTitle("التشغيل والحساب")
                Spacer(Modifier.weight(1f))
                when {
                    !armedKnown -> TslPill("مش معروف", TslColors.TextMuted)
                    armed -> TslPill("المراقبة شغالة", TslColors.Accent, filled = true)
                    else -> TslPill("المراقبة متوقفة", TslColors.Warn)
                }
            }
            TslSpacer(10)
            TslModeSwitch(
                selected = accountMode,
                demoEnabled = !controlBusy,
                realEnabled = !controlBusy,
                onSelect = onSelectMode,
            )
            TslSpacer(10)
            if (armed) {
                TslPrimaryButton("إدارة التداول", enabled = !controlBusy, onClick = onManageTrading)
                TslSpacer(8)
                TslOutlineButton("إيقاف المراقبة", enabled = !controlBusy, onClick = onToggleMonitoring)
            } else {
                TslPrimaryButton(
                    if (controlBusy) "جارٍ التنفيذ…" else "تشغيل المراقبة",
                    enabled = !controlBusy,
                    onClick = onToggleMonitoring,
                )
            }
            TslSpacer(6)
            TslLabel("التشغيل بيفتح شاشة التأكيد وفحوص الجاهزية قبل أي صفقة.")
            if (controlNote.isNotBlank()) {
                TslSpacer(6)
                TslBody(controlNote, color = TslColors.Warn)
            }
        }

        if (candidate != null) {
            TslCard(borderColor = TslColors.Warn.copy(alpha = 0.45f)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        "صفقة مستنية موافقتك",
                        color = TslColors.Warn,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier.weight(1f),
                    )
                    TslPill(expiryLabel(candidate), TslColors.Warn, filled = true)
                }
                TslSpacer(8)
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        "${directionArrow(candidate.optString("direction"))} ${directionLabel(candidate.optString("direction"))}",
                        color = directionColor(candidate.optString("direction")),
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Spacer(Modifier.weight(1f))
                    Text(
                        candidate.optString("instrument").ifBlank { TslValue.Missing },
                        color = TslColors.TextPrimary,
                        fontSize = 22.sp,
                        fontWeight = FontWeight.Bold,
                    )
                }
                TslSpacer(10)
                TslInset {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        TslStat("الحجم", TslValue.figure(candidate, "volume"))
                        TslStat("الدخول", TslValue.figure(candidate, "entry"), alignment = Alignment.CenterHorizontally)
                        TslStat("وقف", TslValue.figure(candidate, "stop_loss"), alignment = Alignment.CenterHorizontally)
                        TslStat("هدف", TslValue.figure(candidate, "take_profit"), alignment = Alignment.End)
                    }
                }
                TslSpacer(10)
                TslBody(candidateReason(candidate), color = TslColors.TextSecondary)
                if (candidateNotice.isNotBlank()) {
                    TslSpacer(6)
                    TslBody(candidateNotice, color = TslColors.Warn)
                }
                TslSpacer(12)
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    TslOutlineButton("رفض", modifier = Modifier.weight(1f), enabled = !candidateBusy, onClick = onReject)
                    TslPrimaryButton(
                        if (candidateBusy) "جارٍ التنفيذ…" else "موافقة",
                        modifier = Modifier.weight(1f),
                        enabled = !candidateBusy,
                        onClick = onApprove,
                    )
                }
            }
        } else if (candidateNotice.isNotBlank()) {
            TslBanner("مفيش صفقة مستنية موافقتك", candidateNotice, TslColors.Info)
        }

        TslCard {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text("الجاهزية", color = TslColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.weight(1f))
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                    val total = readinessTotal ?: 0
                    val confirmed = readinessConfirmed ?: 0
                    if (total > 0) {
                        repeat(total) { index ->
                            Box(
                                Modifier.size(9.dp).background(
                                    if (index < confirmed) TslColors.Accent else TslColors.Border,
                                    RoundedCornerShape(50),
                                )
                            )
                        }
                        Spacer(Modifier.width(6.dp))
                        Text(
                            "$confirmed/$total",
                            color = TslColors.TextSecondary,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                        )
                    } else {
                        Text(TslValue.Missing, color = TslColors.TextMuted, fontSize = 12.sp)
                    }
                }
            }
        }

        if (bestSignal != null) {
            TslCard {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    TslPill(bestSignal.optString("timeframe").ifBlank { TslValue.Missing }, TslColors.TextSecondary)
                    Spacer(Modifier.width(8.dp))
                    Text(
                        "${directionLabel(bestSignal.optString("direction"))} ${directionArrow(bestSignal.optString("direction"))}",
                        color = directionColor(bestSignal.optString("direction")),
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Spacer(Modifier.weight(1f))
                    Text(
                        bestSignal.optString("instrument").ifBlank { TslValue.Missing },
                        color = TslColors.TextPrimary,
                        fontSize = 19.sp,
                        fontWeight = FontWeight.Bold,
                    )
                }
                TslSpacer(6)
                TslBody(bestSignalNote)
            }
        }

        TslCard {
            TslChevronRow(
                "الأداء",
                TslValue.orMissing(todayPnl),
                Icons.Filled.QueryStats,
                valueColor = signedMoneyColor(todayPnl),
                onClick = onOpenPerformance,
            )
            TslDivider()
            TslChevronRow(
                "سجل التنفيذ",
                tradesCount?.let { "$it عمليات" } ?: TslValue.Missing,
                Icons.Filled.ShowChart,
                onClick = onOpenTrades,
            )
            TslDivider()
            TslChevronRow(
                "محادثة الذكاء",
                if (chatUnread > 0) "$chatUnread رسالة جديدة" else "مفيش رسائل جديدة",
                Icons.Filled.Notifications,
                onClick = onOpenChat,
            )
        }

        TextButtonRow("كل التنبيهات", onOpenAlerts)
        TslFootnote(sleepNote)
    }
}

@Composable
private fun TextButtonRow(label: String, onClick: () -> Unit) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(14.dp),
        color = Color.Transparent,
        onClick = onClick,
    ) {
        Text(
            label,
            modifier = Modifier.fillMaxWidth().padding(vertical = 10.dp),
            color = TslColors.TextSecondary,
            fontSize = 12.sp,
            textAlign = TextAlign.Center,
        )
    }
}

private fun expiryLabel(candidate: JSONObject): String {
    val expiresAt = candidate.optLong("expires_at", 0L)
    if (expiresAt <= 0L) return "بلا وقت"
    val remaining = expiresAt - System.currentTimeMillis() / 1000L
    if (remaining <= 0L) return "اتأخر"
    val minutes = remaining / 60
    val seconds = remaining % 60
    return if (minutes > 0) "ينتهي بعد $minutes:$seconds" else "ينتهي بعد $seconds ثانية"
}

private fun candidateReason(candidate: JSONObject): String {
    val votes = candidate.optJSONObject("strategy_votes")
    val buy = votes?.optInt("BUY", 0) ?: 0
    val sell = votes?.optInt("SELL", 0) ?: 0
    val ratio = candidate.optDouble("strategy_agreement_ratio", Double.NaN)
    val parts = mutableListOf<String>()
    if (buy + sell > 0) parts += "$buy شراء و$sell بيع من عائلات الاستراتيجيات"
    if (!ratio.isNaN()) parts += "اتفاق ${"%.2f".format(ratio)}"
    val reference = candidate.optString("reference_price").takeIf { it.isNotBlank() }
    if (reference != null) parts += "سعر المرجع $reference"
    return if (parts.isEmpty()) "الإشارة من الخادم؛ مفيش تفاصيل إضافية اتقرأت." else parts.joinToString(" · ")
}

@Composable
fun TslTradesScreen(
    accountMode: String,
    snapshot: JSONObject?,
    pendingCount: Int,
    openPositions: List<JSONObject>,
    closedItems: List<JSONObject>,
    historyItems: List<JSONObject>,
    staleBanner: String?,
    summary: JSONObject?,
    summaryNote: String,
    lastSync: String,
    onOpenSettings: () -> Unit,
) {
    var tab by androidx.compose.runtime.remember { androidx.compose.runtime.mutableIntStateOf(1) }
    Column(Modifier.fillMaxWidth()) {
        TslSectionTabs(
            tabs = listOf(
                "بانتظار الموافقة" to pendingCount.takeIf { it > 0 },
                "مفتوحة" to openPositions.size,
                "مغلقة" to closedItems.size,
                "السجل" to null,
            ),
            selectedIndex = tab,
            onSelect = { tab = it },
        )
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            staleBanner?.let { TslBanner("تعذر تحديث الأسعار · إعادة المحاولة", it, TslColors.Warn) }

            when (tab) {
                0 -> if (pendingCount == 0) {
                    TslEmptyCard("مفيش صفقات مستنية موافقتك", "لما الخادم يلاقي إشارة كاملة ومطابقة للحدود، هتظهر هنا قبل أي تنفيذ.")
                } else {
                    TslBody("الصفقات المستنية موافقتك ظاهرة في الرئيسية عشان تقرر بسرعة.")
                }
                1 -> if (openPositions.isEmpty()) {
                    TslEmptyCard(
                        "مفيش صفقات مفتوحة",
                        "الحساب ${accountModeLabel(accountMode)} مش عليه صفقات مفتوحة دلوقتي، أو الخادم لسه مابلّغش.",
                        action = { TslOutlineButton("افتح الإعدادات", onClick = onOpenSettings) },
                    )
                } else {
                    openPositions.forEach { position -> OpenPositionCard(position, accountMode) }
                }
                2 -> if (closedItems.isEmpty()) {
                    TslEmptyCard("مفيش صفقات مغلقة", "الصفقات المغلقة تظهر بعد مطابقة سجل الوسيط.")
                } else {
                    SummaryStrip(summary, summaryNote, lastSync)
                    closedItems.forEach { item -> ClosedTradeCard(item) }
                }
                else -> if (historyItems.isEmpty()) {
                    TslEmptyCard("السجل لسه متملاش", "سجل Exness التاريخي بيتزامن مع الخادم؛ مفيش عمليات محفوظة للفترة دي.")
                } else {
                    TslBody("سجل الوسيط: ${historyItems.size} عملية محفوظة على الخادم.")
                    historyItems.take(30).forEach { item -> ClosedTradeCard(item) }
                }
            }

            if (snapshot != null) {
                TslCard {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        TslStat("الهامش الحر", TslValue.money(snapshot.optString("free_margin"), snapshot.optString("currency")))
                        TslStat("الهامش المستخدم", TslValue.money(snapshot.optString("used_margin"), snapshot.optString("currency")), alignment = Alignment.CenterHorizontally)
                        TslStat("العائد", TslValue.money(snapshot.optString("equity"), snapshot.optString("currency")), alignment = Alignment.End, valueColor = TslColors.Accent)
                    }
                    TslSpacer(8)
                    TslLabel("دي كل الصفقات المفتوحة على الحساب · الأسعار من الوسيط")
                }
            }
        }
    }
}

@Composable
private fun SummaryStrip(summary: JSONObject?, note: String, lastSync: String) {
    TslCard {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            TslStat("صافي اليوم", TslValue.orMissing(summary?.optString("net_pnl")), valueColor = signedMoneyColor(summary?.optString("net_pnl")))
            TslStat("صفقات", TslValue.orMissing(summary?.optString("trades")), alignment = Alignment.CenterHorizontally)
            TslStat("معدل الفوز", TslValue.orMissing(summary?.optString("win_rate")), alignment = Alignment.CenterHorizontally)
            TslStat("آخر مزامنة", lastSync.ifBlank { TslValue.Missing }, alignment = Alignment.End)
        }
        TslSpacer(8)
        TslLabel(note)
    }
}

@Composable
private fun OpenPositionCard(position: JSONObject, accountMode: String) {
    TslCard {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TslPill(accountModeLabel(accountMode), accountModeColor(accountMode), filled = true)
            Spacer(Modifier.width(8.dp))
            Text(
                "${directionLabel(position.optString("direction"))} ${directionArrow(position.optString("direction"))}",
                color = directionColor(position.optString("direction")),
                fontSize = 13.sp,
                fontWeight = FontWeight.Bold,
            )
            Spacer(Modifier.weight(1f))
            Text(
                position.optString("instrument").ifBlank { TslValue.Missing },
                color = TslColors.TextPrimary,
                fontSize = 19.sp,
                fontWeight = FontWeight.Bold,
            )
        }
        TslSpacer(10)
        TslInset {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                TslStat("الحجم", TslValue.figure(position, "volume"))
                TslStat("الدخول", TslValue.figure(position, "open_price"), alignment = Alignment.CenterHorizontally)
                TslStat("العمولة", TslValue.figure(position, "commission"), alignment = Alignment.CenterHorizontally)
                TslStat("السواب", TslValue.figure(position, "swap"), alignment = Alignment.End)
            }
        }
        TslSpacer(8)
        TslLabel("#${position.optString("position_id").ifBlank { TslValue.Missing }}")
    }
}

@Composable
private fun ClosedTradeCard(item: JSONObject) {
    val pnl = item.optString("pnl").ifBlank { item.optString("profit") }
    TslCard {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(
                TslValue.orMissing(pnl),
                color = signedMoneyColor(pnl),
                fontSize = 19.sp,
                fontWeight = FontWeight.Bold,
            )
            Spacer(Modifier.weight(1f))
            Text(
                item.optString("instrument").ifBlank { TslValue.Missing },
                color = TslColors.TextPrimary,
                fontSize = 17.sp,
                fontWeight = FontWeight.Bold,
            )
            Spacer(Modifier.width(8.dp))
            Text(
                "${directionArrow(item.optString("direction"))} ${directionLabel(item.optString("direction"))}",
                color = directionColor(item.optString("direction")),
                fontSize = 12.sp,
            )
        }
        TslSpacer(8)
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            TslLabel("عمولة ${TslValue.figure(item, "commission")}")
            TslLabel("سواب ${TslValue.figure(item, "swap")}")
            TslLabel(item.optString("source").ifBlank { "المصدر: الخادم" })
        }
    }
}

@Composable
fun TslAnalysisScreen(
    accountMode: String,
    demoAvailable: Boolean,
    realAvailable: Boolean,
    analysis: JSONObject?,
    analysisNote: String,
    performance: JSONObject?,
    performanceNote: String,
    strategyFamilies: List<JSONObject>,
    engines: List<JSONObject>,
    onSelectMode: (String) -> Unit,
    onOpenChat: () -> Unit,
    startOnPerformance: Boolean = false,
) {
    var tab by androidx.compose.runtime.remember {
        androidx.compose.runtime.mutableIntStateOf(if (startOnPerformance) 1 else 0)
    }
    Column(Modifier.fillMaxWidth()) {
        TslSectionTabs(
            tabs = listOf("التحليل" to null, "أداء المحركات" to null),
            selectedIndex = tab,
            onSelect = { tab = it },
        )
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (tab == 0) {
                AnalysisTab(analysis, analysisNote, onOpenChat)
            } else {
                PerformanceTab(
                    accountMode = accountMode,
                    demoAvailable = demoAvailable,
                    realAvailable = realAvailable,
                    performance = performance,
                    performanceNote = performanceNote,
                    strategyFamilies = strategyFamilies,
                    engines = engines,
                    onSelectMode = onSelectMode,
                )
            }
        }
    }
}

@Composable
private fun AnalysisTab(analysis: JSONObject?, note: String, onOpenChat: () -> Unit) {
    if (analysis == null) {
        TslEmptyCard(
            "مفيش تحليل محفوظ لسه",
            note.ifBlank { "لما الخادم ينشر تحليل بإشارة كاملة، التفاصيل تظهر هنا." },
            action = { TslOutlineButton("اسأل المحادثة", onClick = onOpenChat) },
        )
        return
    }
    TslCard {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TslPill(analysis.optString("timeframe").ifBlank { TslValue.Missing }, TslColors.TextSecondary)
            Spacer(Modifier.width(8.dp))
            Text(
                "${directionLabel(analysis.optString("direction"))} ${directionArrow(analysis.optString("direction"))}",
                color = directionColor(analysis.optString("direction")),
                fontSize = 13.sp,
                fontWeight = FontWeight.Bold,
            )
            Spacer(Modifier.weight(1f))
            Text(
                analysis.optString("instrument").ifBlank { TslValue.Missing },
                color = TslColors.TextPrimary,
                fontSize = 21.sp,
                fontWeight = FontWeight.Bold,
            )
        }
        TslSpacer(8)
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TslStat("الثقة", TslValue.figure(analysis, "confidence"))
            Spacer(Modifier.weight(1f))
            TslBody("${analysis.optString("engines_reported").ifBlank { TslValue.Missing }} محرك · ${analysis.optString("families_agreed").ifBlank { TslValue.Missing }} عائلة")
        }
        TslSpacer(10)
        TslDivider()
        TslSpacer(10)
        TslLabel("ليه؟")
        (analysis.array("reasons").objects()).ifEmpty {
            listOf(JSONObject().put("text", analysis.optString("reason")))
        }.forEach { row ->
            val text = row.optString("text").ifBlank { row.optString("reason") }
            if (text.isNotBlank()) TslBullet(text)
        }
        TslSpacer(10)
        TslLabel("بيتغلق لو")
        (analysis.array("invalidations").objects()).forEach { row ->
            val text = row.optString("text")
            if (text.isNotBlank()) TslBullet(text, TslColors.Warn)
        }
        TslSpacer(8)
        TslLabel("التحليل مش توصية تنفيذ · التنفيذ يحتاج موافقتك")
    }
    TslCard {
        TslCardTitle("الأدلة وعمرها")
        TslSpacer(10)
        AnalysisEvidenceRow("سعر الوسيط", TslValue.figure(analysis, "broker_price"), analysis.optString("price_age_note"))
        TslDivider()
        AnalysisEvidenceRow("شموع", TslValue.figure(analysis, "candles"), analysis.optString("candle_age_note"))
        TslDivider()
        AnalysisEvidenceRow("مؤشرات", TslValue.figure(analysis, "indicators"), analysis.optString("indicators_note"))
        TslDivider()
        AnalysisEvidenceRow("السبريد والعمق", TslValue.orMissing(analysis.optString("spread")), "مش راجعين من الوسيط")
    }
}

@Composable
private fun AnalysisEvidenceRow(label: String, value: String, note: String?) {
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f), horizontalAlignment = Alignment.End) {
            Text(label, color = TslColors.TextSecondary, fontSize = 12.sp)
            if (!note.isNullOrBlank()) Text(note, color = TslColors.TextMuted, fontSize = 11.sp)
        }
        Spacer(Modifier.width(10.dp))
        Text(value, color = TslColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.Bold)
    }
}

@Composable
private fun PerformanceTab(
    accountMode: String,
    demoAvailable: Boolean,
    realAvailable: Boolean,
    performance: JSONObject?,
    performanceNote: String,
    strategyFamilies: List<JSONObject>,
    engines: List<JSONObject>,
    onSelectMode: (String) -> Unit,
) {
    var expanded by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(false) }
    TslModeSwitch(selected = accountMode, demoEnabled = demoAvailable, realEnabled = realAvailable, onSelect = onSelectMode)
    TslCard {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            TslStat("صفقات مغلقة", TslValue.orMissing(performance?.optString("closed_trades")))
            TslStat("معدل الفوز", TslValue.orMissing(performance?.optString("win_rate")), alignment = Alignment.CenterHorizontally)
            TslStat("صافي الربح", TslValue.orMissing(performance?.optString("net_pnl")), alignment = Alignment.CenterHorizontally, valueColor = signedMoneyColor(performance?.optString("net_pnl")))
            TslStat("آخر إشارة", TslValue.orMissing(performance?.optString("last_signal")), alignment = Alignment.End)
        }
        TslSpacer(8)
        TslLabel(performanceNote.ifBlank { "من السجل المحلي · مزامنة مع الحساب ${accountModeLabel(accountMode)}" })
    }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text("عائلات الاستراتيجيات ${strategyFamilies.size}", color = TslColors.TextSecondary, fontSize = 12.sp)
        Spacer(Modifier.weight(1f))
        Text("المحركات ${engines.size}", color = TslColors.TextPrimary, fontSize = 14.sp, fontWeight = FontWeight.Bold)
    }
    val visible = if (expanded) engines else engines.take(4)
    visible.forEach { engine -> EnginePerformanceCard(engine) }
    if (engines.size > 4) {
        Surface(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(16.dp),
            color = Color.Transparent,
            border = BorderStroke(1.dp, TslColors.Border),
            onClick = { expanded = !expanded },
        ) {
            Text(
                if (expanded) "اقفل القائمة" else "عرض باقي ${engines.size - 4} محركات",
                modifier = Modifier.fillMaxWidth().padding(vertical = 14.dp),
                color = TslColors.TextPrimary,
                fontSize = 13.sp,
                textAlign = TextAlign.Center,
            )
        }
    }
    TslFootnote("الصفقة بتتعد على أكتر من محرك · الأرقام للتجريبي بس")
}

@Composable
private fun EnginePerformanceCard(engine: JSONObject) {
    val verdict = engine.optString("verdict").ifBlank { TslValue.Missing }
    val verdictColor = when (verdict) {
        "سليم" -> TslColors.Accent
        "مش سليم" -> TslColors.Danger
        else -> TslColors.TextMuted
    }
    TslCard {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TslPill(verdict, verdictColor, filled = true)
            Spacer(Modifier.weight(1f))
            Text(
                engine.optString("name").ifBlank { engine.optString("engine_id").ifBlank { TslValue.Missing } },
                color = TslColors.TextPrimary,
                fontSize = 17.sp,
                fontWeight = FontWeight.Bold,
            )
        }
        TslSpacer(8)
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            TslLabel("${TslValue.orMissing(engine.optString("trades"))} صفقات")
            TslLabel("فوز ${TslValue.orMissing(engine.optString("win_rate"))}")
            TslLabel("صافي ${TslValue.orMissing(engine.optString("net_pnl"))}")
            TslLabel("آخر إشارة ${TslValue.orMissing(engine.optString("last_signal"))}")
        }
    }
}

@Composable
fun TslAlertsScreen(
    filters: List<Pair<String, Int>>,
    selectedFilter: Int,
    events: List<JSONObject>,
    note: String,
    onSelectFilter: (Int) -> Unit,
) {
    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            filters.forEachIndexed { index, filter ->
                Surface(
                    shape = RoundedCornerShape(50),
                    color = if (index == selectedFilter) TslColors.AccentSoft else Color.Transparent,
                    border = BorderStroke(1.dp, if (index == selectedFilter) TslColors.Accent.copy(alpha = 0.6f) else TslColors.Border),
                    onClick = { onSelectFilter(index) },
                ) {
                    Text(
                        if (filter.second > 0) "${filter.first} ${filter.second}" else filter.first,
                        modifier = Modifier.padding(horizontal = 11.dp, vertical = 6.dp),
                        color = if (index == selectedFilter) TslColors.Accent else TslColors.TextSecondary,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.SemiBold,
                    )
                }
            }
        }
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 6.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (events.isEmpty()) {
                TslEmptyCard("ستظهر التنبيهات عند حدوث تغيير مهم.", note.ifBlank { "مفيش أحداث في الفلتر المختار." })
            } else {
                events.forEach { event -> AlertCard(event) }
            }
        }
    }
}

@Composable
private fun AlertCard(event: JSONObject) {
    val severity = event.optString("severity").lowercase()
    val color = when (severity) {
        "critical", "error", "high" -> TslColors.Danger
        "warning", "warn" -> TslColors.Warn
        else -> TslColors.Info
    }
    TslCard(borderColor = color.copy(alpha = 0.35f)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Filled.Warning, contentDescription = null, tint = color, modifier = Modifier.size(16.dp))
            Spacer(Modifier.width(8.dp))
            Text(
                event.optString("title").ifBlank { event.optString("event_type").ifBlank { "حدث جديد" } },
                color = TslColors.TextPrimary,
                fontSize = 14.sp,
                fontWeight = FontWeight.Bold,
                modifier = Modifier.weight(1f),
            )
            TslLabel(event.optString("time").ifBlank { event.optString("created_at") })
        }
        val body = event.optString("summary").ifBlank { event.optString("body") }
        if (body.isNotBlank()) {
            TslSpacer(6)
            TslBody(body)
        }
    }
}

@Composable
fun TslSettingsScreen(
    accountMode: String,
    demo: AccountSettingsState,
    real: AccountSettingsState,
    limits: JSONObject?,
    limitsNote: String,
    stopBusy: Boolean,
    appInputs: Map<String, String>,
    versionLabel: String,
    onEditAccount: (String) -> Unit,
    onTestAccount: (String) -> Unit,
    onStop: () -> Unit,
    onSelectMode: (String) -> Unit,
    armed: Boolean,
    onManageTrading: () -> Unit,
) {
    Column(
        Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        TslCard {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TslCardTitle("التشغيل والحساب")
                Spacer(Modifier.weight(1f))
                TslPill(if (armed) "شغال" else "متوقف", if (armed) TslColors.Accent else TslColors.TextMuted, filled = armed)
            }
            TslSpacer(10)
            TslModeSwitch(
                selected = accountMode,
                demoEnabled = true,
                realEnabled = true,
                onSelect = onSelectMode,
            )
            TslSpacer(10)
            TslPrimaryButton("إدارة التداول والمراقبة", onClick = onManageTrading)
            TslSpacer(6)
            TslLabel("التبديل بيوقف الجلستين على الخادم ويحفظ تقدم كل حساب.")
        }

        AccountCard("demo", demo, accountMode, onEditAccount, onTestAccount, onSelectMode)
        AccountCard("real", real, accountMode, onEditAccount, onTestAccount, onSelectMode)

        TslCard {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Filled.Lock, contentDescription = null, tint = TslColors.TextSecondary, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(8.dp))
                Text("الحدود", color = TslColors.TextPrimary, fontSize = 16.sp, fontWeight = FontWeight.Bold)
                Spacer(Modifier.weight(1f))
                TslPill("من الخادم", TslColors.TextSecondary)
            }
            TslSpacer(10)
            LimitRow("أقصى حجم للصفقة", TslValue.orMissing(limits?.optString("max_volume_hard_cap")))
            TslDivider()
            LimitRow("أقصى صفقات مفتوحة", TslValue.orMissing(limits?.optString("max_open_positions_default")))
            TslDivider()
            LimitRow("حد الخسارة اليومي", TslValue.orMissing(limits?.optString("max_daily_loss_pct")))
            TslDivider()
            LimitRow("وقف الخسارة مطلوب", TslValue.yesNo(limits?.optBoolean("stop_loss_required")))
            TslDivider()
            LimitRow("أخذ الربح مطلوب", TslValue.yesNo(limits?.optBoolean("take_profit_required")))
            if (limitsNote.isNotBlank()) {
                TslSpacer(8)
                TslLabel(limitsNote)
            }
            TslSpacer(12)
            Surface(
                modifier = Modifier.fillMaxWidth().height(50.dp),
                shape = RoundedCornerShape(14.dp),
                color = TslColors.Danger.copy(alpha = 0.85f),
                onClick = { if (!stopBusy) onStop() },
            ) {
                Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                    Text(if (stopBusy) "جارٍ الإيقاف…" else "إيقاف فوري", color = Color(0xFF2A0A12), fontSize = 15.sp, fontWeight = FontWeight.Bold)
                }
            }
            TslSpacer(6)
            TslLabel("يوقف المراقبة والتنفيذ فورًا، من غير تأكيد · تقدر ترجع في 30 ثانية")
        }

        if (appInputs.isNotEmpty()) TslCard {
            TslCardTitle("إيه اللي بيتكتب وإيه اللي على الخادم")
            TslSpacer(8)
            appInputs.forEach { (key, source) ->
                Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(sourceLabel(source), color = sourceColor(source), fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
                    Spacer(Modifier.weight(1f))
                    Text(inputLabel(key), color = TslColors.TextSecondary, fontSize = 12.sp)
                }
            }
            TslSpacer(6)
            TslLabel("الرموز والمفاتيح المميزة تفضل على الخادم؛ التطبيق بيبعت الحساب ومفتاحه بس.")
        }

        TslFootnote("الحسابين مستقلين · كل حساب بمفتاحه · التنفيذ الحقيقي مقفول من الخادم · $versionLabel")
    }
}

data class AccountSettingsState(
    val suffix: String?,
    val configured: Boolean,
    val lastCheck: String,
    val lastCheckOk: Boolean?,
    val detail: String,
    val executionNote: String,
    val keyHint: String,
)

@Composable
private fun AccountCard(
    mode: String,
    state: AccountSettingsState,
    selectedMode: String,
    onEdit: (String) -> Unit,
    onTest: (String) -> Unit,
    onSelectMode: (String) -> Unit,
) {
    val color = accountModeColor(mode)
    TslCard(borderColor = if (selectedMode == mode) color.copy(alpha = 0.5f) else TslColors.Border) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TslPill(accountModeLabel(mode), color, filled = selectedMode == mode)
            Spacer(Modifier.weight(1f))
            Text("حساب ${accountModeLabel(mode)}", color = TslColors.TextPrimary, fontSize = 16.sp, fontWeight = FontWeight.Bold)
            Spacer(Modifier.width(8.dp))
            TslPill(if (state.configured) "مربوط" else "مش مربوط", if (state.configured) TslColors.Accent else TslColors.TextMuted)
        }
        TslSpacer(10)
        LimitRow("رقم الحساب", state.suffix ?: TslValue.Missing)
        TslDivider()
        Row(Modifier.fillMaxWidth().padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("تغيير", color = TslColors.Accent, fontSize = 12.sp, fontWeight = FontWeight.Bold, modifier = Modifier.clickable { onEdit(mode) })
            Spacer(Modifier.weight(1f))
            Text(state.keyHint, color = TslColors.TextPrimary, fontSize = 14.sp, fontWeight = FontWeight.Bold)
            Spacer(Modifier.width(8.dp))
            TslLabel("المفتاح")
        }
        TslDivider()
        Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f), horizontalAlignment = Alignment.End) {
                TslLabel(state.lastCheck)
                TslLabel(state.detail)
            }
            Spacer(Modifier.width(10.dp))
            TslOutlineButton("اختبار الاتصال", modifier = Modifier.width(150.dp), onClick = { onTest(mode) })
        }
        if (state.executionNote.isNotBlank()) {
            TslSpacer(6)
            TslLabel(state.executionNote)
        }
        if (selectedMode != mode) {
            TslSpacer(6)
            Text(
                "استخدم ${accountModeLabel(mode)}",
                color = TslColors.TextSecondary,
                fontSize = 11.sp,
                modifier = Modifier.clickable { onSelectMode(mode) },
            )
        }
    }
}

@Composable
private fun LimitRow(label: String, value: String) {
    Row(Modifier.fillMaxWidth().padding(vertical = 9.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(value, color = TslColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.Bold)
        Spacer(Modifier.weight(1f))
        Text(label, color = TslColors.TextSecondary, fontSize = 13.sp)
    }
}

private fun sourceLabel(source: String): String = when (source) {
    "build_config" -> "من البناء"
    "user" -> "بتكتبه"
    "user_once" -> "بتكتبه مرة"
    "server_only" -> "على الخادم"
    "server_only_once" -> "على الخادم مرة"
    else -> source
}

private fun sourceColor(source: String): Color = when (source) {
    "user", "user_once" -> TslColors.Accent
    "server_only", "server_only_once" -> TslColors.TextMuted
    else -> TslColors.TextSecondary
}

private fun inputLabel(key: String): String = when (key) {
    "server_address" -> "عنوان الخادم"
    "app_key" -> "مفتاح التطبيق"
    "account_number" -> "رقم الحساب"
    "account_api_key" -> "مفتاح الحساب"
    "admin_token" -> "رمز الإدارة"
    "live_confirmation_token" -> "رمز تأكيد التنفيذ"
    "exness_private_key" -> "المفتاح الخاص"
    "ai_provider_keys" -> "مفاتيح مزودي AI"
    "exness_gateway" -> "بوابة Exness"
    else -> key
}

@Composable
fun TslChatScreen(
    messages: List<Pair<String, String>>,
    input: String,
    busy: Boolean,
    status: String,
    onInputChange: (String) -> Unit,
    onSend: () -> Unit,
) {
    Column(Modifier.fillMaxWidth()) {
        TslBanner(
            "بيقرا ويشرح بس · مش بتنفذ صفقات ولا بتغيّر إعدادات",
            status.ifBlank { "الردود من حالة الخادم والسجل · مش توصية تنفيذ." },
            TslColors.TextSecondary,
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 8.dp),
        )
        Column(
            Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (messages.isEmpty()) {
                TslEmptyCard("اسأل عن حالة الحساب", "مثال: ليه آخر صفقة اترفضت؟ أو إيه حدود المخاطر الحالية؟")
            }
            messages.forEach { (role, text) ->
                val assistant = role != "user"
                Row(Modifier.fillMaxWidth(), horizontalArrangement = if (assistant) Arrangement.Start else Arrangement.End) {
                    Surface(
                        shape = RoundedCornerShape(16.dp),
                        color = if (assistant) TslColors.Surface else TslColors.AccentSoft,
                        border = BorderStroke(1.dp, if (assistant) TslColors.Border else TslColors.Accent.copy(alpha = 0.4f)),
                        modifier = Modifier.fillMaxWidth(0.88f),
                    ) {
                        Column(Modifier.padding(horizontal = 14.dp, vertical = 11.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            if (assistant) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Icon(Icons.Filled.AutoAwesome, contentDescription = null, tint = TslColors.Accent, modifier = Modifier.size(13.dp))
                                    Spacer(Modifier.width(6.dp))
                                    TslLabel("المساعد · بيقرا حالة الخادم")
                                }
                            }
                            Text(text, color = TslColors.TextPrimary, fontSize = 13.sp, lineHeight = 20.sp)
                        }
                    }
                }
            }
        }
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Surface(
                modifier = Modifier.size(46.dp),
                shape = RoundedCornerShape(14.dp),
                color = if (busy) TslColors.Accent.copy(alpha = 0.4f) else TslColors.Accent,
                onClick = { if (!busy) onSend() },
            ) {
                Box(contentAlignment = Alignment.Center) {
                    Icon(Icons.Filled.Send, contentDescription = "إرسال", tint = Color(0xFF06231A), modifier = Modifier.size(20.dp))
                }
            }
            OutlinedTextField(
                value = input,
                onValueChange = onInputChange,
                modifier = Modifier.weight(1f),
                placeholder = { Text("اسأل عن حالة الحساب", color = TslColors.TextMuted, fontSize = 13.sp) },
                singleLine = false,
                maxLines = 4,
                shape = RoundedCornerShape(16.dp),
                colors = TextFieldDefaults.colors(
                    focusedContainerColor = TslColors.Surface,
                    unfocusedContainerColor = TslColors.Surface,
                    focusedTextColor = TslColors.TextPrimary,
                    unfocusedTextColor = TslColors.TextPrimary,
                    focusedIndicatorColor = TslColors.Accent.copy(alpha = 0.5f),
                    unfocusedIndicatorColor = TslColors.Border,
                    cursorColor = TslColors.Accent,
                ),
            )
        }
        TslFootnote("الردود من حالة الخادم والسجل · مش توصية تنفيذ")
    }
}

@Composable
fun TslConnectScreen(
    serverAddress: String,
    appKey: String,
    status: String,
    busy: Boolean,
    onAppKeyChange: (String) -> Unit,
    onConnect: () -> Unit,
) {
    Column(
        Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Spacer(Modifier.height(90.dp))
        TslCard {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Spacer(Modifier.weight(1f))
                    Icon(Icons.Filled.Bolt, contentDescription = null, tint = TslColors.TextSecondary, modifier = Modifier.size(22.dp))
                }
                Text(
                    "مفيش اتصال بالخادم لسه",
                    color = TslColors.TextPrimary,
                    fontSize = 18.sp,
                    fontWeight = FontWeight.Bold,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth(),
                )
                Text(
                    "اكتب مفتاح التطبيق واضغط فحص الاتصال. أول ما ينجح هيظهر الرصيد وحالة المراقبة والصفقات هنا.",
                    color = TslColors.TextSecondary,
                    fontSize = 13.sp,
                    lineHeight = 20.sp,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth(),
                )
                TslLabel("عنوان الخادم")
                TslInset {
                    Text(serverAddress.ifBlank { "مش مضبوط في نسخة التطبيق" }, color = TslColors.TextSecondary, fontSize = 13.sp)
                }
                TslLabel("مفتاح التطبيق")
                OutlinedTextField(
                    value = appKey,
                    onValueChange = onAppKeyChange,
                    modifier = Modifier.fillMaxWidth(),
                    singleLine = true,
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    shape = RoundedCornerShape(14.dp),
                    colors = TextFieldDefaults.colors(
                        focusedContainerColor = TslColors.SurfaceLow,
                        unfocusedContainerColor = TslColors.SurfaceLow,
                        focusedTextColor = TslColors.TextPrimary,
                        unfocusedTextColor = TslColors.TextPrimary,
                        focusedIndicatorColor = TslColors.Accent.copy(alpha = 0.5f),
                        unfocusedIndicatorColor = TslColors.Border,
                        cursorColor = TslColors.Accent,
                    ),
                )
                TslPrimaryButton(if (busy) "جارٍ الفحص…" else "فحص الاتصال", enabled = !busy, onClick = onConnect)
                TslLabel("بعد الحفظ المفتاح بيتقفل ومش يظهر تاني.", color = TslColors.TextMuted)
                if (status.isNotBlank()) TslBody(status, color = TslColors.Warn)
            }
        }
    }
}

@Composable
private fun TslColors.textField() = TextFieldDefaults.colors(
    focusedContainerColor = TslColors.SurfaceLow,
    unfocusedContainerColor = TslColors.SurfaceLow,
    focusedTextColor = TslColors.TextPrimary,
    unfocusedTextColor = TslColors.TextPrimary,
    focusedIndicatorColor = TslColors.Accent.copy(alpha = 0.5f),
    unfocusedIndicatorColor = TslColors.Border,
    cursorColor = TslColors.Accent,
)
