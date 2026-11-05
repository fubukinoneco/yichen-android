package com.yichen.android

import android.app.Activity
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.graphics.drawable.AnimatedImageDrawable
import android.graphics.drawable.Drawable
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.provider.OpenableColumns
import android.util.Base64
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.util.concurrent.Executors

/** One user-selected source and on-demand previews, never a permanent private image library. */
internal class MobileMemeLibrary(private val activity: Activity, private val requestCode: Int = REQUEST_CODE,
    private val currentScope: () -> String?) {
    data class Selected(val bytes: ByteArray, val mime: String, val name: String)
    private data class Pending(val scope: String, val reply: (Selected?, String?) -> Unit)
    private val main = Handler(Looper.getMainLooper())
    private val reader = Executors.newSingleThreadExecutor { work -> Thread(work, "Yichen-meme-preview").apply { isDaemon = true } }
    private var pending: Pending? = null
    private var closed = false

    fun select(reply: (Selected?, String?) -> Unit) {
        val scope = currentScope()
        if (closed || pending != null || scope == null) { reply(null, "mobile.memes.selection_unavailable"); return }
        val request = Pending(scope, reply)
        pending = request
        try {
            activity.startActivityForResult(ComponentDocuments.selectImages().apply {
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, false)
                putExtra(Intent.EXTRA_MIME_TYPES, IMAGE_TYPES.toTypedArray())
            }, requestCode)
        } catch (_: Exception) { complete(request, null, "mobile.memes.selection_unavailable") }
    }

    fun result(resultCode: Int, data: Intent?) {
        val request = pending ?: return
        if (closed || currentScope() != request.scope) { pending = null; return }
        if (resultCode != Activity.RESULT_OK || data == null) { complete(request, null, null); return }
        reader.execute {
            val result = runCatching {
                val selections = ComponentDocuments.selections(data)
                require(selections.size == 1) { "mobile.memes.selection_invalid" }
                read(selections.single(), request)
            }
            main.post { complete(request, result.getOrNull(), result.exceptionOrNull()?.message
                ?.takeIf { it.startsWith("mobile.memes.") } ?: if (result.isFailure) "mobile.memes.image_invalid" else null) }
        }
    }

    private fun read(uri: Uri, request: Pending): Selected {
        fun current() = !closed && pending === request && currentScope() == request.scope
        check(current()) { "mobile.memes.scope_changed" }
        val resolver = activity.contentResolver
        val mime = resolver.getType(uri)?.lowercase()?.takeIf { it in IMAGE_TYPES } ?: "application/octet-stream"
        val filename = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null
        }?.filter { !it.isISOControl() }?.take(255).orEmpty()
        val output = ByteArrayOutputStream()
        resolver.openInputStream(uri)?.use { input ->
            val buffer = ByteArray(32 * 1024)
            while (output.size() <= MobileMemeDocuments.MAX_IMAGE_BYTES) {
                check(current()) { "mobile.memes.scope_changed" }
                val count = input.read(buffer, 0, minOf(buffer.size, MobileMemeDocuments.MAX_IMAGE_BYTES + 1 - output.size()))
                if (count < 0) break
                check(count > 0) { "mobile.memes.image_unavailable" }
                output.write(buffer, 0, count)
            }
        } ?: error("mobile.memes.image_unavailable")
        check(output.size() in 1..MobileMemeDocuments.MAX_IMAGE_BYTES) { "mobile.memes.image_too_large" }
        check(current()) { "mobile.memes.scope_changed" }
        return Selected(output.toByteArray(), mime, filename.substringBeforeLast('.', filename).ifBlank { "表情" }.take(80))
    }

    fun decode(contentBase64: String, mime: String, sourceScope: String, reply: (Drawable?, String?) -> Unit) {
        if (closed || currentScope() != sourceScope) return
        reader.execute {
            val result = runCatching { decodePreview(contentBase64, mime) }
            main.post {
                val image = result.getOrNull()
                if (closed || currentScope() != sourceScope || activity.isFinishing) {
                    (image as? AnimatedImageDrawable)?.stop(); return@post
                }
                reply(image, if (result.isFailure) "mobile.memes.preview_invalid" else null)
            }
        }
    }

    fun decodeSelected(image: Selected, sourceScope: String, reply: (Drawable?, String?) -> Unit) {
        if (closed || currentScope() != sourceScope) return
        reader.execute {
            val result = runCatching { decodePixels(image.bytes, image.mime) }
            main.post {
                val drawable = result.getOrNull()
                if (closed || currentScope() != sourceScope || activity.isFinishing) {
                    (drawable as? AnimatedImageDrawable)?.stop(); return@post
                }
                reply(drawable, if (result.isFailure) "mobile.memes.preview_invalid" else null)
            }
        }
    }

    fun decodeThumbnail(contentBase64: String, mime: String, sourceScope: String, edge: Int,
        reply: (Bitmap?, String?) -> Unit) {
        if (closed || currentScope() != sourceScope) return
        reader.execute {
            val result = runCatching {
                val content = previewBytes(contentBase64, mime)
                ImageDecoder.decodeBitmap(ImageDecoder.createSource(ByteBuffer.wrap(content))) { decoder, info, _ ->
                    require(info.mimeType in IMAGE_TYPES && info.size.width > 0 && info.size.height > 0 &&
                        info.size.width.toLong() * info.size.height <= 144_000_000L)
                    val scale = minOf(1.0, edge.coerceIn(1, 256).toDouble() / maxOf(info.size.width, info.size.height))
                    decoder.setTargetSize(maxOf(1, (info.size.width * scale).toInt()), maxOf(1, (info.size.height * scale).toInt()))
                    decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                }
            }
            main.post {
                if (closed || currentScope() != sourceScope || activity.isFinishing) return@post
                reply(result.getOrNull(), if (result.isFailure) "mobile.memes.preview_invalid" else null)
            }
        }
    }

    private fun complete(request: Pending, image: Selected?, error: String?) {
        if (closed || pending !== request) return
        pending = null
        if (currentScope() == request.scope) request.reply(image, error)
    }

    fun refresh() { if (pending?.scope != currentScope()) pending = null }
    fun release() { closed = true; pending = null; reader.shutdownNow() }

    companion object {
        const val REQUEST_CODE = 817
        const val FRAMEWORK_STICKER_REQUEST_CODE = 820
        private val IMAGE_TYPES = setOf("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp")
        private fun previewBytes(contentBase64: String, mime: String): ByteArray {
            require(mime in IMAGE_TYPES && contentBase64.length <= MobileMemeDocuments.MAX_IMAGE_BYTES * 4L / 3L + 8L)
            val content = Base64.decode(contentBase64, Base64.NO_WRAP)
            require(content.size in 1..MobileMemeDocuments.MAX_IMAGE_BYTES)
            return content
        }
        fun decodePreview(contentBase64: String, mime: String): Drawable {
            return decodePixels(previewBytes(contentBase64, mime), mime)
        }
        private fun decodePixels(content: ByteArray, mime: String): Drawable {
            require(mime in IMAGE_TYPES && content.size in 1..MobileMemeDocuments.MAX_IMAGE_BYTES)
            return ImageDecoder.decodeDrawable(ImageDecoder.createSource(ByteBuffer.wrap(content))) { decoder, info, _ ->
                require(info.mimeType in IMAGE_TYPES && info.size.width > 0 && info.size.height > 0 &&
                    info.size.width.toLong() * info.size.height <= 144_000_000L)
                val scale = minOf(1.0, 1024.0 / maxOf(info.size.width, info.size.height))
                decoder.setTargetSize(maxOf(1, (info.size.width * scale).toInt()), maxOf(1, (info.size.height * scale).toInt()))
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
            }
        }
    }
}
