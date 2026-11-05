package com.yichen.android

import android.content.Context
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Production Views and callbacks with synthetic in-memory ports, no owner, model or disk writes. */
internal object WorkbenchNavigationFixtures {
    private const val channelId = "synthetic-workbench-channel"
    private const val modelId = "synthetic-model"
    private const val agentName = "合成资料核对智能体"
    private const val taskTitle = "核对计划与收支记录，不修改原始资料"
    private val taskRef = "task:" + "d".repeat(64)

    fun cases(context: Context, profile: UiDisplayProfile): List<ObjectCompositionCase> = listOf(
        navigation(context, profile),
        channelSave(context, profile),
        migration(context, profile, "EXECUTION"),
        migration(context, profile, "DIAGNOSTICS", "ERRORS"),
        migration(context, profile, "DIAGNOSTICS", "CATALOG"),
        migration(context, profile, "RETENTION"),
    )

    private fun navigation(context: Context, profile: UiDisplayProfile): ObjectCompositionCase {
        val h = Harness(context, profile, "navigation")
        return ObjectCompositionCase("workbench_navigation_synthetic", h.page, open = {
            h.project()
            check(h.taskReads == 1 && h.runtimeReads == 0 && h.channelReads == 0)
            check(h.page.findViewWithTag<TextView>("workbench:task-name:$taskRef").text.toString() == agentName)
            check(h.page.findViewWithTag<TextView>("workbench:task-title:$taskRef").text.toString() == taskTitle)
            check(h.page.findViewWithTag<View>("workbench:enabled") == null)
        }, afterHeader = {
            val stableParent = h.channels.parent
            val navigation = control(h.page, "workbench:tabs") as ViewGroup
            val refresh = control(h.page, "workbench:refresh")
            val channelRefresh = control(h.page, "workbench_channels:refresh")
            val refreshParent = refresh.parent
            check(navigation.childCount == 3 && !h.page.channelsSelected)
            tap(h.page, "workbench:tab:settings")
            check(h.settingsReads == 1 && h.runtimeReads == 1 && h.healthReads == 0)
            check(h.page.findViewWithTag<View>("workbench:enabled").isShown)
            check(h.page.findViewWithTag<View>("workbench:details:settings-diagnostics").visibility == View.GONE)
            h.page.findViewWithTag<EditText>("workbench:compression").setText("12000")
            tap(h.page, "workbench:tab:channels")
            check(h.page.channelsSelected && h.channelReads == 1 && h.channels.parent === stableParent)
            check(channelRefresh.visibility == View.VISIBLE && refresh.visibility == View.GONE)
            tap(h.page, "workbench_channels:item:$channelId")
            h.channels.findViewWithTag<EditText>("workbench_channels:endpoint").setText("https://synthetic.invalid/v1/draft")
            val secret = h.channels.findViewWithTag<EditText>("workbench_channels:secret")
            secret.setText("synthetic-never-submitted-secret")
            h.project(paused = true); h.project()
            check(h.channels.parent === stableParent && h.channels.isAttachedToWindow && h.channelReads == 1)
            check(secret.text.toString() == "synthetic-never-submitted-secret")
            tap(h.page, "workbench:tab:settings")
            check(secret.text.isEmpty() && h.channelReads == 1)
            check(h.page.findViewWithTag<EditText>("workbench:compression").text.toString() == "12000")
            check(h.healthReads == 0)
            tap(h.page, "workbench:details-toggle:settings-diagnostics")
            check(h.healthReads == 1 && h.errorReads == 0 && h.catalogReads == 0)
            tap(h.page, "workbench:tab:channels")
            check(h.channelReads == 2 && h.channels.parent === stableParent && h.channels.isAttachedToWindow)
            val checkpoint = checkNotNull(h.channels.captureDraft())
            check(checkpoint.getLong("base_revision") == 7L)
            check(checkpoint.getJSONObject("form").getString("base_url").endsWith("/draft"))
            check(!checkpoint.toString().contains("synthetic-never-submitted-secret"))
            check(h.channels.findViewWithTag<EditText>("workbench_channels:secret").text.isEmpty())
            h.holdChannelRead = true
            check(channelRefresh.performClick() && h.channelReads == 3 && !channelRefresh.isEnabled)
            checkNotNull(h.heldChannelRead).invoke(); h.heldChannelRead = null
            check(channelRefresh.isEnabled && control(h.page, "workbench_channels:refresh") === channelRefresh)
            h.page.setForeground(false)
            h.channels.refresh(); h.online = false; h.channels.connectionChanged()
            h.online = true; h.channels.connectionChanged()
            check(h.channelReads == 3 && !channelRefresh.isEnabled)
            h.page.setForeground(true)
            check(h.channelReads == 4 && channelRefresh.isEnabled)
            check(h.channels.parent === stableParent && control(h.page, "workbench:tabs") === navigation)
            check(refresh.parent === refreshParent && channelRefresh.parent === refreshParent)
            check(h.page.handleBack())
            check(h.channels.captureDraft() == null)
            tap(h.page, "workbench:tab:tasks")
            check(!h.page.channelsSelected && h.page.findViewWithTag<View>("workbench:enabled") == null)
            check(h.page.findViewWithTag<TextView>("workbench:task-name:$taskRef").text.toString() == agentName)
            check(h.channelSaves == 0)
        }, close = h::close)
    }

