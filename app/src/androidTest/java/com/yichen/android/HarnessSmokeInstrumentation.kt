package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.os.Build
import android.os.Bundle
import android.os.Process
import android.util.Log
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/** This runner and its simulated model exist only in the instrumentation APK. */
class HarnessSmokeInstrumentation : Instrumentation() {
    private val completed = AtomicBoolean(false)
    @Volatile private var runDirectory: File? = null

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        start()
    }

    override fun onStart() {
        val watchdog = Executors.newSingleThreadScheduledExecutor { task ->
            Thread(task, "yichen-smoke-watchdog").apply { isDaemon = true }
        }
        watchdog.schedule({
            complete(false, JSONObject()
                .put("stage", "runner_timeout")
                .put("error", "Instrumentation exceeded $TOTAL_TIMEOUT_SECONDS seconds")
                .put("cleanup", "Unconfirmed: a blocked native/Python call may not reach finally"))
        }, TOTAL_TIMEOUT_SECONDS, TimeUnit.SECONDS)
        try {
            val target = targetContext.applicationContext
            val sandbox = File(target.filesDir, "instrumentation-smoke").canonicalFile
            val directory = File(sandbox, UUID.randomUUID().toString()).canonicalFile
            check(directory.parentFile == sandbox) { "Test directory escaped its sandbox" }
            check(directory.mkdirs()) { "Could not create isolated test directory" }
            runDirectory = directory
            val script = File(directory, "harness_smoke.py")
            context.assets.open("harness_smoke.py").use { source ->
                script.outputStream().use { destination -> source.copyTo(destination) }
            }
            sendStatus(1, Bundle().apply {
                putString("stream", "Starting real Chaquopy/harness smoke test in ${directory.absolutePath}\n")
            })
            if (!Python.isStarted()) Python.start(AndroidPlatform(target))
            val namespace = Python.getInstance().getModule("runpy")
                .callAttr("run_path", script.absolutePath)
            val result = namespace.callAttr("get", "run_smoke_json")
                .callAttr("__call__", directory.absolutePath, PHASE_TIMEOUT_SECONDS, MobileIdentitySecretStore(targetContext))
            val report = JSONObject(result.toString())
                .put("android_api", Build.VERSION.SDK_INT)
                .put("android_abis", JSONArray(Build.SUPPORTED_ABIS.toList()))
                .put("process_id", Process.myPid())
                .put("target_package", target.packageName)
                .put("instrumentation_package", context.packageName)
            complete(report.optBoolean("passed", false), report)
        } catch (error: Throwable) {
            complete(false, JSONObject()
                .put("stage", "instrumentation_runner")
                .put("error_type", error.javaClass.name)
                .put("error", Log.getStackTraceString(error))
                .put("cleanup", "Python test did not return a cleanup report"))
        } finally {
            watchdog.shutdownNow()
        }
    }

    private fun complete(passed: Boolean, report: JSONObject) {
        if (!completed.compareAndSet(false, true)) return
        var success = passed
        report.put("passed", success)
        val reportFile = runDirectory?.let { File(it, "report.json") }
        if (reportFile != null) {
            report.put("report_path", reportFile.absolutePath)
            try {
                reportFile.writeText(report.toString(), Charsets.UTF_8)
            } catch (error: Exception) {
                success = false
                report.put("passed", false)
                    .put("report_write_error", Log.getStackTraceString(error))
            }
        }
        val json = report.toString()
        val results = Bundle().apply {
            putBoolean("passed", success)
            putString("report_json", json)
            putString("report_path", reportFile?.absolutePath.orEmpty())
            putString("stream", "Harness smoke ${if (success) "PASSED" else "FAILED"}\n$json\n")
        }
        finish(if (success) Activity.RESULT_OK else Activity.RESULT_CANCELED, results)
    }

    companion object {
        private const val PHASE_TIMEOUT_SECONDS = 120
        private const val TOTAL_TIMEOUT_SECONDS = 300L
    }
}
