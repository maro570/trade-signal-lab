package com.example.tradesignallab

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.view.View
import android.widget.RemoteViews
import org.json.JSONObject

class TradeDashboardWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        ids.forEach { updateOne(context, manager, it) }
    }

    override fun onReceive(context: Context, intent: Intent) {
        super.onReceive(context, intent)
        if (intent.action == ACTION_REFRESH) updateAll(context)
    }

    companion object {
        const val ACTION_REFRESH = "com.example.tradesignallab.WIDGET_REFRESH"

        fun updateAll(context: Context) {
            val manager = AppWidgetManager.getInstance(context)
            val ids = manager.getAppWidgetIds(ComponentName(context, TradeDashboardWidget::class.java))
            ids.forEach { updateOne(context, manager, it) }
        }

        private fun updateOne(context: Context, manager: AppWidgetManager, widgetId: Int) {
            val prefs = context.getSharedPreferences("trade_signal_settings", Context.MODE_PRIVATE)
            val views = RemoteViews(context.packageName, R.layout.widget_trade_dashboard)
            val connected = prefs.getBoolean("last_server_connected", false)
            val account = prefs.getString("live_account_mode", "demo")?.lowercase() ?: "demo"
            val accountLabel = if (account == "real") "الحساب الحقيقي" else "الحساب التجريبي"
            val running = prefs.getBoolean("live_auto_monitor_enabled", false)
            val researchOnly = prefs.getBoolean("live_research_only", false)
            val executionBlocker = prefs.getString("live_execution_blocker", "").orEmpty().take(120)
            val candidate = runCatching { JSONObject(prefs.getString("widget_pending_candidate", "{}") ?: "{}") }.getOrDefault(JSONObject())
            val candidateId = candidate.optString("candidate_id")
            val candidateMode = candidate.optString("account_mode").lowercase()
            val hasCandidate = candidateId.isNotBlank()
            val canDecideFromWidget = hasCandidate && candidateMode == "demo" && candidateMode == account && !researchOnly

            views.setTextViewText(R.id.widget_connection, if (connected) "● متصل" else "● غير متصل")
            views.setTextColor(R.id.widget_connection, if (connected) 0xFF46DDB0.toInt() else 0xFFFF7888.toInt())
            views.setTextViewText(R.id.widget_account, "Exness • $accountLabel")
            views.setTextViewText(R.id.widget_balance, "الرصيد: " + (prefs.getString("widget_balance_" + account, "—") ?: "—"))
            views.setTextViewText(R.id.widget_engine, when { !running -> "المراقبة متوقفة"; researchOnly -> "بحث فقط • لا تداول"; else -> "المراقبة تعمل" })
            views.setTextViewText(R.id.widget_candidate, if (researchOnly) { "وضع بحث فقط • لا توجد أوامر تداول" + if (executionBlocker.isNotBlank()) "\n$executionBlocker" else "" } else if (hasCandidate) {
                "${if (candidateMode == "real") "الحساب الحقيقي" else "الحساب التجريبي"} • ${candidate.optString("instrument")}  •  ${candidate.optString("side").uppercase()}  •  ${candidate.optString("timeframe")}\nقوة ${candidate.optInt("score")}/100"
            } else "لا توجد صفقة تنتظر موافقتك")
            views.setViewVisibility(R.id.widget_approve, if (canDecideFromWidget) View.VISIBLE else View.GONE)
            views.setViewVisibility(R.id.widget_reject, if (canDecideFromWidget) View.VISIBLE else View.GONE)

            val open = PendingIntent.getActivity(context, 8808,
                Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
            views.setOnClickPendingIntent(R.id.widget_root, open)
            if (canDecideFromWidget) {
                val approveIntent = Intent(context, TradeOpportunityActionReceiver::class.java)
                    .setAction(TradeOpportunityService.ACTION_APPROVE)
                    .putExtra(TradeOpportunityService.EXTRA_CANDIDATE_ID, candidateId).putExtra("account_mode", candidateMode)
                val rejectIntent = Intent(context, TradeOpportunityActionReceiver::class.java)
                    .setAction(TradeOpportunityService.ACTION_REJECT)
                    .putExtra(TradeOpportunityService.EXTRA_CANDIDATE_ID, candidateId).putExtra("account_mode", candidateMode)
                views.setOnClickPendingIntent(R.id.widget_approve, PendingIntent.getBroadcast(context, candidateId.hashCode(),
                    approveIntent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
                views.setOnClickPendingIntent(R.id.widget_reject, PendingIntent.getBroadcast(context, candidateId.hashCode() xor 0x55aa,
                    rejectIntent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE))
            }
            manager.updateAppWidget(widgetId, views)
        }
    }
}
