package com.yichen.android

import android.app.Instrumentation
import android.app.KeyguardManager
import android.os.Process
import android.provider.Settings
import com.chaquo.python.Python
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.nio.ByteBuffer
import java.util.UUID

/** Test APK only: actual keyguard observations around original native calls, never UI auth evidence. */
internal object ComponentResumeDeviceProbe {
    class Failure(val code: String) : RuntimeException()
    val phases = setOf("resumesecure", "resumecoldlocked")

    fun run(phase: String, batchId: String, instrumentation: Instrumentation, output: File,
            status: (String) -> Unit, await: (Long, String, () -> Boolean) -> Unit,
            foregroundReady: () -> Boolean): JSONObject {
        fun require(value: Boolean, code: String) { if (!value) throw Failure(code) }
        require(phase in phases && runCatching { UUID.fromString(batchId).toString() == batchId }.getOrDefault(false),
            "resume.batch_id_required")
        val app = instrumentation.targetContext
        val keyguard = app.getSystemService(KeyguardManager::class.java) ?: throw Failure("resume.keyguard_unavailable")
        fun boot() = Settings.Global.getInt(app.contentResolver, Settings.Global.BOOT_COUNT)
        val checkpoint = File(app.filesDir, "component-validation/resume-$batchId.checkpoint.json")
        val asset = File(output, "component_resume_probe.py")
        var checkpointOwned = phase == "resumecoldlocked" && checkpoint.isFile
        var preserveForColdPhase = false
        try {
            require(keyguard.isDeviceSecure, "resume.secure_keyguard_required")
            require(keyguard.isDeviceLocked == (phase == "resumecoldlocked"), "resume.initial_lock_state_wrong")
            await(30, "resume.original_python_initialization_timeout") { Python.isStarted() }
            instrumentation.context.assets.open(asset.name).use { input -> asset.outputStream().use { input.copyTo(it) } }
            val namespace = Python.getInstance().getModule("runpy").callAttr("run_path", asset.absolutePath)
            fun probe(operation: String, baseline: String = "", sameSession: Boolean = true): JSONObject {
                val value = JSONObject(namespace.callAttr("get", "probe_json").callAttr("__call__",
                    operation, baseline, sameSession).toString())
                require(value.optBoolean("ok"), value.optString("error_code", "resume.native_probe_failed"))
                return value
            }
            await(30, "resume.original_identity_initialization_timeout") { probe("ready").optBoolean("initialized") }
            fun grantId(): String {
                val file = File(app.noBackupFilesDir, "identity-resume-v1/current.yresume")
                require(file.isFile && file.length() in 72L..8320L, "resume.grant_header_unavailable")
                val header = ByteArray(40)
                FileInputStream(file).use { input ->
                    var offset = 0
                    while (offset < header.size) {
                        val read = input.read(header, offset, header.size - offset)
                        require(read > 0, "resume.grant_header_invalid")
                        offset += read
                    }
                }
                val buffer = ByteBuffer.wrap(header)
                require(buffer.int == 1 && buffer.int == 32, "resume.grant_header_invalid")
                val bytes = ByteArray(32).also { buffer.get(it) }
                return String(bytes, Charsets.US_ASCII).also {
                    require(it.matches(Regex("[0-9a-f]{32}")), "resume.grant_header_invalid")
                }
            }
            val result: JSONObject
            if (phase == "resumesecure") {
                await(30, "resume.original_foreground_not_ready", foregroundReady)
                val baseline = probe("capture").getJSONObject("baseline")
                val before = JSONObject().put("batch_id", batchId).put("pid", Process.myPid())
                    .put("boot", boot()).put("grant_id", grantId()).put("baseline", baseline)
                    .put("secure_phase_passed", false)
                require(checkpoint.createNewFile(), "resume.checkpoint_already_exists")
                checkpointOwned = true
                checkpoint.writeText(before.toString(), Charsets.UTF_8)
                status("resume_waiting_for_secure_lock")
                await(120, "resume.actual_secure_lock_timeout") { keyguard.isDeviceLocked }
                require(keyguard.isDeviceSecure && keyguard.isDeviceLocked, "resume.actual_secure_lock_required")
                result = probe("verify", baseline.toString())
                require(keyguard.isDeviceLocked, "resume.device_unlocked_during_read")
                require(Process.myPid() == before.getInt("pid") && boot() == before.getInt("boot"), "resume.process_or_boot_changed")
                require(grantId() == before.getString("grant_id"), "resume.grant_changed")
                result.put("device_locked_before_read", true).put("device_locked_after_read", true)
                    .put("same_pid", true).put("same_boot", true).put("same_grant", true)
                before.put("secure_phase_passed", true)
                checkpoint.writeText(before.toString(), Charsets.UTF_8)
                preserveForColdPhase = true
            } else {
                require(checkpoint.isFile && checkpoint.length() in 1L..8192L, "resume.secure_checkpoint_missing")
                val before = JSONObject(checkpoint.readText(Charsets.UTF_8))
                require(before.optString("batch_id") == batchId, "resume.checkpoint_batch_mismatch")
                checkpointOwned = true
                require(before.optBoolean("secure_phase_passed"), "resume.secure_phase_not_passed")
                require(Process.myPid() != before.getInt("pid") && boot() == before.getInt("boot"), "resume.new_process_same_boot_required")
                require(grantId() == before.getString("grant_id"), "resume.grant_changed")
                require(keyguard.isDeviceLocked, "resume.actual_cold_lock_required")
                val refused = probe("cold_locked")
                require(keyguard.isDeviceLocked, "resume.device_unlocked_during_cold_restore")
                status("resume_waiting_for_secure_unlock")
                await(120, "resume.actual_unlock_timeout") { !keyguard.isDeviceLocked }
                status("resume_waiting_for_original_foreground_resume")
                await(30, "resume.original_foreground_resume_timeout", foregroundReady)
                result = probe("verify", before.getJSONObject("baseline").toString(), false)
                require(!keyguard.isDeviceLocked, "resume.device_relocked_before_restored_check")
                require(boot() == before.getInt("boot") && grantId() == before.getString("grant_id"), "resume.grant_or_boot_changed")
                result.put("cold_device_locked_before_restore", true).put("cold_device_locked_after_restore", true)
                    .put("locked_authentication_rejected", refused.getBoolean("locked_authentication_rejected"))
                    .put("cold_authenticated", refused.getBoolean("cold_authenticated"))
                    .put("cold_error_code", refused.getString("cold_error_code"))
                    .put("new_process", true).put("same_boot", true).put("same_grant", true)
                    .put("original_foreground_resume", true)
            }
            return result.put("passed", true).put("device_secure", true)
        } finally {
            if (checkpointOwned && !preserveForColdPhase) {
                if (checkpoint.exists() && !checkpoint.delete()) throw Failure("resume.checkpoint_cleanup_failed")
            }
        }
    }
}
