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
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant

/** Original human type/path maintenance, projected from one formal owner. */
internal class MemoryMaintenancePage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val canonicalId: String,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
) : LinearLayout(context) {
    private var scope: String? = null
    private var foreground = false
    private var epoch = 0L
    private var attemptedRead = false
    private var loading = false
    private var saving = false
    private var authorizing = false
    private var writeBlocked = false
    private var target: JSONObject? = null
    private var latest: JSONObject? = null
    private var dialog: AlertDialog? = null
    private var passwordField: EditText? = null
    private var pendingSecret: JSONObject? = null
    private var selectedType = ""
    private val editFields = mutableListOf<EditText>()
    private val editControls = mutableListOf<View>()
    private val pathFields = linkedMapOf<String, EditText>()
    private val status = label(context.getString(R.string.ui_memory_maintenance_unavailable)).apply {
        tag = "memory-maintenance:status"; accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
    }
    private val metadata = LinearLayout(context).apply { orientation = VERTICAL }
    private val editor = LinearLayout(context).apply { orientation = VERTICAL }
    private val review = LinearLayout(context).apply { orientation = VERTICAL; visibility = GONE }
    private var reason: EditText? = null
    private var typeSelector: Spinner? = null
    private var acceptLatest: Button? = null
    private val reload = command(R.string.ui_memory_maintenance_reload, "memory-maintenance:reload") { readTarget() }
    private val save = command(R.string.ui_memory_maintenance_save, "memory-maintenance:save") { confirm("update") }
        .apply { UiSemantics.command(this, profile, UiSemantics.CommandRole.PRIMARY) }
    private val tombstone = command(R.string.ui_memory_maintenance_tombstone, "memory-maintenance:tombstone", true) { confirm("tombstone") }

    init {
        orientation = VERTICAL; tag = "memory-maintenance:page"; isSaveEnabled = false
        addView(status); addView(metadata); addView(editor); addView(review); addView(reload)
        addView(save); addView(tombstone)
        controls()
    }

    fun project(value: String?) {
        if (scope != value) {
            val visible = foreground
            release(); foreground = visible; scope = value
            status.setText(R.string.ui_memory_maintenance_unavailable)
        }
        controls()
        if (active() && !attemptedRead) readTarget()
    }

    fun setForeground(value: Boolean) {
        if (foreground == value) { controls(); return }
        foreground = value
        if (!value) {
            epoch++
            pendingSecret?.remove("password"); pendingSecret = null
            if (saving) { writeBlocked = true; status.setText(R.string.ui_memory_maintenance_unknown) }
            else if (loading) status.setText(R.string.ui_memory_maintenance_read_interrupted)
            if (loading && target == null) attemptedRead = false
            loading = false; saving = false; clearDialog()
        }
        controls()
        if (active() && !attemptedRead) readTarget()
    }

    private fun active() = foreground && scope != null && currentScope() == scope
    private fun editable() = active() && target != null && !loading && !saving && !authorizing
    private fun controls() {
        reload.isEnabled = active() && !loading && !saving && !authorizing
        save.isEnabled = editable() && !writeBlocked
        tombstone.isEnabled = editable() && !writeBlocked
        editFields.forEach { it.isEnabled = editable() }
        editControls.forEach { it.isEnabled = editable() }
        acceptLatest?.isEnabled = editable() && latest != null
    }

    private fun readTarget() {
        val source = scope ?: return
        if (!active() || loading || saving || authorizing) return
        val ticket = ++epoch
        loading = true; attemptedRead = true; controls()
        latest = null; acceptLatest = null; review.removeAllViews(); review.visibility = GONE
        status.setText(R.string.ui_memory_maintenance_loading)
        try {
            invoke("target", JSONObject().put("canonical_memory_id", canonicalId)) { value, error ->
                if (ticket != epoch || scope != source || !active()) return@invoke
                loading = false
                if (value == null || !error.isNullOrBlank() || value.has("_host_error")) {
                    status.setText(R.string.ui_memory_maintenance_read_failed)
                } else try {
                    val result = validTarget(value)
                    if (target == null) {
                        target = result; renderTarget(); status.text = ""
                    } else {
                        latest = result; renderReview()
                        status.setText(R.string.ui_memory_maintenance_latest_ready)
                    }
                } catch (_: Exception) { status.setText(R.string.ui_memory_maintenance_read_failed) }
                controls()
            }
        } catch (_: Exception) {
            if (ticket == epoch && scope == source && active()) {
                loading = false; status.setText(R.string.ui_memory_maintenance_read_failed); controls()
            }
        }
    }

    private fun validTarget(value: JSONObject, allowMissingModified: Boolean = false): JSONObject {
        val result = JSONObject(value.toString())
        check(result.getString("canonical_memory_id") == canonicalId)
        val zones = result.getJSONObject("zones")
        check(zones.getString("canonical_memory_id") == canonicalId && zones.getInt("zone_schema_version") == 1)
        check(zones.keys().asSequence().toSet() == ZONE_KEYS)
        val revision = result.getLong("revision")
        val updated = result.getLong("updated_at_unix_ms")
        check(revision > 0 && updated == revision && result.getLong("created_at_unix_ms") in 1..updated)
        val modified = result.optString("modified_at")
        check(allowMissingModified || modified.isNotBlank())
        if (modified.isNotBlank()) check(Instant.parse(modified).toEpochMilli() == updated)
        else result.put("modified_at", Instant.ofEpochMilli(updated).toString())
        check(zones.getJSONObject("path").keys().asSequence().toSet() == PATH_KEYS)
        check(validType(zones.getString("memory_type")))
        zones.getJSONObject("source_identity"); zones.getJSONArray("body_parts"); zones.getJSONArray("relations")
        check(zones.getJSONObject("memory_status").getString("state") in setOf("complete", "partial", "conflict", "damaged"))
        return result
    }

    private fun renderTarget(preserveReason: String = "") {
        val value = target ?: return
        val zones = value.getJSONObject("zones")
        metadata.removeAllViews(); editor.removeAllViews(); review.removeAllViews(); review.visibility = GONE
        editFields.clear(); editControls.clear(); pathFields.clear(); latest = null; acceptLatest = null
        metadata.addView(label(context.getString(R.string.ui_memory_maintenance_fixed), true))
        metadata.addView(label(canonicalId).apply { setTextIsSelectable(true); tag = "memory-maintenance:canonical-id" })
        metadata.addView(label(context.getString(R.string.ui_memory_maintenance_version, value.getLong("revision").toString())))
        metadata.addView(label(context.getString(R.string.ui_memory_maintenance_modified, value.getString("modified_at"))))
        metadata.addView(label(context.getString(R.string.ui_memory_maintenance_schema, zones.getInt("zone_schema_version"))))
        editor.addView(label(context.getString(R.string.ui_memory_maintenance_type), true))
        selectedType = zones.getString("memory_type")
        typeSelector = Spinner(context).apply {
            tag = "memory-maintenance:type"; minimumHeight = dp(profile.touchTarget); isSaveEnabled = false
        }.also { selector -> editControls.add(selector); editor.addView(selector); updateTypeOptions(selector) }
        editor.addView(label(context.getString(R.string.ui_memory_maintenance_path), true))
        val path = zones.getJSONObject("path")
        for ((key, title) in listOf("ingress_domain" to R.string.ui_memory_maintenance_ingress,
            "stable_endpoint" to R.string.ui_memory_maintenance_endpoint, "activity_scope" to R.string.ui_memory_maintenance_activity)) {
            pathFields[key] = field(editor, title, path.getString(key), "memory-maintenance:path:$key", 1024)
        }
        readonlySection(editor, R.string.ui_memory_maintenance_source, zones.getJSONObject("source_identity"), "source")
        readonlySection(editor, R.string.ui_memory_maintenance_body, zones.getJSONArray("body_parts"), "body")
        readonlySection(editor, R.string.ui_memory_maintenance_relations, zones.getJSONArray("relations"), "relations")
        val state = zones.getJSONObject("memory_status")
        editor.addView(label(context.getString(R.string.ui_memory_maintenance_state), true))
        editor.addView(label(stateName(state.getString("state"))).apply { tag = "memory-maintenance:state" })
        readonlySection(editor, R.string.ui_memory_maintenance_report, state.opt("objective_report"), "report")
        reason = field(editor, R.string.ui_memory_maintenance_reason, preserveReason, "memory-maintenance:reason", 4096, true)
        controls()
    }

    private fun updateTypeOptions(selector: Spinner) {
        val types = (listOf(selectedType) + DIRECTIONS.flatMap { direction -> CATEGORIES.map { "$direction.$it" } }).distinct()
        selector.onItemSelectedListener = null
        selector.adapter = object : ArrayAdapter<String>(context, android.R.layout.simple_spinner_dropdown_item,
            types + context.getString(R.string.ui_memory_maintenance_custom_type)) {
            override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
                super.getView(position, convertView, parent).apply { (this as? TextView)?.let {
                    SettingsLayout.choiceItem(it, profile); it.minimumHeight = dp(profile.touchTarget)
                } }
            override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View =
                super.getDropDownView(position, convertView, parent).apply { (this as? TextView)?.let {
                    SettingsLayout.choiceItem(it, profile); it.minimumHeight = dp(profile.touchTarget)
                } }
        }
        selector.setSelection(0, false)
        selector.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onNothingSelected(parent: AdapterView<*>?) {}
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                if (position < types.size) selectedType = types[position]
                else { selector.setSelection(types.indexOf(selectedType).coerceAtLeast(0), false); customType() }
            }
        }
    }

    private fun customType() {
        if (!editable()) return
        val source = scope; val ticket = epoch
        val input = EditText(context).apply {
            isSaveEnabled = false; importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            SettingsLayout.input(this, profile); setText(selectedType); filters = arrayOf(InputFilter.LengthFilter(1024))
        }
        dialog = AlertDialog.Builder(context).setTitle(R.string.ui_memory_maintenance_type).setView(SettingsLayout.dialogContent(context, input))
            .setNegativeButton(android.R.string.cancel, null).setPositiveButton(android.R.string.ok, null).create().also { current ->
                current.setOnDismissListener { if (dialog === current) dialog = null }
                current.show(); SettingsLayout.dialog(current, profile)
                current.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                    if (!active() || source != scope || ticket != epoch) { clearDialog(); return@setOnClickListener }
                    val value = input.text.toString().trim()
                    if (!validType(value)) input.error = context.getString(R.string.ui_memory_maintenance_type_invalid)
                    else { selectedType = value; clearDialog(); typeSelector?.let { updateTypeOptions(it) } }
                }
            }
    }

    private fun draft(): JSONObject {
        check(validType(selectedType))
        val result = JSONObject(target!!.getJSONObject("zones").toString())
        val path = JSONObject(result.getJSONObject("path").toString())
        for ((key, input) in pathFields) {
            val value = input.text.toString().trim()
            if (value.isBlank() || value.toByteArray(Charsets.UTF_8).size > 1024) {
                input.error = context.getString(R.string.ui_memory_maintenance_path_invalid); input.requestFocus()
                throw IllegalArgumentException("path")
            }
            path.put(key, value)
        }
        return result.put("memory_type", selectedType).put("path", path)
    }

    private fun confirm(action: String) {
        if (!editable() || writeBlocked) return
        val justification = reason?.text?.toString()?.trim().orEmpty()
        if (justification.isBlank() || justification.toByteArray(Charsets.UTF_8).size > 4096) {
            reason?.error = context.getString(R.string.ui_memory_maintenance_reason_required); reason?.requestFocus(); return
        }
        val zones = if (action == "update") try { draft() } catch (_: Exception) { return } else null
        val base = JSONObject(target!!.toString()); val source = scope; val ticket = epoch
        authorizing = true; controls()
        val title = if (action == "update") R.string.ui_memory_maintenance_confirm_save else R.string.ui_memory_maintenance_confirm_tombstone
        val warning = if (action == "update") R.string.ui_memory_maintenance_confirm_body else R.string.ui_memory_maintenance_tombstone_warning
        dialog = AlertDialog.Builder(context).setTitle(title).setMessage(context.getString(warning) + "\n\n" + justification)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.ui_memory_maintenance_continue) { _, _ ->
                if (!active() || source != scope || ticket != epoch) { clearDialog(); return@setPositiveButton }
                clearDialog(); passwordDialog(action, base, zones, justification, source, ticket)
            }.create().also { current ->
                current.setOnDismissListener {
                    if (dialog === current) { dialog = null; authorizing = false; controls() }
                }; current.show()
            }
    }

    private fun passwordDialog(action: String, base: JSONObject, zones: JSONObject?, justification: String, source: String?, ticket: Long) {
        authorizing = true; controls()
        val box = LinearLayout(context).apply {
            orientation = VERTICAL; setPadding(dp(profile.spacing(16)), dp(profile.spacing(8)), dp(profile.spacing(16)), dp(profile.spacing(8)))
        }
        box.addView(label(context.getString(R.string.ui_memory_maintenance_password)))
        val password = EditText(context).apply {
            tag = "memory-maintenance:password"; isSaveEnabled = false; isSaveFromParentEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            filters = arrayOf(InputFilter.LengthFilter(4096)); SettingsLayout.input(this, profile)
            minimumHeight = dp(profile.touchTarget)
        }
        passwordField = password; box.addView(password)
        dialog = AlertDialog.Builder(context).setTitle(R.string.ui_memory_maintenance_authorize).setView(SettingsLayout.dialogContent(context, box))
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.ui_memory_maintenance_confirm_execute, null).create().also { current ->
                current.setOnDismissListener {
                    password.text.clear(); if (passwordField === password) passwordField = null
                    if (dialog === current) { dialog = null; authorizing = false; controls() }
                }
                current.show(); SettingsLayout.dialog(current, profile)
                current.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                    if (!active() || source != scope || ticket != epoch || writeBlocked) { clearDialog(); return@setOnClickListener }
                    if (password.text.isEmpty()) { password.error = context.getString(R.string.ui_memory_maintenance_password_required); return@setOnClickListener }
                    val payload = JSONObject().put("canonical_memory_id", canonicalId).put("expected_modified_at", base.getString("modified_at"))
                        .put("action", action).put("zones", zones ?: JSONObject.NULL).put("reason", justification)
                        .put("password", password.text.toString())
                    password.text.clear(); clearDialog(); submit(payload, base, zones)
                }
            }
    }

    private fun submit(payload: JSONObject, base: JSONObject, zones: JSONObject?) {
        val source = scope
        if (!active() || saving || loading || writeBlocked) { payload.remove("password"); return }
        val ticket = ++epoch
        saving = true; pendingSecret = payload; controls(); status.setText(R.string.ui_memory_maintenance_saving)
        try {
            invoke("execute", payload) { value, error ->
                payload.remove("password"); if (pendingSecret === payload) pendingSecret = null
                if (ticket != epoch || scope != source || !active()) return@invoke
                saving = false
                val failure = error ?: value?.optJSONObject("_host_error")?.optString("code")
                if (value == null || !failure.isNullOrBlank()) writeFailure(failure)
                else try {
                    val saved = validTarget(value.getJSONObject("target"), allowMissingModified = true)
                    check(saved.getLong("revision") > base.getLong("revision"))
                    val receipt = value.getJSONObject("receipt")
                    check(receipt.getString("canonical_memory_id") == canonicalId
                        && receipt.getLong("prior_revision") == base.getLong("revision")
                        && receipt.getLong("revision") == saved.getLong("revision"))
                    val resultZones = saved.getJSONObject("zones")
                    if (zones != null) check(sameJson(resultZones, zones))
                    else check(resultZones.getJSONObject("memory_status").getString("state") == "damaged"
                        && resultZones.getJSONArray("relations").length() == 0
                        && resultZones.getJSONArray("body_parts").getJSONObject(0).getString("kind") == "human_maintenance_tombstone")
                    val previousReason = reason?.text?.toString().orEmpty()
                    target = saved; writeBlocked = false; renderTarget(previousReason)
                    status.setText(if (zones != null) R.string.ui_memory_maintenance_saved else R.string.ui_memory_maintenance_tombstoned)
                } catch (_: Exception) { writeFailure(null) }
                controls()
            }
        } catch (_: Exception) {
            payload.remove("password"); if (pendingSecret === payload) pendingSecret = null
            if (ticket == epoch && scope == source && active()) { saving = false; writeFailure(null); controls() }
        }
    }

    private fun writeFailure(code: String?) {
        when {
            code?.contains("maintenance_conflict") == true || code?.contains("source_conflict") == true -> {
                writeBlocked = true; status.setText(R.string.ui_memory_maintenance_conflict)
            }
            code != null && (code == "mobile.memory_maintenance.identity_denied" || code == "xingshi.formal.invalid_request"
                || code.startsWith("governance_credential.") || code.startsWith("identity.")
                || code.contains("access_denied") || code.contains("reauth_failed") || code.contains("request_invalid")) ->
                status.setText(R.string.ui_memory_maintenance_rejected)
            else -> { writeBlocked = true; status.setText(R.string.ui_memory_maintenance_unknown) }
        }
    }

    private fun renderReview() {
        val value = latest ?: return
        review.removeAllViews(); review.visibility = VISIBLE
        readonlySection(review, R.string.ui_memory_maintenance_latest, value, "latest")
        acceptLatest = command(R.string.ui_memory_maintenance_accept_latest, "memory-maintenance:accept-latest") {
            if (!editable()) return@command
            val currentType = selectedType
            val currentPath = pathFields.mapValues { it.value.text.toString() }
            val latestTarget = latest ?: return@command
            val justification = reason?.text?.toString().orEmpty()
            target = latestTarget; writeBlocked = false; renderTarget(justification)
            selectedType = currentType; typeSelector?.let { updateTypeOptions(it) }
            pathFields.forEach { (key, input) -> input.setText(currentPath.getValue(key)) }
            status.setText(R.string.ui_memory_maintenance_accepted_latest); controls()
        }.also { review.addView(it) }
    }

    private fun clearDialog() {
        val previous = dialog; dialog = null
        passwordField?.text?.clear(); passwordField = null
        previous?.dismiss(); authorizing = false
        controls()
    }

    fun release() {
        epoch++; pendingSecret?.remove("password"); pendingSecret = null; clearDialog()
        foreground = false; loading = false; saving = false; attemptedRead = false; writeBlocked = false
        target = null; latest = null; scope = null; selectedType = ""
        editFields.forEach { it.text.clear() }; editFields.clear(); editControls.clear(); pathFields.clear()
        reason = null; typeSelector = null; acceptLatest = null
        metadata.removeAllViews(); editor.removeAllViews(); review.removeAllViews()
        review.visibility = GONE; controls()
    }

    private fun readonlySection(parent: LinearLayout, title: Int, value: Any?, key: String) {
        val content = label("").apply { visibility = GONE; setTextIsSelectable(true); tag = "memory-maintenance:readonly:$key" }
        val row = SettingsActionRow(context, profile).apply { minimumHeight = dp(profile.touchTarget) }
        row.addView(label(context.getString(title), true), LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        val expand = ImageButton(context).apply {
            tag = "memory-maintenance:expand:$key"; contentDescription = context.getString(title); tooltipText = contentDescription
            setImageResource(R.drawable.ic_ui_chevron_down); background = panel(Color.TRANSPARENT)
            SettingsLayout.icon(this, profile)
        }
        row.addView(expand, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)))
        val toggle = {
            if (content.visibility == GONE) { content.text = pretty(value); content.visibility = VISIBLE; expand.rotation = 180f }
            else { content.visibility = GONE; content.text = ""; expand.rotation = 0f }
        }
        row.setOnClickListener { toggle() }; expand.setOnClickListener { toggle() }
        parent.addView(row); parent.addView(content)
    }

    private fun field(parent: LinearLayout, title: Int, value: String, key: String, limit: Int, multiline: Boolean = false): EditText {
        val fieldLabel = label(context.getString(title)).apply { textSize = profile.font(13) }
        parent.addView(fieldLabel)
        return EditText(context).apply {
            id = View.generateViewId(); fieldLabel.labelFor = id
            tag = key; isSaveEnabled = false; importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            inputType = InputType.TYPE_CLASS_TEXT or (if (multiline) InputType.TYPE_TEXT_FLAG_MULTI_LINE else InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)
            filters = arrayOf(InputFilter.LengthFilter(limit)); SettingsLayout.input(this, profile)
            minimumHeight = dp(profile.touchTarget); gravity = Gravity.TOP or Gravity.START
            if (multiline) { minLines = 2; maxLines = 6 } else setSingleLine(true)
            background = SettingsLayout.fieldBackground(context, profile); setText(value)
            editFields.add(this); parent.addView(this, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { bottomMargin = gap(8) })
        }
    }

    private fun label(value: String, strong: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile)
        setTextColor(Palette.ink); setPadding(0, gap(8), 0, gap(6))
        if (strong) setTypeface(typeface, Typeface.BOLD)
    }
    private fun command(title: Int, key: String, danger: Boolean = false, action: () -> Unit) = Button(context).apply {
        tag = key; setText(title); textSize = profile.font(14); isAllCaps = false; minimumHeight = dp(profile.touchTarget)
        setTextColor(if (danger) Color.rgb(164, 49, 53) else Color.rgb(0, 112, 97))
        background = panel(if (danger) Color.rgb(255, 247, 247) else Color.rgb(239, 247, 245))
        SettingsLayout.command(this, profile, role = if (danger) UiSemantics.CommandRole.DANGER else UiSemantics.CommandRole.SECONDARY)
        setOnClickListener { action() }
        layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { topMargin = gap(8) }
    }
    private fun panel(fill: Int) = GradientDrawable().apply {
        setColor(fill); cornerRadius = dp(profile.corner).toFloat(); setStroke(dp(1), Palette.divider)
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    private fun gap(value: Int) = dp(profile.spacing(value))
    private fun validType(value: String): Boolean = value.split('.').let { parts ->
        parts.size == 2 && parts.all { it.isNotBlank() } && value.toByteArray(Charsets.UTF_8).size <= 1024
    }
    private fun pretty(value: Any?): String = when (value) {
        is JSONObject -> value.toString(2)
        is JSONArray -> value.toString(2)
        null, JSONObject.NULL -> context.getString(R.string.ui_memory_maintenance_none)
        else -> value.toString()
    }
    private fun stateName(value: String) = context.getString(when (value) {
        "complete" -> R.string.ui_memory_maintenance_complete
        "partial" -> R.string.ui_memory_maintenance_partial
        "conflict" -> R.string.ui_memory_maintenance_conflicted
        else -> R.string.ui_memory_maintenance_damaged
    })
    private fun sameJson(left: Any?, right: Any?): Boolean = when {
        left is JSONObject && right is JSONObject -> left.keys().asSequence().toSet().let { keys ->
            keys == right.keys().asSequence().toSet() && keys.all { sameJson(left.get(it), right.get(it)) }
        }
        left is JSONArray && right is JSONArray -> left.length() == right.length()
            && (0 until left.length()).all { sameJson(left.get(it), right.get(it)) }
        else -> left == right
    }

    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }
    companion object {
        private val PATH_KEYS = setOf("ingress_domain", "stable_endpoint", "activity_scope")
        private val ZONE_KEYS = setOf("zone_schema_version", "canonical_memory_id", "path", "memory_type", "source_identity", "body_parts", "relations", "memory_status")
        private val DIRECTIONS = listOf("inbound", "outbound", "internal")
        private val CATEGORIES = listOf("human_message", "beichen_expression", "system_notification", "automation_wakeup", "workbench_callback", "tool_event", "repair_event", "sensor_observation", "interaction_response", "beichen_thought")
    }
}
