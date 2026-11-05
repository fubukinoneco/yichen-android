package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.graphics.Color
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** A source-scoped projection of the existing native social settings owner. */
internal class SocialGovernancePage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
) : LinearLayout(context), SettingsPageHeaderProvider {
    private var scope: String? = null
    private var generation = 0L
    private var pending = false
    private var loaded = false
    private var writeUnknown = false
    private var readBlocked = false
    private var pendingWriting = false
    private val pendingRestoration = mutableListOf<Pair<View, Boolean>>()
    private val lockedDialogViews = mutableListOf<Pair<View, Boolean>>()
    private var dataset = "groups"
    private var offset = 0L
    private var governanceRevision = 0L
    private var personId = ""
    private var groups = JSONArray()
    private var permissions = JSONArray()
    private var dialog: AlertDialog? = null
    private var actionMenu: PopupMenu? = null
    private var pendingSecret: JSONObject? = null
    private var candidateMutation: JSONObject? = null
    private var candidateUnconfirmed = false
    private var renderedCandidate: JSONObject? = null
    private val secretFields = mutableListOf<EditText>()
    private val status = label(context.getString(R.string.ui_social_disconnected))
    private val body = LinearLayout(context).apply { orientation = VERTICAL }
    private val paging = SettingsActionRow(context, profile)
    private val refresh = Button(context).apply {
        tag = "social:refresh"; setText(R.string.ui_social_refresh)
        contentDescription = context.getString(R.string.ui_social_refresh); tooltipText = contentDescription
        setTextColor(Palette.accent); setBackgroundColor(Color.TRANSPARENT)
        SettingsLayout.command(this, profile)
        layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
        setOnClickListener { if (!pending) read() }
    }
    private val create = icon(R.drawable.ic_ui_plus, R.string.ui_social_create, "social:create") { editGroup(null) }
    private val modes = SettingsChoiceGroup(context, profile).apply { tag = "social:header-navigation" }
    private val candidateBody = LinearLayout(context).apply { orientation = VERTICAL; visibility = GONE }
    private val resumeCandidate = Button(context).apply {
        tag = "social:resume-candidate"; setText(R.string.ui_social_candidate_reauth)
        SettingsLayout.command(this, profile, R.drawable.ic_ui_shield, UiSemantics.CommandRole.SECONDARY)
        setOnClickListener {
            if (!readBlocked && !pending && !writeUnknown && !candidateUnconfirmed)
                candidateMutation?.let { password(JSONObject(it.toString())) }
        }
    }

    init {
        orientation = VERTICAL
        tag = "social:page"
        addView(SettingsActionRow(context, profile).apply {
            orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            addView(status, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            addView(create); addView(refresh)
        })
        listOf("groups" to R.string.ui_social_groups, "persons" to R.string.ui_social_people,
            "admins" to R.string.ui_social_admins).forEachIndexed { index, (key, title) ->
            modes.addView(RadioButton(context).apply {
                id = View.generateViewId(); tag = "social:tab:$key"; setText(title)
                SettingsLayout.text(this, profile, 14); minimumHeight = dp(profile.touchTarget)
                isChecked = index == 0
                setOnClickListener {
                    if (!readBlocked && !pending && scope != null && dataset != key) {
                        dataset = key; offset = 0; create.visibility = if (key == "groups") VISIBLE else GONE
                        page()
                    }
                }
            }, RadioGroup.LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        }
        addView(modes); addView(candidateBody); addView(body); addView(paging)
        create.isEnabled = false; refresh.isEnabled = false
    }

    override fun takeHeaderNavigation(): View = modes.also {
        (it.parent as? ViewGroup)?.removeView(it)
    }

    override fun takeHeaderRefresh(): View = refresh.also {
        (it.parent as? ViewGroup)?.removeView(it)
    }

    fun project(value: String?) {
        if (scope != value) {
            release(); scope = value
            status.setText(R.string.ui_social_disconnected)
        }
        controls()
        if (readBlocked) UiSemantics.status(status, profile, context.getString(R.string.ui_memory_organizing), UiSemantics.Tone.ATTENTION)
        readIfNeeded()
    }

    fun setReadBlocked(value: Boolean) {
        if (readBlocked == value) return
        readBlocked = value; loaded = false
        if (!pendingWriting) {
            generation++; pending = false
            pendingRestoration.forEach { (view, enabled) -> view.isEnabled = enabled }
            pendingRestoration.clear()
        }
        if (value) {
            actionMenu?.dismiss(); actionMenu = null
            secretFields.forEach { it.text.clear() }
            dialog?.let { shown ->
                shown.findViewById<View>(android.R.id.content)?.let { freeze(it, lockedDialogViews) }
                listOf(AlertDialog.BUTTON_POSITIVE, AlertDialog.BUTTON_NEUTRAL).forEach { button ->
                    shown.getButton(button)?.let { freeze(it, lockedDialogViews) }
                }
                shown.getButton(AlertDialog.BUTTON_NEGATIVE)?.isEnabled = true
            }
            UiSemantics.status(status, profile, context.getString(R.string.ui_memory_organizing), UiSemantics.Tone.ATTENTION)
        } else {
            lockedDialogViews.forEach { (view, enabled) -> view.isEnabled = enabled }; lockedDialogViews.clear()
            UiSemantics.status(status, profile, context.getString(R.string.ui_social_ready, governanceRevision.toString()), UiSemantics.Tone.NEUTRAL)
        }
        controls()
        readIfNeeded()
    }

    private fun readIfNeeded() {
        if (!readBlocked && scope != null && !loaded && !pending && dialog?.isShowing != true) read()
    }

    private fun observeDialog(shown: AlertDialog, afterDismiss: () -> Unit = {}) {
        shown.setOnDismissListener {
            afterDismiss()
            if (dialog === shown) { dialog = null; lockedDialogViews.clear() }
            // Let an editor open its authentication dialog or admit a save first.
            post { readIfNeeded() }
        }
    }

    private fun controls() {
        val enabled = !readBlocked && scope != null && currentScope() == scope && !pending
        refresh.isEnabled = enabled
        create.isEnabled = enabled && !writeUnknown && governanceRevision > 0
        for (index in 0 until modes.childCount) modes.getChildAt(index).isEnabled = enabled
        body.visibility = if (readBlocked) GONE else VISIBLE
        paging.visibility = if (readBlocked) GONE else VISIBLE
        candidateBody.visibility = if (!readBlocked && candidateMutation != null) VISIBLE else GONE
        if (renderedCandidate !== candidateMutation) {
            candidateBody.removeAllViews(); renderedCandidate = candidateMutation
            candidateMutation?.let {
                ReadableDetails.field(candidateBody, profile, context.getString(R.string.ui_social_candidate), it)
                (resumeCandidate.parent as? ViewGroup)?.removeView(resumeCandidate)
                candidateBody.addView(resumeCandidate)
            }
        }
        resumeCandidate.isEnabled = enabled && !writeUnknown && !candidateUnconfirmed
        resumeCandidate.setText(if (candidateUnconfirmed) R.string.ui_social_candidate_unknown else R.string.ui_social_candidate_reauth)
    }

    private fun request(operation: String, payload: JSONObject, writing: Boolean = false,
                        done: (JSONObject) -> Unit) {
        val source = scope
        if (readBlocked || source == null || pending || currentScope() != source || (writing && writeUnknown)) {
            payload.remove("password"); return
        }
        pending = true; pendingWriting = writing
        pendingRestoration.clear(); freeze(this, pendingRestoration)
        controls()
        status.setText(R.string.ui_social_loading)
        val ticket = ++generation
        invoke(operation, payload) { value, error ->
            payload.remove("password"); if (pendingSecret === payload) pendingSecret = null
            if (generation != ticket || scope != source || currentScope() != source) return@invoke
            pending = false; pendingWriting = false
            pendingRestoration.forEach { (view, wasEnabled) -> view.isEnabled = wasEnabled }; pendingRestoration.clear()
            if (readBlocked && !writing) { controls(); return@invoke }
            val failure = error ?: value?.optJSONObject("_host_error")?.optString("code")
            if (value == null || !failure.isNullOrBlank()) {
                val knownReject = failure?.startsWith("governance_credential.") == true
                    || failure?.startsWith("identity.") == true
                    || failure in setOf("xingshi.formal.invalid_request", "xingshi.formal.invalid_transition",
                        "xingshi.formal.conflict", "xingshi.formal.not_found", "mobile.social.request_invalid",
                        "mobile.persona.request_invalid", "mobile.social.authorization_failed",
                        "xingshi.formal.read_deferred_organizing")
                if (writing && !knownReject) writeUnknown = true
                if (writing) candidateUnconfirmed = !knownReject
                create.isEnabled = !writeUnknown && governanceRevision > 0
                status.text = context.getString(if (writing && writeUnknown) R.string.ui_social_unknown else R.string.ui_social_failure,
                    failure ?: "mobile.social.operation_unknown")
            } else {
                if (writing) { candidateMutation = null; candidateUnconfirmed = false }
                done(value)
                if (writing && readBlocked) UiSemantics.status(status, profile,
                    context.getString(R.string.ui_social_saved_locked), UiSemantics.Tone.ATTENTION)
            }
            controls()
        }
    }

    private fun read() {
        if (readBlocked || pending || scope == null || currentScope() != scope) return
        loaded = true
        dialog?.dismiss(); dialog = null
        secretFields.forEach { it.text.clear() }; secretFields.clear()
        offset = 0
        request("snapshot", JSONObject()) { value ->
            governanceRevision = value.getLong("governance_revision")
            personId = value.getString("person_id")
            groups = value.getJSONObject("groups").getJSONArray("records")
            permissions = value.getJSONArray("assignable_permissions")
            writeUnknown = false; create.isEnabled = true
            page()
        }
    }

    private fun page() {
        request("page", JSONObject().put("dataset", dataset).put("limit", 20).put("offset", offset)) { value ->
            body.removeAllViews(); paging.removeAllViews()
            val records = value.getJSONArray("records")
            if (records.length() == 0) body.addView(label(context.getString(R.string.ui_social_empty)))
            for (index in 0 until records.length()) {
                val row = records.getJSONObject(index)
                when (dataset) {
                    "groups" -> renderGroup(row)
                    "persons" -> renderPerson(row)
                    else -> renderAdmin(row)
                }
            }
            val total = value.getLong("total")
            paging.addView(icon(R.drawable.ic_ui_arrow_left, R.string.ui_social_previous, "social:previous") {
                offset = (offset - 20).coerceAtLeast(0); page()
            }.apply { isEnabled = offset > 0 })
            paging.addView(label(context.getString(R.string.ui_social_page,
                (if (total == 0L) 0 else offset + 1).toString(), (offset + records.length()).toString(), total.toString())),
                LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            paging.addView(icon(R.drawable.ic_ui_chevron_right, R.string.ui_social_next, "social:next") {
                offset += 20; page()
            }.apply { isEnabled = offset + records.length() < total })
            UiSemantics.status(status, profile, context.getString(R.string.ui_social_ready, governanceRevision.toString()), UiSemantics.Tone.NEUTRAL)
        }
    }

    private fun row(title: String, summary: String = ""): LinearLayout {
        val section = LinearLayout(context).apply {
            orientation = VERTICAL; setPadding(0, gap(8), 0, gap(8))
            addView(LinearLayout(context).apply {
                orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                addView(LinearLayout(context).apply {
                    orientation = VERTICAL; minimumHeight = dp(profile.touchTarget); gravity = Gravity.CENTER_VERTICAL
                    addView(label(title, true).apply { maxLines = 2; ellipsize = android.text.TextUtils.TruncateAt.END })
                    if (summary.isNotBlank()) addView(label(summary).apply {
                        maxLines = 2; ellipsize = android.text.TextUtils.TruncateAt.END
                    })
                }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            })
        }
        body.addView(section)
        body.addView(View(context).apply { setBackgroundColor(Palette.divider) }, LayoutParams(LayoutParams.MATCH_PARENT, dp(1)))
        return section
    }

    private fun details(section: LinearLayout, key: String, fields: JSONObject) {
        val content = LinearLayout(context).apply { orientation = VERTICAL; visibility = GONE; tag = "social:row-detail:$key" }
        ReadableDetails.fields(content, profile, fields)
        section.addView(content)
        val subject = (section.getChildAt(0) as LinearLayout).getChildAt(0) as LinearLayout
        val title = subject.getChildAt(0) as TextView
        fun marker(open: Boolean) {
            val glyph = context.getDrawable(if (open) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_chevron_right)?.mutate()?.apply {
                val edge = dp(profile.chevron); setBounds(0, 0, edge, edge); setTint(UiSemantics.Tone.NEUTRAL.ink)
            }
            title.setCompoundDrawablesRelative(null, null, glyph, null); title.compoundDrawablePadding = gap(8)
            subject.stateDescription = context.getString(if (open) R.string.ui_detail_expanded else R.string.ui_detail_collapsed)
        }
        marker(false)
        subject.tag = "social:row-open:$key"; subject.isFocusable = true
        subject.setOnClickListener {
            if (!readBlocked && !pending && scope != null && scope == currentScope()) {
                val open = content.visibility != VISIBLE; content.visibility = if (open) VISIBLE else GONE; marker(open)
            }
        }
    }

    private fun renderGroup(record: JSONObject) {
        val id = record.getString("group_id")
        val hard = record.getJSONArray("hard_permissions")
        val summary = record.getString("soft_prompt_description").ifBlank {
            if (hard.length() == 0) context.getString(R.string.ui_social_no_permissions)
            else context.getString(R.string.ui_social_permissions) + " · " + context.getString(R.string.ui_detail_item_count, hard.length())
        }
        val section = row(record.getString("display_name"), summary)
        section.tag = "social:group:$id"
        val detailFields = JSONObject().put("display_name", record.getString("display_name"))
            .put(context.getString(R.string.ui_social_prompt), record.getString("soft_prompt_description"))
            .put(context.getString(R.string.ui_social_permissions), if (hard.length() == 0)
                context.getString(R.string.ui_social_no_permissions) else JSONArray((0 until hard.length()).map { permissionTitle(hard.getString(it)) }))
            .put(context.getString(R.string.ui_detail_version), record.getLong("group_revision"))
            .put(context.getString(R.string.ui_detail_permission_group), id)
        details(section, id, detailFields)
        if (id != CORE && id != STRANGER) (section.getChildAt(0) as LinearLayout).apply {
            addView(icon(R.drawable.ic_ui_more_vertical, R.string.ui_social_details, "social:group-menu:$id") {}.apply {
                contentDescription = context.getString(R.string.ui_social_edit) + " / " + context.getString(R.string.ui_social_delete)
                tooltipText = contentDescription
                setOnClickListener { anchor ->
                    if (readBlocked || pending || writeUnknown || scope == null || scope != currentScope()) return@setOnClickListener
                    actionMenu?.dismiss()
                    actionMenu = PopupMenu(context, anchor).apply {
                        menu.add(0, 1, 0, R.string.ui_social_edit)
                        menu.add(0, 2, 1, R.string.ui_social_delete)
                        setOnMenuItemClickListener { item ->
                            if (readBlocked || pending || writeUnknown || scope == null || scope != currentScope()) false
                            else when (item.itemId) {
                                1 -> { editGroup(record); true }
                                2 -> {
                                    dialog = AlertDialog.Builder(context).setMessage(context.getString(R.string.ui_social_confirm_delete, record.getString("display_name")))
                                        .setNegativeButton(android.R.string.cancel, null).setPositiveButton(android.R.string.ok) { _, _ ->
                                            password(JSONObject().put("operation", "group_delete").put("group_id", id)
                                                .put("expected_group_revision", record.getLong("group_revision")))
                                        }.show().also { observeDialog(it); SettingsLayout.dialog(it, profile, UiSemantics.CommandRole.DANGER) }
                                    true
                                }
                                else -> false
                            }
                        }
                        show()
                    }
                }
            })
        }
    }

    private fun renderPerson(record: JSONObject) {
        val id = record.getString("person_id")
        val groupId = record.getString("permission_group_id")
        val groupName = (0 until groups.length()).map { groups.getJSONObject(it) }
            .firstOrNull { it.getString("group_id") == groupId }?.getString("display_name") ?: groupId
        val section = row(record.getString("display_name"), groupName)
        section.tag = "social:person:$id"
        if (record.getBoolean("protected") || id == personId) {
            val subject = (section.getChildAt(0) as LinearLayout).getChildAt(0) as LinearLayout
            subject.addView(label(context.getString(R.string.ui_social_protected)))
        }
        else (section.getChildAt(0) as LinearLayout).addView(icon(R.drawable.ic_ui_pencil,
            R.string.ui_social_assign, "social:person-assign:$id") { chooseGroup(record, 0) })
        details(section, id, JSONObject().put("display_name", record.getString("display_name"))
            .put("person_id", id).put("permission_group_id", groupId))
    }

    private fun renderAdmin(record: JSONObject) {
        val section = row(record.getString("person_id"))
        section.tag = "social:admin:${record.getString("person_id")}"
        val state = record.getString("status")
        val stateLabel = when (state) {
            "active" -> context.getString(R.string.ui_social_admin_active)
            "pending" -> context.getString(R.string.ui_social_admin_pending)
            "removed" -> context.getString(R.string.ui_social_admin_removed)
            "revoked" -> context.getString(R.string.ui_social_admin_revoked)
            else -> state
        }
        val credential = when {
            record.isNull("credential_state") -> context.getString(R.string.ui_social_credential_unknown)
            record.getString("credential_state") == "ready" -> context.getString(R.string.ui_social_credential_ready)
            else -> record.getString("credential_state")
        }
        val subject = (section.getChildAt(0) as LinearLayout).getChildAt(0) as LinearLayout
        subject.addView(UiSemantics.status(label(""), profile, "$stateLabel · $credential", when (state) {
            "pending", "revoked" -> UiSemantics.Tone.ATTENTION
            "active" -> UiSemantics.Tone.INFO
            else -> UiSemantics.Tone.NEUTRAL
        }).apply { background = null; setPadding(0, gap(4), 0, gap(4)) })
        details(section, record.getString("person_id"), record)
    }

    private fun chooseGroup(person: JSONObject, pageOffset: Long) {
        request("page", JSONObject().put("dataset", "groups").put("limit", 32).put("offset", pageOffset)) { value ->
            val options = value.getJSONArray("records")
            val available = (0 until options.length()).map { options.getJSONObject(it) }.filter { it.getString("group_id") != CORE }
            val names = available.map { it.getString("display_name") }.toTypedArray()
            var chosen = available.indexOfFirst { it.getString("group_id") == person.getString("permission_group_id") }
            val builder = AlertDialog.Builder(context).setTitle(R.string.ui_social_assign)
                .setSingleChoiceItems(names, chosen) { _, index -> chosen = index }
                .setNegativeButton(android.R.string.cancel, null)
                .setPositiveButton(R.string.ui_social_save) { _, _ ->
                    if (chosen >= 0) password(JSONObject().put("operation", "person_group_assign")
                        .put("target_person_id", person.getString("person_id"))
                        .put("target_group_id", available[chosen].getString("group_id"))
                        .put("expected_relationship_revision", person.getLong("relationship_revision")))
                }
            val total = value.getLong("total")
            if (pageOffset > 0) builder.setNegativeButton(R.string.ui_social_previous) { _, _ -> chooseGroup(person, (pageOffset - 32).coerceAtLeast(0)) }
            if (pageOffset + options.length() < total) builder.setNeutralButton(R.string.ui_social_next) { _, _ -> chooseGroup(person, pageOffset + 32) }
            dialog = builder.show().also { observeDialog(it) }
        }
    }

    private fun editGroup(record: JSONObject?) {
        if (readBlocked || pending || writeUnknown || governanceRevision < 1 || scope == null || currentScope() != scope) return
        val region = LinearLayout(context).apply { orientation = VERTICAL; setPadding(gap(16), gap(8), gap(16), gap(8)) }
        val name = field(region, R.string.ui_social_name, record?.getString("display_name") ?: "", 128)
        val prompt = field(region, R.string.ui_social_prompt, record?.getString("soft_prompt_description") ?: "", 1024).apply {
            minLines = 3; maxLines = Int.MAX_VALUE; gravity = Gravity.TOP or Gravity.START
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
        }
        val old = record?.getJSONArray("hard_permissions") ?: JSONArray()
        val selected = (0 until old.length()).map { old.getString(it) }.toMutableSet()
        val permissionBody = LinearLayout(context).apply { orientation = VERTICAL; visibility = GONE }
        val permissionCount = label(context.getString(R.string.ui_detail_item_count, selected.size))
        val permissionToggle = icon(R.drawable.ic_ui_chevron_right, R.string.ui_social_permissions, "social:permissions-toggle") {}
        permissionToggle.stateDescription = context.getString(R.string.ui_detail_collapsed)
        permissionToggle.setOnClickListener {
            if (readBlocked || pending) return@setOnClickListener
            val open = permissionBody.visibility != VISIBLE
            permissionBody.visibility = if (open) VISIBLE else GONE
            permissionToggle.setImageResource(if (open) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_chevron_right)
            permissionToggle.stateDescription = context.getString(if (open) R.string.ui_detail_expanded else R.string.ui_detail_collapsed)
        }
        region.addView(SettingsActionRow(context, profile).apply {
            addView(label(context.getString(R.string.ui_social_permissions), true), LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            addView(permissionCount); addView(permissionToggle)
        })
        for (index in 0 until permissions.length()) {
            val permission = permissions.getString(index)
            permissionBody.addView(CheckBox(context).apply {
                tag = "social:permission:$permission"; text = permissionTitle(permission); SettingsLayout.text(this, profile, 14)
                minimumHeight = dp(profile.touchTarget); isChecked = permission in selected
                setOnCheckedChangeListener { _, checked ->
                    if (checked) selected.add(permission) else selected.remove(permission)
                    permissionCount.text = context.getString(R.string.ui_detail_item_count, selected.size)
                }
            })
        }
        region.addView(permissionBody)
        dialog = AlertDialog.Builder(context).setTitle(if (record == null) R.string.ui_social_create else R.string.ui_social_edit)
            .setView(SettingsLayout.dialogContent(context, region)).setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.ui_social_save, null).show().also {
                SettingsLayout.dialog(it, profile); observeDialog(it)
            }
        dialog?.getButton(AlertDialog.BUTTON_POSITIVE)?.setOnClickListener {
            if (readBlocked || pending || scope == null || scope != currentScope()) return@setOnClickListener
            if (name.text.isBlank()) { name.error = context.getString(R.string.ui_social_name); return@setOnClickListener }
            val mutation = JSONObject().put("operation", if (record == null) "group_create" else "group_update")
                .put("display_name", name.text.toString()).put("soft_prompt_description", prompt.text.toString())
                .put("hard_permissions", JSONArray(selected.sorted()))
            if (record != null) mutation.put("group_id", record.getString("group_id"))
                .put("expected_group_revision", record.getLong("group_revision"))
            dialog?.dismiss(); dialog = null
            password(mutation)
        }
    }

    private fun password(mutation: JSONObject) {
        if (readBlocked || scope == null || pending || writeUnknown || currentScope() != scope) return
        candidateMutation = JSONObject(mutation.toString()); candidateUnconfirmed = false; controls()
        mutation.put("expected_governance_revision", governanceRevision)
        val secret = EditText(context).apply {
            tag = "social:password"; hint = context.getString(R.string.ui_social_password)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            SettingsLayout.input(this, profile)
            isSaveEnabled = false; importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
            filters = arrayOf(InputFilter.LengthFilter(4096)); secretFields.add(this)
        }
        dialog = AlertDialog.Builder(context).setTitle(R.string.ui_social_password).setView(SettingsLayout.dialogContent(context, secret))
            .setNegativeButton(android.R.string.cancel, null).setPositiveButton(R.string.ui_social_save, null).show().also { SettingsLayout.dialog(it, profile) }
        dialog?.let { shown -> observeDialog(shown) { secret.text.clear(); secretFields.remove(secret) } }
        dialog?.getButton(AlertDialog.BUTTON_POSITIVE)?.setOnClickListener {
            if (readBlocked || pending || scope == null || scope != currentScope()) return@setOnClickListener
            if (secret.text.isEmpty()) return@setOnClickListener
            val payload = JSONObject().put("mutation", mutation).put("password", secret.text.toString())
            secret.text.clear(); pendingSecret = payload; dialog?.dismiss(); dialog = null
            request("save", payload, writing = true) { _ -> offset = 0; read() }
        }
    }

    private fun field(parent: LinearLayout, title: Int, value: String, byteLimit: Int): EditText {
        val fieldLabel = label(context.getString(title)).apply { textSize = profile.font(13) }
        parent.addView(fieldLabel)
        return EditText(context).apply {
            id = View.generateViewId(); fieldLabel.labelFor = id
            setText(value); SettingsLayout.input(this, profile); isSaveEnabled = false
            minimumHeight = dp(profile.touchTarget)
            filters = arrayOf(InputFilter { source, start, end, dest, dstart, dend ->
                val candidate = dest.subSequence(0, dstart).toString() + source.subSequence(start, end) + dest.subSequence(dend, dest.length)
                if (candidate.toByteArray(Charsets.UTF_8).size <= byteLimit) null else ""
            })
            parent.addView(this, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        }
    }

    private fun permissionTitle(permission: String): String {
        val title = when (permission) {
        "group.policy.manage" -> R.string.ui_social_permission_group_policy
        "group.membership.assign" -> R.string.ui_social_permission_group_membership
        "connector.manage" -> R.string.ui_social_permission_connector
        "restricted_data.access" -> R.string.ui_social_permission_restricted
        "automation.manage" -> R.string.ui_social_permission_automation
        "workspace.write" -> R.string.ui_social_permission_workspace
        "process.control" -> R.string.ui_social_permission_process
        "external.publish" -> R.string.ui_social_permission_publish
        "thread.cross_control" -> R.string.ui_social_permission_thread
        "system.maintenance" -> R.string.ui_social_permission_maintenance
        "system.settings" -> R.string.ui_social_permission_settings
        else -> return permission
        }
        return context.getString(title)
    }

    private fun label(value: String, strong: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile, if (strong) 16 else 13)
        setTextColor(if (strong) Palette.ink else UiSemantics.Tone.NEUTRAL.ink); setPadding(0, gap(4), 0, gap(4))
        if (strong) setTypeface(typeface, android.graphics.Typeface.BOLD)
        layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
    }

    private fun icon(drawable: Int, title: Int, key: String, action: () -> Unit) = ImageButton(context).apply {
        tag = key; setImageResource(drawable); contentDescription = context.getString(title); tooltipText = contentDescription
        setColorFilter(Palette.accent); setBackgroundColor(Color.TRANSPARENT)
        layoutParams = LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))
        SettingsLayout.icon(this, profile); setOnClickListener { if (!readBlocked && !pending) action() }
    }

    private fun freeze(view: View, restoration: MutableList<Pair<View, Boolean>>) {
        restoration.add(view to view.isEnabled); view.isEnabled = false
        if (view is ViewGroup) for (index in 0 until view.childCount) freeze(view.getChildAt(index), restoration)
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    private fun gap(value: Int) = dp(profile.spacing(value))

    fun clearSecrets() {
        val unsubmittedDialog = secretFields.isNotEmpty()
        secretFields.forEach { it.text.clear() }; secretFields.clear()
        pendingSecret?.remove("password"); pendingSecret = null
        if (unsubmittedDialog) { dialog?.dismiss(); dialog = null }
    }

    fun release() {
        actionMenu?.dismiss(); actionMenu = null
        generation++; clearSecrets(); dialog?.dismiss(); dialog = null
        scope = null; pending = false; pendingWriting = false; loaded = false; writeUnknown = false
        candidateMutation = null; renderedCandidate = null; candidateUnconfirmed = false; candidateBody.removeAllViews(); candidateBody.visibility = GONE
        pendingRestoration.clear(); lockedDialogViews.clear()
        governanceRevision = 0; personId = ""; groups = JSONArray(); permissions = JSONArray(); offset = 0
        body.removeAllViews(); paging.removeAllViews(); create.isEnabled = false; refresh.isEnabled = false
    }
    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }

    companion object {
        private const val CORE = "PGR_PJ4WTF0WABNMCQFPTHGVE0GR2W"
        private const val STRANGER = "PGR_YBDTZ40HBXKQJP8HKRX4YXYQNP"
    }
}
