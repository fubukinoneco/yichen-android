package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Local owner projections and credential-bound lifecycle commands; no execution or publication. */
internal class SequenceManagementPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
) : LinearLayout(context) {
    private var scope: String? = null
    private var generation = 0L
    private var dashboard: JSONObject? = null
    private var returnTo: (() -> Unit)? = null
    private var credentialDialog: AlertDialog? = null
    private var pendingSecret: JSONObject? = null
    private var writePending = false
    private val heading = label(R.string.sequence_management_title, true)
    private val back = ImageButton(context).apply {
        setImageResource(R.drawable.ic_ui_arrow_left)
        contentDescription = context.getString(R.string.sequence_management_back)
        tooltipText = contentDescription
        imageTintList = ColorStateList.valueOf(Palette.accent)
        background = null
        SettingsLayout.icon(this, profile)
        visibility = View.GONE
        setOnClickListener { if (live()) returnTo?.invoke() }
    }
    private val body = LinearLayout(context).apply { orientation = VERTICAL }

    init {
        orientation = VERTICAL
        tag = "sequence:management"
        setPadding(gap(16), gap(8), gap(16), gap(12))
        addView(horizontal().apply {
            addView(back, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
            addView(heading, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        })
        addView(body)
    }

    fun project(value: String?) {
        if (value == scope) return
        release()
        scope = value
        if (live()) request(context.getString(R.string.sequence_management_title), "management.snapshot", JSONObject(), null) {
            require(it.getJSONObject("management").getBoolean("human_upload_entry").not())
            dashboard = it
            showDashboard()
        }
    }

    private fun live() = scope != null && scope == currentScope()

    private fun begin(title: String, previous: (() -> Unit)?) {
        generation++
        credentialDialog?.dismiss()
        writePending = false
        returnTo = previous
        heading.text = title
        back.visibility = if (previous == null) View.GONE else View.VISIBLE
        body.removeAllViews()
    }

    private fun request(title: String, operation: String, payload: JSONObject,
        previous: (() -> Unit)?, render: (JSONObject) -> Unit) {
        if (!live()) return
        begin(title, previous)
        body.addView(label(R.string.sequence_management_loading, muted = true))
        val ticket = generation
        val source = scope
        invoke(operation, JSONObject(payload.toString())) { result, error ->
            if (generation != ticket || source != scope || !live()) return@invoke
            body.removeAllViews()
            if (result == null || error != null || runCatching { render(result) }.isFailure) {
                body.removeAllViews()
                body.addView(label(R.string.sequence_management_read_error, muted = true))
                body.addView(row(context.getString(R.string.sequence_management_retry), "", R.drawable.ic_ui_refresh) {
                    request(title, operation, payload, previous, render)
                })
            }
        }
    }

    private fun showDashboard() {
        if (!live()) return
        val snapshot = dashboard ?: return
        val management = snapshot.getJSONObject("management")
        begin(context.getString(R.string.sequence_management_title), null)
        body.addView(row(context.getString(R.string.sequence_management_owners),
            context.getString(R.string.sequence_management_node_count, management.getJSONArray("node_owners").length()),
            R.drawable.ic_ui_shield) { showOwners(management) })
        body.addView(row(context.getString(R.string.sequence_management_protocols),
            context.getString(R.string.sequence_management_count, management.getJSONObject("lifecycle").getInt("total")),
            R.drawable.ic_ui_layers) { showProtocols() })
        body.addView(row(context.getString(R.string.sequence_management_interfaces),
            context.getString(R.string.sequence_management_count, management.getInt("interface_count")),
            R.drawable.ic_ui_network) { showInterfaces() })
        body.addView(row(context.getString(R.string.sequence_management_journal),
            context.getString(R.string.sequence_management_count, management.getJSONObject("journal").getInt("records")),
            R.drawable.ic_ui_clock) { showJournal(JSONObject()) })
        body.addView(row(context.getString(R.string.sequence_management_candidates), "", R.drawable.ic_ui_layers) {
            showCandidates(JSONObject())
        })
        body.addView(row(context.getString(R.string.sequence_management_prompt), "", R.drawable.ic_ui_info) { showPromptMenu() })
    }

    private fun showOwners(value: JSONObject) {
        begin(context.getString(R.string.sequence_management_owners), ::showDashboard)
        objects(value.getJSONArray("node_owners")).forEach { owner ->
            fold(body, owner.getString("node_type"), state(owner.getString("state"))) { host ->
                fields(host, owner)
            }
        }
        fold(body, context.getString(R.string.sequence_management_registries)) { fields(it, value, listOf("registry_owners")) }
        fold(body, context.getString(R.string.sequence_management_search_paths)) { fields(it, value.getJSONObject("search_paths")) }
    }

    private fun showProtocols(payload: JSONObject = JSONObject()) = request(
        context.getString(R.string.sequence_management_protocols), "management.lifecycle", payload, ::showDashboard) {
        renderProtocols(it, payload)
    }

    private fun renderProtocols(snapshot: JSONObject, payload: JSONObject) {
        begin(context.getString(R.string.sequence_management_protocols), ::showDashboard)
        val protocols = objects(snapshot.getJSONArray("items"))
        if (protocols.isEmpty()) body.addView(label(R.string.sequence_management_empty, muted = true))
        protocols.forEach { protocol ->
            val current = protocol.getString("state")
            require(current in setOf("enabled", "disabled", "removed"))
            val summary = listOf(protocol.getString("version"), state(current),
                if (protocol.getBoolean("standard")) context.getString(R.string.sequence_management_standard) else "",
                if (protocol.getBoolean("registered") != (current == "enabled"))
                    context.getString(R.string.sequence_management_catalog_unready) else "").filter { it.isNotBlank() }.joinToString(" · ")
            body.addView(row(protocol.getString("protocol_name"), summary, R.drawable.ic_ui_layers) {
                request(protocol.getString("protocol_name"), "management.protocol", JSONObject()
                    .put("protocol_id", protocol.getString("protocol_id"))
                    .put("expected_generation", snapshot.getLong("protocol_generation")),
                    { showProtocols(payload) }) { result ->
                    require(result.getJSONObject("definition").getString("protocol_id") == protocol.getString("protocol_id"))
                    val head = result.getJSONObject("lifecycle")
                    require(head.getLong("revision") == protocol.getLong("revision") &&
                        head.getString("state") == current && head.getString("definition_hash") == protocol.getString("definition_hash"))
                    lifecycleControls(protocol) { showProtocols(payload) }
                    fields(body, result.getJSONObject("definition"), listOf("protocol_id", "version", "entry_node", "description"))
                    fold(body, context.getString(R.string.sequence_management_checks)) { fields(it, result.getJSONObject("reference_check")) }
                    fold(body, context.getString(R.string.sequence_management_owners)) {
                        objects(result.getJSONArray("node_owners")).forEach { node ->
                            fold(it, node.getString("node_id"), state(node.getString("state"))) { item -> fields(item, node) }
                        }
                    }
                    showDefinition(result.getJSONObject("definition"))
                }
            })
        }
        next(snapshot) { showProtocols(JSONObject(payload.toString()).put("offset", it)) }
    }

    private fun lifecycleControls(head: JSONObject, refresh: () -> Unit) {
        if (head.getBoolean("standard")) {
            body.addView(label(R.string.sequence_management_standard, muted = true))
            return
        }
        require(head.getBoolean("manageable"))
        val current = head.getString("state")
        val message = label(state(current), muted = true).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        val controls = horizontal()
        val toggle = Switch(context).apply {
            text = context.getString(if (current == "removed") R.string.sequence_management_restore else R.string.sequence_management_enabled)
            SettingsLayout.text(this, profile, 14)
            setTextColor(Palette.ink)
            minimumHeight = dp(profile.touchTarget)
            isChecked = current == "enabled"
            isEnabled = head.getBoolean("definition_available")
            contentDescription = text
        }
        val remove = ImageButton(context).apply {
            setImageResource(R.drawable.ic_ui_trash)
            contentDescription = context.getString(R.string.sequence_management_remove)
            tooltipText = contentDescription
            imageTintList = ColorStateList.valueOf(Palette.accent)
            background = null
            SettingsLayout.icon(this, profile)
            isEnabled = current != "removed" && head.getBoolean("definition_available")
        }
        controls.addView(toggle, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        controls.addView(remove, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        body.addView(controls)
        body.addView(message)
        body.addView(row(context.getString(R.string.sequence_management_retry), "", R.drawable.ic_ui_refresh, refresh))
        var resetting = false
        toggle.setOnCheckedChangeListener { _, enabled ->
            if (!resetting) {
                resetting = true
                toggle.isChecked = current == "enabled"
                resetting = false
                confirmLifecycle(head, "management.set_enabled", enabled, message, listOf(toggle, remove), refresh)
            }
        }
        remove.setOnClickListener {
            confirmLifecycle(head, "management.remove", null, message, listOf(toggle, remove), refresh)
        }
    }

    private fun confirmLifecycle(head: JSONObject, operation: String, enabled: Boolean?, message: TextView,
        controls: List<View>, refresh: () -> Unit) {
        if (!live() || writePending || credentialDialog != null) return
        val ticket = generation
        val source = scope
        val title = context.getString(when {
            operation == "management.remove" -> R.string.sequence_management_remove
            enabled == true -> R.string.sequence_management_enable
            else -> R.string.sequence_management_disable
        })
        val password = EditText(context).apply {
            id = View.generateViewId()
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            filters = arrayOf(InputFilter.LengthFilter(1024))
            isSingleLine = true
            SettingsLayout.input(this, profile)
            isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
        }
        val form = LinearLayout(context).apply {
            orientation = VERTICAL
            setPadding(gap(20), gap(8), gap(20), 0)
            addView(label(head.getString("protocol_name"), strong = true))
            addView(label(if (operation == "management.remove") R.string.sequence_management_remove_confirmation
                else R.string.sequence_management_change_confirmation))
            addView(label(R.string.ui_identity_password).apply { labelFor = password.id })
            addView(password, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        }
        val dialog = AlertDialog.Builder(context).setTitle(title).setView(SettingsLayout.dialogContent(context, form))
            .setNegativeButton(android.R.string.cancel, null).setPositiveButton(android.R.string.ok, null).create()
        credentialDialog = dialog
        dialog.setOnDismissListener { password.text.clear(); if (credentialDialog === dialog) credentialDialog = null }
        dialog.show(); SettingsLayout.dialog(dialog, profile)
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            if (generation != ticket || source != scope || !live()) { dialog.dismiss(); return@setOnClickListener }
            if (password.text.isEmpty()) { password.error = context.getString(R.string.ui_identity_fields_required); return@setOnClickListener }
            val payload = JSONObject().put("protocol_id", head.getString("protocol_id"))
                .put("expected_revision", head.getLong("revision")).put("password", password.text.toString())
            if (enabled != null) payload.put("enabled", enabled)
            password.text.clear()
            dialog.dismiss()
            writePending = true
            pendingSecret = payload
            controls.forEach { it.isEnabled = false }
            message.text = context.getString(R.string.sequence_management_committing)
            invoke(operation, payload) { result, error ->
                payload.remove("password")
                if (pendingSecret === payload) pendingSecret = null
                if (generation != ticket || source != scope || !live()) return@invoke
                writePending = false
                val expectedState = if (operation == "management.remove") "removed" else if (enabled == true) "enabled" else "disabled"
                val confirmed = error == null && result != null && runCatching {
                    require(!result.has("_host_error") && result.getString("protocol_id") == head.getString("protocol_id") &&
                        result.getString("version") == head.getString("version") && result.getString("definition_hash") == head.getString("definition_hash") &&
                        result.getString("state") == expectedState && result.getLong("revision") == head.getLong("revision") + 1 &&
                        result.getBoolean("history_preserved") && result.getString("inflight_policy") == "continue_frozen" &&
                        result.getBoolean("new_calls_allowed") == (expectedState == "enabled"))
                }.isSuccess
                if (confirmed) refresh() else {
                    // A failed write never replaces the last authoritative row with an optimistic state.
                    val receipt = result?.optJSONObject("_host_error")
                    val code = receipt?.optString("code").orEmpty().ifBlank { error.orEmpty() }
                    message.text = context.getString(when {
                        receipt?.optBoolean("outcome_unknown") == true || result == null || code.isBlank() -> R.string.sequence_management_commit_unknown
                        "revision_conflict" in code -> R.string.sequence_management_revision_conflict
                        "password" in code || "administrator" in code || "authorization" in code -> R.string.sequence_management_authorization_failed
                        else -> R.string.sequence_management_change_failed
                    })
                }
            }
        }
    }

    private fun showInterfaces(kind: String? = null, payload: JSONObject = JSONObject()) {
        val actual = JSONObject(payload.toString())
        if (kind != null) actual.put("kind", kind)
        request(context.getString(R.string.sequence_management_interfaces), "management.interfaces", actual, ::showDashboard) {
            renderInterfaces(it, kind, actual)
        }
    }

    private fun renderInterfaces(result: JSONObject, kind: String?, payload: JSONObject) {
        begin(context.getString(R.string.sequence_management_interfaces), ::showDashboard)
        if (payload.optInt("offset") == 0) {
            fold(body, context.getString(R.string.sequence_management_interface_filter), kind ?: context.getString(R.string.sequence_management_all)) { host ->
                (listOf<String?>(null) + listOf("tool", "mcp", "skill", "script", "frontend", "memory")).forEach { value ->
                    host.addView(row(value ?: context.getString(R.string.sequence_management_all), "", R.drawable.ic_ui_layers) {
                        showInterfaces(value)
                    })
                }
            }
        }
        val items = objects(result.getJSONArray("items"))
        if (items.isEmpty()) body.addView(label(R.string.sequence_management_empty, muted = true))
        items.forEach { card ->
            body.addView(row(card.getString("display_name"), card.getString("kind"), R.drawable.ic_ui_network) {
                val requestPayload = JSONObject().put("kind", card.getString("kind"))
                    .put("ref_id", card.getString("ref_id"))
                    .put("expected_generation", result.getLong("interface_generation"))
                if (card.getString("kind") == "tool") requestPayload.put("expected_tool_generation", result.getLong("tool_generation"))
                request(card.getString("display_name"), "management.interface", requestPayload,
                    { renderInterfaces(result, kind, payload) }) { detail ->
                    val definition = detail.getJSONObject("definition")
                    require(definition.getString("kind") == card.getString("kind") &&
                        definition.getString("ref_id") == card.getString("ref_id"))
                    fields(body, definition, listOf("kind", "ref_id", "version", "source", "description", "permission_scope"))
                    listOf("input_schema", "output_schema", "frontend_fields", "metadata").forEach { field ->
                        fold(body, field) { fields(it, definition, listOf(field)) }
                    }
                }
            })
        }
        next(result) { showInterfaces(kind, JSONObject(payload.toString()).put("offset", it)) }
    }

    private fun showJournal(payload: JSONObject) = request(context.getString(R.string.sequence_management_journal),
        "management.journal", payload, ::showDashboard) { result -> renderJournal(result, payload) }

    private fun renderJournal(result: JSONObject, payload: JSONObject) {
        begin(context.getString(R.string.sequence_management_journal), ::showDashboard)
        val items = objects(result.getJSONArray("items"))
        if (items.isEmpty()) body.addView(label(R.string.sequence_management_empty, muted = true))
        items.forEach { item ->
            body.addView(row(item.getString("protocol_id"), state(item.getString("status")), R.drawable.ic_ui_clock) {
                showInvocation(item.getString("invocation_id"), JSONObject(), { renderJournal(result, payload) })
            })
        }
        next(result) { showJournal(JSONObject(payload.toString()).put("offset", it).put("anchor", result.getLong("anchor"))) }
    }

    private fun showInvocation(id: String, payload: JSONObject, previous: () -> Unit) {
        val requestPayload = JSONObject(payload.toString()).put("invocation_id", id)
        request(context.getString(R.string.sequence_management_invocation), "management.invocation", requestPayload, previous) { result ->
            require(result.getString("invocation_id") == id)
            fields(body, result, listOf("invocation_id", "protocol_id", "protocol_version", "registry_generation", "status",
                "current_node_id", "started_at", "finished_at", "parent_operation_id"))
            fold(body, context.getString(R.string.sequence_management_receipts)) { host ->
                objects(result.getJSONArray("nodes")).forEach { node ->
                    fold(host, node.getString("node_id"), state(node.getString("status"))) { fields(it, node) }
                }
            }
            fold(body, context.getString(R.string.sequence_management_lineage)) {
                fields(it, result, listOf("caller_binding", "input_hash", "output_hash", "script_manifest_hash"))
            }
            next(result) { showInvocation(id, JSONObject().put("offset", it), previous) }
        }
    }

    private fun showCandidates(payload: JSONObject) = request(context.getString(R.string.sequence_management_candidates),
        "management.candidates", payload, ::showDashboard) { result -> renderCandidates(result, payload) }

    private fun renderCandidates(result: JSONObject, payload: JSONObject) {
        begin(context.getString(R.string.sequence_management_candidates), ::showDashboard)
        val items = objects(result.getJSONArray("items"))
        if (items.isEmpty()) body.addView(label(R.string.sequence_management_empty, muted = true))
        items.forEach { item ->
            body.addView(row(item.optString("protocol_id", item.getString("candidate_id")), state(item.getString("state")), R.drawable.ic_ui_layers) {
                request(context.getString(R.string.sequence_management_candidate), "management.candidate", JSONObject()
                    .put("candidate_id", item.getString("candidate_id")), { renderCandidates(result, payload) }) { detail ->
                    require(detail.getString("candidate_id") == item.getString("candidate_id"))
                    fields(body, detail, listOf("publication_state", "registered", "publication_authority_verified", "package"))
                    fold(body, context.getString(R.string.sequence_management_checks)) { fields(it, detail.getJSONObject("reference_check")) }
                    showDefinition(detail.getJSONObject("definition"))
                    fold(body, context.getString(R.string.sequence_management_receipts)) { fields(it, detail, listOf("publication", "candidate")) }
                }
            })
        }
        if (result.optBoolean("bounded")) body.addView(label(R.string.sequence_management_bounded, muted = true))
        next(result) { showCandidates(JSONObject(payload.toString()).put("offset", it)) }
    }

    private fun showPromptMenu() {
        begin(context.getString(R.string.sequence_management_prompt), ::showDashboard)
        listOf("configuration" to R.string.sequence_management_prompt_configuration,
            "latest" to R.string.sequence_management_prompt_latest).forEach { (source, label) ->
            body.addView(row(context.getString(label), "", R.drawable.ic_ui_info) {
                request(context.getString(label), "management.prompt", JSONObject().put("source", source).put("work_mode_id", 1),
                    ::showPromptMenu) { result -> fields(body, result) }
            })
        }
    }

    private fun showDefinition(value: JSONObject) {
        fold(body, context.getString(R.string.sequence_management_definition)) { host ->
            fields(host, value, value.keys().asSequence().filter { it !in listOf("nodes", "bindings") }.toList())
        }
        fold(body, context.getString(R.string.sequence_management_nodes)) { host ->
            objects(value.getJSONArray("nodes")).forEach { node ->
                fold(host, node.getString("title"), node.getString("node_type")) { fields(it, node) }
            }
        }
        fold(body, context.getString(R.string.sequence_management_bindings)) { fields(it, value, listOf("bindings")) }
    }

    private fun next(value: JSONObject, action: (Int) -> Unit) {
        if (value.has("next_offset") && !value.isNull("next_offset")) body.addView(row(
            context.getString(R.string.sequence_management_next), "", R.drawable.ic_ui_chevron_down) { action(value.getInt("next_offset")) })
    }

    private fun fields(parent: LinearLayout, value: JSONObject, names: List<String> = value.keys().asSequence().toList()) {
        names.filter(value::has).forEach { name ->
            ReadableDetails.field(parent, profile, ReadableDetails.title(context, name), value.get(name))
        }
    }

    private fun fold(parent: LinearLayout, title: String, summary: String = "", populate: (LinearLayout) -> Unit) {
        val container = LinearLayout(context).apply { orientation = VERTICAL }
        val details = LinearLayout(context).apply { orientation = VERTICAL; visibility = View.GONE; setPadding(gap(12), 0, 0, 0) }
        var loaded = false
        val header = row(title, summary, R.drawable.ic_ui_chevron_right) {
            val open = details.visibility != View.VISIBLE
            if (open && !loaded) { loaded = true; populate(details) }
            details.visibility = if (open) View.VISIBLE else View.GONE
        }
        container.addView(header)
        container.addView(details)
        parent.addView(container)
    }

    private fun row(title: String, summary: String, drawable: Int, action: () -> Unit) = horizontal().apply {
        minimumHeight = dp(profile.touchTarget)
        setPadding(0, gap(6), 0, gap(6))
        isFocusable = true
        isClickable = true
        contentDescription = listOf(title, summary).filter { it.isNotBlank() }.joinToString("; ")
        addView(ImageView(context).apply {
            setImageResource(drawable)
            imageTintList = ColorStateList.valueOf(Palette.accent)
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }, LayoutParams(dp(profile.toolbarGlyph), dp(profile.toolbarGlyph)).apply { marginEnd = gap(10) })
        addView(LinearLayout(context).apply {
            orientation = VERTICAL
            addView(label(title))
            if (summary.isNotBlank()) addView(label(summary, muted = true).apply { textSize = profile.font(12) })
        }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        setOnClickListener { if (live()) action() }
    }

    private fun state(value: String): String {
        val label = when (value) {
            "runtime_internal" -> R.string.sequence_management_state_internal
            "owner_unavailable", "interface_unavailable", "binding_unavailable", "not_frozen" -> R.string.sequence_management_state_unavailable
            "installed_without_bindings" -> R.string.sequence_management_state_unbound
            "frozen_no_authority_marker" -> R.string.sequence_management_state_marker
            "trusted_binding", "owner_installed", "requires_runtime_authorization" -> R.string.sequence_management_state_bound
            "completed", "succeeded" -> R.string.sequence_management_state_completed
            "blocked", "recovery_blocked" -> R.string.sequence_management_state_blocked
            "failed", "material_invalid", "material_unavailable" -> R.string.sequence_management_state_failed
            "uncertain", "effect_unknown" -> R.string.sequence_management_state_unknown
            "running", "started", "admitted", "child_started" -> R.string.sequence_management_state_running
            "cancelled" -> R.string.sequence_management_state_cancelled
            "candidate_unverified", "published_unverified" -> R.string.sequence_management_state_unverified
            "enabled" -> R.string.sequence_management_enabled
            "disabled" -> R.string.sequence_management_disabled
            "removed" -> R.string.sequence_management_removed
            else -> return value
        }
        return context.getString(label)
    }

    private fun label(resource: Int, strong: Boolean = false, muted: Boolean = false) = label(context.getString(resource), strong, muted)
    private fun label(value: String, strong: Boolean = false, muted: Boolean = false) = TextView(context).apply {
        text = value
        SettingsLayout.text(this, profile, if (muted) 13 else 16)
        setTextColor(if (muted) Palette.muted else Palette.ink)
        if (strong) setTypeface(typeface, Typeface.BOLD)
        setPadding(0, gap(4), 0, gap(4))
        layoutParams = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
    }
    private fun horizontal() = SettingsActionRow(context, profile)
    private fun gap(value: Int) = dp(profile.spacing(value))
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    private fun objects(value: JSONArray) = (0 until value.length()).map(value::getJSONObject)

    fun release() {
        generation++
        credentialDialog?.dismiss()
        credentialDialog = null
        pendingSecret?.remove("password")
        pendingSecret = null
        writePending = false
        scope = null
        dashboard = null
        returnTo = null
        body.removeAllViews()
        back.visibility = View.GONE
    }
    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }
}
