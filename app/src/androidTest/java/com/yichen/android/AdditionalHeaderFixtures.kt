package com.yichen.android

import android.content.Context
import android.graphics.Rect
import android.text.format.Formatter
import android.view.View
import android.view.ViewGroup
import android.widget.RadioButton
import android.widget.Switch
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Actual native pages with literal DTOs; no registered identity, disk scan or business writes. */
internal object AdditionalHeaderFixtures {
    private const val packageId = "fixture.readonly.library"
    private const val packageName = "个人资料查阅与长期内容核对工具包"
    private const val toolId = "$packageId.lookup"
    private const val toolName = "按已有记录查阅资料并返回对应的来源摘要"
    private const val automaticTitle = "定期检查已授权的本地提醒与资料整理任务状态"

    fun cases(context: Context, profile: UiDisplayProfile): List<ObjectCompositionCase> = listOf(
        storage(context, profile),
        sequence(context, profile),
        formalAutomatic(context, profile),
        automaticTasks(context, profile),
        automaticTasks(context, profile, expanded = true),
        automaticTasks(context, profile, board = "free"),
    )

    private fun storage(context: Context, profile: UiDisplayProfile): ObjectCompositionCase {
        var operations = 0
        val page = StorageDetailsPage(context, profile, { JSONObject() }, { operation, _, _ ->
            operations++; error("header_storage_transport_forbidden:$operation")
        })
        val refresh = checkNotNull(page.findViewWithTag<View>("storage:refresh"))
        val snapshot = MobileStorageStats.Snapshot(1792047600000L, 67108864L, 33554432L, 2097152L, mapOf(
            "software_copies" to MobileStorageStats.Size(12582912L, true),
            "cognition" to MobileStorageStats.Size(1048576L, true),
            "transfers" to MobileStorageStats.Size(4194304L, true),
            "microphone_temporary" to MobileStorageStats.Size(0L, true),
            "runtime_and_settings" to MobileStorageStats.Size(524288L, true),
        ))
        return ObjectCompositionCase("storage_literal_statistics", page, open = {
            // Exercise the original renderer only. Do not activate its physical statistics reader.
            setField(page, "physical", snapshot)
            setField(page, "formal", JSONObject().put("categories", JSONArray().put(JSONObject()
                .put("kind", "formal_memory").put("available", true).put("count", 42L)
                .put("payload_bytes", 4096L).put("allocated_bytes", 8192L))).put("allocation_method", "dbstat"))
            call(page, "updatePending"); call(page, "render")
            check(hasText(page, context.getString(R.string.ui_storage_installed)))
            check(hasText(page, Formatter.formatFileSize(context, 67108864L)))
            check(hasText(page, context.getString(R.string.ui_storage_table_count, 42L,
                Formatter.formatFileSize(context, 4096L))))
            check(operations == 0 && !refresh.isEnabled)
        }, close = page::release, afterHeader = {
            assertLifted(page, refresh)
        }, verify = { check(operations == 0) })
    }

    private fun sequence(context: Context, profile: UiDisplayProfile): ObjectCompositionCase {
        val scope = "TEST_ONLY_HEADER_SEQUENCE"
        var reads = 0
        val snapshot = JSONObject().put("registry", JSONObject().put("generation", 5L)
            .put("packages", JSONArray().put(JSONObject().put("package_id", packageId)
                .put("display_name", packageName).put("parent_package_id", JSONObject.NULL)
                .put("description", "集中呈现已登记的只读能力及其协议，不执行能力。")))
            .put("tools", JSONArray().put(JSONObject().put("capability_id", toolId).put("package_id", packageId)
                .put("display_name", toolName).put("llm_name", "lookup_existing_material")
                .put("description", "查阅已有内容及来源。").put("definition_hash", "d".repeat(64)))))
            .put("protocols", JSONArray())
        val page = SequencePage(context, profile, { operation, _, reply ->
            check(operation == "snapshot") { "header_sequence_write_forbidden:$operation" }
            reads++; reply(JSONObject(snapshot.toString()), null)
        }, { scope })
        val refresh = checkNotNull(page.findViewWithTag<View>("sequence:refresh"))
        return ObjectCompositionCase("sequence_catalog_loaded", page, open = {
            page.project(scope)
            check(reads == 1)
            check(page.findViewWithTag<View>("sequence:package:$packageId").performClick())
            check(hasText(page, packageName) && hasText(page, toolName))
            check(hasText(page, context.getString(R.string.ui_sequence_empty)))
        }, close = page::release, afterHeader = {
            assertLifted(page, refresh)
            check(descendants(page).filterIsInstance<TextView>().none {
                it.isShown && it.text.toString() == context.getString(R.string.ui_sequence_registry)
            })
        }, verify = { check(reads == 1 && refresh.isEnabled) })
    }

