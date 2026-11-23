package com.example.tradesignallab

import kotlin.math.ceil

/** Local, calibration-dependent pixel parser. Its output is always an unverified candidate. */
object LiveCandleReconstructor {
    data class Candle(val timestamp: Long, val open: Double, val high: Double, val low: Double, val close: Double) {
        fun toJson(): String = "{\"timestamp\":$timestamp,\"open\":$open,\"high\":$high,\"low\":$low,\"close\":$close}"
    }
    data class Config(
        val roiX: Double, val roiY: Double, val roiWidth: Double, val roiHeight: Double,
        val priceAtTop: Double, val priceAtBottom: Double, val timeframeSeconds: Long,
        val bullishColor: Int, val bearishColor: Int, val tolerance: Double = 65.0,
        val maxCandles: Int = 120
    )

    fun reconstruct(pixels: IntArray, imageWidth: Int, imageHeight: Int, config: Config, nowSeconds: Long): List<Candle> {
        require(imageWidth >= 200 && imageHeight >= 120 && pixels.size == imageWidth * imageHeight) { "حجم إطار الشاشة غير صالح" }
        require(config.roiX >= 0.0 && config.roiY >= 0.0 && config.roiWidth > 0.0 && config.roiHeight > 0.0 &&
            config.roiX + config.roiWidth <= 1.0 && config.roiY + config.roiHeight <= 1.0) { "معايرة منطقة الشارت غير صالحة" }
        require(config.priceAtTop.isFinite() && config.priceAtBottom.isFinite() && config.priceAtTop > config.priceAtBottom) { "يجب أن يكون سعر أعلى الشارت أكبر من سعر أسفله" }
        require(config.timeframeSeconds in setOf(60L, 300L, 900L, 3600L)) { "الفريم غير مدعوم" }
        require(config.tolerance in 20.0..130.0 && config.maxCandles in 60..300) { "إعدادات دقة الألوان غير صالحة" }

        val x0 = (config.roiX * imageWidth).toInt().coerceIn(0, imageWidth - 1)
        val y0 = (config.roiY * imageHeight).toInt().coerceIn(0, imageHeight - 1)
        val x1 = ((config.roiX + config.roiWidth) * imageWidth).toInt().coerceIn(x0 + 1, imageWidth)
        val y1 = ((config.roiY + config.roiHeight) * imageHeight).toInt().coerceIn(y0 + 1, imageHeight)
        val width = x1 - x0; val height = y1 - y0
        require(width >= 160 && height >= 80) { "منطقة الشارت صغيرة جدًا" }

        fun colorDistanceSquared(pixel: Int, target: Int): Int {
            val dr = ((pixel shr 16) and 255) - ((target shr 16) and 255)
            val dg = ((pixel shr 8) and 255) - ((target shr 8) and 255)
            val db = (pixel and 255) - (target and 255)
            return dr * dr + dg * dg + db * db
        }
        val toleranceSquared = (config.tolerance * config.tolerance).toInt()
        require(colorDistanceSquared(config.bullishColor, config.bearishColor) > toleranceSquared * 4) { "ألوان الصعود والهبوط متداخلة" }

        // Store only x-columns that contain pixels matching either candle color.
        val up = Array(width) { ArrayList<Int>() }
        val down = Array(width) { ArrayList<Int>() }
        for (x in 0 until width) {
            val base = (y0 * imageWidth) + x0 + x
            for (y in 0 until height) {
                val pixel = pixels[base + y * imageWidth]
                if (colorDistanceSquared(pixel, config.bullishColor) <= toleranceSquared) up[x].add(y)
                else if (colorDistanceSquared(pixel, config.bearishColor) <= toleranceSquared) down[x].add(y)
            }
        }

        data class Detected(val left: Int, val right: Int, val highY: Int, val lowY: Int, val openY: Int, val closeY: Int)
        val detected = ArrayList<Detected>()
        fun detect(columns: Array<ArrayList<Int>>, bullish: Boolean) {
            var x = 0
            while (x < width) {
                while (x < width && columns[x].isEmpty()) x++
                if (x >= width) break
                val left = x
                while (x + 1 < width && columns[x + 1].isNotEmpty()) x++
                val right = x
                val span = right - left + 1
                if (span <= 18) {
                    val counts = IntArray(height)
                    var minY = height; var maxY = -1
                    for (cx in left..right) for (cy in columns[cx]) {
                        counts[cy]++; if (cy < minY) minY = cy; if (cy > maxY) maxY = cy
                    }
                    val threshold = maxOf(2, ceil(span * 0.45).toInt())
                    var bodyTop = height; var bodyBottom = -1
                    for (cy in 0 until height) if (counts[cy] >= threshold) {
                        if (cy < bodyTop) bodyTop = cy
                        if (cy > bodyBottom) bodyBottom = cy
                    }
                    if (bodyBottom - bodyTop >= 1 && maxY - minY >= 2) {
                        detected.add(Detected(left, right, minY, maxY,
                            if (bullish) bodyBottom else bodyTop,
                            if (bullish) bodyTop else bodyBottom))
                    }
                }
                x++
            }
        }
        detect(up, true); detect(down, false)
        detected.sortBy { it.left }
        for (i in 1 until detected.size) require(detected[i].left > detected[i - 1].right) { "اكتشاف الشموع متداخل؛ عدّل الألوان أو منطقة الشارت" }
        require(detected.size >= 60) { "تم رصد ${detected.size} شمعة فقط؛ يلزم 60 شمعة واضحة على الأقل" }

        val chosen = detected.takeLast(config.maxCandles)
        val scale = (config.priceAtTop - config.priceAtBottom) / (height - 1).coerceAtLeast(1)
        val interval = config.timeframeSeconds
        val rightEdge = (nowSeconds / interval) * interval
        return chosen.mapIndexed { index, candle ->
            fun price(y: Int) = config.priceAtTop - y * scale
            val open = price(candle.openY); val close = price(candle.closeY)
            val high = maxOf(price(candle.highY), open, close)
            val low = minOf(price(candle.lowY), open, close)
            Candle(rightEdge - (chosen.size - index - 1) * interval, open, high, low, close)
        }
    }
}
