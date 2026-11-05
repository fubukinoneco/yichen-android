package com.yichen.android

import android.app.Activity
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID

/** Ambiguous legacy heads are literal private fixtures, never a registered workspace. */
internal object NativePreferencesPublicationProbe {
    fun verify(activity: Activity, report: JSONObject) {
        val root = File(activity.filesDir, "maintenance-validation/heads-${UUID.randomUUID()}")
            .canonicalFile.apply { check(mkdirs()) }
        val results = JSONArray()
        fun verifyHeads(name: String, base: File, read: () -> Any?, write: () -> Any?) {
            check(base.parentFile!!.mkdirs())
            val backup = File(base.path + ".bak")
            val future = "{\"schema_version\":42,\"fixture\":\"future-$name\"}".toByteArray()
            val old = "literal-legacy-$name".toByteArray()
            base.writeBytes(future); backup.writeBytes(old)
            for (mode in listOf("base_and_backup", "backup_only")) {
                if (mode == "backup_only") check(base.delete())
                check(runCatching(read).isFailure) { "fixture_heads_read_not_rejected:$name:$mode" }
                check(runCatching(write).isFailure) { "fixture_heads_write_not_rejected:$name:$mode" }
                check(backup.readBytes().contentEquals(old)) { "fixture_heads_backup_changed:$name:$mode" }
                if (mode == "base_and_backup") check(base.readBytes().contentEquals(future))
                else check(!base.exists()) { "fixture_heads_base_recreated:$name" }
                check(!File(base.path + ".new").exists())
                results.put(JSONObject().put("owner", name).put("mode", mode)
                    .put("read_and_write_rejected", true).put("original_bytes_preserved", true))
            }
        }
        val backgroundRoot = File(root, "background").apply { check(mkdirs()) }
        val background = ChatBackgroundStore(activity, backgroundRoot)
        val backgroundBefore = background.snapshot()
        verifyHeads("background", File(backgroundRoot, "native_preferences/chat_background/head.json"),
            { background.snapshot() }, { background.change(backgroundBefore, 25, false) { true } })
        val ttsRoot = File(root, "tts").apply { check(mkdirs()) }
        val tts = MobileTtsVoiceLibrary(activity, ttsRoot).library
        val ttsBefore = tts.snapshot()
        verifyHeads("tts", File(ttsRoot, "native_preferences/tts_voices/catalog.json"),
            { tts.snapshot() }, { tts.select(ttsBefore.revision, TtsVoiceLibrary.BUILTIN, 67) { true } })
        val wakeFile = File(root, "wake/catalog.json")
        val wake = AtomicWakePreferencesFile(wakeFile)
        check(wake.read() == null)
        verifyHeads("wake", wakeFile, { wake.read() }, { wake.write("own-write-attempt".toByteArray()) })
        report.put("native_preferences_legacy_heads", JSONObject().put("passed", true).put("cases", results)
            .put("registered_identity", false).put("models_or_audio", false).put("user_files", false))
    }
}
