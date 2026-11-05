package com.yichen.android

import android.app.Application
import android.app.Service
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Message
import android.os.Messenger
import android.os.ParcelFileDescriptor
import android.os.Process
import android.system.Os
import android.system.OsConstants
import com.k2fsa.sherpa.onnx.OfflineTts
import com.k2fsa.sherpa.onnx.OfflineTtsConfig
import com.k2fsa.sherpa.onnx.OfflineTtsModelConfig
import com.k2fsa.sherpa.onnx.OfflineTtsVitsModelConfig
import org.json.JSONObject
import java.io.FileInputStream
import java.security.MessageDigest
import java.util.concurrent.Executors

// The pinned JNI looks up invoke(float[]): Integer, which an indy lambda does not expose.
internal class UserTtsGenerationCallback(private val maximumWavBytes: Long = MobileTtsUserModelService.MAX_WAV_BYTES) : (FloatArray) -> Int {
    private var emitted = 0L
    var limitExceeded = false
        private set

    init { require(maximumWavBytes in 45L..MobileTtsUserModelService.MAX_WAV_BYTES) }

    override fun invoke(samples: FloatArray): Int {
        if (limitExceeded || samples.size.toLong() > (maximumWavBytes - 44L) / 2L - emitted) {
            limitExceeded = true
            return 0
        }
        emitted += samples.size.toLong()
        return 1
    }
}

