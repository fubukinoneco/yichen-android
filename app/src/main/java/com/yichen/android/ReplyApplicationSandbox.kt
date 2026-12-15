package com.yichen.android

import android.annotation.SuppressLint
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.javascriptengine.IsolateStartupParameters
import androidx.javascriptengine.JavaScriptIsolate
import androidx.javascriptengine.JavaScriptSandbox
import org.json.JSONArray
import org.json.JSONObject
import java.util.ArrayDeque
import java.util.concurrent.ScheduledThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

internal class ReplyApplicationSandbox(
    context: Context,
    onFrame: (ReplyApplicationFrame) -> Unit,
    onError: (Failure) -> Unit,
) : AutoCloseable {
    enum class Failure { UNAVAILABLE, LIMIT, RUNTIME }

    private val application = context.applicationContext
    private val ui = Handler(Looper.getMainLooper())
    private val closed = AtomicBoolean()
    private val engine = AtomicReference<JavaScriptSandbox?>()
    private val input = ArrayDeque<ReplyApplicationEvent>()
    private val eventLock = Any()
    @Volatile private var frameCallback: ((ReplyApplicationFrame) -> Unit)? = onFrame
    private val errorCallback = AtomicReference<((Failure) -> Unit)?>(onError)
    @Volatile private var hasFrame = false
    private var readyBy = 0L
    private var isolate: JavaScriptIsolate? = null
    private val next = Runnable { step() }
    private val startDeadline = deadlines.schedule({ fail(Failure.UNAVAILABLE) }, START_LIMIT, TimeUnit.MILLISECONDS)

    @SuppressLint("RequiresFeature")
    fun start(html: String) {
        io.execute {
            if (closed.get()) return@execute
            try {
                if (!JavaScriptSandbox.isSupported()) return@execute fail(Failure.UNAVAILABLE)
                val asset = application.assets.open("reply_sandbox/worker.js").use { it.readNBytes(MAX_WORKER_BYTES + 1) }
                if (asset.isEmpty() || asset.size > MAX_WORKER_BYTES) return@execute fail(Failure.UNAVAILABLE)
                if (closed.get()) return@execute
                val connection = JavaScriptSandbox.createConnectedInstanceAsync(application)
                // Do not cancel this connect Future: the provider owns its process slot.
                // A delayed connection after close is collected before creating an isolate.
                connection.addListener({
                    val sandbox = try { connection.get() } catch (_: Exception) {
                        return@addListener fail(Failure.UNAVAILABLE)
                    }
                    engine.set(sandbox)
                    if (closed.get()) {
                        closeEngine()
                        return@addListener
                    }
                    try {
                        if (!requiredFeatures.all(sandbox::isFeatureSupported)) {
                            return@addListener fail(Failure.UNAVAILABLE)
                        }
                        val parameters = IsolateStartupParameters().apply {
                            setMaxHeapSizeBytes(48L * 1024 * 1024)
                            setMaxEvaluationReturnSizeBytes(ReplyApplicationFrame.MAX_BYTES + 1)
                        }
                        isolate = sandbox.createIsolate(parameters)
                        val bootstrap = String(asset, Charsets.UTF_8) +
                            "\n;typeof __ycReplyStart === 'function' && typeof __ycReplyStep === 'function' ? 'ready' : '';"
                        evaluate(bootstrap, START_LIMIT, Failure.UNAVAILABLE) { loaded ->
                            if (loaded != "ready") fail(Failure.UNAVAILABLE)
                            else {
                                // The fixed driver gets a string, not an outer-isolate program.
                                val argument = JSONObject.quote(html).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
                                // This evaluation also compiles the bundled VM. Its own guest limits
                                // apply inside the isolate before any message-supplied script runs.
                                evaluate("__ycReplyStart($argument)", FIRST_FRAME_LIMIT, Failure.UNAVAILABLE) { response ->
                                    if (response.isNotEmpty()) fail(Failure.RUNTIME)
                                    else {
                                        readyBy = SystemClock.elapsedRealtime() + FIRST_FRAME_LIMIT
                                        step()
                                    }
                                }
                            }
                        }
                    } catch (_: Exception) { fail(Failure.UNAVAILABLE) }
                }, io)
            } catch (_: Exception) { fail(Failure.UNAVAILABLE) }
        }
    }

    fun submit(event: ReplyApplicationEvent) {
        if (closed.get() || !hasFrame) return
        val accepted = synchronized(eventLock) {
            val last = input.peekLast()
            if (last != null && last.canReplaceWith(event)) input.removeLast()
            if (input.size >= MAX_EVENTS) false
            else { input.addLast(event); true }
        }
        if (!accepted) fail(Failure.LIMIT)
    }

    private fun step() {
        if (closed.get()) return
        if (!hasFrame && SystemClock.elapsedRealtime() > readyBy) return fail(Failure.UNAVAILABLE)
        val current = synchronized(eventLock) {
            JSONArray().also { values ->
                while (input.isNotEmpty()) values.put(input.removeFirst().toJson())
            }
        }
        val packet = current.toString().replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        evaluate("__ycReplyStep($packet)", TURN_LIMIT, Failure.LIMIT) { result ->
            when {
                result.isEmpty() -> scheduleNext()
                result.startsWith('F') -> {
                    val frame = ReplyApplicationFrame.read(result.substring(1)) ?: return@evaluate fail(Failure.RUNTIME)
                    if (!hasFrame) { hasFrame = true; startDeadline.cancel(false) }
                    // Never queue an unbounded number of frames behind a busy UI.
                    ui.post {
                        if (!closed.get()) {
                            frameCallback?.invoke(frame)
                            scheduleNext()
                        }
                    }
                }
                result == "Eengine-unavailable" -> fail(Failure.UNAVAILABLE)
                result == "Eexecution-limit" || result == "Eframe-limit" -> fail(Failure.LIMIT)
                else -> fail(Failure.RUNTIME)
            }
        }
    }

    private fun scheduleNext() {
        if (!closed.get()) io.schedule(next, FRAME_INTERVAL, TimeUnit.MILLISECONDS)
    }

    private fun evaluate(code: String, timeout: Long, problem: Failure, deliver: (String) -> Unit) {
        if (closed.get()) return
        val timer = deadlines.schedule({ fail(problem) }, timeout, TimeUnit.MILLISECONDS)
        try {
            val future = requireNotNull(isolate).evaluateJavaScriptAsync(code)
            future.addListener({
                timer.cancel(false)
                if (!closed.get()) {
                    val result = try { future.get() } catch (error: Exception) {
                        val engineStopped = error.cause is androidx.javascriptengine.SandboxDeadException
                        return@addListener fail(if (engineStopped) Failure.UNAVAILABLE else problem)
                    }
                    try { deliver(result) } catch (_: RuntimeException) { fail(Failure.RUNTIME) }
                }
            }, io)
        } catch (_: Exception) { timer.cancel(false); fail(problem) }
    }

    private fun closeEngine() {
        // Closing the process, not merely the Future, ends any running guest evaluation.
        try { engine.getAndSet(null)?.close() } catch (_: RuntimeException) {}
    }

    private fun fail(failure: Failure) {
        val callback = errorCallback.getAndSet(null)
        if (stop()) ui.post { callback?.invoke(failure) }
    }

    private fun stop(): Boolean {
        if (!closed.compareAndSet(false, true)) return false
        startDeadline.cancel(false)
        synchronized(eventLock) { input.clear() }
        frameCallback = null
        closeEngine()
        return true
    }

    override fun close() {
        errorCallback.set(null)
        stop()
    }

    companion object {
        private const val MAX_WORKER_BYTES = 1_400_000
        private const val MAX_EVENTS = 32
        private const val START_LIMIT = 9_000L
        private const val FIRST_FRAME_LIMIT = 5_000L
        private const val TURN_LIMIT = 450L
        private const val FRAME_INTERVAL = 85L
        private val requiredFeatures = listOf(
            JavaScriptSandbox.JS_FEATURE_ISOLATE_MAX_HEAP_SIZE,
            JavaScriptSandbox.JS_FEATURE_EVALUATE_WITHOUT_TRANSACTION_LIMIT,
            JavaScriptSandbox.JS_FEATURE_ISOLATE_TERMINATION,
            JavaScriptSandbox.JS_FEATURE_WASM_COMPILATION,
        )
        private val io = ScheduledThreadPoolExecutor(1) { task ->
            Thread(task, "Reply-sandbox-io").apply { isDaemon = true }
        }.apply { removeOnCancelPolicy = true }
        private val deadlines = ScheduledThreadPoolExecutor(1) { task ->
            Thread(task, "Reply-sandbox-deadline").apply { isDaemon = true }
        }.apply { removeOnCancelPolicy = true }
    }
}

internal data class ReplyApplicationEvent(
    val id: Long,
    val type: String,
    val value: String? = null,
    val checked: Boolean? = null,
    val key: String? = null,
    val x: Float? = null,
    val y: Float? = null,
    val buttons: Int? = null,
) {
    fun canReplaceWith(next: ReplyApplicationEvent) =
        id == next.id && type == next.type && buttons == next.buttons && type in COALESCED

    fun toJson() = JSONObject().apply {
        put("id", id)
        put("type", type)
        value?.let { put("value", it.take(4096)) }
        checked?.let { put("checked", it) }
        key?.let { put("key", it.take(64)) }
        x?.let { put("x", it.toDouble().coerceIn(-32768.0, 32768.0)) }
        y?.let { put("y", it.toDouble().coerceIn(-32768.0, 32768.0)) }
        buttons?.let { put("buttons", it) }
    }

    companion object {
        private val COALESCED = setOf("input", "pointermove", "mousemove")
    }
}
