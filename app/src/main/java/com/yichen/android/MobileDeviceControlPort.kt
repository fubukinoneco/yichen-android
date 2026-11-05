package com.yichen.android

import android.os.Looper
import android.os.SystemClock
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import java.util.concurrent.atomic.AtomicBoolean
import org.json.JSONObject
import java.util.UUID
import kotlin.math.hypot

internal fun normalizedDefaultDisplayTap(x: Double, y: Double, width: Int, height: Int): Pair<Float, Float> {
    require(width > 0 && height > 0 && x.isFinite() && y.isFinite() && x in 0.0..1.0 && y in 0.0..1.0)
    return Pair((x * (width - 1)).toFloat(), (y * (height - 1)).toFloat())
}

internal fun validatedPhoneInputText(text: String): String {
    val points = text.codePoints().toArray()
    require(points.size in 1..512 && text.toByteArray(Charsets.UTF_8).size <= 2048)
    require(points.none { it < 32 || it in 127..159 || it in 0xd800..0xdfff ||
        it in 0x2028..0x202e || it in 0x2066..0x2069 })
    return text
}

internal fun validatedPhoneControlArguments(operation: String, arguments: JSONObject): JSONObject {
    val keys = arguments.keys().asSequence().toSet()
    if (operation == "ui_observe") { require(keys.isEmpty()); return arguments }
    if (operation == "ui_action") {
        require(keys.containsAll(setOf("snapshot_ref", "node_ref", "action")) &&
            (setOf("snapshot_ref", "node_ref", "action", "text")).containsAll(keys))
        require(arguments.opt("snapshot_ref") is String && arguments.getString("snapshot_ref").matches(Regex("ui-snapshot-[a-f0-9]{32}")))
        require(arguments.opt("node_ref") is String && arguments.getString("node_ref").matches(Regex("ui-node-[a-f0-9]{32}")))
        require(arguments.opt("action") is String && arguments.getString("action") in PhoneUiObservation.ACTIONS)
        if (arguments.getString("action") == "input_text") {
            require(arguments.opt("text") is String); validatedPhoneInputText(arguments.getString("text"))
        } else require(!arguments.has("text"))
        return arguments
    }
    if (arguments.has("observe_after")) require(operation != "screenshot" && arguments.opt("observe_after") is Boolean)
    val actionKeys = keys - "observe_after"
    if (operation == "input_text") {
        require(actionKeys == setOf("text") && arguments.opt("text") is String)
        validatedPhoneInputText(arguments.getString("text"))
        return arguments
    }
    val coordinates = when (operation) {
        "tap" -> setOf("x", "y")
        "swipe" -> setOf("start_x", "start_y", "end_x", "end_y")
        "screenshot", "back", "home", "recents" -> emptySet()
        else -> throw IllegalArgumentException("operation_unsupported")
    }
    val allowed = if (operation == "swipe") coordinates + "duration_ms" else coordinates
    require(actionKeys.containsAll(coordinates) && allowed.containsAll(actionKeys))
    require(coordinates.all { arguments.opt(it) is Number && arguments.getDouble(it).isFinite() &&
        arguments.getDouble(it) in 0.0..1.0 })
    if (operation == "swipe") {
        require(arguments.getDouble("start_x") != arguments.getDouble("end_x") ||
            arguments.getDouble("start_y") != arguments.getDouble("end_y"))
        if (arguments.has("duration_ms")) {
            val duration = arguments.opt("duration_ms")
            require(duration is Number && duration.toDouble().isFinite() &&
                duration.toDouble() in 100.0..2000.0 && duration.toDouble() % 1.0 == 0.0)
        } else arguments.put("duration_ms", 400)
    }
    return arguments
}

internal data class DefaultDisplaySwipe(val start: Pair<Float, Float>, val end: Pair<Float, Float>, val durationMillis: Long)

internal fun normalizedDefaultDisplaySwipe(arguments: JSONObject, width: Int, height: Int,
    minimumDistancePixels: Double = 0.0): DefaultDisplaySwipe {
    val validated = validatedPhoneControlArguments("swipe", arguments)
    val start = normalizedDefaultDisplayTap(validated.getDouble("start_x"), validated.getDouble("start_y"), width, height)
    val end = normalizedDefaultDisplayTap(validated.getDouble("end_x"), validated.getDouble("end_y"), width, height)
    require(start != end)
    require(minimumDistancePixels.isFinite() && minimumDistancePixels >= 0)
    require(hypot((end.first - start.first).toDouble(), (end.second - start.second).toDouble()) > minimumDistancePixels) {
        "swipe_distance_too_short"
    }
    return DefaultDisplaySwipe(start, end, validated.getLong("duration_ms"))
}

