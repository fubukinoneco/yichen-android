package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Production Views and callbacks with synthetic in-memory ports, no owner, model or disk writes. */
internal object WorkbenchNavigationFixtures {
    private const val modelRef = "synthetic-beichen-model"
    private const val agentName = "合成资料核对智能体"
    private const val taskTitle = "核对计划与收支记录，不修改原始资料"
    private val taskRef = "task:" + "d".repeat(64)

    fun cases(context: Context, profile: UiDisplayProfile): List<ObjectCompositionCase> = listOf(
        navigation(context, profile),
        modelSelection(context, profile),
        settingsRevision(context, profile),
        migration(context, profile, "CHANNELS"),
        migration(context, profile, "EXECUTION"),
        migration(context, profile, "DIAGNOSTICS", "ERRORS"),
        migration(context, profile, "DIAGNOSTICS", "CATALOG"),
        migration(context, profile, "RETENTION"),
    )

    private fun navigation(context: Context, profile: UiDisplayProfile): ObjectCompositionCase {
        val h = Harness(context, profile, "navigation")
        return ObjectCompositionCase("workbench_navigation_synthetic", h.page, open = {
            h.project()
            check(h.taskReads == 1 && h.runtimeReads == 0 && h.modelReads == 0)
            check(h.page.findViewWithTag<TextView>("workbench:task-name:$taskRef").text.toString() == agentName)
            check(h.page.findViewWithTag<TextView>("workbench:task-title:$taskRef").text.toString() == taskTitle)
            check(h.page.findViewWithTag<View>("workbench:enabled") == null)
        }, afterHeader = {
            val navigation = control(h.page, "workbench:tabs") as ViewGroup
            val refresh = control(h.page, "workbench:refresh")
            val refreshParent = refresh.parent
            check(navigation.childCount == 3)
            tap(h.page, "workbench:tab:settings")
            check(h.settingsReads == 1 && h.runtimeReads == 1 && h.healthReads == 0)
            check(h.page.findViewWithTag<View>("workbench:runtime-status").isShown)
            check(h.page.findViewWithTag<View>("workbench:details:settings-advanced").visibility == View.GONE)
            check(h.page.findViewWithTag<View>("workbench:details:settings-diagnostics").visibility == View.GONE)
            h.page.findViewWithTag<EditText>("workbench:compression").setText("12000")
            tap(h.page, "workbench:tab:models")
            check(h.modelReads == 1 && h.modelText().contains(context.getString(R.string.ui_workbench_model_unselected)))
            check(h.page.findViewWithTag<View>("workbench:search").isShown)
            h.project(paused = true); h.project()
            check(h.modelReads == 1 && control(h.page, "workbench:refresh") === refresh)
            tap(h.page, "workbench:tab:settings")
            check(h.page.findViewWithTag<EditText>("workbench:compression").text.toString() == "12000")
            check(h.healthReads == 0)
            tap(h.page, "workbench:details-toggle:settings-advanced")
            tap(h.page, "workbench:details-toggle:settings-diagnostics")
            check(h.healthReads == 1 && h.errorReads == 0 && h.catalogReads == 0)
            tap(h.page, "workbench:tab:models")
            check(h.modelReads == 2)
            h.holdModelRead = true
            check(refresh.performClick() && h.modelReads == 3 && !refresh.isEnabled)
            checkNotNull(h.heldModelRead).invoke(); h.heldModelRead = null
            check(refresh.isEnabled && control(h.page, "workbench:refresh") === refresh)
            h.page.setForeground(false)
            refresh.performClick()
            check(h.modelReads == 3 && !refresh.isEnabled)
            h.page.setForeground(true)
            check(h.modelReads == 4 && refresh.isEnabled)
            check(control(h.page, "workbench:tabs") === navigation && refresh.parent === refreshParent)
            check(!h.page.handleBack())
            tap(h.page, "workbench:tab:tasks")
            check(h.page.findViewWithTag<View>("workbench:model") == null)
            check(h.page.findViewWithTag<TextView>("workbench:task-name:$taskRef").text.toString() == agentName)
            check(h.modelSaves == 0)
        }, close = h::close)
    }

