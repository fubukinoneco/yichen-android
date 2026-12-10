package com.yichen.android

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.BitmapRegionDecoder
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.os.ParcelFileDescriptor
import android.system.ErrnoException
import android.system.Os
import android.system.OsConstants
import java.io.ByteArrayOutputStream
import java.io.Closeable
import java.io.FileDescriptor
import java.io.IOException
import java.nio.ByteBuffer
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/** Mechanical rendering only. The caller owns source authorization and exact content identity. */
internal object JournalPageRenderer {
    const val MAX_SOURCE_BYTES = 64L * 1024 * 1024
    const val MAX_EDGE = 3072
    private const val MAX_OUTPUT_PIXELS = 4 * 1024 * 1024
    private const val MAX_OUTPUT_BYTES = 12 * 1024 * 1024
    private const val MAX_IMAGE_PIXELS = 80_000_000L
    private const val MAX_IMAGE_AXIS = 32_768
    private const val MAX_SOURCE_PAGES = 500

    data class Inspection(val kind: String, val sourceStamp: String, val pages: List<Page>)
    data class Page(val sourcePage: Int, val width: Int, val height: Int, val limitation: String? = null) {
        fun requireMatch(expected: Page?) {
            if (expected != null &&
                (sourcePage != expected.sourcePage || width != expected.width || height != expected.height))
                throw Failure("source_changed")
        }
    }
    data class Region(val left: Double, val top: Double, val right: Double, val bottom: Double)
    data class RenderedPage(val bytes: ByteArray, val mime: String, val width: Int, val height: Int,
        val warning: String? = null)
    class Failure(val code: String) : IllegalArgumentException(code)

    @Synchronized
    fun inspect(open: () -> ParcelFileDescriptor, samsungOrder: String = "ink-top"): Inspection {
        checkOrder(samsungOrder)
        return withSource(open, null) { source, snapshot ->
            val format = sourceFormat(source.fileDescriptor)
            if (format == "zip") {
                JournalArchiveSource(source).use { archive ->
                    Inspection(archive.kind, snapshot.stamp, archive.inspect())
                }
            } else {
                val page = photoSize(source.fileDescriptor, snapshot.size, format)
                Inspection("photo", snapshot.stamp, listOf(page))
            }
        }
    }

    @Synchronized
    fun read(
        open: () -> ParcelFileDescriptor,
        sourcePage: Int,
        samsungOrder: String = "ink-top",
        region: Region? = null,
        maxEdge: Int = 1536,
        expectedSourceStamp: String? = null,
        expectedPage: Page? = null,
    ): RenderedPage {
        checkOrder(samsungOrder)
        if (sourcePage !in 1..MAX_SOURCE_PAGES) throw Failure("page_unavailable")
        if (maxEdge !in 64..MAX_EDGE) throw Failure("invalid_resolution")
        val crop = region ?: Region(0.0, 0.0, 1.0, 1.0)
        checkRegion(crop)
        return withSource(open, expectedSourceStamp) { source, snapshot ->
            val format = sourceFormat(source.fileDescriptor)
            if (format == "zip") {
                JournalArchiveSource(source).use { archive ->
                    archive.read(sourcePage, samsungOrder, crop, maxEdge, expectedPage)
                }
            } else {
                if (sourcePage != 1) throw Failure(if (expectedPage == null) "page_unavailable" else "source_changed")
                val page = photoSize(source.fileDescriptor, snapshot.size, format)
                page.requireMatch(expectedPage)
                readPhoto(source, page, crop, maxEdge)
            }
        }
    }

    /** An ordinary chat image is one raster page, never an archive or log book. */
    @Synchronized
    fun readAttachedPhoto(open: () -> ParcelFileDescriptor, region: Region?, maxEdge: Int): RenderedPage {
        if (maxEdge !in 256..2048) throw Failure("invalid_resolution")
        val crop = region ?: Region(0.0, 0.0, 1.0, 1.0)
        checkRegion(crop)
        return withSource(open, null) { source, snapshot ->
            val mime = sourceFormat(source.fileDescriptor, allowWebp = true)
            if (mime == "zip") throw Failure("unsupported_photo")
            readPhoto(source, photoSize(source.fileDescriptor, snapshot.size, mime), crop, maxEdge)
        }
    }

