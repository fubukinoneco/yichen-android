package com.yichen.android

import android.app.Instrumentation
import android.graphics.Color
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Actual projected Views with synthetic read transport, not production/model/write evidence. */
internal object NotebookReadViewProbe {
    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject,
               screenshot: (String) -> Unit) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }
            return result.get()
        }
        fun idle() = instrumentation.waitForIdleSync()
        var scope = "notebook-read-fixture-a"
        var deferred = false
        var malformed = false
        val held = mutableListOf<Pair<(JSONObject?, String?) -> Unit, JSONObject>>()
        var reads = 0
        lateinit var page: NotebookPage
        lateinit var overlay: ScrollView
        fun find(key: String) = page.findViewWithTag<View>("notebook:$key") ?: error("notebook_read_view_missing:$key")
        fun text(key: String) = (find(key) as TextView).text.toString()
        fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
            (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
        fun deliverOne() { main { val callback = held.removeAt(0); callback.first(callback.second, null) }; idle() }
        val keys = listOf("current_inner_state", "ideas_and_wishes", "temporary_memo",
            "self_reflection_reference", "interests_and_arrangements", "emotion_calibration")
        val parent = main { activity.window.decorView as ViewGroup }
        main {
            page = NotebookPage(activity, UiDisplayProfile.resolve(100), { operation, payload, reply ->
                check(operation == "read" && payload.length() == 0); reads++
                val readScope = scope
                val rows = JSONArray()
                keys.forEach { key -> rows.put(JSONObject().put("field_key", key).put("display_name", key)
                    .put("guidance", "SYNTHETIC_GUIDANCE:$key").put("content", "SYNTHETIC_CONTENT:$key:$readScope")
                    .put("reason", if (key == "emotion_calibration") "SYNTHETIC_REASON" else JSONObject.NULL)
                    .put("expression_scope", if (key == "emotion_calibration") JSONArray(listOf("expression", "casual_chat")) else JSONArray())
                    .put("revision", 9).put("modified_by", "beichen").put("modified_at", "SYNTHETIC_MODIFIED_TIME")) }
                val value = JSONObject().put("rows", rows).put("total", if (malformed) 5 else 6)
                    .put("prompt", JSONObject().put("section", "notebook").put("source", "configuration")
                        .put("state", "available").put("content", "SYNTHETIC_ORIGINAL_PROMPT:$readScope"))
                if (deferred) held.add(reply to value) else reply(value, null)
            }, { scope })
            overlay = ScrollView(activity).apply {
                setBackgroundColor(Color.WHITE); setPadding(24, 72, 24, 40)
                addView(page, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            }
            parent.addView(overlay, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            page.project(scope); check(reads == 0); page.setForeground(true)
        }
        try {
            idle()
            main {
                check(reads == 1 && descendants(page).any { it is EditText })
                check(!find("save").isEnabled)
            }
            keys.forEachIndexed { index, key ->
                main { (find("field") as Spinner).setSelection(index) }; idle()
                main {
                    check(text("heading") == key && text("content") == "SYNTHETIC_CONTENT:$key:$scope")
                    check(text("metadata").contains("beichen") && text("metadata").contains("SYNTHETIC_MODIFIED_TIME"))
                    check((find("content") as TextView).isTextSelectable)
                }
            }
            main {
                check(text("reason") == "SYNTHETIC_REASON")
                check(text("expression-scope").contains("expression") && text("expression-scope").contains("casual_chat"))
                check(find("prompt-toggle").performClick()); check(text("prompt") == "SYNTHETIC_ORIGINAL_PROMPT:$scope")
            }
            screenshot("notebook-read-fixture-six-fields")
            report.put("notebook_read_six_original_fields_and_metadata", true).put("notebook_clean_projection_save_disabled", true)
            main { deferred = true; check(find("refresh").performClick()); page.setForeground(false) }
            deliverOne()
            main {
                check(!find("refresh").isEnabled && find("detail").visibility == View.GONE)
                deferred = false; page.setForeground(true)
            }; idle()
            main { check(text("status") == activity.getString(R.string.ui_notebook_read_ready)) }
            main { deferred = true; check(find("refresh").performClick()); scope = "notebook-read-fixture-b"; page.project(scope) }
            deliverOne()
            main {
                check(text("status") == activity.getString(R.string.ui_notebook_read_loading))
                check(text("content").isEmpty() && !find("refresh").isEnabled)
            }
            deliverOne()
            main {
                check(text("status") == activity.getString(R.string.ui_notebook_read_ready))
                check(text("content") == "SYNTHETIC_CONTENT:${keys.first()}:$scope")
                check(text("prompt") == "SYNTHETIC_ORIGINAL_PROMPT:$scope")
                deferred = false
            }
            report.put("notebook_read_background_and_scope_callback_fences", true)
            main { malformed = true; check(find("refresh").performClick()) }; idle()
            main { check(text("status") == activity.getString(R.string.ui_notebook_read_invalid) && text("content").isEmpty()) }
            main { malformed = false; deferred = true; check(find("refresh").performClick()); parent.removeView(overlay) }
            deliverOne()
            main { check(text("content").isEmpty() && !find("refresh").isEnabled) }
            report.put("notebook_read_malformed_and_detach_cleanup", true)
        } finally { main { page.release(); parent.removeView(overlay) } }
    }
}
