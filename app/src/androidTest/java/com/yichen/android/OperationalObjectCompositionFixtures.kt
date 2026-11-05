package com.yichen.android

import android.content.Context
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Real page classes, literal read ports, no registered identity, model, network or storage. */
internal object OperationalObjectCompositionFixtures {
    private const val channelId = "composition-channel"
    private const val channelName = "日常交流与长文资料整理的模型渠道"
    private const val taskTitle = "整理本周个人日程并核对不同分类的收支变化，生成可阅读的汇总"
    private const val resultSummary = "已核对本周日程与三类收支记录。周三有两项时间重叠，需要由用户决定调整哪一项；尚未修改任何计划或账目。"
    private val dimensions = listOf("model_invocations", "model_input_tokens", "model_output_tokens",
        "tool_calls", "tool_active_milliseconds", "active_milliseconds", "retries", "proactive_contacts")

    fun cases(context: Context, profile: UiDisplayProfile): List<ObjectCompositionCase> = listOf(
        channels(context, profile, "channels_empty", empty = true),
        channels(context, profile, "channels_catalog", empty = false),
        channels(context, profile, "channels_edit_draft", empty = false, edit = true),
        policy(context, profile, expanded = false),
        policy(context, profile, expanded = true),
        workbench(context, profile, "workbench_empty", empty = true),
        workbench(context, profile, "workbench_tasks", empty = false),
        workbench(context, profile, "workbench_result", empty = false, details = true),
    ) + WorkbenchNavigationFixtures.cases(context, profile)

    private fun channels(context: Context, profile: UiDisplayProfile, name: String,
                         empty: Boolean, edit: Boolean = false): ObjectCompositionCase {
        val rows = JSONArray()
        if (!empty) {
            rows.put(channel(channelId, channelName, "openai", available = true))
            rows.put(channel("composition-local", "本机离线资料辅助渠道", "ollama", reason = "channel_disabled"))
            rows.put(channel("composition-key", "语音与多模态辅助服务", "volcengine", reason = "credential_required"))
        }
        val snapshot = JSONObject().put("owner", "beichen").put("configuration_owner", "beichen")
            .put("catalog_revision", 7L).put("vault_available", true).put("publication_pending", false)
            .put("published_catalog_revision", 7L).put("publication_error", JSONObject.NULL)
            .put("channels", rows).put("model_permissions", JSONObject().put("local_allowed", true).put("nonlocal_allowed", true))
            .put("bindings", JSONObject().put("beichen", JSONObject().apply {
                if (!empty) put("primary_chat", JSONObject().put("channel_id", channelId).put("model_id", "daily-model"))
            }))
        var reads = 0
        var holdNextRead = false
        var heldRead: (() -> Unit)? = null
        var originalRefresh: View? = null
        val page = SharedChannelsPage(context, profile, { operation, _, reply ->
            check(operation == "catalog.snapshot") { "composition_channels_write_forbidden:$operation" }
            reads++
            val complete = { reply(JSONObject(snapshot.toString()), null) }
            if (holdNextRead) { holdNextRead = false; heldRead = complete } else complete()
        }, { false })
        return ObjectCompositionCase(name, page, open = {
            check(reads == 1)
            val status = page.findViewWithTag<TextView>("channels:status")
            check(status.text.toString() == context.getString(R.string.ui_channel_configuration_applied, ""))
            check(page.findViewWithTag<View>("channels:new") != null)
            if (empty) {
                check(descendants(page).filterIsInstance<TextView>().any { it.text.toString() == "暂无渠道" })
                check(page.findViewWithTag<View>("channels:item:$channelId") == null)
            } else {
                check(page.findViewWithTag<View>("channels:item:$channelId") != null)
                check(descendants(page).filterIsInstance<TextView>().any { it.text.toString() == channelName })
                check(descendants(page).filterIsInstance<TextView>().any { it.text.toString() == "需要密钥" })
            }
            if (edit) {
                check(page.findViewWithTag<View>("channels:item:$channelId").performClick())
                page.findViewWithTag<EditText>("channels:id").setText("未保存的日常与工作资料模型渠道")
                page.findViewWithTag<EditText>("channels:endpoint").setText("https://fixture.invalid/v1/unsaved")
                val draft = checkNotNull(page.captureDraft())
                check(draft.getLong("base_revision") == 7L)
                check(draft.getJSONObject("form").getString("base_url").endsWith("/unsaved"))
                check(!draft.toString().contains("credential_value"))
                check(page.findViewWithTag<View>("channels:model:0") != null)
                check(page.findViewWithTag<View>("channels:save").isEnabled)
                check(page.findViewWithTag<View>("channels:save-feedback").visibility == View.GONE)
            }
            originalRefresh = page.findViewWithTag<View>("channels:refresh")
        }, close = page::release, afterHeader = {
            val refresh = headerControl(page, "channels:refresh")
            check(refresh === originalRefresh && refresh.isEnabled)
            val parent = refresh.parent
            holdNextRead = true
            check(refresh.performClick() && !refresh.isEnabled && reads == 2)
            checkNotNull(heldRead).invoke(); heldRead = null
            check(headerControl(page, "channels:refresh") === refresh && refresh.parent === parent && refresh.isEnabled)
            if (edit) check(checkNotNull(page.captureDraft()).getJSONObject("form").getString("base_url").endsWith("/unsaved"))
        })
    }