    private fun channelSave(context: Context, profile: UiDisplayProfile): ObjectCompositionCase {
        val h = Harness(context, profile, "channel-save")
        h.page.selectChannels()
        return ObjectCompositionCase("workbench_channel_save_synthetic", h.page, open = {
            h.project()
            check(h.channelReads == 1 && h.taskReads == 0 && h.runtimeReads == 0)
            tap(h.page, "workbench_channels:item:$channelId")
        }, afterHeader = {
            h.channels.findViewWithTag<EditText>("workbench_channels:endpoint").setText("https://synthetic.invalid/v1/saved")
            h.channels.findViewWithTag<EditText>("workbench_channels:secret").setText("synthetic-replacement-secret")
            tap(h.page, "workbench_channels:save")
            check(h.channelSaves == 1 && h.savedCallbacks == 1 && h.channelReads == 2)
            check(checkNotNull(h.lastChannelWrite).getLong("expected_revision") == 7L)
            check(h.channels.findViewWithTag<EditText>("workbench_channels:secret").text.isEmpty())
            check(h.channels.findViewWithTag<EditText>("workbench_channels:endpoint").text.toString().endsWith("/saved"))
            check(checkNotNull(h.channels.captureDraft()).getLong("base_revision") == 8L)
            check(h.page.channelsSelected && h.page.handleBack())
            check(h.channels.findViewWithTag<View>("workbench_channels:item:$channelId") != null)
        }, close = h::close)
    }

