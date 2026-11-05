package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.graphics.Typeface
import android.os.Handler
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.TextView
import org.json.JSONObject

internal object FormalAutomaticUiContract {
    fun settings(value: JSONObject): JSONObject {
        require(value.get("enabled") is Boolean && value.get("driver_bound") is Boolean)
        val revision = value.get("revision")
        require((revision is Int || revision is Long) && (revision as Number).toLong() > 0)
        val chains = value.getJSONObject("chains")
        require(chains.keys().asSequence().toSet() == FormalMemoryUiContract.kinds.toSet())
        FormalMemoryUiContract.kinds.forEach { require(chains.get(it) is Boolean) }
        value.getString("timezone_name")
        return value
    }

    fun update(value: JSONObject, kind: String?, enabled: Boolean): JSONObject {
        settings(value)
        require(kind == null || kind in FormalMemoryUiContract.kinds)
        val chains = JSONObject(value.getJSONObject("chains").toString())
        if (kind != null) chains.put(kind, enabled)
        return JSONObject().put("enabled", if (kind == null) enabled else value.getBoolean("enabled"))
            .put("chains", chains).put("expected_revision", value.getLong("revision"))
    }
}

internal enum class FormalAutomaticNotice { READ_FAILED, READ_TIMEOUT, WRITE_FAILED, WRITE_UNKNOWN }

/** Last confirmed values remain visible, but never authorize an unconfirmed write. */
internal class FormalAutomaticProjectionState {
    var lastConfirmed: JSONObject? = null; private set
    var confirmedLoaded = false; private set
    var pendingOperation: String? = null; private set
    var writeUnknown = false; private set
    var notice: FormalAutomaticNotice? = null; private set
    val pending get() = pendingOperation != null
    val confirmed get() = lastConfirmed.takeIf { confirmedLoaded && !writeUnknown }
    fun canEdit(current: Boolean, organizingBlocked: Boolean) = current && !organizingBlocked && !pending && confirmed != null
    fun begin(operation: String) {
        require(!pending && operation in setOf("automatic.status", "automatic.settings.update"))
        if (operation == "automatic.settings.update") require(confirmed != null)
        pendingOperation = operation; confirmedLoaded = false; notice = null
        if (operation == "automatic.settings.update") writeUnknown = true
    }
    fun accept(value: JSONObject) {
        val accepted = FormalAutomaticUiContract.settings(value)
        lastConfirmed = JSONObject(accepted.toString()); confirmedLoaded = true
        pendingOperation = null; writeUnknown = false; notice = null
    }
    fun fail(operation: String, unconfirmed: Boolean) {
        pendingOperation = null; confirmedLoaded = false
        notice = if (operation == "automatic.settings.update") {
            writeUnknown = true
            if (unconfirmed) FormalAutomaticNotice.WRITE_UNKNOWN else FormalAutomaticNotice.WRITE_FAILED
        } else if (unconfirmed) FormalAutomaticNotice.READ_TIMEOUT else FormalAutomaticNotice.READ_FAILED
    }
    fun invalidate() { confirmedLoaded = false }
    fun reset() {
        lastConfirmed = null; confirmedLoaded = false; pendingOperation = null; writeUnknown = false; notice = null
    }
}

