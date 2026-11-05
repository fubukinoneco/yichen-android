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

/** Test APK only. Explicit live consent; private one-shot config, bounded transport. */
class BusinessChainsInstrumentation : Instrumentation() {
    private var inputName = ""
    private var enabled = false
    private var noLive = false
    private var readbackRoot = ""
    private var formalRoot = ""
    private val completed = AtomicBoolean(false)
    @Volatile private var directory: File? = null
    @Volatile private var phase = "runner_start"

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        inputName = arguments?.getString("configPath").orEmpty()
        enabled = arguments?.getString("allowLive") == "true"
        noLive = arguments?.getString("noLiveRequest") == "true"
        readbackRoot = arguments?.getString("readbackRoot").orEmpty()
        formalRoot = arguments?.getString("formalRoot").orEmpty()
        start()
    }

    override fun onStart() {
        val watchdog = Executors.newSingleThreadScheduledExecutor { task ->
            Thread(task, "yichen-business-watchdog").apply { isDaemon = true }
        }
        var input: File? = null
        watchdog.schedule({ complete(JSONObject().put("passed", false).put("stage", "runner_timeout")
            .put("runner_phase", phase).put("cleanup_confirmed", false)) }, 600, TimeUnit.SECONDS)
        try {
            if (readbackRoot.isNotEmpty()) {
                check(Build.VERSION.SDK_INT == 34 && !enabled && !noLive && inputName.isEmpty() && formalRoot.isEmpty())
                check(Regex("[a-f0-9-]{36}").matches(readbackRoot))
                val target = targetContext.applicationContext
                val sandbox = File(target.filesDir, "instrumentation-business").canonicalFile
                val root = File(sandbox, readbackRoot).canonicalFile
                check(root.parentFile == sandbox && root.isDirectory && File(root, "report.json").isFile)
                directory = root
                for (name in listOf("live_channel_smoke.py", "business_chains_probe.py")) {
                    context.assets.open(name).use { source -> File(root, name).outputStream().use { source.copyTo(it) } }
                }
                if (!Python.isStarted()) Python.start(AndroidPlatform(target))
                phase = "retained_zero_network_readback"
                val namespace = Python.getInstance().getModule("runpy").callAttr("run_path", File(root, "business_chains_probe.py").absolutePath)
                complete(JSONObject(namespace.callAttr("get", "run_retained_conversation_readback_json").callAttr("__call__",
                    root.absolutePath, MobileIdentitySecretStore(target)).toString()).put("android_api", Build.VERSION.SDK_INT))
                return
            }
            check(enabled != noLive && Build.VERSION.SDK_INT == 34)
            check(Regex("cache/live-channel-[a-f0-9-]{36}\\.json").matches(inputName))
            val target = targetContext.applicationContext
            phase = "private_input"
            val candidate = File(target.dataDir, inputName).canonicalFile
            check(candidate.parentFile == target.cacheDir.canonicalFile && candidate.isFile && candidate.length() in 1..16384)
            input = candidate
            val config = candidate.readText(Charsets.UTF_8)
            check(candidate.delete())
            val sandbox = File(target.filesDir, "instrumentation-business").canonicalFile
            if (formalRoot.isNotEmpty()) check(Regex("[a-f0-9-]{36}").matches(formalRoot))
            val root = File(sandbox, formalRoot.ifEmpty { UUID.randomUUID().toString() }).canonicalFile
            check(root.parentFile == sandbox)
            if (formalRoot.isEmpty()) check(root.mkdirs()) else check(root.isDirectory && File(root, "report.json").isFile)
            directory = root
            phase = "load_test_assets"
            for (name in listOf("live_channel_smoke.py", "business_chains_probe.py")) {
                context.assets.open(name).use { source -> File(root, name).outputStream().use { source.copyTo(it) } }
            }
            if (formalRoot.isNotEmpty()) {
                for (name in listOf("formal_live_probe.py", "component_live_probe.py")) {
                    context.assets.open(name).use { source -> File(root, name).outputStream().use { source.copyTo(it) } }
                }
            }
            if (!Python.isStarted()) Python.start(AndroidPlatform(target))
            phase = "python_business_chains"
            val asset = if (formalRoot.isEmpty()) "business_chains_probe.py" else "formal_live_probe.py"
            val function = if (formalRoot.isEmpty()) "run_business_json" else "run_formal_live_json"
            val namespace = Python.getInstance().getModule("runpy").callAttr("run_path", File(root, asset).absolutePath)
            val result = namespace.callAttr("get", function).callAttr("__call__",
                root.absolutePath, config, MobileIdentitySecretStore(target), noLive)
            complete(JSONObject(result.toString()).put("android_api", Build.VERSION.SDK_INT))
        } catch (error: Throwable) {
            complete(JSONObject().put("passed", false).put("stage", "runner_failure").put("runner_phase", phase)
                .put("error_type", error.javaClass.simpleName).put("cleanup_confirmed", false))
        } finally {
            input?.delete()
            watchdog.shutdownNow()
        }
    }

    private fun complete(report: JSONObject) {
        if (!completed.compareAndSet(false, true)) return
        try {
            directory?.let { root ->
                if (!report.has("request_count")) {
                    val marker = File(root, if (formalRoot.isEmpty()) "transport-state.json" else "formal-transport-state.json")
                    if (marker.isFile && marker.length() in 1..2048) {
                        val value = JSONObject(marker.readText(Charsets.UTF_8)).optInt("request_count", -1)
                        if (value in 0..16) report.put("request_count", value)
                    }
                }
                val filename = when {
                    formalRoot.isNotEmpty() -> "formal-live-report.json"
                    readbackRoot.isNotEmpty() -> "readback-report.json"
                    else -> "report.json"
                }
                File(root, filename).writeText(report.toString(), Charsets.UTF_8)
            }
        } catch (_: Exception) { report.put("passed", false).put("report_write_failed", true) }
        finish(if (report.optBoolean("passed")) Activity.RESULT_OK else Activity.RESULT_CANCELED,
            Bundle().apply { putString("report_json", report.toString()) })
    }
}
