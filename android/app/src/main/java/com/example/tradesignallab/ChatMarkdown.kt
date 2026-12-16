package com.example.tradesignallab

/**
 * The chat renders model replies, and models answer in Markdown. Printing that raw shows
 * `**BUY**` with the asterisks still around it, so the markers are parsed into styled
 * spans here instead of leaking into the text the user reads.
 *
 * Only the inline markers a chat model actually emits are handled: **bold**, __bold__,
 * *italic*, _italic_ and `code`. Anything unmatched is left as plain text rather than
 * being silently eaten, and fenced code blocks are shown as code without their fences.
 */
object ChatMarkdown {

    enum class InlineStyle { PLAIN, BOLD, ITALIC, CODE }

    data class Segment(val text: String, val style: InlineStyle)

    fun parse(text: String): List<Segment> {
        if (text.isEmpty()) return emptyList()
        val segments = mutableListOf<Segment>()
        val plain = StringBuilder()
        var index = 0

        fun flush() {
            if (plain.isNotEmpty()) {
                segments += Segment(plain.toString(), InlineStyle.PLAIN)
                plain.clear()
            }
        }

        fun add(value: String, style: InlineStyle) {
            if (value.isEmpty()) return
            val last = segments.lastOrNull()
            if (last != null && last.style == style) {
                segments[segments.lastIndex] = last.copy(text = last.text + value)
            } else {
                segments += Segment(value, style)
            }
        }

        while (index < text.length) {
            val ch = text[index]
            // Fenced block: ```code``` -> code span without the fences.
            if (text.startsWith("```", index)) {
                val close = text.indexOf("```", index + 3)
                if (close > index) {
                    flush()
                    add(text.substring(index + 3, close).trim('\n'), InlineStyle.CODE)
                    index = close + 3
                    continue
                }
            }
            if (ch == '`') {
                val close = text.indexOf('`', index + 1)
                if (close > index + 1) {
                    flush()
                    add(text.substring(index + 1, close), InlineStyle.CODE)
                    index = close + 1
                    continue
                }
            }
            if (text.startsWith("**", index) || text.startsWith("__", index)) {
                val marker = text.substring(index, index + 2)
                val close = text.indexOf(marker, index + 2)
                if (close > index + 2) {
                    flush()
                    addInline(text.substring(index + 2, close), InlineStyle.BOLD, ::add)
                    index = close + 2
                    continue
                }
            }
            if (ch == '*' || ch == '_') {
                val close = text.indexOf(ch, index + 1)
                if (close > index + 1) {
                    flush()
                    addInline(text.substring(index + 1, close), InlineStyle.ITALIC, ::add)
                    index = close + 1
                    continue
                }
            }
            plain.append(ch)
            index++
        }
        flush()
        return segments
    }

    /** The same text with the markers removed, for places that cannot style spans. */
    fun strip(text: String): String = parse(text).joinToString("") { it.text }

    private fun addInline(
        inner: String,
        style: InlineStyle,
        add: (String, InlineStyle) -> Unit,
    ) {
        // Bold text may itself carry `code`; those runs keep the code style.
        for (segment in parse(inner)) {
            add(segment.text, if (segment.style == InlineStyle.PLAIN) style else segment.style)
        }
    }
}