    private fun channel(id: String, name: String, adapter: String, available: Boolean = false,
                        reason: String? = null): JSONObject = JSONObject()
        .put("channel", JSONObject().put("channel_id", id).put("provider_id", adapter).put("adapter", adapter)
            .put("base_url", "https://fixture.invalid/v1").put("channel_role", "chat")
            .put("auth_kind", if (adapter == "ollama") "none" else "bearer").put("enabled", available)
            .put("options", JSONObject().put("android_display_name", name)).put("models", JSONArray().put(JSONObject()
                .put("model_id", "daily-model").put("provider_model", "日常推理模型 · 长名称界面样本")
                .put("operations", JSONArray().put("chat")).put("capabilities", JSONArray().put("tool_calling"))
                .put("default_parameters", JSONObject()))))
        .put("available", available).put("unavailable_reason", reason ?: JSONObject.NULL)
        .put("credential", JSONObject().put("generation", 1L).put("credential_present", available)
            .put("remembered", available).put("restore_error", JSONObject.NULL))

    private fun policy(context: Context, profile: UiDisplayProfile, expanded: Boolean): ObjectCompositionCase {
        val scope = "TEST_ONLY_COMPOSITION_POLICY"
        var reads = 0
        var holdNextRead = false
        var heldRead: (() -> Unit)? = null
        var originalRefresh: View? = null
        val page = RuntimePolicyPage(context, profile, { operation, _, reply ->
            check(operation == "snapshot") { "composition_policy_write_forbidden:$operation" }
            reads++
            val complete = { reply(policySnapshot(), null) }
            if (holdNextRead) { holdNextRead = false; heldRead = complete } else complete()
        }, { scope })
        return ObjectCompositionCase(if (expanded) "runtime_budget_draft" else "runtime_summaries", page, open = {
            page.project(scope); page.setForeground(true)
            check(reads == 1)
            check(page.findViewWithTag<EditText>("runtime-policy:context.max_context_tokens").text.toString() == "131072")
            check(page.findViewWithTag<TextView>("runtime-policy:summary:${R.string.ui_policy_context}").text.toString().contains("131072"))
            check(page.findViewWithTag<TextView>("runtime-policy:status").text.toString() == "已读取当前参数")
            if (expanded) {
                check(page.findViewWithTag<View>("runtime-policy:section:${R.string.ui_policy_budget}").performClick())
                page.findViewWithTag<EditText>("runtime-policy:initial.model_invocations").setText("18")
                page.findViewWithTag<EditText>("runtime-policy:hard.tool_calls").setText("")
                val draft = checkNotNull(page.checkpoint())
                check(draft.getBoolean("dirty") && !draft.getBoolean("unknown"))
                check(draft.getJSONObject("fields").getString("initial.model_invocations") == "18")
                check(draft.getJSONObject("fields").getString("hard.tool_calls").isEmpty())
                check(page.findViewWithTag<View>("runtime-policy:budget:model_invocations").isShown)
                check(page.findViewWithTag<TextView>("runtime-policy:summary:${R.string.ui_policy_budget}").text.toString().contains("18"))
            }
            originalRefresh = page.findViewWithTag<View>("runtime-policy:refresh")
        }, close = page::release, afterHeader = {
            val refresh = headerControl(page, "runtime-policy:refresh")
            check(refresh === originalRefresh && refresh.isEnabled)
            val parent = refresh.parent
            if (!expanded) {
                holdNextRead = true
                check(refresh.performClick() && !refresh.isEnabled && reads == 2)
                checkNotNull(heldRead).invoke(); heldRead = null
                check(page.findViewWithTag<TextView>("runtime-policy:status").visibility == View.GONE)
            } else {
                check(reads == 1 && checkNotNull(page.checkpoint()).getBoolean("dirty"))
                check(page.findViewWithTag<EditText>("runtime-policy:initial.model_invocations").text.toString() == "18")
            }
            check(headerControl(page, "runtime-policy:refresh") === refresh && refresh.parent === parent && refresh.isEnabled)
        })
    }

