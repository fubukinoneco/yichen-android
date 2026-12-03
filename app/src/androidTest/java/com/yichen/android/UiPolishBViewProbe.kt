package com.yichen.android

import android.app.Instrumentation
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Actual Android controls; all transports and the Workbench hold are isolated fixtures. */
internal object UiPolishBViewProbe {
    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject) {
        fun <T> main(action: () -> T): T {
            var result: T? = null; var failure: Throwable? = null
            instrumentation.runOnMainSync { try { result = action() } catch (error: Throwable) { failure = error } }
            failure?.let { throw it }
            @Suppress("UNCHECKED_CAST") return result as T
        }
        val parent = main { activity.window.decorView as ViewGroup }
        val overlay = main { ScrollView(activity).apply { setBackgroundColor(Palette.background) } }
        val releases = mutableListOf<() -> Unit>()
        fun show(view: View) { overlay.removeAllViews(); overlay.addView(view) }
        try {
            main {
                parent.addView(overlay, ViewGroup.LayoutParams(-1, -1))
                val profile = UiDisplayProfile.resolve(125)
                val channel = JSONObject().put("channel_id", "fixture-channel").put("provider_id", "openai")
                    .put("adapter", "openai").put("base_url", "https://fixture.invalid/v1").put("channel_role", "chat")
                    .put("auth_kind", "bearer").put("enabled", false).put("models", JSONArray().put(JSONObject()
                        .put("model_id", "fixture-model").put("provider_model", "fixture-provider-model")
                        .put("operations", JSONArray().put("chat")).put("capabilities", JSONArray()).put("default_parameters", JSONObject())))
                var revision = 7L
                fun catalog() = JSONObject().put("owner", "beichen").put("catalog_revision", revision).put("vault_available", true)
                    .put("channels", JSONArray().put(JSONObject().put("channel", JSONObject(channel.toString()))
                        .put("available", false).put("unavailable_reason", "channel_disabled")
                        .put("credential", JSONObject().put("generation", 1).put("credential_present", false).put("remembered", false))))
                    .put("model_permissions", JSONObject().put("local_allowed", false).put("nonlocal_allowed", false))
                    .put("bindings", JSONObject().put("beichen", JSONObject()))
                var channelRead = 0
                var holdRead = false
                var heldChannel: ((JSONObject?, String?) -> Unit)? = null
                var applied: JSONObject? = null
                var channelSaved = 0
                fun newChannels() = SharedChannelsPage(activity, profile, { operation, payload, reply ->
                    when (operation) {
                        "catalog.snapshot" -> {
                            channelRead++
                            if (holdRead) heldChannel = reply
                            else if (channelRead == 1) reply(null, "fixture.first_read_failed") else reply(catalog(), null)
                        }
                        "catalog.apply" -> { applied = JSONObject(payload.toString()); heldChannel = reply }
                        else -> error("ui_b.channels.unexpected_operation")
                    }
                }, { false }, { channelSaved++ }).also { releases.add(it::release) }
                var channels = newChannels(); show(channels)
                check(channels.findViewWithTag<View>("channels:refresh").isEnabled)
                channels.findViewWithTag<View>("channels:refresh").performClick()
                channels.findViewWithTag<View>("channels:item:fixture-channel").performClick()
                channels.findViewWithTag<EditText>("channels:endpoint").setText("https://fixture.invalid/unsaved")
                channels.findViewWithTag<EditText>("channels:secret").setText("synthetic-secret-never-checkpointed")
                val saved = checkNotNull(channels.captureDraft())
                check(!saved.toString().contains("synthetic-secret") && !saved.toString().contains("credential_value"))
                channels.release(); holdRead = true
                channels = newChannels(); channels.restoreDraft(saved)
                val retainedBeforeRead = checkNotNull(channels.captureDraft())
                check(retainedBeforeRead.getJSONObject("form").getString("base_url").endsWith("/unsaved"))
                channels.release()
                channels = newChannels(); channels.restoreDraft(retainedBeforeRead); show(channels)
                revision = 8; heldChannel!!.invoke(catalog(), null); heldChannel = null; holdRead = false
                val endpoint = channels.findViewWithTag<EditText>("channels:endpoint")
                check(endpoint.text.toString().endsWith("/unsaved"))
                check(channels.findViewWithTag<EditText>("channels:secret").text.isEmpty())
                val spinner = channels.findViewWithTag<Spinner>("channels:adapter")
                val dropdown = spinner.adapter.getDropDownView(0, null, channels) as TextView
                check(dropdown.minHeight >= (profile.touchTarget * activity.resources.displayMetrics.density).toInt())
                check(kotlin.math.abs(dropdown.textSize - profile.font(14) * activity.resources.displayMetrics.scaledDensity) < 1f)
                channels.findViewWithTag<View>("channels:save").performClick()
                check(applied!!.getLong("expected_revision") == 7L)
                check(!endpoint.isEnabled && !spinner.isEnabled && !channels.findViewWithTag<View>("channels:refresh").isEnabled)
                heldChannel!!.invoke(null, "fixture.revision_conflict"); heldChannel = null
                check(channels.findViewWithTag<EditText>("channels:endpoint").text.toString().endsWith("/unsaved"))
                check(channels.findViewWithTag<View>("channels:refresh").isEnabled)
                channels.findViewWithTag<View>("channels:save").performClick()
                check(channels.goBack())
                check(!channels.goBack() && channels.captureDraft() == null)
                check(channels.findViewWithTag<View>("channels:new") != null)
                heldChannel!!.invoke(JSONObject(), null); heldChannel = null
                check(channelSaved == 1)
                check(channels.findViewWithTag<EditText>("channels:endpoint") == null)
                check(channels.findViewWithTag<View>("channels:refresh").isEnabled)
                channels.release()
                report.put("ui_b_channels", JSONObject().put("first_read_retry", true).put("busy_actual_disabled", true)
                    .put("twice_rebuilt_draft_before_read", true).put("secret_not_checkpointed", true).put("original_revision_not_rebased", true)
                    .put("pending_back_keeps_completion_without_reopening", true))

                var speechRead = 0; var wakeRead = 0; var deferSpeech = false
                var heldSpeech: ((JSONObject?, String?) -> Unit)? = null
                val preferences = JSONObject().put("tts_enabled", false).put("auto_play_replies", false).put("include_text_with_voice", true)
                fun newSpeech() = SpeechSettingsPage(activity, profile, { operation, _, reply ->
                    when (operation) {
                        "status" -> {
                            speechRead++
                            if (deferSpeech) heldSpeech = reply
                            else if (speechRead == 1) reply(null, "fixture.first_read_failed")
                            else reply(JSONObject().put("preferences", JSONObject(preferences.toString())), null)
                        }
                        "wake.status" -> {
                            wakeRead++
                            if (wakeRead == 1) reply(null, "fixture.first_wake_read_failed") else reply(JSONObject()
                                .put("preferences", JSONObject().put("enabled", false).put("custom_word", ""))
                                .put("owner_ready", true).put("effective_word", "fixture"), null)
                        }
                        else -> error("ui_b.speech.write_forbidden")
                    }
                }, { "ui-b-speech-fixture" }, { error("ui_b.speech.navigation_during_busy") }).also { releases.add(it::release) }
                var speech = newSpeech(); show(speech); speech.project("ui-b-speech-fixture"); speech.setForeground(true)
                check(speech.findViewWithTag<View>("speech:retry").isEnabled && speech.findViewWithTag<View>("speech:wake_retry").isEnabled)
                speech.findViewWithTag<View>("speech:retry").performClick()
                val word = speech.findViewWithTag<EditText>("speech:wake_word"); check(word.isEnabled); word.setText("未保存")
                speech.findViewWithTag<View>("speech:wake_retry").performClick()
                check(word.text.toString() == "未保存")
                val wordDraft = checkNotNull(speech.captureDraft()); speech.release()
                speech = newSpeech(); speech.restoreDraft(wordDraft)
                val retainedWord = checkNotNull(speech.captureDraft()); speech.release()
                speech = newSpeech(); speech.restoreDraft(retainedWord); show(speech)
                speech.project("ui-b-speech-fixture"); speech.setForeground(true)
                check(speech.findViewWithTag<EditText>("speech:wake_word").text.toString() == "未保存")
                deferSpeech = true; speech.findViewWithTag<View>("speech:retry").performClick()
                for (tag in listOf("speech:tts_enabled", "speech:auto_play_replies", "speech:wake_word", "speech:models", "speech:retry", "speech:wake_retry"))
                    check(!speech.findViewWithTag<View>(tag).isEnabled)
                heldSpeech!!.invoke(null, "fixture.read_failed"); heldSpeech = null
                check(speech.findViewWithTag<EditText>("speech:wake_word").text.toString() == "未保存")
                check(speech.findViewWithTag<View>("speech:retry").isEnabled)
                speech.release()
                report.put("ui_b_speech", JSONObject().put("independent_read_retries", true).put("busy_actual_disabled", true)
                    .put("twice_rebuilt_word_before_project", true).put("failed_read_keeps_word", true).put("no_permission_or_preference_write", true))

                val held = WorkbenchMutationHold()
                val checkpoint = JSONObject().put("section", "EXECUTION").put("filter", "ALL").put("diagnostic", "HEALTH")
                    .put("capture_window", "31000").put("baseline", JSONObject().put("revision", 5).put("compression", "10000")
                        .put("reasoning", "reasoning:fixture").put("locale", "zh-CN"))
                    .put("draft", JSONObject().put("revision", 5).put("compression", "12000").put("reasoning", "reasoning:fixture").put("locale", "zh-CN"))
                var heldWorkbench: ((JSONObject?, String?) -> Unit)? = null
                var workbenchPayload: JSONObject? = null
                fun newWorkbench() = WorkbenchPage(activity, profile, { operation, payload, reply ->
                    if (operation == "runtime.snapshot") {
                        reply(JSONObject().put("enabled", false).put("revision", 1).put("phase", "disabled")
                            .put("accepting_new_tasks", false).put("cancellation_pending", false).put("cleanup_unknown", false), null)
                    } else {
                        check(operation == "control.invoke")
                        val command = payload.getString("operation")
                        if (command == "llm.control.apply") { workbenchPayload = JSONObject(payload.toString()); heldWorkbench = reply }
                        else {
                            check(command == "llm.control.snapshot")
                            reply(JSONObject().put("schema_version", "2.0").put("operation", "$command.result")
                                .put("settings", JSONObject().put("settings_revision", 6).put("compression_target_tokens", 10000)
                                    .put("agent_name_display_locale", "zh-CN").put("active_main_slots", 1).put("child_slots_per_main", 1))
                                .put("model_settings", JSONObject().put("default_reasoning_option_ref", "reasoning:fixture")), null)
                        }
                    }
                }, { "ui-b-workbench-fixture" }, { true }, {}, {}, held).also { releases.add(it::release) }
                var workbench = newWorkbench(); workbench.restoreDraft(checkpoint)
                val retainedWorkbench = workbench.captureDraft(); workbench.release()
                workbench = newWorkbench(); workbench.restoreDraft(retainedWorkbench); show(workbench)
                workbench.project("ui-b-workbench-fixture", true, false, null, null, false, null)
                check(workbench.findViewWithTag<EditText>("workbench:compression").text.toString() == "12000")
                check(workbench.captureDraft().getJSONObject("baseline").getLong("revision") == 5L)
                check(!workbench.findViewWithTag<View>("workbench:settings-save").isEnabled)
                check(workbench.findViewWithTag<View>("workbench:settings-conflict").visibility == View.VISIBLE)
                check(workbench.findViewWithTag<View>("workbench:settings-reload").performClick())
                check(workbench.captureDraft().getJSONObject("baseline").getLong("revision") == 6L)
                check(!workbench.findViewWithTag<View>("workbench:settings-save").isEnabled)
                workbench.findViewWithTag<EditText>("workbench:compression").setText("12000")
                val locale = workbench.findViewWithTag<Spinner>("workbench:locale")
                check((locale.adapter.getDropDownView(0, null, workbench) as TextView).minHeight >=
                    (profile.touchTarget * activity.resources.displayMetrics.density).toInt())
                workbench.findViewWithTag<View>("workbench:settings-save").performClick()
                check(workbenchPayload!!.getLong("expected_settings_revision") == 6L)
                check(!locale.isEnabled && !workbench.findViewWithTag<View>("workbench:refresh").isEnabled)
                check(workbench.findViewWithTag<View>("workbench:runtime-refresh") == null)
                check(workbench.findViewWithTag<View>("workbench:enabled") == null)
                heldWorkbench!!.invoke(null, "fixture.transport_unknown"); heldWorkbench = null
                check(workbench.captureDraft().getJSONObject("draft").getString("compression") == "12000")
                check(held.unresolved("ui-b-workbench-fixture") != null)
                workbench.release()
                report.put("ui_b_workbench", JSONObject().put("original_cas_draft_kept", true).put("busy_actual_disabled", true)
                    .put("isolated_same_class_hold", true).put("unknown_mutation_not_cleared", true))
                report.put("ui_b_transport", "synthetic").put("ui_b_business_writes", 0).put("ui_b_model_calls", 0)
            }
        } finally { main { releases.forEach { it() }; parent.removeView(overlay) } }
    }

    fun verifyPlanning(current: () -> MainActivity, instrumentation: Instrumentation, report: JSONObject, screenshot: (String) -> Unit) =
        PlanningBackViewProbe.verify(current, instrumentation, report, screenshot)
}
