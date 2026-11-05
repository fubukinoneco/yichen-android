package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.os.Build
import android.os.Bundle
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/** Explicit opt-in only; secrets never enter arguments, assets, or result bundles. */
class LiveChannelInstrumentation : Instrumentation() {
    private val completed = AtomicBoolean(false)
    private var inputName = ""
    private var enabled = false
    private var noLive = false
    @Volatile private var directory: File? = null
    @Volatile private var phase = "runner_start"
    @Volatile private var pythonInvocationStarted = false

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        inputName = arguments?.getString("configPath").orEmpty()
        enabled = arguments?.getString("allowLive") == "true"
        noLive = arguments?.getString("noLiveRequest") == "true"
        start()
    }

    override fun onStart() {
        val watchdog = Executors.newSingleThreadScheduledExecutor { task ->
            Thread(task, "yichen-live-watchdog").apply { isDaemon = true }
        }
        var input: File? = null
        watchdog.schedule({ complete(failureReport("runner_timeout")) }, 150, TimeUnit.SECONDS)
        try {
            phase = "runner_arguments"
            check(enabled != noLive && Build.VERSION.SDK_INT == 34)
            check(Regex("cache/live-channel-[a-f0-9-]{36}\\.json").matches(inputName))
            phase = "private_input_validation"
            val target = targetContext.applicationContext
            val cache = target.cacheDir.canonicalFile
            val candidate = File(target.dataDir, inputName).canonicalFile
            check(candidate.parentFile == cache && candidate.isFile && candidate.length() in 1..16384)
            input = candidate
            phase = "private_input_read"
            val config = candidate.readText(Charsets.UTF_8)
            phase = "private_input_delete"
            check(candidate.delete())
            phase = "test_directory_create"
            val sandbox = File(target.filesDir, "instrumentation-live").canonicalFile
            val root = File(sandbox, UUID.randomUUID().toString()).canonicalFile
            check(root.parentFile == sandbox && root.mkdirs())
            directory = root
            phase = "asset_copy"
            val script = File(root, "live_channel_smoke.py")
            context.assets.open("live_channel_smoke.py").use { source ->
                script.outputStream().use { destination -> source.copyTo(destination) }
            }
            phase = "python_start"
            if (!Python.isStarted()) Python.start(AndroidPlatform(target))
            phase = "python_script_load"
            val namespace = Python.getInstance().getModule("runpy").callAttr("run_path", script.absolutePath)
            phase = "python_invoke"
            pythonInvocationStarted = true
            val result = namespace.callAttr("get", "run_live_json")
                .callAttr("__call__", root.absolutePath, config, 110, noLive, MobileIdentitySecretStore(target))
            phase = "report_parse"
            complete(JSONObject(result.toString()).put("android_api", Build.VERSION.SDK_INT))
        } catch (error: Throwable) {
            // Do not expose Python exception strings or native stacks containing remote data.
            val kind = when (error) {
                is com.chaquo.python.PyException -> "python_exception"
                is java.io.IOException -> "io_exception"
                is SecurityException -> "security_exception"
                is IllegalStateException -> "state_check_failed"
                is IllegalArgumentException -> "argument_check_failed"
                is org.json.JSONException -> "json_exception"
                else -> "other_exception"
            }
            complete(failureReport("runner_failure").put("error_type", kind))
        } finally {
            input?.delete()
            watchdog.shutdownNow()
        }
    }

    private fun failureReport(stage: String): JSONObject {
        val report = JSONObject().put("passed", false).put("stage", stage)
            .put("runner_phase", phase).put("mode", if (noLive) "no_live_preflight" else "live")
            .put("cleanup_confirmed", false)
            .put("request_count", if (pythonInvocationStarted) JSONObject.NULL else 0)
            .put("request_count_evidence", if (pythonInvocationStarted) "unknown" else "python_not_invoked")
        try {
            directory?.let { root ->
                val marker = File(root, "transport-state.json")
                if (marker.isFile && marker.length() in 1..2048) {
                    val state = JSONObject(marker.readText(Charsets.UTF_8))
                    val count = state.getInt("request_count")
                    if (count in 0..1) report.put("request_count", count)
                        .put("request_count_evidence", "transport_budget_checkpoint")
                    val status = state.optInt("http_status", -1)
                    if (status in 100..599) report.put("http_status", status)
                }
            }
        } catch (_: Exception) {
            // Missing evidence stays unknown; never infer zero from elapsed time.
        }
        return report
    }

    private fun complete(report: JSONObject) {
        if (!completed.compareAndSet(false, true)) return
        try {
            directory?.let { File(it, "report.json").writeText(report.toString(), Charsets.UTF_8) }
        } catch (_: Exception) {
            report.put("passed", false).put("report_write_failed", true)
        }
        finish(if (report.optBoolean("passed")) Activity.RESULT_OK else Activity.RESULT_CANCELED,
            Bundle().apply { putString("report_json", report.toString()) })
    }
}
