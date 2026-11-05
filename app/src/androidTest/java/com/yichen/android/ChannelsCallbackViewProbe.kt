package com.yichen.android

import android.app.AlertDialog
import android.app.Activity
import android.app.Instrumentation
import android.view.View
import android.view.ViewGroup
import android.widget.ScrollView
import android.widget.TextView
import android.widget.EditText
import android.widget.Spinner
import android.widget.Switch
import org.json.JSONArray
import org.json.JSONObject

/** Real Views and request callbacks, synthetic transport only. No channel or model calls. */
internal object ChannelsCallbackViewProbe {
    fun verify(activity: Activity, instrumentation: Instrumentation, report: JSONObject) {
        var failure: Throwable? = null
        var searchSnapshot: JSONObject? = null
        instrumentation.runOnMainSync {
            val parent = activity.window.decorView as ViewGroup
            val overlay = ScrollView(activity)
            var page: SharedChannelsPage? = null
            var workbench: WorkbenchPage? = null
            try {
                val replies = mutableListOf<(JSONObject?, String?) -> Unit>()
                val probes = mutableListOf<JSONObject>()
                var throwAfterReply = false
                fun snapshot(): JSONObject {
                    val models = JSONArray()
                    for (id in listOf("one", "two")) models.put(JSONObject().put("model_id", id)
                        .put("provider_model", id).put("operations", JSONArray().put("chat"))
                        .put("capabilities", JSONArray()).put("default_parameters", JSONObject()))
                    val channel = JSONObject().put("channel_id", "fixture").put("adapter", "openai")
                        .put("models", models)
                    return JSONObject().put("owner", "beichen").put("catalog_revision", 1)
                        .put("configuration_owner", "beichen").put("publication_pending", false)
                        .put("published_catalog_revision", JSONObject.NULL).put("publication_error", JSONObject.NULL)
                        .put("search_settings", JSONObject().put("provider", "so360_html").put("revision", 1)
                            .put("credential_configured", false))
                        .put("model_permissions", JSONObject().put("local_allowed", true).put("nonlocal_allowed", true))
                        .put("vault_available", true).put("channels", JSONArray().put(JSONObject()
                            .put("channel", channel).put("available", true)))
                        .put("bindings", JSONObject().put("beichen", JSONObject().put("primary_chat",
                            JSONObject().put("channel_id", "fixture").put("model_id", "one"))))
                }
                val actual = SharedChannelsPage(activity, UiDisplayProfile.resolve(100), { operation, payload, reply ->
                    when (operation) {
                        "catalog.snapshot" -> {
                            replies.add(reply)
                            if (throwAfterReply) { reply(snapshot(), null); error("fixture.after_completion") }
                        }
                        "model.test" -> { probes.add(JSONObject(payload.toString())); reply(null, "fixture.probe_failure") }
                        else -> error("fixture.write_forbidden:$operation")
                    }
                }, { true })
                page = actual
                overlay.addView(actual); parent.addView(overlay, ViewGroup.LayoutParams(-1, -1))
                fun refresh() = actual.findViewWithTag<View>("channels:refresh")
                fun status() = actual.findViewWithTag<TextView>("channels:status").text.toString()
                check(!refresh().isEnabled)
                replies[0](snapshot(), null)
                val completed = status()
                check(completed == activity.getString(R.string.ui_channel_configuration_on_demand)) {
                    "fixture_catalog_not_accepted:$completed"
                }
                replies[0](null, "fixture.duplicate_failure")
                check(refresh().isEnabled && status() == completed)
                refresh().performClick()
                val loading = status()
                replies[0](null, "fixture.stale_failure")
                check(!refresh().isEnabled && status() == loading)
                replies[1](snapshot(), null)
                throwAfterReply = true
                refresh().performClick()
                check(refresh().isEnabled && status() == completed)
                actual.findViewWithTag<View>("channels:model-test:fixture:one").performClick()
                check(probes.size == 1 && probes.last().getString("model_id") == "one")
                actual.findViewWithTag<View>("channels:channel-test:fixture").performClick()
                val field = SharedChannelsPage::class.java.getDeclaredField("activeDialog").apply { isAccessible = true }
                val cancelled = field.get(actual) as AlertDialog
                check(probes.size == 1)
                cancelled.getButton(AlertDialog.BUTTON_NEGATIVE).performClick()
                check(probes.size == 1)
                actual.findViewWithTag<View>("channels:channel-test:fixture").performClick()
                val selected = field.get(actual) as AlertDialog
                selected.listView.performItemClick(null, 1, 1L)
                check(probes.size == 2 && probes.last().getString("model_id") == "two")
                searchSnapshot = snapshot()
                report.put("channels_callback_real_views", JSONObject().put("duplicate_ignored", true)
                    .put("old_reply_keeps_new_pending", true).put("throw_after_reply_ignored", true)
                    .put("current_model_probe", true).put("cancel_sends_nothing", true).put("selected_model_probe", true))
                actual.release(); overlay.removeAllViews()
                val workReplies = mutableListOf<(JSONObject?, String?) -> Unit>()
                var workThrow = false
                val work = WorkbenchPage(activity, UiDisplayProfile.resolve(100), { _, _, reply ->
                    workReplies.add(reply)
                    if (workThrow) { reply(null, "fixture.first_error"); error("fixture.after_reply") }
                }, { "callback-fixture" }, { true }, {}, {}, WorkbenchMutationHold())
                workbench = work
                overlay.addView(work)
                work.project("callback-fixture", true, false, null, null, false, null)
                fun pending(): Boolean = WorkbenchPage::class.java.getDeclaredField("pending")
                    .apply { isAccessible = true }.getBoolean(work)
                fun notice(): Any? = WorkbenchPage::class.java.getDeclaredField("noticeText")
                    .apply { isAccessible = true }.get(work)
                check(workReplies.size == 1 && pending())
                workReplies[0](null, "fixture.first_error")
                val firstNotice = notice()
                workReplies[0](null, "fixture.second_error")
                check(!pending() && notice() == firstNotice)
                work.findViewWithTag<View>("workbench:refresh").performClick()
                check(workReplies.size == 2 && pending())
                val inFlightNotice = notice()
                workReplies[0](null, "fixture.old_error")
                check(pending() && notice() == inFlightNotice)
                workReplies[1](null, "fixture.first_error")
                workThrow = true
                work.findViewWithTag<View>("workbench:refresh").performClick()
                check(!pending() && notice() == firstNotice)
                report.put("workbench_callback_real_views", JSONObject().put("duplicate_ignored", true)
                    .put("old_reply_keeps_new_pending", true).put("throw_after_reply_ignored", true))
            } catch (error: Throwable) { failure = error }
            finally { page?.release(); workbench?.release(); parent.removeView(overlay) }
        }
        failure?.let { throw it }
        verifySearchCancellation(activity, instrumentation, report, checkNotNull(searchSnapshot))
        verifyOpenAIControls(activity, instrumentation, report, checkNotNull(searchSnapshot))
    }

