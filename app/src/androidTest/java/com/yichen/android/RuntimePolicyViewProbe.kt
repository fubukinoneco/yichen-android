package com.yichen.android

import android.app.AlertDialog
import android.app.Instrumentation
import android.graphics.Color
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Switch
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Actual Views, explicitly synthetic policy transport; never user settings mutation. */
internal object RuntimePolicyViewProbe {
    fun verifyCheckpoint(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }; return result.get()
        }
        var scope = "SYNTHETIC_CHECKPOINT_POLICY_A"
        var revision = 4L
        var updates = 0
        var held: (() -> Unit)? = null
        fun create(percent: Int) = RuntimePolicyPage(activity, UiDisplayProfile.resolve(percent), { operation, payload, reply ->
            if (operation == "snapshot") reply(snapshot(revision, false), null) else {
                check(operation == "update"); updates++
                val expected = payload.getLong("expected_revision"); check(expected == 4L); revision++
                val result = JSONObject().put("receipt", JSONObject().put("accepted", true)
                    .put("expected_revision", expected).put("actual_revision", revision)).put("settings", snapshot(revision, true))
                held = { reply(result, null) }
            }
        }, { scope })
        lateinit var page: RuntimePolicyPage
        val parent = main { activity.window.decorView as ViewGroup }
        val overlay = main { ScrollView(activity).also { page = create(50); it.addView(page); parent.addView(it) } }
        fun find(key: String) = page.findViewWithTag<View>("runtime-policy:$key") ?: error("policy_checkpoint_missing:$key")
        try {
            val checkpoint = main {
                page.project(scope); page.setForeground(true)
                (find("context.max_context_tokens") as EditText).setText("9384")
                (find("conversation_debug.cot_enabled") as Switch).isChecked = true
                check(find("save").isEnabled && find("save").performClick())
                page.checkpoint()!!.also { check(it.getBoolean("unknown") && it.getLong("revision") == 4L) }
            }
            main {
                overlay.removeView(page)
                page = create(150); overlay.addView(page); page.project(scope, checkpoint); page.setForeground(true)
                held!!.invoke(); held = null
                check((find("context.max_context_tokens") as EditText).text.toString() == "9384")
                check((find("conversation_debug.cot_enabled") as Switch).isChecked)
                check(!find("save").isEnabled && updates == 1)
                check(page.checkpoint()!!.getLong("revision") == 4L && page.checkpoint()!!.getBoolean("unknown"))
                check(find("refresh").performClick())
                val shown = RuntimePolicyPage::class.java.getDeclaredField("dialog").apply { isAccessible = true }.get(page) as AlertDialog
                check(shown.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
            }
            // AlertDialog dispatches its confirmation callback through the main queue.
            instrumentation.waitForIdleSync()
            main {
                check(find("save").isEnabled && page.checkpoint()!!.getLong("revision") == 5L && updates == 1)
                scope = "SYNTHETIC_CHECKPOINT_POLICY_B"; page.project(scope, checkpoint); page.setForeground(true)
                check((find("context.max_context_tokens") as EditText).text.toString() == "16384")
                check(!page.checkpoint()!!.getBoolean("unknown") && updates == 1)
            }
            report.put("policy_checkpoint_actual_views_original_cas_unknown_explicit_reload_and_scope", true)
                .put("policy_checkpoint_transport", "synthetic_one_held_update_no_settings_write_no_model")
        } finally { main { page.release(); parent.removeView(overlay) } }
    }

    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject,
               screenshot: (String) -> Unit) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }; return result.get()
        }
        var scope = "SYNTHETIC_POLICY_SCOPE_A"
        var defer = false
        var malformedSnapshot = false
        var revision = 4L
        var cotEnabled = false
        val requests = mutableListOf<Pair<String, JSONObject>>()
        val replies = mutableListOf<Pair<(JSONObject?, String?) -> Unit, JSONObject>>()
        lateinit var page: RuntimePolicyPage
        lateinit var overlay: ScrollView
        fun find(key: String) = page.findViewWithTag<View>("runtime-policy:$key") ?: error("policy_view_missing:$key")
        fun click(key: String) { main { check(find(key).isEnabled); check(find(key).performClick()) }; instrumentation.waitForIdleSync() }
        fun count() = requests.count { it.first == "update" }
        fun deliver() { main { val values = replies.toList(); replies.clear(); values.forEach { it.first(it.second, null) } } }
        fun confirmRead() {
            click("refresh")
            main {
                val field = RuntimePolicyPage::class.java.getDeclaredField("dialog").apply { isAccessible = true }
                val dialog = field.get(page) as AlertDialog
                check(dialog.getButton(AlertDialog.BUTTON_POSITIVE).performClick())
            }
        }
        val parent = main { activity.window.decorView as ViewGroup }
        main {
            page = RuntimePolicyPage(activity, UiDisplayProfile.resolve(100), { operation, payload, reply ->
                requests.add(operation to JSONObject(payload.toString()))
                val response = if (operation == "snapshot") snapshot(revision, cotEnabled).apply {
                    if (malformedSnapshot) getJSONObject("context_limits").put("max_context_tokens", true)
                } else {
                    check(operation == "update")
                    check(payload.getLong("expected_revision") == revision)
                    check(payload.getJSONObject("soft_budget").getJSONObject("initial").length() == 8)
                    check(payload.getJSONObject("conversation_debug").get("cot_enabled") is Boolean)
                    cotEnabled = payload.getJSONObject("conversation_debug").getBoolean("cot_enabled")
                    revision++
                    JSONObject().put("receipt", JSONObject().put("accepted", true)
                        .put("expected_revision", revision - 1).put("actual_revision", revision))
                        .put("settings", snapshot(revision, cotEnabled))
                }
                if (defer) replies.add(reply to response) else reply(response, null)
            }, { scope })
            overlay = ScrollView(activity).apply {
                setBackgroundColor(Color.WHITE); setPadding(24, 72, 24, 32)
                addView(page, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            }
            parent.addView(overlay, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            page.project(scope); page.setForeground(true)
        }
        try {
            check(requests.size == 1 && requests[0].first == "snapshot")
            click("section:${R.string.ui_policy_context}")
            val field = main { find("context.max_context_tokens") as EditText }
            main { field.setText("12345") }
            main { (find("conversation_debug.cot_enabled") as Switch).apply { check(!isChecked); isChecked = true } }
            screenshot("runtime-policy-original-fields-scripted")
            defer = true; click("save")
            val first = requests.last().second
            check(first.getJSONObject("context_limits").getLong("max_context_tokens") == 12345L)
            check(first.getJSONObject("conversation_debug").getBoolean("cot_enabled"))
            main { check(!find("save").isEnabled); find("save").performClick() }
            check(count() == 1)
            deliver()
            main { check(find("save").isEnabled); check((find("conversation_debug.cot_enabled") as Switch).isChecked) }
            report.put("policy_view_single_cas_inflight", true)
            report.put("policy_view_cot_boolean_same_cas", true)

            defer = false
            main { (find("hard.tool_calls") as EditText).setText("") }
            click("save")
            check(!requests.last().second.getJSONObject("emergency_boundaries").getJSONObject("default_hard_limits").has("tool_calls"))
            check(count() == 2)
            report.put("policy_view_optional_unset_not_zero", true)

            val draft = main { (find("context.max_context_tokens") as EditText).apply { setText("9384") } }
            malformedSnapshot = true
            confirmRead()
            main { check(find("context.max_context_tokens") === draft && draft.text.toString() == "9384") }
            malformedSnapshot = false
            report.put("policy_view_malformed_snapshot_preserves_draft", true)

            defer = true; click("save")
            main { page.setForeground(false) }; deliver()
            main { page.setForeground(true); check(!find("save").isEnabled) }
            val beforeRead = count()
            confirmRead(); deliver()
            main { check(find("save").isEnabled) }
            check(count() == beforeRead)
            report.put("policy_view_unknown_background_no_automatic_rewrite", true)

            main { (find("context.max_context_tokens") as EditText).setText("8765") }
            confirmRead()
            main { scope = "SYNTHETIC_POLICY_SCOPE_B"; page.project(scope); page.setForeground(true) }
            check(replies.size == 2)
            val old = replies.removeAt(0)
            main { old.first(old.second, null) }
            main { check(!find("save").isEnabled) }
            deliver()
            main { check(find("save").isEnabled) }
            report.put("policy_view_old_scope_read_rejected", true)

            click("refresh")
            main { page.release() }; deliver()
            main { check(!find("save").isEnabled) }
            report.put("policy_view_release_late_result_rejected", true)
            report.put("policy_view_transport", "explicit_synthetic_no_business_writes_no_model")
        } finally {
            main { page.release(); parent.removeView(overlay) }
        }
    }

    private fun snapshot(revision: Long, cotEnabled: Boolean): JSONObject {
        val dimensions = listOf("model_invocations", "model_input_tokens", "model_output_tokens", "tool_calls",
            "tool_active_milliseconds", "active_milliseconds", "retries", "proactive_contacts")
        fun budget() = JSONObject().apply { dimensions.forEach { put(it, 3) } }
        return JSONObject().put("revision", revision)
            .put("conversation_debug", JSONObject().put("cot_enabled", cotEnabled))
            .put("context_limits", JSONObject().put("max_context_tokens", 16384).put("reserved_output_tokens", 1024)
                .put("max_transcript_bytes", 32768).put("compaction_target_ratio", .7))
            .put("soft_budget", JSONObject().put("initial", budget()).put("renewal", budget()).put("no_progress_review_windows", 2))
            .put("emergency_boundaries", JSONObject().put("max_active_seconds", 120)
                .put("interaction_timeout_seconds", 120).put("max_consecutive_failed_tool_batches", 3)
                .put("crash_loop_fuse_count", 3).put("default_hard_limits", JSONObject().put("tool_calls", 8))
                .put("default_wait_review_milliseconds", JSONObject.NULL))
    }
}
