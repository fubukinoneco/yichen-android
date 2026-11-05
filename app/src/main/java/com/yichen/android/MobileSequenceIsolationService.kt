package com.yichen.android

import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Message
import android.os.Messenger
import android.os.Process
import android.os.ParcelFileDescriptor
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import java.io.ByteArrayOutputStream
import java.util.concurrent.Executors
import org.json.JSONArray
import org.json.JSONObject

/** One isolated operation per process; authority and publication remain in the owner. */
class MobileSequenceIsolationService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private var admitted = false
    private val endpoint = Messenger(object : Handler(Looper.getMainLooper()) {
        override fun handleMessage(message: Message) {
            if (message.sendingUid != applicationInfo.uid) return
            if (!Process.isIsolated()) return
            if (message.what == STOP) {
                Process.killProcess(Process.myPid())
                return
            }
            if (message.what == EXECUTE && !admitted) {
                admitted = true
                executeCandidate(message.data)
                return
            }
            if (message.what != PROBE || admitted || message.replyTo == null) return
            admitted = true
            val reply = message.replyTo
            val bootstrap = message.data
            val deadline = Runnable { if (Process.isIsolated()) Process.killProcess(Process.myPid()) }
            main.postDelayed(deadline, 15_000)
            worker.execute {
                val result = Bundle().apply {
                    putInt("uid", Process.myUid())
                    putInt("pid", Process.myPid())
                    putBoolean("isolated", Process.isIsolated())
                    putBoolean("internet_permission", checkSelfPermission(android.Manifest.permission.INTERNET) == PackageManager.PERMISSION_GRANTED)
                    putBoolean("microphone_permission", checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
                    putBoolean("private_probe_readable", runCatching {
                        File(filesDir, PRIVATE_MARKER).inputStream().use { it.read() >= 0 }
                    }.getOrDefault(false))
                    putBoolean("python_started", false)
                    putBoolean("candidate_executed", false)
                    putBoolean("publication_test_passed", false)
                }
                try {
                    check(Process.isIsolated())
                    result.putString("bootstrap_mode", bootstrap.getString("bootstrap_mode", "stock_android_platform"))
                    if (!Python.isStarted()) {
                        if (bootstrap.getString("bootstrap_mode") == MobileSequenceReadonlyBootstrap.PROFILE) {
                            check(bootstrap.keySet() == setOf("bootstrap_mode"))
                            val platform = MobileSequenceReadonlyBootstrap.Platform(this@MobileSequenceIsolationService)
                            Python.start(platform)
                            result.putBoolean("signed_apk_bootstrap", true)
                        } else {
                            check(bootstrap.isEmpty)
                            Python.start(AndroidPlatform(this@MobileSequenceIsolationService))
                        }
                    }
                    result.putBoolean("python_started", Python.isStarted())
                    val squareRoot = Python.getInstance().getModule("math").callAttr("sqrt", 81).toDouble()
                    check(squareRoot == 9.0)
                    result.putBoolean("python_math_verified", true)
                } catch (error: Throwable) {
                    result.putString("python_error_type", error.javaClass.simpleName)
                    result.putString("python_error_stack_json", safeStack(error).toString())
                }
                main.post {
                    main.removeCallbacks(deadline)
                    runCatching { reply.send(Message.obtain(null, PROBE).apply { data = result }) }
                    main.postDelayed({ Process.killProcess(Process.myPid()) }, 2_000)
                }
            }
        }
    })

    private fun executeCandidate(request: Bundle) {
        val source = request.getParcelable("input", ParcelFileDescriptor::class.java)
        val sink = request.getParcelable("output", ParcelFileDescriptor::class.java)
        val timeout = request.getLong("timeout_ms", 0)
        if (source == null || sink == null || timeout !in 1_000L..180_000L ||
            request.keySet() != setOf("input", "output", "timeout_ms")) {
            source?.close()
            sink?.close()
            Process.killProcess(Process.myPid())
            return
        }
        val deadline = Runnable { Process.killProcess(Process.myPid()) }
        main.postDelayed(deadline, timeout + 1_000L)
        worker.execute {
            val envelope = JSONObject().put("isolated", Process.isIsolated())
                .put("uid", Process.myUid()).put("pid", Process.myPid())
                .put("internet_permission", checkSelfPermission(android.Manifest.permission.INTERNET) == PackageManager.PERMISSION_GRANTED)
                .put("microphone_permission", checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
                .put("runner_profile", MobileSequenceReadonlyBootstrap.PROFILE)
            try {
                check(Process.isIsolated())
                check(!envelope.getBoolean("internet_permission") && !envelope.getBoolean("microphone_permission"))
                val payload = ParcelFileDescriptor.AutoCloseInputStream(source).use { input ->
                    val bytes = ByteArrayOutputStream()
                    val chunk = ByteArray(32 * 1024)
                    while (true) {
                        val size = input.read(chunk)
                        if (size < 0) break
                        check(bytes.size() + size <= MAX_REQUEST_BYTES)
                        bytes.write(chunk, 0, size)
                    }
                    bytes.toString(Charsets.UTF_8.name())
                }
                check(!Python.isStarted())
                Python.start(MobileSequenceReadonlyBootstrap.Platform(this@MobileSequenceIsolationService))
                val value = Python.getInstance().getModule("sequence_executor").callAttr("execute_json", payload).toString()
                check(value.toByteArray(Charsets.UTF_8).size <= MAX_RESULT_BYTES)
                envelope.put("result", JSONObject(value))
            } catch (error: Throwable) {
                envelope.put("error_type", error.javaClass.simpleName)
            } finally {
                runCatching { source.close() }
            }
            try {
                val encoded = envelope.toString().toByteArray(Charsets.UTF_8)
                check(encoded.size <= MAX_ENVELOPE_BYTES)
                ParcelFileDescriptor.AutoCloseOutputStream(sink).use { it.write(encoded) }
            } finally {
                runCatching { sink.close() }
                main.post {
                    main.removeCallbacks(deadline)
                    Process.killProcess(Process.myPid())
                }
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder = endpoint.binder

    override fun onDestroy() {
        worker.shutdownNow()
        super.onDestroy()
    }

    companion object {
        internal const val PROBE = 1
        internal const val STOP = 2
        internal const val EXECUTE = 3
        internal const val MAX_REQUEST_BYTES = 4 * 1024 * 1024
        internal const val MAX_RESULT_BYTES = 512 * 1024
        internal const val MAX_ENVELOPE_BYTES = MAX_RESULT_BYTES + 4 * 1024
        internal const val PRIVATE_MARKER = "sequence-isolation-probe.txt"

        internal fun safeStack(error: Throwable): JSONArray {
            val causes = JSONArray()
            val seen = mutableSetOf<Throwable>()
            var current: Throwable? = error
            while (current != null && causes.length() < 4 && seen.add(current)) {
                val cause = current
                val frames = JSONArray()
                cause.stackTrace.take(20).forEach { frame ->
                    val allowed = frame.className.startsWith("com.chaquo.python.") ||
                        frame.className.startsWith("com.yichen.android.MobileSequence") ||
                        frame.className.startsWith("android.") || frame.className.startsWith("java.") ||
                        frame.className.startsWith("kotlin.")
                    if (allowed) frames.put(JSONObject().put("class", frame.className.take(192))
                        .put("method", frame.methodName.take(128)).put("line", frame.lineNumber))
                }
                // Do not include message, fileName, toString or a native/Python traceback.
                causes.put(JSONObject().put("error_type", cause.javaClass.name.take(192)).put("frames", frames))
                current = cause.cause
            }
            return causes
        }
    }
}
