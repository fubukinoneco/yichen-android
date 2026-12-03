package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.text.InputFilter
import android.text.InputType
import android.view.View
import android.widget.EditText
import android.widget.LinearLayout
import org.json.JSONObject

/** Workbench search settings, separate from its read-only model options. */
internal class SearchSettingsDialog(
    context: Context,
    profile: UiDisplayProfile,
    state: JSONObject,
    canSave: () -> Boolean,
    dismissed: (AlertDialog) -> Unit,
    save: (JSONObject) -> Unit,
) {
    private val configured = state.getBoolean("credential_configured")
    private var selected = if (state.getString("provider") == "deepseek_search") 1 else 0
    private val key = EditText(context).apply {
        setHint(if (configured) R.string.ui_search_settings_key_configured else R.string.ui_search_settings_key)
        inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        isSingleLine = true
        isSaveEnabled = false
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        filters = arrayOf(InputFilter.LengthFilter(4096))
        textSize = profile.font(16)
        minimumHeight = (profile.touchTarget * resources.displayMetrics.density).toInt()
        SettingsLayout.input(this, profile)
        setTextColor(Palette.ink)
    }
    val dialog: AlertDialog = AlertDialog.Builder(context)
        .setTitle(R.string.ui_search_settings_title)
        .setSingleChoiceItems(arrayOf(context.getString(R.string.ui_search_settings_360), "DeepSeek"), selected) { _, which ->
            selected = which
        }
        .setView(LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            val density = resources.displayMetrics.density
            val horizontal = (profile.spacing(20) * density).toInt()
            val vertical = (profile.spacing(8) * density).toInt()
            setPadding(horizontal, vertical, horizontal, vertical)
            addView(key, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        })
        .setPositiveButton(R.string.ui_workbench_save_choice, null)
        .setNegativeButton(android.R.string.cancel, null)
        .apply { if (configured) setNeutralButton(R.string.ui_search_settings_clear_key, null) }
        .create()

    init {
        fun commit(provider: String, action: String, value: String = "") {
            val payload = JSONObject().put("expected_revision", state.getLong("revision"))
                .put("provider", provider).put("credential_action", action)
            if (value.isNotEmpty()) payload.put("api_key", value)
            key.text?.clear()
            dialog.dismiss()
            try { save(payload) } finally { payload.remove("api_key") }
        }
        dialog.setOnDismissListener { key.text?.clear(); dismissed(dialog) }
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                if (!canSave()) return@setOnClickListener
                val value = key.text.toString().trim()
                if (selected == 1 && value.isEmpty() && !configured) {
                    key.error = context.getString(R.string.ui_search_settings_key_required)
                    return@setOnClickListener
                }
                commit(if (selected == 1) "deepseek_search" else "so360_html",
                    if (value.isEmpty()) "keep" else "set", value)
            }
            dialog.getButton(AlertDialog.BUTTON_NEUTRAL)?.setOnClickListener {
                if (canSave()) commit("so360_html", "clear")
            }
        }
    }

    companion object {
        fun errorResource(code: String?): Int? = if (code?.startsWith("mobile.search.") == true)
            when (code.substringAfter("mobile.search.")) {
                "revision_conflict" -> R.string.ui_search_settings_revision_conflict
                "credential_required", "credential_invalid" -> R.string.ui_search_settings_key_required
                "credential_store_failed", "credential_vault_unavailable" -> R.string.ui_search_settings_key_store_failed
                "credential_cleanup_pending" -> R.string.ui_search_settings_cleanup_pending
                else -> R.string.ui_search_settings_unconfirmed
            } else null
    }
}
