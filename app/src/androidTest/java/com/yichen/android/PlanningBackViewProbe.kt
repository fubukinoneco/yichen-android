package com.yichen.android

import android.app.AlertDialog
import android.app.Instrumentation
import android.os.SystemClock
import android.view.ViewGroup
import android.webkit.WebView
import android.widget.FrameLayout
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.math.roundToInt

/** Original React editor + native Back, synthetic read-only transport; DOM is UI evidence only. */
internal object PlanningBackViewProbe {
    fun verify(current: () -> MainActivity, instrumentation: Instrumentation, report: JSONObject, screenshot: (String) -> Unit) {
        fun <T> main(action: () -> T): T {
            var result: T? = null; var failure: Throwable? = null
            instrumentation.runOnMainSync { try { result = action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
            @Suppress("UNCHECKED_CAST") return result as T
        }
        fun js(view: WebView, script: String): Any? {
            val ready = CountDownLatch(1); var raw: String? = null
            main { view.evaluateJavascript(script) { raw = it; ready.countDown() } }
            check(ready.await(10, TimeUnit.SECONDS)) { "ui_b.planning.javascript_timeout" }
            return JSONTokener(raw ?: "null").nextValue().takeIf { it != JSONObject.NULL }
        }
        fun await(code: String, condition: () -> Boolean) {
            val deadline = SystemClock.elapsedRealtime() + 15_000L
            while (!condition()) { check(SystemClock.elapsedRealtime() < deadline) { "ui_b.planning.$code" }; SystemClock.sleep(80) }
        }
        val activity = main { current() }
        val parent = main { activity.window.decorView as ViewGroup }
        val holder = main { FrameLayout(activity).apply { setBackgroundColor(Palette.background) } }
        var scope = "ui-b-planning-fixture"
        var reads = 0; var writes = 0
        fun list() = JSONObject().put("items", JSONArray()).put("task_progress", JSONArray())
            .put("next_cursor", JSONObject.NULL).put("change_cursor", 0)
        val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit = { operation, payload, reply ->
            reads++
            when (operation) {
                "presentation.binding" -> reply(JSONObject().put("scope_key", scope).put("workspace_id", "ui-b-planning-fixture"), null)
                "presentation.change_snapshot" -> reply(JSONObject().put("scope_key", scope).put("change_cursor", 0), null)
                "planning.calendar.list", "planning.items.list" -> reply(list(), null)
                "planning.recurrence.list" -> reply(JSONObject().put("series", JSONArray()).put("occurrences", JSONArray())
                    .put("has_more", false).put("change_cursor", 0), null)
                "planning.finance.statistics" -> reply(JSONObject().put("range", payload.getJSONObject("range"))
                    .put("totals", JSONArray()).put("planned", JSONArray()).put("days", JSONArray()).put("change_cursor", 0), null)
                else -> { writes++; reply(null, "ui_b.planning.unexpected_operation") }
            }
        }
        lateinit var surface: ComponentWebSurface
        var mountedSurface: ComponentWebSurface? = null
        fun back(): Boolean {
            val ready = CountDownLatch(1); var handled: Boolean? = null
            main { check(surface.handleBack { handled = it; ready.countDown() }) }
            check(ready.await(10, TimeUnit.SECONDS)) { "ui_b.planning.back_timeout" }
            return checkNotNull(handled)
        }
        fun recoveryDialog(): AlertDialog? = main {
            ComponentWebSurface::class.java.getDeclaredField("backDialog").apply { isAccessible = true }.get(surface) as? AlertDialog
        }
        try {
            main {
                parent.addView(holder, ViewGroup.LayoutParams(-1, -1))
                surface = ComponentWebSurface(activity, "planning", 100, invoke, { error -> throw IllegalStateException(error) }, currentScope = { scope })
                mountedSurface = surface
                surface.attach(activity); surface.setForeground(true)
                holder.addView(surface.view, ViewGroup.LayoutParams(-1, -1))
            }
            await("original_page_missing") { js(surface.view, "!!window.yichenComponent && !!document.querySelector('.planning-page')") == true }
            check(!back())
            js(surface.view, "document.querySelector('.planning-create-actions button').click(); true")
            await("original_editor_missing") { js(surface.view, "!!document.querySelector('.planning-editor textarea')") == true }
            js(surface.view, "(() => { const e=document.querySelector('.planning-editor textarea');" +
                "Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(e,'synthetic unsaved draft');" +
                "e.dispatchEvent(new Event('input',{bubbles:true})); return true; })()")
            check(back())
            await("original_discard_confirm_missing") { js(surface.view, "!!document.querySelector('.planning-confirm')") == true }
            screenshot("ui-b-planning-original-discard-confirm")
            js(surface.view, "document.querySelector('.planning-confirm button').click(); true")
            await("cancel_did_not_keep_draft") { js(surface.view,
                "!document.querySelector('.planning-confirm') && document.querySelector('.planning-editor textarea')?.value==='synthetic unsaved draft'") == true }
            check(back())
            await("second_original_confirm_missing") { js(surface.view, "!!document.querySelector('.planning-confirm')") == true }
            js(surface.view, "document.querySelectorAll('.planning-confirm button')[1].click(); true")
            await("original_editor_not_closed") { js(surface.view, "!document.querySelector('.planning-editor')") == true }
            check(!back())
            check(main { surface.view.settings.textZoom } == (activity.resources.configuration.fontScale * 100).roundToInt())

            // Deliberately break only this synthetic surface's presentation callback.
            js(surface.view, "delete window.yichenComponent.handleBack; true")
            var response: Boolean? = null
            main { check(surface.handleBack { response = it }) }
            await("recovery_warning_missing") { recoveryDialog()?.isShowing == true }
            check(response == null)
            val stay = checkNotNull(recoveryDialog())
            main { stay.getButton(AlertDialog.BUTTON_NEGATIVE).performClick() }
            check(main { response == true })
            response = null
            main { check(surface.handleBack { response = it }) }
            await("scope_recovery_warning_missing") { recoveryDialog()?.isShowing == true }
            val foreign = checkNotNull(recoveryDialog())
            main { scope = "ui-b-planning-foreign"; foreign.getButton(AlertDialog.BUTTON_POSITIVE).performClick() }
            check(main { response == true })
            response = null
            main { check(surface.handleBack { response = it }) }
            await("explicit_exit_warning_missing") { recoveryDialog()?.isShowing == true }
            val leave = checkNotNull(recoveryDialog())
            main { leave.getButton(AlertDialog.BUTTON_POSITIVE).performClick() }
            check(main { response == false })
            check(main { writes == 0 })
            report.put("ui_b_planning", JSONObject().put("transport", "synthetic").put("actual_original_discard_confirm", true)
                .put("cancel_keeps_draft", true).put("confirmed_close_then_empty", true).put("unknown_default_stay", true)
                .put("scope_changed_reply_cannot_leave", true).put("explicit_unknown_exit_only", true)
                .put("text_zoom", main { surface.view.settings.textZoom }).put("read_requests", reads)
                .put("business_writes", 0).put("model_calls", 0))
        } finally { main { mountedSurface?.dispose(); parent.removeView(holder) } }
    }
}
