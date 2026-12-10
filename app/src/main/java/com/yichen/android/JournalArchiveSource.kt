package com.yichen.android

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.BitmapRegionDecoder
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import android.system.Os
import android.system.OsConstants
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import com.chaquo.python.PyException
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import java.io.Closeable
import java.io.IOException
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.roundToInt
import org.json.JSONObject

import com.yichen.android.JournalPageRenderer.Failure
import com.yichen.android.JournalPageRenderer.Frame
import com.yichen.android.JournalPageRenderer.Page
import com.yichen.android.JournalPageRenderer.Region
import com.yichen.android.JournalPageRenderer.RenderedPage

/** Container interpretation is data-only. Images and PDFs are never loaded in a WebView. */
internal class JournalArchiveSource(private val descriptor: ParcelFileDescriptor) : Closeable {
    private val adapter: PyObject
    private val manifest: JSONObject
    val kind: String

    init {
        if (!Python.isStarted()) throw Failure("renderer_unavailable")
        adapter = try {
            Python.getInstance().getModule("mobile_journal_archive").callAttr("open_fd", descriptor.fd)
        } catch (_: PyException) {
            throw Failure("bad_archive")
        }
        try {
            manifest = adapter.callAttr("manifest_json").use { JSONObject(it.toString()) }
            manifest.optString("error").takeIf { it.isNotBlank() }?.let { throw Failure(it) }
            kind = manifest.getString("kind")
        } catch (error: Exception) {
            close()
            if (error is Failure) throw error
            throw Failure("bad_archive")
        }
    }

    override fun close() {
        try {
            adapter.callAttr("close")
        } finally {
            adapter.close()
        }
    }

    fun inspect(): List<Page> = when (kind) {
        "huawei" -> withHuawei { plan, pdf ->
            plan.map { slot -> withHuaweiPage(slot, pdf) { page, _ -> page } }
        }
        "samsung" -> JournalSamsungRenderer(descriptor, ::member).inspect()
        else -> throw Failure("unsupported_format")
    }

    fun read(sourcePage: Int, samsungOrder: String, region: Region, maxEdge: Int, expectedPage: Page?): RenderedPage = when (kind) {
        "huawei" -> withHuawei { plan, pdf ->
            val slot = plan.getOrNull(sourcePage - 1)
                ?: throw Failure(if (expectedPage == null) "page_unavailable" else "source_changed")
            withHuaweiPage(slot, pdf) { page, pdfPage ->
                page.requireMatch(expectedPage)
                page.limitation?.let { throw Failure(it) }
                val frame = JournalPageRenderer.vectorFrame(page, region, maxEdge)
                renderHuawei(slot, page, pdfPage, frame)
            }
        }
        "samsung" -> JournalSamsungRenderer(descriptor, ::member).read(sourcePage, samsungOrder, region, maxEdge, expectedPage)
        else -> throw Failure("unsupported_format")
    }

    private data class HuaweiSlot(
        val number: Int,
        val ratio: Double,
        val source: JSONObject?,
        val pdfIndex: Int?,
    )

    private fun <T> withHuawei(render: (List<HuaweiSlot>, PdfRenderer?) -> T): T {
        val pdf = nullableString(manifest, "pdf")?.let { openEmbeddedJournalPdf(member(it, MAX_PDF_BYTES), "huawei") }
        return try {
            val pdfCount = pdf?.pageCount ?: 0
            if (pdf != null && pdfCount !in 1..500) throw Failure("huawei_pdf_page_limits")
            val pages = manifest.getJSONArray("pages")
            val byNumber = (0 until pages.length()).associate { i ->
                val record = pages.getJSONObject(i)
                record.getInt("number") to record
            }
            val explicit = manifest.getBoolean("explicit")
            val count = max(if (explicit) 0 else pdfCount, byNumber.keys.maxOrNull() ?: 0)
            if (count !in 1..500) throw Failure("page_unavailable")
            val defaultRatio = manifest.getDouble("ratio")
            val slots = (1..count).map { number ->
                val record = byNumber[number]
                val pdfIndex = if (!explicit && number <= pdfCount) number - 1
                    else if (record != null && !record.isNull("pdfIndex")) record.getInt("pdfIndex") else null
                HuaweiSlot(number, record?.getDouble("ratio") ?: defaultRatio, record, pdfIndex)
            }
            render(slots, pdf)
        } finally {
            pdf?.close()
        }
    }

