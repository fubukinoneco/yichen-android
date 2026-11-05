package com.yichen.android

import android.content.Context
import android.app.AlertDialog
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.text.Editable
import android.text.InputFilter
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.ImageButton
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONObject

/** Original six-field state plus separate human drafts and protected CAS saves. */
internal class NotebookPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
) : LinearLayout(context), SettingsPageHeaderProvider {
    private val keys = listOf("current_inner_state", "ideas_and_wishes", "temporary_memo",
        "self_reflection_reference", "interests_and_arrangements", "emotion_calibration")
    private var scope: String? = null
    private var generation = 0L
    private var pending = false
    private var loaded = false
    private var foreground = false
    private var readBlocked = false
    private var rows = emptyList<JSONObject>()
    private var selectedKey = keys.first()
    private data class Draft(var revision: Long, var baseContent: String, var baseReason: String,
        var content: String, var reason: String, var review: Boolean = false,
        var unknown: Boolean = false, var fresh: Boolean = true) {
        fun dirty() = content != baseContent || reason != baseReason
    }
    private val drafts = linkedMapOf<String, Draft>()
    private var rendering = false
    private var editing = false
    private var dialog: AlertDialog? = null
    private var pendingSecret: JSONObject? = null
    private var pendingWriteKey: String? = null
    private val state = label("", "status")
    private val selector = Spinner(context).apply {
        id = View.generateViewId()
        tag = "notebook:field"; minimumHeight = dp(profile.touchTarget)
        isSaveEnabled = false; isSaveFromParentEnabled = false
    }
    private val refresh = Button(context).apply {
        tag = "notebook:refresh"; setText(R.string.ui_persona_refresh)
        setTextColor(Palette.accent)
        contentDescription = context.getString(R.string.ui_persona_refresh); tooltipText = contentDescription
        setBackgroundColor(Color.TRANSPARENT); setOnClickListener { read() }
        SettingsLayout.command(this, profile)
    }
    private val detail = LinearLayout(context).apply { orientation = VERTICAL; tag = "notebook:detail" }
    private val committed = LinearLayout(context).apply { orientation = VERTICAL; tag = "notebook:committed" }
    private val draftBody = LinearLayout(context).apply { orientation = VERTICAL; tag = "notebook:draft-body" }
    private val heading = label("", "heading", true)
    private val guidance = label("", "guidance")
    private val metadata = label("", "metadata")
    private val content = label("", "content").apply { setTextIsSelectable(true) }
    private val reasonTitle = label(context.getString(R.string.ui_notebook_read_reason), "reason-title", true)
    private val reason = label("", "reason").apply { setTextIsSelectable(true) }
    private val expression = label("", "expression-scope")
    private val prompt = label("", "prompt").apply { setTextIsSelectable(true) }
    private val promptState = label("", "prompt-status")
    private val promptToggle = ImageButton(context).apply {
        tag = "notebook:prompt-toggle"; setImageResource(R.drawable.ic_ui_chevron_down)
        contentDescription = context.getString(R.string.ui_notebook_read_prompt); tooltipText = contentDescription
        setBackgroundColor(Color.TRANSPARENT)
        SettingsLayout.icon(this, profile)
        setOnClickListener { if (active() && !pending) prompt.visibility = if (prompt.visibility == View.VISIBLE) View.GONE else View.VISIBLE }
    }
    private val fieldState = label("", "draft-status")
    private val retainedDraftState = label("", "retained-draft-status")
    private val editor = edit("editor", 16384)
    private val reasonEditorTitle = label(context.getString(R.string.ui_notebook_read_reason), "reason-editor-title")
    private val reasonEditor = edit("reason-editor", 4096)
    private val save = icon(R.drawable.ic_ui_check, R.string.ui_notebook_edit_save, "save") { confirmSave() }
    private val reconcile = icon(R.drawable.ic_ui_network, R.string.ui_notebook_edit_reconcile, "reconcile") { reconcileDraft() }
    private val discard = icon(R.drawable.ic_ui_x, R.string.ui_notebook_edit_discard, "discard") { discardDraft() }
    private val editToggle = icon(R.drawable.ic_ui_pencil, R.string.ui_notebook_edit_draft, "edit-toggle") {
        if (active() && !pending && rows.isNotEmpty()) { editing = !editing; controls() }
    }

    init {
        tag = "notebook:page"; orientation = VERTICAL
        isSaveEnabled = false; isSaveFromParentEnabled = false
        val header = SettingsActionRow(context, profile)
        header.addView(selector,
            LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        header.addView(refresh, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
        addView(label(context.getString(R.string.ui_notebook_read_field), "field-label").apply { labelFor = selector.id })
        addView(header); addView(state)
        detail.addView(SettingsActionRow(context, profile).apply {
            addView(heading, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            addView(editToggle, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        })
        detail.addView(retainedDraftState)
        committed.addView(content); committed.addView(reasonTitle); committed.addView(reason); committed.addView(expression)
        detail.addView(committed)
        val editorHeader = SettingsActionRow(context, profile)
        editorHeader.addView(label(context.getString(R.string.ui_notebook_edit_draft), "draft-title", true).apply { labelFor = editor.id },
            LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        listOf(save, reconcile, discard).forEach { editorHeader.addView(it, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))) }
        draftBody.addView(editorHeader); draftBody.addView(fieldState); draftBody.addView(guidance); draftBody.addView(editor)
        reasonEditorTitle.labelFor = reasonEditor.id
        draftBody.addView(reasonEditorTitle); draftBody.addView(reasonEditor)
        detail.addView(draftBody); detail.addView(metadata)
        addView(detail)
        val promptHeader = SettingsActionRow(context, profile)
        promptHeader.addView(promptState, LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        promptHeader.addView(promptToggle, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        addView(promptHeader); addView(prompt); prompt.visibility = View.GONE
        selector.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onNothingSelected(parent: AdapterView<*>?) {}
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                if (!readBlocked && !pending && foreground && currentScope() == scope) rows.getOrNull(position)?.let {
                    selectedKey = it.getString("field_key"); renderField(it)
                }
            }
        }
        detail.visibility = View.GONE
        state.setText(R.string.ui_notebook_read_disconnected); controls()
    }

    override fun takeHeaderRefresh(): View = refresh.also {
        (it.parent as? ViewGroup)?.removeView(it)
    }

    fun project(value: String?, retainedDraft: JSONObject? = null) {
        if (value != scope) {
            release(); scope = value
            if (value != null && retainedDraft?.optString("scope") == value) restoreDraft(retainedDraft)
        }
        controls()
        if (readBlocked) UiSemantics.status(state, profile, context.getString(R.string.ui_memory_organizing), UiSemantics.Tone.ATTENTION)
        if (active() && !loaded) read()
    }

    fun setForeground(value: Boolean) {
        if (foreground == value) return
        foreground = value
        if (!value) {
            generation++
            pendingWriteKey?.let { key -> drafts[key]?.let { it.review = true; it.unknown = true; it.fresh = false } }
            if (pending) loaded = false
            pending = false; pendingWriteKey = null
            pendingSecret?.remove("password"); pendingSecret = null
            dismissDialog()
        }
        controls()
        if (active() && !loaded) read()
    }

    fun setReadBlocked(value: Boolean) {
        if (readBlocked == value) return
        readBlocked = value; loaded = false
        // A visual lock invalidates reads, not the receipt of an admitted save.
        if (pendingWriteKey == null) { generation++; pending = false }
        dismissDialog()
        selector.visibility = if (value) GONE else VISIBLE
        detail.visibility = GONE; prompt.visibility = GONE; promptState.text = ""
        state.text = if (value) context.getString(R.string.ui_memory_organizing) else ""
        if (value) UiSemantics.status(state, profile, state.text, UiSemantics.Tone.ATTENTION)
        controls()
        if (active() && !loaded && !pending) read()
    }

    private fun active() = !readBlocked && foreground && scope != null && currentScope() == scope

    private fun controls() {
        refresh.isEnabled = active() && !pending
        selector.isEnabled = active() && !pending && rows.isNotEmpty()
        promptToggle.isEnabled = active() && !pending && prompt.text.isNotEmpty()
        val draft = drafts[selectedKey]
        editor.isEnabled = active() && !pending && draft != null && rows.isNotEmpty()
        reasonEditor.isEnabled = editor.isEnabled
        save.isEnabled = editor.isEnabled && dialog == null && draft?.let { it.dirty() && !it.review } == true
        reconcile.isEnabled = editor.isEnabled && draft?.let { it.review && it.fresh } == true
        discard.isEnabled = editor.isEnabled && draft?.let { it.dirty() && !it.review } == true
        save.visibility = if (draft?.review == true) GONE else VISIBLE
        reconcile.visibility = if (draft?.review == true) VISIBLE else GONE
        discard.visibility = if (draft?.let { it.dirty() && !it.review } == true) VISIBLE else GONE
        retainedDraftState.visibility = if (!editing && draft?.let { it.dirty() || it.review } == true) VISIBLE else GONE
        editToggle.isEnabled = editor.isEnabled
        editToggle.setImageResource(if (editing) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_pencil)
        editToggle.contentDescription = context.getString(if (editing) R.string.ui_memory_body_view else R.string.ui_notebook_edit_draft)
        editToggle.tooltipText = editToggle.contentDescription
        committed.visibility = if (editing) GONE else VISIBLE
        draftBody.visibility = if (editing) VISIBLE else GONE
    }

    private fun read() {
        val source = scope ?: return
        if (!active() || pending) return
        loaded = true; pending = true; controls()
        detail.visibility = View.GONE; prompt.visibility = View.GONE; promptState.text = ""
        state.setText(R.string.ui_notebook_read_loading)
        val ticket = ++generation
        invoke("read", JSONObject()) { value, error ->
            if (readBlocked || generation != ticket || scope != source || currentScope() != source || !foreground) return@invoke
            pending = false
            val failure = error ?: value?.optJSONObject("_host_error")?.optString("code")
            if (value == null || !failure.isNullOrBlank()) {
                clearProjection()
                state.text = context.getString(R.string.ui_notebook_read_failure, failure ?: "component.operation_failed")
            } else {
                try { render(value) }
                catch (_: Exception) { clearProjection(); state.setText(R.string.ui_notebook_read_invalid) }
            }
            controls()
        }
    }

    private fun render(value: JSONObject, savedKey: String? = null) {
        val records = value.getJSONArray("rows")
        check((value.opt("total") is Int || value.opt("total") is Long) && value.getLong("total") == keys.size.toLong())
        check(records.length() == keys.size)
        val next = (0 until records.length()).map { records.getJSONObject(it) }
        check(next.map { it.getString("field_key") }.toSet() == keys.toSet())
        next.forEach {
            check(it.opt("content") is String && it.opt("display_name") is String && it.opt("guidance") is String)
            check((it.opt("revision") is Int || it.opt("revision") is Long) && it.getLong("revision") >= 0)
            check(it.has("reason") && (it.isNull("reason") || it.opt("reason") is String))
            check(it.has("modified_at") && (it.isNull("modified_at") || it.opt("modified_at") is String))
            check(it.opt("modified_by") is String)
            val expressions = it.getJSONArray("expression_scope")
            for (index in 0 until expressions.length()) check(expressions.get(index) is String)
        }
        val projected = value.getJSONObject("prompt")
        check(projected.getString("section") == "notebook" && projected.getString("source") == "configuration")
        check(projected.getString("state") in setOf("available", "unavailable"))
        if (projected.getString("state") == "available") check(projected.opt("content") is String)
        rows = keys.map { key -> JSONObject(next.first { it.getString("field_key") == key }.toString()) }
        rows.forEach { row ->
            val key = row.getString("field_key")
            val draft = drafts[key]
            if (draft == null || key == savedKey || !draft.dirty() && !draft.review) drafts[key] = draftFrom(row)
            else {
                if (draft.revision != row.getLong("revision")) draft.review = true
                draft.fresh = true
            }
        }
        selector.adapter = object : ArrayAdapter<String>(context, android.R.layout.simple_spinner_dropdown_item,
            rows.map { it.getString("display_name") }) {
            override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
                super.getView(position, convertView, parent).apply {
                    (this as? TextView)?.apply {
                        SettingsLayout.choiceItem(this, profile)
                    }
                    minimumHeight = dp(profile.touchTarget)
                }
            override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View =
                super.getDropDownView(position, convertView, parent).apply {
                    (this as? TextView)?.let { SettingsLayout.choiceItem(it, profile) }
                    minimumHeight = dp(profile.touchTarget)
                }
        }
        val index = keys.indexOf(selectedKey).coerceAtLeast(0)
        selector.setSelection(index, false); renderField(rows[index]); detail.visibility = if (readBlocked) GONE else VISIBLE
        if (projected.getString("state") == "available") {
            prompt.text = projected.getString("content")
            promptState.setText(R.string.ui_notebook_read_prompt)
        } else {
            prompt.text = ""; promptState.setText(R.string.ui_persona_prompt_unavailable)
        }
        if (!readBlocked) UiSemantics.status(state, profile, context.getString(R.string.ui_notebook_read_ready), UiSemantics.Tone.NEUTRAL)
    }

    private fun renderField(row: JSONObject) {
        heading.text = row.getString("display_name"); guidance.text = row.getString("guidance")
        metadata.text = context.getString(R.string.ui_notebook_read_revision, row.getLong("revision")) + " · " +
            context.getString(R.string.ui_notebook_read_author, row.getString("modified_by")) +
            if (row.isNull("modified_at")) "" else "\n" + context.getString(R.string.ui_notebook_read_time, row.getString("modified_at"))
        content.text = row.getString("content").ifEmpty { context.getString(R.string.ui_memory_none) }
        content.setTextColor(if (row.getString("content").isEmpty()) UiSemantics.Tone.NEUTRAL.ink else Palette.ink)
        val emotion = row.getString("field_key") == "emotion_calibration"
        reasonTitle.visibility = if (emotion) View.VISIBLE else View.GONE
        reason.visibility = reasonTitle.visibility; expression.visibility = reasonTitle.visibility
        reason.text = if (row.isNull("reason")) "" else row.getString("reason")
        val scopes = row.getJSONArray("expression_scope")
        expression.text = if (scopes.length() == 0) "" else context.getString(R.string.ui_notebook_read_expression,
            (0 until scopes.length()).joinToString(", ") { scopes.getString(it) })
        rendering = true
        val draft = drafts.getValue(row.getString("field_key"))
        editing = draft.dirty() || draft.review
        editor.setText(draft.content); reasonEditor.setText(draft.reason)
        rendering = false
        reasonEditorTitle.visibility = reasonTitle.visibility; reasonEditor.visibility = reasonTitle.visibility
        renderDraftState(); controls()
    }

    private fun draftFrom(row: JSONObject): Draft {
        val actualReason = if (row.isNull("reason")) "" else row.getString("reason")
        return Draft(row.getLong("revision"), row.getString("content"), actualReason, row.getString("content"), actualReason)
    }

    private fun renderDraftState() {
        val draft = drafts[selectedKey] ?: return
        val label = context.getString(when {
            draft.unknown -> R.string.ui_notebook_edit_unknown
            draft.review -> R.string.ui_notebook_edit_conflict
            draft.dirty() -> R.string.ui_notebook_edit_dirty
            else -> R.string.ui_notebook_edit_committed
        }, draft.revision)
        val tone = when {
            draft.unknown || draft.review -> UiSemantics.Tone.ATTENTION
            draft.dirty() -> UiSemantics.Tone.INFO
            else -> UiSemantics.Tone.NEUTRAL
        }
        UiSemantics.status(fieldState, profile, label, tone)
        UiSemantics.status(retainedDraftState, profile, label, tone)
    }

    private fun reconcileDraft() {
        val source = scope ?: return
        val key = selectedKey
        val draft = drafts[key] ?: return
        if (!active() || pending || !draft.review || !draft.fresh || dialog != null) return
        showConfirmation(R.string.ui_notebook_edit_reconcile_confirm) {
            if (scope != source || currentScope() != source || !active() || pending || selectedKey != key) return@showConfirmation
            val row = rows.first { it.getString("field_key") == key }
            draft.revision = row.getLong("revision"); draft.baseContent = row.getString("content")
            draft.baseReason = if (row.isNull("reason")) "" else row.getString("reason")
            draft.review = false; draft.unknown = false
            renderDraftState(); controls()
        }
    }

    private fun discardDraft() {
        val source = scope ?: return
        val key = selectedKey
        val draft = drafts[key] ?: return
        if (!active() || pending || !draft.dirty() || draft.review || dialog != null) return
        showConfirmation(R.string.ui_notebook_edit_discard_confirm) {
            if (scope != source || currentScope() != source || !active() || pending || selectedKey != key) return@showConfirmation
            val row = rows.first { it.getString("field_key") == key }
            drafts[key] = draftFrom(row); renderField(row)
        }
    }

    private fun showConfirmation(message: Int, action: () -> Unit) {
        lateinit var shown: AlertDialog
        shown = AlertDialog.Builder(context).setMessage(message)
            .setNegativeButton(android.R.string.cancel, null).setPositiveButton(android.R.string.ok) { _, _ ->
                if (dialog === shown && shown.isShowing) action()
            }.create()
        dialog = shown
        shown.setOnDismissListener { if (dialog === shown) { dialog = null; controls() } }
        shown.show(); controls()
    }

    private fun confirmSave() {
        val source = scope ?: return
        val key = selectedKey
        val draft = drafts[key] ?: return
        if (!active() || pending || !draft.dirty() || draft.review || dialog != null) return
        val body = LinearLayout(context).apply { orientation = VERTICAL; setPadding(gap(16), gap(8), gap(16), gap(8)) }
        body.addView(label(rows.first { it.getString("field_key") == key }.getString("display_name"), "save-field", true))
        val passwordLabel = label(context.getString(R.string.ui_identity_password), "password-label")
        body.addView(passwordLabel)
        val password = edit("password", 1024, secret = true)
        passwordLabel.labelFor = password.id
        body.addView(password)
        val shown = AlertDialog.Builder(context).setTitle(R.string.ui_notebook_edit_save).setView(SettingsLayout.dialogContent(context, body))
            .setNegativeButton(android.R.string.cancel, null).setPositiveButton(android.R.string.ok, null).create()
        dialog = shown
        shown.setOnDismissListener { password.text.clear(); if (dialog === shown) { dialog = null; controls() } }
        shown.show(); SettingsLayout.dialog(shown, profile); controls()
        shown.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            if (dialog !== shown || !shown.isShowing || scope != source || currentScope() != source || !active() || pending || selectedKey != key || draft.review) {
                shown.dismiss(); return@setOnClickListener
            }
            if (password.text.isEmpty()) { password.error = context.getString(R.string.ui_identity_fields_required); return@setOnClickListener }
            val payload = JSONObject().put("field_key", key).put("content", draft.content)
                .put("expected_revision", draft.revision).put("password", password.text.toString())
            if (key == "emotion_calibration") payload.put("reason", draft.reason)
            password.text.clear(); shown.dismiss(); write(key, payload)
        }
    }

    private fun write(key: String, payload: JSONObject) {
        val source = scope
        if (source == null || !active() || pending) { payload.remove("password"); return }
        pending = true; pendingWriteKey = key; pendingSecret = payload; controls()
        state.setText(R.string.ui_notebook_edit_saving)
        val ticket = ++generation
        invoke("save", payload) { value, error ->
            payload.remove("password")
            if (generation != ticket || scope != source || currentScope() != source || !foreground) return@invoke
            pending = false; pendingWriteKey = null; pendingSecret = null
            val failure = error ?: value?.optJSONObject("_host_error")?.optString("code")
            if (value == null || !failure.isNullOrBlank()) {
                val code = failure ?: "mobile.notebook.write_unknown"
                val draft = drafts.getValue(key)
                if (code == "notebook.active_note_revision_conflict") { draft.review = true; draft.fresh = false }
                else if (code !in setOf("xingshi.formal.notebook_save_invalid", "xingshi.formal.notebook_save_reauth_failed",
                        "mobile.notebook.authorization_failed", "mobile.notebook.owner_unavailable",
                        "xingshi.formal.read_deferred_organizing")) {
                    draft.review = true; draft.unknown = true; draft.fresh = false
                }
                state.text = context.getString(R.string.ui_notebook_read_failure, code)
            } else {
                val preserved = drafts.mapValues { it.value.copy() }
                try {
                    val result = value.getJSONObject("result")
                    check(result.getBoolean("applied") && result.getJSONObject("row").getString("field_key") == key)
                    check(value.getString("candidate_sha256").matches(Regex("[a-f0-9]{64}")))
                    check(value.getString("reauth_receipt_id").isNotEmpty())
                    render(result, key)
                } catch (_: Exception) {
                    drafts.clear(); drafts.putAll(preserved)
                    drafts.getValue(key).let { it.review = true; it.unknown = true; it.fresh = false }
                    state.setText(R.string.ui_notebook_edit_write_unknown)
                }
            }
            if (readBlocked) {
                loaded = false; detail.visibility = GONE; prompt.visibility = GONE; promptState.text = ""
                val message = if (!drafts.getValue(key).dirty() && !drafts.getValue(key).review)
                    R.string.ui_notebook_saved_locked else R.string.ui_memory_organizing
                UiSemantics.status(state, profile, context.getString(message), UiSemantics.Tone.ATTENTION)
            }
            renderDraftState(); controls()
            if (active() && !loaded && !pending) read()
        }
    }

    private fun dismissDialog() { val shown = dialog; dialog = null; shown?.dismiss() }

    fun hasUnsavedChanges() = drafts.values.any { it.dirty() || it.review }

    fun checkpoint(): JSONObject? {
        val source = scope ?: return null
        if (source != currentScope()) return null
        val retained = JSONObject()
        drafts.filter { (key, draft) -> draft.dirty() || draft.review || key == pendingWriteKey }.forEach { (key, draft) ->
            val interruptedWrite = key == pendingWriteKey
            retained.put(key, JSONObject().put("revision", draft.revision)
                .put("base_content", draft.baseContent).put("base_reason", draft.baseReason)
                .put("content", draft.content).put("reason", draft.reason)
                .put("review", draft.review || interruptedWrite).put("unknown", draft.unknown || interruptedWrite)
                .put("fresh", draft.fresh && !interruptedWrite))
        }
        return JSONObject().put("scope", source).put("selected_key", selectedKey).put("drafts", retained)
    }

    private fun restoreDraft(value: JSONObject) {
        selectedKey = value.optString("selected_key").takeIf { it in keys } ?: keys.first()
        val retained = value.getJSONObject("drafts")
        for (key in keys) retained.optJSONObject(key)?.let {
            drafts[key] = Draft(it.getLong("revision"), it.getString("base_content"), it.getString("base_reason"),
                it.getString("content"), it.getString("reason"), it.getBoolean("review"),
                it.getBoolean("unknown"), it.getBoolean("fresh"))
        }
    }

    private fun clearProjection() {
        rows = emptyList(); selector.adapter = null; detail.visibility = View.GONE
        listOf(heading, guidance, metadata, content, reason, expression, prompt, promptState).forEach { it.text = "" }
        prompt.visibility = View.GONE
    }

    private fun edit(key: String, limit: Int, secret: Boolean = false) = EditText(context).apply {
        id = View.generateViewId()
        tag = "notebook:$key"; isSaveEnabled = false; isSaveFromParentEnabled = false
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
        inputType = InputType.TYPE_CLASS_TEXT or if (secret) InputType.TYPE_TEXT_VARIATION_PASSWORD else InputType.TYPE_TEXT_FLAG_MULTI_LINE
        SettingsLayout.input(this, profile); gravity = Gravity.TOP or Gravity.START
        if (!secret) {
            minLines = if (key == "editor") 6 else 3
            maxLines = Int.MAX_VALUE; isVerticalScrollBarEnabled = false
        }
        filters = arrayOf(InputFilter { source, start, end, dest, dstart, dend ->
            val available = limit - Character.codePointCount(dest, 0, dest.length) + Character.codePointCount(dest, dstart, dend)
            if (Character.codePointCount(source, start, end) <= available) null
            else if (available <= 0) "" else source.subSequence(start, Character.offsetByCodePoints(source, start, available))
        })
        setTextColor(Palette.ink); background = SettingsLayout.fieldBackground(context, profile)
        if (!secret) addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                if (rendering) return
                drafts[selectedKey]?.let { if (key == "editor") it.content = s.toString() else it.reason = s.toString() }
                editing = true
                renderDraftState(); controls()
            }
            override fun afterTextChanged(s: Editable?) {}
        })
    }

    private fun icon(image: Int, title: Int, key: String, action: () -> Unit) = ImageButton(context).apply {
        tag = "notebook:$key"; setImageResource(image); contentDescription = context.getString(title); tooltipText = contentDescription
        setBackgroundColor(Color.TRANSPARENT); setOnClickListener { action() }
        SettingsLayout.icon(this, profile)
    }

    private fun label(value: String, key: String, strong: Boolean = false) = TextView(context).apply {
        tag = "notebook:$key"; text = value
        SettingsLayout.text(this, profile, if (key in setOf("metadata", "guidance", "field-label", "password-label", "reason-editor-title")) 13 else 16)
        isSaveEnabled = false; isSaveFromParentEnabled = false
        setTextColor(if (key in setOf("metadata", "guidance", "field-label", "password-label", "reason-editor-title"))
            UiSemantics.Tone.NEUTRAL.ink else Palette.ink)
        setPadding(0, gap(if (key == "heading") 16 else 6), 0, gap(if (key == "content") 12 else 4))
        if (strong) setTypeface(typeface, android.graphics.Typeface.BOLD)
    }

    fun release() {
        generation++; pending = false; loaded = false; scope = null; selectedKey = keys.first(); pendingWriteKey = null
        editing = false
        pendingSecret?.remove("password"); pendingSecret = null; dismissDialog(); drafts.clear()
        rendering = true; editor.text.clear(); reasonEditor.text.clear(); rendering = false; fieldState.text = ""
        clearProjection(); state.setText(R.string.ui_notebook_read_disconnected); controls()
    }

    override fun onDetachedFromWindow() { setForeground(false); release(); super.onDetachedFromWindow() }
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    private fun gap(value: Int) = dp(profile.spacing(value))
}
