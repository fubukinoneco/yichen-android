package com.yichen.android

import android.app.Instrumentation
import android.os.SystemClock
import android.view.ViewGroup
import android.webkit.WebView
import android.widget.LinearLayout
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.time.LocalDate
import java.time.ZoneId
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
        fun js(view: WebView, script: String, timeoutSeconds: Long = 10): Any? {
            val ready = CountDownLatch(1)
            var value: String? = null
            onMain { view.evaluateJavascript(script) { value = it; ready.countDown() } }
            check(ready.await(timeoutSeconds, TimeUnit.SECONDS)) { "planning.refresh.javascript_timeout" }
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
        var snapshots = 0
        var unexpectedCalls = 0
        var rendererFailures = 0
        var deferSnapshot = false
        var heldSnapshot: ((JSONObject?, String?) -> Unit)? = null
        var rendererTicket = 0
        var phase = "mount"
        val surfaces = mutableListOf<ComponentWebSurface>()
        val activeReads = listOf("planning.calendar.list", "planning.recurrence.list", "planning.finance.statistics", "presentation.sidebar")
        val dataReads = activeReads + "planning.items.list"
        val allowed = dataReads + listOf("presentation.binding", "presentation.change_snapshot")
        val operationPattern = Regex("[a-z][a-z0-9_]{0,31}(\\.[a-z][a-z0-9_]{0,31}){1,5}")
        val counts = mutableMapOf<String, Int>()
        lateinit var changes: PlanningChangeCoordinator
        fun count(operation: String) = counts[operation] ?: 0
        fun readCounts() = onMain { dataReads.associateWith(::count) }
        fun syncRenderers(refresh: Boolean = false) {
            val ticket = ++rendererTicket
            val work = if (refresh) "window.yichenComponent.refresh()" else "undefined"
            // Android idle alone does not drain WebView promises or React updates.
            surfaces.forEach {
                js(it.view, "Promise.resolve().then(() => $work).then(" +
                    "() => requestAnimationFrame(() => requestAnimationFrame(() => {window.__planningProbeBarrier=$ticket;}))," +
                    "() => {window.__planningProbeBarrier=-$ticket;}); true")
            }
            await("renderer_barrier_missing") {
                surfaces.all {
                    val reached = (js(it.view, "window.__planningProbeBarrier") as? Number)?.toInt()
                    check(reached != -ticket) { "planning.refresh.renderer_barrier_rejected" }
                    reached == ticket
                }
            }
            instrumentation.waitForIdleSync()
        }
        fun foreground(value: Boolean) {
            changes.setForeground(value)
            surfaces.forEach { it.setForeground(value) }
        }
        fun beginDeferredForeground(code: String) {
            val (webReads, nativeReads) = onMain {
                val before = count("presentation.change_snapshot") to snapshots
                deferSnapshot = true
                foreground(true)
                before
            }
            // Wait for both renderers to reach the deferred owner read before invalidating it.
            await(code) { onMain { heldSnapshot != null && count("presentation.change_snapshot") >= webReads + surfaces.size } }
            check(onMain { snapshots == nativeReads + 1 }) { "planning.refresh.concurrent_snapshot_reads" }
        }
        fun signal(value: Long = cursor, key: String = scope) = JSONObject().put("scope_key", key).put("change_cursor", value)
        fun listResult() = JSONObject().put("items", JSONArray()).put("task_progress", JSONArray())
            .put("next_cursor", JSONObject.NULL).put("change_cursor", cursor)
        fun recurrences() = JSONObject().put("series", JSONArray()).put("occurrences", JSONArray())
            .put("has_more", false).put("change_cursor", cursor)
        fun statistics(range: JSONObject) = JSONObject().put("range", range).put("totals", JSONArray())
            .put("days", JSONArray()).put("change_cursor", cursor)
        fun dateRange(start: LocalDate, end: LocalDate, zone: ZoneId) =
            JSONObject().put("start_date", start.toString()).put("end_date", end.toString()).put("time_zone", zone.id)
        fun financeProjection(range: JSONObject): JSONObject {
            fun emptyPage(field: String) = JSONObject().put(field, JSONArray())
                .put("next_cursor", JSONObject.NULL).put("change_cursor", cursor)
            val filter = JSONObject().put("range", range).put("archive", "active")
            listOf("direction", "effective_currency", "category", "search", "min_amount", "max_amount")
                .forEach { filter.put(it, JSONObject.NULL) }
            return JSONObject().put("filter", filter).put("records", emptyPage("records")).put("budgets", emptyPage("budgets"))
                .put("record_count", 0).put("budget_count", 0)
                .put("budget_overview", JSONObject().put("totals", JSONArray()).put("categories", JSONArray()))
                .put("change_cursor", cursor).apply {
                    listOf("totals", "days", "categories", "budget_totals", "budget_categories", "budget_periods", "category_metadata")
                        .forEach { put(it, JSONArray()) }
                }
        }
        fun taskTitle(value: Long, index: Int) = "刷新示例 $value · " + (index + 1)
        fun sidebar(): JSONObject {
            val zone = ZoneId.systemDefault()
            val today = LocalDate.now(zone)
            val month = today.withDayOfMonth(1)
            val tasks = JSONArray()
            val progress = JSONArray()
            repeat(2) { index ->
                val id = "fixture-task-$index"
                tasks.put(JSONObject().put("item_id", id).put("kind", "task").put("title", taskTitle(cursor, index))
                    .put("task_status", "in_progress").put("body_preview", "").put("notes_preview", "")
                    .put("task_has_children", true).put("effectively_archived", false).put("updated_at_unix_ms", 0)
                    .put("revision", cursor + 1).apply {
                        listOf("schedule", "parent_task_id", "task_date", "completed_at_unix_ms", "archived_at_unix_ms")
                            .forEach { put(it, JSONObject.NULL) }
                    })
                progress.put(JSONObject().put("task_id", id).put("total_leaf_tasks", 3).put("completed_leaf_tasks", 1))
            }
            val truncation = JSONObject()
            mapOf("calendar" to 100, "tasks" to 20, "recurrences" to 100, "budgets" to 6).forEach { (key, limit) ->
                truncation.put(key, JSONObject().put("limit", limit).put("has_more", false))
            }
            return JSONObject().put("range", dateRange(today, today.plusDays(6), zone)).put("calendar", listResult())
                .put("tasks", listResult().put("items", tasks).put("task_progress", progress))
                .put("recurrences", recurrences())
                .put("finance", JSONObject().put("projection", financeProjection(dateRange(month, month.plusMonths(1), zone))))
                .put("change_cursor", cursor).put("truncation", truncation)
        }
        val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit = { operation, payload, reply ->
            val key = if (operation in allowed ||
                (counts.size < allowed.size + 8 && operationPattern.matches(operation))) operation else "other"
            counts[key] = count(key) + 1
            when (operation) {
                "presentation.binding" -> reply(JSONObject().put("scope_key", scope).put("workspace_id", "planning-view-fixture-workspace"), null)
                "presentation.change_snapshot" -> changes.refresh(reply)
                "presentation.sidebar" -> reply(sidebar(), null)
                "planning.calendar.list", "planning.items.list" -> reply(listResult(), null)
                "planning.recurrence.list" -> reply(recurrences(), null)
                "planning.finance.statistics" -> reply(statistics(payload.getJSONObject("range")), null)
                else -> { unexpectedCalls++; reply(null, "planning.view_probe.unexpected_operation") }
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
                ComponentWebSurface(activity, "planning", 100, invoke, { rendererFailures++ },
                    currentScope = { scope }, onPlanningActive = { changes.refresh() }).also {
                    surfaces.add(it); it.attach(activity); it.setForeground(true)
                    holder.addView(it.view, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
                }
            }
            val projection = onMain {
                ComponentWebSurface(activity, "planning", 100, invoke, { rendererFailures++ }, mode = "sidebar",
                    currentScope = { scope }, onPlanningActive = { changes.refresh() }).also {
                    surfaces.add(it); it.attach(activity); changes.current()?.let(it::planningChanged); it.setForeground(true)
                    holder.addView(it.view, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
                }
            }
            fun rowsAt(value: Long): Boolean {
                val titles = JSONArray(List(2) { taskTitle(value, it) })
                return js(projection.view, "JSON.stringify(Array.from(document.querySelectorAll('.projection-task-row strong'), " +
                    "row => row.textContent))===JSON.stringify($titles)") == true
            }
            fun checkRefresh(before: Map<String, Int>, value: Long) {
                await("projection_not_invalidated") { rowsAt(value) }
                await("page_not_invalidated") { onMain { activeReads.all { count(it) > before.getValue(it) } } }
                syncRenderers()
                val expected = before.mapValues { (operation, previous) -> previous + if (operation in activeReads) 1 else 0 }
                check(readCounts() == expected) { "planning.refresh.cursor_requeried_more_than_once" }
            }
            val editor = "document.querySelector('.planning-editor[open] textarea')"
            val draft = "'synthetic unsaved draft'"
            fun checkDraft() {
                check(js(page.view, "window.__planningDraftNode===$editor && window.__planningDraftNode.value===$draft") == true) {
                    "planning.refresh.editor_or_draft_replaced"
                }
            }
            phase = "original_views"
            await("original_views_missing") {
                onMain { activeReads.all { count(it) > 0 } } &&
                    js(page.view, "!!window.yichenComponent && !!document.querySelector('.planning-page-tabs') && " +
                        "!!document.querySelector('.planning-calendar-scroll[aria-busy=\"false\"]') && " +
                        "!document.querySelector('.planning-page-error')") == true && rowsAt(0)
            }
            phase = "original_editor"
            onMain { page.createPlanningItem() }
            await("original_editor_missing") { js(page.view, "!!$editor") == true }
            js(page.view, "(() => {const e=$editor;" +
                "Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(e,$draft);" +
                "e.dispatchEvent(new Event('input',{bubbles:true})); window.__planningDraftNode=e;return true;})()")
            await("draft_input_missing") { js(page.view, "$editor?.value===$draft") == true }
            syncRenderers()

            phase = "cursor_refresh"
            val before = readCounts()
            onMain { cursor = 1; check(changes.accept(signal())) }
            checkRefresh(before, 1)
            checkDraft()
            val settled = readCounts()
            phase = "unchanged_refresh"
            onMain {
                check(!changes.accept(signal()))
                check(!changes.accept(signal(90, "foreign-scope:1")))
                check(!changes.accept(signal().put("renderer_verified", true)))
                repeat(3) { changes.refresh() }
            }
            syncRenderers(refresh = true)
            check(readCounts() == settled && onMain { snapshots == 1 }) { "planning.refresh.unchanged_requeried" }
            report.put("planning_refresh_original_page_and_sidebar", true).put("planning_refresh_same_editor_node_and_unsaved_draft", true)
                .put("planning_refresh_duplicate_and_foreign_cursor_no_queries", true)
            screenshot("planning-refresh-original-views-scripted")

            phase = "background"
            onMain {
                foreground(false)
                cursor = 2
                check(!changes.accept(signal()))
            }
            syncRenderers()
            check(surfaces.all { js(it.view, "window.yichenPlanningForeground===false") == true })
            check(readCounts() == settled && rowsAt(1)) { "planning.refresh.background_requeried" }
            phase = "late_background_callback"
            beginDeferredForeground("deferred_snapshot_missing")
            onMain {
                foreground(false)
                heldSnapshot!!.invoke(signal(90), null); heldSnapshot = null
            }
            syncRenderers()
            check(readCounts() == settled && rowsAt(1)) { "planning.refresh.late_background_callback_accepted" }
            phase = "foreground_catchup"
            onMain {
                deferSnapshot = false
                foreground(true)
            }
            checkRefresh(settled, 2)
            checkDraft()
            report.put("planning_refresh_background_and_late_callback_rejected", true).put("planning_refresh_foreground_catchup_keeps_draft", true)

            phase = "old_scope_callback"
            onMain { foreground(false) }
            syncRenderers()
            beginDeferredForeground("scope_snapshot_missing")
            val oldQueries = readCounts()
            onMain {
                scope = "planning-view-fixture:2"
                changes.bind(scope)
                heldSnapshot!!.invoke(signal(100, "planning-view-fixture:1"), null); heldSnapshot = null
                check(changes.current() == null)
            }
            syncRenderers()
            check(readCounts() == oldQueries && rowsAt(2)) { "planning.refresh.scope_callback_leaked" }
            check(onMain { unexpectedCalls == 0 && rendererFailures == 0 }) { "planning.refresh.unexpected_bridge_or_renderer_failure" }
            report.put("planning_refresh_old_scope_callback_rejected", true).put("planning_refresh_scripted_transport_only", true)
                .put("planning_refresh_user_data_writes", 0).put("planning_refresh_model_calls", 0)
            phase = "complete"
        } finally {
            // Report operation counters and DOM shape, never payloads, text, or user data.
            runCatching {
                val diagnostic = onMain {
                    JSONObject().put("phase", phase).put("operations", JSONObject(counts))
                        .put("native_snapshot_reads", snapshots).put("unexpected_calls", unexpectedCalls).put("renderer_failures", rendererFailures)
                }
                val shape = "(() => ({bridge:!!window.yichenComponent, page:!!document.querySelector('.planning-page-tabs'), " +
                    "sidebar:!!document.querySelector('.planning-compact'), rows:document.querySelectorAll('.projection-task-row').length, " +
                    "sidebar_notice:!!document.querySelector('.sidebar-notice[role]'), editor:!!document.querySelector('.planning-editor[open]'), " +
                    "page_error:!!document.querySelector('.planning-page-error')}))()"
                surfaces.forEachIndexed { index, surface ->
                    val dom = runCatching { js(surface.view, shape, 2) }.getOrNull()
                    diagnostic.put(if (index == 0) "page" else "sidebar", dom ?: JSONObject.NULL)
                }
                report.put("planning_refresh_diagnostic", diagnostic)
            }
            onMain {
                changes.bind(null)
                surfaces.forEach { it.dispose() }
                container.removeAllViews()
                original.forEach { (view, params) -> container.addView(view, params) }
            }
        }
    }
}
