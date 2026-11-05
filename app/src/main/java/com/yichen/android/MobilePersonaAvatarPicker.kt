package com.yichen.android

import android.app.Activity
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.media.ExifInterface
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.util.Base64
import java.io.ByteArrayOutputStream
import java.io.FilterInputStream
import java.io.InputStream
import java.util.concurrent.Executors

/** Reads one explicitly selected image into the original persona candidate field. */
internal class MobilePersonaAvatarPicker(
    private val activity: Activity,
    private val displayProfile: () -> UiDisplayProfile = { UiDisplayProfile.resolve(100) },
    private val currentScope: () -> String?,
) {
    private data class Pending(val scope: String, val reply: (String?, Int?) -> Unit)
    private val main = Handler(Looper.getMainLooper())
    private val reader = Executors.newSingleThreadExecutor()
    private var pending: Pending? = null
    private var cropDialog: android.app.AlertDialog? = null
    private var closed = false

    fun select(reply: (String?, Int?) -> Unit) {
        val scope = currentScope()
        if (closed || pending != null || scope == null) {
            reply(null, R.string.ui_persona_avatar_unavailable)
            return
        }
        val request = Pending(scope, reply)
        pending = request
        try {
            activity.startActivityForResult(ComponentDocuments.selectImages().apply {
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, false)
                putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("image/png", "image/jpeg", "image/webp", "image/gif"))
            }, REQUEST_CODE)
        } catch (_: Exception) {
            complete(request, null, R.string.ui_persona_avatar_unavailable)
        }
    }

    fun result(resultCode: Int, data: Intent?) {
        val request = pending ?: return
        if (closed || currentScope() != request.scope) { pending = null; return }
        if (resultCode != Activity.RESULT_OK || data == null) {
            complete(request, null, null)
            return
        }
        reader.execute {
            val image = try {
                val selections = ComponentDocuments.selections(data)
                require(selections.size == 1)
                read(selections.single())
            } catch (_: Exception) { null }
            main.post {
                if (closed || pending !== request || currentScope() != request.scope || activity.isFinishing) {
                    image?.recycle(); return@post
                }
                if (image == null) { complete(request, null, R.string.ui_persona_avatar_invalid); return@post }
                cropDialog = MobileAvatarCropper.show(activity, displayProfile(), image,
                    { !closed && pending === request && currentScope() == request.scope && !activity.isFinishing }) { crop ->
                    cropDialog = null
                    if (crop == null) {
                        image.recycle(); complete(request, null, null)
                    } else reader.execute {
                        val value = try {
                            val avatar = crop.render(image)
                            try {
                                val output = ByteArrayOutputStream()
                                check(avatar.compress(Bitmap.CompressFormat.PNG, 100, output))
                                require(output.size() in 1..MAX_BYTES)
                                "data:image/png;base64," + Base64.encodeToString(output.toByteArray(), Base64.NO_WRAP)
                            } finally { avatar.recycle() }
                        } catch (_: Exception) { null } finally { image.recycle() }
                        main.post { complete(request, value, if (value == null) R.string.ui_persona_avatar_invalid else null) }
                    }
                }
            }
        }
    }

    private fun read(uri: Uri): Bitmap {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        source(uri).use { BitmapFactory.decodeStream(it, null, bounds); check(!it.limitExceeded) }
        val mime = bounds.outMimeType
        require(bounds.outWidth in 1..32768 && bounds.outHeight in 1..32768 && mime in IMAGE_TYPES)
        require(bounds.outWidth.toLong() * bounds.outHeight <= MAX_SOURCE_PIXELS)
        bounds.inSampleSize = 1
        while ((maxOf(bounds.outWidth, bounds.outHeight) + bounds.inSampleSize - 1) / bounds.inSampleSize > PREVIEW_SIZE) bounds.inSampleSize *= 2
        bounds.inJustDecodeBounds = false
        val decoded = source(uri).use { input ->
            BitmapFactory.decodeStream(input, null, bounds).also { check(!input.limitExceeded) }
        }
            ?: error("persona.avatar.invalid_image")
        var retained = false
        try {
            val orientation = if (mime == "image/jpeg") source(uri).use { input ->
                ExifInterface(input).getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)
                    .also { check(!input.limitExceeded) }
            } else ExifInterface.ORIENTATION_NORMAL
            val transform = Matrix().apply {
                when (orientation) {
                    ExifInterface.ORIENTATION_FLIP_HORIZONTAL -> setScale(-1f, 1f)
                    ExifInterface.ORIENTATION_ROTATE_180 -> setRotate(180f)
                    ExifInterface.ORIENTATION_FLIP_VERTICAL -> setScale(1f, -1f)
                    ExifInterface.ORIENTATION_TRANSPOSE -> { setRotate(90f); postScale(-1f, 1f) }
                    ExifInterface.ORIENTATION_ROTATE_90 -> setRotate(90f)
                    ExifInterface.ORIENTATION_TRANSVERSE -> { setRotate(270f); postScale(-1f, 1f) }
                    ExifInterface.ORIENTATION_ROTATE_270 -> setRotate(270f)
                }
            }
            if (!transform.isIdentity) return Bitmap.createBitmap(decoded, 0, 0, decoded.width, decoded.height, transform, true)
            retained = true
            return decoded
        } finally {
            if (!retained) decoded.recycle()
        }
    }

    private fun source(uri: Uri): BoundedStream = activity.contentResolver.openInputStream(uri)?.let { BoundedStream(it) }
        ?: error("persona.avatar.unreadable")

    private class BoundedStream(input: InputStream) : FilterInputStream(input) {
        private var readBytes = 0L
        var limitExceeded = false
            private set
        private fun count(value: Long) {
            readBytes += value
            if (readBytes > MAX_SOURCE_BYTES) { limitExceeded = true; throw java.io.IOException("persona.avatar.source_too_large") }
        }
        override fun read(): Int = `in`.read().also { if (it >= 0) count(1) }
        override fun read(buffer: ByteArray, offset: Int, length: Int): Int = `in`.read(buffer, offset, length).also {
            if (it > 0) count(it.toLong())
        }
        override fun skip(length: Long): Long = `in`.skip(length).also { count(it) }
    }

    private fun complete(request: Pending, value: String?, error: Int?) {
        if (closed || pending !== request) return
        pending = null
        if (currentScope() == request.scope) request.reply(value, error)
    }

    fun release() {
        closed = true; pending = null
        cropDialog?.dismiss(); cropDialog = null
        reader.shutdownNow()
    }

    fun refresh() {
        if (pending != null && pending?.scope != currentScope()) {
            pending = null; cropDialog?.dismiss(); cropDialog = null
        }
    }

    companion object {
        const val REQUEST_CODE = 812
        const val MAX_BYTES = 1024 * 1024
        private const val MAX_SOURCE_BYTES = ComponentDocuments.MAX_IMAGE_BYTES
        private const val MAX_SOURCE_PIXELS = 144_000_000L
        private const val PREVIEW_SIZE = 1024
        private val IMAGE_TYPES = setOf("image/png", "image/jpeg", "image/webp", "image/gif")

        fun preview(dataUrl: String?): Bitmap? = try {
            if (dataUrl == null || dataUrl.length > 2_000_000) null else {
                val separator = dataUrl.indexOf(";base64,")
                require(separator > 5 && dataUrl.substring(5, separator) in IMAGE_TYPES)
                require(dataUrl.startsWith("data:"))
                val bytes = Base64.decode(dataUrl.substring(separator + 8), Base64.DEFAULT)
                require(bytes.isNotEmpty() && bytes.size <= MAX_BYTES)
                val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options)
                require(options.outWidth > 0 && options.outHeight > 0 && options.outMimeType in IMAGE_TYPES)
                options.inSampleSize = 1
                while (maxOf(options.outWidth, options.outHeight) / options.inSampleSize > 256) options.inSampleSize *= 2
                options.inJustDecodeBounds = false
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options)
            }
        } catch (_: Exception) { null }
    }
}
