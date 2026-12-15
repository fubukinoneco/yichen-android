package com.yichen.android

import android.content.ClipboardManager
import android.content.Context
import android.graphics.Rect
import android.graphics.drawable.GradientDrawable
import android.text.Editable
import android.text.Spanned
import android.text.TextWatcher
import android.view.ActionMode
import android.view.Gravity
import android.view.KeyEvent
import android.view.Menu
import android.view.MenuItem
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.BaseInputConnection
import android.widget.EditText
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.PopupWindow
import android.widget.Toast

/** A draft-only formatter. The host owns raw text, sending, attachments and authorization. */
internal class ReplyComposer(
    private val editor: EditText,
    private val profile: UiDisplayProfile,
    private val maxChars: Int,
    private val countCodePoints: Boolean = false,
    private val canEdit: () -> Boolean = { editor.isEnabled },
) {
    private val context = editor.context
    private var scope: String? = null
    private var generation = 0L
    private var revision = 0L
    private var closed = false
    private var editing = false
    private var strip: PopupWindow? = null
    private var commands: PopupMenu? = null
    private val undo = ArrayDeque<Change>()
    private val redo = ArrayDeque<Change>()
    private val labels = ReplyComposerMarkdown.TableLabels(
        context.getString(R.string.reply_composer_table_first),
        context.getString(R.string.reply_composer_table_second),
        context.getString(R.string.reply_composer_table_cell),
    )
    private data class Lease(val buffer: Editable, val generation: Long, val revision: Long,
        val selection: ReplyComposerMarkdown.Selection)
    private data class Change(val forward: ReplyComposerMarkdown.Plan, val reverse: ReplyComposerMarkdown.Plan)

    val formatButton: ImageButton = icon(R.drawable.ic_reply_composer_format, R.string.reply_composer_format).apply {
        tag = "reply-composer-format"
        setOnClickListener { capture()?.let(::showStrip) }
        setOnLongClickListener {
            capture()?.let(::showCommands)
            true
        }
    }

    private val textWatcher = object : TextWatcher {
        override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
        override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
            revision++
            if (!editing) forgetTransient()
        }
        override fun afterTextChanged(s: Editable?) = Unit
    }
    private val attachListener = object : View.OnAttachStateChangeListener {
        override fun onViewAttachedToWindow(view: View) = syncAvailability()
        override fun onViewDetachedFromWindow(view: View) {
            generation++
            forgetTransient()
        }
    }
    private val priorSelectionMode = editor.customSelectionActionModeCallback
    private val priorInsertionMode = editor.customInsertionActionModeCallback
    private val selectionMode = TextMode(priorSelectionMode, true)
    private val insertionMode = TextMode(priorInsertionMode, false)

    init {
        require(maxChars > 0)
        editor.addTextChangedListener(textWatcher)
        editor.addOnAttachStateChangeListener(attachListener)
        editor.customSelectionActionModeCallback = selectionMode
        editor.customInsertionActionModeCallback = insertionMode
        (editor as? ReplyComposerEditText)?.installFormatter(this)
        syncAvailability()
    }

    /** Bind before the host replaces draft text. A null scope owns no editing actions. */
    fun bindScope(scope: String?) {
        if (closed) return
        if (this.scope != scope) {
            this.scope = scope
            generation++
            forgetTransient()
        }
        syncAvailability()
    }

    fun syncAvailability() {
        val enabled = available()
        formatButton.isEnabled = enabled
        formatButton.alpha = if (enabled) 1f else .45f
        if (!enabled) dismissMenus()
    }

    fun dismissTransientUi() = dismissMenus()

    fun close() {
        if (closed) return
        bindScope(null)
        closed = true
        editor.removeTextChangedListener(textWatcher)
        editor.removeOnAttachStateChangeListener(attachListener)
        if (editor.customSelectionActionModeCallback === selectionMode)
            editor.customSelectionActionModeCallback = priorSelectionMode
        if (editor.customInsertionActionModeCallback === insertionMode)
            editor.customInsertionActionModeCallback = priorInsertionMode
        (editor as? ReplyComposerEditText)?.removeFormatter(this)
        formatButton.setOnClickListener(null)
        formatButton.setOnLongClickListener(null)
    }

    internal fun handleShortcut(keyCode: Int, event: KeyEvent): Boolean {
        if (keyCode == KeyEvent.KEYCODE_V && (event.hasModifiers(KeyEvent.META_CTRL_ON) ||
                event.hasModifiers(KeyEvent.META_CTRL_ON or KeyEvent.META_SHIFT_ON))) {
            if (event.repeatCount == 0) pasteFromClipboard()
            return true
        }
        if (!event.hasModifiers(KeyEvent.META_CTRL_ON) || event.repeatCount != 0) return false
        val action = when (keyCode) {
            KeyEvent.KEYCODE_B -> ReplyComposerAction.BOLD
            KeyEvent.KEYCODE_I -> ReplyComposerAction.ITALIC
            else -> return false
        }
        capture()?.let { perform(action, it) }
        return true
    }

    /** Only text supplied in the clipboard item is inserted. Never resolve a clip URI or intent. */
    internal fun pasteFromClipboard(): Boolean {
        val lease = capture() ?: return true
        val source = lease.buffer.toString()
        val capacity = ReplyComposerMarkdown.remaining(source, lease.selection, maxChars, countCodePoints)
        if (capacity <= 0) return true
        val clipboardLimit = capacity.toLong() * (if (countCodePoints) 2 else 1)
        val plain = try {
            val clip = context.getSystemService(ClipboardManager::class.java)?.primaryClip ?: return true
            buildString {
                for (index in 0 until clip.itemCount) {
                    val item = clip.getItemAt(index).text ?: continue
                    if (item.isEmpty()) continue
                    if (isNotEmpty()) append('\n')
                    // Including one extra UTF-16 unit lets the planner avoid cutting a surrogate pair.
                    val room = clipboardLimit + 1 - length
                    if (room <= 0) break
                    append(item, 0, minOf(item.length.toLong(), room).toInt())
                    if (length > clipboardLimit) break
                }
            }
        } catch (_: RuntimeException) {
            return true
        }
        val plan = ReplyComposerMarkdown.paste(source, lease.selection, plain, maxChars, countCodePoints) ?: return true
        forgetTransient()
        apply(plan, lease, source)
        return true
    }

    private fun perform(action: ReplyComposerAction, lease: Lease) {
        if (!current(lease)) return
        val source = lease.buffer.toString()
        if (action == ReplyComposerAction.UNDO || action == ReplyComposerAction.REDO) {
            val from = if (action == ReplyComposerAction.UNDO) undo else redo
            val to = if (action == ReplyComposerAction.UNDO) redo else undo
            val change = from.lastOrNull() ?: return
            val plan = if (action == ReplyComposerAction.UNDO) change.reverse else change.forward
            if (apply(plan, lease, source)) {
                from.removeLastOrNull()
                to.addLast(change)
            } else forgetTransient()
            return
        }
        val plan = ReplyComposerMarkdown.format(source, lease.selection, action, maxChars, labels, countCodePoints)
        if (plan == null) {
            if (action != ReplyComposerAction.CLEAR)
                Toast.makeText(context, R.string.reply_composer_not_applied, Toast.LENGTH_SHORT).show()
            return
        }
        val reversed = plan.inverse(source, lease.selection)
        if (apply(plan, lease, source)) {
            redo.clear()
            undo.addLast(Change(plan, reversed))
            if (undo.size > MAX_HISTORY) undo.removeFirst()
        } else forgetTransient()
    }

    private fun apply(plan: ReplyComposerMarkdown.Plan, lease: Lease, source: String): Boolean {
        if (!current(lease)) return false
        val expected = plan.applyTo(source)
        if (ReplyComposerMarkdown.units(expected, countCodePoints) > maxChars) return false
        val buffer = lease.buffer
        editing = true
        editor.beginBatchEdit()
        try {
            // Preserve localized TextWatcher offsets for hosts with positioned media.
            for (edit in plan.localReplacements()) {
                if (!available() || lease.generation != generation || editor.text !== buffer || composing(buffer)) return false
                val before = buffer.length
                if (edit.start < 0 || edit.end > before) return false
                buffer.replace(edit.start, edit.end, edit.insert)
                if (buffer.length != before + edit.delta) return false
            }
            if (!available() || lease.generation != generation || editor.text !== buffer || composing(buffer) ||
                buffer.toString() != expected) return false
            editor.setSelection(plan.selection.anchor, plan.selection.focus)
            return true
        } finally {
            editor.endBatchEdit()
            editing = false
        }
    }

    private fun capture(): Lease? {
        if (!available()) return null
        val buffer = editor.text ?: return null
        if (composing(buffer)) return null
        val selected = ReplyComposerMarkdown.selection(buffer, editor.selectionStart, editor.selectionEnd)
        return Lease(buffer, generation, revision, selected)
    }

    private fun current(lease: Lease): Boolean = available() && lease.generation == generation &&
        lease.revision == revision && editor.text === lease.buffer && !composing(lease.buffer)

    private fun composing(buffer: Editable): Boolean =
        BaseInputConnection.getComposingSpanStart(buffer) >= 0 ||
            BaseInputConnection.getComposingSpanEnd(buffer) >= 0 ||
            buffer.getSpans(0, buffer.length, Any::class.java).any {
                buffer.getSpanFlags(it) and Spanned.SPAN_COMPOSING != 0
            }

    private fun available(): Boolean = !closed && scope != null && editor.isEnabled && canEdit()

    private fun dismissMenus() {
        strip?.dismiss()
        strip = null
        commands?.dismiss()
        commands = null
    }

    private fun forgetTransient() {
        dismissMenus()
        undo.clear()
        redo.clear()
    }

    private fun showStrip(lease: Lease) {
        if (!current(lease) || !formatButton.isAttachedToWindow) return
        dismissMenus()
        val touch = dp(profile.touchTarget)
        val content = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(4), dp(4), dp(4), dp(4))
        }
        val popup = PopupWindow(content, ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, true).apply {
            isOutsideTouchable = true
            elevation = dp(5).toFloat()
            inputMethodMode = PopupWindow.INPUT_METHOD_NEEDED
            setBackgroundDrawable(GradientDrawable().apply {
                setColor(Palette.surface)
                setStroke(dp(1), Palette.divider)
                cornerRadius = dp(profile.corner).toFloat()
            })
        }
        val quick = listOf(
            ReplyComposerAction.BOLD to R.drawable.ic_reply_composer_bold,
            ReplyComposerAction.ITALIC to R.drawable.ic_reply_composer_italic,
            ReplyComposerAction.INLINE_CODE to R.drawable.ic_reply_composer_code,
            ReplyComposerAction.INLINE_MATH to R.drawable.ic_reply_composer_math,
        )
        val buttons = quick.map { (action, resource) ->
            icon(resource, label(action)).apply {
                setOnClickListener {
                    popup.dismiss()
                    perform(action, lease)
                }
            }
        }
        val more = icon(R.drawable.ic_ui_more_vertical, R.string.reply_composer_more).apply {
            setOnClickListener {
                popup.dismiss()
                showCommands(lease)
            }
        }
        val windowWidth = formatButton.rootView.width / context.resources.displayMetrics.density
        val width = minOf(context.resources.configuration.screenWidthDp, windowWidth.toInt().takeIf { it > 0 }
            ?: context.resources.configuration.screenWidthDp)
        val columns = ((width - 16) / profile.touchTarget).coerceIn(1, 5)
        for (group in (buttons + more).chunked(columns)) {
            content.addView(LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                group.forEach { addView(it, LinearLayout.LayoutParams(touch, touch)) }
            })
        }
        popup.setOnDismissListener { if (strip === popup) strip = null }
        strip = popup
        popup.showAsDropDown(formatButton, 0, 0, Gravity.END)
    }

    private fun showCommands(lease: Lease) {
        if (!current(lease) || !formatButton.isAttachedToWindow) return
        dismissMenus()
        val menu = PopupMenu(context, formatButton, Gravity.END)
        for (action in topActions) {
            val item = menu.menu.add(0, action.ordinal + 1, 0, label(action))
            if (action == ReplyComposerAction.UNDO) item.isEnabled = undo.isNotEmpty()
            if (action == ReplyComposerAction.REDO) item.isEnabled = redo.isNotEmpty()
        }
        val blocks = menu.menu.addSubMenu(0, 0, 4, R.string.reply_composer_blocks)
        for (action in blockActions) blocks.add(0, action.ordinal + 1, 0, label(action))
        menu.setOnMenuItemClickListener { item ->
            val action = ReplyComposerAction.entries.getOrNull(item.itemId - 1) ?: return@setOnMenuItemClickListener false
            perform(action, lease)
            true
        }
        menu.setOnDismissListener { if (commands === menu) commands = null }
        commands = menu
        menu.show()
    }

    private inner class TextMode(private val previous: ActionMode.Callback?, private val withFormat: Boolean) :
        ActionMode.Callback2() {
        override fun onCreateActionMode(mode: ActionMode, menu: Menu): Boolean {
            if (previous?.onCreateActionMode(mode, menu) == false) return false
            if (withFormat && available()) {
                menu.add(0, R.id.reply_composer_selection_bold, 20, label(ReplyComposerAction.BOLD))
                menu.add(0, R.id.reply_composer_selection_italic, 21, label(ReplyComposerAction.ITALIC))
                menu.add(0, R.id.reply_composer_selection_code, 22, label(ReplyComposerAction.INLINE_CODE))
                menu.add(0, R.id.reply_composer_selection_more, 23, R.string.reply_composer_more)
            }
            return true
        }
        override fun onPrepareActionMode(mode: ActionMode, menu: Menu) =
            previous?.onPrepareActionMode(mode, menu) ?: false
        override fun onActionItemClicked(mode: ActionMode, item: MenuItem): Boolean {
            if (isReplyPaste(item.itemId)) return pasteFromClipboard()
            val action = when (item.itemId) {
                R.id.reply_composer_selection_bold -> ReplyComposerAction.BOLD
                R.id.reply_composer_selection_italic -> ReplyComposerAction.ITALIC
                R.id.reply_composer_selection_code -> ReplyComposerAction.INLINE_CODE
                else -> null
            }
            if (action != null) {
                capture()?.let { perform(action, it) }
                return true
            }
            if (item.itemId == R.id.reply_composer_selection_more) {
                capture()?.let(::showCommands)
                return true
            }
            return previous?.onActionItemClicked(mode, item) ?: false
        }
        override fun onDestroyActionMode(mode: ActionMode) {
            previous?.onDestroyActionMode(mode)
        }
        override fun onGetContentRect(mode: ActionMode, view: View, outRect: Rect) {
            val rectProvider = previous as? ActionMode.Callback2
            if (rectProvider != null) rectProvider.onGetContentRect(mode, view, outRect)
            else super.onGetContentRect(mode, view, outRect)
        }
    }

    private fun icon(resource: Int, label: Int) = ChatChrome.icon(context, profile, resource, context.getString(label))
    private fun dp(size: Int) = (size * context.resources.displayMetrics.density + .5f).toInt()
    private fun label(action: ReplyComposerAction) = when (action) {
        ReplyComposerAction.BOLD -> R.string.reply_composer_bold
        ReplyComposerAction.ITALIC -> R.string.reply_composer_italic
        ReplyComposerAction.STRIKE -> R.string.reply_composer_strike
        ReplyComposerAction.INLINE_CODE -> R.string.reply_composer_inline_code
        ReplyComposerAction.INLINE_MATH -> R.string.reply_composer_inline_math
        ReplyComposerAction.DISPLAY_MATH -> R.string.reply_composer_display_math
        ReplyComposerAction.HEADING -> R.string.reply_composer_heading
        ReplyComposerAction.QUOTE -> R.string.reply_composer_quote
        ReplyComposerAction.BULLET -> R.string.reply_composer_bullet
        ReplyComposerAction.NUMBERED -> R.string.reply_composer_numbered
        ReplyComposerAction.CODE_BLOCK -> R.string.reply_composer_code_block
        ReplyComposerAction.TABLE -> R.string.reply_composer_table
        ReplyComposerAction.CLEAR -> R.string.reply_composer_clear
        ReplyComposerAction.UNDO -> R.string.reply_composer_undo
        ReplyComposerAction.REDO -> R.string.reply_composer_redo
    }

    companion object {
        private const val MAX_HISTORY = 8
        private val topActions = listOf(ReplyComposerAction.BOLD, ReplyComposerAction.ITALIC,
            ReplyComposerAction.INLINE_CODE, ReplyComposerAction.INLINE_MATH, ReplyComposerAction.STRIKE,
            ReplyComposerAction.CLEAR, ReplyComposerAction.UNDO, ReplyComposerAction.REDO)
        private val blockActions = listOf(ReplyComposerAction.HEADING, ReplyComposerAction.QUOTE,
            ReplyComposerAction.BULLET, ReplyComposerAction.NUMBERED, ReplyComposerAction.DISPLAY_MATH,
            ReplyComposerAction.CODE_BLOCK, ReplyComposerAction.TABLE)
    }
}

/** Routes framework paste and native formatting shortcuts through the same draft-only formatter. */
internal class ReplyComposerEditText(context: Context) : EditText(context) {
    private var formatter: ReplyComposer? = null

    fun installFormatter(value: ReplyComposer) {
        check(formatter == null)
        formatter = value
    }

    fun removeFormatter(value: ReplyComposer) {
        if (formatter === value) formatter = null
    }

    override fun onTextContextMenuItem(id: Int): Boolean =
        if (isReplyPaste(id)) formatter?.pasteFromClipboard() ?: true else super.onTextContextMenuItem(id)

    override fun onKeyShortcut(keyCode: Int, event: KeyEvent): Boolean =
        formatter?.handleShortcut(keyCode, event) == true || super.onKeyShortcut(keyCode, event)

    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        formatter?.syncAvailability()
    }

    override fun onWindowVisibilityChanged(visibility: Int) {
        super.onWindowVisibilityChanged(visibility)
        formatter?.syncAvailability()
    }
}

private fun isReplyPaste(id: Int) = id == android.R.id.paste || id == android.R.id.pasteAsPlainText