    private fun formalAutomatic(context: Context, profile: UiDisplayProfile): ObjectCompositionCase {
        val scope = "TEST_ONLY_HEADER_FORMAL_AUTOMATIC"
        var reads = 0
        val snapshot = JSONObject().put("enabled", true).put("driver_bound", true).put("revision", 7L)
            .put("timezone_name", "Asia/Shanghai").put("active_count", 0)
            .put("chains", JSONObject().apply {
                FormalMemoryUiContract.kinds.forEachIndexed { index, kind -> put(kind, index < 3) }
            })
        val page = FormalAutomaticSettingsPage(context, profile, { operation, _, reply ->
            check(operation == "automatic.status") { "header_formal_automatic_write_forbidden:$operation" }
            reads++; reply(JSONObject(snapshot.toString()), null)
        }, { scope })
        val refresh = checkNotNull(page.findViewWithTag<View>("formal-auto:refresh"))
        return ObjectCompositionCase("formal_automatic_loaded", page, open = {
            page.setForeground(true)
        }, close = page::release, afterHeader = {
            assertLifted(page, refresh)
            check(descendants(page).filterIsInstance<TextView>().none {
                it.isShown && it.text.toString() == context.getString(R.string.ui_formal_auto_title)
            })
        }, verify = {
            check(reads == 1 && refresh.isEnabled)
            check(page.findViewWithTag<Switch>("formal-auto:enabled").isChecked)
            FormalMemoryUiContract.kinds.forEachIndexed { index, kind ->
                check(page.findViewWithTag<Switch>("formal-auto:$kind").isChecked == (index < 3))
            }
            check(page.findViewWithTag<TextView>("formal-auto:state").text.toString()
                .contains(context.getString(R.string.ui_formal_auto_waiting)))
            check(hasText(page, context.getString(R.string.ui_formal_auto_calendar_zone, "Asia/Shanghai")))
        })
    }

