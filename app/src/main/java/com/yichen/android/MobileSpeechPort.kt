package com.yichen.android

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaPlayer
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import com.k2fsa.sherpa.onnx.OfflineModelConfig
import com.k2fsa.sherpa.onnx.OfflineRecognizer
import com.k2fsa.sherpa.onnx.OfflineRecognizerConfig
import com.k2fsa.sherpa.onnx.OfflineSenseVoiceModelConfig
import com.k2fsa.sherpa.onnx.OfflineTts
import com.k2fsa.sherpa.onnx.OfflineTtsConfig
import com.k2fsa.sherpa.onnx.OfflineTtsModelConfig
import com.k2fsa.sherpa.onnx.OfflineTtsVitsModelConfig
import com.k2fsa.sherpa.onnx.WaveReader
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

/** Beichen's bundled inference and microphone/playback port; never a second speech agent. */
class MobileSpeechPort internal constructor(context: Context,
    private val authenticated: () -> Boolean, private val identitySession: () -> String,
    private val foreground: () -> Boolean,
    private val onNativeResourcesReleased: () -> Unit = {}) {
    private val context = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val nativeLock = ReentrantLock()
    private val userTts = MobileTtsUserModelPort(context)
    private val storageCleanupLock = ReentrantLock()
    @Volatile private var storageCleanupLease: String? = null
    private val captureLock = Any()
    private val activeCalls = ConcurrentHashMap<String, AtomicBoolean>()
    private val ttsVoiceImports = ConcurrentHashMap<String, AtomicBoolean>()
    @Volatile private var ttsVoiceMutation = false
    private val tickets = mutableMapOf<String, CaptureTicket>()
    private val microphoneInputs = mutableMapOf<String, CaptureTicket>()
    private var captureGeneration = 0L
    @Volatile private var speechRoot: File? = null
    @Volatile private var disposed = false
    @Volatile private var jniReady: Boolean? = null
    @Volatile private var loadedModelId: String? = null
    @Volatile private var playbackGeneration = 0L
    @Volatile private var capture: Capture? = null
    @Volatile private var player: MediaPlayer? = null
    private var focus: AudioFocusRequest? = null
    @Volatile private var wakeMicrophoneOwner: MobileVoiceWakeService? = null
    private var playbackAllowed: (() -> Boolean)? = null
    private var wakePlaybackPermit: MobileVoiceWakeService.ResponsePermit? = null
    private var wakePlaybackStopped: (() -> Unit)? = null
    private val audioAttributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()

    private data class CaptureTicket(val file: File, val session: String, val generation: Long,
        val wakePermit: MobileVoiceWakeService.CapturePermit? = null)
    private class Capture(val recorder: AudioRecord, val file: File, val session: String, val generation: Long,
        val wakePermit: MobileVoiceWakeService.CapturePermit? = null, val maxSeconds: Int = MAX_MICROPHONE_SECONDS,
        val wakeSilence: WakeSilenceMonitor? = null) {
        val stop = AtomicBoolean()
        lateinit var worker: Thread
        @Volatile var samples = 0
        @Volatile var error: String? = null
        @Volatile var recordingStarted = false
        @Volatile var wakeEndpoint: WakeSilenceMonitor.Result? = null
    }

    // JNI resolves invoke(float[]): Integer, not the erased indy-lambda method.
    private inner class TtsCancellationCallback(private val cancelled: AtomicBoolean,
        private val session: String) : (FloatArray) -> Int {
        override fun invoke(samples: FloatArray): Int =
            if (cancelled.get() || disposed || !authenticated() || session != identitySession()) 0 else 1
    }

    internal fun bindRoot(value: File?) {
        val next = value?.canonicalFile
        if (next != null) require(next.toPath().startsWith(context.filesDir.canonicalFile.toPath()))
        if (speechRoot != next) invalidate()
        speechRoot = next
    }

    fun sessionToken(): String {
        check(!disposed && authenticated()) { "mobile.speech.identity_unavailable" }
        return identitySession().also { check(it.isNotBlank()) }
    }

    fun voiceWakeTokenTable(): String {
        val session = sessionToken()
        val bytes = context.assets.open("voice_wake/kws-zh3m/tokens.txt").use { it.readNBytes(32_769) }
        require(bytes.isNotEmpty() && bytes.size <= 32_768) { "mobile.wake.tokens_invalid" }
        requireSession(session)
        return bytes.toString(Charsets.UTF_8)
    }

    private fun requireSession(session: String) {
        check(!disposed && authenticated() && session.isNotBlank() && session == identitySession()) {
            "mobile.speech.identity_changed"
        }
    }

    private fun root(): File = checkNotNull(speechRoot) { "mobile.speech.root_unavailable" }

    private fun ttsVoiceLibrary() = MobileTtsVoiceLibrary(context, root()).library

    internal fun ttsVoiceStatusJson(authSessionId: String): String = try {
        requireSession(authSessionId)
        val state = ttsVoiceLibrary().projection()
        requireSession(authSessionId)
        success(state.put("busy", ttsVoiceMutation || activeCalls.isNotEmpty() || storageCleanupLease != null || userTts.busy))
    } catch (error: Throwable) { failure(errorCode(error, "mobile.speech.voices.read_failed")) }

    internal fun selectTtsVoiceJson(authSessionId: String, expectedRevision: Long, modelId: String, speakerId: Int): String =
        changeTtsVoice(authSessionId, false, { true }) { library, current ->
            library.projection(library.select(expectedRevision, modelId, speakerId, current))
        }

    internal fun removeTtsVoiceJson(authSessionId: String, expectedRevision: Long, modelId: String): String =
        changeTtsVoice(authSessionId, false, { true }) { library, current ->
            library.projection(library.remove(expectedRevision, modelId, current))
        }

    /** User-picked stream only. Validation allocates/releases the existing engine, never synthesizes or plays. */
    internal fun importTtsVoiceJson(authSessionId: String, expectedRevision: Long, input: InputStream,
        current: () -> Boolean): String = changeTtsVoice(authSessionId, true, current) { library, stillCurrent ->
        val prepared = library.prepare(input, expectedRevision, stillCurrent)
        try {
            check(stillCurrent()) { "mobile.speech.voices.scope_changed" }
            check(nativeAvailable()) { "mobile.speech.runtime_unavailable" }
            val memory = android.app.ActivityManager.MemoryInfo()
            context.getSystemService(android.app.ActivityManager::class.java).getMemoryInfo(memory)
            check(!memory.lowMemory && memory.availMem > prepared.manifest.files.getValue("model.onnx").size * 3 + 64L * 1024 * 1024) {
                "mobile.speech.voices.memory_unavailable"
            }
            // Dynamic graph/native failures are not made safe by metadata: all user-model JNI lives in a private process.
            val loaded = userTts.execute(prepared.folder, stillCurrent)
            require(loaded.getInt("num_speakers") == prepared.manifest.numSpeakers && loaded.getInt("sample_rate") == prepared.manifest.sampleRate) {
                "mobile.speech.voices.native_metadata_mismatch"
            }
            check(stillCurrent()) { "mobile.speech.voices.scope_changed" }
            prepared.nativeValidated = true
            library.projection(library.publish(prepared, expectedRevision, stillCurrent))
        } finally { if (!userTts.busy) library.discard(prepared) }
    }

    internal fun cancelTtsVoiceImports() { ttsVoiceImports.values.forEach { it.set(true) } }

    private fun changeTtsVoice(session: String, importing: Boolean, current: () -> Boolean,
        action: (TtsVoiceLibrary, () -> Boolean) -> JSONObject): String {
        if (Looper.myLooper() == Looper.getMainLooper()) return failure("mobile.speech.voices.worker_required")
        val id = UUID.randomUUID().toString().replace("-", "")
        val cancelled = AtomicBoolean()
        var locked = false
        var admitted = false
        try {
            requireSession(session)
            check((importing || foreground()) && current()) { "mobile.speech.voices.scope_changed" }
            storageCleanupLock.withLock {
                check(storageCleanupLease == null && !ttsVoiceMutation && !userTts.busy && activeCalls.isEmpty() &&
                    capture == null && player == null && wakeMicrophoneOwner == null) { "mobile.speech.voices.busy" }
                check(nativeLock.tryLock()) { "mobile.speech.voices.busy" }
                locked = true
                ttsVoiceMutation = true
                activeCalls[id] = cancelled
                if (importing) ttsVoiceImports[id] = cancelled
                admitted = true
            }
            val stillCurrent = {
                !cancelled.get() && !disposed && (importing || foreground()) && authenticated() && identitySession() == session && current()
            }
            val data = action(ttsVoiceLibrary(), stillCurrent)
            requireSession(session)
            check(stillCurrent()) { "mobile.speech.voices.publication_unknown" }
            return success(data.put("busy", false))
        } catch (error: Throwable) {
            val code = when (error.message) {
                "mobile.attachments.scope_changed" -> "mobile.speech.voices.scope_changed"
                "mobile.attachments.file_limit" -> "mobile.speech.voices.file_limit"
                else -> errorCode(error, if (importing) "mobile.speech.voices.package_invalid" else "mobile.speech.voices.change_failed")
            }
            return failure(code)
        } finally {
            if (admitted) storageCleanupLock.withLock {
                ttsVoiceImports.remove(id, cancelled)
                activeCalls.remove(id, cancelled)
                ttsVoiceMutation = false
            }
            if (locked) nativeLock.unlock()
            if (admitted) main.post { onNativeResourcesReleased() }
        }
    }

    private fun loadBuiltinVits(modelRoot: File): OfflineTts {
        val tts = OfflineTts(config = OfflineTtsConfig(model = OfflineTtsModelConfig(
            vits = OfflineTtsVitsModelConfig(model = File(modelRoot, "model.int8.onnx").absolutePath,
                lexicon = File(modelRoot, "lexicon.txt").absolutePath, tokens = File(modelRoot, "tokens.txt").absolutePath),
            numThreads = 1, debug = false, provider = "cpu"),
            ruleFsts = listOf("phone.fst", "date.fst", "number.fst").joinToString(",") {
                File(modelRoot, it).absolutePath }, maxNumSentences = 1))
        // In 1.13.4 config rejection can return ptr=0, while numSpeakers dereferences it unchecked.
        // Keep this guard tied to the bundled API rather than asking JNI to inspect a null model.
        try {
            val pointer = OfflineTts::class.java.getDeclaredField("ptr").apply { isAccessible = true }
            check(pointer.getLong(tts) != 0L) { "mobile.speech.voices.native_load_failed" }
            return tts
        } catch (error: Throwable) { tts.release(); throw error }
    }

    internal fun wakePromptRoot(authSessionId: String): File {
        requireSession(authSessionId)
        val retained = root()
        requireSession(authSessionId)
        return retained
    }

    private fun success(data: JSONObject) = JSONObject().put("ok", true).put("data", data).toString()
    private fun failure(code: String) = JSONObject().put("ok", false).put("error_code", code).toString()
    private fun errorCode(error: Throwable, fallback: String): String = error.message?.takeIf {
        it.startsWith("mobile.speech.") && it.length <= 160
    } ?: fallback

    fun cancel(callId: String) { activeCalls[callId]?.set(true) }

    fun beginStorageCleanupJson(authSessionId: String, generation: Long): String {
        if (!storageCleanupLock.tryLock()) return failure("mobile.storage.files.busy")
        try {
            if (generation < 0 || disposed || !authenticated() || identitySession() != authSessionId ||
                storageCleanupLease != null || userTts.busy || activeCalls.isNotEmpty() || capture != null || player != null || wakeMicrophoneOwner != null)
                return failure("mobile.storage.files.busy")
            val token = UUID.randomUUID().toString()
            storageCleanupLease = token
            return JSONObject().put("ok", true).put("token", token).toString()
        } finally { storageCleanupLock.unlock() }
    }

    fun endStorageCleanup(token: String): Boolean = storageCleanupLock.withLock {
        if (storageCleanupLease != token) return false
        storageCleanupLease = null
        true
    }

    fun healthJson(): String = try {
        sessionToken()
        val models = JSONObject()
        val ready = nativeAvailable()
        for ((id, dir) in MODEL_DIRECTORIES) {
            val files = context.assets.list("speech_models/$dir")?.toSet().orEmpty()
            val installed = REQUIRED_FILES.getValue(dir).all { it in files }
            models.put(id, JSONObject().put("installed", installed).put("available", ready && installed)
                .put("loaded", loadedModelId == id))
        }
        success(JSONObject().put("status", if (ready && MODEL_DIRECTORIES.keys.all {
                models.getJSONObject(it).getBoolean("available") }) "ready" else "unavailable")
            .put("runtime", "sherpa-onnx-jni").put("runtime_available", ready).put("num_threads", 1)
            .put("inference_running", activeCalls.isNotEmpty()).put("models", models)
            .put("execution_state", if (loadedModelId != null) "inferring" else if (activeCalls.isNotEmpty()) "preparing" else "idle")
            .put("loaded_model", loadedModelId ?: JSONObject.NULL)
            .put("storage_cleanup", storageCleanupLease != null)
            .put("tts_voice_management", !ttsVoiceMutation && !userTts.busy).put("tts_selection_mode", "native-selected")
            .put("tts_user_worker_busy", userTts.busy)
            .put("idle_models_loaded", false).put("network_fallback", false))
    } catch (error: Throwable) { failure(errorCode(error, "mobile.speech.runtime_unavailable")) }

    private fun nativeAvailable(): Boolean {
        if (jniReady != null) return jniReady == true
        synchronized(this) {
            if (jniReady == null) jniReady = try { System.loadLibrary("sherpa-onnx-jni"); true }
                catch (_: UnsatisfiedLinkError) { false }
        }
        return jniReady == true
    }

    fun invokeJson(callId: String, operation: String, payloadJson: String): String {
        if (Looper.myLooper() == Looper.getMainLooper()) return failure("mobile.speech.main_thread_inference_denied")
        if (!callId.matches(Regex("[0-9a-f]{32}")) || payloadJson.length > 32768)
            return failure("mobile.speech.request_invalid")
        val cancelled = AtomicBoolean()
        storageCleanupLock.withLock {
            if (storageCleanupLease != null) return failure("mobile.speech.storage_cleanup_busy")
            if (ttsVoiceMutation) return failure("mobile.speech.voices.busy")
            if (userTts.busy) return failure("mobile.speech.voices.user_worker_busy")
            if (activeCalls.putIfAbsent(callId, cancelled) != null) return failure("mobile.speech.call_id_reused")
        }
        var output: File? = null
        var completed = false
        try {
            val payload = JSONObject(payloadJson)
            val session = payload.getString("identity_session")
            requireSession(session)
            check(nativeAvailable()) { "mobile.speech.runtime_unavailable" }
            return nativeLock.withLock {
                check(!cancelled.get()) { "mobile.speech.inference_cancelled" }
                requireSession(session)
                check(wakeMicrophoneOwner == null) { "mobile.speech.keyword_listener_busy" }
                val data = when (operation) {
                    "speech_to_text" -> {
                        require(payload.keys().asSequence().toSet() == setOf("identity_session", "audio_path"))
                        val source = File(payload.getString("audio_path")).canonicalFile
                        val inbox = File(root(), "uploads/speech").canonicalFile
                        check(source.parentFile == inbox && source.isFile && source.length() in 45..MAX_INPUT_BYTES) {
                            "mobile.speech.audio_path_invalid"
                        }
                        validateMicrophoneWave(source)
                        val modelRoot = materializeModel("sensevoice-zh-int8", cancelled, session)
                        check(!cancelled.get()) { "mobile.speech.inference_cancelled" }
                        requireSession(session)
                        val recognizer = OfflineRecognizer(config = OfflineRecognizerConfig(
                            modelConfig = OfflineModelConfig(
                                senseVoice = OfflineSenseVoiceModelConfig(
                                    model = File(modelRoot, "model.int8.onnx").absolutePath,
                                    language = "zh", useInverseTextNormalization = true),
                                tokens = File(modelRoot, "tokens.txt").absolutePath,
                                numThreads = 1, debug = false, provider = "cpu")))
                        loadedModelId = "sensevoice_zh_int8"
                        try {
                            check(!cancelled.get()) { "mobile.speech.inference_cancelled" }
                            val wave = WaveReader.readWave(source.absolutePath)
                            check(wave.sampleRate == SAMPLE_RATE && wave.samples.isNotEmpty()
                                && wave.samples.size <= SAMPLE_RATE * MAX_INPUT_SECONDS) { "mobile.speech.audio_invalid" }
                            val stream = recognizer.createStream()
                            try {
                                stream.acceptWaveform(wave.samples, wave.sampleRate)
                                recognizer.decode(stream)
                                check(!cancelled.get()) { "mobile.speech.inference_cancelled" }
                                requireSession(session)
                                val text = recognizer.getResult(stream).text.replace(Regex("<\\|[^|>]+\\|>"), "").trim()
                                JSONObject().put("text", text).put("model", "sensevoice_zh_int8")
                            } finally { stream.release() }
                        } finally { try { recognizer.release() } finally { loadedModelId = null } }
                    }
                    "text_to_speech" -> {
                        require(payload.keys().asSequence().toSet() == setOf("identity_session", "audio_path", "text", "voice"))
                        val text = payload.getString("text").trim()
                        check(text.isNotEmpty() && text.codePointCount(0, text.length) <= 4000) { "mobile.speech.text_invalid" }
                        val requestedVoice = payload.getString("voice")
                        val selection = if (requestedVoice == "native-selected") ttsVoiceLibrary().selected()
                            else {
                                val speaker = requestedVoice.trim().lowercase().removePrefix("speaker-").toIntOrNull()
                                check(speaker != null && speaker in 0..173) { "mobile.speech.voice_invalid" }
                                TtsVoiceLibrary.Selection(TtsVoiceLibrary.BUILTIN, speaker) to null
                            }
                        val voice = selection.first.speakerId
                        val target = File(payload.getString("audio_path")).canonicalFile
                        val artifacts = File(root(), "artifacts").canonicalFile
                        check(target.parentFile == artifacts && target.name.matches(Regex("speech-[0-9a-f]{32}\\.wav"))) {
                            "mobile.speech.output_path_invalid"
                        }
                        check(artifacts.isDirectory || artifacts.mkdirs()) { "mobile.speech.output_unavailable" }
                        check(target.createNewFile()) { "mobile.speech.output_already_exists" }
                        output = target
                        val modelRoot = selection.second ?: materializeModel("vits-aishell3-zh-int8", cancelled, session)
                        val imported = selection.second != null
                        val evidence = if (imported) VitsOnnxEnvelope.inspect(File(modelRoot, "model.onnx")) {
                            !cancelled.get() && !disposed && authenticated() && session == identitySession()
                        } else null
                        check(!cancelled.get()) { "mobile.speech.inference_cancelled" }
                        requireSession(session)
                        loadedModelId = if (imported) selection.first.modelId else "vits_aishell3_zh_int8"
                        try {
                            val sampleRate = if (imported) {
                                val observed = userTts.execute(modelRoot, {
                                    !cancelled.get() && !disposed && authenticated() && session == identitySession()
                                }, text, voice, target)
                                require(observed.getInt("num_speakers") == checkNotNull(evidence).numSpeakers &&
                                    observed.getInt("sample_rate") == evidence.sampleRate) { "mobile.speech.voices.native_metadata_mismatch" }
                                observed.getInt("sample_rate")
                            } else {
                                val tts = loadBuiltinVits(modelRoot)
                                try {
                                    check(voice in 0 until maxOf(1, tts.numSpeakers())) { "mobile.speech.voice_invalid" }
                                    val audio = tts.generateWithCallback(text, voice, 1.0f, TtsCancellationCallback(cancelled, session))
                                    check(!cancelled.get()) { "mobile.speech.inference_cancelled" }
                                    requireSession(session)
                                    check(audio.samples.isNotEmpty() && audio.sampleRate in 8000..96000 && audio.samples.all { it.isFinite() }) {
                                        "mobile.speech.synthesis_output_invalid"
                                    }
                                    check(audio.save(target.absolutePath) && target.length() > 44) { "mobile.speech.synthesis_output_invalid" }
                                    audio.sampleRate
                                } finally { tts.release() }
                            }
                            JSONObject().put("audio_path", target.absolutePath).put("sample_rate", sampleRate)
                                .put("model", loadedModelId).put("voice_model_id", selection.first.modelId).put("speaker_id", voice)
                        } finally { loadedModelId = null }
                    }
                    else -> throw IllegalArgumentException("mobile.speech.operation_unsupported")
                }
                check(!cancelled.get()) { "mobile.speech.inference_cancelled" }
                requireSession(session)
                completed = true
                success(data)
            }
        } catch (error: Throwable) { return failure(errorCode(error, "mobile.speech.inference_failed")) }
        finally {
            activeCalls.remove(callId, cancelled)
            if (!completed && !userTts.busy) output?.delete()
            main.post { onNativeResourcesReleased() }
        }
    }

    private fun materializeModel(directory: String, cancelled: AtomicBoolean, session: String): File {
        val manifest = context.assets.open("speech_models/speech_models.json").bufferedReader().use { JSONObject(it.readText()) }
        val definitions = manifest.getJSONArray("models")
        val model = (0 until definitions.length()).map { definitions.getJSONObject(it) }
            .single { it.getString("directory") == directory }
        val revision = model.getString("revision")
        check(revision.matches(Regex("[0-9a-f]{40}"))) { "mobile.speech.manifest_invalid" }
        val folder = File(context.noBackupFilesDir, "speech_models/$revision/$directory")
        check(folder.isDirectory || folder.mkdirs()) { "mobile.speech.model_storage_unavailable" }
        val expected = model.getJSONArray("files")
        for (filename in REQUIRED_FILES.getValue(directory)) {
            requireSession(session)
            check(!cancelled.get()) { "mobile.speech.inference_cancelled" }
            val definition = (0 until expected.length()).map { expected.getJSONObject(it) }
                .single { it.getString("path") == filename }
            val size = definition.getLong("size")
            val target = File(folder, filename)
            if (target.isFile && target.length() == size) continue
            check(!target.exists()) { "mobile.speech.model_cache_invalid" }
            val partial = File(folder, "$filename.${UUID.randomUUID()}.part")
            try {
                context.assets.open("speech_models/$directory/$filename").use { source ->
                    FileOutputStream(partial).use { sink ->
                        val buffer = ByteArray(256 * 1024)
                        var total = 0L
                        while (true) {
                            requireSession(session)
                            check(!cancelled.get()) { "mobile.speech.inference_cancelled" }
                            val count = source.read(buffer)
                            if (count < 0) break
                            total += count
                            check(total <= size) { "mobile.speech.model_size_invalid" }
                            sink.write(buffer, 0, count)
                        }
                        check(total == size) { "mobile.speech.model_size_invalid" }
                        sink.fd.sync()
                    }
                }
                check(!target.exists() && partial.renameTo(target)) { "mobile.speech.model_storage_unavailable" }
            } finally { partial.delete() }
        }
        return folder
    }

    // Only our foreground recorder's canonical format reaches this adapter.
    // Validate byte/frame bounds before allowing the JNI WAV reader to allocate.
    private fun validateMicrophoneWave(file: File) {
        RandomAccessFile(file, "r").use { source ->
            val bytes = ByteArray(44); source.readFully(bytes)
            val header = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
            check(String(bytes, 0, 4, Charsets.US_ASCII) == "RIFF"
                && String(bytes, 8, 4, Charsets.US_ASCII) == "WAVE"
                && String(bytes, 12, 4, Charsets.US_ASCII) == "fmt "
                && header.getInt(16) == 16 && header.getShort(20).toInt() == 1
                && header.getShort(22).toInt() == 1 && header.getInt(24) == SAMPLE_RATE
                && header.getInt(28) == SAMPLE_RATE * 2 && header.getShort(32).toInt() == 2
                && header.getShort(34).toInt() == 16 && String(bytes, 36, 4, Charsets.US_ASCII) == "data"
                && header.getInt(40) > 0 && header.getInt(40) % 2 == 0
                && header.getInt(40).toLong() + 44 == file.length()
                && header.getInt(4).toLong() + 8 == file.length()
                && header.getInt(40) / 2 <= SAMPLE_RATE * MAX_INPUT_SECONDS) { "mobile.speech.audio_invalid" }
        }
    }

    fun startMicrophoneCaptureJson(): String = startCaptureJson(null)

    internal fun startWakeCaptureJson(permit: MobileVoiceWakeService.CapturePermit): String = startCaptureJson(permit)

    private fun captureAllowed(permit: MobileVoiceWakeService.CapturePermit?): Boolean =
        if (permit == null) foreground() else permit.current(this)

    private fun startCaptureJson(permit: MobileVoiceWakeService.CapturePermit?): String = try {
        storageCleanupLock.withLock {
        check(storageCleanupLease == null) { "mobile.speech.storage_cleanup_busy" }
        check(!ttsVoiceMutation) { "mobile.speech.voices.busy" }
        check(!userTts.busy) { "mobile.speech.voices.user_worker_busy" }
        val session = sessionToken()
        if (permit == null) check(foreground()) { "mobile.speech.microphone_foreground_required" }
        else check(permit.claim(this) && permit.scope.target.authSessionId == session) { "mobile.speech.wake_lease_invalid" }
        val silenceSeconds = if (permit != null) MobileWakeCapturePreferences(context,
            MobileWakeAudioBinding(wakePromptRoot(session), session, permit.scope.generation)).snapshot().silenceSeconds else null
        check(context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            "mobile.speech.microphone_permission_required"
        }
        check(Looper.myLooper() == Looper.getMainLooper()) { "mobile.speech.microphone_ui_thread_required" }
        stopPlayback()
        synchronized(captureLock) {
            check(wakeMicrophoneOwner == null) { "mobile.speech.keyword_listener_busy" }
            if (permit != null) check(activeCalls.isEmpty()) { "mobile.speech.inference_busy" }
            capture?.let { if (!it.worker.isAlive && it.error != null) { it.file.delete(); capture = null } }
            check(capture == null) { "mobile.speech.microphone_busy" }
            tickets.values.forEach { it.file.delete() }; tickets.clear()
            microphoneInputs.values.forEach { it.file.delete() }; microphoneInputs.clear()
            captureGeneration++
            val folder = File(root(), "uploads/microphone")
            check(folder.isDirectory || folder.mkdirs()) { "mobile.speech.microphone_storage_unavailable" }
            val file = File(folder, "microphone-${UUID.randomUUID().toString().replace("-", "")}.wav")
            check(file.createNewFile()) { "mobile.speech.microphone_storage_unavailable" }
            var pendingRecorder: AudioRecord? = null
            try {
                val minimum = AudioRecord.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
                check(minimum > 0) { "mobile.speech.microphone_unavailable" }
                val recorder = AudioRecord.Builder().setAudioSource(MediaRecorder.AudioSource.MIC)
                    .setAudioFormat(AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setSampleRate(SAMPLE_RATE).setChannelMask(AudioFormat.CHANNEL_IN_MONO).build())
                    .setBufferSizeInBytes(maxOf(minimum, 4096)).build().also { pendingRecorder = it }
                check(recorder.state == AudioRecord.STATE_INITIALIZED) { "mobile.speech.microphone_unavailable" }
                val next = Capture(recorder, file, session, captureGeneration, permit,
                    if (permit == null) MAX_MICROPHONE_SECONDS else WAKE_RESOURCE_SECONDS,
                    silenceSeconds?.let { WakeSilenceMonitor(it, SAMPLE_RATE, SAMPLE_RATE * WAKE_RESOURCE_SECONDS) })
                next.worker = Thread({ record(next) }, "yichen-owned-microphone")
                capture = next
                next.worker.start()
                pendingRecorder = null
                success(JSONObject().put("state", "recording").put("max_seconds", next.maxSeconds))
            } catch (error: Throwable) {
                pendingRecorder?.release()
                if (capture?.file == file) capture = null
                file.delete()
                throw error
            }
        }
        }
    } catch (error: Throwable) { failure(errorCode(error, "mobile.speech.microphone_failed")) }

    private fun record(value: Capture) {
        try {
            RandomAccessFile(value.file, "rw").use { sink ->
                sink.write(ByteArray(44))
                value.recorder.startRecording()
                check(value.recorder.recordingState == AudioRecord.RECORDSTATE_RECORDING) {
                    "mobile.speech.microphone_unavailable"
                }
                value.recordingStarted = true
                val samples = ShortArray(1024)
                val bytes = ByteArray(2048)
                while (!value.stop.get() && value.samples < SAMPLE_RATE * value.maxSeconds) {
                    requireSession(value.session)
                    check(captureAllowed(value.wakePermit)) { "mobile.speech.microphone_authorization_revoked" }
                    check(microphonePermission()) { "mobile.speech.microphone_permission_required" }
                    val count = value.recorder.read(samples, 0,
                        minOf(samples.size, SAMPLE_RATE * value.maxSeconds - value.samples), AudioRecord.READ_BLOCKING)
                    check(count > 0) { "mobile.speech.microphone_read_failed" }
                    for (index in 0 until count) {
                        bytes[index * 2] = samples[index].toByte()
                        bytes[index * 2 + 1] = (samples[index].toInt() shr 8).toByte()
                    }
                    sink.write(bytes, 0, count * 2)
                    value.samples += count
                    value.wakeSilence?.let { monitor ->
                        value.wakeEndpoint = monitor.accept(samples, count)
                    }
                    if (value.wakeEndpoint != null && value.wakeEndpoint != WakeSilenceMonitor.Result.RECORDING) break
                }
                if (value.wakeSilence != null && value.error == null) {
                    value.error = when (value.wakeEndpoint) {
                        WakeSilenceMonitor.Result.SPEECH_COMPLETE -> null
                        WakeSilenceMonitor.Result.NO_SPEECH -> "mobile.speech.wake_no_speech_detected"
                        WakeSilenceMonitor.Result.RESOURCE_LIMIT -> "mobile.speech.wake_capture_resource_limit"
                        else -> "mobile.speech.microphone_cancelled"
                    }
                }
                if (value.samples > 0) {
                    sink.seek(0); sink.write(waveHeader(value.samples * 2))
                    sink.fd.sync()
                }
            }
        } catch (error: Throwable) { value.error = errorCode(error, "mobile.speech.microphone_failed") }
        finally {
            value.stop.set(true)
            try { value.recorder.stop() } catch (_: IllegalStateException) { }
            value.recorder.release()
            if (value.error != null || value.samples == 0) value.file.delete()
            synchronized(captureLock) {
                if (capture === value && value.generation != captureGeneration) capture = null
            }
            main.post { onNativeResourcesReleased() }
        }
    }

    /** Called on the owner worker, not the UI thread, because recorder drain can wait. */
    fun finishMicrophoneCaptureJson(): String = finishCaptureJson(null)

    internal fun finishWakeCaptureJson(permit: MobileVoiceWakeService.CapturePermit): String = finishCaptureJson(permit)

    internal fun wakeCaptureState(permit: MobileVoiceWakeService.CapturePermit): Pair<Boolean, Boolean> {
        val value = capture?.takeIf { it.wakePermit === permit } ?: return false to true
        return value.recordingStarted to value.stop.get()
    }

    private fun finishCaptureJson(permit: MobileVoiceWakeService.CapturePermit?): String {
        if (Looper.myLooper() == Looper.getMainLooper()) return failure("mobile.speech.main_thread_drain_denied")
        val value = synchronized(captureLock) { capture } ?: return failure("mobile.speech.microphone_not_recording")
        return try {
            check(value.wakePermit === permit) { "mobile.speech.capture_owner_mismatch" }
            value.stop.set(true)
            value.worker.join(2000)
            check(!value.worker.isAlive) { "mobile.speech.microphone_drain_pending" }
            requireSession(value.session)
            check(captureAllowed(value.wakePermit)) { "mobile.speech.microphone_authorization_revoked" }
            check(microphonePermission()) { "mobile.speech.microphone_permission_required" }
            check(value.error == null && value.samples > 0 && value.file.isFile) {
                value.error ?: "mobile.speech.microphone_empty"
            }
            check(permit == null || value.wakeEndpoint == WakeSilenceMonitor.Result.SPEECH_COMPLETE) {
                "mobile.speech.wake_endpoint_unconfirmed"
            }
            synchronized(captureLock) {
                check(capture === value) { "mobile.speech.microphone_changed" }
                requireSession(value.session)
                check(value.generation == captureGeneration && value.error == null && captureAllowed(value.wakePermit)) {
                    "mobile.speech.microphone_cancelled"
                }
                check(microphonePermission()) { "mobile.speech.microphone_permission_required" }
                capture = null
                val ticket = UUID.randomUUID().toString().replace("-", "")
                tickets[ticket] = CaptureTicket(value.file, value.session, value.generation, value.wakePermit)
                success(JSONObject().put("capture_ticket", ticket).put("input_kind", "microphone")
                    .put("duration_ms", value.samples.toLong() * 1000 / SAMPLE_RATE))
            }
        } catch (error: Throwable) {
            if (!value.worker.isAlive) synchronized(captureLock) {
                if (capture === value) { capture = null; value.file.delete() }
            }
            failure(errorCode(error, "mobile.speech.microphone_failed"))
        }
    }

    fun consumeMicrophoneCaptureJson(ticket: String): String = consumeCaptureJson(ticket, foregroundOnly = false)

    fun consumeVoiceMessageCaptureJson(ticket: String): String = consumeCaptureJson(ticket, foregroundOnly = true)

    private fun consumeCaptureJson(ticket: String, foregroundOnly: Boolean): String = try {
        check(ticket.matches(Regex("[0-9a-f]{32}"))) { "mobile.speech.capture_ticket_invalid" }
        synchronized(captureLock) {
            val item = checkNotNull(tickets.remove(ticket)) { "mobile.speech.capture_ticket_invalid" }
            try {
                requireSession(item.session)
                check(!foregroundOnly || item.wakePermit == null) { "mobile.speech.capture_owner_mismatch" }
                check(item.generation == captureGeneration && captureAllowed(item.wakePermit)) { "mobile.speech.microphone_cancelled" }
                check(microphonePermission()) { "mobile.speech.microphone_permission_required" }
                check(item.file.isFile && item.file.parentFile.canonicalFile == File(root(), "uploads/microphone").canonicalFile) {
                    "mobile.speech.capture_path_invalid"
                }
                microphoneInputs[ticket] = item
                success(JSONObject().put("audio_path", item.file.absolutePath).put("input_kind", "microphone"))
            } catch (error: Throwable) { item.file.delete(); throw error }
        }
    } catch (error: Throwable) { failure(errorCode(error, "mobile.speech.capture_ticket_invalid")) }

    private fun microphonePermission() =
        context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    fun isMicrophoneCaptureCurrent(ticket: String): Boolean = synchronized(captureLock) {
        val item = microphoneInputs[ticket]
        item != null && !disposed && authenticated() && captureAllowed(item.wakePermit) && microphonePermission()
            && item.generation == captureGeneration && item.session == identitySession()
    }

    fun releaseMicrophoneCapture(ticket: String) {
        synchronized(captureLock) {
            tickets.remove(ticket)?.file?.delete()
            microphoneInputs.remove(ticket)?.file?.delete()
        }
    }

    fun cancelMicrophoneCapture() {
        synchronized(captureLock) {
            captureGeneration++
            capture?.let { value ->
                value.error = "mobile.speech.microphone_cancelled"
                value.stop.set(true)
                if (!value.worker.isAlive) { value.file.delete(); capture = null }
            }
            tickets.values.forEach { it.file.delete() }; tickets.clear()
            microphoneInputs.values.forEach { it.file.delete() }; microphoneInputs.clear()
        }
    }

    internal fun reserveWakeMicrophone(service: MobileVoiceWakeService): Boolean {
        if (!storageCleanupLock.tryLock()) return false
        return try {
            if (storageCleanupLease != null || ttsVoiceMutation || userTts.busy || !nativeLock.tryLock()) return false
            try {
            synchronized(captureLock) {
                if (disposed || !service.ownsPort(this) || capture != null || tickets.isNotEmpty()
                    || microphoneInputs.isNotEmpty() || activeCalls.isNotEmpty() || player != null || wakeMicrophoneOwner != null) false
                else { wakeMicrophoneOwner = service; true }
            }
            } finally { nativeLock.unlock() }
        } finally { storageCleanupLock.unlock() }
    }

    internal fun releaseWakeMicrophone(service: MobileVoiceWakeService) {
        synchronized(captureLock) { if (wakeMicrophoneOwner === service) wakeMicrophoneOwner = null }
    }

    internal fun revokeWakePermit(permit: MobileVoiceWakeService.CapturePermit) {
        synchronized(captureLock) {
            capture?.takeIf { it.wakePermit === permit }?.let {
                it.error = "mobile.speech.wake_lease_revoked"; it.stop.set(true)
                if (!it.worker.isAlive) { it.file.delete(); capture = null }
            }
            for (items in listOf(tickets, microphoneInputs)) {
                val keys = items.filterValues { it.wakePermit === permit }.keys.toList()
                keys.forEach { items.remove(it)?.file?.delete() }
            }
        }
    }

    internal fun revokeWakeResponse(permit: MobileVoiceWakeService.ResponsePermit) {
        if (Looper.myLooper() != Looper.getMainLooper()) { main.post { revokeWakeResponse(permit) }; return }
        if (wakePlaybackPermit === permit) stopPlayback()
    }

    internal fun playAudio(path: String, onDone: () -> Unit, onError: (String) -> Unit) {
        playAudioGuarded(path, allowed = { foreground() }, onDone, onError)
    }

    internal fun playWakeAudio(path: String, permit: MobileVoiceWakeService.ResponsePermit,
        autoPlayEnabled: () -> Boolean, deliveryCurrent: () -> Boolean,
        onDone: () -> Unit, onError: (String) -> Unit, onStopped: () -> Unit = {}) {
        playAudioGuarded(path, allowed = { permit.current(this) && autoPlayEnabled() && deliveryCurrent() },
            onDone, onError, permit, onStopped)
    }

    private fun playAudioGuarded(path: String, allowed: () -> Boolean, onDone: () -> Unit, onError: (String) -> Unit,
        wakePermit: MobileVoiceWakeService.ResponsePermit? = null, wakeStopped: (() -> Unit)? = null) {
        check(Looper.myLooper() == Looper.getMainLooper())
        try {
            storageCleanupLock.withLock {
            check(storageCleanupLease == null) { "mobile.speech.storage_cleanup_busy" }
            val session = sessionToken()
            check(allowed()) { "mobile.speech.playback_authorization_required" }
            val source = File(path).canonicalFile
            check(source.isFile && source.parentFile == File(root(), "artifacts").canonicalFile) {
                "mobile.speech.playback_path_invalid"
            }
            stopPlayback()
            playbackAllowed = allowed
            wakePlaybackPermit = wakePermit
            wakePlaybackStopped = wakeStopped
            val generation = playbackGeneration
            val manager = context.getSystemService(AudioManager::class.java)
            val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(audioAttributes).setWillPauseWhenDucked(true).setOnAudioFocusChangeListener({ change ->
                    if (generation == playbackGeneration && (change == AudioManager.AUDIOFOCUS_LOSS
                            || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT
                            || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK)) stopPlayback()
                }, main).build()
            check(manager.requestAudioFocus(request) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
                "mobile.speech.audio_focus_denied"
            }
            focus = request
            val next = MediaPlayer()
            player = next
            next.setAudioAttributes(audioAttributes)
            next.setDataSource(source.absolutePath)
            next.setOnPreparedListener {
                if (player !== it || generation != playbackGeneration) return@setOnPreparedListener
                if (!disposed && authenticated() && identitySession() == session && allowed()) it.start()
                else stopPlayback()
            }
            next.setOnCompletionListener { if (player === it) { finishPlayback(false); onDone() } }
            next.setOnErrorListener { current, _, _ ->
                if (player === current) { finishPlayback(false); onError("mobile.speech.playback_failed") }; true
            }
            next.prepareAsync()
            }
        } catch (error: Throwable) { stopPlayback(); onError(errorCode(error, "mobile.speech.playback_failed")) }
    }

    internal fun stopPlayback() {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            val generation = playbackGeneration
            main.post { if (generation == playbackGeneration) stopPlayback() }
            return
        }
        finishPlayback(true)
    }

    private fun finishPlayback(notifyWakeStop: Boolean) {
        val stopped = wakePlaybackStopped
        wakePlaybackStopped = null
        playbackGeneration++
        playbackAllowed = null
        wakePlaybackPermit = null
        player?.release(); player = null
        focus?.let { context.getSystemService(AudioManager::class.java).abandonAudioFocusRequest(it) }; focus = null
        if (notifyWakeStop) stopped?.invoke()
        main.post { onNativeResourcesReleased() }
    }

    internal fun onBackground() {
        val ownedWakeInput = synchronized(captureLock) {
            capture?.wakePermit?.current(this) == true || tickets.values.any { it.wakePermit?.current(this) == true }
                || microphoneInputs.values.any { it.wakePermit?.current(this) == true }
        }
        if (!ownedWakeInput) cancelMicrophoneCapture()
        if (wakePlaybackPermit?.current(this) != true || playbackAllowed?.invoke() != true) stopPlayback()
    }

    internal fun invalidate() {
        MobileVoiceWakeService.stopForPort(this)
        activeCalls.values.forEach { it.set(true) }
        cancelMicrophoneCapture(); stopPlayback()
    }

    internal fun close() { disposed = true; invalidate(); speechRoot = null }

    private fun waveHeader(bytes: Int): ByteArray = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
        .put("RIFF".toByteArray(Charsets.US_ASCII)).putInt(bytes + 36)
        .put("WAVEfmt ".toByteArray(Charsets.US_ASCII)).putInt(16).putShort(1).putShort(1)
        .putInt(SAMPLE_RATE).putInt(SAMPLE_RATE * 2).putShort(2).putShort(16)
        .put("data".toByteArray(Charsets.US_ASCII)).putInt(bytes).array()

    companion object {
        private const val SAMPLE_RATE = 16000
        private const val MAX_INPUT_SECONDS = 180
        internal const val WAKE_RESOURCE_SECONDS = MAX_INPUT_SECONDS
        private const val MAX_MICROPHONE_SECONDS = 60
        private const val MAX_INPUT_BYTES = 8L * 1024 * 1024
        private val MODEL_DIRECTORIES = mapOf("sensevoice_zh_int8" to "sensevoice-zh-int8",
            "vits_aishell3_zh_int8" to "vits-aishell3-zh-int8")
        private val REQUIRED_FILES = mapOf("sensevoice-zh-int8" to listOf("model.int8.onnx", "tokens.txt"),
            "vits-aishell3-zh-int8" to listOf("model.int8.onnx", "tokens.txt", "lexicon.txt", "phone.fst", "date.fst", "number.fst"))
    }
}
