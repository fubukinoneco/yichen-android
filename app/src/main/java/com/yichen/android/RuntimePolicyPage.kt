package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Switch
import org.json.JSONObject

/** One manual view of Module01's original CAS policy, not a second policy store. */
internal class RuntimePolicyPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
) : LinearLayout(context), SettingsPageHeaderProvider {
    private var scope: String? = null
    private var generation = 0L
    private var revision = 0L
    private var loaded = false
    private var pending = false
    private var pendingOperation: String? = null
    private var foreground = false
    private var dirty = false
    private var unknown = false
    private var retainedDraft: JSONObject? = null
    private var dialog: AlertDialog? = null
    private val fields = linkedMapOf<String, EditText>()
    private val summaries = mutableListOf<() -> Unit>()
    private var cotEnabled: Switch? = null
    private val body = LinearLayout(context).apply { orientation = VERTICAL }
    private val status = label("").apply {
        tag = "runtime-policy:status"; visibility = GONE
        addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                visibility = if (s.isNullOrBlank() || s.toString() == "已读取当前参数") GONE else VISIBLE
            }
            override fun afterTextChanged(s: android.text.Editable?) {}
        })
    }
    private val save = android.widget.Button(context).apply {
        setText(R.string.ui_policy_save)
        tag = "runtime-policy:save"; gravity = Gravity.CENTER
        minimumHeight = dp(profile.touchTarget)
        SettingsLayout.command(this, profile, R.drawable.ic_ui_check, UiSemantics.CommandRole.PRIMARY)
        layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { topMargin = gap(12) }
        setOnClickListener { save() }
    }
    private val refresh = Button(context).apply {
        tag = "runtime-policy:refresh"; setText(R.string.ui_persona_refresh)
        setTextColor(Palette.accent)
        contentDescription = context.getString(R.string.ui_persona_refresh); tooltipText = contentDescription
        setBackgroundColor(Color.TRANSPARENT); setOnClickListener { read() }
        SettingsLayout.command(this, profile)
    }
    private val restore = Button(context).apply {
        tag = "runtime-policy:restore"
        setText(R.string.ui_settings_restore_defaults)
        SettingsLayout.command(this, profile, R.drawable.ic_ui_refresh, UiSemantics.CommandRole.SECONDARY)
        setOnClickListener { confirmRestore() }
    }
    private val dimensions = listOf("model_invocations", "model_input_tokens", "model_output_tokens",
        "tool_calls", "tool_active_milliseconds", "active_milliseconds", "retries", "proactive_contacts")
    private val dimensionTitles = listOf(R.string.ui_policy_calls, R.string.ui_policy_input_tokens,
        R.string.ui_policy_output_tokens, R.string.ui_policy_tools, R.string.ui_policy_tool_ms,
        R.string.ui_policy_active_ms, R.string.ui_policy_retries, R.string.ui_policy_contacts)

    init {
        orientation = VERTICAL; tag = "runtime-policy:page"; isSaveEnabled = false
        val row = SettingsActionRow(context, profile)
        row.addView(status, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        row.addView(refresh, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
        addView(row); addView(body)
        addView(SettingsActionRow(context, profile).apply {
            setPadding(0, gap(12), 0, 0)
            addView(save, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
            addView(restore, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
        })
        status.setText(R.string.ui_persona_disconnected); availability()
    }

    override fun takeHeaderRefresh(): View = refresh.also { (it.parent as? ViewGroup)?.removeView(it) }

    fun project(value: String?, checkpoint: JSONObject? = null) {
        if (value != scope) {
            release(); scope = value
            retainedDraft = checkpoint?.takeIf { value != null && it.optString("scope") == value }
                ?.let { JSONObject(it.toString()) }
        }
        availability()
        if (scope != null && foreground && !loaded) { loaded = true; read() }
    }

    fun setForeground(value: Boolean) {
        if (foreground == value) return
        foreground = value
        if (!value) {
            generation++
            if (pendingOperation == "update") { unknown = true; status.setText(R.string.ui_policy_unknown) }
            if (pendingOperation == "snapshot" && fields.isEmpty()) loaded = false
            pending = false; pendingOperation = null
            dialog?.dismiss(); dialog = null
        }
        availability()
        if (value && scope != null && !loaded) { loaded = true; read() }
    }

    private fun availability() {
        val active = foreground && scope != null && currentScope() == scope && !pending
        refresh.isEnabled = active
        save.isEnabled = active && fields.isNotEmpty() && !unknown
        restore.isEnabled = save.isEnabled
        save.alpha = if (save.isEnabled) 1f else .45f
        fields.values.forEach { it.isEnabled = active }
        cotEnabled?.isEnabled = active
    }

    private fun request(operation: String, payload: JSONObject, done: (JSONObject) -> Unit) {
        val captured = scope
        if (captured == null || captured != currentScope() || pending || !foreground) return
        val ticket = ++generation
        pending = true; pendingOperation = operation; availability(); status.setText(R.string.ui_persona_loading)
        invoke(operation, payload) { value, error ->
            if (ticket != generation || scope != captured || currentScope() != captured || !foreground) return@invoke
            pending = false; pendingOperation = null
            val failure = error ?: value?.optJSONObject("_host_error")?.optString("code")
            if (value == null || !failure.isNullOrBlank()) {
                if (operation == "update") {
                    unknown = value?.optJSONObject("_host_error")?.optBoolean("outcome_unknown", true) ?: true
                }
                status.text = if (unknown) context.getString(R.string.ui_policy_unknown)
                    else context.getString(R.string.ui_persona_failure, failure ?: "component.operation_failed")
            } else {
                try { done(value) } catch (_: Exception) {
                    if (operation == "update") unknown = true
                    status.setText(if (unknown) R.string.ui_policy_unknown else R.string.ui_policy_invalid)
                }
            }
            availability()
        }
    }

    private fun read() {
        val load = { request("snapshot", JSONObject()) { render(it) } }
        if (dirty || unknown) dialog = AlertDialog.Builder(context).setMessage(R.string.ui_policy_read_confirm)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(android.R.string.ok) { _, _ -> load() }.show()
        else load()
    }

    private fun render(value: JSONObject) {
        val context = value.getJSONObject("context_limits")
        val soft = value.getJSONObject("soft_budget")
        val emergency = value.getJSONObject("emergency_boundaries")
        validateSnapshot(value, context, soft, emergency)
        revision = value.getLong("revision")
        body.removeAllViews(); fields.clear(); summaries.clear()
        cotEnabled = null
        val contextBody = section(R.string.ui_policy_context, {
            "${current("context.max_context_tokens")} tokens · 预留 ${current("context.reserved_output_tokens")}" })
        field(contextBody, R.string.ui_policy_context_tokens, "context.max_context_tokens", context.get("max_context_tokens"))
        field(contextBody, R.string.ui_policy_reserved, "context.reserved_output_tokens", context.get("reserved_output_tokens"))
        field(contextBody, R.string.ui_policy_transcript, "context.max_transcript_bytes", context.get("max_transcript_bytes"))
        field(contextBody, R.string.ui_policy_compaction, "context.compaction_target_ratio", context.get("compaction_target_ratio"), decimal = true)
        val budgetBody = section(R.string.ui_policy_budget, {
            "初始 ${current("initial.model_invocations")} 次调用 · 续批 ${current("renewal.model_invocations")} 次" })
        val initial = soft.getJSONObject("initial"); val renewal = soft.getJSONObject("renewal")
        val hard = emergency.getJSONObject("default_hard_limits")
        for ((index, dimension) in dimensions.withIndex()) {
            val dimensionBody = LinearLayout(this.context).apply {
                orientation = VERTICAL; tag = "runtime-policy:budget:$dimension"
                setPadding(0, gap(8), 0, gap(8))
            }
            dimensionBody.addView(label(resources.getString(dimensionTitles[index])).apply {
                setTypeface(typeface, Typeface.BOLD); setPadding(0, 0, 0, gap(4))
            })
            val amounts = LinearLayout(this.context).apply { orientation = HORIZONTAL; setBaselineAligned(false) }
            listOf(Triple(R.string.ui_policy_initial, "initial.$dimension", initial.get(dimension)),
                Triple(R.string.ui_policy_renewal, "renewal.$dimension", renewal.get(dimension)),
                Triple(R.string.ui_policy_hard, "hard.$dimension", hard.opt(dimension))).forEachIndexed { column, (title, key, amount) ->
                val cell = LinearLayout(this.context).apply { orientation = VERTICAL }
                field(cell, title, key, amount, optional = column == 2)
                amounts.addView(cell, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                    if (column > 0) marginStart = gap(6)
                })
            }
            dimensionBody.addView(amounts)
            dimensionBody.addView(View(this.context).apply { setBackgroundColor(Palette.divider) },
                LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(1)))
            budgetBody.addView(dimensionBody)
        }
        field(budgetBody, R.string.ui_policy_no_progress, "soft.no_progress_review_windows", soft.get("no_progress_review_windows"))
        val emergencyBody = section(R.string.ui_policy_emergency, {
            "活跃 ${current("emergency.max_active_seconds")} 秒 · 交互等待 ${current("emergency.interaction_timeout_seconds")} 秒" })
        field(emergencyBody, R.string.ui_policy_active_seconds, "emergency.max_active_seconds", emergency.get("max_active_seconds"), decimal = true)
        field(emergencyBody, R.string.ui_policy_wait_seconds, "emergency.interaction_timeout_seconds", emergency.get("interaction_timeout_seconds"), decimal = true)
        field(emergencyBody, R.string.ui_policy_failed_batches, "emergency.max_consecutive_failed_tool_batches", emergency.get("max_consecutive_failed_tool_batches"))
        field(emergencyBody, R.string.ui_policy_crash_fuse, "emergency.crash_loop_fuse_count", emergency.get("crash_loop_fuse_count"))
        field(emergencyBody, R.string.ui_policy_wait_review, "emergency.default_wait_review_milliseconds", emergency.opt("default_wait_review_milliseconds"), optional = true)
        cotEnabled = Switch(this.context).apply {
            tag = "runtime-policy:conversation_debug.cot_enabled"; isSaveEnabled = false
            text = resources.getString(R.string.ui_policy_cot)
            SettingsLayout.text(this, profile, 14); minimumHeight = dp(profile.touchTarget)
            isChecked = value.getJSONObject("conversation_debug").getBoolean("cot_enabled")
            setOnCheckedChangeListener { _, _ -> markDirty() }
        }.also { section(R.string.ui_policy_debug, {
            if (cotEnabled?.isChecked == true) "思维链调试已开启" else "思维链调试已关闭" }).addView(it,
            LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)) }
        dirty = false; unknown = false
        retainedDraft?.let { retained ->
            val values = retained.getJSONObject("fields")
            fields.forEach { (key, field) -> if (values.has(key)) field.setText(values.getString(key)) }
            revision = retained.getLong("revision")
            cotEnabled?.isChecked = retained.getBoolean("cot_enabled")
            dirty = retained.getBoolean("dirty"); unknown = retained.getBoolean("unknown")
        }
        retainedDraft = null
        updateSummaries()
        status.text = if (unknown) resources.getString(R.string.ui_policy_unknown)
            else if (dirty) "有未保存修改" else "已读取当前参数"
        status.setTextColor(if (unknown) UiSemantics.Tone.ATTENTION.ink else Palette.muted)
    }

    private fun validateSnapshot(value: JSONObject, context: JSONObject, soft: JSONObject, emergency: JSONObject) {
        fun integer(item: Any?) = item is Int || item is Long
        require(integer(value.opt("revision")) && value.getLong("revision") >= 0)
        require(value.getJSONObject("conversation_debug").get("cot_enabled") is Boolean)
        fun numeric(source: JSONObject, key: String, decimal: Boolean = false, optional: Boolean = false) {
            val item = source.opt(key)
            if (optional && (item == null || item == JSONObject.NULL)) return
            require(if (decimal) item is Number && item.toDouble().isFinite() else integer(item))
        }
        for (key in listOf("max_context_tokens", "reserved_output_tokens", "max_transcript_bytes")) numeric(context, key)
        numeric(context, "compaction_target_ratio", decimal = true)
        for (kind in listOf("initial", "renewal")) {
            val budget = soft.getJSONObject(kind)
            dimensions.forEach { numeric(budget, it) }
        }
        numeric(soft, "no_progress_review_windows")
        numeric(emergency, "max_active_seconds", decimal = true)
        numeric(emergency, "interaction_timeout_seconds", decimal = true)
        numeric(emergency, "max_consecutive_failed_tool_batches")
        numeric(emergency, "crash_loop_fuse_count")
        numeric(emergency, "default_wait_review_milliseconds", optional = true)
        val hard = emergency.getJSONObject("default_hard_limits")
        require(hard.keys().asSequence().all { it in dimensions })
        dimensions.forEach { numeric(hard, it, optional = true) }
    }

    private fun section(title: Int, summary: () -> String, expanded: Boolean = false): LinearLayout {
        val content = LinearLayout(context).apply { orientation = VERTICAL; visibility = if (expanded) VISIBLE else GONE }
        val heading = LinearLayout(context).apply {
            orientation = VERTICAL
            tag = "runtime-policy:section:$title"
            minimumHeight = dp(profile.touchTarget); gravity = Gravity.CENTER_VERTICAL; isFocusable = true
            setPadding(0, gap(10), 0, gap(8))
        }
        val titleView = label(context.getString(title)).apply {
            SettingsLayout.text(this, profile, 16); setTypeface(typeface, Typeface.BOLD)
            setPadding(0, 0, 0, gap(4)); setAccessibilityHeading(true)
        }
        val summaryView = label("").apply {
            textSize = profile.font(13); setTextColor(Palette.muted); setPadding(0, 0, 0, 0)
            tag = "runtime-policy:summary:$title"
        }
        fun updateExpansion() {
            val visible = content.visibility == VISIBLE
            titleView.setCompoundDrawablesRelativeWithIntrinsicBounds(0, 0,
                if (visible) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_chevron_right, 0)
            heading.contentDescription = context.getString(title) + "，" + summaryView.text + if (visible) "，已展开" else "，已收起"
        }
        heading.addView(titleView); heading.addView(summaryView)
        summaries.add {
            val value = summary()
            if (summaryView.text.toString() != value) summaryView.text = value
            updateExpansion()
        }
        heading.setOnClickListener { content.visibility = if (content.visibility == VISIBLE) GONE else VISIBLE; updateExpansion() }
        updateExpansion()
        body.addView(heading); body.addView(content)
        body.addView(View(context).apply { setBackgroundColor(Palette.divider) }, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(1)))
        return content
    }

    private fun current(key: String) = fields[key]?.text?.toString()?.ifBlank { "未设" } ?: "-"
    private fun updateSummaries() { summaries.forEach { it() } }
    private fun markDirty() {
        dirty = true
        updateSummaries()
        if (!pending && !unknown) { status.text = "有未保存修改"; status.setTextColor(UiSemantics.Tone.ATTENTION.ink) }
    }

    private fun field(parent: LinearLayout, title: Int, key: String, value: Any?, decimal: Boolean = false, optional: Boolean = false) {
        val fieldLabel = label(context.getString(title)).apply { textSize = profile.font(13) }
        parent.addView(fieldLabel)
        val input = EditText(context).apply {
            id = View.generateViewId(); fieldLabel.labelFor = id
            tag = "runtime-policy:$key"; isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            inputType = InputType.TYPE_CLASS_NUMBER or if (decimal) InputType.TYPE_NUMBER_FLAG_DECIMAL else 0
            filters = arrayOf(InputFilter.LengthFilter(64)); SettingsLayout.input(this, profile); isSingleLine = true
            minimumHeight = dp(profile.touchTarget); setTextColor(Color.rgb(33, 38, 43))
            background = SettingsLayout.fieldBackground(context, profile)
            if (optional) setHint(R.string.ui_policy_unset)
            setText(if (value == null || value == JSONObject.NULL) "" else value.toString())
            addTextChangedListener(object : android.text.TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) { markDirty() }
                override fun afterTextChanged(s: android.text.Editable?) {}
            })
        }
        fields[key] = input
        parent.addView(input, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = gap(8) })
    }

    private fun save() {
        if (!save.isEnabled) return
        try {
            val groups = mapOf("context" to JSONObject(), "initial" to JSONObject(), "renewal" to JSONObject(),
                "hard" to JSONObject(), "soft" to JSONObject(), "emergency" to JSONObject())
            for ((key, field) in fields) {
                val (group, name) = key.split('.', limit = 2)
                val raw = field.text.toString().trim()
                if (raw.isEmpty() && group == "hard") continue
                val value: Any = if (raw.isEmpty() && name == "default_wait_review_milliseconds") JSONObject.NULL
                    else if (name in setOf("compaction_target_ratio", "max_active_seconds", "interaction_timeout_seconds"))
                        raw.toDouble().also { require(it.isFinite()) } else raw.toLong()
                groups.getValue(group).put(name, value)
            }
            groups.getValue("soft").put("initial", groups.getValue("initial")).put("renewal", groups.getValue("renewal"))
            groups.getValue("emergency").put("default_hard_limits", groups.getValue("hard"))
            val payload = JSONObject().put("expected_revision", revision).put("context_limits", groups.getValue("context"))
                .put("soft_budget", groups.getValue("soft")).put("emergency_boundaries", groups.getValue("emergency"))
                .put("conversation_debug", JSONObject().put("cot_enabled", requireNotNull(cotEnabled).isChecked))
            submitUpdate(payload)
        } catch (_: Exception) { status.setText(R.string.ui_policy_invalid) }
    }

    private fun confirmRestore() {
        if (!restore.isEnabled) return
        val ticket = generation
        val expected = revision
        dialog = AlertDialog.Builder(context).setTitle(R.string.ui_settings_restore_defaults)
            .setMessage(R.string.ui_policy_restore_confirm)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.ui_settings_restore_defaults) { _, _ ->
                if (restore.isEnabled && generation == ticket && revision == expected)
                    submitUpdate(JSONObject().put("expected_revision", expected).put("reset_defaults", true))
            }.show().also { SettingsLayout.dialog(it, profile) }
    }

    private fun submitUpdate(payload: JSONObject) {
        val expected = payload.getLong("expected_revision")
        request("update", payload) { value ->
            val receipt = value.getJSONObject("receipt")
            require(receipt.getBoolean("accepted") && receipt.getLong("expected_revision") == expected &&
                receipt.getLong("actual_revision") == expected + 1)
            val settings = value.getJSONObject("settings")
            require(settings.getLong("revision") == receipt.getLong("actual_revision"))
            render(settings)
        }
    }

    private fun label(value: String) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile); setTextColor(Palette.ink)
        setPadding(0, gap(8), 0, gap(6))
    }
    private fun background(fill: Int) = GradientDrawable().apply {
        setColor(fill); cornerRadius = dp(profile.corner).toFloat(); setStroke(dp(1), Palette.divider)
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    private fun gap(value: Int) = dp(profile.spacing(value))

    fun checkpoint(): JSONObject? {
        val source = scope ?: return null
        if (source != currentScope()) return null
        if (fields.isEmpty()) return retainedDraft?.let { JSONObject(it.toString()) }
        val values = JSONObject()
        fields.forEach { (key, field) -> values.put(key, field.text.toString()) }
        return JSONObject().put("scope", source).put("revision", revision).put("fields", values)
            .put("cot_enabled", cotEnabled?.isChecked == true).put("dirty", dirty)
            .put("unknown", unknown || pendingOperation == "update")
    }

    fun release() {
        generation++; dialog?.dismiss(); dialog = null
        fields.clear(); summaries.clear(); cotEnabled = null; body.removeAllViews(); scope = null
        pending = false; pendingOperation = null; foreground = false
        loaded = false; dirty = false; unknown = false; retainedDraft = null
        status.setText(R.string.ui_persona_disconnected); availability()
    }
    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }
}
