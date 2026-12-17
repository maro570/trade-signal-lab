package com.example.tradesignallab

/**
 * How to talk about a result over a sample that cannot carry a verdict.
 *
 * Six closed trades and a win rate on screen invites a conclusion the sample cannot
 * support. The count and the reading travel together: below fifty it says there is no
 * verdict yet, and it never prints a percentage as if it meant something on its own.
 * The thresholds match the server's `sample_verdict` so the app and the ledger cannot
 * disagree about what a sample can say.
 */
data class SampleReading(val settled: Int, val required: Int, val statement: String)

object SampleWording {
    const val FIRST_READ = 50
    const val FIRM_READ = 100

    fun describe(settled: Int): SampleReading {
        val count = if (settled < 0) 0 else settled
        return when {
            count < FIRST_READ -> SampleReading(
                count, FIRST_READ,
                "$count صفقة مغلقة · العينة صغيرة، مفيش حكم على النظام لسه",
            )
            count < FIRM_READ -> SampleReading(
                count, FIRST_READ,
                "$count صفقة مغلقة · قراءة أولية، والرقم لسه ممكن يتغير",
            )
            else -> SampleReading(
                count, FIRST_READ,
                "$count صفقة مغلقة · العينة كافية للقراءة، ولسه على سوق واحد",
            )
        }
    }
}