    private fun migration(context: Context, profile: UiDisplayProfile, oldSection: String,
                          diagnostic: String = "HEALTH"): ObjectCompositionCase {
        val h = Harness(context, profile, "migration-$oldSection-$diagnostic")
        fun editing(compression: String) = JSONObject().put("revision", 5L).put("compression", compression)
            .put("reasoning", "reasoning:synthetic").put("locale", "zh-CN")
        h.page.restoreDraft(JSONObject().put("section", oldSection).put("filter", "ALL").put("diagnostic", diagnostic)
            .put("capture_window", "31000").put("baseline", editing("10000")).put("draft", editing("12000")))
        check(h.page.captureDraft().getString("section") == "SETTINGS")
        return ObjectCompositionCase("workbench_migration_${oldSection.lowercase()}_${diagnostic.lowercase()}_synthetic", h.page, open = {
            h.project()
            val draft = h.page.captureDraft()
            check(draft.getString("section") == "SETTINGS" && draft.getString("capture_window") == "31000")
            check(draft.getJSONObject("baseline").getLong("revision") == 5L)
            check(draft.getJSONObject("draft").getLong("revision") == 5L)
            check(draft.getJSONObject("draft").getString("compression") == "12000")
            check(h.page.findViewWithTag<EditText>("workbench:compression").text.toString() == "12000")
            check(h.page.findViewWithTag<View>("workbench:enabled").isShown)
            check(h.settingsReads == 1 && h.runtimeReads == 1 && h.channelReads == 0)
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
            check(h.channelSaves == 0)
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
        var channelReads = 0
        var channelSaves = 0
        var savedCallbacks = 0
        var online = true
        var holdChannelRead = false
        var heldChannelRead: (() -> Unit)? = null
        var lastChannelWrite: JSONObject? = null
        private var channelRevision = 7L
        private var credentialGeneration = 1L
        private var channel = channelDefinition()
        val channels = SharedChannelsPage(context, profile, { operation, payload, reply ->
            when (operation) {
                "catalog.snapshot" -> {
                    channelReads++
                    val complete = { reply(channelSnapshot(), null) }
                    if (holdChannelRead) { holdChannelRead = false; heldChannelRead = complete } else complete()
                }
                "catalog.apply" -> {
                    check(payload.getString("operation") == "llm.management.providers.apply" && payload.getLong("expected_revision") == channelRevision)
                    val mutation = payload.getJSONObject("mutation")
                    check(mutation.getString("mutation_kind") == "put_channel" && mutation.getString("credential_action") == "set")
                    check(mutation.getLong("expected_credential_generation") == 1L)
                    check(mutation.getString("credential_value") == "synthetic-replacement-secret")
                    lastChannelWrite = JSONObject(payload.toString())
                    channel = JSONObject(mutation.getJSONObject("channel").toString())
                    channelRevision++; credentialGeneration++; channelSaves++
                    reply(channelSnapshot().put("saved", true), null)
                }
                else -> error("synthetic_channel_operation_forbidden:$operation")
            }
        }, { online }, { savedCallbacks++ }, MobileChannelOwner.WORKBENCH, embedded = true)
        val page = WorkbenchPage(context, profile, { operation, payload, reply ->
            val result = if (operation == "runtime.snapshot") {
                runtimeReads++
                JSONObject().put("enabled", true).put("revision", 2L).put("phase", "enabled")
                    .put("accepting_new_tasks", true).put("cancellation_pending", false).put("cleanup_unknown", false)
            } else {
                check(operation == "control.invoke") { "synthetic_workbench_operation_forbidden:$operation" }
                val command = payload.getString("operation")
                JSONObject().put("schema_version", "2.0").put("operation", "$command.result").put("error", JSONObject.NULL).apply {
                    when (command) {
                        "llm.control.observation.task.list" -> {
                            taskReads++; put("tasks", JSONArray().put(task())).put("next_cursor", JSONObject.NULL)
                        }
                        "llm.control.snapshot" -> {
                            settingsReads++
                            put("settings", JSONObject().put("settings_revision", 7L).put("compression_target_tokens", 10000)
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
        }, { scope }, { true }, {}, {}, WorkbenchMutationHold(), channels)

        fun project(paused: Boolean = false) = page.project(scope, true, false,
            JSONObject().put("state", "synthetic observation").put("selected_model", modelId).put("channel_id", channelId),
            null, paused, null)

        fun close() {
            val reads = channelReads
            page.release(); channels.refresh()
            check(channelReads == reads)
        }

        private fun channelSnapshot() = JSONObject().put("owner", "workbench").put("configuration_owner", "workbench")
            .put("catalog_revision", channelRevision).put("vault_available", true).put("publication_pending", false)
            .put("published_catalog_revision", channelRevision).put("publication_error", JSONObject.NULL)
            .put("channels", JSONArray().put(JSONObject().put("channel", JSONObject(channel.toString())).put("available", true)
                .put("unavailable_reason", JSONObject.NULL).put("credential", JSONObject().put("generation", credentialGeneration)
                    .put("credential_present", true).put("remembered", true).put("restore_error", JSONObject.NULL))))
            .put("model_permissions", JSONObject().put("local_allowed", true).put("nonlocal_allowed", true))
            .put("bindings", JSONObject().put("workbench", JSONObject().put("parent", JSONObject()
                .put("channel_id", channelId).put("model_id", modelId))))
    }

    private fun channelDefinition() = JSONObject().put("channel_id", channelId).put("provider_id", "openai")
        .put("adapter", "openai").put("base_url", "https://synthetic.invalid/v1").put("channel_role", "chat")
        .put("auth_kind", "bearer").put("enabled", true).put("options", JSONObject().put("android_display_name", "合成工作台渠道"))
        .put("models", JSONArray().put(JSONObject().put("model_id", modelId).put("provider_model", "synthetic-no-model-call")
            .put("operations", JSONArray().put("chat")).put("capabilities", JSONArray().put("tool_calling"))
            .put("default_parameters", JSONObject())))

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
