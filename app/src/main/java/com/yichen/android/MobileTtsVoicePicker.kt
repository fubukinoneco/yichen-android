package com.yichen.android

import android.app.Activity
import android.content.Intent
import android.os.Handler
import android.os.Looper
import org.json.JSONObject
import java.io.InputStream
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

internal data class MobileTtsVoiceBinding(val authSessionId: String, val generation: Long,
    val port: MobileSpeechPort, val current: () -> Boolean) {
    fun matches(other: MobileTtsVoiceBinding?) = other != null &&
        authSessionId == other.authSessionId && generation == other.generation && port === other.port && current()
}

/** One explicitly selected passive ZIP; the original native port owns validation and publication. */
internal class MobileTtsVoicePicker(private val activity: Activity,
    private val currentBinding: () -> MobileTtsVoiceBinding?,
    private val importer: (MobileTtsVoiceBinding, Long, InputStream, () -> Boolean) -> String =
        { binding, revision, input, current ->
            binding.port.importTtsVoiceJson(binding.authSessionId, revision, input, current)
        }) {
    private class Pending(val binding: MobileTtsVoiceBinding, val revision: Long,
        val reply: (JSONObject?, String?) -> Unit) {
        val cancelled = AtomicBoolean(false)
        var received = false
    }
    private val main = Handler(Looper.getMainLooper())
    private val reader = Executors.newSingleThreadExecutor { task ->
        Thread(task, "yichen-tts-voice-import").apply { isDaemon = true }
    }
    private var pending: Pending? = null
    private var closed = false

    fun select(expectedRevision: Long, reply: (JSONObject?, String?) -> Unit) {
        val binding = currentBinding()
        if (closed || pending != null || binding == null || !binding.current() || expectedRevision < 0) {
            reply(null, "mobile.speech.voice_import_unavailable"); return
        }
        val request = Pending(binding, expectedRevision, reply)
        pending = request
        try {
            activity.startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = "application/zip"
                putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("application/zip", "application/x-zip-compressed"))
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, false)
            }, REQUEST_CODE)
        } catch (_: Exception) { complete(request, null, "mobile.speech.voice_import_unavailable") }
    }

    fun result(resultCode: Int, data: Intent?) {
        val request = pending ?: return
        if (request.received) return
        refresh()
        if (pending !== request) return
        if (resultCode != Activity.RESULT_OK) {
            complete(request, null, "mobile.speech.voices.user_cancelled"); return
        }
        val uri = data?.data
        if (uri == null || uri.scheme != "content" || (data.clipData?.itemCount ?: 0) > 1) {
            complete(request, null, "mobile.speech.voice_package_invalid"); return
        }
        request.received = true
        try {
            reader.execute {
                val result = try {
                    check(!request.cancelled.get() && request.binding.current())
                    val input = activity.contentResolver.openInputStream(uri)
                        ?: error("mobile.speech.voice_package_unreadable")
                    input.use {
                        JSONObject(importer(request.binding, request.revision, it) {
                            !request.cancelled.get() && request.binding.current()
                        })
                    }
                } catch (_: Exception) {
                    JSONObject().put("ok", false).put("error_code", "mobile.speech.voice_import_failed")
                }
                main.post {
                    if (result.optBoolean("ok")) complete(request, result.optJSONObject("data"), null)
                    else complete(request, null, result.optString("error_code", "mobile.speech.voice_import_failed"))
                }
            }
        } catch (_: Exception) { complete(request, null, "mobile.speech.voice_import_unavailable") }
    }

    private fun complete(request: Pending, value: JSONObject?, error: String?) {
        if (closed || pending !== request) return
        pending = null
        if (!request.cancelled.get() && request.binding.matches(currentBinding())) request.reply(value, error)
    }

    fun refresh() {
        pending?.takeIf { !it.binding.matches(currentBinding()) }?.let {
            it.cancelled.set(true)
            pending = null
        }
    }

    fun release() {
        closed = true
        pending?.cancelled?.set(true)
        pending = null
        // A native load cannot be forcibly stopped; its port retains the physical lease until return.
        reader.shutdown()
    }

    companion object { const val REQUEST_CODE = 814 }
}
