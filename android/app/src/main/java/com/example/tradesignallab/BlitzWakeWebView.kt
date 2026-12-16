package com.example.tradesignallab

import android.app.Activity
import android.graphics.Color
import android.view.Gravity
import android.view.ViewGroup
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.TextView
import android.os.Handler
import android.os.Looper
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Performs a real Android WebView visit to the app origin while showing only a
 * simple Arabic wake message. The caller keeps the returned session attached
 * until the backend health probe succeeds or the bounded wake window expires.
 */
object BlitzWakeWebView {
    fun beginVisit(activity: Activity, url: String, pageLoadTimeoutMs: Long): WakeSession? {
        if (activity.isFinishing || activity.isDestroyed) return null
        val attached = CountDownLatch(1)
        var session: WakeSession? = null
        Handler(Looper.getMainLooper()).post {
            try {
                if (activity.isFinishing || activity.isDestroyed) {
                    attached.countDown()
                    return@post
                }
                val root = activity.findViewById<ViewGroup>(android.R.id.content)
                val container = FrameLayout(activity).apply {
                    setBackgroundColor(Color.rgb(7, 17, 31))
                    isClickable = true
                    isFocusable = true
                }
                val webView = WebView(activity).apply {
                    setBackgroundColor(Color.rgb(7, 17, 31))
                    settings.javaScriptEnabled = false
                    settings.domStorageEnabled = false
                    settings.allowFileAccess = false
                    settings.allowContentAccess = false
                    settings.mixedContentMode = android.webkit.WebSettings.MIXED_CONTENT_NEVER_ALLOW
                }
                val failed = AtomicBoolean(false)
                val pageFinished = CountDownLatch(1)
                webView.webViewClient = object : WebViewClient() {
                    override fun onPageFinished(view: WebView?, pageUrl: String?) {
                        pageFinished.countDown()
                    }

                    override fun onReceivedError(
                        view: WebView?,
                        request: WebResourceRequest?,
                        error: WebResourceError?
                    ) {
                        if (request?.isForMainFrame == true) {
                            failed.set(true)
                            pageFinished.countDown()
                        }
                    }

                    override fun onReceivedHttpError(
                        view: WebView?,
                        request: WebResourceRequest?,
                        errorResponse: WebResourceResponse?
                    ) {
                        if (request?.isForMainFrame == true && (errorResponse?.statusCode ?: 0) >= 400) {
                            failed.set(true)
                            pageFinished.countDown()
                        }
                    }
                }
                container.addView(
                    webView,
                    FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT
                    )
                )
                val message = TextView(activity).apply {
                    text = BlitzSleepGate.USER_MESSAGE
                    setTextColor(Color.WHITE)
                    setBackgroundColor(Color.argb(245, 7, 17, 31))
                    isClickable = true
                    isFocusable = true
                    textSize = 18f
                    gravity = Gravity.CENTER
                }
                container.addView(
                    message,
                    FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT
                    )
                )
                root.addView(
                    container,
                    FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT
                    )
                )
                session = WakeSession(container, webView, pageFinished, failed)
                webView.loadUrl(url)
            } catch (_: Exception) {
                session?.close()
            } finally {
                attached.countDown()
            }
        }
        val didAttach = try {
            attached.await(5, TimeUnit.SECONDS)
        } catch (interrupted: InterruptedException) {
            Thread.currentThread().interrupt()
            false
        }
        if (!didAttach) {
            session?.close()
            return null
        }
        val current = session ?: return null
        current.awaitPageLoad(pageLoadTimeoutMs)
        return current
    }

    class WakeSession internal constructor(
        private val container: FrameLayout,
        private val webView: WebView,
        private val pageFinished: CountDownLatch,
        private val failed: AtomicBoolean
    ) : AutoCloseable {
        private val closed = AtomicBoolean(false)

        fun awaitPageLoad(timeoutMs: Long): Boolean = try {
            pageFinished.await(timeoutMs.coerceAtLeast(1L), TimeUnit.MILLISECONDS) && !failed.get()
        } catch (interrupted: InterruptedException) {
            Thread.currentThread().interrupt()
            false
        }

        override fun close() {
            if (!closed.compareAndSet(false, true)) return
            val cleanup = Runnable {
                (container.parent as? ViewGroup)?.removeView(container)
                runCatching { webView.stopLoading() }
                runCatching { webView.destroy() }
            }
            if (Looper.myLooper() == Looper.getMainLooper()) cleanup.run()
            else Handler(Looper.getMainLooper()).post(cleanup)
        }
    }
}
