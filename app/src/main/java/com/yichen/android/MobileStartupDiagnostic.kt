package com.yichen.android

import android.content.ContentResolver
import android.content.Context
import android.net.Uri
import android.os.Build
import java.io.OutputStream
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import org.json.JSONArray
import org.json.JSONObject

/** The locked screen may export diagnostic state, never the identity payload or ordinary logs. */
internal class MobileStartupDiagnostic private constructor(private val state: JSONObject) {
    fun export(context: Context, uri: Uri) {
        require(uri.scheme == ContentResolver.SCHEME_CONTENT)
        val app = runCatching { context.packageManager.getPackageInfo(context.packageName, 0) }.getOrNull()
        val exits = runCatching { MobileExitReasons.read(context) }.getOrDefault(emptyList())
        writeArchive(requireNotNull(context.contentResolver.openOutputStream(uri, "wt")), app?.versionName,
            app?.longVersionCode, Build.VERSION.SDK_INT, context.packageName, exits, System.currentTimeMillis())
    }

    internal fun writeArchive(output: OutputStream, version: String?, versionCode: Long?, sdk: Int,
                              packageName: String, exits: List<MobileExitReasons.Record>, timestamp: Long) {
        ZipOutputStream(output).use { zip ->
            zip.putNextEntry(ZipEntry("startup-diagnostic.json"))
            zip.write(report(version, versionCode, sdk, packageName, exits, timestamp).toString().toByteArray(Charsets.UTF_8))
            zip.closeEntry()
        }
    }

    private fun report(version: String?, versionCode: Long?, sdk: Int, packageName: String,
                       exits: List<MobileExitReasons.Record>, timestamp: Long): JSONObject =
        JSONObject().put("schema_version", 1).put("kind", "startup_diagnostic")
            .put("exported_at_unix_ms", timestamp).put("android_sdk", sdk)
            .put("app_version", version?.takeIf(versionPattern::matches) ?: JSONObject.NULL)
            .put("app_version_code", versionCode ?: JSONObject.NULL)
            .put("identity_startup", JSONObject(state.toString()))
            .put("recent_process_exits", JSONArray().apply {
                exits.asSequence().filter { it.processName == packageName && it.timestamp > 0 &&
                    exitReasonPattern.matches(it.reason) }.take(5).forEach {
                    put(JSONObject().put("time_unix_ms", it.timestamp).put("reason", it.reason))
                }
            })

    companion object {
        private val states = setOf("initializing", "locked", "authenticated", "backup_confirmation_required")
        private val booleans = listOf("authenticated", "native_identity_unknown", "formal_ready",
            "formal_restart_required", "formal_restore_completed", "runtime_cleanup_warning")
        private val codePattern = Regex("(?:identity|mobile|xingshi|beichen|governance_credential)\\.[A-Za-z0-9_.-]{1,140}")
        private val versionPattern = Regex("[0-9]{1,6}(?:\\.[0-9]{1,6}){1,3}")
        private val exitReasonPattern = Regex("REASON_[A-Z_0-9-]{1,36}")

        fun capture(identity: JSONObject): MobileStartupDiagnostic {
            val state = JSONObject().put("state", (identity.opt("state") as? String)
                ?.takeIf { it in states } ?: "unknown")
            booleans.forEach { key -> (identity.opt(key) as? Boolean)?.let { state.put(key, it) } }
            (identity.opt("formal_error_code") as? String)?.takeIf(codePattern::matches)?.let {
                state.put("formal_error_code", it)
            }
            val resumeReason = identity.optJSONObject("remembered_login")?.opt("reason_code") as? String
            resumeReason?.takeIf { it.startsWith("identity.resume.") && codePattern.matches(it) }?.let {
                state.put("resume_reason_code", it)
            }
            return MobileStartupDiagnostic(state)
        }
    }
}
