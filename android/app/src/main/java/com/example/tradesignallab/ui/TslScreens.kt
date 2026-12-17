package com.example.tradesignallab.ui

import com.example.tradesignallab.ChatMarkdown
import com.example.tradesignallab.SampleWording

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
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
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
    else -> direction.orEmpty()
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

/**
 * Colour of the dot beside the monitor line. Green is a claim that the monitor is running and
 * the last server check succeeded, so a stopped or not-yet-known monitor never shows green.
 */
internal fun monitorDotColor(armed: Boolean, armedKnown: Boolean, healthy: Boolean): Color = when {
    !armedKnown -> TslColors.TextMuted
    !armed -> TslColors.TextMuted
    healthy -> TslColors.Accent
    else -> TslColors.Danger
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
    autoExecute: Boolean?,
    realLocked: Boolean,
    realLockNote: String,
    onSetAutoExecute: (Boolean) -> Unit,
) {
    Column(
        Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        TslCard {
            // The balance gets the whole card width: three equal columns squeezed the
            // amount until a five-figure equity had to be truncated beside its currency.
            Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                TslLabel("الرصيد")
                TslValue.orNull(snapshot?.optString("equity"))?.let { equity ->
                    Row(verticalAlignment = Alignment.Bottom) {
                        Text(
                            equity,
                            color = TslColors.TextPrimary,
                            fontSize = 26.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            softWrap = false,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f, fill = false),
                        )
                        TslValue.orNull(currency)?.let { unit ->
                            Spacer(Modifier.width(5.dp))
                            Text(
                                unit,
                                color = TslColors.TextSecondary,
                                fontSize = 12.sp,
                                maxLines = 1,
                                softWrap = false,
                                modifier = Modifier.padding(bottom = 3.dp),
                            )
                        }
                    }
                }
            }
            TslSpacer(10)
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TslValue.orNull(snapshot?.optString("free_margin"))?.let { freeMargin ->
                    Column(Modifier.weight(1f)) {
                        TslLabel("هامش حر")
                        Text(freeMargin, color = TslColors.TextPrimary, fontSize = 16.sp, fontWeight = FontWeight.Bold)
                    }
                }
                Column(Modifier.weight(1f), horizontalAlignment = Alignment.End) {
                    TslLabel("آخر تحديث")
                    Text(lastUpdate.orEmpty(), color = TslColors.TextSecondary, fontSize = 12.sp)
                }
            }
        }

        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Box(
                Modifier.size(8.dp).background(
                    monitorDotColor(armed = armed, armedKnown = armedKnown, healthy = monitorHealthy),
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
            TslSpacer(12)
            TslLabel("طريقة التنفيذ")
            TslSpacer(6)
            if (realLocked) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    TslPill("الحساب الحقيقي مقفول من الخادم", TslColors.Warn)
                    Spacer(Modifier.width(8.dp))
                    TslBody(realLockNote.ifBlank { "التنفيذ الحقيقي مقفول لحد ما بوابات الجاهزية تتستوفى." }, color = TslColors.TextSecondary)
                }
            } else {
                TslChoiceRow(
                    options = listOf("تنفيذ تلقائي", "انتظار موافقتك"),
                    selectedIndex = autoExecute?.let { if (it) 0 else 1 },
                    enabled = !controlBusy,
                    onSelect = { onSetAutoExecute(it == 0) },
                )
                TslSpacer(6)
                TslLabel(
                    when (autoExecute) {
                        true -> "الفرص المؤهلة تتنفذ على طول بعد فحوص الخادم."
                        false -> "كل صفقة بتستنى موافقتك قبل أي أمر."
                        null -> ""
                    }
                )
            }
            TslSpacer(6)
            TslLabel("الحساب التجريبي بيتفعّل بضغطة واحدة من الكارت، والحساب الحقيقي بيفتح شاشة الرمز والفحوص قبل أي صفقة.")
            if (controlNote.isNotBlank()) {
                TslSpacer(6)
                TslBody(controlNote, color = TslColors.Warn)
            }
        }

        if (candidate != null) {
            TslPendingCandidateCard(
                candidate = candidate,
                notice = candidateNotice,
                busy = candidateBusy,
                onApprove = onApprove,
                onReject = onReject,
            )
        } else if (candidateNotice.isNotBlank()) {
            TslBanner("مفيش صفقة مستنية موافقتك", candidateNotice, TslColors.Info)
        }

        if ((readinessTotal ?: 0) > 0) TslCard {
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
                    }
                }
            }
        }

        if (bestSignal != null) {
            TslCard {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    TslPill(bestSignal.optString("timeframe").orEmpty(), TslColors.TextSecondary)
                    Spacer(Modifier.width(8.dp))
                    Text(
                        "${directionLabel(bestSignal.optString("direction"))} ${directionArrow(bestSignal.optString("direction"))}",
                        color = directionColor(bestSignal.optString("direction")),
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Spacer(Modifier.weight(1f))
                    Text(
                        bestSignal.optString("instrument").orEmpty(),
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
                TslValue.orNull(todayPnl) ?: "",
                Icons.Filled.QueryStats,
                valueColor = signedMoneyColor(todayPnl),
                onClick = onOpenPerformance,
            )
            TslDivider()
            TslChevronRow(
                "سجل التنفيذ",
                tradesCount?.let { "$it عمليات" } ?: "",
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

/** The one card that asks him to decide: the same card on the home screen and in the trades tab. */
@Composable
fun TslPendingCandidateCard(
    candidate: JSONObject,
    notice: String,
    busy: Boolean,
    onApprove: () -> Unit,
    onReject: () -> Unit,
) {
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
                    candidate.optString("instrument").orEmpty(),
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
            if (notice.isNotBlank()) {
                TslSpacer(6)
                TslBody(notice, color = TslColors.Warn)
            }
            TslSpacer(12)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                TslOutlineButton("رفض", modifier = Modifier.weight(1f), enabled = !busy, onClick = onReject)
                TslPrimaryButton(
                    if (busy) "جارٍ التنفيذ…" else "موافقة",
                    modifier = Modifier.weight(1f),
                    enabled = !busy,
                    onClick = onApprove,
                )
            }
        }
}

@Composable
fun TslTradesScreen(
    accountMode: String,
    snapshot: JSONObject?,
    pendingCount: Int,
    pendingCandidate: JSONObject? = null,
    pendingNotice: String = "",
    pendingBusy: Boolean = false,
    onApprovePending: () -> Unit = {},
    onRejectPending: () -> Unit = {},
    openPositions: List<JSONObject>,
    closedItems: List<JSONObject>,
    historyItems: List<JSONObject>,
    staleBanner: String?,
    summary: JSONObject?,
    summaryNote: String,
    lastSync: String,
    onOpenSettings: () -> Unit,
) {
    // He asked to land on what needs his decision instead of hunting for it: a waiting trade
    // is the first tab, and it is the tab the screen opens on while one is waiting.
    var tab by androidx.compose.runtime.remember(pendingCount) {
        androidx.compose.runtime.mutableIntStateOf(if (pendingCount > 0) 0 else 1)
    }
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
                0 -> if (pendingCandidate == null) {
                    TslEmptyCard("مفيش صفقات مستنية موافقتك", "لما الخادم يلاقي إشارة كاملة ومطابقة للحدود، هتظهر هنا قبل أي تنفيذ.")
                } else {
                    TslPendingCandidateCard(
                        candidate = pendingCandidate,
                        notice = pendingNotice,
                        busy = pendingBusy,
                        onApprove = onApprovePending,
                        onReject = onRejectPending,
                    )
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
            TslStat("صافي اليوم", TslValue.orNull(summary?.optString("net_pnl")), valueColor = signedMoneyColor(summary?.optString("net_pnl")))
            TslValue.orNull(summary?.optString("trades"))?.let { TslStat("صفقات", it, alignment = Alignment.CenterHorizontally) }
            TslValue.orNull(summary?.optString("win_rate"))?.let { TslStat("معدل الفوز", it, alignment = Alignment.CenterHorizontally) }
            TslValue.orNull(lastSync)?.let { TslStat("آخر مزامنة", it, alignment = Alignment.End) }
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
                position.optString("instrument").orEmpty(),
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
        TslLabel("#${position.optString("position_id").orEmpty()}")
    }
}

@Composable
private fun ClosedTradeCard(item: JSONObject) {
    val pnl = item.optString("pnl").ifBlank { item.optString("profit") }
    TslCard {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TslValue.orNull(pnl)?.let { value ->
                Text(value, color = signedMoneyColor(value), fontSize = 19.sp, fontWeight = FontWeight.Bold)
            }
            Spacer(Modifier.weight(1f))
            Text(
                item.optString("instrument").orEmpty(),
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
    closedItems: List<JSONObject>,
    performanceNote: String,
    strategyFamilies: List<JSONObject>,
    engines: List<JSONObject>,
    readiness: Float?,
    readinessNote: String,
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
                AnalysisTab(analysis, analysisNote, engines, strategyFamilies, readiness, readinessNote, onOpenChat)
            } else {
                PerformanceTab(
                    accountMode = accountMode,
                    demoAvailable = demoAvailable,
                    realAvailable = realAvailable,
                    closedItems = closedItems,
                    engines = engines,
                    families = strategyFamilies,
                    performanceNote = performanceNote,
                    onSelectMode = onSelectMode,
                )
            }
        }
    }
}

@Composable
private fun AnalysisTab(
    analysis: JSONObject?,
    note: String,
    engines: List<JSONObject>,
    families: List<JSONObject>,
    readiness: Float?,
    readinessNote: String,
    onOpenChat: () -> Unit,
) {
    if (analysis != null) {
        TslCard {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TslPill(analysis.optString("timeframe").ifBlank { TslValue.orNull(analysis.optString("instrument")) ?: "" }, TslColors.TextSecondary)
                Spacer(Modifier.width(8.dp))
                Text(
                    "${directionLabel(analysis.optString("direction"))} ${directionArrow(analysis.optString("direction"))}",
                    color = directionColor(analysis.optString("direction")),
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Bold,
                )
                Spacer(Modifier.weight(1f))
                Text(
                    analysis.optString("instrument"),
                    color = TslColors.TextPrimary,
                    fontSize = 21.sp,
                    fontWeight = FontWeight.Bold,
                )
            }
            TslSpacer(8)
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TslValue.figureOrNull(analysis, "confidence")?.let { TslStat("الثقة", it) }
                Spacer(Modifier.weight(1f))
                TslBody("${engines.size} محرك · ${families.size} عائلة")
            }
            TslSpacer(10)
            TslDivider()
            TslSpacer(10)
            TslLabel("ليه؟")
            analysis.array("reasons").objects().forEach { row ->
                val text = row.optString("text").ifBlank { row.optString("reason") }
                if (text.isNotBlank()) TslBullet(text)
            }
            TslSpacer(10)
            TslLabel("بيتغلق لو")
            analysis.array("invalidations").objects().forEach { row ->
                val text = row.optString("text")
                if (text.isNotBlank()) TslBullet(text, TslColors.Warn)
            }
            TslSpacer(8)
            TslLabel("التحليل مش توصية تنفيذ · التنفيذ يحتاج موافقتك")
        }
    }

    TslCard {
        TslCardTitle("أوزان المحركات")
        TslSpacer(6)
        if (engines.isEmpty()) {
            TslNothingYet("مفيش أوزان محركات من الخادم لسه · الخادم بيبعت الأوزان لما إعدادات المحركات تتحمّل")
        } else {
            engines.forEach { engine ->
                val enabled = engine.optBoolean("enabled", true)
                TslBarRow(
                    name = engine.optString("name"),
                    fraction = if (enabled) TslValue.fraction(engine.optDouble("weight", 1.0)) else null,
                    valueLabel = if (enabled) engine.optString("weight").takeIf { it.isNotBlank() }?.let { "×$it" } else null,
                    status = if (enabled) null else "مرفوض",
                    statusColor = TslColors.Danger,
                )
                if (!enabled) {
                    TslValue.orNull(engine.optString("reason"))?.let { TslNothingYet(it) }
                }
            }
        }
    }

    TslCard {
        TslCardTitle("أوزان العائلات")
        TslSpacer(6)
        if (families.isEmpty()) {
            TslNothingYet("مفيش أوزان عائلات من الخادم لسه · الخادم بيبعت الأوزان لما إعدادات الاستراتيجيات تتحمّل")
        } else {
            families.forEach { family ->
                TslBarRow(
                    name = family.optString("name"),
                    fraction = TslValue.fraction(family.optDouble("weight", 1.0)),
                    valueLabel = family.optString("weight").takeIf { it.isNotBlank() }?.let { "×$it" },
                )
            }
        }
    }

    TslCard {
        TslCardTitle("الجاهزية")
        TslSpacer(6)
        TslGauge(readiness)
        if (readiness == null) {
            TslNothingYet(readinessNote.ifBlank { "مفيش درجة جاهزية من الخادم لسه" })
        }
    }

    if (analysis == null) {
        TslFootnote(note.ifBlank { "مفيش تحليل محفوظ لسه · التحليل بيتسجل لما المحركات الثمانية وعائلات الاستراتيجيات تتفق" })
        TslOutlineButton("اسأل المحادثة", onClick = onOpenChat)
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
    closedItems: List<JSONObject>,
    engines: List<JSONObject>,
    families: List<JSONObject>,
    performanceNote: String,
    onSelectMode: (String) -> Unit,
) {
    var expanded by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(false) }

    val scored = closedItems.mapNotNull { row ->
        val raw = row.optString("pnl").ifBlank { row.optString("profit") }
        TslValue.orNull(raw)?.replace(",", "")?.toDoubleOrNull()
    }
    val wins = scored.count { it > 0 }
    val netPnl = if (scored.isEmpty()) null else scored.sum()
    val winRate = if (scored.isEmpty()) null else wins.toFloat() / scored.size.toFloat()

    TslModeSwitch(selected = accountMode, demoEnabled = demoAvailable, realEnabled = realAvailable, onSelect = onSelectMode)

    TslCard {
        TslCardTitle("منحنى العائد")
        TslSpacer(8)
        TslEquityCurve(points = if (scored.size < 2) emptyList() else runningTotals(scored))
        if (scored.size >= 2) {
            TslSpacer(8)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                TslValue.orNull(netPnl?.let { "%.2f".format(it) })?.let { TslStat("صافي الربح", it, valueColor = signedMoneyColor(it)) }
                TslValue.orNull(scored.maxOrNull()?.let { "%.2f".format(it) })?.let { TslStat("أفضل صفقة", it, alignment = Alignment.End) }
            }
        }
    }

    TslCard {
        TslCardTitle("معدل الفوز")
        TslSpacer(8)
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TslWinRateRing(winRate)
            Spacer(Modifier.width(14.dp))
            Column(Modifier.weight(1f)) {
                if (winRate == null) {
                    TslNothingYet("مفيش صفقات مغلقة لسه · أول صفقة مغلقة تتطابق مع سجل الوسيط بتحسب النسبة وتملّي الحلقة. الحلقة الفاضية دي معناها إن مفيش بيانات، مش صفر.")
                } else {
                    Text("${(winRate * 100).toInt()}%", color = TslColors.TextPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
                    // The count and what it can support, not a percentage on its own.
                    TslNothingYet(SampleWording.describe(scored.size).statement)
                }
            }
        }
    }

    TslCard {
        TslCardTitle("مساهمة المحركات")
        TslSpacer(6)
        if (engines.isEmpty()) {
            TslNothingYet("مفيش محركات من الخادم لسه")
        } else {
            if (scored.isEmpty()) TslNothingYet("مفيش عينات لسه · أول صفقة مغلقة بتتسجل باسم المحرك اللي أنتجها وبتفتح الشريط بتاعه")
            val visible = if (expanded) engines else engines.take(4)
            visible.forEach { engine ->
                val enabled = engine.optBoolean("enabled", true)
                TslBarRow(
                    name = engine.optString("name"),
                    fraction = null,
                    status = if (enabled) "متاح" else "مرفوض",
                    statusColor = if (enabled) TslColors.Accent else TslColors.Danger,
                )
            }
            if (engines.size > 4) {
                TslSpacer(6)
                TslOutlineButton(if (expanded) "اقفل القائمة" else "عرض باقي ${engines.size - 4} محركات", onClick = { expanded = !expanded })
            }
        }
    }

    TslCard {
        TslCardTitle("مساهمة العائلات")
        TslSpacer(6)
        if (families.isEmpty()) {
            TslNothingYet("مفيش عائلات من الخادم لسه")
        } else {
            if (scored.isEmpty()) TslNothingYet("مفيش عينات لسه · نفس القاعدة للعائلات الست")
            families.forEach { family ->
                TslBarRow(name = family.optString("name"), fraction = null, status = "متاح", statusColor = TslColors.Accent)
            }
        }
    }

    if (performanceNote.isNotBlank()) TslFootnote(performanceNote)
}

