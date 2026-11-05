package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.text.InputFilter
import android.text.InputType
import android.text.SpannableString
import android.text.Spanned
import android.text.style.AbsoluteSizeSpan
import android.view.MotionEvent
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Spinner
import android.widget.ArrayAdapter
import android.widget.AdapterView
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.RadioButton
import android.widget.RadioGroup
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.LayerDrawable
import android.graphics.drawable.StateListDrawable
import java.text.DateFormat
import java.util.Date
import java.time.LocalDate
import org.json.JSONArray
import org.json.JSONObject

/** Original candidate/vote/adoption workflow, with a separate user-only display-information port. */
internal class PersonaPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
    private val currentPersonId: () -> String? = { null },
    private val selectAvatar: ((String?, Int?) -> Unit) -> Unit = { reply ->
        reply(null, R.string.ui_persona_avatar_unavailable)
    },
    private val displayInvoke: ((String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit)? = null,
) : LinearLayout(context), SettingsPageHeaderProvider {
    private var scope: String? = null
    private var generation = 0L
    private var pending = false
    private var pendingOperation: String? = null
    private var loaded = false
    private var dialog: AlertDialog? = null
    private var promptPreview: PersonaPromptPreview? = null
    private var promptReadGeneration: Long? = null
    private var pendingSecret: JSONObject? = null
    private var offset = 0L
    private var section = "editor"
    private var dirty = false
    private var createUnknown = false
    private var combinedSaving = false
    private var submittedProposalId: String? = null
    private var retainedDraft: JSONObject? = null
    private var editorDraft: (() -> JSONObject)? = null
    private var displayGeneration = 0L
    private var displayPending = false
    private var displaySaving = false
    private var displayReadAttempted = false
    private var displayLoaded = false
    private var displayReadRequired = false
    private var displayRevision: Long? = null
    private var displayDirty = false
    private var displayBirthday = ""
    private var displayRemark = ""
    private var displayBaseBirthday = ""
    private var displayBaseRemark = ""
    private var displayMessage = ""
    private var displayBirthdayField: EditText? = null
    private var displayRemarkField: EditText? = null
    private val controls = mutableListOf<View>()
    private val fields = mutableListOf<EditText>()
    private val secretFields = mutableListOf<EditText>()
    private val status = label(context.getString(R.string.ui_persona_disconnected)).apply { tag = "persona:status" }
    private val refresh = tool(android.R.drawable.ic_popup_sync, R.string.ui_persona_refresh, "persona:refresh") { refreshAll() }
    private val headerToolbar = SettingsActionRow(context, profile)
    private var headerLifted = false
    private val tabs = SettingsChoiceGroup(context, profile).apply { tag = "persona:tabs" }
    private val tabViews = mutableMapOf<String, RadioButton>()
    private val proposalControls = mutableListOf<View>()
    private var proposalTotal = 0L
    private val editor = LinearLayout(context).apply { orientation = VERTICAL }
    private val proposals = LinearLayout(context).apply { orientation = VERTICAL }

    init {
        orientation = VERTICAL
        tag = "persona:page"
        headerToolbar.addView(status, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        headerToolbar.addView(refresh)
        addView(headerToolbar)
        status.addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) { updateHeaderStatus() }
            override fun afterTextChanged(s: android.text.Editable?) {}
        })
        for ((key, title) in listOf("editor" to R.string.ui_persona_tab_editor,
            "active" to R.string.ui_persona_tab_active, "history" to R.string.ui_persona_tab_history)) {
            val tab = RadioButton(context).apply {
                id = View.generateViewId(); tag = "persona:tab:$key"; setText(title)
                buttonDrawable = null; isSaveEnabled = false; gravity = Gravity.CENTER
                SettingsLayout.text(this, profile, 14); minimumHeight = dp(profile.touchTarget)
                setTextColor(Color.rgb(33, 38, 43)); setPadding(dp(4), dp(6), dp(4), dp(6))
                val selected = LayerDrawable(arrayOf(ColorDrawable(Color.TRANSPARENT), ColorDrawable(Color.rgb(0, 112, 97))))
                selected.setLayerGravity(1, Gravity.BOTTOM); selected.setLayerHeight(1, dp(2))
                background = StateListDrawable().apply {
                    addState(intArrayOf(android.R.attr.state_checked), selected)
                    addState(intArrayOf(), ColorDrawable(Color.TRANSPARENT))
                }
                setOnClickListener { if (!pending && !combinedSaving && section != key) { section = key; offset = 0; showSection(); if (key != "editor") readProposals() } }
            }
            tabViews[key] = tab
            tabs.addView(tab, RadioGroup.LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        }
        addView(tabs)
        addView(editor); addView(proposals); showSection()
    }

    override fun takeHeaderNavigation(): View {
        (tabs.parent as? ViewGroup)?.removeView(tabs)
        headerLifted = true; updateHeaderStatus()
        return tabs
    }

    override fun takeHeaderRefresh(): View {
        (refresh.parent as? ViewGroup)?.removeView(refresh)
        headerLifted = true; updateHeaderStatus()
        return refresh
    }

    private fun updateHeaderStatus() {
        headerToolbar.visibility = if (headerLifted && status.text.toString() == context.getString(R.string.ui_persona_ready)) GONE else VISIBLE
    }

    private fun showSection() {
        tabViews[section]?.isChecked = true
        editor.visibility = if (section == "editor") View.VISIBLE else View.GONE
        proposals.visibility = if (section == "editor") View.GONE else View.VISIBLE
    }

    fun project(value: String?, checkpoint: JSONObject? = null) {
        if (value != scope) {
            release(); scope = value; loaded = false
            retainedDraft = checkpoint?.takeIf { value != null && it.optString("scope") == value }
                ?.let { JSONObject(it.toString()) }
            restoreDisplay(retainedDraft?.optJSONObject("display_info"))
            submittedProposalId = retainedDraft?.optString("submitted_proposal_id")?.takeIf { it.isNotBlank() && it != "null" }
            offset = retainedDraft?.optLong("offset") ?: 0L
            section = retainedDraft?.optString("section")?.takeIf { it in tabViews } ?: "editor"
            showSection()
            status.setText(R.string.ui_persona_disconnected)
        }
        refresh.isEnabled = scope != null && !pending
        if (scope != null && !loaded) { loaded = true; read() }
        if (scope != null && !displayReadAttempted && !displayPending) readDisplay()
        refreshUnifiedControls()
    }

    private fun request(operation: String, payload: JSONObject, failed: (() -> Unit)? = null,
                        done: (JSONObject) -> Unit) {
        val source = scope
        if (source == null || pending || currentScope() != source) { payload.remove("password"); return }
        pending = true; pendingOperation = operation; refresh.isEnabled = false
        tabViews.values.forEach { it.isEnabled = false }
        fields.forEach { it.isEnabled = false }
        controls.forEach { it.isEnabled = false }
        status.setText(R.string.ui_persona_loading)
        refreshUnifiedControls()
        val ticket = ++generation
        invoke(operation, payload) { value, error ->
            payload.remove("password")
            if (generation != ticket || scope != source || currentScope() != source) return@invoke
            pending = false; pendingOperation = null; refresh.isEnabled = true
            tabViews.values.forEach { it.isEnabled = true }
            fields.forEach { it.isEnabled = true }
            controls.forEach { it.isEnabled = true }
            refreshProposalPaging()
            val failure = error ?: value?.optJSONObject("_host_error")?.optString("code")
            if (value == null || !failure.isNullOrBlank()) {
                status.text = context.getString(R.string.ui_persona_failure, failure ?: "component.operation_failed")
                failed?.invoke()
            } else {
                status.setText(R.string.ui_persona_ready)
                done(value)
            }
            refreshUnifiedControls()
        }
    }

    private fun refreshAll() {
        if (pending || combinedSaving || displayPending) return
        offset = 0; read(refreshDisplay = true)
    }

    private fun read(refreshDisplay: Boolean = false) {
        val load = {
            request("snapshot", JSONObject()) { value ->
                val retained = retainedDraft
                retainedDraft = null
                dirty = false; createUnknown = false
                renderEditor(value, retained); if (section != "editor") readProposals()
            }
            if (refreshDisplay) readDisplay()
        }
        if (dirty) dialog = AlertDialog.Builder(context).setMessage(R.string.ui_persona_discard)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(android.R.string.ok) { _, _ -> load() }.show()
        else load()
    }

    private fun renderEditor(value: JSONObject, retained: JSONObject? = null) {
        editor.removeAllViews(); fields.clear(); controls.clear()
        val base = retained?.getJSONObject("basic_persona") ?: value
        editor.addView(LinearLayout(context).apply {
            orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            addView(label(context.getString(R.string.ui_persona_basic), true), LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            addView(tool(R.drawable.ic_ui_info, R.string.ui_persona_prompt_open, "persona:prompt") {
                openPromptPreview(value)
            }.also { controls.add(it) })
        })
        val appearance = base.getJSONObject("appearance")
        val identityDetails = LinearLayout(context).apply { orientation = VERTICAL; tag = "persona:identity-details" }
        val aiName = identityInput(identityDetails, context.getString(R.string.ui_persona_name), appearance.getString("ai_name"),
            "persona:name", 32, false, governance = true)
        var avatar = appearance.optString("avatar_data_url").takeIf { !appearance.isNull("avatar_data_url") && it.isNotEmpty() }
        val avatarPreview = avatarView(avatar)
        avatarPreview.tag = "persona:avatar-preview"
        fun icon(resource: Int, title: Int, key: String) = ImageButton(context).apply {
            tag = key; setImageResource(resource); contentDescription = context.getString(title)
            tooltipText = contentDescription; setBackgroundColor(Color.TRANSPARENT)
            SettingsLayout.icon(this, profile, if (key == "persona:avatar-clear")
                UiSemantics.CommandRole.DANGER else UiSemantics.CommandRole.SECONDARY)
            controls.add(this)
        }
        val pickAvatar = icon(R.drawable.ic_ui_pencil, R.string.ui_persona_avatar_choose, "persona:avatar-choose")
        val clearAvatar = icon(R.drawable.ic_ui_x, R.string.ui_persona_avatar_clear, "persona:avatar-clear")
        pickAvatar.setOnClickListener {
            val source = scope ?: return@setOnClickListener
            if (pending || combinedSaving || currentScope() != source) return@setOnClickListener
            val ticket = ++generation
            pending = true; refresh.isEnabled = false
            tabViews.values.forEach { it.isEnabled = false }
            fields.forEach { it.isEnabled = false }; controls.forEach { it.isEnabled = false }
            status.setText(R.string.ui_persona_avatar_loading)
            refreshUnifiedControls()
            selectAvatar { selected, error ->
                if (generation != ticket || scope != source || currentScope() != source) return@selectAvatar
                pending = false; refresh.isEnabled = true
                tabViews.values.forEach { it.isEnabled = true }
                fields.forEach { it.isEnabled = true }; controls.forEach { it.isEnabled = true }
                refreshProposalPaging()
                if (error != null) status.setText(error) else {
                    status.setText(R.string.ui_persona_ready)
                    if (selected != null) { avatar = selected; dirty = true; showAvatar(avatarPreview, avatar) }
                }
                refreshUnifiedControls()
            }
        }
        clearAvatar.setOnClickListener {
            if (!pending && !combinedSaving) { avatar = null; dirty = true; showAvatar(avatarPreview, null) }
        }
        buildDisplayInfo(identityDetails)
        val portraitEdge = profile.touchTarget * 2 + profile.spacing(12)
        val portraitColumn = LinearLayout(context).apply {
            orientation = VERTICAL; gravity = Gravity.CENTER_HORIZONTAL; tag = "persona:portrait-group"
            avatarPreview.minimumHeight = dp(portraitEdge)
            avatarPreview.adjustViewBounds = true; avatarPreview.maxHeight = dp(portraitEdge)
            addView(avatarPreview, LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f))
            addView(LinearLayout(context).apply {
                orientation = HORIZONTAL; gravity = Gravity.CENTER
                addView(pickAvatar, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
                addView(clearAvatar, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
            }, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = dp(profile.spacing(4)) })
        }
        editor.addView(PersonaAlignedColumns(context).apply {
            orientation = HORIZONTAL; gravity = Gravity.TOP; tag = "persona:identity"
            addView(portraitColumn, LayoutParams(dp(portraitEdge), LayoutParams.WRAP_CONTENT).apply { marginEnd = dp(profile.spacing(12)) })
            addView(identityDetails, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        })
        val personality = field(editor, R.string.ui_persona_content, base.getString("personality"), "persona:personality", 32768)
            .also { scrollableEditor(it, 8, 16) }
        val modes = base.getJSONArray("work_modes")
        data class ModeFields(val id: Int, val title: EditText, val prompt: EditText, val box: LinearLayout)
        val modeFields = mutableListOf<ModeFields>()
        var selected = base.getJSONObject("work_mode_selection").getInt("mode_id")
        editor.addView(label(context.getString(R.string.ui_persona_work_modes), true))
        val modeRegion = LinearLayout(context).apply { orientation = VERTICAL }
        val selection = Spinner(context).apply {
            tag = "persona:selection"; minimumHeight = dp(profile.touchTarget)
            isSaveEnabled = false
        }
        controls.add(selection)
        editor.addView(LinearLayout(context).apply {
            orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            addView(label("当前采用").apply {
                textSize = profile.font(13); setTextColor(Palette.muted)
                contentDescription = context.getString(R.string.ui_persona_selection)
            }, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginEnd = dp(profile.spacing(8)) })
            addView(selection, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        })
        val tableHeader = LinearLayout(context).apply {
            orientation = HORIZONTAL; tag = "persona:mode-table-header"
            setBackgroundColor(Palette.neutralSoft)
            addView(tableLabel("状态"), LayoutParams(modeColumnWidth(), LayoutParams.WRAP_CONTENT))
            addView(tableLabel("提示词"), LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        }
        editor.addView(tableHeader)
        modeRegion.tag = "persona:mode-table"
        editor.addView(modeRegion)
        fun refreshSelection() {
            if (modeFields.none { it.id == selected }) selected = 1
            selection.adapter = object : ArrayAdapter<String>(context, android.R.layout.simple_spinner_dropdown_item,
                modeFields.map { context.getString(R.string.ui_persona_mode_option, it.id.toString(), it.title.text.toString()) }) {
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
            selection.setSelection(modeFields.indexOfFirst { it.id == selected }.coerceAtLeast(0), false)
        }
        fun addMode(id: Int, titleValue: String, promptValue: String) {
            val box = PersonaAlignedColumns(context).apply {
                orientation = HORIZONTAL; gravity = Gravity.TOP; tag = "persona:mode-row:$id"
                background = GradientDrawable().apply {
                    setColor(Palette.surface); setStroke(dp(1), Palette.divider)
                }
            }
            val identity = LinearLayout(context).apply {
                orientation = VERTICAL; tag = "persona:mode-identity:$id"
                setPadding(dp(profile.spacing(4)), 0, dp(profile.spacing(4)), 0)
                setBackgroundColor(Palette.neutralSoft)
            }
            val modeHeader = LinearLayout(context).apply {
                orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; isBaselineAligned = false
                tag = "persona:mode-header:$id"
            }
            modeHeader.addView(label("#$id").apply {
                textSize = profile.font(13); setTextColor(Palette.muted); isSingleLine = true
            }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            val remove = ImageButton(context).apply {
                tag = "persona:mode-remove:$id"; setImageResource(R.drawable.ic_ui_trash)
                contentDescription = context.getString(R.string.ui_persona_remove_mode)
                tooltipText = contentDescription; setBackgroundColor(Color.TRANSPARENT)
                SettingsLayout.icon(this, profile, UiSemantics.CommandRole.DANGER)
                val inset = dp((profile.touchTarget - 8) / 2)
                setPadding(inset, inset, inset, inset)
                isEnabled = id != 1; visibility = if (id == 1) View.GONE else View.VISIBLE
            }
            controls.add(remove)
            modeHeader.addView(remove, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
            identity.addView(modeHeader)
            val title = field(identity, R.string.ui_persona_mode_title, titleValue, "persona:mode-title:$id", 128,
                showLabel = false).also { scrollableEditor(it, 1, 4) }
            title.contentDescription = "状态 $id 名称"
            val content = LinearLayout(context).apply {
                orientation = VERTICAL; tag = "persona:mode-content:$id"
                setPadding(dp(profile.spacing(6)), dp(profile.spacing(6)), dp(profile.spacing(6)), 0)
            }
            val prompt = field(content, R.string.ui_persona_mode_prompt, promptValue, "persona:mode-prompt:$id", 32768,
                showLabel = false).also { scrollableEditor(it, 3, 10) }
            prompt.contentDescription = "状态 $id 提示词"
            box.addView(identity, LayoutParams(modeColumnWidth(), LayoutParams.WRAP_CONTENT))
            box.addView(View(context).apply { setBackgroundColor(Palette.divider) }, LayoutParams(dp(1), LayoutParams.WRAP_CONTENT))
            box.addView(content, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            modeRegion.addView(box)
            val item = ModeFields(id, title, prompt, box); modeFields.add(item)
            title.addTextChangedListener(object : android.text.TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                    refreshSelection()
                }
                override fun afterTextChanged(s: android.text.Editable?) {}
            })
            remove.setOnClickListener {
                if (!pending && id != 1) {
                    dialog = AlertDialog.Builder(context).setMessage(R.string.ui_persona_remove_mode_confirm)
                        .setNegativeButton(android.R.string.cancel, null)
                        .setPositiveButton(android.R.string.ok) { _, _ ->
                            modeFields.remove(item); modeRegion.removeView(box)
                            fields.remove(title); fields.remove(prompt); controls.remove(remove)
                            dirty = true; refreshSelection()
                        }.show()
                }
            }
        }
        for (index in 0 until modes.length()) modes.getJSONObject(index).let {
            addMode(it.getInt("mode_id"), it.getString("title"), it.getString("prompt"))
        }
        refreshSelection()
        selection.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onNothingSelected(parent: AdapterView<*>?) {}
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                val modeId = modeFields.getOrNull(position)?.id ?: return
                if (modeId != selected) { selected = modeId; dirty = true }
            }
        }
        editor.addView(tool(android.R.drawable.ic_input_add, R.string.ui_persona_add_mode, "persona:mode-add") {
            if (!pending && !combinedSaving && !displayPending) {
                val used = modeFields.mapTo(HashSet()) { it.id }
                val nextId = (2..65535).firstOrNull { it !in used } ?: return@tool
                addMode(nextId, "", ""); dirty = true; refreshSelection()
            }
        }.also { controls.add(it) })
        editor.addView(label(context.getString(R.string.ui_persona_change), true))
        val reason = field(editor, R.string.ui_core_reason, retained?.optString("reason").orEmpty(), "persona:reason", 2048)
        fun candidateDraft(): JSONObject {
            val updated = JSONArray()
            modeFields.forEach { updated.put(JSONObject().put("mode_id", it.id)
                .put("title", it.title.text.toString()).put("prompt", it.prompt.text.toString())) }
            return JSONObject().put("personality", personality.text.toString())
                .put("appearance", JSONObject(appearance.toString()).put("ai_name", aiName.text.toString())
                    .put("avatar_data_url", avatar ?: JSONObject.NULL))
                .put("work_modes", updated).put("work_mode_selection",
                    JSONObject(base.getJSONObject("work_mode_selection").toString()).put("mode_id", selected)).apply {
                    if (base.has("expected_base_revision")) put("expected_base_revision", base.get("expected_base_revision"))
                }
        }
        editorDraft = { JSONObject().put("basic_persona", candidateDraft()).put("reason", reason.text.toString()) }
        editor.addView(command(R.string.ui_persona_create, "persona:create", role = UiSemantics.CommandRole.PRIMARY) {
            if (pending || combinedSaving || displayPending || createUnknown) return@command
            val displayDraft = if (displayDirty) prepareDisplayWrite() ?: return@command else null
            if (!dirty) {
                if (displayDraft == null) { status.text = "没有需要保存的修改"; return@command }
                combinedSaving = true; refreshUnifiedControls()
                saveDisplay(displayDraft) { success ->
                    combinedSaving = false
                    showSaveResult(success, submittedProposalId != null)
                    refreshUnifiedControls()
                }
                return@command
            }
            if (reason.text.isBlank() || aiName.text.isBlank() || modeFields.any { it.title.text.isBlank() }) {
                status.setText(R.string.ui_identity_fields_required); return@command
            }
            combinedSaving = true; refreshUnifiedControls()
            request("create", JSONObject().put("basic_persona", candidateDraft()).put("reason", reason.text.toString()),
                failed = {
                    combinedSaving = false; createUnknown = true; status.setText(R.string.ui_persona_create_unknown)
                }) { result ->
                val proposalId = result.opt("proposal_id") as? String
                if (proposalId.isNullOrBlank() || result.optString("state") !in setOf("pending", "approved")) {
                    combinedSaving = false; createUnknown = true; status.setText(R.string.ui_persona_create_unknown)
                    return@request
                }
                submittedProposalId = proposalId
                reason.text.clear(); dirty = false
                if (displayDraft == null) {
                    combinedSaving = false; section = "active"; offset = 0; showSection(); readProposals()
                } else saveDisplay(displayDraft) { success ->
                    combinedSaving = false
                    if (success) { section = "active"; offset = 0; showSection(); readProposals() }
                    else showSaveResult(false, proposalAccepted = true)
                    refreshUnifiedControls()
                }
            }
        }.apply { text = "保存" })
        dirty = retained?.optBoolean("dirty") == true
        createUnknown = retained?.optBoolean("create_unknown") == true
        refreshUnifiedControls()
    }

    private fun openPromptPreview(value: JSONObject) {
        val sourceScope = scope ?: return
        if (pending || currentScope() != sourceScope || promptPreview != null || dialog?.isShowing == true) return
        val committedModeId = value.getJSONObject("work_mode_selection").getInt("mode_id")
        val modes = value.getJSONArray("work_modes")
        val committedTitle = (0 until modes.length()).map { modes.getJSONObject(it) }
            .firstOrNull { it.getInt("mode_id") == committedModeId }?.optString("title").orEmpty()
        val previousStatus = status.text.toString()
        val preview = PersonaPromptPreview(context, profile, committedModeId, committedTitle, dirty)
        val shown = AlertDialog.Builder(context).setTitle(R.string.ui_persona_prompt_open)
            .setView(preview).setNegativeButton(android.R.string.cancel, null).create()
        promptPreview = preview; dialog = shown
        preview.onRead = { section, source ->
            if (promptPreview === preview && shown.isShowing && !pending &&
                scope == sourceScope && currentScope() == sourceScope) {
                preview.showLoading()
                promptReadGeneration = generation + 1
                request("prompt", JSONObject().put("section", section).put("source", source)
                    .put("work_mode_id", committedModeId), failed = {
                    promptReadGeneration = null
                    if (promptPreview === preview && shown.isShowing) preview.showFailure(status.text.toString())
                }) { result ->
                    promptReadGeneration = null
                    if (promptPreview === preview && shown.isShowing) preview.showProjection(result)
                }
            }
        }
        shown.setOnDismissListener {
            if (promptPreview === preview) {
                // Only this read's UI wait is cancelled. No business request or model is cancelled.
                val ownsPendingRead = pending && promptReadGeneration == generation
                promptPreview = null; promptReadGeneration = null; preview.release()
                if (dialog === shown) dialog = null
                if (ownsPendingRead) {
                    generation++; pending = false
                    refresh.isEnabled = scope != null && currentScope() == scope
                    tabViews.values.forEach { it.isEnabled = true }
                    fields.forEach { it.isEnabled = true }
                    controls.forEach { it.isEnabled = true }
                    refreshUnifiedControls()
                }
                if (!pending && scope == sourceScope && currentScope() == sourceScope) status.text = previousStatus
            }
        }
        shown.show(); preview.read()
    }

    private fun readProposals() {
        if (section == "editor") return
        request("proposals", JSONObject().put("limit", 10).put("offset", offset).put("collection", section)) {
            renderProposals(it)
            if (createUnknown) {
                status.setText(R.string.ui_persona_create_unknown)
                editor.findViewWithTag<View>("persona:create")?.isEnabled = false
            }
        }
    }

    private fun renderProposals(value: JSONObject) {
        controls.removeAll(proposalControls.toSet()); proposalControls.clear()
        proposals.removeAllViews()
        proposals.addView(label(context.getString(if (section == "history") R.string.ui_persona_tab_history else R.string.ui_persona_tab_active), true))
        val records = value.getJSONArray("records")
        proposalTotal = value.getLong("total")
        for (index in 0 until records.length()) {
            val proposal = records.getJSONObject(index)
            val row = LinearLayout(context).apply {
                orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                tag = "persona:proposal:${proposal.getString("proposal_id")}"
                minimumHeight = dp(profile.touchTarget); isFocusable = true
                setPadding(dp(4), dp(4), dp(4), dp(4))
                setOnClickListener {
                    request("proposal", JSONObject().put("proposal_id", proposal.getString("proposal_id"))) { record ->
                        request("candidate", JSONObject().put("proposal_id", record.getString("proposal_id"))) { showProposal(record, it) }
                    }
                }
            }
            val summary = LinearLayout(context).apply { orientation = VERTICAL }
            summary.addView(label(proposal.optString("reason"), true).apply { maxLines = 2; ellipsize = android.text.TextUtils.TruncateAt.END })
            summary.addView(label(stateName(proposal.optString("state"))))
            summary.addView(label(deadline(proposal)).apply { setTextColor(Color.rgb(77, 86, 92)) })
            row.addView(summary, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            row.addView(ImageView(context).apply {
                setImageResource(R.drawable.ic_ui_chevron_right); importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LayoutParams(dp(16), dp(16)))
            proposals.addView(row)
            proposals.addView(View(context).apply { setBackgroundColor(Color.rgb(224, 230, 232)) }, LayoutParams(LayoutParams.MATCH_PARENT, dp(1)))
        }
        if (records.length() == 0) proposals.addView(label(context.getString(if (section == "history") R.string.ui_persona_history_empty else R.string.ui_persona_active_empty)))
        proposals.addView(label(context.getString(R.string.ui_persona_page_count, value.getLong("total").toString())))
        val pager = SettingsActionRow(context, profile).apply { gravity = Gravity.CENTER }
        pager.addView(tool(R.drawable.ic_ui_arrow_left, R.string.ui_persona_previous, "persona:previous") {
            if (!pending && offset >= 10) { offset -= 10; readProposals() }
        }.apply { isEnabled = offset >= 10; proposalControls.add(this); controls.add(this) })
        pager.addView(label(context.getString(R.string.ui_persona_page_number, (offset / 10 + 1).toString())).apply { setPadding(dp(8), 0, dp(8), 0) })
        pager.addView(tool(R.drawable.ic_ui_chevron_right, R.string.ui_persona_next, "persona:next") {
            if (!pending && offset + 10 < proposalTotal) { offset += 10; readProposals() }
        }.apply { isEnabled = offset + records.length() < value.getLong("total"); proposalControls.add(this); controls.add(this) })
        proposals.addView(pager)
    }

    private fun refreshProposalPaging() {
        proposalControls.forEach { control ->
            control.isEnabled = !pending && !displayPending && !combinedSaving && when (control.tag) {
                "persona:previous" -> offset >= 10
                "persona:next" -> offset + 10 < proposalTotal
                else -> false
            }
        }
    }

    private fun deadline(value: JSONObject) = context.getString(R.string.ui_persona_deadline,
        DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT).format(Date(value.getLong("deadline_at_unix_ms"))))

    private fun showProposal(value: JSONObject, candidate: JSONObject) {
        val id = value.getString("proposal_id")
        val source = scope
        val body = LinearLayout(context).apply {
            orientation = VERTICAL
            setPadding(dp(profile.spacing(16)), dp(profile.spacing(8)), dp(profile.spacing(16)), dp(profile.spacing(8)))
        }
        body.addView(label(value.optString("reason"), true))
        body.addView(label(stateName(value.optString("state"))))
        body.addView(label(deadline(value)))
        body.addView(label(context.getString(R.string.ui_persona_created,
            DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT).format(Date(value.getLong("created_at_unix_ms"))))))
        val votes = value.optJSONArray("votes")
        val voters = value.getJSONArray("voters")
        val personId = currentPersonId()
        val eligible = (0 until voters.length()).any { voters.getJSONObject(it).let { item ->
            item.optString("principal_kind") == "person" && item.optString("principal_id") == personId } }
        val voted = votes != null && (0 until votes.length()).any { votes.getJSONObject(it).let { item ->
            item.optString("principal_kind") == "person" && item.optString("principal_id") == personId } }
        val yes = if (votes == null) 0 else (0 until votes.length()).count { votes.getJSONObject(it).optString("decision") == "yes" }
        body.addView(label(context.getString(R.string.ui_persona_vote_summary, yes, value.optInt("required_approvals"), voters.length())))
        val candidateDetails = LinearLayout(context).apply { orientation = VERTICAL }
        candidate.optJSONObject("appearance")?.let {
            candidateDetails.addView(label(it.optString("ai_name"), true))
            candidateDetails.addView(avatarView(it.optString("avatar_data_url").takeIf { url -> !it.isNull("avatar_data_url") && url.isNotEmpty() }),
                LayoutParams(dp(profile.avatarBox.coerceAtLeast(48)), dp(profile.avatarBox.coerceAtLeast(48))))
        }
        candidateDetails.addView(label(context.getString(R.string.ui_persona_content), true))
        candidateDetails.addView(label(candidate.optString("personality")).apply { setTextIsSelectable(true) })
        candidate.getJSONArray("work_modes").let { modes -> for (index in 0 until modes.length()) {
            val mode = modes.getJSONObject(index)
            candidateDetails.addView(label("${mode.getInt("mode_id")} · ${mode.getString("title")}", true))
            candidateDetails.addView(label(mode.getString("prompt")).apply { setTextIsSelectable(true) })
        } }
        val state = value.optString("state")
        val password = if (state == "pending") field(body, R.string.ui_identity_password, "", "persona:password", 4096, false, true) else null
        fun act(operation: String, payload: JSONObject) {
            if (pending || source != scope || currentScope() != source) { payload.remove("password"); return }
            password?.text?.clear(); dialog?.dismiss(); dialog = null
            offset = 0
            request(operation, payload, failed = {
                // A failed write may already have committed; read only, never
                // replay a password vote or adoption automatically.
                request("proposal", JSONObject().put("proposal_id", id)) { latest ->
                    status.text = stateName(latest.optString("state")); readProposals()
                }
            }) { result ->
                if (result.optString("state") == "applied") {
                    dirty = false; read()
                } else readProposals()
            }
        }
        if (state == "pending" && eligible && !voted) {
            val voteActions = SettingsActionRow(context, profile)
            voteActions.addView(command(R.string.ui_persona_vote_agree, "persona:vote-yes", tracked = false) {
                if (password!!.text.isEmpty()) password.error = context.getString(R.string.ui_identity_fields_required)
                else act("vote", JSONObject().put("proposal_id", id).put("decision", "yes").put("password", password.text.toString()))
            }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = dp(8) })
            voteActions.addView(command(R.string.ui_persona_vote_reject, "persona:vote-no", tracked = false, role = UiSemantics.CommandRole.DANGER) {
                if (password!!.text.isEmpty()) password.error = context.getString(R.string.ui_identity_fields_required)
                else act("vote", JSONObject().put("proposal_id", id).put("decision", "no").put("password", password.text.toString()))
            }.apply { setTextColor(Color.rgb(154, 42, 45)) }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            body.addView(voteActions)
        } else if (state == "pending") {
            body.addView(label(context.getString(if (voted) R.string.ui_persona_already_voted else R.string.ui_persona_not_voter)))
        }
        if (state in setOf("approved", "applying")) body.addView(command(
            if (state == "applying") R.string.ui_persona_recover else R.string.ui_persona_adopt, "persona:apply", tracked = false) {
            act("apply", JSONObject().put("proposal_id", id))
        })
        body.addView(candidateDetails)
        body.addView(label(id).apply { setTextIsSelectable(true) })
        if (state == "pending") body.addView(command(R.string.ui_persona_override, "persona:override", tracked = false) {
            if (password!!.text.isEmpty()) { password.error = context.getString(R.string.ui_identity_fields_required); return@command }
            val request = JSONObject().put("proposal_id", id).put("password", password.text.toString())
            pendingSecret = request
            password.text.clear()
            dialog?.dismiss()
            dialog = AlertDialog.Builder(context).setMessage(R.string.ui_persona_override_confirm)
                .setNegativeButton(android.R.string.cancel) { _, _ -> request.remove("password"); pendingSecret = null }
                .setPositiveButton(android.R.string.ok) { _, _ -> pendingSecret = null; act("apply", request) }
                .setOnCancelListener { request.remove("password"); pendingSecret = null }.show()
        })
        dialog?.dismiss()
        dialog = AlertDialog.Builder(context).setTitle(R.string.ui_persona_proposal)
            .setView(SettingsLayout.dialogContent(context, body))
            .setNegativeButton(android.R.string.cancel, null).create().also {
                it.setOnDismissListener { password?.let { field -> field.text.clear(); secretFields.remove(field) } }
                it.show(); SettingsLayout.dialog(it, profile)
            }
    }

    private fun stateName(value: String): String = when (value) {
        "pending" -> context.getString(R.string.ui_persona_state_pending)
        "approved" -> context.getString(R.string.ui_persona_state_approved)
        "rejected" -> context.getString(R.string.ui_persona_state_rejected)
        "applying" -> context.getString(R.string.ui_persona_state_applying)
        "applied" -> context.getString(R.string.ui_persona_state_adopted)
        "invalidated" -> context.getString(R.string.ui_persona_state_invalidated)
        "expired" -> context.getString(R.string.ui_persona_state_expired)
        "apply_failed" -> context.getString(R.string.ui_persona_state_failed)
        else -> value
    }

    private fun modeColumnWidth() = dp(profile.touchTarget * 2)

    private fun tableLabel(value: String) = label(value).apply {
        textSize = profile.font(13); setTextColor(Palette.muted)
        setPadding(dp(profile.spacing(8)), dp(profile.spacing(8)), dp(profile.spacing(8)), dp(profile.spacing(8)))
    }

    private fun scrollableEditor(view: EditText, minimum: Int, maximum: Int) {
        view.minLines = minimum; view.maxLines = maximum
        // TextView's line-mode minimum replaces its pixel minimum; retain both contracts.
        view.minHeight = maxOf(dp(profile.touchTarget),
            view.lineHeight * minimum + view.compoundPaddingTop + view.compoundPaddingBottom)
        view.isVerticalScrollBarEnabled = true; view.setHorizontallyScrolling(false)
        view.setOnTouchListener { target, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN, MotionEvent.ACTION_MOVE -> target.parent?.requestDisallowInterceptTouchEvent(
                    target.canScrollVertically(-1) || target.canScrollVertically(1))
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> target.parent?.requestDisallowInterceptTouchEvent(false)
            }
            false
        }
    }

    private fun displayCaption(title: String): CharSequence {
        val note = "（不计入提示词，仅便于用户记忆用）"
        return SpannableString(title + note).apply {
            setSpan(AbsoluteSizeSpan((profile.font(12) * resources.displayMetrics.scaledDensity).toInt()),
                title.length, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
    }

    private fun identityInput(parent: LinearLayout, title: CharSequence, value: String, key: String,
        limit: Int, multiline: Boolean, governance: Boolean = false): EditText {
        val input = EditText(context).apply {
            id = View.generateViewId(); tag = key; contentDescription = title; isSaveEnabled = false
            importantForAutofill = IMPORTANT_FOR_AUTOFILL_NO
            SettingsLayout.input(this, profile)
            inputType = when {
                multiline -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
                key == "persona:display-birthday" -> InputType.TYPE_CLASS_DATETIME or InputType.TYPE_DATETIME_VARIATION_DATE
                else -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            }
            filters = arrayOf(InputFilter.LengthFilter(limit)); setText(value)
            gravity = Gravity.TOP or Gravity.START; setTextColor(Palette.ink); setBackgroundColor(Color.TRANSPARENT)
            if (multiline) scrollableEditor(this, 1, 8) else isSingleLine = true
            if (key == "persona:display-birthday") hint = "YYYY-MM-DD"
            if (governance) fields.add(this)
            addTextChangedListener(object : android.text.TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                    if (governance) dirty = true else {
                        if (multiline) displayRemark = s.toString() else displayBirthday = s.toString()
                        displayDirty = displayBirthday != displayBaseBirthday || displayRemark != displayBaseRemark
                        error = null
                    }
                    refreshDisplayControls()
                }
                override fun afterTextChanged(s: android.text.Editable?) {}
            })
        }
        val container = PersonaIdentityField(context, profile, title, input).apply {
            tag = "$key-field"; background = panel(Color.rgb(247, 249, 250))
        }
        parent.addView(container, if (multiline) LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f)
            else LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { bottomMargin = dp(profile.spacing(4)) })
        return input
    }

    private fun buildDisplayInfo(parent: LinearLayout) {
        displayBirthdayField = identityInput(parent, displayCaption("生日"), displayBirthday, "persona:display-birthday", 10, false)
        displayRemarkField = identityInput(parent, displayCaption("备注"), displayRemark, "persona:display-remark", 2000, true)
        refreshDisplayControls()
    }

    private data class DisplayProjection(val revision: Long, val birthday: String, val remark: String)

    private fun displayProjection(value: JSONObject): DisplayProjection {
        val revision = value.get("revision")
        require((revision is Int || revision is Long) && (revision as Number).toLong() >= 0)
        val values = value.getJSONObject("values")
        require(values.has("birthday") && values.has("remark"))
        val birthday = if (values.isNull("birthday")) "" else values.get("birthday").also { require(it is String) }.toString()
        val remark = values.get("remark").also { require(it is String) }.toString()
        require((values.isNull("birthday") || birthday.isNotEmpty()) && validBirthday(birthday) && remark.length <= 2000 && '\u0000' !in remark)
        return DisplayProjection((revision as Number).toLong(), birthday, remark)
    }

    private fun validBirthday(value: String): Boolean = value.isEmpty() ||
        (Regex("\\d{4}-\\d{2}-\\d{2}").matches(value) && runCatching {
            val date = LocalDate.parse(value)
            date.year >= 1 && !date.isAfter(LocalDate.now())
        }.getOrDefault(false))

    private fun refreshDisplayControls() {
        val connected = scope != null && scope == currentScope() && displayInvoke != null
        val editable = connected && displayLoaded && !displayPending && !pending && !combinedSaving
        displayBirthdayField?.isEnabled = editable; displayRemarkField?.isEnabled = editable
        refreshUnifiedControls()
    }

    private fun refreshUnifiedControls() {
        val connected = scope != null && scope == currentScope()
        val editable = connected && !pending && !displayPending && !combinedSaving
        val displayEditable = editable && displayInvoke != null && displayLoaded && !displayPending
        displayBirthdayField?.isEnabled = displayEditable; displayRemarkField?.isEnabled = displayEditable
        fields.forEach { it.isEnabled = editable }
        controls.forEach { it.isEnabled = editable }
        tabViews.values.forEach { it.isEnabled = editable }
        refresh.isEnabled = editable && !displayPending
        refreshProposalPaging()
        editor.findViewWithTag<View>("persona:create")?.isEnabled = editable && !displayPending && !createUnknown &&
            !(displayDirty && (displayReadRequired || !displayLoaded || displayRevision == null))
    }

    private fun displayFailure(code: String, saving: Boolean): String = when (code) {
        "mobile.persona_display.changed" -> "资料已变化，请重新读取后核对草稿"
        "mobile.persona_display.publication_unknown" -> "保存结果未确认，请重新读取后核对"
        "mobile.persona_display.invalid" -> "请检查生日和备注"
        "mobile.persona_display.unavailable" -> "展示资料暂不可用"
        else -> if (saving) "资料未保存，请重试" else "资料读取未成功"
    }

    private fun requestDisplay(operation: String, payload: JSONObject, failed: ((String) -> Unit)? = null,
        done: (DisplayProjection) -> Unit) {
        val source = scope ?: return
        val port = displayInvoke ?: return
        if (displayPending || source != currentScope()) return
        displayPending = true; displaySaving = operation == "save"
        val saving = displaySaving
        val ticket = ++displayGeneration
        if (saving) status.text = if (submittedProposalId != null) "人格提案已提交；正在保存资料…" else "正在保存资料…"
        refreshDisplayControls()
        var replied = false
        val reply: (JSONObject?, String?) -> Unit = { value, error ->
            replied = true
            val apply = callback@ {
                if (displayGeneration != ticket || !displayPending || source != scope || currentScope() != source) return@callback
                displayPending = false; displaySaving = false
                val failure = error ?: value?.optJSONObject("_host_error")?.optString("code")
                val result = if (value != null && failure.isNullOrBlank()) runCatching { displayProjection(value) }.getOrNull() else null
                if (result == null) {
                    val code = failure?.takeIf { it.isNotBlank() } ?: if (saving) "mobile.persona_display.publication_unknown" else "mobile.persona_display.read_failed"
                    if (!saving || code in setOf("mobile.persona_display.changed", "mobile.persona_display.publication_unknown")) displayReadRequired = true
                    displayMessage = displayFailure(code, saving)
                    failed?.invoke(code)
                } else done(result)
                refreshDisplayControls()
            }
            if (android.os.Looper.myLooper() == android.os.Looper.getMainLooper()) apply() else post { apply() }
        }
        try { port(operation, payload, reply) } catch (error: Exception) {
            if (replied) throw error
            reply(null, if (saving) "mobile.persona_display.publication_unknown" else "mobile.persona_display.read_failed")
        }
    }

    private fun readDisplay() {
        if (displayPending || displayInvoke == null || scope == null || scope != currentScope()) return
        displayReadAttempted = true
        requestDisplay("read", JSONObject(), failed = {
            if (!pending && !combinedSaving) showSaveResult(false, submittedProposalId != null)
        }) { projection ->
            val preserve = displayDirty
            displayRevision = projection.revision; displayLoaded = true; displayReadRequired = false
            displayBaseBirthday = projection.birthday; displayBaseRemark = projection.remark
            if (!preserve) {
                displayBirthday = projection.birthday; displayRemark = projection.remark
                displayBirthdayField?.setText(displayBirthday); displayRemarkField?.setText(displayRemark)
            }
            displayDirty = displayBirthday != displayBaseBirthday || displayRemark != displayBaseRemark
            displayMessage = if (displayDirty) "已读取，草稿未保存" else ""
            if (!pending && !combinedSaving && displayDirty) showSaveResult(false, submittedProposalId != null)
        }
    }

    private data class DisplayWrite(val scope: String, val revision: Long, val birthday: String, val remark: String)

    private fun prepareDisplayWrite(): DisplayWrite? {
        val source = scope ?: return null
        val revision = displayRevision
        if (!displayLoaded || displayReadRequired || revision == null || displayInvoke == null) {
            displayMessage = "请先刷新并读取资料，再核对保存"
            showSaveResult(false, submittedProposalId != null)
            return null
        }
        val birthday = displayBirthday.trim()
        if (!validBirthday(birthday)) {
            displayBirthdayField?.error = "请输入已发生的有效公历日期"; return null
        }
        if (displayRemark.length > 2000 || '\u0000' in displayRemark) {
            displayRemarkField?.error = "备注最多2000字，不能含空字符"; return null
        }
        return DisplayWrite(source, revision, birthday, displayRemark)
    }

    private fun saveDisplay(draft: DisplayWrite, done: (Boolean) -> Unit) {
        if (draft.scope != scope || draft.scope != currentScope() || displayPending) {
            displayMessage = "资料未保存，请刷新后核对"; done(false); return
        }
        requestDisplay("save", JSONObject().put("expected_revision", draft.revision).put("values", JSONObject()
            .put("birthday", draft.birthday.ifEmpty { null } ?: JSONObject.NULL).put("remark", draft.remark)),
            failed = { done(false) }) { projection ->
            displayRevision = projection.revision
            displayBaseBirthday = projection.birthday; displayBaseRemark = projection.remark
            displayBirthday = projection.birthday; displayRemark = projection.remark
            displayBirthdayField?.setText(displayBirthday); displayRemarkField?.setText(displayRemark)
            displayDirty = false; displayReadRequired = false; displayMessage = "资料已保存"
            done(true)
        }
    }

    private fun showSaveResult(success: Boolean, proposalAccepted: Boolean) {
        val message = if (success) "资料已保存" else displayMessage.ifEmpty { "资料未保存" }
        status.text = when {
            createUnknown -> context.getString(R.string.ui_persona_create_unknown) + "\n" + message
            proposalAccepted -> "人格提案已提交；$message"
            else -> message
        }
    }

    private fun restoreDisplay(retained: JSONObject?) {
        if (retained == null || displayInvoke == null) return
        val projection = runCatching { displayProjection(retained) }.getOrNull()
        displayLoaded = retained.optBoolean("loaded") && projection != null
        displayRevision = projection?.revision
        val values = retained.optJSONObject("values")
        displayBirthday = values?.optString("birthday")?.takeIf { it != "null" }.orEmpty()
        displayRemark = values?.optString("remark").orEmpty()
        displayDirty = retained.optBoolean("dirty")
        displayBaseBirthday = retained.optString("base_birthday")
        displayBaseRemark = retained.optString("base_remark")
        displayReadRequired = retained.optBoolean("read_required") || retained.optBoolean("pending_save")
        displayReadAttempted = displayReadRequired
        displayMessage = when {
            displayReadRequired -> "请重新读取后核对草稿"
            displayDirty -> "资料未保存"
            else -> ""
        }
    }

    private fun displayCheckpoint() = JSONObject().put("revision", displayRevision ?: JSONObject.NULL)
        .put("values", JSONObject().put("birthday", displayBirthday.ifEmpty { null } ?: JSONObject.NULL).put("remark", displayRemark))
        .put("loaded", displayLoaded).put("dirty", displayDirty).put("base_birthday", displayBaseBirthday).put("base_remark", displayBaseRemark)
        .put("read_required", displayReadRequired).put("pending_save", displaySaving)

    private fun field(parent: LinearLayout, title: Int, value: String, key: String, limit: Int,
                      multiline: Boolean = true, secret: Boolean = false, showLabel: Boolean = true): EditText {
        val fieldLabel = label(context.getString(title)).apply { textSize = profile.font(13); setTextColor(Palette.muted) }
        if (showLabel) parent.addView(fieldLabel)
        return EditText(context).apply {
            id = View.generateViewId(); fieldLabel.labelFor = id
            tag = key; isSaveEnabled = false; contentDescription = context.getString(title)
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            inputType = InputType.TYPE_CLASS_TEXT or (if (secret) InputType.TYPE_TEXT_VARIATION_PASSWORD
                else if (multiline) InputType.TYPE_TEXT_FLAG_MULTI_LINE else InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)
            filters = arrayOf(InputFilter.LengthFilter(limit)); setText(value)
            SettingsLayout.input(this, profile)
            gravity = Gravity.TOP or Gravity.START
            if (multiline) { minLines = 2; maxLines = 8 }
            setTextColor(Color.rgb(33, 38, 43))
            background = panel(Color.rgb(247, 249, 250)); setPadding(dp(profile.spacing(10)), dp(profile.spacing(8)), dp(profile.spacing(10)), dp(profile.spacing(8)))
            if (secret) secretFields.add(this) else {
                fields.add(this)
                addTextChangedListener(object : android.text.TextWatcher {
                    override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                    override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) { dirty = true }
                    override fun afterTextChanged(s: android.text.Editable?) {}
                })
            }
            parent.addView(this, LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = dp(8) })
        }
    }
    private fun avatarView(value: String?) = CircularAvatarView(context).apply {
        contentDescription = context.getString(R.string.ui_persona_avatar)
        scaleType = ImageView.ScaleType.CENTER_CROP
        setPadding(dp(8), dp(8), dp(8), dp(8)); showAvatar(this, value)
    }
    private fun showAvatar(view: ImageView, value: String?) {
        val bitmap = MobilePersonaAvatarPicker.preview(value)
        if (bitmap == null) view.setImageResource(R.drawable.ic_ui_user) else view.setImageBitmap(bitmap)
    }
    private fun label(value: String, strong: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile)
        setTextColor(Palette.ink); setPadding(0, dp(profile.spacing(if (strong) 12 else 4)), 0, dp(profile.spacing(4)))
        if (strong) setTypeface(typeface, android.graphics.Typeface.BOLD)
    }
    private fun command(title: Int, key: String, tracked: Boolean = true,
        role: UiSemantics.CommandRole = UiSemantics.CommandRole.SECONDARY, action: () -> Unit) = Button(context).apply {
        tag = key; setText(title); textSize = profile.font(14); isAllCaps = false
        minimumHeight = dp(profile.touchTarget); setOnClickListener { action() }
        minWidth = 0; minimumWidth = 0; elevation = 0f; stateListAnimator = null
        layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
        setTextColor(Color.rgb(0, 112, 97)); background = panel(Color.rgb(239, 247, 245))
        setPadding(dp(profile.spacing(12)), dp(profile.spacing(6)), dp(profile.spacing(12)), dp(profile.spacing(6)))
        SettingsLayout.command(this, profile, role = role)
        if (tracked) controls.add(this)
    }
    private fun tool(resource: Int, title: Int, key: String, action: () -> Unit) = ImageButton(context, null, android.R.attr.borderlessButtonStyle).apply {
        tag = key; setImageResource(resource); contentDescription = context.getString(title); tooltipText = contentDescription
        imageTintList = android.content.res.ColorStateList.valueOf(Color.rgb(0, 112, 97))
        layoutParams = LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))
        SettingsLayout.icon(this, profile); setOnClickListener { action() }
    }
    private fun panel(fill: Int) = GradientDrawable().apply {
        setColor(fill); cornerRadius = dp(8).toFloat(); setStroke(dp(1), Color.rgb(224, 230, 232))
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    fun checkpoint(): JSONObject? {
        val source = scope ?: return null
        if (source != currentScope()) return null
        val draft = editorDraft?.invoke() ?: retainedDraft?.let { JSONObject(it.toString()) } ?: return null
        return draft.put("scope", source).put("offset", offset).put("section", section).put("dirty", dirty || retainedDraft?.optBoolean("dirty") == true)
            .put("create_unknown", createUnknown || pendingOperation == "create" || retainedDraft?.optBoolean("create_unknown") == true)
            .put("display_info", displayCheckpoint())
            .put("submitted_proposal_id", submittedProposalId ?: JSONObject.NULL)
    }

    fun clearSecrets() {
        val unsubmittedDialog = secretFields.isNotEmpty() || pendingSecret != null
        secretFields.forEach { it.text.clear() }; secretFields.clear()
        pendingSecret?.remove("password"); pendingSecret = null
        if (unsubmittedDialog) { dialog?.dismiss(); dialog = null }
    }

    fun release() {
        editorDraft = null; retainedDraft = null
        displayGeneration++; displayPending = false; displaySaving = false
        displayBirthdayField?.text?.clear(); displayRemarkField?.text?.clear()
        displayReadAttempted = false
        displayLoaded = false; displayReadRequired = false; displayRevision = null; displayDirty = false
        displayBirthday = ""; displayRemark = ""; displayBaseBirthday = ""; displayBaseRemark = ""; displayMessage = ""
        displayBirthdayField = null; displayRemarkField = null
        generation++; promptPreview?.release(); promptPreview = null; promptReadGeneration = null
        clearSecrets()
        dialog?.dismiss(); dialog = null
        fields.forEach { it.text.clear() }; fields.clear()
        controls.clear(); proposalControls.clear(); scope = null; pending = false; pendingOperation = null; loaded = false; dirty = false; createUnknown = false
        combinedSaving = false; submittedProposalId = null; offset = 0; section = "editor"
        showSection()
        editor.removeAllViews(); proposals.removeAllViews()
    }
    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }
}

