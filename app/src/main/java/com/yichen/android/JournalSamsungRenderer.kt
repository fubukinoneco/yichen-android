package com.yichen.android

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import android.system.Os
import android.system.OsConstants
import dalvik.system.BaseDexClassLoader
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.Callable
import java.util.concurrent.ExecutionException
import java.util.concurrent.Future
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.min
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

import com.yichen.android.JournalPageRenderer.Failure
import com.yichen.android.JournalPageRenderer.Frame
import com.yichen.android.JournalPageRenderer.Page
import com.yichen.android.JournalPageRenderer.Region
import com.yichen.android.JournalPageRenderer.RenderedPage

/** Executes only the signed, separately distributed renderer. It has no JNI entry point. */
internal class JournalSamsungRenderer(
    private val source: ParcelFileDescriptor,
    private val member: (String, Int) -> ByteArray,
) {
    fun inspect(): List<Page> = packet {
        val metadata = JSONObject(String(invoke(listOf("inspect"), MAX_HEADER_BYTES), Charsets.UTF_8))
        checkError(metadata)
        val pages = metadata.getJSONArray("pages")
        if (pages.length() !in 1..500) throw Failure("samsung_page_limits")
        (0 until pages.length()).map { index ->
            val page = pages.getJSONObject(index)
            val limitation = if (page.isNull("limitation")) null else validCode(page.getString("limitation"))
            Page(index + 1, page.getInt("width").coerceIn(1, 200_000), page.getInt("height").coerceIn(1, 200_000), limitation)
        }
    }

    fun read(page: Int, order: String, region: Region, edge: Int, expectedPage: Page?): RenderedPage = packet {
        val wire = invoke(listOf("render", page.toString(), order, region.left.toString(), region.top.toString(),
            region.right.toString(), region.bottom.toString(), edge.toString()), MAX_HEADER_BYTES + MAX_PNG_BYTES + 4)
        if (wire.size < 4) throw Failure("samsung_invalid_response")
        val headerBytes = ByteBuffer.wrap(wire).int
        if (headerBytes !in 2..MAX_HEADER_BYTES || wire.size < 4 + headerBytes) {
            throw Failure("samsung_invalid_response")
        }
        val header = JSONObject(String(wire, 4, headerBytes, Charsets.UTF_8))
        if (expectedPage != null && header.optString("error") == "page_unavailable") throw Failure("source_changed")
        checkError(header)
        val warning = if (header.isNull("warning")) null else
            header.getString("warning").takeIf { it == "samsung_text_approximation" }
                ?: throw Failure("samsung_invalid_response")
        val pageWidth = header.getInt("pageWidth")
        val pageHeight = header.getInt("pageHeight")
        val width = header.getInt("width")
        val height = header.getInt("height")
        if (pageWidth !in 1..200_000 || pageHeight !in 1..200_000 || width !in 1..edge || height !in 1..edge ||
            width.toLong() * height > 4_194_304L) throw Failure("samsung_invalid_response")
        Page(page, pageWidth, pageHeight).requireMatch(expectedPage)
        val png = wire.copyOfRange(4 + headerBytes, wire.size)
        val pngHeader = if (png.size in 33..MAX_PNG_BYTES) ByteBuffer.wrap(png) else
            throw Failure("samsung_invalid_response")
        if (pngHeader.long != PNG_MAGIC || pngHeader.int != 13 || pngHeader.int != 0x49484452 ||
            pngHeader.int != width || pngHeader.int != height) throw Failure("samsung_invalid_response")
        JournalPageRenderer.checkEmbeddedPhoto(png)
        val paper = header.getJSONArray("paper")
        if (paper.length() == 0) return@packet RenderedPage(png, "image/png", width, height, warning)
        if (paper.length() > 8) throw Failure("samsung_pdf_limits")
        val crop = RectF((region.left * pageWidth).toFloat(), (region.top * pageHeight).toFloat(),
            (region.right * pageWidth).toFloat(), (region.bottom * pageHeight).toFloat())
        val frame = Frame(crop, width, height)
        composite(frame, header.getInt("background"), paper, png).copy(warning = warning)
    }

    private fun composite(frame: Frame, background: Int, paper: JSONArray, png: ByteArray): RenderedPage {
        val surface = Bitmap.createBitmap(frame.width, frame.height, Bitmap.Config.ARGB_8888)
        try {
            surface.eraseColor(background or Color.BLACK)
            for (i in 0 until paper.length()) {
                val layer = paper.getJSONObject(i)
                val rect = layer.getJSONArray("rect")
                if (rect.length() != 4) throw Failure("samsung_unbound_pdf")
                val area = RectF(rect.getDouble(0).toFloat(), rect.getDouble(1).toFloat(),
                    rect.getDouble(2).toFloat(), rect.getDouble(3).toFloat())
                if (area.isEmpty || listOf(area.left, area.top, area.right, area.bottom).any { !it.isFinite() }) {
                    throw Failure("samsung_unbound_pdf")
                }
                val asset = member(layer.getString("member"), 24 * 1024 * 1024)
                openEmbeddedJournalPdf(asset, "samsung").use { pdf ->
                    val index = layer.getInt("index")
                    if (index !in 0 until pdf.pageCount || pdf.pageCount > 500) throw Failure("samsung_unbound_pdf")
                    pdf.openPage(index).use { page -> drawPaperPage(surface, frame, area, page) }
                }
            }
            val overlay = BitmapFactory.decodeByteArray(png, 0, png.size) ?: throw Failure("samsung_render_failed")
            try {
                Canvas(surface).drawBitmap(overlay, 0f, 0f, null)
                return JournalPageRenderer.encode(surface)
            } finally {
                overlay.recycle()
            }
        } finally {
            surface.recycle()
        }
    }

    private fun drawPaperPage(surface: Bitmap, frame: Frame, area: RectF, page: PdfRenderer.Page) {
        if (page.width !in 1..200_000 || page.height !in 1..200_000) throw Failure("samsung_pdf_limits")
        val fit = min(area.width() / page.width, area.height() / page.height)
        val x = area.centerX() - page.width * fit / 2
        val y = area.centerY() - page.height * fit / 2
        val pageBounds = RectF(x, y, x + page.width * fit, y + page.height * fit)
        if (!pageBounds.intersect(frame.crop)) return
        val rect = Rect(
            floor((pageBounds.left - frame.crop.left) * frame.scaleX).toInt().coerceIn(0, frame.width),
            floor((pageBounds.top - frame.crop.top) * frame.scaleY).toInt().coerceIn(0, frame.height),
            ceil((pageBounds.right - frame.crop.left) * frame.scaleX).toInt().coerceIn(0, frame.width),
            ceil((pageBounds.bottom - frame.crop.top) * frame.scaleY).toInt().coerceIn(0, frame.height),
        )
        if (rect.isEmpty) return
        val matrix = Matrix().apply {
            setScale(fit * frame.scaleX, fit * frame.scaleY)
            postTranslate((x - frame.crop.left) * frame.scaleX, (y - frame.crop.top) * frame.scaleY)
        }
        page.render(surface, rect, matrix, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
    }

    private fun invoke(arguments: List<String>, outputLimit: Int): ByteArray {
        val loader = JournalSamsungRenderer::class.java.classLoader as? BaseDexClassLoader
        val absolute = loader?.findLibrary("yichen_journal_sdocx") ?: throw Failure("samsung_renderer_unavailable")
        val executable = File(absolute)
        if (!executable.isAbsolute || executable.name != "libyichen_journal_sdocx.so" ||
            !executable.isFile || !executable.canExecute()) throw Failure("samsung_renderer_unavailable")
        Os.lseek(source.fileDescriptor, 0, OsConstants.SEEK_SET)
        val duplicate = ParcelFileDescriptor.dup(source.fileDescriptor)
        val process = try {
            ProcessBuilder(listOf(absolute) + arguments)
                .redirectError(File("/dev/null"))
                .apply { environment().clear() }
                .start()
        } catch (_: IOException) {
            duplicate.close()
            throw Failure("samsung_renderer_unavailable")
        }
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(20)
        fun remaining(): Long = (deadline - System.nanoTime()).coerceAtLeast(0)
        var writer: Future<Unit>? = null
        var reader: Future<ByteArray>? = null
        try {
            val write = workers.submit(Callable<Unit> {
                ParcelFileDescriptor.AutoCloseInputStream(duplicate).use { input ->
                    process.outputStream.use { output ->
                        val chunk = ByteArray(32 * 1024)
                        var total = 0L
                        while (true) {
                            val count = input.read(chunk)
                            if (count < 0) break
                            total += count
                            if (total > JournalPageRenderer.MAX_SOURCE_BYTES) throw Failure("source_too_large")
                            output.write(chunk, 0, count)
                        }
                    }
                }
            })
            writer = write
            val read = workers.submit(Callable {
                process.inputStream.use { input ->
                    val out = ByteArrayOutputStream(32 * 1024)
                    val chunk = ByteArray(32 * 1024)
                    while (true) {
                        val count = input.read(chunk)
                        if (count < 0) break
                        if (count > outputLimit - out.size()) throw Failure("render_limits_exceeded")
                        out.write(chunk, 0, count)
                    }
                    out.toByteArray()
                }
            })
            reader = read
            val bytes = read.get(remaining(), TimeUnit.NANOSECONDS)
            if (!process.waitFor(remaining(), TimeUnit.NANOSECONDS)) throw Failure("samsung_renderer_timeout")
            if (process.exitValue() != 0) throw Failure("samsung_renderer_failed")
            write.get(remaining(), TimeUnit.NANOSECONDS)
            return bytes
        } catch (_: RejectedExecutionException) {
            throw Failure("samsung_renderer_busy")
        } catch (_: TimeoutException) {
            throw Failure("samsung_renderer_timeout")
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            throw Failure("samsung_renderer_interrupted")
        } catch (error: ExecutionException) {
            throw (error.cause as? Failure) ?: Failure("samsung_renderer_failed")
        } finally {
            if (process.isAlive) process.destroyForcibly()
            runCatching { duplicate.close() }
            runCatching { process.outputStream.close() }
            runCatching { process.inputStream.close() }
            writer?.cancel(true)
            reader?.cancel(true)
            workers.purge()
        }
    }

    private inline fun <T> packet(read: () -> T): T = try {
        read()
    } catch (_: JSONException) {
        throw Failure("samsung_invalid_response")
    }

    private fun checkError(metadata: JSONObject) {
        if (metadata.has("error")) throw Failure(validCode(metadata.getString("error")))
    }

    private fun validCode(code: String): String =
        if (code.matches(Regex("samsung_[a-z_]{1,64}")) || code in commonErrors) code else "samsung_renderer_failed"

    private companion object {
        const val PNG_MAGIC = -8552249625308161526L
        const val MAX_HEADER_BYTES = 128 * 1024
        const val MAX_PNG_BYTES = 12 * 1024 * 1024
        val commonErrors = setOf("source_unreadable", "source_too_large", "page_unavailable", "invalid_region",
            "invalid_resolution", "render_limits_exceeded")
        val workers = ThreadPoolExecutor(2, 2, 30, TimeUnit.SECONDS, ArrayBlockingQueue(2), { task ->
            Thread(task, "journal-sdocx-pipe").also { it.isDaemon = true }
        }).apply { allowCoreThreadTimeOut(true) }
    }
}