/** Process-owned accessibility port; original core authorization precedes this call. */
internal class MobileDeviceControlPort(private val authenticated: () -> Boolean,
    private val identitySession: () -> String) {
    @Volatile private var closed = false
    @Volatile private var epoch = 0L
    private val owner = UUID.randomUUID().toString()
    private data class RunKey(val session: String, val runId: String)
    private class ActiveCall(val key: RunKey, val generation: Long) {
        val cancelled = AtomicBoolean(false)
    }
    private val calls = LinkedHashSet<ActiveCall>()
    private val cancelledRuns = LinkedHashMap<RunKey, Long>()

    fun invalidate() = synchronized(calls) {
        epoch += 1
        calls.forEach { it.cancelled.set(true) }
        cancelledRuns.clear()
        YichenAccessibilityService.invalidateUiReferences()
    }

    fun cancelRun(session: String, runId: String) {
        if (session.isBlank() || runId.isBlank() || runId.length > 256) return
        synchronized(calls) {
            pruneCancelledRuns()
            val key = RunKey(session, runId)
            cancelledRuns[key] = SystemClock.elapsedRealtime()
            calls.filter { it.key == key }.forEach { it.cancelled.set(true) }
            YichenAccessibilityService.invalidateUiReferences()
            while (cancelledRuns.size > 256) cancelledRuns.remove(cancelledRuns.keys.first())
        }
    }

    private fun pruneCancelledRuns() {
        val now = SystemClock.elapsedRealtime()
        cancelledRuns.entries.removeAll { now - it.value > 10 * 60 * 1000L }
    }

    private fun identityValid(session: String, generation: Long): Boolean = try {
        !closed && epoch == generation && session.isNotBlank() && authenticated() && identitySession() == session
    } catch (_: Exception) { false }

    fun close() { closed = true; invalidate() }
    fun agentControlJson(session: String, runId: String, operation: String, arguments: String): String {
        val generation = epoch
        if (!identityValid(session, generation)) return YichenAccessibilityService.failure("identity_session_changed").toString()
        if (runId.isBlank() || runId.length > 256 ||
            arguments.toByteArray(Charsets.UTF_8).size > (if (operation in setOf("input_text", "ui_action")) 8192 else 1024) ||
            Looper.myLooper() == Looper.getMainLooper()) return YichenAccessibilityService.failure("arguments_invalid").toString()
        val args = try { validatedPhoneControlArguments(operation, JSONObject(arguments)) }
        catch (_: Exception) { return YichenAccessibilityService.failure("arguments_invalid").toString() }
        val call = ActiveCall(RunKey(session, runId), generation)
        synchronized(calls) {
            pruneCancelledRuns()
            if (cancelledRuns.containsKey(call.key) || calls.any { it.key == call.key && it.cancelled.get() })
                return YichenAccessibilityService.failure("run_cancelled").toString()
            if (closed || epoch != generation) return YichenAccessibilityService.failure("identity_session_changed").toString()
            calls.add(call)
        }
        val valid = { !call.cancelled.get() && identityValid(session, call.generation) }
        val result = AtomicReference<JSONObject>()
        val done = CountDownLatch(1)
        val waiting = AtomicBoolean(true)
        try {
            YichenAccessibilityService.request(operation, args, { waiting.get() && valid() },
                PhoneUiScope(owner, session, runId, generation)) { output ->
                result.compareAndSet(null, output); done.countDown()
            }
            if (!done.await(5, TimeUnit.SECONDS)) return YichenAccessibilityService.failure("device_operation_timed_out",
                operation !in setOf("screenshot", "ui_observe")).toString()
            val output = result.get() ?: return YichenAccessibilityService.failure("device_operation_unknown", operation !in setOf("screenshot", "ui_observe")).toString()
            if (!valid()) return YichenAccessibilityService.failure(
                if (call.cancelled.get()) "run_cancelled" else "identity_session_changed",
                operation !in setOf("screenshot", "ui_observe") && output.optString("status") != "failed").toString()
            return output.toString()
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            return YichenAccessibilityService.failure("device_operation_interrupted", operation !in setOf("screenshot", "ui_observe")).toString()
        } finally {
            waiting.set(false)
            synchronized(calls) { calls.remove(call) }
        }
    }
}
