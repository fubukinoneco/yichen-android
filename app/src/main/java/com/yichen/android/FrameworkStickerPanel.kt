package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.graphics.Rect
import android.graphics.drawable.AnimatedImageDrawable
import android.graphics.drawable.Drawable
import android.text.InputFilter
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.GridLayout
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import com.yichen.android.workspace.WorkspacePreparedMedia
import org.json.JSONObject

internal typealias FrameworkStickerLauncher = (() -> String?, (WorkspacePreparedMedia) -> Unit) -> Unit

/** Human-only sticker panel. A tap prepares one small image, independently of the text composer. */
internal class FrameworkStickerPanel(private val context: Context, private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val decode: (String, String, (Drawable?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?, private val send: (String, (String?) -> Unit) -> Unit) {
    private val scope = currentScope()
    private var closed = false
    private var pending = false
    private var generation = 0L
    private var offset = 0
    private var total = 0
    private var dialog: AlertDialog? = null
    private val images = mutableListOf<FrameworkStickerImageView>()
    private val body = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL; tag = "sticker-panel:page" }
    private val status = label("").apply { tag = "sticker-panel:status"; visibility = View.GONE }
    private val search = EditText(context).apply {
        tag = "sticker-panel:search"; setHint(R.string.ui_sticker_search); setSingleLine(true)
        filters = arrayOf(InputFilter.LengthFilter(120)); SettingsLayout.input(this, profile)
        imeOptions = EditorInfo.IME_ACTION_SEARCH
        setOnEditorActionListener { _, action, _ ->
            if (action == EditorInfo.IME_ACTION_SEARCH && !pending) { offset = 0; query(); true } else false
        }
    }
    private val grid = GridLayout(context).apply {
        columnCount = if (context.resources.configuration.fontScale > 1.4f || profile.touchTarget > 56) 2 else 3
        tag = "sticker-panel:items"
    }
    private val counter = label("")
    private val previous = icon(R.drawable.ic_ui_arrow_left, R.string.ui_meme_previous, "sticker-panel:previous") {
        offset = maxOf(0, offset - PAGE_SIZE); query()
    }
    private val next = icon(R.drawable.ic_ui_chevron_right, R.string.ui_meme_next, "sticker-panel:next") {
        offset += PAGE_SIZE; query()
    }

    init {
        body.setPadding(dp(12), dp(4), dp(12), dp(8))
        body.addView(SettingsActionRow(context, profile).apply {
            addView(search, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(icon(R.drawable.ic_ui_search, R.string.ui_sticker_search, "sticker-panel:search-submit") { offset = 0; query() })
        })
        body.addView(status); body.addView(grid)
        body.addView(SettingsActionRow(context, profile).apply {
            addView(counter, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)); addView(previous); addView(next)
        })
    }

    fun show(windowType: Int? = null, onDismiss: () -> Unit = {}) {
        if (!current() || dialog != null) return
        dialog = AlertDialog.Builder(context).setTitle(R.string.ui_sticker_panel)
            .setView(SettingsLayout.dialogContent(context, body)).setNegativeButton(R.string.ui_meme_close, null).create().also {
                it.setOnDismissListener { release(); onDismiss() }
                windowType?.let { type -> it.window?.setType(type) }
                it.setCanceledOnTouchOutside(true)
                it.show(); SettingsLayout.dialog(it, profile)
            }
        query()
    }

    fun refresh() { if (!current()) release() }
    fun handleBack(): Boolean = dialog?.takeIf { it.isShowing }?.let { it.cancel(); true } ?: false
    private fun current() = !closed && scope != null && currentScope() == scope

    private fun request(operation: String, arguments: JSONObject, done: (JSONObject) -> Unit) {
        if (!current() || pending) return
        pending = true; controls(); notice(R.string.ui_meme_loading)
        val ticket = ++generation
        invoke(operation, arguments) { value, error ->
            if (!current() || ticket != generation) { refresh(); return@invoke }
            pending = false
            val failure = value?.optJSONObject("_host_error")
            val code = error ?: failure?.optString("code")?.takeIf(String::isNotBlank)
            if (code != null || value == null) {
                notice(if (code.orEmpty().contains("authorization") || code.orEmpty().contains("binding"))
                    R.string.ui_workfolder_required else R.string.ui_sticker_unavailable, true)
            } else try { status.visibility = View.GONE; done(value) } catch (_: Exception) { notice(R.string.ui_sticker_unavailable, true) }
            controls()
        }
    }

    private fun query() {
        request("query", JSONObject().put("query", search.text.toString()).put("limit", PAGE_SIZE).put("offset", offset)) { result ->
            total = result.getInt("total")
            if (total > 0 && offset >= total) { offset = (total - 1) / PAGE_SIZE * PAGE_SIZE; query(); return@request }
            if (total == 0) offset = 0
            images.forEach { it.release() }; images.clear(); grid.removeAllViews()
            val items = result.getJSONArray("items")
            if (items.length() == 0) grid.addView(label(context.getString(R.string.ui_sticker_empty)))
            for (index in 0 until items.length()) {
                val item = items.getJSONObject(index)
                val id = item.getString("id")
                val tags = item.getJSONArray("tags").let { values -> (0 until values.length()).map { values.getString(it) }.joinToString(" / ") }
                val ready = item.optBoolean("small_ready")
                val tile = LinearLayout(context).apply {
                    tag = "sticker-panel:item:$id"; orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER_HORIZONTAL
                    setPadding(dp(4), dp(4), dp(4), dp(8)); minimumWidth = 0
                    isClickable = ready; isFocusable = ready; contentDescription = tags
                    addView(FrameworkStickerImageView(context, profile, id, ready, invoke, decode, ::activeScope).also(images::add),
                        LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(88)))
                    addView(label(if (ready) tags else context.getString(R.string.ui_meme_original_only)).apply {
                        maxLines = 2; ellipsize = TextUtils.TruncateAt.END; gravity = Gravity.CENTER
                        minHeight = dp(40); importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                    }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                    setOnClickListener {
                        if (!ready || pending) return@setOnClickListener
                        pending = true; controls(); notice(R.string.ui_sticker_sending)
                        val ticket = ++generation
                        send(id) { error ->
                            if (!current() || ticket != generation) { refresh(); return@send }
                            pending = false
                            if (error == null) release() else { notice(R.string.ui_sticker_unavailable, true); controls() }
                        }
                    }
                }
                grid.addView(tile, GridLayout.LayoutParams(GridLayout.spec(GridLayout.UNDEFINED), GridLayout.spec(GridLayout.UNDEFINED, 1f)).apply {
                    width = 0; height = ViewGroup.LayoutParams.WRAP_CONTENT
                })
            }
            counter.text = context.getString(R.string.ui_meme_count, total, if (total == 0) 0 else offset + 1, minOf(offset + PAGE_SIZE, total))
        }
    }

    private fun activeScope(): String? = scope?.takeIf { current() }
    private fun notice(resource: Int, error: Boolean = false) {
        status.visibility = View.VISIBLE
        UiSemantics.status(status, profile, context.getString(resource), if (error) UiSemantics.Tone.ERROR else UiSemantics.Tone.INFO)
    }
    private fun controls() {
        search.isEnabled = current() && !pending
        previous.isEnabled = current() && !pending && offset > 0
        next.isEnabled = current() && !pending && offset + PAGE_SIZE < total
    }
    fun release() {
        if (closed) return
        closed = true; generation++; images.forEach { it.release() }; images.clear(); dialog?.dismiss(); dialog = null
    }
    private fun label(value: String) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile, 13); setTextColor(Palette.muted); setPadding(0, dp(4), 0, dp(4))
    }
    private fun icon(image: Int, title: Int, key: String, action: () -> Unit) = ImageButton(context).apply {
        tag = key; setImageResource(image); contentDescription = context.getString(title); tooltipText = contentDescription
        setBackgroundColor(android.graphics.Color.TRANSPARENT); SettingsLayout.icon(this, profile, UiSemantics.CommandRole.SECONDARY)
        layoutParams = LinearLayout.LayoutParams(dp(maxOf(48, profile.touchTarget)), dp(maxOf(48, profile.touchTarget)))
        setOnClickListener { if (!pending) action() }
    }
    private fun dp(value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
    companion object { private const val PAGE_SIZE = 30 }
}