    // Keep one checked archive index per selected original, not a persisted copy
    // or a second parser. A new read must still reopen the original SAF grant.
    internal class ChatArchive(
        private val source: ParcelFileDescriptor,
        private val archive: JournalArchiveSource,
        val inspection: Inspection,
    ) : Closeable {
        private val lifecycle = Any()
        private var active = false
        private var retired = false

        private fun <T> useCurrent(open: () -> ParcelFileDescriptor, action: () -> T): T {
            synchronized(lifecycle) {
                if (retired || active) throw Failure("source_unavailable")
                active = true
            }
            try {
                return synchronized(JournalPageRenderer) {
                    withSource(open, inspection.sourceStamp) { _, _ ->
                        checkedSource(source, inspection.sourceStamp) { _, _ -> action() }
                    }
                }
            } finally {
                val shouldDispose = synchronized(lifecycle) { active = false; retired }
                if (shouldDispose) dispose()
            }
        }

        fun verify(open: () -> ParcelFileDescriptor) = useCurrent(open) { Unit }

        fun read(open: () -> ParcelFileDescriptor, page: Page, region: Region?, maxEdge: Int): RenderedPage {
            if (maxEdge !in 256..2048) throw Failure("invalid_resolution")
            val crop = region ?: Region(0.0, 0.0, 1.0, 1.0)
            checkRegion(crop)
            return useCurrent(open) {
                if (inspection.pages.getOrNull(page.sourcePage - 1) != page) throw Failure("page_unavailable")
                page.limitation?.let { throw Failure(it) }
                archive.read(page.sourcePage, "ink-top", crop, maxEdge, page)
            }
        }

        override fun close() {
            val shouldDispose = synchronized(lifecycle) {
                if (retired) return
                retired = true
                !active
            }
            if (shouldDispose) dispose()
        }

        private fun dispose() {
            try { runCatching { archive.close() } } finally { runCatching { source.close() } }
        }
    }

    @Synchronized
    fun openChatArchive(open: () -> ParcelFileDescriptor, kind: String, pageBudget: Int): ChatArchive {
        val source = open()
        var archive: JournalArchiveSource? = null
        try {
            val inspection = checkedSource(source, null) { _, snapshot ->
                if (sourceFormat(source.fileDescriptor) != "zip") throw Failure("unsupported_format")
                val opened = JournalArchiveSource(source)
                archive = opened
                if (opened.kind != kind) throw Failure("unsupported_format")
                val pages = opened.inspect()
                if (pages.size !in 1..pageBudget) throw Failure("source_page_limit")
                if (pages.indices.any { pages[it].sourcePage != it + 1 }) throw Failure("bad_archive")
                Inspection(opened.kind, snapshot.stamp, pages)
            }
            return ChatArchive(source, checkNotNull(archive), inspection)
        } catch (error: Throwable) {
            runCatching { archive?.close() }
            runCatching { source.close() }
            throw error
        }
    }

    private data class Snapshot(val size: Long, val stamp: String)

    private fun <T> withSource(
        open: () -> ParcelFileDescriptor,
        expected: String?,
        action: (ParcelFileDescriptor, Snapshot) -> T,
    ): T {
        // Let the grant owner distinguish failure to reopen a URI from a bad file.
        val opened = open()
        return try {
            opened.use { source -> checkedSource(source, expected, action) }
        } catch (_: IOException) {
            throw Failure("source_unreadable")
        }
    }

    private fun <T> checkedSource(source: ParcelFileDescriptor, expected: String?,
        action: (ParcelFileDescriptor, Snapshot) -> T): T {
        try {
            val fd = source.fileDescriptor
            val before = snapshot(fd)
            if (expected != null && before.stamp != expected) throw Failure("source_changed")
            val result = action(source, before)
            if (snapshot(fd) != before) throw Failure("source_changed")
            return result
        } catch (_: ErrnoException) {
            throw Failure("source_unreadable")
        } catch (_: IOException) {
            throw Failure("source_unreadable")
        }
    }

    private fun snapshot(fd: FileDescriptor): Snapshot {
        val stat = Os.fstat(fd)
        val mode = Os.fcntlInt(fd, OsConstants.F_GETFL, 0)
        if (mode and OsConstants.O_ACCMODE != OsConstants.O_RDONLY) throw Failure("source_not_readonly")
        if (!OsConstants.S_ISREG(stat.st_mode)) throw Failure("source_unseekable")
        val size = try {
            Os.lseek(fd, 0, OsConstants.SEEK_END)
        } catch (_: ErrnoException) {
            throw Failure("source_unseekable")
        }
        Os.lseek(fd, 0, OsConstants.SEEK_SET)
        if (size <= 0 || size != stat.st_size) throw Failure("source_unreadable")
        if (size > MAX_SOURCE_BYTES) throw Failure("source_too_large")
        // Live descriptor version, not a durable digest. Journal entries still verify SHA-256.
        val stamp = "${stat.st_dev}:${stat.st_ino}:$size:${stat.st_mtim.tv_sec}:${stat.st_mtim.tv_nsec}:" +
            "${stat.st_ctim.tv_sec}:${stat.st_ctim.tv_nsec}"
        return Snapshot(size, stamp)
    }

