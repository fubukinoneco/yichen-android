package com.yichen.android

import android.app.Instrumentation
import android.view.View
import android.view.ViewGroup
import android.widget.ScrollView
import android.widget.Switch
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Real Android views, explicitly synthetic preference transport. */
internal object SpeechSettingsViewProbe {
    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }; return result.get()
        }
        var scope = "speech-view-fixture-a"
        var saved = JSONObject().put("tts_enabled", false).put("auto_play_replies", false)
            .put("include_text_with_voice", true)
        val writes = mutableListOf<JSONObject>()
        var held: ((JSONObject?, String?) -> Unit)? = null
        var defer = false
        lateinit var page: SpeechSettingsPage
        lateinit var overlay: ScrollView
        val parent = main { activity.window.decorView as ViewGroup }
        try {
            main {
                page = SpeechSettingsPage(activity, UiDisplayProfile.resolve(100), { operation, payload, reply ->
                    check(operation in setOf("status", "set_preferences", "wake.status"))
                    if (operation == "wake.status") {
                        reply(JSONObject().put("preferences", JSONObject().put("enabled", false).put("custom_word", ""))
                            .put("owner_ready", false).put("effective_word", "fixture"), null)
                    } else {
                        if (operation == "set_preferences") {
                            check(payload.keys().asSequence().toSet() == setOf("tts_enabled", "auto_play_replies", "include_text_with_voice"))
                            writes.add(JSONObject(payload.toString())); saved = JSONObject(payload.toString())
                        }
                        if (defer) held = reply else reply(JSONObject().put("preferences", JSONObject(saved.toString())), null)
                    }
                }, { scope }, {})
                overlay = ScrollView(activity).apply { setBackgroundColor(Palette.background); addView(page) }
                parent.addView(overlay, ViewGroup.LayoutParams(-1, -1))
                page.project(scope); page.setForeground(true)
                val tts = page.findViewWithTag<Switch>("speech:tts_enabled")
                val autoplay = page.findViewWithTag<Switch>("speech:auto_play_replies")
                check(!tts.isChecked && !autoplay.isChecked)
                check(page.indexOfChild(autoplay) == page.indexOfChild(tts) + 1)
                check(autoplay.isEnabled); autoplay.performClick(); check(saved.getBoolean("auto_play_replies"))
                check(!saved.getBoolean("tts_enabled"))
                check(tts.isEnabled); tts.performClick(); check(saved.getBoolean("tts_enabled"))
                autoplay.performClick(); check(!saved.getBoolean("auto_play_replies"))
                check(saved.getBoolean("tts_enabled"))
                defer = true
                autoplay.performClick(); check(!autoplay.isEnabled)
                page.setForeground(false); scope = "speech-view-fixture-b"; page.project(scope)
                held!!.invoke(JSONObject().put("preferences", saved), null)
                check(!autoplay.isChecked && !autoplay.isEnabled)
                defer = false; saved.put("auto_play_replies", false)
                page.setForeground(true)
                check(!autoplay.isChecked && autoplay.isEnabled)
                page.release()
                check(!autoplay.isEnabled)
            }
            report.put("speech_settings_views", JSONObject().put("transport", "synthetic")
                .put("adjacent_independent_switches", true).put("default_autoplay_off", true)
                .put("saved_payloads", writes.size).put("stale_scope_reply_rejected", true)
                .put("not_real_preference_storage_evidence", true))
        } finally { main { page.release(); parent.removeView(overlay) } }
    }
}
