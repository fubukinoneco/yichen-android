package com.yichen.android

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.AlarmClock
import android.provider.Settings
import java.lang.ref.WeakReference
import java.util.Calendar
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import org.json.JSONArray
import org.json.JSONObject

internal data class PhoneAlarmSpec(val hour: Int, val minute: Int, val weekdays: List<String>, val label: String) {
    companion object {
        val days = linkedMapOf("mon" to Calendar.MONDAY, "tue" to Calendar.TUESDAY,
            "wed" to Calendar.WEDNESDAY, "thu" to Calendar.THURSDAY, "fri" to Calendar.FRIDAY,
            "sat" to Calendar.SATURDAY, "sun" to Calendar.SUNDAY)

        fun parse(arguments: String): PhoneAlarmSpec {
            require(arguments.toByteArray(Charsets.UTF_8).size <= 2048)
            val value = JSONObject(arguments)
            val keys = value.keys().asSequence().toSet()
            require(keys.containsAll(setOf("hour", "minute")) && keys.all { it in setOf("hour", "minute", "weekdays", "label") })
            fun integer(key: String, range: IntRange): Int {
                val number = value.get(key)
                require(number is Int || number is Long)
                val result = (number as Number).toLong()
                require(result in range.first.toLong()..range.last.toLong())
                return result.toInt()
            }
            val weekdays = if (!value.has("weekdays")) emptyList() else {
                val array = value.get("weekdays")
                require(array is JSONArray && array.length() <= 7)
                (0 until array.length()).map { index ->
                    val day = array.get(index)
                    require(day is String && day in days)
                    day
                }.also { require(it.distinct().size == it.size) }
            }
            val label = if (!value.has("label")) "" else value.get("label").also { require(it is String) } as String
            require(label.codePointCount(0, label.length) <= 120 && label.toByteArray(Charsets.UTF_8).size <= 512 &&
                label.none { it.code < 32 || it.code == 127 } && label.toByteArray(Charsets.UTF_8).toString(Charsets.UTF_8) == label)
            return PhoneAlarmSpec(integer("hour", 0..23), integer("minute", 0..59), weekdays, label)
        }
    }

    fun dispatched(): JSONObject = JSONObject().put("operation", "set_alarm")
        .put("request_status", "request_dispatched").put("alarm_saved_verified", false).put("ringing_verified", false)
        .put("clock_ui_requested", false).put("skip_ui_requested", true).put("hour", hour).put("minute", minute)
        .put("weekdays", JSONArray(weekdays)).put("label", label)
        .put("repeat_mode", if (weekdays.isEmpty()) "once_next_occurrence" else "weekly").put("timezone", "device_local")
}

internal class PhoneAlarmCall(val session: String, val runId: String, val generation: Long) {
    val cancelled = AtomicBoolean(false)
    val waiting = AtomicBoolean(true)
    val dispatchAttempted = AtomicBoolean(false)
    fun begin(stillCurrent: Boolean): Boolean = stillCurrent && waiting.get() && !cancelled.get() && dispatchAttempted.compareAndSet(false, true)
    fun stop() { waiting.set(false) }
}