    private fun readAt(fd: FileDescriptor, offset: Long, length: Int): ByteArray {
        val bytes = ByteArray(length)
        var position = 0
        while (position < length) {
            val count = Os.pread(fd, bytes, position, length - position, offset + position)
            if (count <= 0) throw Failure("bad_source")
            position += count
        }
        return bytes
    }

    private val pngMagic = byteArrayOf(-119, 80, 78, 71, 13, 10, 26, 10)

    private fun sourceFormat(fd: FileDescriptor, allowWebp: Boolean = false): String {
        val head = readAt(fd, 0, 8)
        return when {
            head.contentEquals(pngMagic) -> "image/png"
            head[0] == 0xff.toByte() && head[1] == 0xd8.toByte() && head[2] == 0xff.toByte() -> "image/jpeg"
            head[0] == 80.toByte() && head[1] == 75.toByte() && head[2] == 3.toByte() && head[3] == 4.toByte() -> "zip"
            allowWebp && head.copyOf(4).contentEquals(byteArrayOf(82, 73, 70, 70)) &&
                readAt(fd, 8, 4).contentEquals(byteArrayOf(87, 69, 66, 80)) -> "image/webp"
            else -> throw Failure("unsupported_format")
        }
    }

    private fun photoSize(fd: FileDescriptor, bytes: Long, mime: String): Page {
        if (mime == "image/png") {
            checkStaticPng(bytes) { offset, length -> readAt(fd, offset, length) }
        } else if (mime == "image/webp") {
            if (readAt(fd, 12, 4).contentEquals(byteArrayOf(86, 80, 56, 88)) &&
                readAt(fd, 20, 1)[0].toInt() and 2 != 0) throw Failure("unsupported_photo") // VP8X animation
        } else if (mime != "image/jpeg" || !readAt(fd, bytes - 2, 2).contentEquals(byteArrayOf(-1, -39))) {
            throw Failure("unsupported_photo")
        }
        Os.lseek(fd, 0, OsConstants.SEEK_SET)
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFileDescriptor(fd, null, options)
        if (options.outMimeType != mime) throw Failure("unsupported_photo")
        checkImageSize(options.outWidth, options.outHeight)
        return Page(1, options.outWidth, options.outHeight)
    }

    internal fun checkEmbeddedPhoto(data: ByteArray) {
        if (data.size < 8) throw Failure("unsupported_photo")
        when {
            pngMagic.indices.all { data[it] == pngMagic[it] } -> {
                checkStaticPng(data.size.toLong()) { offset, length ->
                    if (offset + length > data.size) throw Failure("unsupported_photo")
                    data.copyOfRange(offset.toInt(), offset.toInt() + length)
                }
            }
            data[0] == 0xff.toByte() && data[1] == 0xd8.toByte() && data[2] == 0xff.toByte() &&
                data[data.size - 2] == 0xff.toByte() && data.last() == 0xd9.toByte() -> Unit
            else -> throw Failure("unsupported_photo")
        }
    }

    private inline fun checkStaticPng(size: Long, read: (Long, Int) -> ByteArray) {
        var offset = pngMagic.size.toLong()
        var imageData = false
        repeat(32_768) {
            val header = ByteBuffer.wrap(read(offset, 8))
            val length = header.int.toLong() and 0xffffffffL
            val type = header.int
            val end = offset + 12 + length
            if (end > size) throw Failure("bad_source")
            if (offset == 8L && (type != 0x49484452 || length != 13L)) throw Failure("bad_source") // IHDR
            when (type) {
                0x6163544c, 0x6663544c, 0x66644154 -> throw Failure("unsupported_photo") // APNG
                0x49444154 -> imageData = true // IDAT
                0x49454e44 -> { // IEND
                    if (imageData && length == 0L && end == size) return
                    throw Failure("bad_source")
                }
            }
            offset = end
        }
        throw Failure("render_limits_exceeded")
    }