    private fun automaticTasks(context: Context, profile: UiDisplayProfile,
        board: String = "system", expanded: Boolean = false): ObjectCompositionCase {
        val scope = "TEST_ONLY_HEADER_AUTOMATIC_TASKS_${board.uppercase()}_$expanded"
        var reads = 0
        val detailRequests = ArrayList<JSONObject>()
        val id = if (board == "system") "fixture-system-task" else "fixture-free-plan"
        val name = if (board == "system") "持久计划任务调度器" else automaticTitle
        val health = JSONObject().put("enabled", true).put("running", false).put("active_count", 0)
            .put("poll_seconds", 0.2).put("last_checked_at", "2026-10-16T09:00:00+08:00")
            .put("last_started_at", JSONObject.NULL).put("last_finished_at", JSONObject.NULL)
            .put("next_poll_at", "2026-10-16T09:00:01+08:00").put("execution_count", 3)
            .put("failure_count", 0).put("last_error", JSONObject.NULL).put("pending_count", 0)
            .put("future_extension", JSONObject().put("opaque_flag", "fixture-preserved")
                .put("opaque_array", JSONArray().put("unknown-value").put(JSONObject().put("raw_key", "raw-value"))))
            .put("raw_status", "fixture-unmapped-health")
        val primary = JSONObject().put(if (board == "system") "task_id" else "schedule_id", id).put("display_name", name)
        val items = if (board == "system") {
            primary.put("health", health)
            JSONArray().put(primary)
                .put(JSONObject().put("task_id", "fixture-system-heartbeat").put("display_name", "星核熔炉心跳检测与修复")
                    .put("status", JSONObject().put("healthy", true)))
                .put(JSONObject().put("task_id", "fixture-system-long").put("display_name", automaticTitle)
                    .put("status", "等待下次检查"))
        } else {
            primary.put("status", "active").put("next_fire_at", "2026-10-17T09:00:00+08:00")
            JSONArray().put(primary)
        }
        val snapshot = JSONObject().put("board", board).put("total", items.length()).put("page", 1).put("page_size", 20)
            .put("items", items)
            .put("free_plan_request_policy", JSONObject().put("allow_non_core_admin_requests", false))
        val page = AutomaticTasksPage(context, profile, { operation, payload, reply ->
            check(payload.getString("board") == board)
            when (operation) {
                "snapshot" -> { reads++; reply(JSONObject(snapshot.toString()), null) }
                "detail" -> {
                    detailRequests.add(JSONObject(payload.toString()))
                    val response = JSONObject().put("board", board).put("item", JSONObject(primary.toString()))
                    if (board == "free") response.put("definition", JSONObject().put("schedule_id", id))
                    reply(response, null)
                }
                else -> error("header_automatic_tasks_write_forbidden:$operation")
            }
        }, { scope })
        val refresh = checkNotNull(page.findViewWithTag<View>("automatic_tasks:refresh"))
        val navigation = checkNotNull(page.findViewWithTag<ViewGroup>("automatic_tasks:header-navigation"))
        val case = when { board == "free" -> "automatic_tasks_free_loaded"
            expanded -> "automatic_tasks_status_expanded"; else -> "automatic_tasks_loaded" }
        return ObjectCompositionCase(case, page, open = {
            page.project(scope, busy = false, restored = JSONObject().put("board", board).put("page", 1))
            page.setForeground(true)
        }, close = page::release, afterHeader = {
            assertLifted(page, refresh); assertLifted(page, navigation)
            check(!refresh.isEnabled)
            check((0 until navigation.childCount).all { !navigation.getChildAt(it).isEnabled })
        }, verify = {
            check(reads == 1 && refresh.isEnabled)
            check(hasText(page, name))
            check(navigation.visibility == View.VISIBLE)
            check((0 until navigation.childCount).all { navigation.getChildAt(it).isEnabled })
            check(navigation.findViewWithTag<RadioButton>("automatic_tasks:tab:$board").isChecked)
            assertLifted(page, refresh); assertLifted(page, navigation)
            for (index in 0 until items.length()) {
                val item = items.getJSONObject(index)
                assertAutomaticSummary(context, profile, page, board,
                    item.getString(if (board == "system") "task_id" else "schedule_id"))
            }
            val key = "automatic_tasks:item:$board:$id"
            val status = checkNotNull(page.findViewWithTag<View>("$key:status"))
            check(status.stateDescription == context.getString(R.string.ui_detail_collapsed))
            check(status.performClick())
            check(status.stateDescription == context.getString(R.string.ui_detail_expanded))
            val details = checkNotNull(page.findViewWithTag<ViewGroup>("$key:status-details"))
            if (board == "system") {
                check(health.length() == 14)
                check(hasText(status, context.getString(R.string.ui_detail_item_count, 14)))
                check(hasText(details, "fixture-unmapped-health"))
                fun openField(label: String) {
                    val field = descendants(details).filterIsInstance<TextView>().single { it.text.toString() == label }
                    check((field.parent as View).performClick())
                }
                openField("future_extension")
                check(hasText(details, "fixture-preserved"))
                openField("opaque_array")
                check(hasText(details, "unknown-value"))
                openField(context.getString(R.string.ui_detail_item_number, 2))
                check(hasText(details, "raw_key") && hasText(details, "raw-value"))
                check(hasText(page, "星核熔炉心跳检测与修复") && hasText(page, automaticTitle))
            } else {
                check(hasText(details, "active"))
                check(hasText(page.findViewWithTag<View>(key), "2026-10-17T09:00:00+08:00"))
            }
            check(status.performClick())
            check(status.stateDescription == context.getString(R.string.ui_detail_collapsed))
            for (entry in listOf("parameters", "title")) {
                check(page.findViewWithTag<View>("$key:$entry").performClick())
                check(detailRequests.last().getString("board") == board && detailRequests.last().getString("id") == id)
                check(navigation.visibility == View.GONE && !refresh.isEnabled)
                check(page.handleBack())
                check(navigation.visibility == View.VISIBLE && refresh.isEnabled)
            }
            check(reads == 1 && detailRequests.size == 2)
            check(!page.checkpoint().getBoolean("dirty") && !page.checkpoint().getBoolean("review"))
            assertLifted(page, refresh); assertLifted(page, navigation)
            if (expanded) check(page.findViewWithTag<View>("$key:status").performClick())
        })
    }

