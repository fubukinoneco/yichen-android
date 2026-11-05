package com.yichen.android

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import com.k2fsa.sherpa.onnx.KeywordSpotter
import com.k2fsa.sherpa.onnx.KeywordSpotterConfig
import com.k2fsa.sherpa.onnx.OnlineModelConfig
import com.k2fsa.sherpa.onnx.OnlineStream
import com.k2fsa.sherpa.onnx.OnlineTransducerModelConfig
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean

/** Conditional dedicated KWS. No full STT, Python callback or database per frame. */
internal class MobileVoiceWakePort(private val context: Context) {
    internal data class Configuration(val word: String, val tokens: List<String>)
    private val stopped = AtomicBoolean()
    @Volatile private var recorder: AudioRecord? = null

    fun stop() {
        stopped.set(true)
        // Interrupt a blocked read; the worker owns release and all JNI calls.
        try { recorder?.stop() } catch (_: IllegalStateException) { }
    }

    fun listen(configuration: Configuration, current: () -> Boolean): Boolean {
        check(current() && !stopped.get()) { "mobile.wake.revoked" }
        val directory = materialize(configuration, current)
        var spotter: KeywordSpotter? = null
        var stream: OnlineStream? = null
        var record: AudioRecord? = null
        try {
            spotter = KeywordSpotter(config = KeywordSpotterConfig(
                modelConfig = OnlineModelConfig(
                    transducer = OnlineTransducerModelConfig(
                        encoder = File(directory, FILES[0]).absolutePath,
                        decoder = File(directory, FILES[1]).absolutePath,
                        joiner = File(directory, FILES[2]).absolutePath),
                    tokens = File(directory, "tokens.txt").absolutePath,
                    modelType = "zipformer2", provider = "cpu", numThreads = 1, debug = false),
                keywordsFile = File(directory, "current-keyword.txt").absolutePath,
                maxActivePaths = 4, keywordsScore = 1.5f, keywordsThreshold = 0.25f, numTrailingBlanks = 2))
            // Per-stream custom keywords ADD to defaults in sherpa 1.13.4.
            // The sole constructor keyword is current; no historical names.
            var activeStream = spotter.createStream()
            stream = activeStream
            check(activeStream.ptr != 0L) { "mobile.wake.stream_unavailable" }
            val minimum = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            check(minimum > 0) { "mobile.wake.microphone_unavailable" }
            record = AudioRecord.Builder().setAudioSource(MediaRecorder.AudioSource.MIC)
                .setAudioFormat(AudioFormat.Builder().setSampleRate(RATE)
                    .setChannelMask(AudioFormat.CHANNEL_IN_MONO).setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                .setBufferSizeInBytes(maxOf(minimum, FRAME * 2)).build()
            check(record.state == AudioRecord.STATE_INITIALIZED) { "mobile.wake.microphone_unavailable" }
            recorder = record
            check(current() && !stopped.get()) { "mobile.wake.revoked" }
            record.startRecording()
            check(record.recordingState == AudioRecord.RECORDSTATE_RECORDING) { "mobile.wake.microphone_unavailable" }
            val pcm = ShortArray(FRAME)
            val samples = FloatArray(FRAME)
            var windowSamples = 0
            while (!stopped.get() && current()) {
                var count = 0
                while (count < FRAME && !stopped.get() && current()) {
                    check(permission(context)) { "mobile.wake.microphone_permission_required" }
                    val read = record.read(pcm, count, FRAME - count, AudioRecord.READ_BLOCKING)
                    if (stopped.get()) return false
                    check(read > 0) { "mobile.wake.microphone_read_failed" }
                    count += read
                }
                if (count != FRAME || !current()) return false
                for (index in pcm.indices) samples[index] = pcm[index] / 32768.0f
                activeStream.acceptWaveform(samples, RATE)
                while (!stopped.get() && current() && spotter.isReady(activeStream)) {
                    spotter.decode(activeStream)
                    if (spotter.getResult(activeStream).keyword == configuration.word) return true
                }
                windowSamples += FRAME
                if (windowSamples >= RATE * 60) {
                    // Bound feature history without reloading model weights.
                    activeStream.release()
                    stream = null
                    val replacement = spotter.createStream()
                    stream = replacement
                    check(replacement.ptr != 0L) { "mobile.wake.stream_unavailable" }
                    activeStream = replacement
                    windowSamples = 0
                }
            }
            return false
        } finally {
            recorder = null
            try { record?.stop() } catch (_: IllegalStateException) { }
            try { record?.release() } finally {
                try { stream?.release() } finally { spotter?.release() }
            }
            File(directory, "current-keyword.txt").delete()
        }
    }

    private fun materialize(configuration: Configuration, current: () -> Boolean): File {
        check(availability(context) == "ready") { "mobile.wake.assets_or_license_unavailable" }
        validateConfiguration(context, configuration)
        val manifest = manifest(context)
        val revision = manifest.getString("revision")
        check(revision.matches(Regex("[0-9a-f]{40}"))) { "mobile.wake.manifest_invalid" }
        val directory = File(context.noBackupFilesDir, "voice_wake/$revision")
        check(directory.isDirectory || directory.mkdirs()) { "mobile.wake.storage_unavailable" }
        val definitions = manifest.getJSONArray("files")
        for (filename in FILES) {
            check(current() && !stopped.get()) { "mobile.wake.revoked" }
            val definition = (0 until definitions.length()).map { definitions.getJSONObject(it) }
                .single { it.getString("path") == filename }
            val size = definition.getLong("size")
            val expected = definition.getString("sha256")
            check(size in 1..(8L * 1024 * 1024) && expected.matches(Regex("[0-9a-f]{64}"))) { "mobile.wake.manifest_invalid" }
            val target = File(directory, filename)
            if (target.isFile && target.length() == size) continue
            check(!target.exists()) { "mobile.wake.cache_invalid" }
            val partial = File(directory, "$filename.${UUID.randomUUID()}.part")
            try {
                val hash = MessageDigest.getInstance("SHA-256")
                context.assets.open("$ASSETS/$filename").use { source ->
                    FileOutputStream(partial).use { sink ->
                        val bytes = ByteArray(64 * 1024)
                        var total = 0L
                        while (true) {
                            check(current() && !stopped.get()) { "mobile.wake.revoked" }
                            val count = source.read(bytes)
                            if (count < 0) break
                            total += count
                            check(total <= size) { "mobile.wake.model_size_invalid" }
                            hash.update(bytes, 0, count); sink.write(bytes, 0, count)
                        }
                        check(total == size && hash.digest().joinToString("") { "%02x".format(it) } == expected) {
                            "mobile.wake.model_digest_invalid"
                        }
                        sink.fd.sync()
                    }
                }
                check(!target.exists() && partial.renameTo(target)) { "mobile.wake.storage_unavailable" }
            } finally { partial.delete() }
        }
        FileOutputStream(File(directory, "current-keyword.txt")).use { sink ->
            sink.write((configuration.tokens.joinToString(" ") + " @" + configuration.word + "\n").toByteArray(Charsets.UTF_8))
            sink.fd.sync()
        }
        return directory
    }

    companion object {
        const val MODEL_ID = "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01-mobile"
        private const val ASSETS = "voice_wake/kws-zh3m"
        private const val RATE = 16000
        private const val FRAME = 3200
        private val FILES = listOf("encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
            "decoder-epoch-12-avg-2-chunk-16-left-64.onnx", "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx", "tokens.txt")

        private fun manifest(context: Context): JSONObject = context.assets.open("$ASSETS/install.json")
            .bufferedReader().use { JSONObject(it.readText()) }

        fun availability(context: Context): String = try {
            val manifest = manifest(context)
            if (manifest.optString("model_id") != MODEL_ID || manifest.optString("license_review") != "approved"
                || manifest.optString("license_evidence").isBlank()) "blocked_license"
            else if (!FILES.all { it in context.assets.list(ASSETS).orEmpty() }) "blocked_assets"
            else { System.loadLibrary("sherpa-onnx-jni"); "ready" }
        } catch (_: Exception) { "blocked_assets" } catch (_: UnsatisfiedLinkError) { "blocked_runtime" }

        fun validateConfiguration(context: Context, configuration: Configuration) {
            require(configuration.word.matches(Regex("[\u4e00-\u9fff]{2,12}"))) { "mobile.wake.mandarin_word_required" }
            require(configuration.tokens.size in 2..24 && configuration.tokens.all {
                it.length <= 16 && it.matches(Regex("[\\p{IsLatin}]+")) }) { "mobile.wake.tokens_invalid" }
            val tokens = context.assets.open("$ASSETS/tokens.txt").bufferedReader().useLines { lines ->
                lines.map { it.trim().split(Regex("\\s+")) }.map {
                    require(it.size == 2 && it[1].toIntOrNull() != null) { "mobile.wake.tokens_invalid" }; it[0]
                }.toSet()
            }
            require(configuration.tokens.all { it in tokens }) { "mobile.wake.keyword_oov" }
        }

        fun permission(context: Context) = context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
    }
}
