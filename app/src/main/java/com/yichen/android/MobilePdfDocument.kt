package com.yichen.android

import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.pdf.PdfDocument
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.OutputStream
import java.util.Locale
import org.json.JSONObject

/** Text-only A4 document. The Android font fallback and line breaker also handle CJK. */
internal object MobilePdfDocument {
    private const val WIDTH = 595
    private const val HEIGHT = 842
    private const val MARGIN = 52
    private const val TEXT_WIDTH = WIDTH - 2 * MARGIN
    private const val HEADING_GAP = 18

    fun build(content: JSONObject, checkCurrent: () -> Unit): ByteArray {
        if (content.keys().asSequence().toSet() != setOf("title", "text"))
            throw JournalExportFailure("arguments_invalid")
        val title = textField(content, "title", 120, multiline = false)
        val body = textField(content, "text", 20_000, multiline = true)
            .replace("\r\n", "\n").replace('\r', '\n').replace('\u2028', '\n').replace('\u2029', '\n')
        checkCurrent()

        val heading = layout(title, paint(22f, Typeface.BOLD))
        val bodyPaint = paint(12f, Typeface.NORMAL)
        val lines = layout(body, bodyPaint)
        val pdf = PdfDocument()
        try {
            var first = 0
            var pageNumber = 1
            while (first < lines.lineCount) {
                checkCurrent()
                val bodyTop = if (first == 0) MARGIN + heading.height + HEADING_GAP else MARGIN
                val available = HEIGHT - MARGIN - bodyTop
                val start = lines.getLineStart(first)
                var end = fitPageEnd(first, lines.lineCount, available, lines::getLineTop)
                var bodyPage: StaticLayout
                while (true) {
                    if (end <= first) throw JournalExportFailure("export_invalid")
                    val nextStart = lines.getLineEnd(end - 1)
                    // At a page break the consumed newline is already represented by moving pages.
                    val visibleEnd = if (end < lines.lineCount && nextStart > start && body[nextStart - 1] == '\n')
                        nextStart - 1 else nextStart
                    bodyPage = layout(body.substring(start, visibleEnd), bodyPaint)
                    // Reshaping a page range adds its own font padding. Fit the actual drawn layout.
                    if (bodyPage.height <= available) break
                    end--
                }
                val page = pdf.startPage(PdfDocument.PageInfo.Builder(WIDTH, HEIGHT, pageNumber).create())
                try {
                    if (first == 0) draw(page.canvas, heading, MARGIN)
                    draw(page.canvas, bodyPage, bodyTop)
                } finally {
                    pdf.finishPage(page)
                }
                first = end
                pageNumber++
            }
            checkCurrent()
            val output = PdfOutput()
            try {
                pdf.writeTo(output)
            } catch (_: IOException) {
                throw JournalExportFailure(if (output.exceeded) "export_too_large" else "export_invalid")
            }
            checkCurrent()
            return output.result()
        } finally {
            pdf.close()
        }
    }

    private fun textField(content: JSONObject, key: String, max: Int, multiline: Boolean): String {
        val value = content.opt(key) as? String ?: throw JournalExportFailure("arguments_invalid")
        if (value.length > max * 2 || value.isBlank() || value.codePointCount(0, value.length) !in 1..max ||
            value.codePoints().anyMatch { code ->
                code in 0xD800..0xDFFF ||
                    Character.isISOControl(code) && (!multiline || code != 9 && code != 10 && code != 13) ||
                    !multiline && (code == 0x2028 || code == 0x2029)
            }) throw JournalExportFailure("arguments_invalid")
        return value
    }

    private fun paint(size: Float, style: Int) = TextPaint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG).apply {
        textSize = size
        typeface = Typeface.create("sans-serif", style)
        textLocale = Locale.SIMPLIFIED_CHINESE
    }

    private fun layout(text: String, paint: TextPaint): StaticLayout =
        StaticLayout.Builder.obtain(text, 0, text.length, paint, TEXT_WIDTH)
            .setIncludePad(true)
            .setUseLineSpacingFromFallbacks(true)
            .setLineSpacing(4f, 1f)
            .setBreakStrategy(Layout.BREAK_STRATEGY_SIMPLE)
            .setHyphenationFrequency(Layout.HYPHENATION_FREQUENCY_NONE)
            .build().also { layout ->
                if (layout.lineCount == 0 || layout.getLineEnd(layout.lineCount - 1) != text.length)
                    throw JournalExportFailure("export_invalid")
            }

    internal fun fitPageEnd(first: Int, count: Int, available: Int, lineTop: (Int) -> Int): Int {
        val bottom = lineTop(first) + available
        var end = first
        while (end < count && lineTop(end + 1) <= bottom) end++
        return end
    }

    private fun draw(canvas: Canvas, layout: StaticLayout, top: Int) {
        // Reject an overfull cluster rather than silently drawing outside the paper.
        for (line in 0 until layout.lineCount) {
            if (layout.getLineLeft(line) < -MARGIN || layout.getLineRight(line) > TEXT_WIDTH + MARGIN)
                throw JournalExportFailure("export_invalid")
        }
        val state = canvas.save()
        try {
            canvas.translate(MARGIN.toFloat(), top.toFloat())
            layout.draw(canvas)
        } finally {
            canvas.restoreToCount(state)
        }
    }

    private class PdfOutput : OutputStream() {
        private val bytes = ByteArrayOutputStream()
        var exceeded = false
            private set

        private fun reserve(size: Int) {
            if (exceeded || size > MobileJournalExports.MAX_BYTES - bytes.size()) {
                exceeded = true
                throw IOException("export_too_large")
            }
        }

        override fun write(value: Int) {
            reserve(1)
            bytes.write(value)
        }

        override fun write(data: ByteArray, offset: Int, length: Int) {
            reserve(length)
            bytes.write(data, offset, length)
        }

        fun result(): ByteArray {
            if (exceeded) throw JournalExportFailure("export_too_large")
            val value = bytes.toByteArray()
            val end = value.indexOfLast { it != 10.toByte() && it != 13.toByte() && it != 32.toByte() } + 1
            if (end < 10 || String(value, 0, 5, Charsets.US_ASCII) != "%PDF-" ||
                String(value, end - 5, 5, Charsets.US_ASCII) != "%%EOF")
                throw JournalExportFailure("export_invalid")
            return value
        }
    }
}
