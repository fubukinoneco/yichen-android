package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.drawable.AnimatedImageDrawable
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.Drawable
import android.graphics.drawable.LayerDrawable
import android.graphics.drawable.StateListDrawable
import android.text.InputFilter
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.PopupMenu
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.Spinner
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject

/** Local library rows and one image/metadata editor. Preview is never a send command. */
internal class MemeLibraryPage(context: Context, private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val importImage: (MobileMemeLibrary.Selected, String, String?, List<String>, Long, (JSONObject?, String?) -> Unit) -> Unit,
    private val selectImage: ((MobileMemeLibrary.Selected?, String?) -> Unit) -> Unit,
    private val decodeImage: (String, String, String, (Drawable?, String?) -> Unit) -> Unit,
    private val decodeSelected: (MobileMemeLibrary.Selected, String, (Drawable?, String?) -> Unit) -> Unit,
    decodeThumbnail: (String, String, String, Int, (Bitmap?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?) : LinearLayout(context), SettingsPageHeaderProvider {
    private var scope: String? = null
    private var generation = 0L
    private var pending = false
    private var selectingImage = false
    private var selectionGeneration = 0L
    private var selectedWhileHidden: Pair<String, MobileMemeLibrary.Selected>? = null
    private var loaded = false
    private var foreground = false
    private var writable = false
    private var refreshRequired = false
    private var revision = 0L
    private var section = "library"
    private var categories = JSONArray()
    private var tags = JSONArray()
    private var commandProfile = JSONObject()
    private var offset = 0
    private var total = 0
    private var selectedCategory: String? = null
    private val selectedTags = linkedSetOf<String>()
    private var dialog: AlertDialog? = null
    private var itemDialog: AlertDialog? = null
    private var previewImage: ImageView? = null
    private var previewDrawable: Drawable? = null
    private var previewGeneration = 0L
    private var previewLoading = false
    private var previewRetryControls: (() -> Unit)? = null
    private var tagPickerControls: (() -> Unit)? = null
    private val thumbnails = LibraryThumbnailLoader(invoke, decodeThumbnail, currentScope)
    private val status = label("").apply { tag = "memes:status"; visibility = GONE }
    private val refresh = command(R.string.ui_meme_refresh, "memes:refresh") { readAll() }
    private val navigation = SettingsChoiceGroup(context, profile).apply { tag = "memes:tabs" }
    private val tabViews = linkedMapOf<String, RadioButton>()
    private val library = LinearLayout(context).apply { orientation = VERTICAL }
    private val taxonomy = LinearLayout(context).apply { orientation = VERTICAL }
    private val rows = LinearLayout(context).apply { orientation = VERTICAL; tag = "memes:items" }
    private val search = EditText(context).apply {
        tag = "memes:search"; hint = context.getString(R.string.ui_meme_search)
        SettingsLayout.input(this, profile); filters = arrayOf(InputFilter.LengthFilter(120))
        setSingleLine(true); imeOptions = EditorInfo.IME_ACTION_SEARCH
        setOnEditorActionListener { _, action, _ ->
            if (action == EditorInfo.IME_ACTION_SEARCH) { offset = 0; query(); true } else false
        }
    }
    private val categoryFilter = Spinner(context).apply { tag = "memes:category-filter"; minimumHeight = dp(profile.touchTarget) }
    private val tagFilter = command(R.string.ui_meme_tags, "memes:tag-filter") {
        chooseTags(selectedTags) { values -> selectedTags.clear(); selectedTags.addAll(values); offset = 0; updateTagFilter(); query() }
    }
    private val includeDeleted = CheckBox(context).apply {
        tag = "memes:include-deleted"; setText(R.string.ui_meme_include_deleted)
        SettingsLayout.text(this, profile, 14); minimumHeight = dp(profile.touchTarget)
        setOnCheckedChangeListener { _, _ -> if (loaded && !pending) { offset = 0; query() } }
    }
    private val importButton = command(R.string.ui_meme_import, "memes:import", R.drawable.ic_ui_plus, UiSemantics.CommandRole.PRIMARY) {
        beginImport()
    }
    private val commandsButton = command(R.string.ui_meme_commands, "memes:commands", R.drawable.ic_ui_sliders) {
        editCommands()
    }
    private val counter = label("")
    private val previous = icon(R.drawable.ic_ui_arrow_left, R.string.ui_meme_previous, "memes:previous") {
        offset = maxOf(0, offset - PAGE_SIZE); query()
    }
    private val next = icon(R.drawable.ic_ui_chevron_right, R.string.ui_meme_next, "memes:next") {
        offset += PAGE_SIZE; query()
    }

    init {
        orientation = VERTICAL; tag = "memes:page"
        for ((key, title) in listOf("library" to R.string.ui_meme_library, "categories" to R.string.ui_meme_categories, "tags" to R.string.ui_meme_tags)) {
            val tab = RadioButton(context).apply {
                id = View.generateViewId(); tag = "memes:tab:$key"; setText(title); buttonDrawable = null
                gravity = Gravity.CENTER; isSaveEnabled = false; SettingsLayout.text(this, profile, 14)
                minimumHeight = dp(profile.touchTarget); setPadding(dp(8), dp(6), dp(8), dp(6))
                setTextColor(Palette.ink)
                val selected = LayerDrawable(arrayOf(ColorDrawable(Color.TRANSPARENT), ColorDrawable(Palette.accent)))
                selected.setLayerGravity(1, Gravity.BOTTOM); selected.setLayerHeight(1, dp(2))
                background = StateListDrawable().apply {
                    addState(intArrayOf(android.R.attr.state_checked), selected); addState(intArrayOf(), ColorDrawable(Color.TRANSPARENT))
                }
                setOnClickListener { if (!pending && section != key) { section = key; showSection() } }
            }
            tabViews[key] = tab
            navigation.addView(tab, RadioGroup.LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
        }
        addView(navigation)
        addView(SettingsActionRow(context, profile).apply {
            addView(status, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)); addView(refresh)
        })
        library.addView(SettingsActionRow(context, profile).apply {
            addView(search, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            addView(icon(R.drawable.ic_ui_search, R.string.ui_meme_search, "memes:search-submit") { offset = 0; query() })
            addView(importButton)
            addView(commandsButton)
        })
        library.addView(SettingsActionRow(context, profile).apply {
            addView(categoryFilter, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)); addView(tagFilter); addView(includeDeleted)
        })
        library.addView(rows)
        library.addView(SettingsActionRow(context, profile).apply {
            addView(counter, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)); addView(previous); addView(next)
        })
        addView(library); addView(taxonomy); showSection(); updateControls()
    }

    override fun takeHeaderNavigation(): View = navigation.also { (it.parent as? ViewGroup)?.removeView(it) }
    override fun takeHeaderRefresh(): View = refresh.also { (it.parent as? ViewGroup)?.removeView(it) }

    fun project(value: String?, checkpoint: JSONObject? = null) {
        if (scope != value) {
            release(); scope = value; loaded = false; categories = JSONArray(); tags = JSONArray(); revision = 0
            commandProfile = JSONObject()
            search.text.clear(); selectedCategory = null; selectedTags.clear(); offset = 0; rows.removeAllViews()
            checkpoint?.takeIf { value != null && it.optString("scope") == value }?.let { draft ->
                search.setText(draft.optString("query")); selectedCategory = draft.optString("category_id").takeIf { it.isNotBlank() }
                draft.optJSONArray("tag_ids")?.let { values -> for (index in 0 until values.length()) selectedTags.add(values.getString(index)) }
                offset = draft.optInt("offset").coerceAtLeast(0); includeDeleted.isChecked = draft.optBoolean("include_deleted")
                section = draft.optString("section").takeIf { it in tabViews } ?: "library"; showSection()
            }
        }
        updateControls()
        if (scope != null && !loaded) { loaded = true; readAll() }
        if (scope == null) showStatus(R.string.ui_meme_identity_required, UiSemantics.Tone.ATTENTION)
    }

    fun setForeground(value: Boolean) {
        if (foreground == value) return
        foreground = value
        (previewDrawable as? AnimatedImageDrawable)?.let { if (value) it.start() else it.stop() }
        if (!value && itemDialog != null) {
            dialog?.dismiss(); itemDialog?.dismiss(); dialog = null; itemDialog = null
            previewRetryControls = null; clearPreview()
        }
        if (value) {
            val selected = selectedWhileHidden
            selectedWhileHidden = null
            if (selected != null && selected.first == scope && currentScope() == scope) editItem(null, selected.second)
        }
        updateControls()
    }

    fun handleBack(): Boolean = dialog?.takeIf { it.isShowing }?.let { it.cancel(); true } ?: false

    private fun canWrite() = scope != null && currentScope() == scope && writable && !pending && !refreshRequired

    private fun beginImport() {
        if (!canWrite() || !foreground || selectingImage) return
        if (categories.length() == 0) {
            showStatus(R.string.ui_meme_import_category_required, UiSemantics.Tone.ATTENTION)
            editTaxonomy("category", null) { beginImport() }
            return
        }
        val source = scope ?: return
        val ticket = ++selectionGeneration
        selectingImage = true; updateControls()
        selectImage { selected, error ->
            if (ticket != selectionGeneration) return@selectImage
            selectingImage = false; updateControls()
            if (source != scope || currentScope() != source) return@selectImage
            if (error != null) showError(error)
            else if (selected != null) {
                if (foreground) editItem(null, selected)
                else selectedWhileHidden = source to selected
            }
        }
    }

    private fun request(operation: String, payload: JSONObject, writing: Boolean = false, done: (JSONObject) -> Unit) {
        val source = scope ?: return
        if (pending || currentScope() != source || writing && !canWrite()) return
        pending = true; updateControls(); showStatus(R.string.ui_meme_loading, UiSemantics.Tone.INFO)
        val ticket = ++generation
        invoke(operation, payload) { value, error -> settle(ticket, source, value, error, writing, done) }
    }

    private fun settle(ticket: Long, source: String, value: JSONObject?, error: String?, writing: Boolean,
        done: (JSONObject) -> Unit) {
        if (ticket != generation || source != scope || currentScope() != source) return
        pending = false
        val hostError = value?.optJSONObject("_host_error")
        val code = error ?: hostError?.optString("code")?.takeIf { it.isNotBlank() }
        if (code != null || value == null) {
            val unknown = hostError?.optBoolean("outcome_unknown") == true || writing && (error != null || value == null)
            if (writing && (unknown || code?.contains("revision_conflict") == true || code?.contains("catalog_changed") == true)) refreshRequired = true
            showError(code ?: "mobile.memes.operation_unconfirmed", unknown)
            updateControls(); return
        }
        status.visibility = GONE
        dialog?.window?.decorView?.findViewWithTag<TextView>("memes:dialog-status")?.visibility = GONE
        try { done(value) } catch (_: Exception) {
            if (writing) refreshRequired = true
            showError("mobile.memes.invalid_response", writing)
        }
        updateControls()
    }

    private fun readAll(afterReady: (() -> Unit)? = null) {
        if (pending || scope == null) return
        refreshRequired = true
        request("status", JSONObject()) { state ->
            val storage = state.optString("state")
            writable = storage == "ready"
            val readable = storage in setOf("ready", "write_authorization_required")
            if (!readable) {
                thumbnails.clear(); showStatus(storageNotice(storage), UiSemantics.Tone.ATTENTION)
                rows.removeAllViews(); updateControls()
                return@request
            }
            request("catalog", JSONObject()) { catalog ->
                revision = catalog.getLong("revision")
                categories = catalog.getJSONArray("categories"); tags = catalog.getJSONArray("tags")
                commandProfile = JSONObject(catalog.getJSONObject("command_profile").toString())
                refreshRequired = false; selectedTags.retainAll(options(tags).map { it.first }.toSet())
                if (selectedCategory != null && options(categories).none { it.first == selectedCategory }) selectedCategory = null
                updateCategoryFilter(); updateTagFilter(); showSection(); query(afterReady)
                if (categories.length() == 0) showStatus(R.string.ui_meme_category_required, UiSemantics.Tone.ATTENTION)
                if (!writable) showStatus(R.string.ui_meme_private_unavailable, UiSemantics.Tone.ATTENTION)
                else if (state.optBoolean("migration_cleanup_pending"))
                    showStatus(R.string.ui_meme_migration_cleanup_pending, UiSemantics.Tone.ATTENTION)
            }
        }
    }

    private fun storageNotice(state: String) = when (state) {
        "migration_recovery_required" -> R.string.ui_meme_legacy_recovery_required
        "migration_conflict" -> R.string.ui_meme_migration_conflict
        else -> R.string.ui_meme_private_unavailable
    }

    private fun query(afterReady: (() -> Unit)? = null) {
        if (pending || scope == null || !loaded) return
        val payload = JSONObject().put("query", search.text.toString()).put("tag_ids", JSONArray(selectedTags.toList()))
            .put("include_deleted", includeDeleted.isChecked).put("limit", PAGE_SIZE).put("offset", offset)
        selectedCategory?.let { payload.put("category_id", it) }
        request("query", payload) { result ->
            revision = result.getLong("revision"); total = result.getInt("total")
            if (total > 0 && offset >= total) { offset = (total - 1) / PAGE_SIZE * PAGE_SIZE; query(afterReady); return@request }
            if (total == 0) offset = 0
            renderRows(result.getJSONArray("items")); updateControls()
            if (!writable) showStatus(R.string.ui_meme_private_unavailable, UiSemantics.Tone.ATTENTION)
            afterReady?.invoke()
        }
    }

    private fun options(values: JSONArray): List<Pair<String, String>> = (0 until values.length()).map {
        val value = values.getJSONObject(it); value.getString("id") to value.getString("name")
    }

    private fun updateCategoryFilter() {
        val values = listOf("" to context.getString(R.string.ui_meme_all_categories)) + options(categories)
        categoryFilter.onItemSelectedListener = null
        categoryFilter.adapter = optionAdapter(values.map { it.second })
        categoryFilter.setSelection(values.indexOfFirst { it.first == selectedCategory.orEmpty() }.coerceAtLeast(0))
        categoryFilter.onItemSelectedListener = object : android.widget.AdapterView.OnItemSelectedListener {
            override fun onNothingSelected(parent: android.widget.AdapterView<*>?) {}
            override fun onItemSelected(parent: android.widget.AdapterView<*>?, view: View?, position: Int, id: Long) {
                val next = values[position].first.takeIf { it.isNotEmpty() }
                if (selectedCategory != next) { selectedCategory = next; offset = 0; query() }
            }
        }
    }

    private fun updateTagFilter() { tagFilter.text = context.getString(R.string.ui_meme_tag_filter, selectedTags.size) }

    private fun showSection() {
        tabViews[section]?.isChecked = true
        library.visibility = if (section == "library") VISIBLE else GONE
        taxonomy.visibility = if (section == "library") GONE else VISIBLE
        if (section != "library") renderTaxonomy()
        updateControls()
    }

    private fun renderRows(items: JSONArray) {
        rows.removeAllViews()
        val targets = mutableListOf<LibraryThumbnailLoader.Target>()
        if (items.length() == 0) rows.addView(label(context.getString(R.string.ui_meme_empty)))
        for (index in 0 until items.length()) {
            val item = items.getJSONObject(index)
            val id = item.getString("id")
            val image = LibraryThumbnailLoader.image(context, item.getString("name")).apply { tag = "memes:thumbnail:$id" }
            val row = LinearLayout(context).apply {
                orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                minimumWidth = 0; setPadding(0, dp(8), 0, dp(8)); tag = "memes:item:$id"
                isClickable = true; isFocusable = true; setOnClickListener { if (!pending) editItem(item, null) }
            }
            row.addView(image)
            val details = LinearLayout(context).apply { orientation = VERTICAL; minimumWidth = 0 }
            details.addView(label(item.getString("name"), true).apply { maxLines = 2; ellipsize = TextUtils.TruncateAt.END })
            val itemTags = item.optJSONArray("tags") ?: JSONArray()
            val names = (0 until itemTags.length()).map { itemTags.optString(it) }.filter { it.isNotBlank() }
            details.addView(label(listOf(item.optString("category").takeUnless { it.isBlank() || it == "null" }
                ?: context.getString(R.string.ui_meme_uncategorized), names.joinToString(" · ")).filter { it.isNotBlank() }.joinToString(" | ")).apply {
                    maxLines = 2; ellipsize = TextUtils.TruncateAt.END
                })
            val state = when {
                item.optBoolean("deleted") -> R.string.ui_meme_trashed
                !item.optBoolean("enabled", true) -> R.string.ui_meme_disabled
                !item.optBoolean("small_ready") -> R.string.ui_meme_original_only
                else -> null
            }
            state?.let { details.addView(label(context.getString(it)).apply { setTextColor(UiSemantics.Tone.ATTENTION.ink) }) }
            row.addView(details, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            row.addView(icon(R.drawable.ic_ui_pencil, R.string.ui_meme_edit, "memes:edit:$id") { editItem(item, null) })
            val deletion = if (item.optBoolean("deleted")) "item.delete" else "item.trash"
            row.addView(icon(R.drawable.ic_ui_trash, if (item.optBoolean("deleted")) R.string.ui_meme_delete_permanently else R.string.ui_meme_trash,
                "memes:delete:$id", UiSemantics.CommandRole.DANGER) { confirmDelete(deletion, item) })
            rows.addView(row); rows.addView(View(context).apply { setBackgroundColor(Palette.divider) }, LayoutParams(LayoutParams.MATCH_PARENT, dp(1)))
            targets.add(LibraryThumbnailLoader.Target(id, JSONObject().put("meme_id", id).put("variant", "small"), image, item.optBoolean("small_ready")))
        }
        scope?.let { thumbnails.replace(it, targets) }
        counter.text = context.getString(R.string.ui_meme_count, total, if (total == 0) 0 else offset + 1, minOf(offset + PAGE_SIZE, total))
    }

    private fun manageItem(operation: String, item: JSONObject) {
        request("manage", JSONObject().put("operation", operation).put("expected_revision", revision)
            .put("id", item.getString("id")).put("confirm", true), writing = true) { readAll() }
    }

    private fun confirmDelete(operation: String, item: JSONObject) {
        val title = if (operation == "item.delete") R.string.ui_meme_delete_permanently else R.string.ui_meme_trash
        val shown = AlertDialog.Builder(context).setTitle(title).setMessage(item.getString("name"))
            .setNegativeButton(R.string.ui_cancel, null).setPositiveButton(R.string.ui_meme_confirm) { _, _ -> manageItem(operation, item) }.create()
        showDialog(shown, UiSemantics.CommandRole.DANGER)
    }

    private fun renderTaxonomy() {
        taxonomy.removeAllViews()
        val kind = if (section == "categories") "category" else "tag"
        val values = if (kind == "category") categories else tags
        taxonomy.addView(command(if (kind == "category") R.string.ui_meme_add_category else R.string.ui_meme_add_tag,
            "memes:$kind-create", R.drawable.ic_ui_plus) { editTaxonomy(kind, null) }.apply { isEnabled = canWrite() })
        if (values.length() == 0) taxonomy.addView(label(context.getString(R.string.ui_meme_taxonomy_empty)))
        for (index in 0 until values.length()) {
            val value = values.getJSONObject(index)
            taxonomy.addView(LinearLayout(context).apply {
                orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                addView(LinearLayout(context).apply {
                    orientation = VERTICAL; addView(label(value.getString("name"), true))
                    if (!value.optBoolean("enabled", true)) addView(label(context.getString(R.string.ui_meme_disabled)))
                }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
                addView(icon(R.drawable.ic_ui_pencil, R.string.ui_meme_edit, "memes:$kind-edit:${value.getString("id")}") { editTaxonomy(kind, value) }.apply { isEnabled = canWrite() })
                if (kind == "tag") addView(icon(R.drawable.ic_ui_more_vertical, R.string.ui_meme_tag_actions, "memes:tag-actions:${value.getString("id")}") { anchor ->
                    PopupMenu(context, anchor).apply {
                        menu.add(R.string.ui_meme_merge_tag).apply {
                            isEnabled = options(tags).any { it.first != value.getString("id") }
                            setOnMenuItemClickListener { mergeTag(value); true }
                        }
                        menu.add(R.string.ui_meme_delete).setOnMenuItemClickListener { deleteTaxonomy(kind, value); true }
                    }.show()
                }.apply { isEnabled = canWrite() })
                else addView(icon(R.drawable.ic_ui_trash, R.string.ui_meme_delete, "memes:$kind-delete:${value.getString("id")}") {
                    deleteTaxonomy(kind, value)
                }.apply { isEnabled = canWrite() })
            })
        }
    }

    private fun deleteTaxonomy(kind: String, item: JSONObject) {
        if (!canWrite()) return
        val shown = AlertDialog.Builder(context).setTitle(R.string.ui_meme_delete).setMessage(item.getString("name"))
            .setNegativeButton(R.string.ui_cancel, null).setPositiveButton(R.string.ui_meme_confirm) { _, _ ->
                request("manage", JSONObject().put("operation", "$kind.delete").put("expected_revision", revision)
                    .put("id", item.getString("id")).put("confirm", true), writing = true) { readAll() }
            }.create()
        showDialog(shown, UiSemantics.CommandRole.DANGER)
    }

    private fun mergeTag(source: JSONObject) {
        if (!canWrite()) return
        val targets = options(tags).filter { it.first != source.getString("id") }
        if (targets.isEmpty()) return
        val body = formBody()
        body.addView(label(source.getString("name"), true))
        body.addView(label(context.getString(R.string.ui_meme_merge_target)))
        val target = Spinner(context).apply {
            tag = "memes:merge-target"; adapter = optionAdapter(targets.map { it.second }); minimumHeight = dp(profile.touchTarget)
        }
        body.addView(target); body.addView(label("").apply { tag = "memes:dialog-status" })
        val shown = AlertDialog.Builder(context).setTitle(R.string.ui_meme_merge_tag)
            .setView(SettingsLayout.dialogContent(context, body)).setNegativeButton(R.string.ui_cancel, null)
            .setPositiveButton(R.string.ui_meme_merge, null).create()
        showDialog(shown)
        shown.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            if (!canWrite() || target.selectedItemPosition !in targets.indices) return@setOnClickListener
            request("manage", JSONObject().put("operation", "tag.merge").put("expected_revision", revision)
                .put("id", source.getString("id")).put("target_id", targets[target.selectedItemPosition].first), writing = true) {
                shown.dismiss(); readAll()
            }
        }
    }

    private fun editTaxonomy(kind: String, item: JSONObject?, afterSaved: (() -> Unit)? = null) {
        if (!canWrite()) return
        val body = formBody()
        val field = input(body, R.string.ui_meme_name, item?.getString("name").orEmpty(), 32)
        val enabled = CheckBox(context).apply {
            tag = "memes:taxonomy-enabled"; setText(R.string.ui_meme_enabled); isChecked = item?.optBoolean("enabled", true) ?: true
            SettingsLayout.text(this, profile, 14); minimumHeight = dp(profile.touchTarget)
        }
        if (item != null) body.addView(enabled)
        val localStatus = label("").apply { tag = "memes:dialog-status" }
        body.addView(localStatus)
        val shown = AlertDialog.Builder(context).setTitle(if (item == null && kind == "category") R.string.ui_meme_add_category
            else if (kind == "category") R.string.ui_meme_categories else R.string.ui_meme_tags)
            .setView(SettingsLayout.dialogContent(context, body)).setNegativeButton(R.string.ui_cancel, null)
            .setPositiveButton(R.string.ui_meme_save, null).create()
        showDialog(shown)
        shown.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            if (!canWrite()) return@setOnClickListener
            val name = field.text.toString().trim()
            if (name.isBlank()) { field.error = context.getString(R.string.ui_meme_name_required); return@setOnClickListener }
            val payload = JSONObject().put("operation", "$kind.${if (item == null) "create" else "update"}")
                .put("expected_revision", revision).put("name", name)
            item?.let { payload.put("id", it.getString("id")).put("enabled", enabled.isChecked) }
            request("manage", payload, writing = true) { shown.dismiss(); readAll(afterSaved) }
        }
    }

    private fun editItem(item: JSONObject?, selected: MobileMemeLibrary.Selected?) {
        if (pending || scope == null || currentScope() != scope || item == null && !canWrite()) return
        if (item == null && categories.length() == 0) { showStatus(R.string.ui_meme_category_required, UiSemantics.Tone.ATTENTION); return }
        val source = scope ?: return
        val body = formBody()
        val startPreview = itemPreview(body, item, selected)
        val name = input(body, R.string.ui_meme_name, item?.getString("name") ?: selected?.name.orEmpty(), 80)
        body.addView(label(context.getString(R.string.ui_meme_category)))
        val categoryValues = options(categories)
        val category = Spinner(context).apply {
            tag = "memes:edit-category"; adapter = optionAdapter(categoryValues.map { it.second }); minimumHeight = dp(profile.touchTarget)
            setSelection(categoryValues.indexOfFirst { it.first == item?.optString("category_id").orEmpty() }.coerceAtLeast(0))
        }
        body.addView(category)
        val chosenTags = linkedSetOf<String>()
        item?.optJSONArray("tag_ids")?.let { values -> for (index in 0 until values.length()) chosenTags.add(values.getString(index)) }
        val selectedTagNames = label("")
        fun refreshTags() { selectedTagNames.text = options(tags).filter { it.first in chosenTags }.joinToString(" · ") { it.second }
            .ifBlank { context.getString(R.string.ui_meme_no_tags) } }
        body.addView(command(R.string.ui_meme_tags, "memes:edit-tags") {
            chooseTags(chosenTags, parentDialog = shownDialog()) { values -> chosenTags.clear(); chosenTags.addAll(values); refreshTags() }
        })
        body.addView(selectedTagNames); refreshTags()
        val enabled = CheckBox(context).apply {
            tag = "memes:edit-enabled"; setText(R.string.ui_meme_enabled); isChecked = item?.optBoolean("enabled", true) ?: true
            SettingsLayout.text(this, profile, 14); minimumHeight = dp(profile.touchTarget)
        }
        if (item != null) body.addView(enabled)
        body.addView(label("").apply { tag = "memes:dialog-status" })
        val builder = AlertDialog.Builder(context).setTitle(if (item == null) R.string.ui_meme_import else R.string.ui_meme_edit)
            .setView(SettingsLayout.dialogContent(context, body)).setNegativeButton(R.string.ui_cancel, null)
            .setPositiveButton(R.string.ui_meme_save, null)
        if (item?.optBoolean("deleted") == true) builder.setNeutralButton(R.string.ui_meme_restore, null)
        val shown = builder.create()
        showDialog(shown)
        itemDialog = shown
        if (item?.optBoolean("deleted") == true) shown.getButton(AlertDialog.BUTTON_NEUTRAL).apply {
            tag = "memes:restore:${item.getString("id")}"
            setOnClickListener {
                request("manage", JSONObject().put("operation", "item.restore").put("expected_revision", revision)
                    .put("id", item.getString("id")).put("confirm", true), writing = true) { shown.dismiss(); readAll() }
            }
        }
        shown.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            if (!canWrite()) return@setOnClickListener
            val displayName = name.text.toString().trim()
            if (displayName.isBlank()) { name.error = context.getString(R.string.ui_meme_name_required); return@setOnClickListener }
            val categoryId = categoryValues.getOrNull(category.selectedItemPosition)?.first?.takeIf { it.isNotBlank() }
            if (item == null && selected != null) {
                pending = true; updateControls(); showStatus(R.string.ui_meme_loading, UiSemantics.Tone.INFO)
                val ticket = ++generation
                importImage(selected, displayName, categoryId, chosenTags.toList(), revision) { value, error ->
                    settle(ticket, source, value, error, true) { shown.dismiss(); readAll() }
                }
            } else if (item != null) {
                request("manage", JSONObject().put("operation", "item.update").put("expected_revision", revision)
                    .put("id", item.getString("id")).put("name", displayName).put("category_id", categoryId ?: JSONObject.NULL)
                    .put("tag_ids", JSONArray(chosenTags.toList())).put("enabled", enabled.isChecked), writing = true) { shown.dismiss(); readAll() }
            }
        }
        startPreview(shown); updateControls()
    }

    private fun editCommands() {
        if (!canWrite() || commandProfile.length() != 5) return
        val body = formBody()
        val fields = listOf("prefix" to R.string.ui_meme_command_prefix, "category" to R.string.ui_meme_command_category,
            "tags" to R.string.ui_meme_command_tags, "id" to R.string.ui_meme_command_id,
            "separator" to R.string.ui_meme_command_separator).associate { (key, title) ->
            key to input(body, title, commandProfile.getString(key), 24).apply { tag = "memes:command:$key" }
        }
        body.addView(label("").apply { tag = "memes:dialog-status" })
        val shown = AlertDialog.Builder(context).setTitle(R.string.ui_meme_commands)
            .setView(SettingsLayout.dialogContent(context, body)).setNegativeButton(R.string.ui_cancel, null)
            .setPositiveButton(R.string.ui_meme_save, null).create()
        showDialog(shown)
        shown.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            if (!canWrite()) return@setOnClickListener
            var valid = true
            val profile = JSONObject()
            for ((key, field) in fields) {
                val value = field.text.toString()
                if (value.isBlank()) { field.error = context.getString(R.string.ui_meme_field_required); valid = false }
                profile.put(key, value)
            }
            if (!valid) return@setOnClickListener
            request("manage", JSONObject().put("operation", "command.update").put("expected_revision", revision)
                .put("profile", profile), writing = true) { shown.dismiss(); readAll() }
        }
    }

    private fun shownDialog() = dialog

    private fun chooseTags(selected: Set<String>, parentDialog: AlertDialog? = null, done: (List<String>) -> Unit) {
        val values = options(tags).toMutableList()
        val chosen = selected.toMutableSet()
        val body = formBody()
        val names = object : ArrayAdapter<String>(context, android.R.layout.simple_list_item_multiple_choice,
            values.map { it.second }.toMutableList()) {
            override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
                super.getView(position, convertView, parent).also {
                    SettingsLayout.choiceItem(it as TextView, profile)
                    it.minimumHeight = dp(maxOf(48, profile.touchTarget))
                }
        }
        val list = ListView(context).apply {
            tag = "memes:tag-options"; choiceMode = ListView.CHOICE_MODE_MULTIPLE
            adapter = names; isNestedScrollingEnabled = true
            setOnItemClickListener { _, _, position, _ ->
                val id = values[position].first
                if (isItemChecked(position)) chosen.add(id) else chosen.remove(id)
            }
        }
        body.addView(list, LayoutParams(LayoutParams.MATCH_PARENT, dp(240)))
        val name = input(body, R.string.ui_meme_new_tag_name, "", 32).apply { tag = "memes:new-tag-name" }
        lateinit var shown: AlertDialog
        val create = command(R.string.ui_meme_add_tag, "memes:tag-create-inline", R.drawable.ic_ui_plus) {
            if (!canWrite()) return@command
            val value = name.text.toString().trim()
            if (value.isBlank()) { name.error = context.getString(R.string.ui_meme_name_required); return@command }
            request("manage", JSONObject().put("operation", "tag.create").put("expected_revision", revision)
                .put("name", value), writing = true) { created ->
                val id = created.getString("id")
                val acceptedRevision = created.getLong("revision")
                // The write is accepted. A failed readback must not invite a duplicate create.
                refreshRequired = true
                request("catalog", JSONObject()) { catalog ->
                    val currentTags = catalog.getJSONArray("tags")
                    val currentValues = options(currentTags)
                    require(catalog.getLong("revision") >= acceptedRevision && currentValues.any { it.first == id })
                    revision = catalog.getLong("revision"); tags = currentTags
                    refreshRequired = false
                    values.clear(); values.addAll(currentValues)
                    chosen.retainAll(values.map { it.first }.toSet()); chosen.add(id)
                    if (shown.isShowing) {
                        names.clear(); names.addAll(values.map { it.second }); names.notifyDataSetChanged()
                        list.clearChoices()
                        values.forEachIndexed { index, item -> list.setItemChecked(index, item.first in chosen) }
                        list.visibility = if (values.isEmpty()) GONE else VISIBLE
                        name.text.clear()
                    }
                    updateTagFilter()
                }
            }
        }
        body.addView(create)
        body.addView(label("").apply { tag = "memes:dialog-status"; visibility = GONE })
        shown = AlertDialog.Builder(context).setTitle(R.string.ui_meme_tags)
            .setView(SettingsLayout.dialogContent(context, body))
            .setNegativeButton(R.string.ui_cancel, null).setPositiveButton(R.string.ui_meme_confirm) { _, _ -> done(values.map { it.first }.filter { it in chosen }) }.create()
        dialog = shown
        shown.setOnDismissListener {
            if (dialog === shown) { dialog = parentDialog?.takeIf { it.isShowing }; tagPickerControls = null; updateControls() }
        }
        shown.show(); SettingsLayout.dialog(shown, profile)
        list.visibility = if (values.isEmpty()) GONE else VISIBLE
        values.forEachIndexed { index, item -> list.setItemChecked(index, item.first in chosen) }
        tagPickerControls = {
            create.isEnabled = canWrite(); name.isEnabled = canWrite()
            list.isEnabled = scope != null && currentScope() == scope && !pending && !refreshRequired
            shown.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = list.isEnabled
        }
        updateControls()
    }

    private fun itemPreview(body: LinearLayout, item: JSONObject?, selected: MobileMemeLibrary.Selected?): (AlertDialog) -> Unit {
        val source = scope
        val variants = RadioGroup(context).apply { orientation = HORIZONTAL }
        val small = RadioButton(context).apply { id = View.generateViewId(); setText(R.string.ui_meme_small) }
        val original = RadioButton(context).apply { id = View.generateViewId(); setText(R.string.ui_meme_original) }
        for (button in listOf(small, original)) { SettingsLayout.text(button, profile, 14); button.minimumHeight = dp(profile.touchTarget); variants.addView(button) }
        variants.visibility = if (item == null) GONE else VISIBLE
        body.addView(variants)
        val image = ImageView(context).apply {
            tag = "memes:preview-image"; scaleType = ImageView.ScaleType.FIT_CENTER
            contentDescription = item?.getString("name") ?: selected?.name
            setBackgroundColor(Palette.neutralSoft)
        }
        body.addView(image, LayoutParams(LayoutParams.MATCH_PARENT, dp(220)))
        val message = label("").apply { tag = "memes:preview-status" }; body.addView(message)
        return { shown ->
            previewImage = image
            previewRetryControls = {
                small.isEnabled = !pending && !previewLoading && item?.optBoolean("small_ready") == true
                original.isEnabled = !pending && !previewLoading
            }
            fun load(variant: String) {
                if (pending || previewLoading || !foreground || !shown.isShowing || source == null || source != currentScope()) return
                clearPreview(); previewImage = image; previewLoading = true
                val ticket = ++previewGeneration
                message.setText(R.string.ui_meme_loading); updateControls()
                fun pixels(drawable: Drawable?, error: String?) {
                    if (!shown.isShowing || source != scope || currentScope() != source || ticket != previewGeneration || !foreground) {
                        (drawable as? AnimatedImageDrawable)?.stop(); return
                    }
                    previewLoading = false
                    if (error != null || drawable == null) message.setText(R.string.ui_meme_preview_unavailable)
                    else { previewDrawable = drawable; image.setImageDrawable(drawable); (drawable as? AnimatedImageDrawable)?.start(); message.text = "" }
                    updateControls()
                }
                if (item != null) request("preview", JSONObject().put("meme_id", item.getString("id")).put("variant", variant)) { value ->
                    if (shown.isShowing && foreground && ticket == previewGeneration)
                        decodeImage(value.getString("content_base64"), value.getString("mime_type"), source, ::pixels)
                } else if (selected != null) decodeSelected(selected, source, ::pixels)
            }
            variants.setOnCheckedChangeListener { _, checked -> load(if (checked == small.id) "small" else "original") }
            if (item == null) load("original") else variants.check(if (item.optBoolean("small_ready")) small.id else original.id)
        }
    }

    private fun clearPreview() {
        previewGeneration++; previewLoading = false; (previewDrawable as? AnimatedImageDrawable)?.stop()
        previewImage?.setImageDrawable(null); previewImage = null; previewDrawable = null
    }

    private fun showDialog(value: AlertDialog, role: UiSemantics.CommandRole = UiSemantics.CommandRole.PRIMARY) {
        dialog?.dismiss(); itemDialog?.dismiss(); itemDialog = null
        previewRetryControls = null; clearPreview(); dialog = value
        value.setOnDismissListener {
            if (itemDialog === value) { itemDialog = null; previewRetryControls = null; clearPreview() }
            if (dialog === value) { dialog = null; updateControls() }
        }
        thumbnails.setActive(false)
        value.show(); SettingsLayout.dialog(value, profile, role)
    }

    private fun showStatus(resource: Int, tone: UiSemantics.Tone) {
        status.visibility = VISIBLE; UiSemantics.status(status, profile, context.getString(resource), tone)
        dialog?.window?.decorView?.findViewWithTag<TextView>("memes:dialog-status")?.let {
            it.visibility = VISIBLE
            UiSemantics.status(it, profile, context.getString(resource), tone)
        }
    }

    private fun showError(code: String, uncertain: Boolean = false) {
        previewLoading = false
        val resource = when {
            uncertain || code.contains("unconfirmed") || code.contains("unknown") -> R.string.ui_meme_write_unknown
            code.contains("revision_conflict") || code.contains("catalog_changed") -> R.string.ui_meme_changed
            code.contains("migration_conflict") -> R.string.ui_meme_migration_conflict
            code.contains("migration_recovery_required") -> R.string.ui_meme_legacy_recovery_required
            code.contains("authorization") || code.contains("binding_changed") || code.contains("permission") -> R.string.ui_meme_private_unavailable
            code.contains("too_large") -> R.string.ui_meme_image_too_large
            code.contains("name") && code.contains("duplicate") -> R.string.ui_meme_duplicate_name
            code.contains("category_in_use") || code.contains("tag_in_use") -> R.string.ui_meme_taxonomy_in_use
            else -> R.string.ui_meme_unavailable
        }
        showStatus(resource, if (uncertain) UiSemantics.Tone.ATTENTION else UiSemantics.Tone.ERROR)
        previewRetryControls?.invoke()
        tagPickerControls?.invoke()
    }

    private fun updateControls() {
        fun visit(view: View) {
            if (view is Button || view is ImageButton || view is EditText || view is Spinner) {
                val key = view.tag?.toString().orEmpty()
                val mutation = key == "memes:import" || key == "memes:commands" || key.startsWith("memes:category-") && key != "memes:category-filter" ||
                    key.startsWith("memes:tag-create") || key.startsWith("memes:tag-edit") || key.startsWith("memes:tag-delete") || key.startsWith("memes:tag-actions:") ||
                    key.startsWith("memes:delete:")
                view.isEnabled = scope != null && !pending && (!mutation || canWrite())
            }
            (view as? ViewGroup)?.let { for (index in 0 until it.childCount) visit(it.getChildAt(index)) }
        }
        visit(this)
        fun dialogInputs(view: View) {
            if (view is EditText || view is Spinner || view is CheckBox || view.tag == "memes:edit-tags") view.isEnabled = canWrite()
            (view as? ViewGroup)?.let { for (index in 0 until it.childCount) dialogInputs(it.getChildAt(index)) }
        }
        dialog?.window?.decorView?.let(::dialogInputs)
        tabViews.values.forEach { it.isEnabled = scope != null && !pending }
        refresh.isEnabled = scope != null && !pending
        importButton.isEnabled = canWrite() && !selectingImage
        commandsButton.isEnabled = canWrite() && commandProfile.length() == 5
        previous.isEnabled = !pending && offset > 0; next.isEnabled = !pending && offset + PAGE_SIZE < total
        dialog?.getButton(AlertDialog.BUTTON_POSITIVE)?.isEnabled = canWrite()
        dialog?.getButton(AlertDialog.BUTTON_NEUTRAL)?.isEnabled = canWrite()
        previewRetryControls?.invoke()
        tagPickerControls?.invoke()
        thumbnails.setActive(foreground && section == "library" && !pending && dialog == null && scope != null && currentScope() == scope)
    }

    private fun optionAdapter(values: List<String>) = object : ArrayAdapter<String>(context, android.R.layout.simple_spinner_item, values) {
        override fun getView(position: Int, convertView: View?, parent: ViewGroup): View = super.getView(position, convertView, parent)
            .also { (it as? TextView)?.let { text -> SettingsLayout.choiceItem(text, profile) } }
        override fun getDropDownView(position: Int, convertView: View?, parent: ViewGroup): View = super.getDropDownView(position, convertView, parent)
            .also { (it as? TextView)?.let { text -> SettingsLayout.choiceItem(text, profile) } }
    }.apply { setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item) }

    private fun formBody() = LinearLayout(context).apply { orientation = VERTICAL; setPadding(dp(16), dp(8), dp(16), dp(12)) }
    private fun input(parent: LinearLayout, title: Int, value: String, maximum: Int): EditText {
        val field = EditText(context).apply {
            id = View.generateViewId(); setText(value); SettingsLayout.input(this, profile)
            filters = arrayOf(InputFilter.LengthFilter(maximum)); setSingleLine(true)
        }
        parent.addView(label(context.getString(title)).apply { labelFor = field.id }); parent.addView(field)
        return field
    }
    private fun label(value: String, strong: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile, if (strong) 16 else 13)
        setTextColor(if (strong) Palette.ink else Palette.muted)
        if (strong) setTypeface(typeface, android.graphics.Typeface.BOLD)
        setPadding(0, dp(4), 0, dp(4))
    }
    private fun command(title: Int, key: String, image: Int? = null, role: UiSemantics.CommandRole = UiSemantics.CommandRole.SECONDARY,
        action: () -> Unit) = Button(context).apply {
        tag = key; setText(title); SettingsLayout.command(this, profile, image, role)
        setOnClickListener { if (!pending) action() }
    }
    private fun icon(image: Int, title: Int, key: String, role: UiSemantics.CommandRole = UiSemantics.CommandRole.SECONDARY,
        action: (View) -> Unit) = ImageButton(context).apply {
        tag = key; setImageResource(image); contentDescription = context.getString(title); tooltipText = contentDescription
        setBackgroundColor(Color.TRANSPARENT); SettingsLayout.icon(this, profile, role)
        setOnClickListener { if (!pending) action(this) }
        layoutParams = LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()

    fun release() {
        selectionGeneration++; selectingImage = false; selectedWhileHidden = null
        generation++; pending = false; loaded = false; writable = false; refreshRequired = false; scope = null
        dialog?.dismiss(); itemDialog?.dismiss(); dialog = null; itemDialog = null; clearPreview()
        previewRetryControls = null
        tagPickerControls = null
        thumbnails.clear()
    }

    fun checkpoint(): JSONObject? = scope?.let { source -> JSONObject().put("scope", source).put("query", search.text.toString())
        .put("category_id", selectedCategory ?: "").put("tag_ids", JSONArray(selectedTags.toList()))
        .put("include_deleted", includeDeleted.isChecked).put("offset", offset).put("section", section) }

    companion object { private const val PAGE_SIZE = 30 }
}
