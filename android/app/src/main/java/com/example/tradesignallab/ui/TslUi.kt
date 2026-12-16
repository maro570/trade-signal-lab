package com.example.tradesignallab.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.QueryStats
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.ShowChart
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.json.JSONObject

/**
 * Shared look of the agreed mobile design: dark surface stack, Latin numerals and
 * Egyptian Arabic labels. Every figure that comes from the server is rendered through
 * [TslValue] so a value the server has not reported shows words instead of a zero.
 */
object TslColors {
    val Background = Color(0xFF080D12)
    val Surface = Color(0xFF16222E)
    val SurfaceLow = Color(0xFF101A24)
    val Border = Color(0xFF243443)
    val BorderSoft = Color(0xFF1B2833)
    val TextPrimary = Color(0xFFE9F0F4)
    val TextSecondary = Color(0xFF93A5B4)
    val TextMuted = Color(0xFF6E8290)
    val Accent = Color(0xFF35E08F)
    val AccentSoft = Color(0xFF133A30)
    val Warn = Color(0xFFEFB75E)
    val WarnSoft = Color(0xFF2B2418)
    val Danger = Color(0xFFF4738C)
    val DangerSoft = Color(0xFF33202A)
    val Info = Color(0xFF6FB6E8)
}

object TslValue {
    /**
     * The design rule: a value the server has not reported hides its row. Nothing is
     * written in its place, so there is no phrase, no dash and never a zero.
     */
    fun figure(source: JSONObject?, key: String): String? = figureOrNull(source, key)

    fun money(amount: String?, currency: String?): String? = moneyOrNull(amount, currency)

    fun figureOrNull(source: JSONObject?, key: String): String? {
        val raw = source?.optString(key, "").orEmpty().trim()
        return raw.takeIf { it.isNotEmpty() && it != "null" && it != "—" && it != "-" }
    }

    fun orNull(value: String?): String? =
        value?.trim()?.takeIf { it.isNotEmpty() && it != "null" && it != "—" && it != "-" }

    fun moneyOrNull(amount: String?, currency: String?): String? {
        val value = orNull(amount) ?: return null
        val unit = currency?.trim().orEmpty()
        return if (unit.isEmpty()) value else "$value $unit"
    }

    /** A state the server reported, not a stand-in for a missing number. */
    fun yesNo(value: Boolean?): String? = when (value) {
        true -> "نعم"
        false -> "لا"
        null -> null
    }

    fun fraction(value: Double?): Float? =
        value?.takeIf { !it.isNaN() && it.isFinite() }?.let { it.coerceIn(0.0, 1.0).toFloat() }
}

fun accountModeLabel(mode: String): String = if (mode == "real") "حقيقي" else "تجريبي"

fun accountModeColor(mode: String): Color =
    if (mode == "real") TslColors.Warn else TslColors.Accent

fun signedMoneyColor(value: String?): Color {
    val text = value?.trim().orEmpty()
    return when {
        text.startsWith("-") || text.startsWith("−") -> TslColors.Danger
        text.startsWith("+") -> TslColors.Accent
        else -> TslColors.TextPrimary
    }
}


@Composable
fun TslNothingYet(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        modifier = modifier.fillMaxWidth().padding(vertical = 4.dp),
        color = TslColors.TextSecondary,
        fontSize = 12.sp,
        lineHeight = 18.sp,
    )
}

/** An empty chart area: dashed frame and one sentence. Never a flat line at zero. */
@Composable
fun TslEmptyChart(text: String, modifier: Modifier = Modifier, height: Int = 150) {
    Surface(
        modifier = modifier.fillMaxWidth().height(height.dp),
        shape = RoundedCornerShape(14.dp),
        color = TslColors.SurfaceLow,
        border = BorderStroke(1.dp, TslColors.BorderSoft),
    ) {
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
            Text(
                text,
                modifier = Modifier.padding(horizontal = 24.dp),
                color = TslColors.TextMuted,
                fontSize = 12.sp,
                lineHeight = 19.sp,
                textAlign = TextAlign.Center,
            )
        }
    }
}

