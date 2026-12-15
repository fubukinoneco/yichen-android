package com.yichen.android

import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Typeface
import android.text.Editable
import android.text.Layout
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.TextWatcher
import android.text.method.LinkMovementMethod
import android.text.style.BackgroundColorSpan
import android.text.style.ClickableSpan
import android.text.style.ForegroundColorSpan
import android.text.style.QuoteSpan
import android.text.style.RelativeSizeSpan
import android.text.style.StrikethroughSpan
import android.text.style.StyleSpan
import android.text.style.SubscriptSpan
import android.text.style.SuperscriptSpan
import android.text.style.TypefaceSpan
import android.util.TypedValue
import android.view.ActionMode
import android.view.Gravity
import android.view.KeyEvent
import android.view.Menu
import android.view.MenuItem
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.HorizontalScrollView
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.net.URI
import kotlin.math.roundToInt

internal class LocalReplyBody(context: Context, private val attachDetailWindow: Boolean = false) : LinearLayout(context) {
    private enum class Mode { PREVIEW, LOCAL_FINAL, SHARED }
    private data class Key(val block: LocalReplyDocument.Block, val index: Int, val style: LocalReplyUi,
        val numbers: Map<String, Int>, val redacted: Boolean, val projectionGeneration: Int?, val shared: Boolean)
    private data class Entry(val key: Key, val view: View)

    private var source = ""
    private var mode = Mode.PREVIEW
    private var style = LocalReplyUi(context, Color.BLACK, 16f, 400)
    private var snapshot: LocalReplyDocument.Snapshot? = null
    private var entries = emptyList<Entry>()
    private var mediaGeneration = 0
    private var programGeneration = 0
    private val dialogs = mutableSetOf<AlertDialog>()
    private var popup: PopupMenu? = null
    private var selection: ActionMode? = null

    var onFollowUp: ((String) -> Unit)? = null
    var onSaveChart: ((Bitmap) -> Unit)? = null
    var onOpenApp: ((String) -> Unit)? = null
        set(value) {
            if ((field == null) != (value == null)) programGeneration++
            field = value
            if (mode == Mode.LOCAL_FINAL) update()
        }
    var inlineMedia: ((String) -> View?)? = null
        set(value) {
            if (field === value) return
            field = value
            mediaGeneration++
        }
    var citations: Map<String, String> = emptyMap()
        set(value) {
            if (field == value) return
            field = value.toMap()
            if (mode == Mode.LOCAL_FINAL) update()
        }
    var onCitation: ((String) -> Unit)? = null
        set(value) {
            val changed = (field == null) != (value == null)
            field = value
            if (changed && mode == Mode.LOCAL_FINAL) update()
        }

    init { orientation = VERTICAL }

    fun render(source: String, committed: Boolean, ink: Int, sizeSp: Float, weight: Int) =
        bind(source, if (committed) Mode.LOCAL_FINAL else Mode.PREVIEW, ink, sizeSp, weight)

    fun renderShared(source: String, ink: Int, sizeSp: Float, weight: Int) =
        bind(source, Mode.SHARED, ink, sizeSp, weight)

    fun restyle(ink: Int, sizeSp: Float, weight: Int) = bind(source, mode, ink, sizeSp, weight)

    fun dismissTransientUi() = closeOverlays()

    val needsProjection: Boolean
        get() = mode == Mode.LOCAL_FINAL && (source.contains("[[cite:") ||
            snapshot?.blocks?.any {
                val widget = (it.body as? LocalReplyDocument.Body.Widget)?.model
                widget is LocalReplyExpression.Media || widget is LocalReplyExpression.Program
            } == true)

    fun mediaIds(): List<String> = snapshot?.blocks.orEmpty().mapNotNull {
        ((it.body as? LocalReplyDocument.Body.Widget)?.model as? LocalReplyExpression.Media)?.ref
    }.distinct()

    fun refreshMedia() = update()

