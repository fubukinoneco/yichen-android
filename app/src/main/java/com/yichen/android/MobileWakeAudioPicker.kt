package com.yichen.android

import android.app.Activity
import android.content.Intent
import android.media.MediaExtractor
import android.media.MediaFormat
import android.net.Uri
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.provider.DocumentsContract
import android.provider.OpenableColumns
import java.io.FileInputStream
import java.io.InputStream
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** Copies only one user-picked audio document; no microphone or URI persistence. */
internal class MobileWakeAudioPicker(private val activity: Activity,
    private val currentBinding: () -> MobileWakeAudioBinding?) {
    private class Pending(val binding: MobileWakeAudioBinding, val library: WakeAudioLibrary,
        val reply: (String?, Int?) -> Unit) {
        val cancelled = AtomicBoolean()
        val cancellation = CancellationSignal()
        val source = AtomicReference<InputStream?>()
        var prepared: WakeAudioLibrary.Prepared? = null
        var probe: WakePromptPlayback? = null
    }
    private val main = Handler(Looper.getMainLooper())
    private val reader = Executors.newSingleThreadExecutor { task ->
        Thread(task, "yichen-wake-audio-import").apply { isDaemon = true }
    }
    @Volatile private var pending: Pending? = null
    @Volatile private var closed = false

    fun select(reply: (String?, Int?) -> Unit) {
        checkMain()
        val binding = currentBinding()
        if (closed || pending != null || binding == null || activity.isFinishing || activity.isDestroyed) {
            reply(null, R.string.ui_wake_audio_unavailable); return
        }
        val library = try { MobileWakeAudioLibrary(activity, binding).library.also { it.snapshot() } }
        catch (_: Exception) { reply(null, R.string.ui_wake_audio_catalog_failed); return }
        val request = Pending(binding, library, reply)
        pending = request
        try {
            activity.startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = "audio/*"
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, false)
            }, REQUEST_CODE)
        } catch (_: Exception) { complete(request, null, R.string.ui_wake_audio_unavailable) }
    }

    fun result(resultCode: Int, data: Intent?) {
        checkMain()
        val request = pending ?: return
        if (!bound(request)) { cancel(request); return }
        if (resultCode != Activity.RESULT_OK || data == null) { complete(request, null, null); return }
        val uri = try {
            require(data.clipData == null || data.clipData!!.itemCount == 1)
            ComponentDocuments.selections(data).single().also {
                require(it.scheme == "content" && !it.authority.isNullOrBlank())
                require(!DocumentsContract.isTreeUri(it) || DocumentsContract.isDocumentUri(activity, it))
            }
        } catch (_: Exception) { complete(request, null, R.string.ui_wake_audio_invalid); return }
        reader.execute {
            var copied: WakeAudioLibrary.Prepared? = null
            try {
                val label = metadata(uri, request)
                val descriptor = activity.contentResolver.openAssetFileDescriptor(uri, "r", request.cancellation)
                    ?: error("mobile.wake.audio.copy_failed")
                descriptor.use { value -> value.createInputStream().use { input ->
                    request.source.set(input)
                    check(active(request)) { "mobile.wake.audio.scope_changed" }
                    copied = request.library.prepare(input, label) { active(request) }
                } }
                val prepared = requireNotNull(copied)
                check(active(request)) { "mobile.wake.audio.scope_changed" }
                validateAudio(prepared)
                main.post {
                    if (!bound(request)) { request.library.discard(prepared); cancel(request) }
                    else probe(request, prepared)
                }
            } catch (error: Exception) {
                copied?.let { request.library.discard(it) }
                main.post { complete(request, null, errorResource(error.message)) }
            } finally { request.source.set(null) }
        }
    }

    private fun metadata(uri: Uri, request: Pending): String {
        check(active(request)) { "mobile.wake.audio.scope_changed" }
        val mime = activity.contentResolver.getType(uri)
        require(mime != DocumentsContract.Document.MIME_TYPE_DIR &&
            (mime == null || mime.startsWith("audio/") || mime == "application/octet-stream")) {
            "mobile.wake.audio.invalid"
        }
        var label = activity.getString(R.string.ui_wake_audio_file)
        activity.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE),
            null, null, null, request.cancellation)?.use { cursor ->
            if (cursor.moveToFirst()) {
                val name = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (name >= 0 && !cursor.isNull(name)) label = cursor.getString(name).filter {
                    it >= ' ' && it != '\u007f' && it != '/' && it != '\\'
                }.trim().take(160).ifBlank { label }
                val size = cursor.getColumnIndex(OpenableColumns.SIZE)
                if (size >= 0 && !cursor.isNull(size)) {
                    require(cursor.getLong(size) <= WakeAudioLibrary.MAX_FILE_BYTES) { "mobile.wake.audio.file_limit" }
                }
            }
        }
        return label
    }

    private fun validateAudio(value: WakeAudioLibrary.Prepared) {
        val extractor = MediaExtractor()
        try {
            FileInputStream(value.file).use { extractor.setDataSource(it.fd, 0L, value.sizeBytes) }
            require(extractor.trackCount in 1..32) { "mobile.wake.audio.invalid" }
            val types = (0 until extractor.trackCount).map {
                extractor.getTrackFormat(it).getString(MediaFormat.KEY_MIME).orEmpty()
            }
            require(types.any { it.startsWith("audio/") } && types.none { it.startsWith("video/") }) {
                "mobile.wake.audio.invalid"
            }
        } finally { extractor.release() }
    }

    private fun probe(request: Pending, value: WakeAudioLibrary.Prepared) {
        request.prepared = value
        val probe = WakePromptPlayback { AndroidWakePromptPlayer() }
        request.probe = probe
        probe.prepare(load = { player -> FileInputStream(value.file).use {
            player.setDataSource(it.fd, 0L, value.sizeBytes)
        } }, current = { bound(request) }, prepared = {
            request.probe = null
            try {
                check(bound(request)) { "mobile.wake.audio.scope_changed" }
                value.playable = true
                val entry = request.library.publish(value) { bound(request) }
                complete(request, entry.id, null)
            } catch (error: Exception) { complete(request, null, errorResource(error.message)) }
        }, failed = { complete(request, null, R.string.ui_wake_audio_invalid) })
    }

    private fun active(request: Pending) = !closed && pending === request && !request.cancelled.get()
    private fun bound(request: Pending) = active(request) && currentBinding() == request.binding &&
        !activity.isFinishing && !activity.isDestroyed

    private fun cancel(request: Pending) {
        if (pending === request) pending = null
        request.cancelled.set(true)
        runCatching { request.cancellation.cancel() }
        runCatching { request.source.getAndSet(null)?.close() }
        request.probe?.stop(); request.probe = null
        request.prepared?.let { request.library.discard(it) }; request.prepared = null
    }

    private fun complete(request: Pending, value: String?, error: Int?) {
        checkMain()
        if (pending !== request) return
        val deliver = bound(request)
        cancel(request)
        if (deliver) request.reply(value, error)
    }

    fun refresh() {
        checkMain()
        pending?.let { if (!bound(it)) cancel(it) }
    }

    fun cancelPending() {
        checkMain()
        pending?.let { cancel(it) }
    }

    fun release() {
        checkMain()
        closed = true
        pending?.let { cancel(it) }
        reader.shutdownNow()
    }

    private fun checkMain() = check(Looper.myLooper() == Looper.getMainLooper())

    companion object {
        const val REQUEST_CODE = 813
        private fun errorResource(code: String?) = when (code) {
            "mobile.wake.audio.file_limit" -> R.string.ui_wake_audio_file_limit
            "mobile.wake.audio.space_unavailable" -> R.string.ui_wake_audio_space_failed
            "mobile.wake.audio.catalog_invalid", "mobile.wake.audio.catalog_missing",
            "mobile.wake.audio.publication_unknown" -> R.string.ui_wake_audio_catalog_failed
            "mobile.wake.audio.invalid", "mobile.wake.audio.empty" -> R.string.ui_wake_audio_invalid
            "mobile.wake.audio.scope_changed" -> R.string.ui_wake_audio_unavailable
            else -> R.string.ui_wake_audio_import_failed
        }
    }
}
