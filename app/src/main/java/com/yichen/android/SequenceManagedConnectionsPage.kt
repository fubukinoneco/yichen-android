package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.text.InputFilter
import android.text.InputType
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.Switch
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID
import java.net.URI

/** Explicit local management; the original owner remains the permission authority. */
internal class SequenceManagedConnectionsPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
) : LinearLayout(context) {
    private var scope: String? = null
    private var generation = 0L
    private var busy = false
    private var revision = 0L
    private var viewEpoch = 0L
    private var mutationUnknown = false
    private var confirmDialog: AlertDialog? = null
    private var activeMenu: PopupMenu? = null
    private var secretInput: EditText? = null
    private val pendingPayloads = mutableSetOf<JSONObject>()
    private data class Control(val view: View, val mutation: Boolean, val available: Boolean)
    private val controls = mutableListOf<Control>()
    private val status = label(context.getString(R.string.sequence_managed_loading))
    private val body = LinearLayout(context).apply { orientation = VERTICAL }

    init {
        orientation = VERTICAL
        tag = "sequence:managed-connections"
        setPadding(gap(16), gap(8), gap(16), gap(12))
        status.tag = "sequence:managed-status"
        status.accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        addView(status, wide())
        addView(body, wide())
    }

    fun project(value: String?) {
        if (value == scope) return
        release()
        scope = value
        if (live()) refresh()
    }

    fun release() {
        generation++
        scope = null
        busy = false
        revision = 0
        mutationUnknown = false
        pendingPayloads.forEach { it.remove("bearer") }
        pendingPayloads.clear()
        reset()
        status.setText(R.string.sequence_managed_unavailable)
    }

    override fun onDetachedFromWindow() {
        release()
        super.onDetachedFromWindow()
    }

    override fun onWindowVisibilityChanged(visibility: Int) {
        super.onWindowVisibilityChanged(visibility)
        if (visibility != View.VISIBLE) release()
        else if (scope == null && isAttachedToWindow) project(currentScope())
    }

    private fun clearSecret() {
        secretInput?.text?.clear()
        secretInput = null
    }

    private fun reset() {
        viewEpoch++
        clearSecret()
        activeMenu?.dismiss()
        activeMenu = null
        confirmDialog?.dismiss()
        confirmDialog = null
        controls.clear()
        body.removeAllViews()
    }

    private fun live() = scope != null && scope == currentScope()
    private fun updateEnabled() {
        enabled(body, live() && !busy)
        controls.forEach { it.view.isEnabled = live() && !busy && it.available && (!it.mutation || !mutationUnknown) }
    }

    private fun request(operation: String, payload: JSONObject, mutation: Boolean = false, receive: (JSONObject) -> Unit) {
        if (!live() || busy || mutation && mutationUnknown) { payload.remove("bearer"); return }
        busy = true
        updateEnabled()
        status.setText(R.string.sequence_managed_loading)
        val ticket = ++generation
        val epoch = viewEpoch
        var completed = false
        pendingPayloads.add(payload)
        fun finish(result: JSONObject?, error: String?) {
            payload.remove("bearer")
            pendingPayloads.remove(payload)
            if (completed) return
            completed = true
            if (!live() || generation != ticket || viewEpoch != epoch) return
            busy = false
            val failure = result?.optJSONObject("_host_error")
            if (result == null || error != null || result.has("_host_error")) {
                if (mutation && (result == null || error != null || failure?.opt("outcome_unknown") != false)) mutationUnknown = true
                if (failure?.optString("code") in setOf("mobile.sequence.managed.core_administrator_required",
                    "mobile.sequence.managed.management_scope_revoked", "mobile.sequence.managed.owner_unavailable")) {
                    reset()
                    addRefresh()
                }
                status.setText(if (mutationUnknown) R.string.sequence_managed_unknown else
                    if (failure?.optString("code") == "mobile.sequence.managed.core_administrator_required")
                        R.string.sequence_managed_administrator else R.string.sequence_managed_error)
            } else {
                try { receive(result) }
                catch (_: Exception) {
                    if (mutation) mutationUnknown = true
                    status.setText(if (mutationUnknown) R.string.sequence_managed_unknown else R.string.sequence_managed_error)
                }
            }
            updateEnabled()
        }
        try { invoke("managed.$operation", payload, ::finish) }
        catch (_: Exception) { finish(null, "component.operation_failed") }
    }

    private fun refresh() = request("snapshot", JSONObject()) { value -> render(value); mutationUnknown = false }

    private fun render(value: JSONObject) {
        val version = value.getLong("revision")
        val entries = value.getJSONArray("entries")
        require(version > 0 && entries.length() <= 256)
        for (index in 0 until entries.length()) {
            val entry = entries.getJSONObject(index)
            require(entry.opt("entry_ref") is String && entry.opt("entry_kind") is String && entry.opt("desired_enabled") is Boolean)
        }
        revision = version
        reset()
        status.setText(if (value.optBoolean("restart_required")) R.string.sequence_managed_reconnect
            else R.string.sequence_managed_session_only)
        if (entries.length() == 0) body.addView(label(context.getString(R.string.sequence_managed_empty)), wide())
        for (index in 0 until entries.length()) {
            val entry = entries.getJSONObject(index)
            val ref = entry.getString("entry_ref")
            val approved = entry.opt("configuration_approved") == true
            val kind = entry.getString("entry_kind")
            val knownKind = kind in setOf("mcp", "skill", "tool_package")
            val container = LinearLayout(context).apply { orientation = VERTICAL; tag = "sequence:managed-entry:$ref" }
            val row = SettingsActionRow(context, profile)
            row.addView(glyph(when (kind) {
                "mcp" -> R.drawable.ic_ui_network
                "skill" -> R.drawable.ic_ui_sparkles
                else -> R.drawable.ic_ui_layers
            }), LayoutParams(dp(profile.toolbarGlyph), dp(profile.toolbarGlyph)).apply { marginEnd = gap(10) })
            row.addView(LinearLayout(context).apply {
                orientation = VERTICAL
                addView(label(entry.optString("display_name", ref), true), wide())
                addView(UiSemantics.status(label(""), profile, entryState(entry, value.optBoolean("restart_required")),
                    if (!approved || value.optBoolean("restart_required")) UiSemantics.Tone.ATTENTION else UiSemantics.Tone.NEUTRAL)
                    .apply { background = null; setPadding(0, gap(3), 0, gap(3)) }, wide())
                entry.optString("endpoint").takeIf { it.isNotBlank() }?.let {
                    addView(label(it), wide())
                }
            }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            val on = Switch(context).apply {
                tag = "sequence:managed-enabled:$ref"
                contentDescription = context.getString(R.string.sequence_managed_toggle_label, entry.optString("display_name", ref))
                SettingsLayout.text(this, profile, 14)
                minimumWidth = dp(profile.touchTarget)
                minimumHeight = dp(profile.touchTarget)
                isChecked = entry.getBoolean("desired_enabled")
                setOnClickListener {
                    val desired = isChecked
                    isChecked = !desired
                    if (!live() || busy || mutationUnknown || !approved || !knownKind) return@setOnClickListener
                    confirm(context.getString(R.string.sequence_managed_toggle_confirm, ref)) {
                        save(JSONObject().put("operation", "set_enabled").put("entry_ref", ref)
                            .put("enabled", desired))
                    }
                }
            }
            row.addView(on, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginStart = gap(8) })
            controls.add(Control(on, true, approved && knownKind))
            val more = icon(R.drawable.ic_ui_more_vertical, R.string.sequence_managed_more,
                "sequence:managed-menu:$ref") { anchor ->
                val source = scope
                val epoch = viewEpoch
                val server = serverId(entry)
                val menu = PopupMenu(context, anchor)
                if (server != null && entry.optString("credential_ref") == "credential:android:mcp:$server") {
                    menu.menu.add(0, 1, 0, R.string.sequence_managed_credential).isEnabled = !value.optBoolean("restart_required")
                }
                menu.menu.add(0, 2, 1, R.string.sequence_managed_remove)
                menu.setOnMenuItemClickListener { item ->
                    if (!live() || scope != source || viewEpoch != epoch || busy || mutationUnknown) false
                    else when (item.itemId) {
                        1 -> { credential(entry); true }
                        2 -> {
                            confirm(context.getString(R.string.sequence_managed_remove_confirm, ref)) {
                                save(JSONObject().put("operation", "remove").put("entry_ref", ref))
                            }; true
                        }
                        else -> false
                    }
                }
                activeMenu?.dismiss()
                activeMenu = menu
                menu.setOnDismissListener { if (activeMenu === menu) activeMenu = null }
                menu.show()
            }
            controls.add(Control(more, true, approved && knownKind))
            row.addView(more, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)).apply { marginStart = gap(8) })
            container.addView(row, wide())
            body.addView(container, wide())
            body.addView(View(context).apply { setBackgroundColor(Palette.divider) }, LayoutParams(LayoutParams.MATCH_PARENT, dp(1)))
        }
        body.addView(command(R.string.sequence_managed_add, R.drawable.ic_ui_network, "sequence:managed-add", true) { edit() }, wide())
        addRefresh()
        updateEnabled()
    }

    private fun save(payload: JSONObject) {
        payload.put("expected_revision", revision).put("request_id", "managed_" + UUID.randomUUID())
        request("save", payload, mutation = true, receive = ::render)
    }

    private fun edit() {
        if (!live() || busy) return
        reset()
        status.setText(R.string.sequence_managed_session_only)
        val id = input(R.string.sequence_managed_id, "sequence:managed-id", limit = 65)
        val name = input(R.string.sequence_managed_name, "sequence:managed-name", limit = 129)
        val endpoint = input(R.string.sequence_managed_endpoint, "sequence:managed-endpoint", limit = 2049)
        val token = input(R.string.sequence_managed_token, "sequence:managed-token", true, 8193)
        secretInput = token
        body.addView(command(R.string.sequence_managed_discover, R.drawable.ic_ui_search, "sequence:managed-discover") {
            val address = endpoint.text.toString().trim()
            val server = id.text.toString().trim()
            val displayName = name.text.toString().trim()
            if (!IDENTIFIER.matches(server) || displayName.length !in 1..128 || !validEndpoint(address) ||
                token.text.isNotEmpty() && !validBearer(token.text.toString())) {
                status.setText(R.string.sequence_managed_required)
            } else {
                // Confirmation is bound to this exact destination, not a reusable approval.
                confirm(context.getString(R.string.sequence_managed_destination_confirm, address), secret = true,
                    stillCurrent = { secretInput === token && address == endpoint.text.toString().trim() &&
                        server == id.text.toString().trim() && displayName == name.text.toString().trim() }) {
                    val bearer = token.text.toString()
                    val usesToken = bearer.isNotEmpty()
                    token.text.clear()
                    val payload = JSONObject().put("endpoint", address).put("destination_confirmed", true)
                    if (bearer.isNotEmpty()) payload.put("bearer", bearer)
                    request("discover", payload) { discovered ->
                        require(discovered.opt("credential_stored") == false && discovered.opt("registered") == false &&
                            discovered.opt("enabled") == false)
                        showDiscovered(server, displayName, address, discovered.getJSONArray("tools"), usesToken)
                    }
                }
            }
        }, wide())
        addBack()
        updateEnabled()
    }

    private fun showDiscovered(id: String, name: String, endpoint: String, tools: JSONArray, usesToken: Boolean) {
        require(tools.length() <= 256)
        val names = mutableSetOf<String>()
        for (index in 0 until tools.length()) {
            val tool = tools.getJSONObject(index)
            require(TOOL_NAME.matches(tool.getString("name")) && names.add(tool.getString("name")) &&
                tool.opt("description") is String && tool.opt("input_schema") is JSONObject)
        }
        reset()
        status.setText(R.string.sequence_managed_select_tools)
        body.addView(label(endpoint), wide())
        if (usesToken) body.addView(label(context.getString(R.string.sequence_managed_discovery_token_not_saved)), wide())
        val choices = (0 until tools.length()).map { index ->
            val tool = tools.getJSONObject(index)
            val check = CheckBox(context).apply {
                tag = "sequence:managed-tool:${tool.getString("name")}"
                text = tool.optString("display_name", tool.getString("name"))
                SettingsLayout.text(this, profile, 14)
                isChecked = false
            }
            check.minimumHeight = dp(profile.touchTarget)
            body.addView(check, wide())
            if (tool.optString("description").isNotBlank()) body.addView(label(tool.getString("description")), wide())
            check to tool
        }
        body.addView(command(R.string.sequence_managed_save, R.drawable.ic_ui_check, "sequence:managed-save", true) {
            val selected = JSONArray()
            choices.filter { it.first.isChecked }.forEach { selected.put(it.second) }
            if (selected.length() !in 1..64) status.setText(R.string.sequence_managed_tool_limit)
            else save(JSONObject().put("operation", "mcp.put").put("server_id", id)
                .put("display_name", name).put("endpoint", endpoint).put("enabled", false)
                .put("tools", selected).put("credential_ref",
                    if (usesToken) "credential:android:mcp:$id" else JSONObject.NULL))
        }, wide())
        addBack()
        updateEnabled()
    }

    private fun credential(entry: JSONObject) {
        val server = serverId(entry) ?: return
        if (entry.optString("credential_ref") != "credential:android:mcp:$server") return
        val endpoint = entry.getString("endpoint")
        if (!validEndpoint(endpoint)) return
        reset()
        status.setText(R.string.sequence_managed_session_only)
        body.addView(label(endpoint), wide())
        val token = input(R.string.sequence_managed_token_required, "sequence:managed-token", true, 8193)
        secretInput = token
        body.addView(command(R.string.sequence_managed_set_token, R.drawable.ic_ui_shield, "sequence:managed-set-token", true) {
            if (!validBearer(token.text.toString())) status.setText(R.string.sequence_managed_required)
            else confirm(context.getString(R.string.sequence_managed_credential_confirm, server, endpoint), secret = true,
                stillCurrent = { secretInput === token }) {
                val value = token.text.toString()
                token.text.clear()
                request("credential.set", JSONObject().put("server_id", server).put("bearer", value), mutation = true) { refresh() }
            }
        }, wide())
        body.addView(command(R.string.sequence_managed_clear_token, R.drawable.ic_ui_x, "sequence:managed-clear-token", true) {
            confirm(context.getString(R.string.sequence_managed_clear_confirm, server)) {
                token.text.clear()
                request("credential.clear", JSONObject().put("server_id", server), mutation = true) { refresh() }
            }
        }, wide())
        addBack()
        updateEnabled()
    }

    private fun confirm(message: String, secret: Boolean = false, stillCurrent: () -> Boolean = { true }, action: () -> Unit) {
        if (!live() || busy) return
        val source = scope
        val epoch = viewEpoch
        val ticket = generation
        val secretField = if (secret) secretInput else null
        confirmDialog?.dismiss()
        val dialog = AlertDialog.Builder(context).setTitle(R.string.sequence_managed_title)
            .setMessage(message).setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(android.R.string.ok) { _, _ ->
                if (live() && scope == source && viewEpoch == epoch && generation == ticket && !busy && stillCurrent()) action()
            }.create()
        confirmDialog = dialog
        dialog.setOnDismissListener {
            secretField?.text?.clear()
            if (confirmDialog === dialog) confirmDialog = null
        }
        dialog.show(); SettingsLayout.dialog(dialog, profile)
    }

    private fun input(hintId: Int, key: String, secret: Boolean = false, limit: Int) = EditText(context).apply {
        tag = key
        hint = context.getString(hintId)
        SettingsLayout.input(this, profile)
        setTextColor(Palette.ink)
        setSingleLine(true)
        inputType = if (secret) InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            else InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        isSaveEnabled = false
        minimumHeight = dp(profile.touchTarget)
        filters = arrayOf(InputFilter.LengthFilter(limit))
        body.addView(this, wide())
    }

    private fun command(title: Int, drawable: Int, key: String, mutation: Boolean = false, action: () -> Unit) = SettingsActionRow(context, profile).apply {
        tag = key
        orientation = HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        minimumHeight = dp(profile.touchTarget)
        setPadding(0, gap(6), 0, gap(6))
        isFocusable = true
        contentDescription = context.getString(title)
        selectable(this)
        addView(glyph(drawable), LayoutParams(dp(profile.toolbarGlyph), dp(profile.toolbarGlyph)).apply { marginEnd = gap(10) })
        addView(label(context.getString(title), true).apply { textSize = profile.font(14) }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        addView(glyph(R.drawable.ic_ui_chevron_right), LayoutParams(dp(profile.chevron), dp(profile.chevron)).apply { marginStart = gap(8) })
        controls.add(Control(this, mutation, true))
        setOnClickListener { if (live() && !busy && (!mutation || !mutationUnknown)) action() }
    }

    private fun addRefresh() {
        body.addView(Button(context).apply {
            tag = "sequence:managed-refresh"; setText(R.string.ui_persona_refresh)
            contentDescription = context.getString(R.string.sequence_managed_refresh); tooltipText = contentDescription
            setTextColor(Palette.accent); SettingsLayout.command(this, profile)
            selectable(this)
            controls.add(Control(this, false, true))
            setOnClickListener { if (live() && !busy) refresh() }
        }, wide())
    }
    private fun addBack() { body.addView(command(R.string.sequence_managed_back, R.drawable.ic_ui_arrow_left,
        "sequence:managed-back") { refresh() }, wide()) }

    private fun icon(drawable: Int, title: Int, key: String, action: (View) -> Unit) = ImageButton(context).apply {
        tag = key
        setImageResource(drawable)
        imageTintList = ColorStateList.valueOf(Palette.muted)
        contentDescription = context.getString(title)
        tooltipText = contentDescription
        SettingsLayout.icon(this, profile)
        selectable(this)
        setOnClickListener { if (live() && !busy && !mutationUnknown) action(this) }
    }

    private fun glyph(drawable: Int) = ImageView(context).apply {
        setImageResource(drawable)
        imageTintList = ColorStateList.valueOf(Palette.accent)
        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    private fun selectable(view: View) {
        val value = TypedValue()
        if (context.theme.resolveAttribute(android.R.attr.selectableItemBackground, value, true) && value.resourceId != 0)
            view.setBackgroundResource(value.resourceId)
    }

    private fun serverId(entry: JSONObject): String? {
        if (entry.optString("entry_kind") != "mcp") return null
        val reference = entry.optString("entry_ref")
        if (!reference.startsWith("android:mcp:")) return null
        val id = reference.removePrefix("android:mcp:")
        return id.takeIf { IDENTIFIER.matches(it) && entry.optString("server_ref") == "android:mcp-server:$it" }
    }

    private fun validEndpoint(address: String): Boolean = try {
        val uri = URI(address)
        val host = uri.host?.removePrefix("[")?.removeSuffix("]")
        address.length in 1..2048 && address.none { it.code < 33 || it.code == 127 } && host != null &&
            uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null && uri.port in -1..65535 &&
            (uri.scheme.equals("https", true) || uri.scheme.equals("http", true) && host in setOf("127.0.0.1", "::1"))
    } catch (_: Exception) { false }

    private fun validBearer(value: String) = value.length in 1..8192 && value.none { it.code < 33 || it.code == 127 }

    private fun entryState(entry: JSONObject, reconnect: Boolean): String {
        val kind = context.getString(when (entry.optString("entry_kind")) {
            "mcp" -> R.string.sequence_managed_kind_mcp
            "skill" -> R.string.sequence_managed_kind_skill
            "tool_package" -> R.string.sequence_managed_kind_package
            else -> R.string.sequence_managed_kind_unknown
        })
        val state = context.getString(when {
            entry.opt("configuration_approved") != true -> R.string.sequence_managed_unapproved
            reconnect -> R.string.sequence_managed_pending_reconnect
            !entry.getBoolean("desired_enabled") -> R.string.sequence_managed_disabled
            else -> R.string.sequence_managed_not_probed
        })
        val credential = if (entry.optString("entry_kind") != "mcp" || entry.isNull("credential_ref")) "" else
            context.getString(if (entry.optBoolean("credential_available")) R.string.sequence_managed_token_available
                else R.string.sequence_managed_token_missing)
        return listOf(kind, state, credential).filter { it.isNotEmpty() }.joinToString(" / ")
    }

    private fun label(value: String, strong: Boolean = false) = TextView(context).apply {
        text = value
        SettingsLayout.text(this, profile, if (strong) 16 else 13)
        setTextColor(if (strong) Palette.ink else Palette.muted)
        setPadding(0, gap(6), 0, gap(6))
    }
    private fun enabled(view: View, value: Boolean) {
        view.isEnabled = value
        if (view is android.view.ViewGroup) for (index in 0 until view.childCount) enabled(view.getChildAt(index), value)
    }
    private fun wide() = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
    private fun gap(value: Int) = dp(profile.spacing(value))
    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()

    private companion object {
        val IDENTIFIER = Regex("[a-zA-Z][a-zA-Z0-9_-]{0,63}")
        val TOOL_NAME = Regex("[a-zA-Z0-9_.-]{1,128}")
    }
}