    private fun bind(text: String, requestedMode: Mode, ink: Int, sizeSp: Float, weight: Int) {
        val nextStyle = LocalReplyUi(context, ink, sizeSp, weight)
        if (style != nextStyle || (mode == Mode.SHARED) != (requestedMode == Mode.SHARED) ||
            source != text && (mode != Mode.PREVIEW || !text.startsWith(source))) closeOverlays()
        if (text != source || requestedMode != mode || snapshot == null) {
            snapshot = LocalReplyDocument.parse(text, requestedMode != Mode.PREVIEW,
                previous = snapshot.takeIf { requestedMode == Mode.PREVIEW && mode == Mode.PREVIEW })
        }
        source = text
        mode = requestedMode
        style = nextStyle
        update()
    }

    private fun update() {
        val blocks = snapshot?.blocks ?: return
        val old = entries.associateBy(Entry::key)
        val shownMedia = mutableSetOf<String>()
        val numbers = linkedMapOf<String, Int>()
        var widgetIndex = 0
        val updated = blocks.mapNotNull { block ->
            val widget = (block.body as? LocalReplyDocument.Body.Widget)?.model
            val media = widget as? LocalReplyExpression.Media
            if (media != null && !shownMedia.add(media.ref)) return@mapNotNull null
            val accepted = if (mode == Mode.LOCAL_FINAL && citations.isNotEmpty() && onCitation != null)
                LocalReplyDocument.citationRefs(block.body).filter(::verified).associateWith {
                    numbers.getOrPut(it) { numbers.size + 1 }
                } else emptyMap()
            val redacted = mode == Mode.PREVIEW && LocalReplyDocument.citationRefs(block.body).isNotEmpty()
            val key = Key(block, if (widget != null) ++widgetIndex else 0, style, accepted, redacted,
                when {
                    media != null -> if (mode == Mode.LOCAL_FINAL) mediaGeneration else -1
                    widget is LocalReplyExpression.Program -> if (mode == Mode.LOCAL_FINAL) programGeneration else -1
                    else -> null
                },
                mode == Mode.SHARED)
            (old[key] ?: Entry(key, build(key))).also { entry ->
                (entry.view as? LocalReplyWidget)?.setCommitted(mode == Mode.LOCAL_FINAL)
            }
        }
        val kept = updated.mapTo(mutableSetOf()) { it.view }
        for (index in childCount - 1 downTo 0) if (getChildAt(index) !in kept) removeViewAt(index)
        for ((index, entry) in updated.withIndex()) if (entry.view.parent == null) {
            addView(entry.view, index, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply {
                topMargin = style.dp(if (index == 0) 4 else 8)
            })
        }
        entries = updated
    }

    private fun build(key: Key): View {
        val ui = key.style
        return when (val body = key.block.body) {
            is LocalReplyDocument.Body.Widget -> if (key.shared &&
                (body.model is LocalReplyExpression.Media || body.model is LocalReplyExpression.Program)) {
                code(ui, body.source.trimEnd('\n'))
            } else if (body.model is LocalReplyExpression.Media) {
                val view = if (mode == Mode.LOCAL_FINAL) inlineMedia?.let { place ->
                    runCatching { place(body.model.ref) }.getOrNull()?.takeIf { it.parent == null }
                } else null
                view ?: ui.text(context.getString(
                    if (mode == Mode.PREVIEW) R.string.local_reply_waiting_media
                    else R.string.local_reply_unconfirmed_media), scale = 0.9f)
            } else LocalReplyWidget(ui, this, body.model, body.source, key.index, mode == Mode.LOCAL_FINAL)
            is LocalReplyDocument.Body.Code -> {
                val (text, language) = body.forDisplay(key.shared)
                code(ui, text, language)
            }
            is LocalReplyDocument.Body.Text -> prose(ui, body, key)
            is LocalReplyDocument.Body.Table -> LocalReplyTable(ui, this, body.headers, body.rows.map { row ->
                row.map { richText(it, key) }
            }, align = body.align)
            LocalReplyDocument.Body.Rule -> View(context).apply {
                minimumHeight = ui.dp(1)
                setBackgroundColor(ui.tint(0x26))
                importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
            }
            LocalReplyDocument.Body.Pending -> ui.text(context.getString(R.string.local_reply_waiting), scale = 0.9f)
        }
    }

