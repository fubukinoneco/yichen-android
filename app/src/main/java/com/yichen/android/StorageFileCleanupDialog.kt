package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.text.format.Formatter
import android.view.View
import android.widget.CheckBox
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.text.DateFormat
import java.util.Date

/** Human-only selection and second confirmation; file authority stays in the original owner. */
internal class StorageFileCleanupDialog(
    private val context: Context,
    private val profile: UiDisplayProfile,
    private val currentScope: () -> String?,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val changed: () -> Unit,
) {
    private var dialog: AlertDialog? = null
    private var generation = 0L
    private var source: String? = null

    fun open(category: String = "uploads") {
        require(category in setOf("uploads", "speech"))
        close()
        source = currentScope() ?: return
        selection(category, 0)
    }

    fun close() {
        generation++
        val previous = dialog
        dialog = null
        previous?.setOnDismissListener(null)
        previous?.dismiss()
    }

    private fun current(ticket: Long, shown: AlertDialog) = generation == ticket && dialog === shown && source == currentScope()

    private fun show(value: AlertDialog) {
        dialog?.setOnDismissListener(null)
        dialog?.dismiss()
        dialog = value
        value.setOnDismissListener { if (dialog === value) { dialog = null; generation++ } }
        value.show()
        SettingsLayout.dialog(value, profile)
    }

    private fun selection(category: String, offset: Int) {
        val ticket = ++generation
        val layout = column()
        val categories = SettingsChoiceGroup(context, profile)
        for ((id, kind, title) in listOf(Triple(1, "uploads", R.string.ui_storage_cleanup_uploads),
                                       Triple(2, "speech", R.string.ui_storage_cleanup_generated_speech))) {
            categories.addView(RadioButton(context).apply {
                this.id = id; text = context.getString(title); SettingsLayout.text(this, profile, 14)
                minimumHeight = dp(profile.touchTarget); isChecked = category == kind
            }, RadioGroup.LayoutParams(0, RadioGroup.LayoutParams.WRAP_CONTENT, 1f))
        }
        layout.addView(categories)
        val status = text(context.getString(R.string.ui_storage_loading))
        layout.addView(status)
        val all = CheckBox(context).apply {
            tag = "storage:select-all-page"; SettingsLayout.text(this, profile, 14); minimumHeight = dp(profile.touchTarget)
            isEnabled = false; text = context.getString(R.string.ui_storage_cleanup_all_page, 0)
        }
        layout.addView(all)
        val choices = column()
        val choiceScroll = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL; addView(choices); visibility = View.GONE
        }
        layout.addView(choiceScroll, LinearLayout.LayoutParams(-1, -2))
        val selected = linkedSetOf<String>()
        val checks = mutableListOf<Pair<String, CheckBox>>()
        var updatingAll = false
        val value = AlertDialog.Builder(context).setTitle(R.string.ui_storage_cleanup_title)
            .setView(SettingsLayout.dialogContent(context, layout))
            .setNegativeButton(R.string.ui_cancel, null).setPositiveButton(R.string.ui_storage_cleanup_next, null)
            .setNeutralButton(R.string.ui_storage_cleanup_next_page, null).create()
        value.setOnShowListener {
            value.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = false
            value.getButton(AlertDialog.BUTTON_NEUTRAL).isEnabled = false
        }
        show(value)
        categories.setOnCheckedChangeListener { _, checked ->
            if (dialog === value && source == currentScope()) selection(if (checked == 1) "uploads" else "speech", 0)
        }
        invoke("cleanup_list", JSONObject().put("category", category).put("offset", offset)) listReply@ { result, error ->
            if (!current(ticket, value)) return@listReply
            if (error != null || result == null || result.has("_host_error")) {
                status.setText(R.string.ui_storage_cleanup_read_failed)
                value.getButton(AlertDialog.BUTTON_NEUTRAL).apply {
                    setText(R.string.ui_lifecycle_retry); isEnabled = true
                    setOnClickListener { if (current(ticket, value)) selection(category, offset) }
                }
                return@listReply
            }
            val items = result.optJSONArray("items") ?: JSONArray()
            choiceScroll.visibility = if (items.length() == 0) View.GONE else View.VISIBLE
            status.setText(if (items.length() == 0) R.string.ui_storage_cleanup_empty else if (result.optBoolean("partial"))
                R.string.ui_storage_cleanup_partial_list else R.string.ui_storage_cleanup_copy_names)
            val maximum = result.optInt("max_selection", 32)
            all.text = context.getString(R.string.ui_storage_cleanup_all_page, items.length())
            all.isEnabled = items.length() in 1..maximum
            for (index in 0 until items.length()) {
                val item = items.getJSONObject(index)
                val id = item.getString("id")
                val check = CheckBox(context).apply {
                    text = itemText(item); SettingsLayout.text(this, profile, 14); minimumHeight = dp(profile.touchTarget)
                    setOnCheckedChangeListener { button, checked ->
                        if (checked && selected.size >= maximum) {
                            button.isChecked = false
                            status.text = context.getString(R.string.ui_storage_cleanup_selection_limit, maximum)
                            return@setOnCheckedChangeListener
                        }
                        if (checked) selected.add(id) else selected.remove(id)
                        if (!updatingAll) {
                            updatingAll = true; all.isChecked = selected.size == checks.size && selected.isNotEmpty(); updatingAll = false
                        }
                        value.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = selected.isNotEmpty()
                    }
                }
                checks.add(id to check)
                choices.addView(check, LinearLayout.LayoutParams(-1, -2))
            }
            all.setOnCheckedChangeListener { _, checked ->
                if (!updatingAll) {
                    updatingAll = true
                    checks.forEach { (_, check) -> check.isChecked = checked }
                    updatingAll = false
                }
            }
            if (!result.isNull("next_offset")) value.getButton(AlertDialog.BUTTON_NEUTRAL).apply {
                isEnabled = true; setOnClickListener { selection(category, result.getInt("next_offset")) }
            }
            value.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                if (!current(ticket, value) || selected.isEmpty()) return@setOnClickListener
                buttons(value, false); all.isEnabled = false
                for (index in 0 until categories.childCount) categories.getChildAt(index).isEnabled = false
                checks.forEach { (_, check) -> check.isEnabled = false }
                status.setText(R.string.ui_storage_loading)
                invoke("cleanup_preview", JSONObject().put("selection", JSONArray(selected.toList()))) previewReply@ { preview, previewError ->
                    if (!current(ticket, value)) return@previewReply
                    if (previewError != null || preview == null || preview.has("_host_error")) {
                        status.text = failure(preview, R.string.ui_storage_cleanup_preview_failed)
                        value.getButton(AlertDialog.BUTTON_NEGATIVE).isEnabled = true
                        value.getButton(AlertDialog.BUTTON_POSITIVE).apply {
                            setText(R.string.ui_lifecycle_retry); isEnabled = true
                        }
                    } else confirmation(preview)
                }
            }
        }
    }

    private fun confirmation(preview: JSONObject) {
        val token = preview.optString("token").takeIf { it.isNotBlank() } ?: return
        val ticket = ++generation
        val content = column()
        content.addView(text(context.getString(R.string.ui_storage_cleanup_warning)))
        val items = preview.getJSONArray("items")
        val names = (0 until items.length()).joinToString("\n") { itemText(items.getJSONObject(it)) }
        content.addView(text(context.getString(R.string.ui_storage_cleanup_total, items.length(), size(preview.getLong("size_bytes")))))
        val status = text(names)
        content.addView(status)
        val value = AlertDialog.Builder(context).setTitle(R.string.ui_storage_cleanup_confirm_title)
            .setView(SettingsLayout.dialogContent(context, content))
            .setNegativeButton(R.string.ui_cancel, null).setPositiveButton(R.string.ui_storage_cleanup_delete, null).create()
        show(value)
        value.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            if (!current(ticket, value)) return@setOnClickListener
            buttons(value, false); value.setCancelable(false); value.setCanceledOnTouchOutside(false)
            invoke("cleanup_confirm", JSONObject().put("token", token)) confirmReply@ { result, error ->
                if (!current(ticket, value)) return@confirmReply
                if (error != null || result == null || result.has("_host_error")) {
                    status.text = failure(result)
                    value.setCancelable(true); value.getButton(AlertDialog.BUTTON_NEGATIVE).isEnabled = true
                } else {
                    close(); changed()
                    val failures = result.optJSONArray("failures") ?: JSONArray()
                    val message = context.getString(R.string.ui_storage_cleanup_result, result.getInt("deleted_count"),
                        size(result.getLong("deleted_bytes")), failures.length()) + (0 until failures.length()).joinToString("", prefix = "") {
                        val item = failures.getJSONObject(it)
                        "\n" + context.getString(R.string.ui_storage_cleanup_failure_item, item.getString("name"))
                    }
                    show(AlertDialog.Builder(context).setTitle(R.string.ui_storage_cleanup_title).setMessage(message)
                        .setPositiveButton(android.R.string.ok, null).create())
                }
            }
        }
    }

    private fun failure(result: JSONObject?, fallback: Int = R.string.ui_storage_cleanup_failed): String = context.getString(when (result?.optJSONObject("_host_error")?.optString("code")) {
        "mobile.storage.files.busy" -> R.string.ui_storage_cleanup_busy
        "mobile.storage.files.file_changed", "mobile.storage.files.confirmation_invalid" -> R.string.ui_storage_cleanup_changed
        else -> fallback
    })
    private fun itemText(item: JSONObject): String = item.getString("name") + "\n" + size(item.getLong("size_bytes")) + "  " +
        DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT).format(Date(item.getLong("modified_at_unix_ms")))
    private fun size(bytes: Long) = Formatter.formatFileSize(context, bytes)
    private fun column() = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL; setPadding(gap(16), gap(8), gap(16), gap(8))
    }
    private fun text(value: String) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile); setTextColor(Palette.ink); setPadding(0, gap(8), 0, gap(8))
    }
    private fun buttons(value: AlertDialog, enabled: Boolean) {
        for (which in listOf(AlertDialog.BUTTON_POSITIVE, AlertDialog.BUTTON_NEGATIVE, AlertDialog.BUTTON_NEUTRAL))
            value.getButton(which)?.isEnabled = enabled
    }
    private fun dp(value: Int) = (value * context.resources.displayMetrics.density).toInt()
    private fun gap(value: Int) = dp(profile.spacing(value))
}