private fun runningTotals(values: List<Double>): List<Float> {
    var total = 0.0
    return values.map { value -> total += value; total.toFloat() }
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
    val (color, label) = when (severity) {
        "critical", "error", "high" -> TslColors.Danger to "مهم"
        "warning", "warn" -> TslColors.Warn to "تنبيه"
        else -> TslColors.Info to "معلومة"
    }
    TslCard(borderColor = color.copy(alpha = 0.35f)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(8.dp).background(color, RoundedCornerShape(50)))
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
            Text(body, color = TslColors.TextSecondary, fontSize = 13.sp, lineHeight = 19.sp, maxLines = 3)
        }
        TslSpacer(8)
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TslPill(label, color)
            Spacer(Modifier.weight(1f))
            TslLabel("من الخادم")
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
            TslValue.orNull(limits?.optString("max_volume_hard_cap"))?.let { LimitRow("أقصى حجم للصفقة", it) }
            TslDivider()
            TslValue.orNull(limits?.optString("max_open_positions_default"))?.let { LimitRow("أقصى صفقات مفتوحة", it) }
            TslDivider()
            TslValue.orNull(limits?.optString("max_daily_loss_pct"))?.let { LimitRow("حد الخسارة اليومي", it) }
            TslDivider()
            TslValue.yesNo(limits?.optBoolean("stop_loss_required"))?.let { LimitRow("وقف الخسارة مطلوب", it) }
            TslDivider()
            TslValue.yesNo(limits?.optBoolean("take_profit_required"))?.let { LimitRow("أخذ الربح مطلوب", it) }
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
        state.suffix?.let { LimitRow("رقم الحساب", it) }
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

/** Model replies arrive in Markdown; the bubble shows styled spans, never raw asterisks. */
private fun renderChatMarkdown(text: String): AnnotatedString = buildAnnotatedString {
    for (segment in ChatMarkdown.parse(text)) {
        when (segment.style) {
            ChatMarkdown.InlineStyle.BOLD -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(segment.text) }
            ChatMarkdown.InlineStyle.ITALIC -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { append(segment.text) }
            ChatMarkdown.InlineStyle.CODE -> withStyle(
                SpanStyle(
                    fontFamily = FontFamily.Monospace,
                    background = TslColors.SurfaceLow,
                    color = TslColors.Accent,
                )
            ) { append(segment.text) }
            ChatMarkdown.InlineStyle.PLAIN -> append(segment.text)
        }
    }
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
                            Text(
                                renderChatMarkdown(text),
                                color = TslColors.TextPrimary,
                                fontSize = 13.sp,
                                lineHeight = 20.sp,
                            )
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
