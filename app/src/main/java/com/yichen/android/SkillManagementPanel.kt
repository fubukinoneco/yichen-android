package com.yichen.android

import android.content.Context
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject

/** Read-only diagnostics and browser for existing Skill materials and execution history. */
internal class SkillManagementPanel(
    context: Context,
    private val profile: UiDisplayProfile,
    private val currentScope: () -> String?,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
) : LinearLayout(context) {
    private data class Section(val title: Int, val operation: String)
    private val scope = currentScope()
    private var generation = 0L
    private val body = LinearLayout(context).apply { orientation = VERTICAL }
    private val back = Button(context).apply {
        setText(R.string.sequence_management_back)
        SettingsLayout.command(this, profile, R.drawable.ic_ui_arrow_left, UiSemantics.CommandRole.SECONDARY)
    }
    private val sections = listOf(
        Section(R.string.skill_publications, "management.lifecycle"),
        Section(R.string.sequence_management_candidates, "management.candidates"),
        Section(R.string.sequence_management_journal, "management.journal"),
        Section(R.string.skill_node_interfaces, "management.interfaces"),
    )

    init {
        orientation = VERTICAL
        tag = "skill:management"
        addView(back)
        addView(body)
        menu()
    }

    private fun live() = scope != null && scope == currentScope() && isAttachedToWindow

    private fun screen(previous: (() -> Unit)?) {
        generation++
        body.removeAllViews()
        back.visibility = if (previous == null) GONE else VISIBLE
        back.setOnClickListener { if (live()) previous?.invoke() }
    }

    private fun menu() {
        screen(null)
        sections.forEach { section ->
            command(context.getString(section.title)) { page(section, JSONObject()) }
        }
        command(context.getString(R.string.sequence_management_owners)) {
            request("management.snapshot", JSONObject(), ::menu) {
                fields(it, "node_owners", "registry_owners", "search_paths")
            }
        }
        command(context.getString(R.string.skill_navigation_prompt)) { prompts() }
    }

    private fun page(section: Section, payload: JSONObject) {
        request(section.operation, payload, ::menu) { result ->
            val items = SequenceProjection.objects(result.getJSONArray("items"))
            if (items.isEmpty()) message(R.string.sequence_management_empty)
            items.forEach { item ->
                val title = item.optString("display_name").ifBlank {
                    item.optString("skill_id").takeIf { it.isNotBlank() && it != "null" }
                        ?: item.optString("candidate_id")
                }
                command(title, item.optString("status").ifBlank { item.optString("state") }) {
                    item(section, payload, result, item)
                }
            }
            if (result.optBoolean("bounded")) message(R.string.sequence_management_bounded)
            if (result.has("next_offset") && !result.isNull("next_offset")) {
                command(context.getString(R.string.sequence_management_next)) {
                    val next = JSONObject(payload.toString()).put("offset", result.getInt("next_offset"))
                    if (section.operation == "management.journal") next.put("anchor", result.getLong("anchor"))
                    page(section, next)
                }
            }
        }
    }

    private fun item(section: Section, payload: JSONObject, result: JSONObject, item: JSONObject) {
        val previous = { page(section, payload) }
        when (section.operation) {
            "management.lifecycle" -> request("management.skill",
                JSONObject().put("skill_id", item.getString("skill_id"))
                    .put("expected_generation", result.getLong("skill_generation")), previous) {
                fields(it, "definition", "lifecycle", "reference_check", "node_owners")
            }
            "management.candidates" -> request("management.candidate",
                JSONObject().put("candidate_id", item.getString("candidate_id")), previous) {
                fields(it, "definition", "package", "publication_state", "registered", "reference_check", "publication")
            }
            "management.journal" -> invocation(item.getString("invocation_id"), 0, previous)
            "management.interfaces" -> {
                val kind = item.getString("kind")
                val arguments = JSONObject().put("kind", kind).put("ref_id", item.getString("ref_id"))
                    .put("expected_generation", result.getLong("interface_generation"))
                if (kind == "tool") arguments.put("expected_tool_generation", result.getLong("tool_generation"))
                request("management.interface", arguments, previous) {
                    ReadableDetails.fields(body, profile, it.getJSONObject("definition"))
                }
            }
        }
    }

    private fun invocation(id: String, offset: Int, previous: () -> Unit) {
        request("management.invocation", JSONObject().put("invocation_id", id).put("offset", offset), previous) {
            require(it.opt("invocation_id") == id)
            fields(it, "invocation_id", "skill_id", "skill_version", "status", "current_node_id",
                "started_at", "finished_at", "parent_operation_id", "nodes", "caller_binding", "input_hash", "output_hash")
            if (it.has("next_offset") && !it.isNull("next_offset")) {
                command(context.getString(R.string.sequence_management_next)) { invocation(id, it.getInt("next_offset"), previous) }
            }
        }
    }

    private fun prompts() {
        screen(::menu)
        listOf("configuration" to R.string.sequence_management_prompt_configuration,
            "latest" to R.string.sequence_management_prompt_latest).forEach { (source, label) ->
            command(context.getString(label)) {
                request("management.prompt", JSONObject().put("source", source).put("work_mode_id", 1), ::prompts) {
                    ReadableDetails.fields(body, profile, it)
                }
            }
        }
    }

    private fun request(operation: String, payload: JSONObject, previous: () -> Unit, render: (JSONObject) -> Unit) {
        if (!live()) return
        screen(previous)
        message(R.string.ui_sequence_loading)
        val ticket = generation
        invoke(operation, payload) { result, error ->
            if (ticket != generation || !live()) return@invoke
            body.removeAllViews()
            if (result == null || error != null || result.has("_host_error") || runCatching { render(result) }.isFailure) {
                body.removeAllViews()
                message(R.string.sequence_management_read_error)
                command(context.getString(R.string.sequence_management_retry)) { request(operation, payload, previous, render) }
            }
        }
    }

    private fun fields(value: JSONObject, vararg keys: String) {
        keys.filter(value::has).forEach { key ->
            ReadableDetails.field(body, profile, ReadableDetails.title(context, key), value.get(key))
        }
    }

    private fun message(resource: Int) {
        body.addView(TextView(context).apply {
            setText(resource)
            setTextColor(Palette.muted)
            SettingsLayout.text(this, profile, 13)
        })
    }

    private fun command(title: String, summary: String = "", action: () -> Unit) {
        body.addView(Button(context).apply {
            text = listOf(title, summary).filter(String::isNotBlank).joinToString(" · ")
            SettingsLayout.command(this, profile, R.drawable.ic_ui_chevron_right, UiSemantics.CommandRole.SECONDARY)
            setOnClickListener { if (live()) action() }
        })
    }

    override fun onDetachedFromWindow() { generation++; super.onDetachedFromWindow() }
}
