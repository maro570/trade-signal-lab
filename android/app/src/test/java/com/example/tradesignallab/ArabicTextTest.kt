package com.example.tradesignallab

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * Guards the Arabic copy against the mistake that reached the user twice: an English word dropped
 * into the middle of an Arabic sentence. Arabic and Latin run in opposite directions, so the
 * sentence reorders itself around the Latin word and reads wrong. Account modes are said in
 * Arabic instead, and this test keeps them that way.
 *
 * It scans the shipped sources rather than a list of strings, so a new line is covered the day it
 * is written.
 */
class ArabicTextTest {

    private val forbidden = listOf("Demo", "Real", "DEMO", "REAL", "Buy", "Sell", "Long", "Short")

    @Test
    fun noEnglishWordSitsInsideAnArabicSentence() {
        val arabic = Regex("[\\u0600-\\u06FF]")
        val root = File("src/main/java/com/example/tradesignallab")
        assertTrue("source root not found at ${root.absolutePath}", root.isDirectory)

        val offenders = mutableListOf<String>()
        root.walkTopDown().filter { it.isFile && it.extension == "kt" }.forEach { file ->
            file.readLines().forEachIndexed { index, line ->
                if (!arabic.containsMatchIn(line)) return@forEachIndexed
                // Only quoted copy reaches the screen; identifiers and keys stay as they are.
                val quoted = Regex("\"([^\"\\\\]*(?:\\\\.[^\"\\\\]*)*)\"").findAll(line)
                    .map { it.groupValues[1] }
                    .filter { arabic.containsMatchIn(it) }
                quoted.forEach { text ->
                    forbidden.forEach { word ->
                        if (Regex("\\b$word\\b").containsMatchIn(text)) {
                            offenders += "${file.name}:${index + 1}: $word in \"${text.take(70)}\""
                        }
                    }
                }
            }
        }

        assertTrue(
            "Arabic copy must not contain an English word mid-sentence:\n" + offenders.joinToString("\n"),
            offenders.isEmpty(),
        )
    }
}