/** Equity curve. [points] is empty when the server has no closed trades to plot. */
@Composable
fun TslEquityCurve(points: List<Float>, modifier: Modifier = Modifier, height: Int = 160) {
    Box(modifier.fillMaxWidth().height(height.dp)) {
        if (points.size < 2) {
            TslEmptyChart("مفيش منحنى لسه\nأول صفقة مغلقة تتطابق مع سجل الوسيط بتبدأ المنحنى", height = height)
        } else {
            val accent = TslColors.Accent
            androidx.compose.foundation.Canvas(Modifier.fillMaxWidth().height(height.dp)) {
                val minimum = points.min()
                val maximum = points.max()
                val span = (maximum - minimum).takeIf { it > 0f } ?: 1f
                val stepX = size.width / (points.size - 1).toFloat()
                val path = androidx.compose.ui.graphics.Path()
                points.forEachIndexed { index, value ->
                    val x = size.width - index * stepX
                    val y = size.height - ((value - minimum) / span) * (size.height * 0.86f) - size.height * 0.07f
                    if (index == 0) path.moveTo(x, y) else path.lineTo(x, y)
                }
                drawPath(path, accent, style = androidx.compose.ui.graphics.drawscope.Stroke(width = 2.4f))
            }
        }
    }
}

/** Win-rate ring. A null [progress] draws an empty ring with nothing written inside it. */
@Composable
fun TslWinRateRing(progress: Float?, modifier: Modifier = Modifier, size: Int = 108) {
    androidx.compose.foundation.Canvas(modifier.size(size.dp)) {
        val stroke = 12f
        val inset = stroke / 2f
        val arcSize = androidx.compose.ui.geometry.Size(this.size.width - stroke, this.size.height - stroke)
        if (progress == null) {
            drawArc(
                color = TslColors.Border,
                startAngle = 0f,
                sweepAngle = 360f,
                useCenter = false,
                topLeft = androidx.compose.ui.geometry.Offset(inset, inset),
                size = arcSize,
                style = androidx.compose.ui.graphics.drawscope.Stroke(
                    width = stroke,
                    pathEffect = androidx.compose.ui.graphics.PathEffect.dashPathEffect(floatArrayOf(4f, 9f)),
                ),
            )
        } else {
            drawArc(
                color = TslColors.Border,
                startAngle = 0f, sweepAngle = 360f, useCenter = false,
                topLeft = androidx.compose.ui.geometry.Offset(inset, inset), size = arcSize,
                style = androidx.compose.ui.graphics.drawscope.Stroke(width = stroke),
            )
            drawArc(
                color = TslColors.Accent,
                startAngle = -90f, sweepAngle = 360f * progress, useCenter = false,
                topLeft = androidx.compose.ui.geometry.Offset(inset, inset), size = arcSize,
                style = androidx.compose.ui.graphics.drawscope.Stroke(width = stroke),
            )
        }
    }
}

/** Readiness gauge. A null [progress] draws an empty dashed arc with no text. */
@Composable
fun TslGauge(progress: Float?, modifier: Modifier = Modifier) {
    androidx.compose.foundation.Canvas(modifier.fillMaxWidth().height(104.dp)) {
        val stroke = 14f
        val arcWidth = this.size.width * 0.62f
        val topLeft = androidx.compose.ui.geometry.Offset((this.size.width - arcWidth) / 2f, this.size.height * 0.12f)
        val arcSize = androidx.compose.ui.geometry.Size(arcWidth, this.size.height * 0.9f)
        if (progress == null) {
            drawArc(
                color = TslColors.Border, startAngle = 180f, sweepAngle = 180f, useCenter = false,
                topLeft = topLeft, size = arcSize,
                style = androidx.compose.ui.graphics.drawscope.Stroke(
                    width = stroke,
                    pathEffect = androidx.compose.ui.graphics.PathEffect.dashPathEffect(floatArrayOf(4f, 9f)),
                ),
            )
        } else {
            drawArc(
                color = TslColors.Border, startAngle = 180f, sweepAngle = 180f, useCenter = false,
                topLeft = topLeft, size = arcSize,
                style = androidx.compose.ui.graphics.drawscope.Stroke(width = stroke),
            )
            drawArc(
                color = TslColors.Accent, startAngle = 180f, sweepAngle = 180f * progress, useCenter = false,
                topLeft = topLeft, size = arcSize,
                style = androidx.compose.ui.graphics.drawscope.Stroke(width = stroke),
            )
        }
    }
}

