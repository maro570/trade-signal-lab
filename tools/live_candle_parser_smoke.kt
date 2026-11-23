import com.example.tradesignallab.LiveCandleReconstructor
fun main() {
  val w=900; val h=220
  val px=IntArray(w*h) { 0xff202020.toInt() }
  val green=0xff00c878.toInt(); val red=0xffff5050.toInt()
  for (i in 0 until 70) {
    val x=5+i*12; val bullish=i%2==0
    val top=30+(i%12)*3; val bottom=top+70
    val bodyTop=top+18; val bodyBottom=top+48
    val c=if (bullish) green else red
    for (xx in x until x+5) {
      for (yy in top..bottom) px[yy*w+xx]=c
    }
    // overlay body shape with same candle color; parser's row-count identifies full body
    for (xx in x until x+5) for (yy in bodyTop..bodyBottom) px[yy*w+xx]=c
  }
  val candles=LiveCandleReconstructor.reconstruct(px,w,h,LiveCandleReconstructor.Config(0.0,0.0,1.0,1.0,2.0,1.0,60,green,red),1800000000L)
  check(candles.size==70) { "got ${candles.size}" }
  check(candles.zipWithNext().all { it.first.timestamp < it.second.timestamp })
  println("synthetic parser smoke passed: ${candles.size} candles")
}