    private fun readPhoto(source: ParcelFileDescriptor, page: Page, region: Region, maxEdge: Int): RenderedPage {
        val left = floor(region.left * page.width).toInt().coerceIn(0, page.width - 1)
        val top = floor(region.top * page.height).toInt().coerceIn(0, page.height - 1)
        val crop = Rect(left, top, ceil(region.right * page.width).toInt().coerceIn(left + 1, page.width),
            ceil(region.bottom * page.height).toInt().coerceIn(top + 1, page.height))
        val target = outputSize(crop.width().toDouble(), crop.height().toDouble(), maxEdge, false)
        Os.lseek(source.fileDescriptor, 0, OsConstants.SEEK_SET)
        val decoder = try {
            BitmapRegionDecoder.newInstance(source)
        } catch (_: IOException) {
            throw Failure("unsupported_photo")
        } ?: throw Failure("unsupported_photo")
        val decoded = try {
            if (decoder.width != page.width || decoder.height != page.height) throw Failure("source_changed")
            decoder.decodeRegion(crop, BitmapFactory.Options().apply {
                inPreferredConfig = Bitmap.Config.ARGB_8888
                inSampleSize = sampledDownTo(crop.width(), crop.height(), target.first, target.second)
            }) ?: throw Failure("unsupported_photo")
        } catch (error: RuntimeException) {
            if (error is Failure) throw error
            throw Failure("unsupported_photo")
        } finally {
            decoder.recycle()
        }
        try {
            if (decoded.width <= target.first && decoded.height <= target.second) return encode(decoded)
            val scaled = Bitmap.createBitmap(target.first, target.second, Bitmap.Config.ARGB_8888)
            try {
                Canvas(scaled).drawBitmap(decoded, null, Rect(0, 0, target.first, target.second),
                    Paint(Paint.FILTER_BITMAP_FLAG))
                return encode(scaled)
            } finally {
                scaled.recycle()
            }
        } finally {
            decoded.recycle()
        }
    }

    internal fun sampledDownTo(width: Int, height: Int, targetWidth: Int, targetHeight: Int): Int {
        var sample = 1
        while (max(width, height) / sample > 2 * max(targetWidth, targetHeight) ||
            (width.toLong() / sample) * (height.toLong() / sample) > MAX_OUTPUT_PIXELS.toLong() * 2) {
            sample *= 2
        }
        return sample
    }

    internal fun checkImageSize(width: Int, height: Int) {
        if (min(width, height) <= 0) throw Failure("unsupported_photo")
        if (max(width, height) > MAX_IMAGE_AXIS || width.toLong() * height > MAX_IMAGE_PIXELS) {
            throw Failure("render_limits_exceeded")
        }
    }

    internal data class Frame(val crop: RectF, val width: Int, val height: Int) {
        val scaleX: Float get() = width / crop.width()
        val scaleY: Float get() = height / crop.height()

        fun project(canvas: Canvas) {
            canvas.scale(scaleX, scaleY)
            canvas.translate(-crop.left, -crop.top)
        }
    }

    internal fun vectorFrame(page: Page, region: Region, maxEdge: Int): Frame {
        val crop = RectF((region.left * page.width).toFloat(), (region.top * page.height).toFloat(),
            (region.right * page.width).toFloat(), (region.bottom * page.height).toFloat())
        if (crop.width() < page.width / 32_768f || crop.height() < page.height / 32_768f) {
            throw Failure("invalid_region")
        }
        val (width, height) = outputSize(crop.width().toDouble(), crop.height().toDouble(), maxEdge, true)
        return Frame(crop, width, height)
    }

    private fun outputSize(width: Double, height: Double, edge: Int, vector: Boolean): Pair<Int, Int> {
        val scale = min(edge / max(width, height), sqrt(MAX_OUTPUT_PIXELS / (width * height)))
            .let { if (vector) it else min(1.0, it) }
        return max(1, floor(width * scale).toInt()) to max(1, floor(height * scale).toInt())
    }

    internal fun encode(bitmap: Bitmap): RenderedPage {
        val output = object : ByteArrayOutputStream() {
            override fun write(bytes: ByteArray, offset: Int, length: Int) {
                if (length > MAX_OUTPUT_BYTES - size()) throw Failure("render_limits_exceeded")
                super.write(bytes, offset, length)
            }
            override fun write(value: Int) {
                if (size() >= MAX_OUTPUT_BYTES) throw Failure("render_limits_exceeded")
                super.write(value)
            }
        }
        if (!bitmap.compress(Bitmap.CompressFormat.PNG, 100, output) || output.size() == 0) {
            throw Failure("page_render_failed")
        }
        return RenderedPage(output.toByteArray(), "image/png", bitmap.width, bitmap.height)
    }

    private fun checkRegion(region: Region) {
        if (listOf(region.left, region.top, region.right, region.bottom).any { !it.isFinite() || it !in 0.0..1.0 } ||
            region.right <= region.left || region.bottom <= region.top) throw Failure("invalid_region")
    }

    private fun checkOrder(value: String) {
        if (value != "ink-top" && value != "source") throw Failure("invalid_samsung_order")
    }
}
