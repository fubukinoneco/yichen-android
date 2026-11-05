package com.yichen.android

import android.os.Debug
import android.os.SystemClock
import com.k2fsa.sherpa.onnx.WaveReader
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

/** Actual bundled JNI models on the registered install, not gateway/PTT/wake evidence. */
internal object SpeechNativeProbe {
    fun verify(activity: MainActivity, report: JSONObject) {
        val owner = activity.javaClass.getDeclaredField("owner").apply { isAccessible = true }.get(activity)
        val port = owner.javaClass.getDeclaredField("speechPort").apply { isAccessible = true }.get(owner) as MobileSpeechPort
        val root = port.javaClass.getDeclaredField("speechRoot").apply { isAccessible = true }.get(port) as File
        val session = port.sessionToken()
        val health = JSONObject(port.healthJson())
        check(health.getBoolean("ok") && health.getJSONObject("data").getString("status") == "ready")
        val id = UUID.randomUUID().toString().replace("-", "")
        val output = File(root, "artifacts/speech-$id.wav")
        val input = File(root, "uploads/speech/engine-probe-$id.wav")
        val journal = File(report.getString("evidence_directory"), "speech-engine-files.json")
        fun journal(stage: String) {
            journal.writeText(JSONObject().put("stage", stage).put("test_only", true)
                .put("output", output.absolutePath).put("input", input.absolutePath).toString())
            File(report.getString("evidence_directory"), "report.json").writeText(report.toString(2))
        }
        var outputOwned = false
        var inputOwned = false
        fun pss() = Debug.MemoryInfo().also { Debug.getMemoryInfo(it) }.totalPss
        val baseline = pss()
        val peak = AtomicInteger(baseline)
        val sampling = AtomicBoolean(true)
        val monitor = Thread {
            while (sampling.get()) {
                peak.accumulateAndGet(pss(), ::maxOf)
                SystemClock.sleep(250)
            }
        }.apply { isDaemon = true; start() }
        val started = SystemClock.elapsedRealtime()
        try {
            check(!output.exists() && !input.exists())
            journal("before_tts")
            outputOwned = true
            val ttsStart = SystemClock.elapsedRealtime()
            val tts = JSONObject(port.invokeJson(id, "text_to_speech", JSONObject()
                .put("identity_session", session).put("audio_path", output.absolutePath)
                .put("text", "你好，今天我们一起安排任务。").put("voice", "speaker-66").toString()))
            check(tts.getBoolean("ok")) { tts.optString("error_code") }
            check(output.isFile && output.length() > 44)
            val ttsMs = SystemClock.elapsedRealtime() - ttsStart
            journal("tts_completed")
            val wave = WaveReader.readWave(output.absolutePath)
            check(wave.samples.isNotEmpty())
            // Test-only resampling: this is generated TTS audio, not a real microphone capture.
            val count = (wave.samples.size.toLong() * 16000 / wave.sampleRate).toInt()
            val pcm = ByteBuffer.allocate(count * 2).order(ByteOrder.LITTLE_ENDIAN)
            for (index in 0 until count) {
                val position = index.toDouble() * wave.sampleRate / 16000
                val lower = position.toInt().coerceAtMost(wave.samples.lastIndex)
                val upper = (lower + 1).coerceAtMost(wave.samples.lastIndex)
                val value = wave.samples[lower] + (wave.samples[upper] - wave.samples[lower]) * (position - lower)
                pcm.putShort((value * 32767).toInt().coerceIn(-32768, 32767).toShort())
            }
            check(input.parentFile!!.isDirectory || input.parentFile!!.mkdirs())
            check(input.createNewFile()); inputOwned = true
            FileOutputStream(input).use {
                it.write(ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
                    .put("RIFF".toByteArray()).putInt(pcm.capacity() + 36).put("WAVEfmt ".toByteArray())
                    .putInt(16).putShort(1).putShort(1).putInt(16000).putInt(32000)
                    .putShort(2).putShort(16).put("data".toByteArray()).putInt(pcm.capacity()).array())
                it.write(pcm.array())
            }
            val sttStart = SystemClock.elapsedRealtime()
            journal("before_stt")
            val stt = JSONObject(port.invokeJson(UUID.randomUUID().toString().replace("-", ""), "speech_to_text",
                JSONObject().put("identity_session", session).put("audio_path", input.absolutePath).toString()))
            check(stt.getBoolean("ok")) { stt.optString("error_code") }
            val recognized = stt.getJSONObject("data").getString("text")
            check(recognized.isNotBlank())
            report.put("speech_native", JSONObject().put("scope", "bundled_jni_engine_roundtrip_only")
                .put("identity_fabricated", false).put("gateway_verified", false)
                .put("microphone_verified", false).put("wake_verified", false).put("network_calls", 0)
                .put("generated_test_transcript", recognized).put("tts_ms", ttsMs)
                .put("stt_ms", SystemClock.elapsedRealtime() - sttStart).put("baseline_pss_kib", baseline)
                .put("observed_peak_pss_kib", peak.get()).put("total_ms", SystemClock.elapsedRealtime() - started))
        } finally {
            sampling.set(false); monitor.join(1000)
            if (outputOwned) check(!output.exists() || output.delete())
            if (inputOwned) check(!input.exists() || input.delete())
            report.put("speech_native_test_files_removed", !output.exists() && !input.exists())
            report.put("speech_native_idle_pss_kib", pss())
            journal("test_files_removed")
        }
    }
}
