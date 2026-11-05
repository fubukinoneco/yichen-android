package com.yichen.android

import android.app.Instrumentation
import android.os.SystemClock
import android.view.View
import android.widget.ImageButton
import android.widget.TextView
import org.json.JSONObject

/** Presentation fixture only: never starts a recorder or sends a model request. */
internal object MicrophonePresentationProbe {
    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject) {
        val owner = MainActivity::class.java.getDeclaredField("owner").apply { isAccessible = true }.get(activity)
        fun field(name: String) = owner.javaClass.getDeclaredField(name).apply { isAccessible = true }
        val fields = listOf("microphoneBusy", "microphonePressed", "microphoneTarget", "microphoneStartedAt").associateWith(::field)
        val original = fields.mapValues { it.value.get(owner) }
        val present = MainActivity::class.java.getDeclaredMethod("updateMicrophonePresentation").apply { isAccessible = true }
        val button = MainActivity::class.java.getDeclaredField("microphoneButton").apply { isAccessible = true }.get(activity) as ImageButton
        val label = MainActivity::class.java.getDeclaredField("microphoneStatusView").apply { isAccessible = true }.get(activity) as TextView
        fun state(busy: Boolean, pressed: Boolean, target: MicrophoneInputTarget?, started: Long = 0L) {
            fields.getValue("microphoneBusy").set(owner, busy)
            fields.getValue("microphonePressed").set(owner, pressed)
            fields.getValue("microphoneTarget").set(owner, target)
            fields.getValue("microphoneStartedAt").set(owner, started)
            present.invoke(activity)
        }
        try {
            instrumentation.runOnMainSync {
                check(original["microphoneBusy"] == false)
                state(false, false, null)
                check(label.visibility == View.GONE && button.contentDescription == activity.getString(R.string.ui_microphone_start))
                state(true, true, null)
                check(label.text == activity.getString(R.string.ui_microphone_preparing))
                state(true, true, MicrophoneInputTarget("synthetic", "synthetic", null, null), SystemClock.elapsedRealtime() - 3_000)
                check(label.text.toString().contains("00:03"))
                check(button.contentDescription == activity.getString(R.string.ui_microphone_complete))
            }
            SystemClock.sleep(1_150)
            instrumentation.runOnMainSync {
                check(label.text.toString().contains("00:04"))
                state(true, false, null)
                check(label.text == activity.getString(R.string.ui_microphone_sending))
                state(false, false, null)
                check(label.visibility == View.GONE)
            }
            report.put("microphone_presentation", JSONObject().put("passed", true)
                .put("preparation_recording_timer_sending_idle", true).put("actual_audio_capture", false))
        } finally {
            instrumentation.runOnMainSync {
                fields.forEach { (name, value) -> value.set(owner, original[name]) }
                present.invoke(activity)
            }
        }
    }
}
