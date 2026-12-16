package com.example.tradesignallab

import android.graphics.Bitmap
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onRoot
import com.example.tradesignallab.ui.TslHomeScreen
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File
import java.io.FileOutputStream

/**
 * Renders the home card the way the phone draws it and writes a PNG per state, so a
 * layout change can be looked at rather than argued about. Runs on the JVM through
 * Robolectric; the files land beside the test results, which the existing CI step
 * already uploads, so no workflow change is needed to look at them.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], qualifiers = "w411dp-h891dp-xxhdpi")
class HomeCardScreenshotTest {

    @get:Rule
    val compose = createComposeRule()

    private fun snapshot() = JSONObject()
        .put("equity", "1284.55")
        .put("free_margin", "1190.20")
        .put("used_margin", "94.35")
        .put("currency", "USD")
        .put("open_positions", JSONArray())

    private fun render(armed: Boolean, fileName: String) {
        // The card carries progress animations that never settle, so the test clock is
        // driven by hand: waitForIdle with an auto-advancing clock never returns.
        compose.mainClock.autoAdvance = false
        compose.setContent {
            MaterialTheme {
                Surface(color = Color(0xFF050D17), modifier = Modifier.fillMaxSize()) {
                    TslHomeScreen(
                        accountMode = "demo",
                        currency = "USD",
                        snapshot = snapshot(),
                        lastUpdate = "20:31:04",
                        monitorLine = if (armed) "المراقبة شغالة · Demo" else "المراقبة متوقفة · Demo",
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
                        controlNote = if (armed) "تم تشغيل DEMO. كل صفقة تنتظر موافقتك قبل الإرسال. فحص جميع الأصول مفعّل." else "",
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
        compose.mainClock.advanceTimeByFrame()
        compose.mainClock.advanceTimeBy(500)
        val bitmap = compose.onRoot().captureToImage().asAndroidBitmap()
        val dir = File("build/test-results/testDebugUnitTest/screenshots").apply { mkdirs() }
        FileOutputStream(File(dir, fileName)).use {
            bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)
        }
    }

    @Test
    fun disarmedHomeCardRenders() = render(armed = false, fileName = "home-disarmed.png")

    @Test
    fun armedHomeCardRenders() = render(armed = true, fileName = "home-armed.png")
}