    private fun prose(ui: LocalReplyUi, body: LocalReplyDocument.Body.Text, key: Key): TextView {
        val text = when (body.format) {
            LocalReplyDocument.Format.LITERAL, LocalReplyDocument.Format.QUOTE -> body.text
            LocalReplyDocument.Format.DISPLAY_MATH -> {
                val formula = LocalReplyInline.formula(body.text.removePrefix("\\[").removeSuffix("\\]"))
                if (formula == null) body.text else SpannableStringBuilder().apply { appendMath(this, formula) }
            }
            else -> richText(body.text, key)
        }
        val heading = body.format == LocalReplyDocument.Format.HEADING
        val hasLink = (text as? Spanned)?.getSpans(0, text.length, ClickableSpan::class.java)?.isNotEmpty() == true
        val content = if (body.format == LocalReplyDocument.Format.QUOTE && text.isNotEmpty()) {
            SpannableStringBuilder(text).apply {
                setSpan(QuoteSpan(ui.tint(0x65), ui.dp(2), ui.dp(8)), 0, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
        } else text
        return ui.text(content, scale = if (heading && body.level <= 2) 1.16f else 1f,
            strong = heading, selectable = true).apply {
            isAccessibilityHeading = heading
            if (body.format == LocalReplyDocument.Format.DISPLAY_MATH) gravity = Gravity.CENTER_HORIZONTAL
            if (hasLink) movementMethod = LinkMovementMethod.getInstance()
            ownSelection(this)
        }
    }

    private fun richText(source: String, key: Key): SpannableStringBuilder {
        val ui = key.style
        val text = SpannableStringBuilder()
        fun style(span: Any, start: Int) {
            if (start < text.length) text.setSpan(span, start, text.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        fun append(part: LocalReplyInline.Part) {
            val start = text.length
            when (part) {
                is LocalReplyInline.Part.Text -> text.append(part.value)
                is LocalReplyInline.Part.Styled -> {
                    part.content.forEach(::append)
                    style(when (part.style) {
                        LocalReplyInline.Style.STRONG -> StyleSpan(Typeface.BOLD)
                        LocalReplyInline.Style.EMPHASIS -> StyleSpan(Typeface.ITALIC)
                        LocalReplyInline.Style.STRIKE -> StrikethroughSpan()
                    }, start)
                }
                is LocalReplyInline.Part.Code -> {
                    text.append(part.value)
                    style(TypefaceSpan("monospace"), start)
                    style(BackgroundColorSpan(ui.tint(0x10)), start)
                }
                is LocalReplyInline.Part.Math -> appendMath(text, part.symbols)
                is LocalReplyInline.Part.Citation -> {
                    val ordinal = key.numbers[part.digest]
                    if (ordinal == null) text.append(if (key.redacted) "\u2026" else part.raw)
                    else {
                        text.append("[$ordinal]")
                        style(object : ClickableSpan() {
                            override fun onClick(widget: View) {
                                if (localActionsAvailable && widget.isAttachedToWindow && verified(part.digest))
                                    onCitation?.invoke(part.digest)
                            }
                        }, start)
                        style(ForegroundColorSpan(ui.action), start)
                    }
                }
            }
        }
        LocalReplyInline.scan(source).forEach(::append)
        return text
    }

    private fun appendMath(text: SpannableStringBuilder, symbols: List<LocalReplyInline.Symbol>) {
        for (symbol in symbols) {
            if (symbol.text.isEmpty()) continue
            val start = text.length
            text.append(symbol.text)
            if (symbol.script != LocalReplyInline.Script.BASE) {
                text.setSpan(if (symbol.script == LocalReplyInline.Script.SUPER) SuperscriptSpan() else SubscriptSpan(),
                    start, text.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                text.setSpan(RelativeSizeSpan(0.78f), start, text.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
        }
    }

    internal fun code(ui: LocalReplyUi, text: String, language: String = ""): LinearLayout = ui.column().apply {
        setBackgroundColor(ui.tint(0x0c))
        if (language.isNotBlank()) ui.add(this, ui.text(language, scale = 0.8f).apply {
            setPadding(ui.dp(8), ui.dp(4), ui.dp(8), 0)
        })
        val codeView = ui.text(text, scale = 0.93f, selectable = true).apply {
            typeface = Typeface.MONOSPACE
            setPadding(ui.dp(8), ui.dp(6), ui.dp(8), ui.dp(6))
            ownSelection(this)
        }
        ui.add(this, HorizontalScrollView(context).apply {
            isFillViewport = true
            addView(codeView, ViewGroup.LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
        })
    }

    private fun ownSelection(view: TextView) {
        val copyId = 0x5921
        view.customSelectionActionModeCallback = object : ActionMode.Callback {
            override fun onCreateActionMode(action: ActionMode, menu: Menu): Boolean {
                selection = action
                if (mode != Mode.PREVIEW) menu.add(0, copyId, 0, R.string.local_reply_copy_source)
                return true
            }
            override fun onPrepareActionMode(action: ActionMode, menu: Menu) = false
            override fun onActionItemClicked(action: ActionMode, item: MenuItem): Boolean {
                if (item.itemId != copyId) return false
                if (mode != Mode.PREVIEW && view.isAttachedToWindow && isShown) copy(source)
                action.finish()
                return true
            }
            override fun onDestroyActionMode(action: ActionMode) { if (selection === action) selection = null }
        }
    }

    private fun verified(digest: String): Boolean {
        val url = citations[digest] ?: citations["web-source:$digest"] ?: return false
        if (url.length > 4096) return false
        return runCatching {
            val uri = URI(url)
            uri.scheme in setOf("https", "http") && !uri.host.isNullOrBlank() && uri.userInfo == null
        }.getOrDefault(false)
    }

    internal val localActionsAvailable: Boolean
        get() = mode == Mode.LOCAL_FINAL && isAttachedToWindow && isShown

    internal fun copy(text: String) {
        try {
            context.getSystemService(ClipboardManager::class.java)
                ?.setPrimaryClip(ClipData.newPlainText(context.getString(R.string.local_reply_copy_readable), text))
        } catch (_: RuntimeException) {
            Toast.makeText(context, R.string.local_reply_copy_failed, Toast.LENGTH_SHORT).show()
        }
    }

    internal fun followUp(index: Int, summary: String) {
        if (localActionsAvailable) onFollowUp?.invoke(context.getString(R.string.local_reply_follow_up_text,
            index, summary.take(384)))
    }

    internal fun openProgram(source: String) {
        if (localActionsAvailable) onOpenApp?.invoke(source)
    }

    internal fun deliverChart(bitmap: Bitmap) {
        val save = onSaveChart?.takeIf { localActionsAvailable }
        if (save == null) { bitmap.recycle(); return }
        try { save(bitmap) }
        catch (_: RuntimeException) { bitmap.recycle(); exportFailed() }
    }

    internal fun exportFailed() {
        Toast.makeText(context, R.string.local_reply_export_failed, Toast.LENGTH_SHORT).show()
    }

    internal data class Command(val label: Int, val run: () -> Unit)

    internal fun menu(anchor: View, commands: List<Command>): Boolean {
        if (!isAttachedToWindow || !isShown || !anchor.isAttachedToWindow || commands.isEmpty()) return false
        popup?.dismiss()
        val menu = PopupMenu(context, anchor)
        commands.forEachIndexed { index, command -> menu.menu.add(0, index + 1, index, command.label) }
        menu.setOnMenuItemClickListener {
            val command = commands.getOrNull(it.itemId - 1)
            if (command != null && isAttachedToWindow && isShown && anchor.isAttachedToWindow) command.run()
            command != null
        }
        menu.setOnDismissListener { if (popup === menu) popup = null }
        popup = menu
        menu.show()
        return true
    }

    internal fun dialog(builder: AlertDialog.Builder, onClose: (() -> Unit)? = null) {
        if (!isAttachedToWindow || !isShown) return
        val dialog = builder.create()
        if (attachDetailWindow) {
            // A service overlay has no Activity token; details belong to this visible reply window.
            val anchorToken = windowToken ?: return
            val detailWindow = dialog.window ?: return
            detailWindow.setType(WindowManager.LayoutParams.TYPE_APPLICATION_ATTACHED_DIALOG)
            detailWindow.attributes = detailWindow.attributes.apply { token = anchorToken }
        }
        dialogs.add(dialog)
        dialog.setOnDismissListener { dialogs.remove(dialog); onClose?.invoke() }
        try {
            dialog.show()
        } catch (_: WindowManager.BadTokenException) {
            if (dialogs.remove(dialog)) onClose?.invoke()
        }
    }

    internal fun showDetails(title: String, view: View, onClose: (() -> Unit)? = null) {
        val scroller = ScrollView(context).apply {
            isFillViewport = false
            setPadding(style.dp(16), style.dp(8), style.dp(16), style.dp(8))
            addView(view, ViewGroup.LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        }
        dialog(AlertDialog.Builder(context).setTitle(title).setView(scroller)
            .setPositiveButton(R.string.local_reply_close, null), onClose)
    }

    private fun closeOverlays() {
        popup?.dismiss()
        selection?.finish()
        dialogs.toList().forEach { it.dismiss() }
    }

    override fun onDetachedFromWindow() {
        closeOverlays()
        super.onDetachedFromWindow()
    }
}

internal data class LocalReplyUi(val context: Context, val ink: Int, val sp: Float, val weight: Int) {
    val darkPaper = Color.luminance(ink) > 0.45
    val paper = if (darkPaper) 0xff1d2428.toInt() else Color.WHITE
    val action = if (darkPaper) 0xff8bd1be.toInt() else 0xff126957.toInt()
    val error = if (darkPaper) 0xffffa6a2.toInt() else 0xffa42932.toInt()
    fun tint(alpha: Int) = (ink and 0x00ffffff) or (alpha shl 24)
    fun dp(value: Int) = (value * context.resources.displayMetrics.density).roundToInt()
    fun pixels(scale: Float): Float =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, sp * scale, context.resources.displayMetrics)

    fun text(value: CharSequence = "", scale: Float = 1f, strong: Boolean = false,
        selectable: Boolean = false) = TextView(context).apply {
        text = value
        textSize = sp * scale
        setTextColor(ink)
        typeface = Typeface.create(Typeface.SANS_SERIF, if (strong) maxOf(600, weight) else weight, false)
        letterSpacing = 0f
        breakStrategy = Layout.BREAK_STRATEGY_HIGH_QUALITY
        autoLinkMask = 0
        if (selectable) {
            setTextClassifier(android.view.textclassifier.TextClassifier.NO_OP)
            setTextIsSelectable(true)
        }
    }

    fun column() = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
    fun row() = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
    fun add(group: LinearLayout, view: View, gap: Int = 0) {
        group.addView(view, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(gap) })
    }

    private fun ripple(view: View) {
        val resolved = TypedValue()
        if (context.theme.resolveAttribute(android.R.attr.selectableItemBackground, resolved, true))
            view.setBackgroundResource(resolved.resourceId)
    }

    fun icon(drawable: Int, label: Int, run: (View) -> Unit) = ImageButton(context).apply {
        setImageResource(drawable)
        setColorFilter(action)
        contentDescription = context.getString(label)
        tooltipText = contentDescription
        minimumWidth = dp(48)
        minimumHeight = dp(48)
        ripple(this)
        setOnClickListener(run)
    }

    fun command(label: Int, run: () -> Unit) = Button(context).apply {
        setText(label)
        textSize = sp * 0.9f
        setTextColor(ColorStateList(
            arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf()),
            intArrayOf(tint(0x70), action)))
        isAllCaps = false
        minimumHeight = dp(48)
        minHeight = dp(48)
        ripple(this)
        setOnClickListener { run() }
    }

    fun field() = EditText(context).apply {
        textSize = sp
        setTextColor(ink)
        setHintTextColor(tint(0xaa))
        minHeight = dp(48)
        setSingleLine(true)
        imeOptions = android.view.inputmethod.EditorInfo.IME_FLAG_NO_EXTRACT_UI
    }

    fun contextControl(view: View, open: (View) -> Boolean) {
        view.isFocusable = true
        view.setOnLongClickListener { open(it) }
        view.setOnContextClickListener { open(it) }
        view.setOnKeyListener { target, code, event ->
            event.action == KeyEvent.ACTION_UP &&
                (code == KeyEvent.KEYCODE_MENU || code == KeyEvent.KEYCODE_F10 && event.isShiftPressed) && open(target)
        }
    }
}

internal fun EditText.onReplyTextChanged(changed: () -> Unit) = addTextChangedListener(object : TextWatcher {
    override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
    override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = changed()
    override fun afterTextChanged(s: Editable?) = Unit
})
