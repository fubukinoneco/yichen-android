package com.yichen.android

import android.app.AlertDialog
import android.app.Instrumentation
import android.graphics.Color
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Actual Android Views; synthetic read-only transport, not production prompt or governance evidence. */
internal object PersonaPromptViewProbe {
    private const val COMMITTED_MODE = 3
    private const val HISTORICAL_MODE = 7
    private data class Request(val operation: String, val payload: JSONObject)
    private data class Held(val reply: (JSONObject?, String?) -> Unit, val response: JSONObject)

    fun verifyCheckpoint(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }; return result.get()
        }
        var scope = "SYNTHETIC_CHECKPOINT_PERSONA_A"
        var revision = 12L
        var creates = 0
        var promptMode: Int? = null
        var held: (() -> Unit)? = null
        fun create(percent: Int) = PersonaPage(activity, UiDisplayProfile.resolve(percent), { operation, payload, reply ->
            when (operation) {
                "snapshot" -> reply(snapshot().put("expected_base_revision", revision), null)
                "proposals" -> reply(JSONObject().put("records", JSONArray()).put("total", 0), null)
                "create" -> {
                    creates++; check(payload.getJSONObject("basic_persona").getLong("expected_base_revision") == 12L)
                    held = { reply(null, "component.operation_failed") }
                }
                "prompt" -> {
                    promptMode = payload.getInt("work_mode_id")
                    reply(JSONObject().put("section", payload.getString("section")).put("source", payload.getString("source"))
                        .put("state", "available").put("content", "SYNTHETIC_COMMITTED_PROMPT").put("created_at", JSONObject.NULL)
                        .put("snapshot_id", JSONObject.NULL).put("work_mode_id", COMMITTED_MODE).put("token_estimate", 0)
                        .put("token_estimate_kind", "SYNTHETIC_ESTIMATE").put("includes_tool_schemas", false), null)
                }
                else -> error("unexpected_synthetic_persona_operation:$operation")
            }
        }, { scope })
        lateinit var page: PersonaPage
        val parent = main { activity.window.decorView as ViewGroup }
        val overlay = main { ScrollView(activity).also { page = create(50); it.addView(page); parent.addView(it) } }
        fun find(key: String) = page.findViewWithTag<View>("persona:$key") ?: error("persona_checkpoint_missing:$key")
        try {
            main {
                page.project(scope)
                (find("name") as EditText).setText("SYNTHETIC_RESTORED_NAME")
                (find("personality") as EditText).setText("SYNTHETIC_RESTORED_PERSONALITY")
                (find("mode-title:3") as EditText).setText("SYNTHETIC_RESTORED_MODE_TITLE")
                (find("mode-prompt:3") as EditText).setText("SYNTHETIC_RESTORED_MODE_PROMPT")
                (find("reason") as EditText).setText("SYNTHETIC_RESTORED_REASON")
                (find("selection") as Spinner).setSelection(0)
            }
            instrumentation.waitForIdleSync()
            val checkpoint = main {
                check(find("create").isEnabled && find("create").performClick())
                page.checkpoint()!!.also { check(it.getBoolean("create_unknown")) }
            }
            main {
                overlay.removeView(page); revision = 13L
                page = create(150); overlay.addView(page); page.project(scope, checkpoint)
                held!!.invoke(); held = null
            }
            instrumentation.waitForIdleSync()
            main {
                check((find("name") as EditText).text.toString() == "SYNTHETIC_RESTORED_NAME")
                check((find("reason") as EditText).text.toString() == "SYNTHETIC_RESTORED_REASON")
                check((find("mode-prompt:3") as EditText).text.toString() == "SYNTHETIC_RESTORED_MODE_PROMPT")
                check(!find("create").isEnabled && creates == 1)
                val retained = page.checkpoint()!!
                check(retained.getBoolean("create_unknown") && retained.getJSONObject("basic_persona").getLong("expected_base_revision") == 12L)
                check(retained.getJSONObject("basic_persona").getJSONObject("work_mode_selection").getInt("mode_id") == 1)
                check(find("prompt").performClick() && promptMode == COMMITTED_MODE)
                val shown = PersonaPage::class.java.getDeclaredField("dialog").apply { isAccessible = true }.get(page) as AlertDialog
                shown.dismiss()
            }
            instrumentation.waitForIdleSync()
            main {
                check(!find("create").isEnabled && creates == 1)
                scope = "SYNTHETIC_CHECKPOINT_PERSONA_B"; page.project(scope, checkpoint)
                check((find("name") as EditText).text.toString() == "SYNTHETIC_COMMITTED_NAME")
                check(page.checkpoint()!!.getJSONObject("basic_persona").getLong("expected_base_revision") == 13L)
                check(creates == 1)
            }
            report.put("persona_checkpoint_actual_views_draft_original_version_unknown_and_committed_prompt", true)
                .put("persona_checkpoint_transport", "synthetic_one_held_create_no_governance_write_no_model")
        } finally { main { page.release(); parent.removeView(overlay) } }
    }

    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject,
               screenshot: (String) -> Unit) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }
            return result.get()
        }
        fun idle() = instrumentation.waitForIdleSync()
        var scope = "persona-prompt-view-a"
        var defer = false
        var noSnapshot = false
        var errorNext = false
        var malformedNext = false
        val requests = mutableListOf<Request>()
        val held = mutableListOf<Held>()
        lateinit var page: PersonaPage
        lateinit var overlay: ScrollView
        fun dialog(): AlertDialog = PersonaPage::class.java.getDeclaredField("dialog").let {
            it.isAccessible = true; it.get(page) as? AlertDialog ?: error("persona_prompt_view_dialog_missing")
        }
        fun noDialog() = PersonaPage::class.java.getDeclaredField("dialog").let { it.isAccessible = true; it.get(page) == null }
        fun find(key: String) = page.findViewWithTag<View>(key) ?: error("persona_prompt_view_missing:$key")
        fun preview(key: String) = dialog().window!!.decorView.findViewWithTag<View>("persona-prompt:$key")
            ?: error("persona_prompt_view_preview_missing:$key")
        fun content() = (preview("content") as TextView).text.toString()
        fun status() = (preview("status") as TextView).text.toString()
        fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
            (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
        fun click(key: String) { main { check(find(key).isEnabled); check(find(key).performClick()) }; idle() }
        fun select(key: String, position: Int) { main { (preview(key) as Spinner).setSelection(position) }; idle() }
        fun close() { main { check(dialog().getButton(AlertDialog.BUTTON_NEGATIVE).performClick()) }; idle() }
        fun readCount() = requests.count { it.operation == "prompt" }
        fun deliver() { main { val values = held.toList(); held.clear(); values.forEach { it.reply(it.response, null) } }; idle() }
        fun marker(section: String, source: String) = "SYNTHETIC_UI_ONLY:$section:$source"

        val parent = main { activity.window.decorView as ViewGroup }
        main {
            page = PersonaPage(activity, UiDisplayProfile.resolve(100), { operation, payload, reply ->
                requests.add(Request(operation, JSONObject(payload.toString())))
                val response = when (operation) {
                    "snapshot" -> snapshot()
                    "proposals" -> JSONObject().put("records", JSONArray()).put("total", 0)
                    "prompt" -> {
                        check(payload.keys().asSequence().toSet() == setOf("section", "source", "work_mode_id"))
                        check(payload.getInt("work_mode_id") == COMMITTED_MODE)
                        val section = payload.getString("section"); val source = payload.getString("source")
                        check(section in setOf("personality", "tool_navigation", "notebook"))
                        check(source in setOf("configuration", "latest"))
                        JSONObject().put("section", section).put("source", source).put("state", "available")
                            .put("content", marker(section, source)).put("created_at", "SYNTHETIC_UI_TIME")
                            .put("snapshot_id", if (source == "latest") "SYNTHETIC_UI_SNAPSHOT" else JSONObject.NULL)
                            .put("work_mode_id", if (source == "latest") HISTORICAL_MODE else COMMITTED_MODE)
                            .put("token_estimate", 123).put("token_estimate_kind", "SYNTHETIC_UI_ESTIMATE")
                            .put("includes_tool_schemas", false).apply {
                                if (source == "latest" && (section == "notebook" || noSnapshot)) {
                                    put("state", "unavailable").put("content", "SYNTHETIC_MUST_NOT_DISPLAY")
                                        .put("reason_code", if (noSnapshot) "prompt_snapshot_not_found" else "prompt_context_not_captured")
                                    if (noSnapshot) put("snapshot_id", JSONObject.NULL).put("work_mode_id", COMMITTED_MODE)
                                }
                                if (malformedNext) { malformedNext = false; put("section", "SYNTHETIC_WRONG_SECTION") }
                            }
                    }
                    else -> error("persona_prompt_view_must_not_write:$operation")
                }
                if (operation == "prompt" && errorNext) {
                    errorNext = false; reply(null, "mobile.persona.owner_unavailable")
                } else if (operation == "prompt" && defer) held.add(Held(reply, response))
                else reply(response, null)
            }, { scope })
            overlay = ScrollView(activity).apply {
                setBackgroundColor(Color.WHITE); setPadding(24, 72, 24, 40)
                addView(page, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            }
            parent.addView(overlay, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            page.project(scope)
        }
        try {
            idle()
            val draftFields = main {
                listOf("persona:name", "persona:personality", "persona:mode-prompt:3", "persona:reason")
                    .associateWith { key -> (find(key) as EditText).apply {
                        setText("SYNTHETIC_DRAFT:$key")
                        check(text.toString() == "SYNTHETIC_DRAFT:$key")
                    } }
                    .also { (find("persona:selection") as Spinner).setSelection(0) }
            }
            idle(); click("persona:prompt")
            main {
                check(content() == marker("personality", "configuration"))
                check(descendants(preview("page")).none { it is EditText })
                check((preview("content") as TextView).isTextSelectable)
                check((preview("draft") as TextView).text == activity.getString(R.string.ui_persona_prompt_draft))
                check((preview("committed-mode") as TextView).text.toString().contains("SYNTHETIC_COMMITTED_MODE"))
            }
            for ((index, section) in listOf("personality", "tool_navigation", "notebook").withIndex()) {
                select("source", 0); select("section", index)
                main { check(content() == marker(section, "configuration")) }
                select("source", 1)
                main {
                    if (section == "notebook") {
                        check(content().isEmpty())
                        check(status() == activity.getString(R.string.ui_persona_prompt_no_context))
                    } else check(content() == marker(section, "latest"))
                    check((preview("metadata") as TextView).text.toString().contains(
                        activity.getString(R.string.ui_persona_prompt_actual_mode, HISTORICAL_MODE)))
                }
            }
            main {
                val combinations = requests.filter { it.operation == "prompt" }.map {
                    it.payload.getString("section") to it.payload.getString("source") }.toSet()
                check(combinations == setOf("personality" to "configuration", "personality" to "latest",
                    "tool_navigation" to "configuration", "tool_navigation" to "latest",
                    "notebook" to "configuration", "notebook" to "latest"))
            }
            screenshot("persona-prompt-fixture-notebook-unavailable")
            main { noSnapshot = true }
            select("section", 0)
            main {
                check(content().isEmpty() && status() == activity.getString(R.string.ui_persona_prompt_no_snapshot))
                check((preview("metadata") as TextView).text.toString().contains(
                    activity.getString(R.string.ui_persona_prompt_requested_mode, COMMITTED_MODE)))
            }
            select("source", 0)
            main { errorNext = true; check(preview("refresh").performClick()) }
            main { check(content().isEmpty() && status().contains("mobile.persona.owner_unavailable")) }
            main { malformedNext = true; check(preview("refresh").performClick()) }
            main { check(content().isEmpty() && status() == activity.getString(R.string.ui_persona_prompt_invalid)) }
            main { check(preview("refresh").performClick()) }
            screenshot("persona-prompt-fixture-configuration")
            close()
            main {
                check(noDialog())
                draftFields.forEach { (key, field) -> check(find(key) === field && field.text.toString() == "SYNTHETIC_DRAFT:$key") }
                check((find("persona:selection") as Spinner).selectedItemPosition == 0)
                check(requests.count { it.operation == "snapshot" } == 1)
                PersonaPage::class.java.getDeclaredField("dirty").let { it.isAccessible = true; check(it.getBoolean(page)) }
            }
            report.put("persona_prompt_three_sections_two_sources_committed_mode", true)
                .put("persona_prompt_latest_unavailable_and_historical_mode", true)
                .put("persona_prompt_readonly_draft_and_editor_identity_preserved", true)
                .put("persona_prompt_failure_and_malformed_result_fail_closed", true)

            main { defer = true }
            click("persona:prompt")
            val cancelled = main { dialog() }
            main {
                val count = readCount()
                check(!find("persona:create").isEnabled && !preview("refresh").isEnabled)
                find("persona:create").performClick()
                check(readCount() == count && requests.none { it.operation in setOf("create", "vote", "apply") })
            }
            close()
            main { check(!cancelled.isShowing && noDialog() && find("persona:create").isEnabled); defer = false }
            click("persona:prompt")
            val reopened = main { dialog() }
            deliver()
            main { check(dialog() === reopened && content() == marker("personality", "configuration")) }
            close()
            main {
                draftFields.forEach { (key, field) -> check(find(key) === field && field.text.toString() == "SYNTHETIC_DRAFT:$key") }
                PersonaPage::class.java.getDeclaredField("createUnknown").let { it.isAccessible = true; it.setBoolean(page, true) }
                PersonaPage::class.java.getDeclaredField("status").let {
                    it.isAccessible = true; (it.get(page) as TextView).setText(R.string.ui_persona_create_unknown)
                }
            }
            click("persona:prompt"); close()
            main {
                PersonaPage::class.java.getDeclaredField("status").let {
                    it.isAccessible = true; check((it.get(page) as TextView).text == activity.getString(R.string.ui_persona_create_unknown))
                }
                val count = requests.size; find("persona:create").performClick(); check(requests.size == count)
            }
            report.put("persona_prompt_cancel_fences_late_read_only_callback", true)
                .put("persona_prompt_preview_preserves_unknown_write_warning", true)

            main { defer = true }
            click("persona:prompt")
            val oldScopeDialog = main { dialog() }
            main { scope = "persona-prompt-view-b"; page.project(scope) }
            deliver()
            main { check(!oldScopeDialog.isShowing && noDialog()) }
            main { defer = true }
            click("persona:prompt")
            val detachedDialog = main { dialog() }
            main { parent.removeView(overlay) }
            deliver()
            main { check(!detachedDialog.isShowing && noDialog()) }
            report.put("persona_prompt_scope_and_detach_release_fences", true)
                .put("persona_prompt_fixture_transport_never_writes", requests.all { it.operation in setOf("snapshot", "proposals", "prompt") })
        } finally {
            main { page.release(); parent.removeView(overlay) }
        }
    }

    private fun snapshot() = JSONObject().put("appearance", JSONObject().put("ai_name", "SYNTHETIC_COMMITTED_NAME"))
        .put("personality", "SYNTHETIC_COMMITTED_PERSONALITY")
        .put("work_modes", JSONArray().put(JSONObject().put("mode_id", 1).put("title", "SYNTHETIC_DEFAULT_MODE").put("prompt", "SYNTHETIC_MODE_ONE"))
            .put(JSONObject().put("mode_id", COMMITTED_MODE).put("title", "SYNTHETIC_COMMITTED_MODE").put("prompt", "SYNTHETIC_MODE_THREE")))
        .put("work_mode_selection", JSONObject().put("mode_id", COMMITTED_MODE))
}