    private fun policySnapshot(): JSONObject {
        fun budget(base: Long) = JSONObject().apply { dimensions.forEachIndexed { index, key -> put(key, base * (index + 1)) } }
        return JSONObject().put("revision", 4L)
            .put("context_limits", JSONObject().put("max_context_tokens", 131072).put("reserved_output_tokens", 8192)
                .put("max_transcript_bytes", 1048576).put("compaction_target_ratio", .7))
            .put("soft_budget", JSONObject().put("initial", budget(12)).put("renewal", budget(6)).put("no_progress_review_windows", 3))
            .put("emergency_boundaries", JSONObject().put("default_hard_limits", budget(64))
                .put("max_active_seconds", 1800.0).put("interaction_timeout_seconds", 120.0)
                .put("max_consecutive_failed_tool_batches", 6).put("crash_loop_fuse_count", 3)
                .put("default_wait_review_milliseconds", JSONObject.NULL))
            .put("conversation_debug", JSONObject().put("cot_enabled", false))
    }

    private fun workbench(context: Context, profile: UiDisplayProfile, name: String,
                          empty: Boolean, details: Boolean = false): ObjectCompositionCase {
        val scope = "TEST_ONLY_COMPOSITION_$name"
        val rows = if (empty) emptyList() else listOf(task('a', "active"), task('b', "waiting_for_beichen"), task('c', "terminal"))
        val detailTask = task('a', "terminal")
        var holdNextRead = false
        var heldRead: (() -> Unit)? = null
        var originalRefresh: View? = null
        var originalNavigation: View? = null
        var runtimeReads = 0
        var hostRefreshes = 0
        val page = WorkbenchPage(context, profile, { operation, payload, reply ->
            if (operation == "runtime.snapshot") {
                runtimeReads++
                reply(JSONObject().put("enabled", true).put("revision", 2L).put("phase", "enabled")
                    .put("accepting_new_tasks", true).put("cancellation_pending", false).put("cleanup_unknown", false), null)
            }
            else {
                check(operation == "control.invoke") { "composition_workbench_write_forbidden:$operation" }
                val command = payload.getString("operation")
                val result = JSONObject().put("schema_version", "2.0").put("operation", "$command.result")
                when (command) {
                    "llm.control.observation.task.list" -> result.put("tasks", JSONArray(rows)).put("next_cursor", JSONObject.NULL)
                    "llm.control.observation.task.get" -> {
                        check(details && payload.getString("execution_ref") == detailTask.getString("execution_ref"))
                        result.put("execution_ref", detailTask.getString("execution_ref")).put("disposition", "found").put("task", detailTask)
                            .put("delivery", JSONObject().put("result_summary", resultSummary).put("state", "accepted")
                                .put("result_summary_truncated", false).put("acknowledged_at_unix_ms", 1792047600000L))
                            .put("observation", JSONObject().put("phase", "terminal").put("generation", 2)
                                .put("cancel_requested", false).put("emergency_fused", false).put("consultation_open", false)
                                .put("child_assignments", 0).put("child_results", 0).put("cleanup_state", "complete"))
                    }
                    "llm.control.observation.task.transcript" -> result.put("execution_ref", detailTask.getString("execution_ref"))
                        .put("reset_required", false).put("history_state", "完整保留").put("next_cursor", JSONObject.NULL)
                        .put("events", JSONArray().put(JSONObject().put("sequence", 1L).put("status", "completed")
                            .put("occurred_at_unix_ms", 1792047500000L).put("summary", "已形成汇总，未进行任何修改操作。")
                            .put("summary_truncated", false)))
                    else -> error("composition_workbench_write_forbidden:$command")
                }
                val complete = { reply(result, null) }
                if (holdNextRead) { holdNextRead = false; heldRead = complete } else complete()
            }
        }, { scope }, { true }, { hostRefreshes++ }, {}, WorkbenchMutationHold())
        return ObjectCompositionCase(name, page, open = {
            page.project(scope, true, false, JSONObject().put("state", "本地任务观察")
                .put("selected_model", "日常推理模型 · 长名称界面样本").put("channel_id", "workbench-fixture-only"), null, false, null)
            check(page.findViewWithTag<View>("workbench:enabled") == null)
            check(page.findViewWithTag<ViewGroup>("workbench:tabs").childCount == 3)
            check(page.findViewWithTag<TextView>("workbench:notice").visibility == View.GONE)
            if (empty) {
                check(descendants(page).filterIsInstance<TextView>().any { it.text.toString() == context.getString(R.string.ui_workbench_no_tasks) })
            } else {
                check(page.findViewWithTag<View>("workbench:task:${rows.first().getString("execution_ref")}") != null)
                check(descendants(page).filterIsInstance<TextView>().any { it.text.toString() == taskTitle })
            }
            if (details) {
                check(page.findViewWithTag<View>("workbench:task:${detailTask.getString("execution_ref")}").performClick())
                check(page.findViewWithTag<TextView>("workbench:detail-title").text.toString() == taskTitle)
                check(page.findViewWithTag<TextView>("workbench:result-summary").text.toString() == resultSummary)
                check(page.findViewWithTag<View>("workbench:details:task-technical").visibility == View.GONE)
                check(page.findViewWithTag<TextView>("workbench:notice").visibility == View.GONE)
            }
            originalRefresh = page.findViewWithTag<View>("workbench:refresh")
            originalNavigation = page.findViewWithTag<View>("workbench:tabs")
        }, close = page::release, afterHeader = {
            val refresh = headerControl(page, "workbench:refresh")
            val navigation = headerControl(page, "workbench:tabs")
            check(refresh === originalRefresh && navigation === originalNavigation)
            val refreshParent = refresh.parent
            val navigationParent = navigation.parent
            val tasksTab = checkNotNull(navigation.findViewWithTag<View>("workbench:tab:tasks"))
            holdNextRead = true
            check(refresh.isEnabled && refresh.performClick())
            check(!refresh.isEnabled && !tasksTab.isEnabled)
            checkNotNull(heldRead).invoke(); heldRead = null
            check(refresh.isEnabled && tasksTab.isEnabled)
            check(tasksTab.performClick())
            check(headerControl(page, "workbench:refresh") === refresh && refresh.parent === refreshParent)
            check(headerControl(page, "workbench:tabs") === navigation && navigation.parent === navigationParent)
            check(navigation.findViewWithTag<View>("workbench:tab:tasks") === tasksTab)
            check(page.findViewWithTag<View>("workbench:runtime-refresh") == null && page.findViewWithTag<View>("workbench:enabled") == null)
            check(runtimeReads == 0 && hostRefreshes == 1)
            check(page.findViewWithTag<TextView>("workbench:notice").visibility == View.GONE)
        })
    }

