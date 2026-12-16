package com.example.tradesignallab

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatMarkdownTest {

    private fun styles(text: String) = ChatMarkdown.parse(text).map { it.style to it.text }

    @Test
    fun `bold markers around a direction become bold text`() {
        assertEquals(
            listOf(
                ChatMarkdown.InlineStyle.PLAIN to "الاتجاه ",
                ChatMarkdown.InlineStyle.BOLD to "BUY",
                ChatMarkdown.InlineStyle.PLAIN to " الآن",
            ),
            styles("الاتجاه **BUY** الآن"),
        )
    }

    @Test
    fun `the underscores form of bold is understood too`() {
        assertEquals(
            listOf(ChatMarkdown.InlineStyle.BOLD to "SELL"),
            styles("__SELL__"),
        )
    }

    @Test
    fun `italic and inline code are separated from the surrounding sentence`() {
        assertEquals(
            listOf(
                ChatMarkdown.InlineStyle.PLAIN to "القيمة ",
                ChatMarkdown.InlineStyle.ITALIC to "تقريبية",
                ChatMarkdown.InlineStyle.PLAIN to " عند ",
                ChatMarkdown.InlineStyle.CODE to "1.0668",
            ),
            styles("القيمة *تقريبية* عند `1.0668`"),
        )
    }

    @Test
    fun `code inside bold keeps the code style`() {
        assertEquals(
            listOf(
                ChatMarkdown.InlineStyle.BOLD to "الحجم ",
                ChatMarkdown.InlineStyle.CODE to "0.01",
            ),
            styles("**الحجم `0.01`**"),
        )
    }

    @Test
    fun `a fenced block is shown as code without its fences`() {
        assertEquals(
            listOf(ChatMarkdown.InlineStyle.CODE to "peak 1241 MB"),
            styles("```\npeak 1241 MB\n```"),
        )
    }

    @Test
    fun `an unmatched marker is left as plain text rather than eaten`() {
        assertEquals(listOf(ChatMarkdown.InlineStyle.PLAIN to "سعر *غير مكتمل"), styles("سعر *غير مكتمل"))
        assertEquals(listOf(ChatMarkdown.InlineStyle.PLAIN to "2 * 3 = 6"), styles("2 * 3 = 6"))
    }

    @Test
    fun `plain text and empty text pass through unchanged`() {
        assertEquals(listOf(ChatMarkdown.InlineStyle.PLAIN to "لا توجد مشكلة حرجة مرصودة."),
            styles("لا توجد مشكلة حرجة مرصودة."))
        assertTrue(ChatMarkdown.parse("").isEmpty())
    }

    @Test
    fun `stripping leaves the words without any marker characters`() {
        val text = "الاتجاه **BUY** عند `1.0668` مع *ملاحظة*"
        assertEquals("الاتجاه BUY عند 1.0668 مع ملاحظة", ChatMarkdown.strip(text))
        assertTrue(ChatMarkdown.strip(text).none { it == '*' || it == '`' || it == '_' })
    }
}
