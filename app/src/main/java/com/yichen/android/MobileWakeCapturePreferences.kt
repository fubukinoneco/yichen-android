package com.yichen.android

import android.content.Context
import org.json.JSONObject
import java.io.File

internal class WakeCapturePreferences(private val file: WakeAudioCatalogFile) {
    data class Snapshot(val revision: Long, val silenceSeconds: Double)

    fun snapshot(): Snapshot = synchronized(lock) { read() }

    private fun read(): Snapshot {
        val bytes = file.read() ?: return Snapshot(0L, WakeSilenceMonitor.DEFAULT_SECONDS)
        try {
            require(bytes.isNotEmpty() && bytes.size <= 4096)
            val value = TtsVoicePackage.strictJson(bytes)
            require(value.keys().asSequence().toSet() == setOf("schema_version", "revision", "silence_seconds") &&
                value.opt("schema_version") == 1 && value.opt("revision") is Number && value.opt("silence_seconds") is Number)
            val revision = value.getLong("revision")
            val seconds = value.getDouble("silence_seconds")
            require(revision >= 1 && revision < Long.MAX_VALUE && value.getDouble("revision") == revision.toDouble())
            require(seconds.isFinite() && seconds in WakeSilenceMonitor.MIN_SECONDS..WakeSilenceMonitor.MAX_SECONDS)
            return Snapshot(revision, seconds)
        } catch (_: Exception) { error("mobile.speech.wake_preferences_invalid") }
    }

    fun save(seconds: Double, expectedRevision: Long, current: () -> Boolean): Snapshot = synchronized(lock) {
        require(seconds.isFinite() && seconds in WakeSilenceMonitor.MIN_SECONDS..WakeSilenceMonitor.MAX_SECONDS) {
            "mobile.speech.wake_silence_invalid"
        }
        val before = read()
        check(before.revision == expectedRevision) { "mobile.speech.wake_preferences_conflict" }
        check(before.revision < Long.MAX_VALUE - 1) { "mobile.speech.wake_preferences_limit" }
        check(current()) { "mobile.speech.wake_scope_changed" }
        val next = Snapshot(before.revision + 1, seconds)
        file.write(JSONObject().put("schema_version", 1).put("revision", next.revision)
            .put("silence_seconds", next.silenceSeconds).toString().toByteArray(Charsets.UTF_8))
        check(current()) { "mobile.speech.wake_scope_changed" }
        check(read() == next) { "mobile.speech.wake_preferences_unknown" }
        next
    }

    companion object { private val lock = Any() }
}

internal class MobileWakeCapturePreferences(context: Context, binding: MobileWakeAudioBinding) {
    private val root = binding.root.canonicalFile.also {
        val privateRoot = context.filesDir.canonicalFile
        require(it.isDirectory && it != privateRoot && it.toPath().startsWith(privateRoot.toPath())) {
            "mobile.speech.wake_root_invalid"
        }
    }
    private val target = File(root, "native_preferences/wake_capture.json").also {
        require(it.canonicalFile == it.absoluteFile && it.toPath().startsWith(root.toPath())) {
            "mobile.speech.wake_root_invalid"
        }
    }
    private val preferences = WakeCapturePreferences(AtomicWakePreferencesFile(target))
    fun snapshot() = preferences.snapshot()
    fun save(seconds: Double, expectedRevision: Long, current: () -> Boolean) = preferences.save(seconds, expectedRevision, current)
}