    private fun task(key: Char, state: String): JSONObject = JSONObject()
        .put("execution_ref", "task:" + key.toString().repeat(64)).put("lifecycle_state", state)
        .put("terminal_disposition", if (state == "terminal") "completed" else JSONObject.NULL)
        .put("display", JSONObject().put("display_title", taskTitle).put("display_name", "资料核对与计划汇总智能体"))
        .put("origin_kind", "beichen").put("task_port_ref", "component:fixture-only")
        .put("created_at_unix_ms", 1792040000000L).put("updated_at_unix_ms", 1792047200000L)
        .put("finalized_at_unix_ms", if (state == "terminal") 1792047500000L else JSONObject.NULL)
        .put("artifact_count", 1).put("provenance_count", 2).put("errors", JSONArray())

    private fun descendants(view: View): Sequence<View> = sequence {
        yield(view)
        if (view is ViewGroup) for (index in 0 until view.childCount) yieldAll(descendants(view.getChildAt(index)))
    }

    private fun headerControl(page: View, tag: String): View {
        check(page.findViewWithTag<View>(tag) == null) { "composition_header_control_duplicated_in_body:$tag" }
        val matches = descendants(page.rootView).filter { it.tag == tag }.toList()
        check(matches.size == 1) { "composition_header_control_not_unique:$tag:${matches.size}" }
        val control = matches.single()
        var ancestor: View? = control
        while (ancestor != null && ancestor.tag != "settings-header:merged") ancestor = ancestor.parent as? View
        check(ancestor != null) { "composition_control_not_in_real_header:$tag" }
        return control
    }
}
