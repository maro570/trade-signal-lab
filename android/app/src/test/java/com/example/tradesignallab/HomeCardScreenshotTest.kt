package com.example.tradesignallab

import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import android.view.View
import androidx.activity.ComponentActivity
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.ComposeView
import com.example.tradesignallab.ui.TslHomeScreen
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File
import java.io.FileOutputStream

/**
 * Draws the home card the way the phone draws it and writes a PNG per state, so a layout
 * change can be looked at rather than argued about.
 *
 * The view is composed into a real ComposeView and drawn to a canvas instead of going
 * through the Compose test rule: the card contains progress animations that never settle,
 * and every idle wait in that rule times out on them. Drawing needs no idle.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h891dp-xxhdpi")
class HomeCardScreenshotTest {

    private val density = 3

    private fun snapshot() = JSONObject()
        .put("equity", "1284.55")
        .put("free_margin", "1190.20")
        .put("used_margin", "94.35")
        .put("currency", "USD")
        .put("open_positions", JSONArray())

    private fun render(armed: Boolean, fileName: String) {
        val controller = Robolectric.buildActivity(ComponentActivity::class.java).setup()
        val activity = controller.get()
        val view = ComposeView(activity).apply {
            setContent {
                MaterialTheme {
                    Surface(color = Color(0xFF050D17), modifier = Modifier.fillMaxSize()) {
                        TslHomeScreen(
                            accountMode = "demo",
                            currency = "USD",
                            snapshot = snapshot(),
                            lastUpdate = "20:31:04",
                            monitorLine = if (armed) "المراقبة شغالة · تحديث صحة الخادم ناجح." else "المراقبة متوقفة · في انتظار التشغيل.",
                            // Deliberately healthy in both states: the dot follows the monitor
                            // state, so the disarmed render proves a stopped monitor is not green.
                            monitorHealthy = true,
                            candidate = null,
                            candidateNotice = "",
                            candidateBusy = false,
                            readinessConfirmed = null,
                            readinessTotal = null,
                            bestSignal = null,
                            bestSignalNote = "",
                            todayPnl = "0.00",
                            tradesCount = 0,
                            chatUnread = 0,
                            sleepNote = "",
                            onApprove = {},
                            onReject = {},
                            onOpenTrades = {},
                            onOpenPerformance = {},
                            onOpenChat = {},
                            onOpenAlerts = {},
                            armed = armed,
                            armedKnown = true,
                            controlBusy = false,
                            controlNote = if (armed)
                                "تم تشغيل الحساب التجريبي. كل صفقة تنتظر موافقتك قبل الإرسال. فحص جميع الأصول مفعّل."
                            else "",
                            onSelectMode = {},
                            onToggleMonitoring = {},
                            onManageTrading = {},
                            autoExecute = false,
                            realLocked = false,
                            realLockNote = "",
                            onSetAutoExecute = {},
                        )
                    }
                }
            }
        }
        activity.setContentView(view)
        shadowOf(Looper.getMainLooper()).idle()

        val width = 411 * density
        val height = 891 * density
        view.measure(
            View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY),
        )
        view.layout(0, 0, width, height)
        shadowOf(Looper.getMainLooper()).idle()

        val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        view.draw(Canvas(bitmap))
        val dir = File("build/test-results/testDebugUnitTest/screenshots").apply { mkdirs() }
        FileOutputStream(File(dir, fileName)).use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    @Test
    fun armedHomeCardRenders() = render(armed = true, fileName = "home-armed.png")

    @Test
    fun disarmedHomeCardRenders() = render(armed = false, fileName = "home-disarmed.png")
}