    private fun modelSelection(context: Context, profile: UiDisplayProfile): ObjectCompositionCase {
        val h = Harness(context, profile, "model-selection")
        h.page.selectModels()
        return ObjectCompositionCase("workbench_model_selection_synthetic", h.page, open = {
            h.project()
            check(h.modelReads == 1 && h.taskReads == 0 && h.runtimeReads == 0)
            check(h.modelText().contains(context.getString(R.string.ui_workbench_model_unselected)))
        }, afterHeader = {
            tap(h.page, "workbench:model-choose")
            var dialog = h.modelDialog()
            check(dialog.listView.checkedItemPosition == 0 && dialog.listView.adapter.count == 2)
            check(dialog.getButton(AlertDialog.BUTTON_NEGATIVE).performClick() && h.modelSaves == 0)
            tap(h.page, "workbench:model-choose")
            dialog = h.modelDialog()
            check(dialog.listView.performItemClick(null, 1, dialog.listView.adapter.getItemId(1)))
            check(dialog.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
            check(h.modelSaves == 1 && h.modelText().contains("合成北辰渠道 · 合成模型"))
            h.catalogRevision++
            h.available = false
            h.selectionInvalidated = true
            tap(h.page, "workbench:refresh")
            check(h.modelText().contains(context.getString(R.string.ui_workbench_model_invalid)))
            check(descendants(h.page).filterIsInstance<TextView>().any {
                it.text.toString() == context.getString(R.string.ui_workbench_model_empty)
            })
            tap(h.page, "workbench:model-choose")
            dialog = h.modelDialog()
            check(dialog.listView.adapter.count == 1)
            dialog.dismiss()
            h.catalogRevision++
            h.available = true
            tap(h.page, "workbench:refresh")
            check(h.modelText().contains(context.getString(R.string.ui_workbench_model_invalid)))
            tap(h.page, "workbench:model-choose")
            dialog = h.modelDialog()
            check(dialog.listView.checkedItemPosition == -1)
            check(dialog.listView.performItemClick(null, 1, dialog.listView.adapter.getItemId(1)))
            check(dialog.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
            check(h.modelSaves == 2 && h.modelText().contains("合成北辰渠道 · 合成模型"))
            tap(h.page, "workbench:model-choose")
            dialog = h.modelDialog()
            check(dialog.listView.performItemClick(null, 0, dialog.listView.adapter.getItemId(0)))
            check(dialog.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
            check(h.modelSaves == 3 && h.selectedRef == null)
            check(h.modelText().contains(context.getString(R.string.ui_workbench_model_unselected)))
            check(h.page.findViewWithTag<View>("workbench:search").isEnabled)
        }, close = h::close)
    }

    private fun settingsRevision(context: Context, profile: UiDisplayProfile): ObjectCompositionCase {
        val h = Harness(context, profile, "settings-revision")
        return ObjectCompositionCase("workbench_settings_revision_synthetic", h.page, open = { h.project() }, afterHeader = {
            fun compression() = h.page.findViewWithTag<EditText>("workbench:compression")
            fun revision() = h.page.captureDraft().getJSONObject("baseline").getLong("revision")
            fun save() = control(h.page, "workbench:settings-save")
            fun conflict() = h.page.findViewWithTag<View>("workbench:settings-conflict")
            tap(h.page, "workbench:tab:settings")
            check(revision() == 7L && !save().isEnabled && conflict().visibility == View.GONE)
            tap(h.page, "workbench:tab:models")
            tap(h.page, "workbench:model-choose")
            val picker = h.modelDialog()
            check(picker.listView.performItemClick(null, 1, picker.listView.adapter.getItemId(1)))
            check(picker.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
            tap(h.page, "workbench:tab:settings")
            check(revision() == 8L && !save().isEnabled && conflict().visibility == View.GONE)
            compression().setText("12000")
            check(save().isEnabled)
            h.settingsRevision++
            tap(h.page, "workbench:refresh")
            check(revision() == 8L && compression().text.toString() == "12000")
            check(conflict().visibility == View.VISIBLE && !save().isEnabled)
            tap(h.page, "workbench:settings-reload")
            check(revision() == 9L && compression().text.toString() == "10000")
            check(conflict().visibility == View.GONE && !save().isEnabled)
            compression().setText("12000")
            tap(h.page, "workbench:settings-save")
            check(h.applyCalls == 1 && h.hold.unresolved(h.scope) == null && save().isEnabled)
            check(h.page.findViewWithTag<TextView>("workbench:notice").text == context.getText(R.string.ui_workbench_read_only_write))
            h.applyOutcomeUnknown = true
            tap(h.page, "workbench:settings-save")
            check(h.applyCalls == 2 && h.hold.unresolved(h.scope) != null && !save().isEnabled)
        }, close = h::close)
    }

    private fun migration(context: Context, profile: UiDisplayProfile, oldSection: String,
                          diagnostic: String = "HEALTH"): ObjectCompositionCase {
        val h = Harness(context, profile, "migration-$oldSection-$diagnostic")
        fun editing(compression: String) = JSONObject().put("revision", 5L).put("compression", compression)
            .put("reasoning", "reasoning:synthetic").put("locale", "zh-CN")
        h.page.restoreDraft(JSONObject().put("section", oldSection).put("filter", "ALL").put("diagnostic", diagnostic)
            .put("capture_window", "31000").put("baseline", editing("10000")).put("draft", editing("12000")))
        val restoredSection = if (oldSection == "CHANNELS") "MODELS" else "SETTINGS"
        check(h.page.captureDraft().getString("section") == restoredSection)
        return ObjectCompositionCase("workbench_migration_${oldSection.lowercase()}_${diagnostic.lowercase()}_synthetic", h.page, open = {
            h.project()
            val draft = h.page.captureDraft()
            check(draft.getString("section") == restoredSection && draft.getString("capture_window") == "31000")
            check(draft.getJSONObject("baseline").getLong("revision") == 5L)
            check(draft.getJSONObject("draft").getLong("revision") == 5L)
            check(draft.getJSONObject("draft").getString("compression") == "12000")
            if (restoredSection == "MODELS") {
                check(h.modelReads == 1 && h.settingsReads == 0 && h.runtimeReads == 0)
                check(h.modelText().contains(context.getString(R.string.ui_workbench_model_unselected)))
            } else {
                check(h.page.findViewWithTag<EditText>("workbench:compression").text.toString() == "12000")
                check(h.page.findViewWithTag<View>("workbench:runtime-status").isShown)
                check(h.settingsReads == 1 && h.runtimeReads == 1 && h.modelReads == 0)
                check(h.page.findViewWithTag<View>("workbench:details:settings-diagnostics").visibility ==
                    if (oldSection == "DIAGNOSTICS") View.VISIBLE else View.GONE)
                check(h.page.findViewWithTag<View>("workbench:details:settings-retention").visibility ==
                    if (oldSection == "RETENTION") View.VISIBLE else View.GONE)
                check(h.healthReads == if (oldSection == "RETENTION") 1 else 0)
                check(h.errorReads == if (oldSection == "DIAGNOSTICS" && diagnostic == "ERRORS") 1 else 0)
                check(h.catalogReads == if (oldSection == "DIAGNOSTICS" && diagnostic == "CATALOG") 1 else 0)
                check(descendants(h.page).filterIsInstance<TextView>().any {
                    it.text.toString() == context.getString(R.string.ui_workbench_retention_seven_days)
                })
            }
            check(h.modelSaves == 0)
        }, afterHeader = {
            val header = control(h.page, "workbench:tabs") as ViewGroup
            check(header.childCount == 3 && control(h.page, "workbench:tab:settings").isEnabled)
            check(h.page.findViewWithTag<View>("workbench:refresh") == null)
        }, close = h::close)
    }

    private class Harness(context: Context, profile: UiDisplayProfile, name: String) {
        val scope = "TEST_ONLY_WORKBENCH_NAVIGATION_SYNTHETIC_$name"
        var taskReads = 0
        var settingsReads = 0
        var runtimeReads = 0
        var healthReads = 0
        var errorReads = 0
        var catalogReads = 0
        var modelReads = 0
        var modelSaves = 0
        var settingsRevision = 7L
        var applyCalls = 0
        var applyOutcomeUnknown = false
        val hold = WorkbenchMutationHold()
        var holdModelRead = false
        var heldModelRead: (() -> Unit)? = null
        var catalogRevision = 7L
        var available = true
        var selectionInvalidated = false
        var selectedRef: String? = null
        val page = WorkbenchPage(context, profile, invoke@{ operation, payload, reply ->
            if (operation == "model.options") {
                check(payload.length() == 0)
                modelReads++
                val complete = { reply(modelSnapshot(), null) }
                if (holdModelRead) { holdModelRead = false; heldModelRead = complete } else complete()
                return@invoke
            }
            val result = if (operation == "model.select") {
                check(payload.keys().asSequence().toSet() == setOf("expected_catalog_revision", "model_option_ref"))
                check(payload.getLong("expected_catalog_revision") == catalogRevision)
                selectedRef = if (payload.isNull("model_option_ref")) null else payload.getString("model_option_ref")
                check(selectedRef == null || available && selectedRef == modelRef)
                selectionInvalidated = false
                modelSaves++
                settingsRevision++
                modelSnapshot().put("saved", true)
            } else if (operation == "runtime.snapshot") {
                runtimeReads++
                JSONObject().put("enabled", false).put("revision", 2L).put("phase", "configuration_error")
                    .put("reason_code", "mobile.channels.workbench_parent_binding_required")
                    .put("accepting_new_tasks", false).put("cancellation_pending", false).put("cleanup_unknown", false)
            } else {
                check(operation == "control.invoke") { "synthetic_workbench_operation_forbidden:$operation" }
                val command = payload.getString("operation")
                if (command == "llm.control.apply") {
                    check(payload.getLong("expected_settings_revision") == settingsRevision)
                    applyCalls++
                    reply(JSONObject().put("_host_error", JSONObject().put("code", "mobile.workbench.local_view_read_only")
                        .put("outcome_unknown", applyOutcomeUnknown)), null)
                    return@invoke
                }
                JSONObject().put("schema_version", "2.0").put("operation", "$command.result").put("error", JSONObject.NULL).apply {
                    when (command) {
                        "llm.control.observation.task.list" -> {
                            taskReads++; put("tasks", JSONArray().put(task())).put("next_cursor", JSONObject.NULL)
                        }
                        "llm.control.snapshot" -> {
                            settingsReads++
                            put("settings", JSONObject().put("settings_revision", settingsRevision).put("compression_target_tokens", 10000)
                                .put("agent_name_display_locale", "zh-CN").put("active_main_slots", 1).put("child_slots_per_main", 0))
                            put("model_settings", JSONObject().put("default_reasoning_option_ref", "reasoning:synthetic"))
                        }
                        "llm.control.diagnostics" -> when (payload.getString("view")) {
                            "health" -> { healthReads++; put("view", "health").put("health", health()) }
                            "error-summary" -> { errorReads++; put("view", "error-summary").put("errors", JSONArray()) }
                            else -> error("synthetic_diagnostics_view_forbidden")
                        }
                        "llm.control.catalog" -> {
                            catalogReads++; put("catalog_revision", 1L).put("settings_revision", 7L).put("commands", JSONArray())
                        }
                        else -> error("synthetic_workbench_command_forbidden:$command")
                    }
                }
            }
            reply(result, null)
        }, { scope }, { true }, {}, {}, hold)

        fun project(paused: Boolean = false) = page.project(scope, true, false,
            JSONObject().put("state", "synthetic observation"), null, paused, null)

        fun close() {
            val reads = modelReads
            page.release(); page.setForeground(true)
            check(modelReads == reads)
        }

        fun modelText() = page.findViewWithTag<TextView>("workbench:model").text.toString()

        fun modelDialog() = WorkbenchPage::class.java.getDeclaredField("activeDialog")
            .apply { isAccessible = true }.get(page) as AlertDialog

        private fun modelSnapshot() = JSONObject().put("catalog_revision", catalogRevision).put("selection_revision", modelSaves)
            .put("model_option_ref", selectedRef ?: JSONObject.NULL)
            .put("selection_state", when {
                selectedRef == null -> "unselected"
                available && !selectionInvalidated -> "available"
                else -> "invalid"
            })
            .put("model_options", JSONArray().apply {
                if (available) put(JSONObject().put("model_option_ref", modelRef).put("available", true)
                    .put("channel_display_name", "合成北辰渠道").put("model_display_name", "合成模型"))
            })
    }

    private fun task() = JSONObject().put("execution_ref", taskRef).put("lifecycle_state", "active")
        .put("terminal_disposition", JSONObject.NULL).put("origin_kind", "beichen").put("updated_at_unix_ms", 1792047200000L)
        .put("display", JSONObject().put("display_name", agentName).put("display_title", taskTitle))

    private fun health() = JSONObject().put("live_tasks", 0L).put("queued_tasks", 0L).put("active_tasks", 0L)
        .put("closing_tasks", 0L).put("terminal_tasks", 1L).put("pending_terminal_reports", 0L).put("pending_cleanup_tasks", 0L)
        .put("provider_status", "synthetic-ready").put("provider_active_jobs", 0).put("provider_max_active_jobs", 1)
        .put("observed_at_unix_ms", 1792047200000L)

    private fun tap(page: View, tag: String) { check(control(page, tag).performClick()) { "synthetic_control_not_clickable:$tag" } }

    private fun control(page: View, tag: String): View = descendants(page.rootView).filter { it.tag == tag }.toList().let {
        check(it.size == 1) { "synthetic_control_not_unique:$tag:${it.size}" }; it.single()
    }

    private fun descendants(view: View): Sequence<View> = sequence {
        yield(view)
        if (view is ViewGroup) for (index in 0 until view.childCount) yieldAll(descendants(view.getChildAt(index)))
    }
}