/** Settings only. The scheduled driver belongs to the trusted native owner. */
internal class FormalAutomaticSettingsPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
    private val organizingBlocked: () -> Boolean = { false },
) : LinearLayout(context), SettingsPageHeaderProvider {
    private val handler = Handler(Looper.getMainLooper())
    private var scope: String? = null
    private var foreground = false
    private var released = false
    private val projection = FormalAutomaticProjectionState()
    private var generation = 0L
    private var dialog: AlertDialog? = null
    private var timeout: Runnable? = null
    private var afterDialogSave: (() -> Unit)? = null
    private var rendering = false
    private val state = text(R.string.ui_formal_auto_disconnected).apply { tag = "formal-auto:state" }
    private val lastKnown = text(R.string.ui_formal_auto_unconfirmed).apply { tag = "formal-auto:last-known" }
    private val calendar = text(R.string.ui_formal_auto_calendar)
    private val master = toggle(R.string.ui_formal_auto_enabled, null)
    private val switches = LinkedHashMap<String, Switch>()
    private val labels = listOf(R.string.ui_formal_event, R.string.ui_formal_cognition,
        R.string.ui_formal_social, R.string.ui_formal_weekly, R.string.ui_formal_monthly, R.string.ui_formal_yearly)
    private val refresh = Button(context).apply {
        tag = "formal-auto:refresh"; contentDescription = context.getString(R.string.ui_formal_refresh)
        tooltipText = contentDescription; setText(R.string.ui_formal_refresh)
        setTextColor(Palette.accent); setBackgroundColor(Palette.background)
        SettingsLayout.command(this, profile)
        setOnClickListener { read() }
    }
    private val pageHeading = SettingsActionRow(context, profile).apply {
        addView(text(R.string.ui_formal_auto_title).apply { setTypeface(typeface, Typeface.BOLD) },
            LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        addView(refresh, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
    }

    init {
        orientation = VERTICAL
        setPadding(dp(profile.spacing(16)), dp(profile.spacing(8)), dp(profile.spacing(16)), dp(profile.spacing(16)))
        addView(pageHeading)
        addView(state); addView(lastKnown); addView(calendar)
        addView(text(R.string.ui_formal_auto_cost).apply { tag = "formal-auto:cost" })
        addView(master)
        FormalMemoryUiContract.kinds.forEachIndexed { index, kind ->
            addView(View(context).apply { setBackgroundColor(Palette.divider) }, LayoutParams(LayoutParams.MATCH_PARENT, dp(1)))
            switches[kind] = toggle(labels[index], kind).also { addView(it) }
        }
        render()
    }

    override fun takeHeaderRefresh(): View = refresh.also {
        (it.parent as? ViewGroup)?.removeView(it)
        pageHeading.visibility = GONE
    }

    private fun text(resource: Int) = TextView(context).apply {
        setText(resource); SettingsLayout.text(this, profile); setTextColor(Palette.ink)
        setPadding(0, dp(profile.spacing(8)), 0, dp(profile.spacing(8)))
    }

    private fun toggle(resource: Int, kind: String?) = Switch(context).apply {
        setText(resource); tag = "formal-auto:${kind ?: "enabled"}"
        SettingsLayout.text(this, profile, 14); setTextColor(Palette.ink); minimumHeight = dp(profile.touchTarget)
        setPadding(0, dp(profile.spacing(8)), 0, dp(profile.spacing(8)))
        setOnCheckedChangeListener { _, checked ->
            if (!rendering) {
                val allowed = projection.canEdit(current(), organizingBlocked())
                render()
                if (allowed) { if (checked) confirm(kind) else save(kind, false) }
            }
        }
        layoutParams = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
    }

    fun setForeground(visible: Boolean) {
        if (released) return
        val bound = currentScope()
        val changedScope = scope != bound
        val becomingVisible = visible && !foreground
        if (changedScope) {
            scope = bound; generation++; projection.reset()
            timeout?.let(handler::removeCallbacks); timeout = null
            dialog?.dismiss(); dialog = null; afterDialogSave = null
        }
        if (foreground != visible) {
            foreground = visible
            if (!visible) {
                dialog?.dismiss(); dialog = null; afterDialogSave = null
                // Hiding a view does not revoke or forget an admitted write.
                if (!projection.pending) projection.invalidate()
            }
        }
        if (visible && !projection.confirmedLoaded && !projection.pending &&
            (projection.notice == null || changedScope || becomingVisible)) read()
        render()
    }

    private fun current() = !released && foreground && isAttachedToWindow && isShown && hasWindowFocus() &&
        scope != null && scope == currentScope()

    private fun confirm(kind: String?) {
        if (!projection.canEdit(current(), organizingBlocked())) return
        val bound = scope
        val snapshot = projection.confirmed ?: return
        dialog?.dismiss()
        dialog = AlertDialog.Builder(context).setTitle(R.string.ui_formal_auto_warning_title)
            .setMessage(R.string.ui_formal_auto_warning)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.ui_formal_auto_confirm) { selectedDialog, _ ->
                selectedDialog.dismiss(); dialog = null
                afterDialogSave = {
                    if (scope == bound && currentScope() == bound && projection.confirmed === snapshot) save(kind, true)
                }
                post { runAfterDialogSave() }
            }.show()
    }

    private fun save(kind: String?, enabled: Boolean) {
        val snapshot = projection.confirmed ?: return
        if (!projection.canEdit(current(), organizingBlocked())) return
        call("automatic.settings.update", FormalAutomaticUiContract.update(snapshot, kind, enabled))
    }

    private fun read() {
        if (scope == null) scope = currentScope()
        if (current() && !projection.pending) call("automatic.status", JSONObject())
    }

    private fun runAfterDialogSave() {
        if (!current()) return
        val action = afterDialogSave ?: return
        afterDialogSave = null; action()
    }

    private fun call(operation: String, payload: JSONObject) {
        val bound = scope ?: return
        if (!current() || projection.pending) return
        val requestGeneration = ++generation
        projection.begin(operation); render()
        val deadline = Runnable {
            if (!released && generation == requestGeneration && scope == bound && currentScope() == bound && projection.pending) {
                generation++; timeout = null; projection.fail(operation, unconfirmed = true); render()
            }
        }
        timeout = deadline; handler.postDelayed(deadline, FormalMemoryUiContract.RESPONSE_TIMEOUT_MS)
        try {
            invoke(operation, payload) { response, error ->
                handler.post {
                    if (released || generation != requestGeneration || scope != bound || currentScope() != bound) return@post
                    handler.removeCallbacks(deadline); timeout = null
                    try {
                        require(error == null && response != null && !response.has("_host_error"))
                        val result = response.let { if (it.has("automatic")) it.getJSONObject("automatic") else it }
                        projection.accept(result)
                    } catch (_: Exception) { projection.fail(operation, unconfirmed = false) }
                    render()
                }
            }
        } catch (_: Exception) {
            handler.removeCallbacks(deadline); timeout = null; generation++
            projection.fail(operation, unconfirmed = operation == "automatic.settings.update"); render()
        }
    }

    private fun render() {
        rendering = true
        val snapshot = projection.lastConfirmed
        master.isChecked = snapshot?.getBoolean("enabled") == true
        master.isEnabled = projection.canEdit(current(), organizingBlocked())
        switches.forEach { (kind, control) ->
            control.isChecked = snapshot?.getJSONObject("chains")?.getBoolean(kind) == true
            control.isEnabled = master.isEnabled
        }
        rendering = false
        refresh.isEnabled = current() && !projection.pending
        refresh.alpha = if (refresh.isEnabled) 1f else .45f
        val confirmed = projection.confirmed
        val resource = when {
            projection.pendingOperation == "automatic.settings.update" -> R.string.ui_formal_auto_saving
            projection.pending -> R.string.ui_formal_auto_loading
            projection.notice == FormalAutomaticNotice.READ_TIMEOUT -> R.string.ui_formal_auto_read_timeout
            projection.notice == FormalAutomaticNotice.READ_FAILED -> R.string.ui_formal_auto_read_failed
            projection.notice == FormalAutomaticNotice.WRITE_FAILED -> R.string.ui_formal_auto_write_failed
            projection.writeUnknown -> R.string.ui_formal_auto_write_unknown
            scope == null -> R.string.ui_formal_auto_disconnected
            organizingBlocked() -> R.string.ui_formal_auto_organizing_blocked
            confirmed == null -> R.string.ui_formal_auto_unconfirmed
            !confirmed.getBoolean("enabled") -> R.string.ui_formal_auto_off
            !confirmed.getBoolean("driver_bound") -> R.string.ui_formal_auto_unavailable
            confirmed.optString("reason_code") == "xingshi.organizer.waiting_for_user_quiet" -> R.string.ui_formal_auto_quiet
            confirmed.optInt("active_count") > 0 -> R.string.ui_formal_auto_active
            confirmed.optString("reason_code").startsWith("xingshi.formal.") || confirmed.optString("reason_code").endsWith("denied") -> R.string.ui_formal_auto_unavailable
            else -> R.string.ui_formal_auto_waiting
        }
        UiSemantics.status(state, profile, context.getString(resource), when {
            projection.writeUnknown || organizingBlocked() -> UiSemantics.Tone.ATTENTION
            projection.notice != null -> UiSemantics.Tone.ERROR
            projection.pending -> UiSemantics.Tone.INFO
            (confirmed?.optInt("active_count") ?: 0) > 0 -> UiSemantics.Tone.INFO
            else -> UiSemantics.Tone.NEUTRAL
        })
        if (projection.writeUnknown && projection.notice in setOf(FormalAutomaticNotice.READ_FAILED, FormalAutomaticNotice.READ_TIMEOUT))
            state.text = context.getString(R.string.ui_formal_auto_write_unknown) + "\n" + state.text
        lastKnown.visibility = if (snapshot != null && confirmed == null) VISIBLE else GONE
        lastKnown.text = snapshot?.let { context.getString(R.string.ui_formal_auto_last_known,
            context.getString(if (it.getBoolean("enabled")) R.string.ui_formal_auto_enabled_value else R.string.ui_formal_auto_off)) } ?: ""
        calendar.text = if (snapshot != null) context.getString(R.string.ui_formal_auto_calendar_zone, snapshot.getString("timezone_name"))
            else context.getString(R.string.ui_formal_auto_calendar)
    }

    override fun onAttachedToWindow() { super.onAttachedToWindow(); if (!projection.confirmedLoaded) read(); render() }
    override fun onWindowFocusChanged(hasWindowFocus: Boolean) {
        super.onWindowFocusChanged(hasWindowFocus)
        if (hasWindowFocus) { runAfterDialogSave(); if (!projection.confirmedLoaded && !projection.pending && projection.notice == null) read() }
        render()
    }
    fun release() {
        released = true; generation++; projection.reset(); afterDialogSave = null; timeout = null
        handler.removeCallbacksAndMessages(null); dialog?.dismiss(); dialog = null
    }
    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
}
