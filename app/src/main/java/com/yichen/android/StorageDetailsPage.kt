package com.yichen.android

import android.content.Context
import android.graphics.Color
import android.os.Handler
import android.os.Looper
import android.text.format.Formatter
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject
import java.text.DateFormat
import java.util.Date
import java.util.concurrent.Executors

/** On-open statistics; explicitly confirmed file cleanup remains in the original owner. */
internal class StorageDetailsPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val currentIdentity: () -> JSONObject,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
) : LinearLayout(context), SettingsPageHeaderProvider {
    private val main = Handler(Looper.getMainLooper())
    private val reader = Executors.newSingleThreadExecutor()
    private var generation = 0L
    private var scope: String? = null
    private var foreground = false
    private var closed = false
    private var physicalPending = false
    private var formalPending = false
    private var cachePending = false
    private var cacheCleanupPending = false
    private var pending = false
    private var needsRead = true
    private var physical: MobileStorageStats.Snapshot? = null
    private var formal: JSONObject? = null
    private var formalUnavailable = false
    private var cache: JSONObject? = null
    private var cacheError: String? = null
    private var cacheMessage: String? = null
    private var detailsExpanded = false
    private val cleanup = StorageFileCleanupDialog(context, profile, { identityScope(currentIdentity()) }, invoke) {
        needsRead = true
        read()
    }
    private val status = text(context.getString(R.string.ui_storage_loading))
    private val body = LinearLayout(context).apply { orientation = VERTICAL }
    private val refresh = Button(context).apply {
        tag = "storage:refresh"; setText(R.string.ui_persona_refresh)
        contentDescription = context.getString(R.string.ui_storage_refresh); tooltipText = contentDescription
        background = null; setTextColor(Palette.accent)
        setOnClickListener { if (!pending && !physicalPending) { needsRead = true; read() } }
        SettingsLayout.command(this, profile)
    }

    init {
        orientation = VERTICAL; tag = "storage:page"
        val heading = SettingsActionRow(context, profile)
        heading.addView(status, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        heading.addView(refresh, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginStart = dp(8) })
        addView(heading); addView(body)
    }

    override fun takeHeaderRefresh(): View = refresh.also {
        (it.parent as? ViewGroup)?.removeView(it)
    }

    private fun identityScope(value: JSONObject) = if (value.optBoolean("authenticated") && value.optBoolean("formal_ready"))
        value.optString("auth_session_id").takeIf { it.isNotBlank() } else null

    fun project(identity: JSONObject) {
        val next = identityScope(identity)
        if (next != scope) {
            cleanup.close()
            generation++; scope = next; needsRead = true; pending = false; formalPending = false
            cachePending = false; cache = null; cacheError = null; cacheMessage = null; detailsExpanded = false
            physical = null; formal = null; formalUnavailable = false; body.removeAllViews()
        }
        if (foreground && needsRead) read()
    }

    fun setForeground(value: Boolean) {
        if (closed || foreground == value) return
        foreground = value
        generation++; pending = false; formalPending = false
        cachePending = false
        if (value) { needsRead = true; read() } else { cleanup.close(); needsRead = true; refresh.isEnabled = false }
    }

    private fun read() {
        if (closed || !foreground || physicalPending || pending || cacheCleanupPending) return
        val identity = currentIdentity()
        val source = identityScope(identity)
        if (source != scope) { project(identity); return }
        val ticket = ++generation
        needsRead = false; pending = true; physicalPending = true
        formalPending = source != null
        cachePending = source != null; cache = null; cacheError = null
        physical = null; formal = null; formalUnavailable = source == null
        status.setText(R.string.ui_storage_loading); refresh.isEnabled = false; body.removeAllViews()
        reader.execute {
            val snapshot = try { MobileStorageStats.read(context, if (source == null) null else identity.optString("identity_directory")) }
                catch (_: Exception) { null }
            main.post {
                physicalPending = false
                if (!closed && foreground && generation == ticket && identityScope(currentIdentity()) == source) {
                    physical = snapshot; updatePending(); render()
                } else if (!closed && foreground && needsRead) read()
            }
        }
        if (source != null) invoke("snapshot", JSONObject()) { value, error ->
            if (!closed && foreground && generation == ticket && identityScope(currentIdentity()) == source) {
                formalPending = false; updatePending()
                formalUnavailable = error != null || value == null || value.has("_host_error")
                formal = if (formalUnavailable) null else value
                render()
            }
        }
        if (source != null) invoke("cache_snapshot", JSONObject()) { value, error ->
            if (accepts(ticket, source)) {
                cachePending = false
                cache = if (error == null && value != null && !value.has("_host_error")) value else null
                cacheError = value?.optJSONObject("_host_error")?.optString("code")
                updatePending(); render()
            }
        }
    }

    private fun accepts(ticket: Long, source: String?) = !closed && foreground && generation == ticket &&
        identityScope(currentIdentity()) == source

    private fun updatePending() {
        pending = physicalPending || formalPending || cachePending || cacheCleanupPending
        refresh.isEnabled = foreground && !pending
    }

    private fun clearHarmlessCache() {
        val source = scope ?: return
        if (closed || !foreground || pending || physicalPending || cacheCleanupPending) return
        val ticket = ++generation
        cacheCleanupPending = true; cacheMessage = context.getString(R.string.ui_storage_cache_clearing)
        updatePending(); render()
        invoke("cache_clear", JSONObject()) { result, error ->
            cacheCleanupPending = false
            if (accepts(ticket, source)) {
                cacheMessage = if (error != null || result == null || result.has("_host_error"))
                    context.getString(if (result?.optJSONObject("_host_error")?.optString("code") == "mobile.storage.files.busy")
                        R.string.ui_storage_cleanup_busy else R.string.ui_storage_cache_failed)
                else context.getString(if (result.optBoolean("partial")) R.string.ui_storage_cache_result_partial
                    else R.string.ui_storage_cache_result, result.getInt("deleted_count"), size(result.getLong("deleted_bytes")))
                cache = null; needsRead = true; updatePending(); read()
            } else if (!closed) {
                cacheMessage = null
                updatePending()
                if (foreground && needsRead) read()
            }
        }
    }

    private fun render() {
        body.removeAllViews()
        val value = physical
        if (value == null) { if (!pending) status.setText(R.string.ui_storage_unavailable); return }
        status.text = if (pending) context.getString(R.string.ui_storage_loading)
            else context.getString(R.string.ui_storage_measured, DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT).format(Date(value.at)))
        row(R.string.ui_storage_installed, size(value.appBytes))
        row(R.string.ui_storage_system_cache, size(value.cacheBytes))
        val copies = value.categories["software_copies"]
        row(R.string.ui_storage_software_copies, measured(copies))
        val budget = if (value.appBytes != null && value.cacheBytes != null && copies?.complete == true)
            value.appBytes + value.cacheBytes + copies.bytes else null
        row(R.string.ui_storage_software_budget, size(budget), true)
        body.addView(text(context.getString(R.string.ui_storage_budget_boundary)))
        row(R.string.ui_storage_application_total, if (value.appBytes != null && value.dataBytes != null)
            size(value.appBytes + value.dataBytes) else size(null))
        row(R.string.ui_storage_persistent_data, if (value.dataBytes != null && value.cacheBytes != null)
            size((value.dataBytes - value.cacheBytes).coerceAtLeast(0)) else size(null))
        body.addView(text(context.getString(R.string.ui_storage_system_boundary)))
        cacheControls()
        heading(R.string.ui_storage_current_identity)
        row(R.string.ui_storage_cognition, measured(value.categories["cognition"]))
        row(R.string.ui_storage_transfers, measured(value.categories["transfers"]))
        row(R.string.ui_storage_microphone, measured(value.categories["microphone_temporary"]))
        row(R.string.ui_storage_runtime_settings, measured(value.categories["runtime_and_settings"]))
        body.addView(text(context.getString(R.string.ui_storage_identity_boundary)))
        heading(R.string.ui_storage_cognition_tables)
        val tables = formal?.optJSONArray("categories")
        if (tables == null) body.addView(text(context.getString(if (formalUnavailable)
            R.string.ui_storage_formal_unavailable else R.string.ui_storage_loading))) else {
            for (index in 0 until tables.length()) {
                val item = tables.getJSONObject(index)
                val title = when (item.optString("kind")) {
                    "formal_memory" -> R.string.ui_storage_formal_memory
                    "cognitions" -> R.string.ui_storage_cognitions
                    "cognition_revisions" -> R.string.ui_storage_cognition_revisions
                    "weekly_journals" -> R.string.ui_storage_weekly
                    "monthly_journals" -> R.string.ui_storage_monthly
                    "yearly_journals" -> R.string.ui_storage_yearly
                    else -> continue
                }
                val summary = if (item.optBoolean("available")) context.getString(R.string.ui_storage_table_count,
                    item.getLong("count"), size(item.getLong("payload_bytes"))) else context.getString(R.string.ui_storage_not_initialized)
                row(title, summary)
                if (item.optBoolean("available")) body.addView(text(context.getString(R.string.ui_storage_allocated,
                    if (item.isNull("allocated_bytes")) size(null) else size(item.getLong("allocated_bytes")))))
            }
            body.addView(text(context.getString(if (formal?.optString("allocation_method") == "dbstat")
                R.string.ui_storage_table_boundary else R.string.ui_storage_table_fallback)))
        }
        heading(R.string.ui_storage_retention)
        body.addView(text(context.getString(R.string.ui_storage_retention_current)))
    }

    private fun cacheControls() {
        heading(R.string.ui_storage_cache_title)
        val info = cache
        val summary = when {
            cachePending -> context.getString(R.string.ui_storage_loading)
            scope == null -> context.getString(R.string.ui_storage_cache_signin)
            cacheError == "mobile.storage.files.busy" -> context.getString(R.string.ui_storage_cleanup_busy)
            info == null -> context.getString(R.string.ui_storage_cache_unavailable)
            info.optBoolean("partial") -> context.getString(R.string.ui_storage_partial, size(info.getLong("eligible_bytes")))
            else -> size(info.getLong("eligible_bytes"))
        }
        val action = SettingsActionRow(context, profile)
        action.addView(text(context.getString(R.string.ui_storage_cache_eligible) + "\n" + summary), LayoutParams(0, -2, 1f))
        action.addView(ImageButton(context).apply {
            tag = "storage:cache-clear"; setImageResource(R.drawable.ic_ui_trash); background = null
            setColorFilter(Color.rgb(0, 112, 97)); contentDescription = context.getString(R.string.ui_storage_cache_clear)
            tooltipText = contentDescription; SettingsLayout.icon(this, profile, UiSemantics.CommandRole.DANGER)
            isEnabled = this@StorageDetailsPage.foreground && scope != null && !pending && !cacheCleanupPending && info != null && info.optLong("eligible_bytes") > 0
            setOnClickListener { clearHarmlessCache() }
        }, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)).apply { marginStart = dp(8) })
        body.addView(action)
        cacheMessage?.let { message -> body.addView(text(message).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }) }
        body.addView(text(context.getString(R.string.ui_storage_cache_boundary)))
        val disclosure = SettingsActionRow(context, profile)
        disclosure.addView(text(context.getString(R.string.ui_storage_cache_details)), LayoutParams(0, -2, 1f))
        disclosure.addView(ImageButton(context).apply {
            tag = "storage:cache-details"; background = null
            setImageResource(if (detailsExpanded) R.drawable.ic_ui_chevron_down else R.drawable.ic_ui_chevron_right)
            contentDescription = context.getString(if (detailsExpanded) R.string.ui_storage_cache_collapse else R.string.ui_storage_cache_expand)
            tooltipText = contentDescription; SettingsLayout.icon(this, profile, UiSemantics.CommandRole.SECONDARY)
            setOnClickListener { detailsExpanded = !detailsExpanded; render() }
        }, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)).apply { marginStart = dp(8) })
        body.addView(disclosure)
        if (!detailsExpanded) return
        val items = info?.optJSONArray("items")
        if (items != null) for (index in 0 until items.length()) {
            val item = items.getJSONObject(index)
            val title = when (item.optString("kind")) {
                "renderer_opengl" -> R.string.ui_storage_cache_opengl
                "renderer_skia" -> R.string.ui_storage_cache_skia
                else -> continue
            }
            row(title, if (item.optBoolean("available")) size(item.getLong("size_bytes"))
                else context.getString(R.string.ui_storage_cache_skipped))
        }
        body.addView(text(context.getString(R.string.ui_storage_cleanup_warning)))
        fileCleanupRow(R.string.ui_storage_cleanup_uploads, "uploads")
        fileCleanupRow(R.string.ui_storage_cleanup_generated_speech, "speech")
        body.addView(text(context.getString(R.string.ui_storage_cache_protected)))
    }

    private fun fileCleanupRow(title: Int, category: String) {
        val action = SettingsActionRow(context, profile)
        action.addView(text(context.getString(title)), LayoutParams(0, -2, 1f))
        action.addView(ImageButton(context).apply {
            tag = "storage:cleanup:$category"; setImageResource(R.drawable.ic_ui_trash); background = null
            setColorFilter(Color.rgb(170, 47, 47)); contentDescription = context.getString(R.string.ui_storage_cleanup_title)
            tooltipText = contentDescription; SettingsLayout.icon(this, profile)
            isEnabled = this@StorageDetailsPage.foreground && scope != null && !pending && !cacheCleanupPending
            setOnClickListener { if (this@StorageDetailsPage.foreground && scope != null && !pending && !cacheCleanupPending) cleanup.open(category) }
        }, LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget)).apply { marginStart = dp(8) })
        body.addView(action)
    }

    private fun measured(value: MobileStorageStats.Size?): String = when {
        value == null -> context.getString(R.string.ui_storage_value_unavailable)
        value.complete -> size(value.bytes)
        else -> context.getString(R.string.ui_storage_partial, size(value.bytes))
    }
    private fun size(value: Long?): String = value?.let { Formatter.formatFileSize(context, it) }
        ?: context.getString(R.string.ui_storage_value_unavailable)
    private fun text(value: String, strong: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile); setTextColor(Palette.ink)
        setPadding(0, gap(8), 0, gap(6)); if (strong) setTypeface(typeface, android.graphics.Typeface.BOLD)
    }
    private fun heading(title: Int) { body.addView(text(context.getString(title), true).apply { setPadding(0, gap(20), 0, gap(6)) }) }
    private fun row(title: Int, value: String, strong: Boolean = false) {
        val row = SettingsActionRow(context, profile).apply { gravity = Gravity.TOP }
        row.addView(text(context.getString(title), strong), LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        row.addView(text(value, strong).apply { gravity = Gravity.END; fontFeatureSettings = "tnum" }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        body.addView(row)
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    private fun gap(value: Int) = dp(profile.spacing(value))
    fun release() {
        closed = true; foreground = false; generation++; physical = null; formal = null
        cache = null; cacheMessage = null
        cleanup.close()
        body.removeAllViews(); reader.shutdownNow()
    }
    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }
}