/** Only visible library tiles hold pixels. History images use the separate message-owned loader. */
private class FrameworkStickerImageView(context: Context, private val profile: UiDisplayProfile, private val stickerId: String,
    private val ready: Boolean, private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val decode: (String, String, (Drawable?, String?) -> Unit) -> Unit, private val currentScope: () -> String?) : FrameLayout(context) {
    private val image = ImageView(context).apply { scaleType = ImageView.ScaleType.FIT_CENTER; importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO }
    private val state = TextView(context).apply {
        gravity = Gravity.CENTER; SettingsLayout.text(this, profile, 12); setTextColor(Palette.muted); setText(R.string.ui_meme_loading)
    }
    private var drawing: Drawable? = null
    private var pending = false
    private var failed = false
    private var closed = false
    private var generation = 0L
    private var observer: ViewTreeObserver? = null
    private val scrollListener = ViewTreeObserver.OnScrollChangedListener { sync() }
    private val layoutListener = ViewTreeObserver.OnGlobalLayoutListener { sync() }

    init {
        addView(image, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        addView(state, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        isClickable = false; isFocusable = false
        if (!ready) state.setText(R.string.ui_meme_original_only)
    }
    override fun onAttachedToWindow() {
        super.onAttachedToWindow(); observer = viewTreeObserver.also {
            it.addOnScrollChangedListener(scrollListener); it.addOnGlobalLayoutListener(layoutListener)
        }; post { sync() }
    }
    override fun onDetachedFromWindow() {
        observer?.takeIf { it.isAlive }?.let { it.removeOnScrollChangedListener(scrollListener); it.removeOnGlobalLayoutListener(layoutListener) }
        observer = null; clear(); super.onDetachedFromWindow()
    }
    override fun onWindowVisibilityChanged(visibility: Int) { super.onWindowVisibilityChanged(visibility); post { sync() } }
    private fun visible() = !closed && ready && isAttachedToWindow && isShown && windowVisibility == VISIBLE && currentScope() != null &&
        getGlobalVisibleRect(Rect())
    private fun sync() {
        if (!visible()) { clear(); return }
        if (drawing != null || pending || failed) return
        val scope = currentScope() ?: return
        val ticket = ++generation; pending = true; state.visibility = VISIBLE; state.setText(R.string.ui_meme_loading)
        invoke("preview", JSONObject().put("sticker_id", stickerId).put("original", false)) { value, error ->
            if (ticket != generation || currentScope() != scope || !visible()) return@invoke
            if (error != null || value == null || value.optJSONObject("_host_error") != null) { unavailable(); return@invoke }
            try {
                decode(value.getString("content_base64"), value.getString("mime_type")) { result, problem ->
                    if (ticket != generation || currentScope() != scope || !visible()) {
                        (result as? AnimatedImageDrawable)?.stop(); return@decode
                    }
                    pending = false
                    if (result == null || problem != null) unavailable()
                    else { drawing = result; image.setImageDrawable(result); state.visibility = GONE; (result as? AnimatedImageDrawable)?.start() }
                }
            } catch (_: Exception) { unavailable() }
        }
    }
    private fun unavailable() { pending = false; failed = true; state.setText(R.string.ui_meme_preview_unavailable) }
    private fun clear() {
        generation++; pending = false; failed = false; (drawing as? AnimatedImageDrawable)?.stop(); drawing = null
        image.setImageDrawable(null)
    }
    fun release() { closed = true; clear() }
}