/** Fixed Clock intents only. The original Python Executor owns operation authority. */
class MobilePhoneAlarmPort internal constructor(context: Context,
    private val authenticated: () -> Boolean, private val identitySession: () -> String,
    private val foreground: () -> Boolean) {
    private val context = requireNotNull(context.applicationContext)
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var closed = false
    @Volatile private var epoch = 0L
    private var activity = WeakReference<Activity>(null)
    private var clockPackage: String? = null
    private data class RunKey(val session: String, val runId: String)
    private val calls = LinkedHashSet<PhoneAlarmCall>()
    private val cancelledRuns = LinkedHashMap<RunKey, Long>()

    internal fun bind(value: Activity) = synchronized(calls) { if (!closed) activity = WeakReference(value) }
    internal fun unbind(value: Activity) = synchronized(calls) { if (activity.get() === value) activity.clear() }
    internal fun invalidate() = synchronized(calls) {
        epoch += 1
        calls.forEach { it.cancelled.set(true) }
        cancelledRuns.clear()
        clockPackage = null
    }
    internal fun close() { closed = true; invalidate(); synchronized(calls) { activity.clear() } }

    fun cancelRun(session: String, runId: String) {
        if (session.isBlank() || runId.isBlank() || runId.length > 256) return
        synchronized(calls) {
            pruneCancelledRuns()
            val key = RunKey(session, runId)
            cancelledRuns[key] = SystemClock.elapsedRealtime()
            calls.filter { it.session == session && it.runId == runId }.forEach { it.cancelled.set(true) }
            while (cancelledRuns.size > 256) cancelledRuns.remove(cancelledRuns.keys.first())
        }
    }

    private fun pruneCancelledRuns() {
        val now = SystemClock.elapsedRealtime()
        cancelledRuns.entries.removeAll { now - it.value > 10 * 60 * 1000L }
    }

    private fun identityValid(call: PhoneAlarmCall): Boolean = try {
        !closed && epoch == call.generation && call.session.isNotBlank() && authenticated() && identitySession() == call.session
    } catch (_: Exception) { false }

    private fun active(call: PhoneAlarmCall) = call.waiting.get() && !call.cancelled.get() && identityValid(call)
    private fun visible(): Activity? = synchronized(calls) { activity.get() }?.takeIf {
        foreground() && !it.isFinishing && !it.isDestroyed
    }

    private fun failure(code: String, uncertain: Boolean = false, guidance: String = "none"): JSONObject =
        JSONObject().put("status", if (uncertain) "uncertain" else "failed")
            .put("error_code", code).put("guidance_code", guidance)

    private fun unavailable(call: PhoneAlarmCall): JSONObject = failure(
        if (call.cancelled.get()) "run_cancelled" else "identity_session_changed", call.dispatchAttempted.get(),
        if (call.dispatchAttempted.get()) "check_clock_app" else "none")

    private fun resolveClockPackage(intent: Intent, call: PhoneAlarmCall): String? {
        val manager = context.packageManager
        val enabled = manager.resolveActivity(intent, PackageManager.MATCH_DEFAULT_ONLY)?.activityInfo?.packageName
        val candidates = manager.queryIntentActivities(Intent(AlarmClock.ACTION_SET_ALARM),
            PackageManager.MATCH_DEFAULT_ONLY or PackageManager.MATCH_DISABLED_COMPONENTS)
            .mapNotNull { it.activityInfo?.packageName }.distinct()
        val actual = enabled?.takeIf { it in candidates } ?: candidates.singleOrNull()
        return actual?.takeIf { it != context.packageName && it != "android" }.also {
            synchronized(calls) { if (active(call)) clockPackage = it }
        }
    }

    private fun clockInstalled(target: String): Boolean = try {
        context.packageManager.getApplicationInfo(target, 0)
        true
    } catch (_: Exception) { false }

    private fun dispatch(session: String, runId: String, allowMain: Boolean = false,
        action: (Activity, PhoneAlarmCall) -> JSONObject): String {
        val call = PhoneAlarmCall(session, runId, epoch)
        if (!identityValid(call)) return unavailable(call).toString()
        if (runId.isBlank() || runId.length > 256 || !allowMain && Looper.myLooper() == Looper.getMainLooper())
            return failure("arguments_invalid").toString()
        synchronized(calls) {
            pruneCancelledRuns()
            if (cancelledRuns.containsKey(RunKey(session, runId))) return failure("run_cancelled").toString()
            if (!identityValid(call)) return unavailable(call).toString()
            calls.add(call)
        }
        val result = AtomicReference<JSONObject>()
        val done = CountDownLatch(1)
        val perform = Runnable {
            val value = try {
                if (!active(call)) unavailable(call) else {
                    val current = visible()
                    if (current == null) failure("background_launch_restricted", guidance = "bring_yichen_foreground")
                    else action(current, call)
                }
            } catch (_: ActivityNotFoundException) {
                failure("no_clock_handler", guidance = "install_or_enable_clock")
            } catch (_: SecurityException) {
                failure("system_launch_denied", guidance = "clock_application_settings")
            } catch (_: RuntimeException) {
                failure("clock_request_unknown", call.dispatchAttempted.get(),
                    if (call.dispatchAttempted.get()) "check_clock_app" else "clock_application_settings")
            }
            result.compareAndSet(null, value)
            done.countDown()
        }
        try {
            if (allowMain && Looper.myLooper() == Looper.getMainLooper()) perform.run()
            else if (!main.post(perform)) return failure("clock_dispatch_unavailable").toString()
            if (!done.await(5, TimeUnit.SECONDS)) return failure("clock_dispatch_timed_out", call.dispatchAttempted.get(),
                if (call.dispatchAttempted.get()) "check_clock_app" else "bring_yichen_foreground").toString()
            val output = result.get() ?: return failure("clock_request_unknown", call.dispatchAttempted.get(), "check_clock_app").toString()
            if (!identityValid(call) || call.cancelled.get()) return unavailable(call).toString()
            return output.toString()
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            return failure("clock_dispatch_interrupted", call.dispatchAttempted.get(),
                if (call.dispatchAttempted.get()) "check_clock_app" else "none").toString()
        } finally {
            call.stop()
            synchronized(calls) { calls.remove(call) }
        }
    }

    fun agentAlarmJson(session: String, runId: String, arguments: String): String {
        val spec = try { PhoneAlarmSpec.parse(arguments) }
        catch (_: Exception) { return failure("arguments_invalid").toString() }
        return dispatch(session, runId) { current, call ->
            if (context.checkSelfPermission("com.android.alarm.permission.SET_ALARM") != PackageManager.PERMISSION_GRANTED)
                failure("system_alarm_permission_missing", guidance = "reinstall_alarm_permission")
            else {
                val intent = Intent(AlarmClock.ACTION_SET_ALARM).putExtra(AlarmClock.EXTRA_HOUR, spec.hour)
                    .putExtra(AlarmClock.EXTRA_MINUTES, spec.minute).putExtra(AlarmClock.EXTRA_MESSAGE, spec.label)
                    .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
                if (spec.weekdays.isNotEmpty()) intent.putIntegerArrayListExtra(AlarmClock.EXTRA_DAYS,
                    ArrayList(spec.weekdays.map { PhoneAlarmSpec.days.getValue(it) }))
                resolveClockPackage(intent, call)
                if (intent.resolveActivity(context.packageManager) == null) failure("no_clock_handler",
                    guidance = if (synchronized(calls) { clockPackage } != null) "clock_application_settings" else "install_or_enable_clock")
                else if (!active(call)) unavailable(call)
                else if (visible() !== current) failure("background_launch_restricted", guidance = "bring_yichen_foreground")
                else if (!call.begin(active(call))) unavailable(call)
                else {
                    current.startActivity(intent)
                    if (!identityValid(call) || call.cancelled.get()) unavailable(call)
                    else JSONObject().put("status", "succeeded").put("output", spec.dispatched())
                }
            }
        }
    }

    // Human-clicked recovery only; these methods are not model capabilities.
    fun showClockUiJson(session: String): String = dispatch(session, "clock-ui-guidance", allowMain = true) { current, call ->
        val intent = Intent(AlarmClock.ACTION_SHOW_ALARMS)
        if (intent.resolveActivity(context.packageManager) == null) failure("clock_list_unavailable",
            guidance = if (synchronized(calls) { clockPackage }?.let { clockInstalled(it) } == true) "check_clock_app" else "install_or_enable_clock")
        else if (!call.begin(active(call))) unavailable(call)
        else {
            current.startActivity(intent)
            JSONObject().put("status", "succeeded").put("output", JSONObject().put("request_status", "request_dispatched"))
        }
    }

    fun showClockSettingsJson(session: String): String = dispatch(session, "clock-settings-guidance", allowMain = true) { current, call ->
        val target = synchronized(calls) { clockPackage }
        if (target == null || !clockInstalled(target)) failure("clock_application_unresolved", guidance = "install_or_enable_clock")
        else {
            val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", target, null))
            if (intent.resolveActivity(context.packageManager) == null) failure("clock_settings_unavailable", guidance = "install_or_enable_clock")
            else if (!call.begin(active(call))) unavailable(call)
            else {
                current.startActivity(intent)
                JSONObject().put("status", "succeeded").put("output", JSONObject().put("request_status", "request_dispatched"))
            }
        }
    }
}