/**
 * One horizontal bar. [fraction] null draws the empty track only; the row's status word,
 * when the server reported one, still shows because it is a fact rather than a value.
 */
@Composable
fun TslBarRow(
    name: String,
    fraction: Float?,
    valueLabel: String? = null,
    status: String? = null,
    statusColor: Color = TslColors.TextMuted,
) {
    Row(Modifier.fillMaxWidth().padding(vertical = 7.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(name, color = TslColors.TextSecondary, fontSize = 11.sp, modifier = Modifier.width(150.dp))
        Box(
            Modifier.weight(1f).height(9.dp).clip(RoundedCornerShape(6.dp))
                .border(1.dp, TslColors.BorderSoft, RoundedCornerShape(6.dp))
        ) {
            if (fraction != null && fraction > 0f) {
                Box(
                    Modifier.fillMaxWidth(fraction.coerceIn(0f, 1f)).height(9.dp)
                        .background(TslColors.Accent, RoundedCornerShape(6.dp))
                )
            }
        }
        Spacer(Modifier.width(10.dp))
        Column(Modifier.width(62.dp), horizontalAlignment = Alignment.End) {
            valueLabel?.let { Text(it, color = TslColors.TextSecondary, fontSize = 10.sp) }
            status?.let { Text(it, color = statusColor, fontSize = 10.sp, fontWeight = FontWeight.Bold) }
        }
    }
}

/** A row that only exists when the value does. */
@Composable
fun TslValueRow(label: String, value: String?) {
    if (value == null) return
    Row(Modifier.fillMaxWidth().padding(vertical = 9.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(value, color = TslColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.Bold)
        Spacer(Modifier.weight(1f))
        Text(label, color = TslColors.TextSecondary, fontSize = 13.sp)
    }
}

@Composable
fun TslCard(
    modifier: Modifier = Modifier,
    color: Color = TslColors.Surface,
    borderColor: Color = TslColors.Border,
    content: @Composable androidx.compose.foundation.layout.ColumnScope.() -> Unit,
) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(20.dp),
        color = color,
        border = BorderStroke(1.dp, borderColor),
    ) {
        Column(Modifier.padding(horizontal = 16.dp, vertical = 14.dp), content = content)
    }
}

@Composable
fun TslInset(
    modifier: Modifier = Modifier,
    content: @Composable androidx.compose.foundation.layout.ColumnScope.() -> Unit,
) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(14.dp),
        color = TslColors.SurfaceLow,
    ) {
        Column(Modifier.padding(horizontal = 14.dp, vertical = 12.dp), content = content)
    }
}

@Composable
fun TslCardTitle(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        modifier = modifier,
        color = TslColors.TextPrimary,
        fontSize = 17.sp,
        fontWeight = FontWeight.Bold,
        textAlign = TextAlign.Start,
    )
}

@Composable
fun TslBody(text: String, modifier: Modifier = Modifier, color: Color = TslColors.TextSecondary) {
    Text(text, modifier = modifier, color = color, fontSize = 13.sp, lineHeight = 20.sp)
}

