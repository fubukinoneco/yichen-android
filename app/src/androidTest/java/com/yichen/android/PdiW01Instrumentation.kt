package com.yichen.android

import android.app.Instrumentation
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.Process
import android.os.SystemClock
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean

/** Separate test APK: only model HTTP is simulated; the installed application is unchanged. */
class PdiW01Instrumentation : Instrumentation() {
    private val completed = AtomicBoolean(false)
    private var fixture: Fixture? = null
    private var guard: PyObject? = null
    private var installation = JSONObject()
    @Volatile private var phase = "not_started"

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        fixture = runCatching { Fixture.from(arguments) }.getOrNull()
        start()
    }

    private fun invoke(name: String, vararg args: Any): JSONObject {
        val function = guard?.callAttr("get", name) ?: error("test_guard_missing")
        return JSONObject(function.callAttr("__call__", *args).toString())
    }

    private fun emit(stage: String, observation: JSONObject) {
        phase = stage
        sendStatus(1, Bundle().apply {
            putString("stream", JSONObject().put("stage", stage).put("evidence_class", EVIDENCE)
                .put("round_id", fixture?.roundId ?: JSONObject.NULL)
                .put("intent_sha256", fixture?.intentSha ?: JSONObject.NULL)
                .put("installation", installation).put("process_id", Process.myPid())
                .put("observation", observation).toString() + "\n")
        })
    }

    private fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buffer = ByteArray(1024 * 1024)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) }
    }

    private fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { "%02x".format(it.toInt() and 255) }

    private fun asset(name: String, maximum: Int): ByteArray = context.assets.open(name).use { input ->
        val result = ByteArrayOutputStream()
        val buffer = ByteArray(4096)
        while (true) {
            val count = input.read(buffer)
            if (count < 0) break
            check(result.size() <= maximum - count) { "test_fixture_asset_limit" }
            result.write(buffer, 0, count)
        }
        result.toByteArray()
    }

    private fun utf8(bytes: ByteArray): String = Charsets.UTF_8.newDecoder()
        .onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT)
        .decode(ByteBuffer.wrap(bytes)).toString()

    private fun nativeIdentity(expected: JSONObject): JSONObject {
        val python = Python.getInstance()
        val identity = python.getModule("builtins").callAttr("getattr", python.getModule("android_bridge"), "_identity")
        val state = identity.callAttr("status")
        val credential = identity.callAttr("workspace_public_credential")
        val generation = state.callAttr("get", "generation").toLong()
        val authenticated = state.callAttr("get", "authenticated").toBoolean()
        check(authenticated &&
            generation == credential.callAttr("get", "native_generation").toLong())
        check(state.callAttr("get", "formal_person_id").toString() == credential.callAttr("get", "person_id").toString() &&
            state.callAttr("get", "device_id").toString() == credential.callAttr("get", "device_id").toString())
        check(credential.callAttr("get", "person_id").toString() == expected.getString("person_id") &&
            credential.callAttr("get", "device_id").toString() == expected.getString("device_id") &&
            credential.callAttr("get", "source_workspace_id").toString() == expected.getString("workspace_id"))
        return JSONObject().put("authenticated", authenticated).put("native_generation", generation)
            .put("person_id", credential.callAttr("get", "person_id").toString())
            .put("device_id", credential.callAttr("get", "device_id").toString())
            .put("workspace_id", credential.callAttr("get", "source_workspace_id").toString())
    }

    override fun onStart() {
        try {
            val selected = fixture ?: error("explicit_r16_simulated_fixture_required")
            check(Build.VERSION.SDK_INT == 34) { "unexpected_android_sdk" }
            val target = targetContext.applicationContext
            check(target.packageName == "com.yichen.android")
            check(!Python.isStarted()) { "test_guard_must_precede_python_initialization" }
            val installedSha = sha256(File(target.applicationInfo.sourceDir))
            check(installedSha == selected.releaseSha) { "unexpected_installed_release" }
            val scriptBytes = asset("pdi_w01_model_guard.py", 128 * 1024)
            val intentBytes = asset(selected.roundId + "-intent.json", 32768)
            val routeBytes = asset(selected.roundId + "-routes.json", 16384)
            check(sha256(scriptBytes) == selected.guardSha && sha256(intentBytes) == selected.intentSha &&
                sha256(routeBytes) == selected.routesSha) { "test_fixture_asset_hash_mismatch" }
            val intent = utf8(intentBytes)
            val routes = utf8(routeBytes)
            val root = File(target.cacheDir, "pdi-w01-${UUID.randomUUID()}")
            check(!root.exists() && root.mkdir())
            val script = File(root, "pdi_w01_model_guard.py")
            script.writeBytes(scriptBytes)
            installation = JSONObject().put("target_package", target.packageName)
                .put("instrumentation_package", context.packageName).put("release_apk_sha256", installedSha)
                .put("test_apk_sha256", sha256(File(context.applicationInfo.sourceDir)))
                .put("round_id", selected.roundId).put("windows_build_id", selected.windowsBuild)
                .put("intent_sha256", selected.intentSha).put("routes_asset_sha256", selected.routesSha)
                .put("guard_asset_sha256", selected.guardSha)
                .put("routes", JSONObject(routes))
            Python.start(AndroidPlatform(target))
            guard = Python.getInstance().getModule("runpy").callAttr("run_path", script.absolutePath)
            val installed = invoke("install_json", intent, routes, installedSha, selected.intentSha, selected.binding().toString())
            check(installed.optString("stage") == "installed_disarmed" && !installed.optBoolean("frozen") &&
                installed.optString("round_id") == selected.roundId && installed.optString("intent_sha256") == selected.intentSha) {
                "test_guard_fixture_rejected"
            }
            emit("model_http_guard_installed_before_launcher", installed)
            check(Handler(Looper.getMainLooper()).post {
                target.startActivity(Intent(Intent.ACTION_MAIN).setClass(target, MainActivity::class.java)
                    .addCategory(Intent.CATEGORY_LAUNCHER)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
            })
            var latest = JSONObject()
            val unlockDeadline = SystemClock.elapsedRealtime() + 300_000L
            while (SystemClock.elapsedRealtime() < unlockDeadline && !completed.get()) {
                latest = invoke("snapshot_json")
                check(!latest.optBoolean("frozen")) { "w01_guard_frozen" }
                if (latest.optBoolean("ready_to_arm")) break
                SystemClock.sleep(2000)
            }
            if (!latest.optBoolean("ready_to_arm")) {
                complete(false, "HOLD_original_owner_preflight_not_ready", latest)
                return
            }
            emit("original_identity_and_owner_ready_no_model_input", latest)
            emit("original_native_identity", nativeIdentity(JSONObject(routes).getJSONObject("local")))
            val armed = invoke("arm_json", selected.roundId, selected.intentSha)
            check(armed.optBoolean("armed") && armed.optString("stage") == "armed" &&
                armed.optString("round_id") == selected.roundId && armed.optString("intent_sha256") == selected.intentSha) {
                "test_guard_not_armed"
            }
            emit("simulated_model_guard_armed", armed)
            val deadline = SystemClock.elapsedRealtime() + 900_000L
            var last = ""
            var lastEmittedAt = SystemClock.elapsedRealtime()
            while (SystemClock.elapsedRealtime() < deadline && !completed.get()) {
                latest = invoke("snapshot_json")
                check(!latest.optBoolean("frozen")) { "w01_guard_frozen" }
                val comparison = JSONObject(latest.toString())
                comparison.optJSONObject("owner_health")?.remove("observed_at_unix_ms")
                val encoded = comparison.toString()
                val now = SystemClock.elapsedRealtime()
                if (encoded != last || now - lastEmittedAt >= 60_000L) {
                    emit("simulated_transport_observation", latest)
                    last = encoded
                    lastEmittedAt = now
                }
                if (latest.optBoolean("complete")) {
                    check(latest.getLong("real_provider_http_requests") == 0L &&
                        latest.getLong("blocked_requests") == 0L)
                    check(latest.getBoolean("owner_quiet"))
                    complete(true, "parent_terminal_typed_callback_acknowledged_no_callback_outbound", latest)
                    return
                }
                SystemClock.sleep(2000)
            }
            complete(false, "HOLD_observation_ended_application_retained", latest)
        } catch (failure: Throwable) {
            val frozen = runCatching { invoke("freeze_json") }.getOrNull()
            complete(false, "test_only_instrumentation_failed", frozen, failure.javaClass.name)
        }
    }

    private fun complete(passed: Boolean, reason: String, observation: JSONObject?, errorType: String? = null) {
        if (!completed.compareAndSet(false, true)) return
        val retired = runCatching { invoke("freeze_json") }.getOrNull()
        val report = JSONObject().put("passed", passed).put("reason", reason).put("last_stage", phase)
            .put("evidence_class", EVIDENCE).put("round_id", fixture?.roundId ?: JSONObject.NULL)
            .put("intent_sha256", fixture?.intentSha ?: JSONObject.NULL)
            .put("installed_release_sha256", installation.opt("release_apk_sha256") ?: JSONObject.NULL)
            .put("expected_release_sha256", fixture?.releaseSha ?: JSONObject.NULL).put("process_id", Process.myPid())
            .put("installation", installation)
            .put("production_apk_changed", false).put("real_model_quality_validated", false)
            .put("receipt_or_authentication_replaced", false)
            .put("guard_retired_fail_closed", retired?.optBoolean("frozen") == true)
        observation?.let { report.put("guard", it) }
        errorType?.let { report.put("error_type", it) }
        // Instrumentation.finish kills the application; observation is not cancellation.
        sendStatus(2, Bundle().apply {
            putString("report_json", report.toString())
            putString("stream", report.toString() + "\n")
        })
    }

    private data class Fixture(val roundId: String, val intentSha: String, val routesSha: String,
        val guardSha: String, val releaseSha: String, val windowsBuild: String) {
        fun binding() = JSONObject().put("round_id", roundId).put("intent_sha256", intentSha)
            .put("routes_sha256", routesSha).put("model_guard_sha256", guardSha)
            .put("release_apk_sha256", releaseSha).put("windows_build_id", windowsBuild)

        companion object {
            fun from(arguments: Bundle?): Fixture {
                require(arguments != null && arguments.keySet() == setOf("allowSimulatedOnly", "acknowledgeProcessRestart",
                    "roundId", "intentSha256", "routesSha256", "modelGuardSha256", "releaseApkSha256", "windowsBuildId"))
                require(arguments.get("allowSimulatedOnly") == "true" && arguments.get("acknowledgeProcessRestart") == "true")
                fun text(name: String) = (arguments.get(name) as? String) ?: error("test_fixture_argument_invalid")
                val round = text("roundId").also { require(it.matches(Regex("r16-android-w01-[a-z0-9][a-z0-9-]{0,80}"))) }
                fun hash(name: String) = text(name).also { require(it.matches(Regex("[0-9a-f]{64}"))) }
                return Fixture(round, hash("intentSha256"), hash("routesSha256"), hash("modelGuardSha256"),
                    hash("releaseApkSha256"), hash("windowsBuildId"))
            }
        }
    }

    companion object {
        private const val EVIDENCE = "SIMULATED_MODEL_REAL_AUTHENTICATED_TRANSPORT"
    }
}