    private fun assertAutomaticSummary(context: Context, profile: UiDisplayProfile, page: View, board: String, id: String) {
        val key = "automatic_tasks:item:$board:$id"
        val entry = checkNotNull(page.findViewWithTag<ViewGroup>(key))
        check(entry.background == null) { "automatic_task_row_must_not_be_a_card" }
        val host = entry.parent as ViewGroup
        val separator = host.getChildAt(host.indexOfChild(entry) + 1)
        check(separator !is ViewGroup && separator.background != null)
        check(separator.importantForAccessibility == View.IMPORTANT_FOR_ACCESSIBILITY_NO)
        val summary = checkNotNull(page.findViewWithTag<ViewGroup>("$key:summary"))
        val title = checkNotNull(page.findViewWithTag<TextView>("$key:title"))
        val parameters = checkNotNull(page.findViewWithTag<View>("$key:parameters"))
        val status = checkNotNull(page.findViewWithTag<ViewGroup>("$key:status"))
        val details = checkNotNull(page.findViewWithTag<View>("$key:status-details"))
        check(summary.parent === entry && details.parent === entry)
        check(listOf(title, parameters, status).all { it.parent === summary })
        check(title.width > 0 && title.maxLines == Int.MAX_VALUE && title.ellipsize == null)
        fun bounds(view: View): Rect {
            val origin = IntArray(2).also(view::getLocationOnScreen)
            return Rect(origin[0], origin[1], origin[0] + view.width, origin[1] + view.height)
        }
        fun box(view: View) = bounds(view).let { "${it.left}:${it.top}:${it.right}:${it.bottom}" }
        val target = (profile.touchTarget * context.resources.displayMetrics.density).toInt()
        check(listOf(parameters, status).all { it.width >= target && it.height >= target }) {
            "fixture_automatic_target:percent=${profile.percent} target=$target parameters=${box(parameters)} status=${box(status)}"
        }
        val glyph = parameters.width - parameters.paddingLeft - parameters.paddingRight
        val glyphLimit = (profile.settingsGlyph * context.resources.displayMetrics.density + 1).toInt()
        check(glyph <= glyphLimit) {
            "fixture_automatic_glyph:percent=${profile.percent} parameters=${box(parameters)} glyph=$glyph max=$glyphLimit " +
                "padding=${parameters.paddingLeft}:${parameters.paddingRight}"
        }
        check(listOf(title, parameters, status, details).all { bounds(entry).contains(bounds(it)) })
        check(!Rect.intersects(bounds(title), bounds(parameters)) && !Rect.intersects(bounds(parameters), bounds(status)))
        if (status.childCount == 3) {
            val label = status.getChildAt(1)
            val count = status.getChildAt(2)
            check(count.left - label.right <= (profile.spacing(4) * context.resources.displayMetrics.density + 1).toInt())
        }
    }

    private fun assertLifted(page: View, control: View) {
        check(control.parent != null && control.isAttachedToWindow)
        check(descendants(page).none { it === control }) { "header_original_control_reinserted_into_body" }
    }

    private fun hasText(view: View, expected: String) = descendants(view).filterIsInstance<TextView>()
        .any { it.text.toString() == expected }

    private fun setField(target: Any, name: String, value: Any) {
        target.javaClass.getDeclaredField(name).apply { isAccessible = true }.set(target, value)
    }

    private fun call(target: Any, name: String) {
        target.javaClass.getDeclaredMethod(name).apply { isAccessible = true }.invoke(target)
    }

    private fun descendants(view: View): Sequence<View> = sequence {
        yield(view)
        if (view is ViewGroup) for (index in 0 until view.childCount) yieldAll(descendants(view.getChildAt(index)))
    }
}