@Composable
fun TslLabel(text: String, modifier: Modifier = Modifier, color: Color = TslColors.TextMuted) {
    Text(text, modifier = modifier, color = color, fontSize = 11.sp, fontWeight = FontWeight.Medium)
}

@Composable
fun TslStat(
    label: String,
    value: String?,
    modifier: Modifier = Modifier,
    valueColor: Color = TslColors.TextPrimary,
    alignment: Alignment.Horizontal = Alignment.Start,
) {
    if (value == null) return
    Column(modifier, verticalArrangement = Arrangement.spacedBy(3.dp), horizontalAlignment = alignment) {
        TslLabel(label)
        Text(
            value,
            color = valueColor,
            fontSize = 18.sp,
            fontWeight = FontWeight.Bold,
            maxLines = 1,
            softWrap = false,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
fun TslDivider(modifier: Modifier = Modifier) {
    Box(modifier.fillMaxWidth().height(1.dp).background(TslColors.BorderSoft))
}

@Composable
fun TslPill(text: String, color: Color, filled: Boolean = false) {
    Surface(
        shape = RoundedCornerShape(50),
        color = if (filled) color.copy(alpha = 0.16f) else Color.Transparent,
        border = BorderStroke(1.dp, color.copy(alpha = 0.55f)),
    ) {
        Text(
            text,
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
            color = color,
            fontSize = 11.sp,
            fontWeight = FontWeight.Bold,
        )
    }
}

@Composable
fun TslAccountChip(
    mode: String,
    accountSuffix: String?,
    connected: Boolean,
    modifier: Modifier = Modifier,
    onClick: (() -> Unit)? = null,
) {
    val color = if (connected) accountModeColor(mode) else TslColors.TextMuted
    val label = buildString {
        if (!connected) append("مش متصل")
        else {
            append(accountModeLabel(mode))
            if (!accountSuffix.isNullOrBlank()) append(" · ").append(accountSuffix)
        }
    }
    Surface(
        modifier = modifier.then(if (onClick != null) Modifier.clickable { onClick() } else Modifier),
        shape = RoundedCornerShape(50),
        color = if (connected) color.copy(alpha = 0.12f) else Color(0xFF1A2129),
        border = BorderStroke(1.dp, color.copy(alpha = 0.5f)),
    ) {
        Row(
            Modifier.padding(horizontal = 12.dp, vertical = 7.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(7.dp),
        ) {
            Box(Modifier.size(7.dp).clip(RoundedCornerShape(50)).background(color))
            Text(label, color = color, fontSize = 12.sp, fontWeight = FontWeight.Bold)
        }
    }
}

@Composable
fun TslTopBar(
    title: String,
    mode: String,
    accountSuffix: String?,
    connected: Boolean,
    onAccountClick: () -> Unit,
) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        TslAccountChip(mode = mode, accountSuffix = accountSuffix, connected = connected, onClick = onAccountClick)
        Spacer(Modifier.width(12.dp))
        Text(
            title,
            modifier = Modifier.weight(1f),
            color = TslColors.TextPrimary,
            fontSize = 23.sp,
            fontWeight = FontWeight.Bold,
            textAlign = TextAlign.End,
        )
    }
}

@Composable
fun TslChevronRow(
    label: String,
    value: String,
    icon: ImageVector,
    modifier: Modifier = Modifier,
    valueColor: Color = TslColors.TextSecondary,
    onClick: () -> Unit,
) {
    Row(
        modifier.fillMaxWidth().clickable { onClick() }.padding(vertical = 13.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, contentDescription = null, tint = TslColors.TextSecondary, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(10.dp))
        Text(label, color = TslColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
        Spacer(Modifier.weight(1f))
        Text(value, color = valueColor, fontSize = 13.sp)
        Spacer(Modifier.width(8.dp))
        Text("‹", color = TslColors.TextMuted, fontSize = 16.sp)
    }
}

@Composable
fun TslBullet(text: String, markerColor: Color = TslColors.TextSecondary) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("•", color = markerColor, fontSize = 14.sp)
        Text(text, color = TslColors.TextPrimary, fontSize = 13.sp, lineHeight = 20.sp)
    }
}

@Composable
fun TslBanner(
    title: String,
    body: String,
    color: Color,
    modifier: Modifier = Modifier,
) {
    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(18.dp),
        color = color.copy(alpha = 0.08f),
        border = BorderStroke(1.dp, color.copy(alpha = 0.45f)),
    ) {
        Column(Modifier.padding(horizontal = 14.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
            Text(title, color = color, fontSize = 14.sp, fontWeight = FontWeight.Bold)
            Text(body, color = TslColors.TextSecondary, fontSize = 12.sp, lineHeight = 18.sp)
        }
    }
}

@Composable
fun TslPrimaryButton(text: String, modifier: Modifier = Modifier, enabled: Boolean = true, onClick: () -> Unit) {
    Surface(
        modifier = modifier.height(50.dp),
        shape = RoundedCornerShape(14.dp),
        color = if (enabled) TslColors.Accent else TslColors.Accent.copy(alpha = 0.35f),
        onClick = { if (enabled) onClick() },
    ) {
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
            Text(text, color = Color(0xFF06231A), fontSize = 15.sp, fontWeight = FontWeight.Bold)
        }
    }
}

