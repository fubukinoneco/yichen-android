package com.yichen.android

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.ParcelFileDescriptor
import android.os.Process
import android.system.Os
import android.system.OsConstants
import android.system.StructStat
import java.io.File
import java.security.MessageDigest

/** On-demand private upload decoding. No URI, arbitrary path, OCR or model call. */
internal object MobileUploadImageDecoder {
    const val MAX_SOURCE_BYTES = 16L * 1024 * 1024
    const val MAX_SOURCE_PIXELS = 16L * 1024 * 1024
    private const val MAX_DIMENSION = 16384
    private const val BUFFER_BYTES = 65536
    internal data class Source(val basename: String, val size: Long, val sha256: String)
    internal class Failure(val code: String) : RuntimeException(code)

    private fun directory(path: String): ParcelFileDescriptor {
        val raw = Os.open(path, OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW or OsConstants.O_NONBLOCK or OsConstants.O_CLOEXEC, 0)
        try {
            val stat = Os.fstat(raw)
            if (!OsConstants.S_ISDIR(stat.st_mode) || stat.st_uid != Process.myUid()) throw Failure("private_root_invalid")
            return ParcelFileDescriptor.dup(raw)
        } finally { Os.close(raw) }
    }

    private fun fingerprint(stat: StructStat) = listOf(stat.st_dev, stat.st_ino, stat.st_size, stat.st_nlink,
        stat.st_mtim.tv_sec, stat.st_mtim.tv_nsec, stat.st_ctim.tv_sec, stat.st_ctim.tv_nsec)

    internal fun <T> withVerifiedSource(root: File, source: Source, checkpoint: () -> Unit,
        useSource: (java.io.FileDescriptor) -> T): T {
        if (!source.basename.matches(Regex("[0-9a-f]{32}\\.[a-z0-9]{1,10}")) || source.size !in 1..MAX_SOURCE_BYTES ||
            !source.sha256.matches(Regex("[0-9a-f]{64}"))) throw Failure("private_upload_binding_invalid")
        checkpoint()
        directory(root.absolutePath).use { owner ->
            directory("/proc/self/fd/${owner.fd}/documents").use { documents ->
                directory("/proc/self/fd/${documents.fd}/uploads").use { uploads ->
                    val descriptor = Os.open("/proc/self/fd/${uploads.fd}/${source.basename}",
                        OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW or OsConstants.O_NONBLOCK or OsConstants.O_CLOEXEC, 0)
                    try {
                        val before = Os.fstat(descriptor)
                        if (!OsConstants.S_ISREG(before.st_mode) || before.st_nlink != 1L || before.st_uid != Process.myUid() ||
                            before.st_size != source.size) throw Failure("private_upload_source_changed")
                        fun unchanged() {
                            checkpoint()
                            if (fingerprint(Os.fstat(descriptor)) != fingerprint(before)) throw Failure("private_upload_source_changed")
                        }
                        val digest = MessageDigest.getInstance("SHA-256")
                        val buffer = ByteArray(BUFFER_BYTES)
                        var position = 0L
                        while (position < source.size) {
                            checkpoint()
                            val count = Os.pread(descriptor, buffer, 0, minOf(buffer.size.toLong(), source.size - position).toInt(), position)
                            if (count <= 0) throw Failure("private_upload_source_changed")
                            digest.update(buffer, 0, count)
                            position += count
                        }
                        val measured = digest.digest().joinToString("") { "%02x".format(it.toInt() and 0xff) }
                        if (measured != source.sha256) throw Failure("private_upload_source_changed")
                        unchanged()
                        return useSource(descriptor).also { unchanged() }
                    } finally { Os.close(descriptor) }
                }
            }
        }
    }

    fun <T> read(root: File, source: Source, checkpoint: () -> Unit, render: (Bitmap) -> T): T =
        withVerifiedSource(root, source, checkpoint) { descriptor ->
            val options = BitmapFactory.Options().apply { inJustDecodeBounds = true; inScaled = false }
            BitmapFactory.decodeFileDescriptor(descriptor, null, options)
            if (options.outWidth !in 1..MAX_DIMENSION || options.outHeight !in 1..MAX_DIMENSION ||
                options.outWidth.toLong() * options.outHeight > MAX_SOURCE_PIXELS) throw Failure("private_image_budget_exceeded")
            if (options.outMimeType !in setOf("image/jpeg", "image/png", "image/webp")) throw Failure("private_image_format_unsupported")
            options.inSampleSize = 1
            while (maxOf(options.outWidth, options.outHeight).toLong() > 640L * options.inSampleSize) options.inSampleSize *= 2
            options.inJustDecodeBounds = false
            options.inPreferredConfig = Bitmap.Config.ARGB_8888
            checkpoint()
            val decoded = BitmapFactory.decodeFileDescriptor(descriptor, null, options)
                ?: throw Failure("private_image_decode_failed")
            try {
                if (decoded.width !in 1..640 || decoded.height !in 1..640) throw Failure("private_image_budget_exceeded")
                checkpoint()
                render(decoded)
            } finally { decoded.recycle() }
        }
}
