package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.app.Dialog
import android.os.Looper
import android.os.SystemClock
import java.util.concurrent.atomic.AtomicReference
import org.json.JSONObject

/** Same-instance, main-looper sampling only. A late sample never extends the eight-second gate. */
internal object PhoneLiveMainReadiness {
    const val TIMEOUT_MILLIS = 8_000L
    data class Host(val identityReady: Boolean, val idleReady: Boolean)
    data class Sample(val present: Boolean, val instance: Int, val finishing: Boolean,
        val destroyed: Boolean, val focused: Boolean, val identityReady: Boolean,
        val idleReady: Boolean, val sameInstance: Boolean, val observedAt: Long,
        val guideDialogShowing: Boolean = false, val deviceDialogShowing: Boolean = false) {
        fun ready(deadline: Long, returnedAt: Long): Boolean = observedAt < deadline && returnedAt < deadline &&
            present && !finishing && !destroyed && focused && identityReady && idleReady && sameInstance &&
            !guideDialogShowing && !deviceDialogShowing
        fun metadata(): JSONObject = JSONObject().put("activity_present", present).put("activity_instance", instance)
            .put("finishing", finishing).put("destroyed", destroyed).put("window_focused", focused)
            .put("identity_ready", identityReady).put("idle_ready", idleReady).put("same_instance", sameInstance)
            .put("device_guide_dialog_showing", guideDialogShowing).put("device_dialog_showing", deviceDialogShowing)
            .put("sampled_at_elapsed_ms", observedAt).put("source", "same_Main_instance_on_native_main_looper")
    }

    fun await(instrumentation: Instrumentation, current: () -> Activity?, host: (Activity) -> Host,
        timeoutMillis: Long = TIMEOUT_MILLIS, retain: (JSONObject) -> Unit): Boolean {
        check(Looper.myLooper() != Looper.getMainLooper())
        check(timeoutMillis == TIMEOUT_MILLIS || timeoutMillis == 180_000L)
        val started = SystemClock.elapsedRealtime()
        val deadline = started + timeoutMillis
        var samples = 0
        while (SystemClock.elapsedRealtime() < deadline) {
            val captured = AtomicReference<Sample?>()
            val failure = AtomicReference<Throwable?>()
            instrumentation.runOnMainSync {
                try {
                    check(Looper.myLooper() == Looper.getMainLooper())
                    val activity = current()
                    val finishing = activity?.isFinishing ?: false
                    val destroyed = activity?.isDestroyed ?: false
                    val focused = activity?.hasWindowFocus() == true
                    // Do not short-circuit the identity read on a false focus value.
                    val state = if (activity != null && !finishing && !destroyed) host(activity) else Host(false, false)
                    var guideShowing = false
                    var deviceShowing = false
                    if (activity != null && !finishing && !destroyed) {
                        val access = checkNotNull(activity.javaClass.getDeclaredField("deviceAccess")
                            .apply { isAccessible = true }.get(activity))
                        fun showing(name: String): Boolean {
                            val value = access.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(access)
                            check(value == null || value is Dialog)
                            return (value as? Dialog)?.isShowing == true
                        }
                        guideShowing = showing("guideDialog")
                        deviceShowing = showing("dialog")
                    }
                    captured.set(Sample(activity != null, activity?.let { System.identityHashCode(it) } ?: 0,
                        finishing, destroyed, focused, state.identityReady, state.idleReady,
                        activity != null && current() === activity, SystemClock.elapsedRealtime(), guideShowing, deviceShowing))
                } catch (error: Throwable) { failure.set(error) }
            }
            val returned = SystemClock.elapsedRealtime()
            val sample = captured.get()
            val metadata = sample?.metadata() ?: JSONObject().put("sample_available", false)
            retain(metadata.put("samples", ++samples).put("started_at_elapsed_ms", started)
                .put("deadline_elapsed_ms", deadline).put("returned_at_elapsed_ms", returned)
                .put("deadline_exceeded", returned >= deadline).put("timeout_ms", timeoutMillis)
                .put("sample_error_type", failure.get()?.javaClass?.simpleName?.take(64) ?: JSONObject.NULL))
            failure.get()?.let { throw it }
            if (sample?.ready(deadline, returned) == true) return true
            val remaining = deadline - SystemClock.elapsedRealtime()
            if (remaining > 0) SystemClock.sleep(minOf(100L, remaining))
        }
        return false
    }
}
