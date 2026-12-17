package com.example.tradesignallab

import android.content.Context

/**
 * The one notification that is always there: what the project is doing right now.
 *
 * The user asked for a status bar, not a feed. One ongoing line says whether the engine is
 * running and whether a trade is waiting for his approval or being executed automatically,
 * and the only other notification the app is allowed to post is the one that asks him to
 * decide on a trade. Server-slept, server-woke, connection-lost, journal-status and AI-review
 * notices are gone on purpose: they told him nothing he could act on and he deleted them all.
 */
data class EngineStatus(
    val serverReachable: Boolean,
    val armed: Boolean,
    val checked: Boolean = true,
    val researchOnly: Boolean = false,
    val approvalRequired: Boolean = true,
    val pendingCandidate: String = "",
    val note: String = "",
)

data class StatusText(val title: String, val text: String)

object StatusNotification {

    /** Same id the foreground service has always used, so the line never multiplies. */
    const val NOTIFICATION_ID = 8801

    /** How long a note about the user's own action stays on the line. */
    const val NOTE_TTL_MS = 30 * 60_000L

    fun describe(status: EngineStatus): StatusText {
        val note = status.note.trim().replace('\n', ' ').take(140)
        val withNote = { text: String -> if (note.isBlank()) text else "$text\n$note" }
        if (!status.checked) {
            return StatusText("المشروع شغال", withNote("بجرّب أوصل للسيرفر..."))
        }
        if (!status.serverReachable) {
            return StatusText("المشروع واقف", withNote("مش قادر أوصل للسيرفر. هجرّب تاني لوحدي."))
        }
        if (!status.armed) {
            return StatusText("المشروع واقف", withNote("المحرك مش شغال. افتح التطبيق وشغّله."))
        }
        if (status.researchOnly) {
            return StatusText("المشروع شغال · بحث فقط", withNote("مفيش تنفيذ ولا أوامر. بوابة التنفيذ مش مستوفاة."))
        }
        val pending = status.pendingCandidate.trim().take(60)
        if (pending.isNotBlank()) {
            return if (status.approvalRequired) {
                StatusText("صفقة مستنية موافقتك", withNote("$pending · افتح التطبيق عشان توافق أو ترفض"))
            } else {
                StatusText("صفقة بانتظار التنفيذ", withNote("$pending · التنفيذ الآلي مفعّل"))
            }
        }
        return if (status.approvalRequired) {
            StatusText("المشروع شغال", withNote("بيدور على فرصة · كل صفقة بانتظار موافقتك"))
        } else {
            StatusText("المشروع شغال", withNote("بيدور على فرصة · التنفيذ الآلي مفعّل"))
        }
    }
}

/**
 * A short line about the user's own last action, shown on the status line instead of a new
 * notification. An approval that failed must not look like one that went through, and it must
 * not cost him a second notification to find out.
 */
object StatusNote {
    private const val PREFS = "trade_signal_settings"
    private const val KEY_TEXT = "status_note_text"
    private const val KEY_AT = "status_note_at"

    fun record(context: Context, text: String, now: Long = System.currentTimeMillis()) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(KEY_TEXT, text.take(140)).putLong(KEY_AT, now).apply()
    }

    fun read(context: Context, now: Long = System.currentTimeMillis()): String {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val text = prefs.getString(KEY_TEXT, "").orEmpty()
        if (text.isBlank()) return ""
        val at = prefs.getLong(KEY_AT, 0L)
        if (at <= 0L || now - at > StatusNotification.NOTE_TTL_MS) return ""
        return text
    }

    fun clear(context: Context) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .remove(KEY_TEXT).remove(KEY_AT).apply()
    }
}