    private fun verifyOpenAIControls(activity: Activity, instrumentation: Instrumentation,
                                    report: JSONObject, template: JSONObject) {
        fun main(action: () -> Unit) {
            var failure: Throwable? = null
            instrumentation.runOnMainSync { try { action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
        }
        val reports = JSONArray()
        for (owner in listOf(MobileChannelOwner.BEICHEN, MobileChannelOwner.WORKBENCH)) {
            var page: SharedChannelsPage? = null
            var overlay: ScrollView? = null
            var dialog: AlertDialog? = null
            var requests = 0
            val prefix = if (owner == MobileChannelOwner.BEICHEN) "channels:" else "workbench_channels:"
            val field = SharedChannelsPage::class.java.getDeclaredField("activeDialog").apply { isAccessible = true }
            val snapshot = JSONObject(template.toString()).put("owner", owner.owner)
                .put("configuration_owner", owner.owner)
            val channel = snapshot.getJSONArray("channels").getJSONObject(0).getJSONObject("channel")
            channel.put("channel_role", "chat").put("base_url", "https://example.invalid/v1")
                .put("auth_kind", "none").put("options", JSONObject().put("api_variant", "responses"))
            channel.getJSONArray("models").getJSONObject(0).put("default_parameters", JSONObject()
                .put("fixture_unknown", "preserve").put("reasoning", JSONObject().put("effort", "high").put("summary", "auto")))
            if (owner == MobileChannelOwner.WORKBENCH) snapshot.put("bindings", JSONObject().put("workbench", JSONObject()
                .put("parent", JSONObject().put("channel_id", "fixture").put("model_id", "one"))))
            try {
                main {
                    val actual = SharedChannelsPage(activity, UiDisplayProfile.resolve(100), { operation, _, reply ->
                        requests++
                        check(operation == "catalog.snapshot") { "fixture.openai_write_forbidden:$operation" }
                        reply(JSONObject(snapshot.toString()), null)
                    }, { true }, channelOwner = owner)
                    page = actual
                    overlay = ScrollView(activity).also {
                        it.addView(actual)
                        (activity.window.decorView as ViewGroup).addView(it, ViewGroup.LayoutParams(-1, -1))
                    }
                    check(actual.findViewWithTag<View>(prefix + "item:fixture").performClick())
                    val api = actual.findViewWithTag<Spinner>(prefix + "openai-api-variant")
                    check(api.isEnabled && api.selectedItem.toString() == "Responses")
                    api.setSelection(2)
                }
                instrumentation.waitForIdleSync()
                main {
                    val actual = checkNotNull(page)
                    check(actual.findViewWithTag<Spinner>(prefix + "openai-api-variant").selectedItem.toString() == "Chat Completions")
                    check(actual.findViewWithTag<View>(prefix + "model:0").performClick())
                    val visible = field.get(actual) as AlertDialog
                    dialog = visible
                    val enabled = visible.window!!.decorView.findViewWithTag<Switch>(prefix + "model-reasoning-enabled")
                    val defaults = visible.window!!.decorView.findViewWithTag<EditText>(prefix + "model-default-parameters")
                    check(enabled.isChecked && enabled.isEnabled) { "fixture.reasoning_initial_state" }
                    // CompoundButton toggles without requiring a separate OnClickListener.
                    enabled.performClick()
                    check(!enabled.isChecked) { "fixture.reasoning_toggle_off" }
                    val value = JSONObject(defaults.text.toString())
                    check(!value.getJSONObject("reasoning").has("effort"))
                    check(value.getJSONObject("reasoning").getString("summary") == "auto")
                    check(value.getString("fixture_unknown") == "preserve")
                    enabled.performClick()
                    check(enabled.isChecked) { "fixture.reasoning_toggle_on" }
                    check(JSONObject(defaults.text.toString()).getJSONObject("reasoning").has("effort"))
                    check(visible.window!!.decorView.findViewWithTag<View>(prefix + "model-advanced").performClick())
                    check(defaults.parent is View && (defaults.parent as View).visibility == View.VISIBLE)
                    check(visible.getButton(AlertDialog.BUTTON_NEGATIVE).performClick())
                }
                instrumentation.waitForIdleSync()
                main {
                    check(!checkNotNull(dialog).isShowing && requests == 1)
                    reports.put(JSONObject().put("owner", owner.owner).put("api_selection", true)
                        .put("reasoning_toggle", true).put("unknown_parameters_preserved", true)
                        .put("advanced_expansion", true).put("cancel_without_write", true))
                }
            } finally {
                main {
                    page?.release()
                    overlay?.let { (activity.window.decorView as ViewGroup).removeView(it) }
                }
            }
        }
        report.put("openai_controls_real_views", reports)
    }

    private fun verifySearchCancellation(activity: Activity, instrumentation: Instrumentation,
                                         report: JSONObject, snapshot: JSONObject) {
        fun main(action: () -> Unit) {
            var failure: Throwable? = null
            instrumentation.runOnMainSync { try { action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
        }
        var page: SharedChannelsPage? = null
        var overlay: ScrollView? = null
        var search: AlertDialog? = null
        var requests = 0
        val field = SharedChannelsPage::class.java.getDeclaredField("activeDialog").apply { isAccessible = true }
        try {
            main {
                val actual = SharedChannelsPage(activity, UiDisplayProfile.resolve(100), { operation, _, reply ->
                    requests++
                    check(operation == "catalog.snapshot") { "fixture.search_write_forbidden:$operation" }
                    reply(JSONObject(snapshot.toString()), null)
                }, { true })
                page = actual
                overlay = ScrollView(activity).also {
                    it.addView(actual)
                    (activity.window.decorView as ViewGroup).addView(it, ViewGroup.LayoutParams(-1, -1))
                }
                check(requests == 1 && actual.findViewWithTag<View>("channels:search").performClick())
                val dialog = field.get(actual) as AlertDialog
                search = dialog
                check(dialog.isShowing && dialog.listView.checkedItemPosition == 0)
                val cancel = dialog.getButton(AlertDialog.BUTTON_NEGATIVE)
                check(cancel.text.toString() == "取消" && cancel.performClick())
            }
            // AlertDialog posts button dismissal; observe it before releasing the live page.
            instrumentation.waitForIdleSync()
            main {
                check(!checkNotNull(search).isShowing && field.get(checkNotNull(page)) == null)
                check(requests == 1)
                report.getJSONObject("channels_callback_real_views").put("search_open_cancel_without_request", true)
            }
        } finally {
            main {
                page?.release()
                overlay?.let { (activity.window.decorView as ViewGroup).removeView(it) }
            }
        }
    }
}
