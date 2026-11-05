package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.graphics.Bitmap
import android.graphics.drawable.AnimatedImageDrawable
import android.graphics.drawable.Drawable
import android.text.InputFilter
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Framework-owned Human library. No Beichen names, categories, tools or command profile. */
internal class FrameworkStickerLibraryPage(context: Context, private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val importImage: (MobileMemeLibrary.Selected, List<String>, Long, (JSONObject?, String?) -> Unit) -> Unit,
    private val selectImage: ((MobileMemeLibrary.Selected?, String?) -> Unit) -> Unit,
    private val decode: (String, String, String, (Drawable?, String?) -> Unit) -> Unit,
    private val decodeSelected: (MobileMemeLibrary.Selected, String, (Drawable?, String?) -> Unit) -> Unit,
    decodeThumbnail: (String, String, String, Int, (Bitmap?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?) : LinearLayout(context), SettingsPageHeaderProvider {
    private var scope: String? = null
    private var generation = 0L
    private var previewGeneration = 0L
    private var pending = false
    private var foreground = false
    private var loaded = false
    private var writable = false
    private var refreshRequired = false
    private var revision = 0L
    private var offset = 0
    private var total = 0
    private var dialog: AlertDialog? = null
    private var preview: ImageView? = null
    private var drawing: Drawable? = null
    private var previewLoading = false
    private var selectingImage = false
    private var editorLoad: (() -> Unit)? = null
    private var editorControls: (() -> Unit)? = null
    private var editorCanSave: (() -> Boolean)? = null
    private val thumbnails = LibraryThumbnailLoader(invoke, decodeThumbnail, currentScope)
    private val status = label("").apply { tag = "stickers:status"; visibility = GONE }
    private val rows = LinearLayout(context).apply { orientation = VERTICAL; tag = "stickers:items" }
    private val search = EditText(context).apply {
        tag = "stickers:search"; setHint(R.string.ui_sticker_search); setSingleLine(true)
        filters = arrayOf(InputFilter.LengthFilter(120)); SettingsLayout.input(this, profile)
        imeOptions = EditorInfo.IME_ACTION_SEARCH
        setOnEditorActionListener { _, action, _ ->
            if (action == EditorInfo.IME_ACTION_SEARCH && !pending) { offset = 0; query(); true } else false
        }
    }
    private val refresh = command(R.string.ui_meme_refresh, "stickers:refresh") { readAll() }
    private val add = icon(R.drawable.ic_ui_plus, R.string.ui_meme_import, "stickers:import") { editTags(null) }
    private val counter = label("")
    private val previous = icon(R.drawable.ic_ui_arrow_left, R.string.ui_meme_previous, "stickers:previous") { offset = maxOf(0, offset - PAGE_SIZE); query() }
    private val next = icon(R.drawable.ic_ui_chevron_right, R.string.ui_meme_next, "stickers:next") { offset += PAGE_SIZE; query() }
    private val pagination = LinearLayout(context).apply {
        orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        addView(counter, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)); addView(previous); addView(next)
        visibility = GONE
    }

    init {
        orientation = VERTICAL; tag = "stickers:page"
        addView(LinearLayout(context).apply {
            orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            addView(search, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            addView(icon(R.drawable.ic_ui_search, R.string.ui_sticker_search, "stickers:search-submit") { offset = 0; query() })
            addView(add); addView(refresh)
        })
        addView(status); addView(rows); addView(pagination)
        controls()
    }

    override fun takeHeaderRefresh(): View = refresh.also { (it.parent as? ViewGroup)?.removeView(it) }

    fun project(value: String?, checkpoint: JSONObject? = null) {
        if (scope != value) {
            release(); scope = value; loaded = false; search.text.clear(); offset = 0; total = 0; rows.removeAllViews()
            checkpoint?.takeIf { value != null && it.optString("scope") == value }?.let {
                search.setText(it.optString("query")); offset = it.optInt("offset").coerceAtLeast(0)
            }
        }
        controls()
        if (scope != null && !loaded) { loaded = true; readAll() }
        if (scope == null) notice(R.string.ui_meme_identity_required)
    }

    fun setForeground(value: Boolean) {
        if (foreground == value) return
        foreground = value
        if (!value) {
            thumbnails.setActive(false)
            if (!selectingImage) dialog?.dismiss()
            clearPreview()
        } else {
            editorLoad?.invoke(); controls()
        }
    }
    fun handleBack(): Boolean = dialog?.takeIf { it.isShowing }?.let { it.cancel(); true } ?: false
    private fun canWrite() = scope != null && currentScope() == scope && writable && !pending && !refreshRequired

    private fun request(operation: String, arguments: JSONObject, writing: Boolean = false, done: (JSONObject) -> Unit) {
        val source = scope ?: return
        if (pending || currentScope() != source || writing && !canWrite()) return
        pending = true; controls(); notice(R.string.ui_meme_loading)
        val ticket = ++generation
        invoke(operation, arguments) { value, error -> settle(ticket, source, value, error, writing, done) }
    }

    private fun settle(ticket: Long, source: String, value: JSONObject?, error: String?, writing: Boolean, done: (JSONObject) -> Unit) {
        if (ticket != generation || source != scope || currentScope() != source) return
        pending = false
        val failure = value?.optJSONObject("_host_error")
        val code = error ?: failure?.optString("code")?.takeIf(String::isNotBlank)
        if (code != null || value == null) {
            val unknown = failure?.optBoolean("outcome_unknown") == true || writing && (error != null || value == null)
            if (writing && (unknown || code.orEmpty().contains("revision_conflict"))) refreshRequired = true
            showError(code.orEmpty(), unknown)
        } else try {
            status.visibility = GONE
            dialog?.window?.decorView?.findViewWithTag<TextView>("stickers:dialog-status")?.visibility = GONE
            done(value)
        } catch (_: Exception) {
            if (writing) refreshRequired = true
            showError("mobile.framework_stickers.invalid_response", writing)
        }
        controls()
    }

    private fun readAll() {
        if (pending || scope == null) return
        refreshRequired = true
        request("status", JSONObject()) { result ->
            writable = result.optString("state") == "ready"
            val readable = result.optString("state") in setOf("ready", "write_authorization_required")
            if (!readable) {
                thumbnails.clear(); rows.removeAllViews(); total = 0
                notice(when (result.optString("state")) {
                    "migration_recovery_required" -> R.string.ui_meme_legacy_recovery_required
                    "migration_conflict" -> R.string.ui_meme_migration_conflict
                    else -> R.string.ui_meme_private_unavailable
                })
                return@request
            }
            request("catalog", JSONObject()) { catalog ->
                revision = catalog.getLong("revision"); refreshRequired = false; query()
                if (result.optBoolean("migration_cleanup_pending")) notice(R.string.ui_meme_migration_cleanup_pending)
            }
        }
    }

    private fun query() {
        request("query", JSONObject().put("query", search.text.toString()).put("limit", PAGE_SIZE).put("offset", offset)) { value ->
            revision = value.getLong("revision"); total = value.getInt("total")
            if (total > 0 && offset >= total) { offset = (total - 1) / PAGE_SIZE * PAGE_SIZE; query(); return@request }
            if (total == 0) offset = 0
            renderRows(value.getJSONArray("items"))
            if (!writable) notice(R.string.ui_meme_private_unavailable)
        }
    }

    private fun renderRows(items: JSONArray) {
        rows.removeAllViews()
        val targets = mutableListOf<LibraryThumbnailLoader.Target>()
        if (items.length() == 0) rows.addView(label(context.getString(R.string.ui_sticker_empty)).apply {
            gravity = Gravity.CENTER; setPadding(0, dp(24), 0, dp(24))
        })
        for (index in 0 until items.length()) {
            val item = items.getJSONObject(index)
            val id = item.getString("id")
            val meaning = tagsText(item)
            val image = LibraryThumbnailLoader.image(context, meaning).apply { tag = "stickers:thumbnail:$id" }
            val row = LinearLayout(context).apply {
                orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; minimumWidth = 0
                tag = "stickers:item:$id"; setPadding(0, dp(8), 0, dp(8))
                isClickable = true; isFocusable = true; contentDescription = meaning
                setOnClickListener { if (!pending) editTags(item) }
                addView(image)
                addView(LinearLayout(context).apply {
                    orientation = VERTICAL; minimumWidth = 0; importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
                    addView(label(meaning, true).apply { maxLines = 3; ellipsize = TextUtils.TruncateAt.END })
                    if (!item.optBoolean("small_ready")) addView(label(context.getString(R.string.ui_meme_original_only)).apply {
                        setTextColor(UiSemantics.Tone.ATTENTION.ink)
                    })
                }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
                addView(icon(R.drawable.ic_ui_pencil, R.string.ui_sticker_edit_tags, "stickers:edit:$id") { editTags(item) })
                addView(icon(R.drawable.ic_ui_trash, R.string.ui_meme_delete, "stickers:delete:$id", UiSemantics.CommandRole.DANGER) { delete(item) })
            }
            rows.addView(row, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
            rows.addView(View(context).apply { setBackgroundColor(Palette.divider) }, LayoutParams(LayoutParams.MATCH_PARENT, dp(1)))
            targets.add(LibraryThumbnailLoader.Target(id, JSONObject().put("sticker_id", id).put("original", false), image, item.optBoolean("small_ready")))
        }
        scope?.let { thumbnails.replace(it, targets) }
        counter.text = context.getString(R.string.ui_meme_count, total, if (total == 0) 0 else offset + 1, minOf(offset + PAGE_SIZE, total))
    }

    private fun editTags(item: JSONObject?) {
        if (pending || dialog != null || scope == null || currentScope() != scope || item == null && !canWrite()) return
        val source = scope ?: return
        var selected: MobileMemeLibrary.Selected? = null
        val body = form()
        val image = ImageView(context).apply {
            tag = "stickers:preview-image"; scaleType = ImageView.ScaleType.FIT_CENTER
            contentDescription = item?.let(::tagsText) ?: context.getString(R.string.ui_meme_import)
            setBackgroundColor(Palette.neutralSoft)
        }
        body.addView(image, LayoutParams(LayoutParams.MATCH_PARENT, dp(220)))
        val original = CheckBox(context).apply {
            tag = "stickers:original"; setText(R.string.ui_meme_original); SettingsLayout.text(this, profile, 14)
            minimumHeight = dp(maxOf(48, profile.touchTarget)); isChecked = item?.optBoolean("small_ready") == false
            visibility = if (item == null) GONE else VISIBLE
        }
        body.addView(original)
        val feedback = label("").apply { tag = "stickers:preview-status" }; body.addView(feedback)
        lateinit var shown: AlertDialog
        val choose = command(R.string.ui_sticker_choose_image, "stickers:choose-image", R.drawable.ic_ui_folder) {
            if (!canWrite() || selectingImage) return@command
            selectingImage = true; controls()
            selectImage { value, error ->
                if (dialog !== shown || !shown.isShowing || scope != source || currentScope() != source) return@selectImage
                selectingImage = false
                if (error != null) showError(error)
                else if (value != null) { selected = value; clearPreview(); editorLoad?.invoke() }
                controls()
            }
        }.apply { visibility = if (item == null) VISIBLE else GONE }
        body.addView(choose)
        val input = EditText(context).apply {
            id = View.generateViewId(); tag = "stickers:tags-input"; minLines = 2; maxLines = 6
            setText(item?.getJSONArray("tags")?.let { values -> (0 until values.length()).joinToString("\n") { values.getString(it) } }.orEmpty())
            filters = arrayOf(InputFilter.LengthFilter(4096)); SettingsLayout.input(this, profile)
            gravity = Gravity.TOP or Gravity.START
        }
        body.addView(label(context.getString(R.string.ui_sticker_meaning_tags)).apply { labelFor = input.id }); body.addView(input)
        body.addView(label("").apply { tag = "stickers:dialog-status" })
        shown = AlertDialog.Builder(context).setTitle(if (item == null) R.string.ui_meme_import else R.string.ui_meme_edit)
            .setView(SettingsLayout.dialogContent(context, body)).setNegativeButton(R.string.ui_cancel, null)
            .setPositiveButton(if (item == null) R.string.ui_meme_import else R.string.ui_meme_save, null).create()
        showDialog(shown)
        editorCanSave = { item != null || selected != null }
        editorControls = {
            input.isEnabled = canWrite() && !selectingImage
            choose.isEnabled = canWrite() && !selectingImage
            original.isEnabled = !pending && !previewLoading && item?.optBoolean("small_ready") == true
        }
        fun load() {
            if (!foreground || dialog !== shown || !shown.isShowing || pending || previewLoading || source != currentScope()) return
            clearPreview(); preview = image
            val ticket = ++previewGeneration
            val selection = selected
            if (item == null && selection == null) {
                feedback.setText(R.string.ui_sticker_image_required); return
            }
            previewLoading = true; feedback.setText(R.string.ui_meme_loading); controls()
            fun pixels(result: Drawable?, error: String?) {
                if (dialog !== shown || !shown.isShowing || ticket != previewGeneration || source != scope || currentScope() != source || !foreground) {
                    (result as? AnimatedImageDrawable)?.stop(); return
                }
                previewLoading = false
                if (result == null || error != null) feedback.setText(R.string.ui_meme_preview_unavailable)
                else { drawing = result; image.setImageDrawable(result); (result as? AnimatedImageDrawable)?.start(); feedback.text = "" }
                controls()
            }
            if (item != null) request("preview", JSONObject().put("sticker_id", item.getString("id")).put("original", original.isChecked)) { value ->
                if (dialog === shown && ticket == previewGeneration && foreground)
                    decode(value.getString("content_base64"), value.getString("mime_type"), source, ::pixels)
            } else if (selection != null) decodeSelected(selection, source, ::pixels)
        }
        editorLoad = ::load
        original.setOnCheckedChangeListener { _, _ -> load() }
        shown.getButton(AlertDialog.BUTTON_POSITIVE).apply {
            tag = "stickers:save"
            setOnClickListener {
                if (!canWrite() || selectingImage) return@setOnClickListener
                val tags = runCatching { FrameworkStickerTags.fromText(input.text.toString()) }.getOrElse {
                    input.error = context.getString(R.string.ui_sticker_tags_invalid); return@setOnClickListener
                }
                if (item == null) {
                    val selection = selected ?: return@setOnClickListener
                    pending = true; controls(); notice(R.string.ui_meme_loading)
                    val ticket = ++generation
                    importImage(selection, tags, revision) { value, error -> settle(ticket, source, value, error, true) {
                        shown.dismiss(); readAll()
                    } }
                } else request("manage", JSONObject().put("operation", "item.update").put("id", item.getString("id"))
                    .put("tags", JSONArray(tags)).put("expected_revision", revision), true) { shown.dismiss(); readAll() }
            }
        }
        load(); controls()
    }

    private fun delete(item: JSONObject) {
        if (!canWrite()) return
        val shown = AlertDialog.Builder(context).setMessage(R.string.ui_sticker_delete_confirm).setNegativeButton(R.string.ui_cancel, null)
            .setPositiveButton(R.string.ui_meme_delete, null).create()
        showDialog(shown, UiSemantics.CommandRole.DANGER)
        shown.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            request("manage", JSONObject().put("operation", "item.delete").put("id", item.getString("id"))
                .put("expected_revision", revision).put("confirm", true), true) { shown.dismiss(); readAll() }
        }
    }

    private fun tagsText(item: JSONObject) = item.getJSONArray("tags").let { values -> (0 until values.length()).joinToString(" / ") { values.getString(it) } }
    private fun showDialog(value: AlertDialog, role: UiSemantics.CommandRole = UiSemantics.CommandRole.PRIMARY) {
        dialog?.dismiss(); dialog = value; thumbnails.setActive(false)
        value.setOnDismissListener {
            if (dialog === value) {
                dialog = null; editorLoad = null; editorControls = null; editorCanSave = null; selectingImage = false
                clearPreview(); controls()
            }
        }
        value.show(); SettingsLayout.dialog(value, profile, role)
    }
    private fun clearPreview() {
        previewGeneration++; previewLoading = false; (drawing as? AnimatedImageDrawable)?.stop()
        drawing = null; preview?.setImageDrawable(null); preview = null
    }
    private fun notice(resource: Int, error: Boolean = false) {
        status.visibility = VISIBLE; val value = context.getString(resource)
        UiSemantics.status(status, profile, value, if (error) UiSemantics.Tone.ERROR else UiSemantics.Tone.INFO)
        (dialog?.window?.decorView?.findViewWithTag<TextView>("stickers:dialog-status")
            ?: dialog?.findViewById<TextView>(android.R.id.message))?.apply { visibility = VISIBLE; text = value }
    }
    private fun showError(code: String, unknown: Boolean = false) {
        previewLoading = false
        notice(when {
            unknown -> R.string.ui_meme_write_unknown
            code.contains("revision_conflict") -> R.string.ui_meme_changed
            code.contains("migration_conflict") -> R.string.ui_meme_migration_conflict
            code.contains("migration_recovery_required") -> R.string.ui_meme_legacy_recovery_required
            code.contains("authorization") || code.contains("binding") || code.contains("permission") -> R.string.ui_meme_private_unavailable
            code.contains("too_large") -> R.string.ui_meme_image_too_large
            else -> R.string.ui_sticker_unavailable
        }, true)
    }
    private fun controls() {
        fun visit(view: View) {
            if (view is Button || view is ImageButton || view is EditText || view is CheckBox) {
                val mutation = view.tag?.toString()?.startsWith("stickers:delete:") == true
                view.isEnabled = scope != null && !pending && (!mutation || canWrite())
            }
            (view as? ViewGroup)?.let { for (index in 0 until it.childCount) visit(it.getChildAt(index)) }
        }
        visit(this); dialog?.window?.decorView?.let(::visit)
        add.isEnabled = canWrite(); refresh.isEnabled = scope != null && !pending
        previous.isEnabled = !pending && offset > 0; next.isEnabled = !pending && offset + PAGE_SIZE < total
        pagination.visibility = if (total > 0) VISIBLE else GONE
        previous.visibility = if (total > PAGE_SIZE) VISIBLE else GONE; next.visibility = previous.visibility
        editorControls?.invoke()
        dialog?.getButton(AlertDialog.BUTTON_POSITIVE)?.isEnabled = canWrite() && !selectingImage && (editorCanSave?.invoke() != false)
        thumbnails.setActive(foreground && !pending && dialog == null && scope != null && currentScope() == scope)
    }
    fun release() {
        generation++; pending = false; loaded = false; writable = false; refreshRequired = false; scope = null
        dialog?.dismiss(); dialog = null; editorLoad = null; editorControls = null; editorCanSave = null; selectingImage = false
        clearPreview(); thumbnails.clear()
    }
    fun checkpoint(): JSONObject? = scope?.let { JSONObject().put("scope", it).put("query", search.text.toString()).put("offset", offset) }
    private fun form() = LinearLayout(context).apply { orientation = VERTICAL; setPadding(dp(16), dp(8), dp(16), dp(12)) }
    private fun label(value: String, primary: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile, if (primary) 16 else 13); setTextColor(if (primary) Palette.ink else Palette.muted)
        setPadding(0, dp(4), 0, dp(4))
    }
    private fun command(title: Int, key: String, icon: Int? = null, action: () -> Unit) = Button(context).apply {
        tag = key; setText(title); SettingsLayout.command(this, profile, icon); setOnClickListener { if (!pending) action() }
    }
    private fun icon(image: Int, title: Int, key: String, role: UiSemantics.CommandRole = UiSemantics.CommandRole.SECONDARY,
        action: (View) -> Unit) = ImageButton(context).apply {
        tag = key; setImageResource(image); contentDescription = context.getString(title); tooltipText = contentDescription
        setBackgroundColor(android.graphics.Color.TRANSPARENT); SettingsLayout.icon(this, profile, role)
        layoutParams = LayoutParams(dp(maxOf(48, profile.touchTarget)), dp(maxOf(48, profile.touchTarget)))
        setOnClickListener { if (!pending) action(this) }
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
    companion object { private const val PAGE_SIZE = 30 }
}
