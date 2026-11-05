package com.yichen.android

import android.content.Context
import android.graphics.Color
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONObject

/** Read-only display of the original settings projection, never an editor or prompt assembler. */
internal class PersonaPromptPreview(
    context: Context,
    private val profile: UiDisplayProfile,
    private val committedModeId: Int,
    committedTitle: String,
    hasDraft: Boolean,
) : ScrollView(context) {
    var onRead: ((String, String) -> Unit)? = null
    private val sections = listOf("personality", "tool_navigation", "notebook")
    private val sources = listOf("configuration", "latest")
    private val section = selector("section", listOf(R.string.ui_persona_prompt_personality,
        R.string.ui_persona_prompt_tools, R.string.ui_persona_prompt_notebook))
    private val source = selector("source", listOf(R.string.ui_persona_preview_configuration,
        R.string.ui_persona_preview_latest))
    private val state = text("", "status")
    private val metadata = text("", "metadata")
    private val content = text("", "content").apply { setTextIsSelectable(true) }
    private val refresh = Button(context).apply {
        tag = "persona-prompt:refresh"; setText(R.string.ui_persona_refresh)
        setTextColor(Palette.accent)
        contentDescription = context.getString(R.string.ui_persona_refresh); tooltipText = contentDescription
        setBackgroundColor(Color.TRANSPARENT); setOnClickListener { read() }
        SettingsLayout.command(this, profile)
    }
    private var selected = "personality" to "configuration"

    init {
        tag = "persona-prompt:page"; isSaveEnabled = false; isSaveFromParentEnabled = false
        val body = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL; setPadding(gap(16), gap(8), gap(16), gap(16))
        }
        body.addView(text(context.getString(R.string.ui_persona_prompt_committed_mode,
            committedModeId, committedTitle), "committed-mode"))
        if (hasDraft) body.addView(text(context.getString(R.string.ui_persona_prompt_draft), "draft"))
        body.addView(text(context.getString(R.string.ui_persona_prompt_section), "section-label"))
        body.addView(section, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        body.addView(text(context.getString(R.string.ui_persona_prompt_source), "source-label"))
        body.addView(source, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        val row = SettingsActionRow(context, profile)
        row.addView(state, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        row.addView(refresh, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        body.addView(row); body.addView(metadata); body.addView(content)
        addView(body, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        val changed = object : AdapterView.OnItemSelectedListener {
            override fun onNothingSelected(parent: AdapterView<*>?) {}
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                val next = sections[section.selectedItemPosition] to sources[source.selectedItemPosition]
                if (next != selected) { selected = next; read() }
            }
        }
        section.onItemSelectedListener = changed; source.onItemSelectedListener = changed
    }

    fun read() {
        if (refresh.isEnabled) onRead?.invoke(selected.first, selected.second)
    }

    fun showLoading() {
        setPending(true); content.text = ""; metadata.text = ""
        state.setText(R.string.ui_persona_prompt_loading)
    }

    fun showFailure(message: String) {
        content.text = ""; metadata.text = ""; state.text = message; setPending(false)
    }

    fun showProjection(value: JSONObject) {
        if (value.optString("section") != selected.first || value.optString("source") != selected.second ||
            value.optString("state") !in setOf("available", "unavailable") ||
            !metadataValid(value) ||
            (value.optString("state") == "available" && (value.opt("content") !is String ||
                value.optInt("work_mode_id") < 1 ||
                (selected.second == "latest" && (value.isNull("snapshot_id") || value.optString("snapshot_id").isBlank())) ||
                (selected.second == "configuration" && value.optInt("work_mode_id") != committedModeId)))) {
            showFailure(context.getString(R.string.ui_persona_prompt_invalid)); return
        }
        setPending(false)
        metadata.text = projectionMetadata(value)
        if (value.getString("state") == "unavailable") {
            content.text = ""
            state.setText(when (value.optString("reason_code")) {
                "prompt_snapshot_not_found" -> R.string.ui_persona_prompt_no_snapshot
                "prompt_context_not_captured" -> R.string.ui_persona_prompt_no_context
                else -> R.string.ui_persona_prompt_unavailable
            })
        } else {
            state.setText(if (selected.second == "latest") R.string.ui_persona_prompt_actual
                else R.string.ui_persona_prompt_configuration)
            content.text = value.getString("content")
        }
    }

    private fun metadataValid(value: JSONObject): Boolean {
        for (key in listOf("created_at", "snapshot_id", "reason_code", "token_estimate_kind"))
            if (value.has(key) && !value.isNull(key) && value.opt(key) !is String) return false
        for (key in listOf("work_mode_id", "token_estimate"))
            if (value.has(key) && !value.isNull(key) && value.opt(key) !is Int && value.opt(key) !is Long) return false
        return !value.has("includes_tool_schemas") || value.isNull("includes_tool_schemas") ||
            value.opt("includes_tool_schemas") is Boolean
    }

    private fun projectionMetadata(value: JSONObject): String {
        val lines = mutableListOf<String>()
        if (value.has("work_mode_id") && !value.isNull("work_mode_id")) {
            val title = if (selected.second != "latest") R.string.ui_persona_prompt_projected_mode
                else if (!value.isNull("snapshot_id") && value.optString("snapshot_id").isNotBlank()) R.string.ui_persona_prompt_actual_mode
                else R.string.ui_persona_prompt_requested_mode
            lines.add(context.getString(title, value.getInt("work_mode_id")))
        }
        for ((key, title) in listOf("created_at" to R.string.ui_persona_prompt_time,
            "snapshot_id" to R.string.ui_persona_prompt_snapshot, "reason_code" to R.string.ui_persona_prompt_reason,
            "token_estimate_kind" to R.string.ui_persona_prompt_estimate_kind)) {
            if (value.has(key) && !value.isNull(key) && value.optString(key).isNotBlank())
                lines.add(context.getString(title, value.getString(key)))
        }
        if (value.has("token_estimate") && !value.isNull("token_estimate"))
            lines.add(context.getString(R.string.ui_persona_prompt_tokens, value.getLong("token_estimate")))
        if (value.has("includes_tool_schemas") && !value.isNull("includes_tool_schemas"))
            lines.add(context.getString(R.string.ui_persona_prompt_schemas, context.getString(
                if (value.getBoolean("includes_tool_schemas")) R.string.ui_persona_prompt_yes else R.string.ui_persona_prompt_no)))
        return lines.joinToString("\n")
    }

    private fun setPending(value: Boolean) {
        section.isEnabled = !value; source.isEnabled = !value; refresh.isEnabled = !value
    }

    private fun selector(key: String, titles: List<Int>) = Spinner(context).apply {
        tag = "persona-prompt:$key"; isSaveEnabled = false; isSaveFromParentEnabled = false
        minimumHeight = dp(profile.touchTarget)
        adapter = object : ArrayAdapter<String>(context, android.R.layout.simple_spinner_dropdown_item,
            titles.map { context.getString(it) }) {
            private fun style(view: View) = view.apply {
                (this as? TextView)?.apply {
                    SettingsLayout.choiceItem(this, profile); minimumHeight = dp(profile.touchTarget)
                    setTextColor(Palette.ink); setPadding(gap(12), gap(6), gap(12), gap(6))
                }
            }
            override fun getView(position: Int, convertView: View?, parent: ViewGroup): View = style(super.getView(position, convertView, parent))
            override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View = style(super.getDropDownView(position, convertView, parent))
        }
        setSelection(0, false)
    }

    private fun text(value: String, key: String) = TextView(context).apply {
        tag = "persona-prompt:$key"; text = value
        SettingsLayout.text(this, profile, if (key in setOf("metadata", "section-label", "source-label")) 13 else 16)
        setTextColor(Palette.ink); setPadding(0, gap(8), 0, gap(6))
    }

    fun release() {
        onRead = null; section.onItemSelectedListener = null; source.onItemSelectedListener = null
        content.text = ""; metadata.text = ""; state.text = ""
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    private fun gap(value: Int) = dp(profile.spacing(value))
}