/** Native failure boundary, not a same-UID security sandbox. No identity, credentials, paths or code cross IPC. */
class MobileTtsUserModelService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private var admitted = false
    private var operation: String? = null
    private val endpoint = Messenger(object : Handler(Looper.getMainLooper()) {
        override fun handleMessage(message: Message) {
            if (message.sendingUid != applicationInfo.uid || Application.getProcessName() != "$packageName:tts_user_model") return
            if (message.what == STOP && message.data.keySet() == setOf("call_id") && message.data.getString("call_id") == operation) {
                Process.killProcess(Process.myPid())
                return
            }
            if (message.what != EXECUTE || admitted) return
            admitted = true
            execute(message.data)
        }
    })

    private fun execute(request: Bundle) {
        val model = request.getParcelable("model", ParcelFileDescriptor::class.java)
        val tokens = request.getParcelable("tokens", ParcelFileDescriptor::class.java)
        val lexicon = request.getParcelable("lexicon", ParcelFileDescriptor::class.java)
        val response = request.getParcelable("response", ParcelFileDescriptor::class.java)
        val wave = request.getParcelable("wave", ParcelFileDescriptor::class.java)
        val callId = request.getString("call_id")
        val kind = request.getString("operation")
        val keys = setOf("call_id", "operation", "model", "tokens", "lexicon", "response", "timeout_ms") +
            if (kind == "generate") setOf("wave", "text", "speaker_id") else emptySet()
        val timeout = request.getLong("timeout_ms", 0)
        if (model == null || tokens == null || lexicon == null || response == null || callId?.matches(Regex("[0-9a-f]{32}")) != true ||
            kind !in setOf("validate", "generate") || request.keySet() != keys || timeout !in 1_000L..MAX_TIMEOUT_MS ||
            (kind == "generate" && wave == null)) {
            listOfNotNull(model, tokens, lexicon, response, wave).forEach { runCatching { it.close() } }
            Process.killProcess(Process.myPid())
            return
        }
        operation = callId
        val deadline = Runnable { Process.killProcess(Process.myPid()) }
        main.postDelayed(deadline, timeout + 1_000L)
        worker.execute {
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)
            val result = JSONObject().put("call_id", callId).put("profile", PROFILE)
                .put("pid", Process.myPid()).put("uid", Process.myUid()).put("operation", kind)
            var failureStage = "input_descriptors"
            try {
                regular(model, TtsVoicePackage.MAX_MODEL_BYTES)
                regular(tokens, TtsVoicePackage.MAX_TEXT_BYTES.toLong())
                regular(lexicon, TtsVoicePackage.MAX_TEXT_BYTES.toLong())
                failureStage = "native_load"
                val tts = OfflineTts(config = OfflineTtsConfig(model = OfflineTtsModelConfig(
                    vits = OfflineTtsVitsModelConfig(model = descriptorPath(model), tokens = descriptorPath(tokens),
                        lexicon = descriptorPath(lexicon)), numThreads = 1, debug = false, provider = "cpu"), maxNumSentences = 1))
                try {
                    failureStage = "native_pointer"
                    val pointer = OfflineTts::class.java.getDeclaredField("ptr").apply { isAccessible = true }
                    check(pointer.getLong(tts) != 0L)
                    failureStage = "native_metadata"
                    val speakers = maxOf(1, tts.numSpeakers())
                    val rate = tts.sampleRate()
                    require(speakers in 1..1024 && rate in 8000..96000)
                    result.put("num_speakers", speakers).put("sample_rate", rate)
                    if (kind == "generate") {
                        failureStage = "generate_request"
                        val text = request.getString("text") ?: error("text")
                        val speaker = request.getInt("speaker_id", -1)
                        require(request.get("speaker_id") is Int && speaker in 0 until speakers && text.isNotBlank() &&
                            text.toByteArray(Charsets.UTF_8).size <= MAX_TEXT_BYTES && text.codePointCount(0, text.length) <= 4000)
                        val output = checkNotNull(wave)
                        failureStage = "output_descriptor"
                        val stat = Os.fstat(output.fileDescriptor)
                        check(OsConstants.S_ISREG(stat.st_mode) && stat.st_size == 0L)
                        val callback = UserTtsGenerationCallback()
                        failureStage = "native_generate"
                        val audio = tts.generateWithCallback(text, speaker, 1.0f, callback)
                        failureStage = "audio_validate"
                        require(!callback.limitExceeded && audio.sampleRate == rate && audio.samples.isNotEmpty() &&
                            audio.samples.size.toLong() * 2L + 44L <= MAX_WAV_BYTES && audio.samples.all { it.isFinite() })
                        failureStage = "wave_save"
                        check(audio.save(descriptorPath(output)))
                        failureStage = "wave_sync"
                        Os.fsync(output.fileDescriptor)
                        val size = Os.fstat(output.fileDescriptor).st_size
                        require(size in 45L..MAX_WAV_BYTES)
                        // The parent opened this descriptor read/write; re-open only this fixed numeric FD for hashing.
                        val digest = MessageDigest.getInstance("SHA-256")
                        failureStage = "wave_hash"
                        var measured = 0L
                        FileInputStream(descriptorPath(output)).use { input ->
                            val bytes = ByteArray(64 * 1024)
                            while (true) {
                                val count = input.read(bytes)
                                if (count < 0) break
                                measured += count; require(measured <= MAX_WAV_BYTES); digest.update(bytes, 0, count)
                            }
                        }
                        require(measured == size)
                        result.put("wav_bytes", size).put("wav_sha256", digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) })
                    }
                } finally {
                    val precedingStage = failureStage
                    failureStage = "native_release"
                    tts.release()
                    failureStage = precedingStage
                }
                result.put("ok", true)
            } catch (_: Throwable) {
                // Native abort/_Exit is contained by this process and is observed as EOF/death by the parent.
                result.put("ok", false).put("error_code", "mobile.speech.voices.user_worker_failed").put("failure_stage", failureStage)
            } finally {
                listOfNotNull(model, tokens, lexicon, wave).forEach { runCatching { it.close() } }
            }
            try {
                val bytes = result.toString().toByteArray(Charsets.UTF_8)
                require(bytes.size <= MAX_RESPONSE_BYTES)
                ParcelFileDescriptor.AutoCloseOutputStream(response).use { it.write(bytes) }
            } finally {
                runCatching { response.close() }
                main.post { main.removeCallbacks(deadline); Process.killProcess(Process.myPid()) }
            }
        }
    }

    private fun regular(descriptor: ParcelFileDescriptor, maximum: Long) {
        val stat = Os.fstat(descriptor.fileDescriptor)
        require(OsConstants.S_ISREG(stat.st_mode) && stat.st_size in 1L..maximum &&
            Os.fcntlInt(descriptor.fileDescriptor, OsConstants.F_GETFL, 0) and OsConstants.O_ACCMODE == OsConstants.O_RDONLY)
    }
    private fun descriptorPath(value: ParcelFileDescriptor) = "/proc/self/fd/${value.fd}"
    override fun onBind(intent: Intent?): IBinder = endpoint.binder
    override fun onDestroy() {
        worker.shutdownNow()
        if (Application.getProcessName() == "$packageName:tts_user_model") Process.killProcess(Process.myPid())
        super.onDestroy()
    }
    companion object {
        internal const val EXECUTE = 1
        internal const val STOP = 2
        internal const val PROFILE = "sherpa-onnx-1.13.4-vits-zh-fd-v1"
        internal const val MAX_TIMEOUT_MS = 180_000L
        internal const val MAX_TEXT_BYTES = 16 * 1024
        internal const val MAX_RESPONSE_BYTES = 4096
        internal const val MAX_WAV_BYTES = 32L * 1024 * 1024
    }
}