@Composable
fun TslOutlineButton(text: String, modifier: Modifier = Modifier, enabled: Boolean = true, onClick: () -> Unit) {
    Surface(
        modifier = modifier.height(50.dp),
        shape = RoundedCornerShape(14.dp),
        color = Color.Transparent,
        border = BorderStroke(1.dp, if (enabled) TslColors.Border else TslColors.BorderSoft),
        onClick = { if (enabled) onClick() },
    ) {
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
            Text(text, color = if (enabled) TslColors.TextPrimary else TslColors.TextMuted, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
        }
    }
}

@Composable
fun TslSectionTabs(
    tabs: List<Pair<String, Int?>>,
    selectedIndex: Int,
    modifier: Modifier = Modifier,
    onSelect: (Int) -> Unit,
) {
    Column(modifier.fillMaxWidth()) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
            tabs.forEachIndexed { index, tab ->
                val active = index == selectedIndex
                Column(
                    Modifier.weight(1f).clickable { onSelect(index) }.padding(vertical = 10.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(
                        tab.first,
                        color = if (active) TslColors.Accent else TslColors.TextSecondary,
                        fontSize = 13.sp,
                        fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                    )
                    tab.second?.let {
                        Text("$it", color = TslColors.TextSecondary, fontSize = 11.sp)
                    }
                    Box(
                        Modifier.fillMaxWidth().height(2.dp)
                            .background(if (active) TslColors.Accent else Color.Transparent)
                    )
                }
            }
        }
        TslDivider()
    }
}

enum class TslTab(val route: String, val label: String, val icon: ImageVector) {
    Home("home", "الرئيسية", Icons.Filled.Home),
    Trades("trades", "الصفقات", Icons.Filled.ShowChart),
    Analysis("analysis", "التحليل", Icons.Filled.QueryStats),
    Alerts("notifications", "التنبيهات", Icons.Filled.Notifications),
    Settings("settings", "الإعدادات", Icons.Filled.Settings);

    companion object {
        fun of(route: String): TslTab = when (route) {
            "trades" -> Trades
            "analysis", "stats", "ai" -> Analysis
            "notifications" -> Alerts
            "settings" -> Settings
            else -> Home
        }
    }
}