    private inline fun <T> withHuaweiPage(slot: HuaweiSlot, pdf: PdfRenderer?, usePage: (Page, PdfRenderer.Page?) -> T): T {
        val record = slot.source
        val fallbackW = record?.getInt("width") ?: 1000
        val fallbackH = (fallbackW / slot.ratio).roundToInt().coerceAtLeast(1)
        var limitation = record?.let { nullableString(it, "limitation") }
        val pdfIndex = slot.pdfIndex
        if (pdfIndex != null) {
            if (pdf != null && pdfIndex in 0 until pdf.pageCount) {
                return pdf.openPage(pdfIndex).use { pdfPage ->
                    val width = pdfPage.width
                    val height = pdfPage.height
                    val page = if (validPageDimensions(width, height)) Page(slot.number, width, height, limitation)
                        else Page(slot.number, fallbackW, fallbackH, limitation ?: "huawei_page_geometry")
                    usePage(page, pdfPage)
                }
            }
            limitation = limitation ?: "huawei_unbound_pdf"
        }
        if (record == null) limitation = limitation ?: "huawei_missing_page"
        else if (slot.pdfIndex == null && record.optString("paper") !in setOf("base1", "base3")) {
            limitation = limitation ?: "huawei_unsupported_paper"
        }
        // Match the desktop alignment for standalone pages in PDF-backed notes.
        val width = pdf?.openPage(0)?.use { it.width } ?: fallbackW
        val height = (width / slot.ratio).roundToInt().coerceAtLeast(1)
        if (!validPageDimensions(width, height)) limitation = limitation ?: "huawei_page_geometry"
        return usePage(Page(slot.number, width, height, limitation), null)
    }

    private fun validPageDimensions(width: Int, height: Int) = width in 1..200_000 && height in 1..200_000

    private fun renderHuawei(slot: HuaweiSlot, page: Page, pdfPage: PdfRenderer.Page?, frame: Frame): RenderedPage {
        val bitmap = Bitmap.createBitmap(frame.width, frame.height, Bitmap.Config.ARGB_8888)
        try {
            val record = slot.source
            val paper = if (slot.pdfIndex == null) record!!.getLong("color").toInt() or Color.BLACK else Color.WHITE
            bitmap.eraseColor(paper)
            if (pdfPage != null) {
                val transform = Matrix().apply {
                    setScale(frame.scaleX, frame.scaleY)
                    postTranslate(-frame.crop.left * frame.scaleX, -frame.crop.top * frame.scaleY)
                }
                pdfPage.render(bitmap, null, transform, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
            }
            if (record != null) {
                val canvas = Canvas(bitmap)
                frame.project(canvas)
                if (slot.pdfIndex == null && record.getString("paper") == "base3") drawGrid(canvas, page)
                val elements = record.getJSONArray("elements")
                for (i in 0 until elements.length()) drawElement(canvas, page, frame, elements.getJSONObject(i))
                nullableString(record, "ink")?.let {
                    JournalHuaweiInk.draw(canvas, member(it, MAX_INK_BYTES), page.width.toFloat(),
                        page.height.toFloat(), record.getInt("width"), slot.ratio)
                }
            }
            return JournalPageRenderer.encode(bitmap)
        } finally {
            bitmap.recycle()
        }
    }

    private fun drawGrid(canvas: Canvas, page: Page) {
        val width = page.width.toFloat()
        val height = page.height.toFloat()
        val spacing = width * 0.05845f
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0xffdddddd.toInt()
            strokeWidth = width * 0.0013f
        }
        canvas.drawLine(paint.strokeWidth / 2, 0f, paint.strokeWidth / 2, height, paint)
        canvas.drawLine(0f, paint.strokeWidth / 2, width, paint.strokeWidth / 2, paint)
        var x = width * 0.998f
        while (x > spacing / 2) {
            canvas.drawLine(x, 0f, x, height, paint)
            x -= spacing
        }
        var y = spacing
        while (y <= height) {
            canvas.drawLine(0f, y, width, y, paint)
            y += spacing
        }
    }

    private fun drawElement(canvas: Canvas, page: Page, frame: Frame, element: JSONObject) {
        val x = (element.getDouble("x") * page.width).toFloat()
        val y = (element.getDouble("y") * page.height).toFloat()
        val width = (element.getDouble("w") * page.width).toFloat()
        val height = (element.getDouble("h") * page.height).toFloat()
        val angle = Math.toDegrees(element.getDouble("angle")).toFloat()
        val box = RectF(x, y, x + width, y + height)
        val save = canvas.save()
        try {
            canvas.rotate(angle, box.centerX(), box.centerY())
            when (element.getString("kind")) {
                "text" -> drawText(canvas, page.width.toFloat(), box, element)
                "image" -> drawPicture(canvas, frame, box, angle, element.getString("member"))
                else -> throw Failure("huawei_unsupported_layer")
            }
        } finally {
            canvas.restoreToCount(save)
        }
    }

