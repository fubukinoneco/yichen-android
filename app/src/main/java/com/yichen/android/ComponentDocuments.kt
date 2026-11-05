package com.yichen.android

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.provider.OpenableColumns
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.UUID

internal object ComponentDocuments {
    const val MAX_TEXT_BYTES = 5 * 1024 * 1024
    const val MAX_IMAGE_BYTES = 20 * 1024 * 1024
    data class Image(val file: File, val displayName: String, val mime: String, val preview: ByteArray?)

    fun selectImages() = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
        type = "image/*"
        addCategory(Intent.CATEGORY_OPENABLE)
        putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }

    fun createText(suggested: String) = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
        type = "text/plain"
        addCategory(Intent.CATEGORY_OPENABLE)
        val name = suggested.replace(Regex("[\\p{Cntrl}/\\\\:*?\"<>|]"), "_").take(120)
            .trim().ifEmpty { "inspiration" }
        putExtra(Intent.EXTRA_TITLE, if (name.endsWith(".txt", true)) name else "$name.txt")
        addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }

    fun selections(data: Intent): List<Uri> {
        val items = data.clipData?.let { clip ->
            require(clip.itemCount in 1..8) { "component.image.limit" }
            (0 until clip.itemCount).map { clip.getItemAt(it).uri }
        } ?: listOfNotNull(data.data)
        require(items.size in 1..8 && items.all { it.scheme == "content" }) { "component.image.invalid_selection" }
        return items.distinct()
    }

    fun copyImage(context: Context, uri: Uri, root: File): Image {
        require(uri.scheme == "content") { "component.image.invalid_uri" }
        val privateRoot = context.filesDir.canonicalFile
        val directory = root.canonicalFile
        require(directory.isDirectory && directory.path.startsWith(privateRoot.path + File.separator)) {
            "component.image.invalid_directory"
        }
        val destination = File(directory, UUID.randomUUID().toString() + ".image")
        check(destination.createNewFile()) { "component.image.create_failed" }
        try {
            context.contentResolver.openInputStream(uri)?.use { source ->
                destination.outputStream().use { output ->
                    val buffer = ByteArray(64 * 1024)
                    var total = 0L
                    while (true) {
                        val count = source.read(buffer)
                        if (count == -1) break
                        total += count
                        require(total <= MAX_IMAGE_BYTES) { "component.image.too_large" }
                        output.write(buffer, 0, count)
                    }
                    require(total > 0) { "component.image.empty" }
                }
            } ?: error("component.image.unreadable")
            val header = destination.inputStream().use { it.readNBytes(12) }
            val mime = when {
                header.size >= 8 && header.sliceArray(0..7).contentEquals(byteArrayOf(-119, 80, 78, 71, 13, 10, 26, 10)) -> "image/png"
                header.size >= 3 && header[0] == (-1).toByte() && header[1] == (-40).toByte() && header[2] == (-1).toByte() -> "image/jpeg"
                header.size >= 6 && String(header, 0, 6, Charsets.US_ASCII) in setOf("GIF87a", "GIF89a") -> "image/gif"
                header.size == 12 && String(header, 0, 4, Charsets.US_ASCII) == "RIFF" && String(header, 8, 4, Charsets.US_ASCII) == "WEBP" -> "image/webp"
                else -> error("component.image.unsupported")
            }
            return Image(destination, displayName(context, uri, "image"), mime, thumbnail(destination))
        } catch (error: Exception) {
            // Only this operation's random, app-private partial copy is removed.
            destination.delete()
            throw error
        }
    }

    private fun thumbnail(file: File): ByteArray? {
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.path, options)
        if (options.outWidth <= 0 || options.outHeight <= 0) return null
        options.inSampleSize = 1
        while (maxOf(options.outWidth, options.outHeight) / options.inSampleSize > 512) options.inSampleSize *= 2
        options.inJustDecodeBounds = false
        options.inPreferredConfig = Bitmap.Config.RGB_565
        val bitmap = BitmapFactory.decodeFile(file.path, options) ?: return null
        return try {
            val output = ByteArrayOutputStream()
            for (quality in listOf(80, 55, 30)) {
                output.reset()
                if (bitmap.compress(Bitmap.CompressFormat.JPEG, quality, output) && output.size() <= 128 * 1024) {
                    return output.toByteArray()
                }
            }
            null
        } finally { bitmap.recycle() }
    }

    fun saveNewText(context: Context, newlyCreatedUri: Uri, text: String): String {
        require(newlyCreatedUri.scheme == "content") { "component.export.invalid_uri" }
        val bytes = text.toByteArray(Charsets.UTF_8)
        require(bytes.isNotEmpty() && bytes.size <= MAX_TEXT_BYTES) { "component.export.invalid_size" }
        // This URI must come only from our outstanding ACTION_CREATE_DOCUMENT result.
        // Android's picker creates a distinct filename on collision, never an overwrite.
        context.contentResolver.openFileDescriptor(newlyCreatedUri, "rw")?.use { descriptor ->
            require(descriptor.statSize == 0L) { "component.export.not_empty" }
            android.os.ParcelFileDescriptor.AutoCloseOutputStream(descriptor).use { output ->
                output.write(bytes)
                output.flush()
                output.fd.sync()
            }
        } ?: error("component.export.unwritable")
        return displayName(context, newlyCreatedUri, "inspiration.txt")
    }

    private fun displayName(context: Context, uri: Uri, fallback: String): String = try {
        context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
            if (cursor.moveToFirst()) cursor.getString(0)?.filter { it.code >= 32 && it.code != 127 }?.take(255) else null
        }?.takeIf { it.isNotBlank() } ?: fallback
    } catch (_: Exception) { fallback }
}
