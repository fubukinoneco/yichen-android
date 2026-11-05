package com.yichen.android

import android.app.Instrumentation
import android.os.SystemClock
import android.view.ViewGroup
import android.webkit.WebView
import android.widget.LinearLayout
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** Actual original React views, with a labelled synthetic transport; no registered planning data. */
internal object PlanningRefreshViewProbe {
    fun verify(current: () -> MainActivity, instrumentation: Instrumentation, report: JSONObject, screenshot: (String) -> Unit) {
        fun <T> onMain(block: () -> T): T {
            var result: T? = null
            var error: Throwable? = null
            instrumentation.runOnMainSync { try { result = block() } catch (caught: Throwable) { error = caught } }
            error?.let { throw it }
            @Suppress("UNCHECKED_CAST") return result as T
        }
        fun js(view: WebView, script: String): Any? {
            val ready = CountDownLatch(1)
            var value: String? = null
            onMain { view.evaluateJavascript(script) { value = it; ready.countDown() } }
            check(ready.await(10, TimeUnit.SECONDS)) { "planning.refresh.javascript_timeout" }
            val decoded = JSONTokener(value ?: "null").nextValue()
            return if (decoded == JSONObject.NULL) null else decoded
        }
        fun await(code: String, condition: () -> Boolean) {
            val deadline = SystemClock.elapsedRealtime() + 20_000L
            while (!condition()) {
                check(SystemClock.elapsedRealtime() < deadline) { "planning.refresh.$code" }
                SystemClock.sleep(80)
            }
        }

        val activity = onMain { current() }
        val container = onMain { activity.findViewById<ViewGroup>(android.R.id.content) }
        val original = onMain { (0 until container.childCount).map { container.getChildAt(it) to container.getChildAt(it).layoutParams } }
        var scope = "planning-view-fixture:1"
        var cursor = 0L
        var queries = 0
        var snapshots = 0
        var writes = 0
        var deferSnapshot = false
        var heldSnapshot: ((JSONObject?, String?) -> Unit)? = null
        val surfaces = mutableListOf<ComponentWebSurface>()
        lateinit var changes: PlanningChangeCoordinator
        fun signal(value: Long = cursor, key: String = scope) = JSONObject().put("scope_key", key).put("change_cursor", value)
        fun listResult() = JSONObject().put("items", JSONArray()).put("task_progress", JSONArray())
            .put("next_cursor", JSONObject.NULL).put("change_cursor", cursor)
        fun statistics(range: JSONObject) = JSONObject().put("range", range).put("totals", JSONArray())
            .put("planned", JSONArray()).put("days", JSONArray()).put("change_cursor", cursor)
        fun sidebar(): JSONObject {
            val today = java.time.LocalDate.now().toString()
            val range = JSONObject().put("start_date", today).put("end_date", java.time.LocalDate.now().plusDays(6).toString())
                .put("time_zone", java.util.TimeZone.getDefault().id)
            val tasks = JSONArray()
            val progress = JSONArray()
            repeat(2) { index ->
                tasks.put(JSONObject().put("item_id", "fixture-task-$index").put("title", "刷新示例 $cursor · ${index + 1}").put("task_status", "in_progress"))
                progress.put(JSONObject().put("task_id", "fixture-task-$index").put("total_leaf_tasks", 3).put("completed_leaf_tasks", 1))
            }
            return JSONObject().put("range", range).put("calendar", listResult())
                .put("tasks", listResult().put("items", tasks).put("task_progress", progress))
                .put("recurrences", JSONObject().put("series", JSONArray()).put("occurrences", JSONArray()).put("has_more", false))
                .put("finance", JSONObject().put("statistics", statistics(range)).put("budgets", JSONObject().put("budgets", JSONArray()).put("next_cursor", JSONObject.NULL)))
                .put("change_cursor", cursor)
        }
        val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit = { operation, payload, reply ->
            when (operation) {
                "presentation.binding" -> reply(JSONObject().put("scope_key", scope).put("workspace_id", "planning-view-fixture-workspace"), null)
                "presentation.change_snapshot" -> changes.refresh(reply)
                "presentation.sidebar" -> { queries++; reply(sidebar(), null) }
                "planning.calendar.list", "planning.items.list" -> { queries++; reply(listResult(), null) }
                "planning.recurrence.list" -> { queries++; reply(JSONObject().put("series", JSONArray()).put("occurrences", JSONArray()).put("has_more", false).put("change_cursor", cursor), null) }
                "planning.finance.statistics" -> { queries++; reply(statistics(payload.getJSONObject("range")), null) }
                "presentation.scroll_intercept" -> reply(JSONObject(), null)
                else -> { writes++; reply(null, "planning.view_probe.unexpected_operation") }
            }
        }
        val holder = onMain {
            changes = PlanningChangeCoordinator({ reply ->
                snapshots++
                if (deferSnapshot) heldSnapshot = reply else reply(signal(), null)
            }, { change -> surfaces.forEach { it.planningChanged(change) } })
            changes.bind(scope)
            changes.setForeground(true)
            LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL
                container.removeAllViews()
                container.addView(this, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            }
        }
        try {
            val page = onMain {
                ComponentWebSurface(activity, "planning", 100, invoke, { error -> throw IllegalStateException(error) },
                    currentScope = { scope }, onPlanningActive = { changes.refresh() }).also {
                    surfaces.add(it); it.attach(activity); it.setForeground(true)
                    holder.addView(it.view, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
                }
            }
            val projection = onMain {
                ComponentWebSurface(activity, "planning", 100, invoke, { error -> throw IllegalStateException(error) }, mode = "sidebar",
                    currentScope = { scope }, onPlanningActive = { changes.refresh() }).also {
                    surfaces.add(it); it.attach(activity); changes.current()?.let(it::planningChanged); it.setForeground(true)
                    holder.addView(it.view, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
                }
            }
            await("original_views_missing") {
                js(page.view, "!!window.yichenComponent && !!document.querySelector('.planning-page')") == true &&
                    js(projection.view, "document.querySelectorAll('.projection-task-row').length===2") == true
            }
            check(js(page.view, "document.querySelector('.planning-create-actions button').click(); true") == true)
            await("original_editor_missing") { js(page.view, "!!document.querySelector('.planning-editor textarea')") == true }
            js(page.view, "(() => {const e=document.querySelector('.planning-editor textarea');" +
                "Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(e,'synthetic unsaved draft');" +
                "e.dispatchEvent(new Event('input',{bubbles:true})); window.__planningDraftNode=e;return true;})()")
            await("draft_input_missing") { js(page.view, "document.querySelector('.planning-editor textarea').value") == "synthetic unsaved draft" }
            val before = onMain { queries }
            onMain { cursor = 1; check(changes.accept(signal())) }
            await("projection_not_invalidated") { js(projection.view, "document.querySelector('.projection-task-row strong')?.textContent.includes('刷新示例 1')") == true }
            await("page_not_invalidated") { onMain { queries > before + 1 } }
            check(js(page.view, "window.__planningDraftNode===document.querySelector('.planning-editor textarea') && window.__planningDraftNode.value==='synthetic unsaved draft'") == true)
            val settled = onMain { queries }
            onMain {
                check(!changes.accept(signal()))
                check(!changes.accept(signal(90, "foreign-scope:1")))
                check(!changes.accept(signal().put("renderer_verified", true)))
                repeat(3) { changes.refresh() }
            }
            js(page.view, "window.yichenComponent.refresh()")
            js(projection.view, "window.yichenComponent.refresh()")
            instrumentation.waitForIdleSync()
            check(onMain { queries == settled && snapshots == 1 }) { "planning.refresh.unchanged_requeried" }
            report.put("planning_refresh_original_page_and_sidebar", true).put("planning_refresh_same_editor_node_and_unsaved_draft", true)
                .put("planning_refresh_duplicate_and_foreign_cursor_no_queries", true)
            screenshot("planning-refresh-original-views-scripted")

            onMain {
                changes.setForeground(false); surfaces.forEach { it.setForeground(false) }
                cursor = 2
                check(!changes.accept(signal()))
            }
            instrumentation.waitForIdleSync()
            check(onMain { queries == settled }) { "planning.refresh.background_requeried" }
            onMain {
                deferSnapshot = true
                changes.setForeground(true); surfaces.forEach { it.setForeground(true) }
            }
            await("deferred_snapshot_missing") { onMain { heldSnapshot != null } }
            onMain {
                changes.setForeground(false); surfaces.forEach { it.setForeground(false) }
                heldSnapshot!!.invoke(signal(90), null); heldSnapshot = null
            }
            instrumentation.waitForIdleSync()
            check(onMain { queries == settled }) { "planning.refresh.late_background_callback_accepted" }
            onMain {
                deferSnapshot = false
                changes.setForeground(true); surfaces.forEach { it.setForeground(true) }
            }
            await("foreground_real_cursor_missing") { js(projection.view, "document.querySelector('.projection-task-row strong')?.textContent.includes('刷新示例 2')") == true }
            check(js(page.view, "window.__planningDraftNode===document.querySelector('.planning-editor textarea') && window.__planningDraftNode.value==='synthetic unsaved draft'") == true)
            report.put("planning_refresh_background_and_late_callback_rejected", true).put("planning_refresh_foreground_catchup_keeps_draft", true)

            onMain {
                changes.setForeground(false); surfaces.forEach { it.setForeground(false) }
                deferSnapshot = true
                changes.setForeground(true); surfaces.forEach { it.setForeground(true) }
            }
            await("scope_snapshot_missing") { onMain { heldSnapshot != null } }
            val oldQueries = onMain { queries }
            onMain {
                scope = "planning-view-fixture:2"
                changes.bind(scope)
                heldSnapshot!!.invoke(signal(100, "planning-view-fixture:1"), null); heldSnapshot = null
                check(changes.current() == null)
            }
            instrumentation.waitForIdleSync()
            check(onMain { queries == oldQueries && writes == 0 }) { "planning.refresh.scope_callback_or_write_leaked" }
            report.put("planning_refresh_old_scope_callback_rejected", true).put("planning_refresh_scripted_transport_only", true)
                .put("planning_refresh_user_data_writes", 0).put("planning_refresh_model_calls", 0)
        } finally {
            onMain {
                changes.bind(null)
                surfaces.forEach { it.dispose() }
                container.removeAllViews()
                original.forEach { (view, params) -> container.addView(view, params) }
            }
        }
    }
}