    private fun drawText(canvas: Canvas, width: Float, box: RectF, element: JSONObject) {
        val text = element.getString("text")
        if (text.isBlank()) return
        val size = (element.getDouble("size") * 0.0255 * width).toFloat()
        val padding = width * 0.03f
        val latin = text.all { it.code <= 0xff }
        val paint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
            color = element.getLong("color").toInt()
            textSize = size
            typeface = Typeface.create(if (latin) "sans-serif" else "serif", Typeface.NORMAL)
            textScaleX = if (latin) 0.88f else 1f
        }
        val lines = StaticLayout.Builder.obtain(text, 0, text.length, paint,
            max(box.width() - 2 * padding, size).roundToInt().coerceAtLeast(1))
            .setIncludePad(false)
            .setBreakStrategy(Layout.BREAK_STRATEGY_SIMPLE)
            .setLineSpacing(0f, 1.17f)
            .build()
        val firstBaseline = if (lines.lineCount > 0) lines.getLineBaseline(0) else 0
        canvas.translate(box.left + padding, box.top + padding + size * 0.93f - firstBaseline)
        lines.draw(canvas)
    }

    private fun drawPicture(canvas: Canvas, frame: Frame, box: RectF, angle: Float, path: String) {
        val local = RectF(frame.crop)
        Matrix().apply { setRotate(-angle, box.centerX(), box.centerY()) }.mapRect(local)
        if (!local.intersect(box)) return
        val data = member(path, MAX_PICTURE_BYTES)
        try {
            JournalPageRenderer.checkEmbeddedPhoto(data)
        } catch (_: Failure) {
            throw Failure("huawei_unsupported_picture")
        }
        val decoder = try {
            BitmapRegionDecoder.newInstance(data, 0, data.size)
        } catch (_: IOException) {
            throw Failure("huawei_unsupported_picture")
        } ?: throw Failure("huawei_unsupported_picture")
        try {
            JournalPageRenderer.checkImageSize(decoder.width, decoder.height)
            val sizeX = decoder.width / box.width()
            val sizeY = decoder.height / box.height()
            val left = floor((local.left - box.left) * sizeX).toInt().coerceIn(0, decoder.width - 1)
            val top = floor((local.top - box.top) * sizeY).toInt().coerceIn(0, decoder.height - 1)
            val right = ceil((local.right - box.left) * sizeX).toInt().coerceIn(left + 1, decoder.width)
            val bottom = ceil((local.bottom - box.top) * sizeY).toInt().coerceIn(top + 1, decoder.height)
            val renderW = ceil(local.width() * frame.scaleX).toInt().coerceIn(1, JournalPageRenderer.MAX_EDGE)
            val renderH = ceil(local.height() * frame.scaleY).toInt().coerceIn(1, JournalPageRenderer.MAX_EDGE)
            val options = BitmapFactory.Options().apply {
                inPreferredConfig = Bitmap.Config.ARGB_8888
                inSampleSize = JournalPageRenderer.sampledDownTo(right - left, bottom - top, renderW, renderH)
            }
            val image = decoder.decodeRegion(Rect(left, top, right, bottom), options)
                ?: throw Failure("huawei_unsupported_picture")
            try {
                val bounds = RectF(box.left + left / sizeX, box.top + top / sizeY,
                    box.left + right / sizeX, box.top + bottom / sizeY)
                canvas.drawBitmap(image, null, bounds, Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG))
            } finally {
                image.recycle()
            }
        } finally {
            decoder.recycle()
        }
    }

    private fun member(path: String, limit: Int): ByteArray {
        try {
            return adapter.callAttr("read_member", path, limit).use { it.toJava(ByteArray::class.java) }
        } catch (_: PyException) {
            throw Failure("invalid_archive_member")
        }
    }

    private fun nullableString(record: JSONObject, key: String): String? =
        if (record.isNull(key)) null else record.getString(key)

    private companion object {
        const val MAX_PDF_BYTES = 24 * 1024 * 1024
        const val MAX_INK_BYTES = 12 * 1024 * 1024
        const val MAX_PICTURE_BYTES = 12 * 1024 * 1024
    }
}

internal fun openEmbeddedJournalPdf(data: ByteArray, format: String): PdfRenderer {
    val fd = Os.memfd_create("journal-paper", OsConstants.MFD_CLOEXEC)
    try {
        var position = 0
        while (position < data.size) {
            val written = Os.write(fd, data, position, data.size - position)
            if (written <= 0) throw Failure("${format}_pdf_unreadable")
            position += written
        }
        Os.lseek(fd, 0, OsConstants.SEEK_SET)
        val owned = ParcelFileDescriptor.dup(fd)
        try {
            // PdfRenderer owns the duplicate only on success; never write a backing file.
            return PdfRenderer(owned)
        } catch (_: SecurityException) {
            owned.close()
            throw Failure("${format}_pdf_protected")
        } catch (_: IOException) {
            owned.close()
            throw Failure("${format}_pdf_unreadable")
        } catch (error: RuntimeException) {
            owned.close()
            throw error
        }
    } finally {
        Os.close(fd)
    }
}