@Composable
fun TslNavBar(active: TslTab, onSelect: (TslTab) -> Unit) {
    Column(Modifier.fillMaxWidth().background(Color(0xFF0B1319))) {
        TslDivider()
        Row(
            Modifier.fillMaxWidth().padding(vertical = 8.dp),
            horizontalArrangement = Arrangement.SpaceEvenly,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            TslTab.entries.forEach { tab ->
                val selected = tab == active
                val color = if (selected) TslColors.Accent else TslColors.TextMuted
                Column(
                    Modifier.weight(1f).clickable { onSelect(tab) }.padding(vertical = 4.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Icon(tab.icon, contentDescription = tab.label, tint = color, modifier = Modifier.size(21.dp))
                    Text(tab.label, color = color, fontSize = 10.sp, fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium)
                }
            }
        }
    }
}

@Composable
fun TslFootnote(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        modifier = modifier.fillMaxWidth().padding(vertical = 8.dp),
        color = TslColors.TextMuted,
        fontSize = 11.sp,
        textAlign = TextAlign.Center,
    )
}

@Composable
fun TslEmptyCard(title: String, body: String, modifier: Modifier = Modifier, action: (@Composable () -> Unit)? = null) {
    TslCard(modifier = modifier, color = TslColors.Surface, borderColor = TslColors.BorderSoft) {
        Column(verticalArrangement = Arrangement.spacedBy(10.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Text(title, color = TslColors.TextPrimary, fontSize = 16.sp, fontWeight = FontWeight.Bold, textAlign = TextAlign.Center)
            Text(body, color = TslColors.TextSecondary, fontSize = 13.sp, lineHeight = 20.sp, textAlign = TextAlign.Center)
            action?.invoke()
        }
    }
}

@Composable
fun TslModeSwitch(
    selected: String,
    demoEnabled: Boolean,
    realEnabled: Boolean,
    onSelect: (String) -> Unit,
) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        listOf("demo" to demoEnabled, "real" to realEnabled).forEach { (mode, enabled) ->
            val active = mode == selected
            val color = accountModeColor(mode)
            Surface(
                modifier = Modifier.weight(1f).height(46.dp),
                shape = RoundedCornerShape(14.dp),
                color = if (active) color.copy(alpha = 0.14f) else TslColors.Surface,
                border = BorderStroke(1.dp, if (active) color.copy(alpha = 0.7f) else TslColors.Border),
                onClick = { if (enabled) onSelect(mode) },
            ) {
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.Center,
                ) {
                    if (mode == "real") {
                        Icon(Icons.Filled.Settings, contentDescription = null, tint = if (enabled) color else TslColors.TextMuted, modifier = Modifier.size(14.dp))
                        Spacer(Modifier.width(6.dp))
                    }
                    Text(
                        accountModeLabel(mode),
                        color = if (enabled) (if (active) color else TslColors.TextSecondary) else TslColors.TextMuted,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                    )
                }
            }
        }
    }
}

@Composable
fun TslSpacer(height: Int = 12) {
    Spacer(Modifier.height(height.dp))
}

fun JSONObject?.row(key: String): JSONObject? = this?.optJSONObject(key)

fun String?.clean(): String = this?.trim().orEmpty()

/** Two-option control. [selectedIndex] null means the server has not reported a choice. */
@Composable
fun TslChoiceRow(options: List<String>, selectedIndex: Int?, onSelect: (Int) -> Unit, enabled: Boolean = true) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        options.forEachIndexed { index, option ->
            val active = index == selectedIndex
            Surface(
                modifier = Modifier.weight(1f).height(44.dp),
                shape = RoundedCornerShape(13.dp),
                color = if (active) TslColors.Accent.copy(alpha = 0.14f) else TslColors.SurfaceLow,
                border = BorderStroke(1.dp, if (active) TslColors.Accent.copy(alpha = 0.65f) else TslColors.BorderSoft),
                onClick = { if (enabled) onSelect(index) },
            ) {
                Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                    Text(
                        option,
                        color = if (active) TslColors.Accent else if (enabled) TslColors.TextSecondary else TslColors.TextMuted,
                        fontSize = 12.sp,
                        fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                    )
                }
            }
        }
    }
}