/** The caption is inside the input's reserved top padding, not another full-height form row. */
private class PersonaIdentityField(context: Context, private val profile: UiDisplayProfile,
    title: CharSequence, private val input: EditText) : FrameLayout(context) {
    private val caption = TextView(context).apply {
        tag = "${input.tag}-caption"; text = title
        SettingsLayout.text(this, profile, 14); setTextColor(Palette.muted)
        labelFor = input.id
    }
    private val horizontalPadding get() = dp(profile.spacing(8))
    private val verticalPadding get() = dp(profile.spacing(4))
    private val gap get() = dp(profile.spacing(3))

    init {
        addView(input, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        addView(caption, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val width = MeasureSpec.getSize(widthMeasureSpec)
        caption.measure(MeasureSpec.makeMeasureSpec((width - horizontalPadding * 2).coerceAtLeast(0), MeasureSpec.EXACTLY),
            MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED))
        val bodyHeight = maxOf(input.lineHeight, input.paint.fontMetricsInt.bottom - input.paint.fontMetricsInt.top)
        val desiredHeight = maxOf(dp(profile.touchTarget), verticalPadding * 2 + caption.measuredHeight + gap + bodyHeight)
        val resolvedHeight = resolveSizeAndState(desiredHeight, heightMeasureSpec, 0)
        val height = resolvedHeight and MEASURED_SIZE_MASK
        val topPadding = verticalPadding + caption.measuredHeight + gap
        if (input.paddingLeft != horizontalPadding || input.paddingTop != topPadding ||
            input.paddingRight != horizontalPadding || input.paddingBottom != verticalPadding)
            input.setPadding(horizontalPadding, topPadding, horizontalPadding, verticalPadding)
        input.measure(MeasureSpec.makeMeasureSpec(width, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(height, MeasureSpec.EXACTLY))
        setMeasuredDimension(resolveSizeAndState(width, widthMeasureSpec, 0), resolvedHeight)
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        input.layout(0, 0, width, height)
        caption.layout(horizontalPadding, verticalPadding, width - horizontalPadding, verticalPadding + caption.measuredHeight)
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
}

/** Measure both columns naturally before extending their surfaces to the taller column. */
private class PersonaAlignedColumns(context: Context) : LinearLayout(context) {
    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
        val rowHeight = (measuredHeight - paddingTop - paddingBottom).coerceAtLeast(0)
        for (index in 0 until childCount) {
            val child = getChildAt(index)
            if (child.visibility == GONE) continue
            val params = child.layoutParams as LayoutParams
            child.measure(MeasureSpec.makeMeasureSpec(child.measuredWidth, MeasureSpec.EXACTLY),
                MeasureSpec.makeMeasureSpec((rowHeight - params.topMargin - params.bottomMargin).coerceAtLeast(0), MeasureSpec.EXACTLY))
        }
    }
}
