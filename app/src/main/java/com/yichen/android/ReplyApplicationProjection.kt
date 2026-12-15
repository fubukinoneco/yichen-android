package com.yichen.android

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.text.Editable
import android.text.InputFilter
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.PopupMenu
import android.widget.TextView
import kotlin.math.floor
import kotlin.math.roundToInt

internal class ReplyApplicationProjection(
    private val context: Context,
    private val profile: UiDisplayProfile,
    private val send: (ReplyApplicationEvent) -> Unit,
) {
    val view = column()
    private var updating = false
    private var styles = emptyList<String>()
    private var rules = emptyList<Rule>()
    private var bindings = emptyList<Binding>()
    private var popup: PopupMenu? = null

    private class Binding(val key: Long, val kind: String, val view: View) {
        var node: ReplyApplicationNode.Element? = null
        var children = emptyList<Binding>()
        var options = emptyList<Option>()
        var number: Range? = null
    }

    private data class Option(val title: String, val value: String, val disabled: Boolean)
    private data class Range(val min: Double, val step: Double, val count: Int) {
        fun at(progress: Int) = replyApplicationValue(min + step * progress)
    }
    private data class Rule(val selector: String, val values: Map<String, String>)

    fun close() {
        popup?.dismiss()
        popup = null
    }

    fun render(frame: ReplyApplicationFrame) {
        updating = true
        try {
            if (styles != frame.styles) {
                styles = frame.styles
                rules = styles.asSequence().flatMap { cssRule.findAll(it) }.take(96).mapNotNull { result ->
                    val selector = result.groupValues[1].trim()
                    if (!simpleSelector.matches(selector)) null else Rule(selector, declarations(result.groupValues[2]))
                }.toList()
            }
            bindings = reconcile(view, bindings, frame.root.children)
        } finally { updating = false }
    }

    private fun reconcile(host: LinearLayout, previous: List<Binding>, children: List<ReplyApplicationNode>): List<Binding> {
        val old = previous.associateBy(Binding::key)
        val next = mutableListOf<Binding>()
        for ((index, child) in children.withIndex()) {
            val node = child as? ReplyApplicationNode.Element
            val kind = if (node == null) "text" else kind(node) ?: continue
            val key = node?.id ?: -index.toLong() - 1L
            val binding = old[key]?.takeIf { it.kind == kind } ?: create(key, kind)
            if (node != null) bind(binding, node) else (binding.view as TextView).apply {
                val raw = (child as ReplyApplicationNode.Text).value
                visibility = if (raw.isBlank()) View.GONE else View.VISIBLE
                if (text.toString() != raw) text = raw
            }
            next.add(binding)
        }
        val poses = next.mapTo(hashSetOf()) { it.view }
        for (binding in previous) if (binding.view !in poses) host.removeView(binding.view)
        for ((position, binding) in next.withIndex()) {
            val current = host.indexOfChild(binding.view)
            if (current == position) continue
            if (current >= 0) host.removeViewAt(current)
            host.addView(binding.view, position, LinearLayout.LayoutParams(-1, -2).apply {
                bottomMargin = dp(profile.spacing(4))
            })
        }
        return next
    }

    private fun kind(node: ReplyApplicationNode.Element): String? = when (node.tag) {
        in suppressed -> null
        "canvas" -> "canvas"
        "button" -> "button"
        "select" -> if ("multiple" in node.attrs) "static" else "select"
        "textarea" -> "textarea"
        "input" -> when (val type = node.attrs["type"]?.lowercase().orEmpty()) {
            "", "text", "number", "search", "email", "url", "tel", "password" -> "field:$type"
            "checkbox", "radio" -> "check:$type"
            "button", "submit", "reset" -> "button"
            "range" -> "range"
            "hidden" -> null
            else -> "static"
        }
        "img", "video", "audio", "svg" -> "static"
        "br", "hr" -> "break"
        "a", "label", "summary" -> if (node.children.all(::inline)) "click-text" else "container"
        in textTags -> if (node.children.all(::inline)) "label" else "container"
        else -> "container"
    }

    private fun inline(node: ReplyApplicationNode): Boolean = node is ReplyApplicationNode.Text ||
        (node is ReplyApplicationNode.Element && node.tag in inlineTags && node.children.all(::inline))

    private fun create(key: Long, kind: String): Binding {
        val native = when {
            kind == "canvas" -> ReplyApplicationCanvas(context) { if (!updating) send(it) }
            kind == "button" -> Button(context).apply { isAllCaps = false; minHeight = dp(profile.touchTarget) }
            kind == "range" -> SeekBar(context).apply { minimumHeight = dp(profile.touchTarget) }
            kind == "select" -> Button(context).apply { isAllCaps = false; minHeight = dp(profile.touchTarget) }
            kind.startsWith("check:") -> CheckBox(context).apply { minHeight = dp(profile.touchTarget) }
            kind.startsWith("field:") || kind == "textarea" -> makeField(kind)
            kind == "container" -> column()
            kind == "break" -> View(context).apply { minimumHeight = dp(profile.spacing(4)) }
            else -> TextView(context).apply { textSize = profile.font(15) }
        }
        val binding = Binding(key, kind, native)
        when (native) {
            is CheckBox -> native.setOnClickListener {
                val node = binding.node ?: return@setOnClickListener
                emit(node, "click", checked = if (binding.kind == "check:radio") true else native.isChecked)
            }
            is Button -> native.setOnClickListener {
                val node = binding.node ?: return@setOnClickListener
                if (kind == "select") choose(binding, native, node)
                else emit(node, "click")
            }
            is SeekBar -> native.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(bar: SeekBar, progress: Int, fromUser: Boolean) {
                    if (fromUser) binding.node?.let { emit(it, "input", value = binding.number?.at(progress)) }
                }
                override fun onStartTrackingTouch(bar: SeekBar) = Unit
                override fun onStopTrackingTouch(bar: SeekBar) {
                    binding.node?.let { emit(it, "change", value = binding.number?.at(bar.progress)) }
                }
            })
            is EditText -> {
                native.addTextChangedListener(object : TextWatcher {
                    override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                    override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                        binding.node?.let { emit(it, "input", value = s?.toString().orEmpty()) }
                    }
                    override fun afterTextChanged(s: Editable?) = Unit
                })
                native.setOnFocusChangeListener { _, focused ->
                    binding.node?.let {
                        if (!focused) emit(it, "change", value = native.text.toString())
                        emit(it, if (focused) "focusin" else "focusout")
                    }
                }
                native.setOnEditorActionListener { _, id, _ ->
                    val node = binding.node
                    if (id == EditorInfo.IME_ACTION_DONE && node != null) {
                        emit(node, "keydown", key = "Enter")
                        emit(node, "keyup", key = "Enter")
                    }
                    false
                }
            }
            is TextView -> if (kind == "click-text") native.setOnClickListener { binding.node?.let { emit(it, "click") } }
        }
        return binding
    }

    private fun makeField(kind: String) = EditText(context).apply {
        setSingleLine(kind != "textarea")
        inputType = when (kind) {
            "field:number" -> InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL or InputType.TYPE_NUMBER_FLAG_SIGNED
            "field:tel" -> InputType.TYPE_CLASS_PHONE
            "field:email" -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS
            "field:url" -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            "field:password" -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            "textarea" -> InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            else -> InputType.TYPE_CLASS_TEXT
        }
        textSize = profile.font(15)
        minHeight = dp(profile.touchTarget)
        imeOptions = EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING or if (kind == "textarea") 0 else EditorInfo.IME_ACTION_DONE
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        importantForContentCapture = View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS
        filters = arrayOf(InputFilter.LengthFilter(4096))
    }

    private fun bind(binding: Binding, node: ReplyApplicationNode.Element) {
        binding.node = node
        val native = binding.view
        val style = stylesFor(node)
        native.visibility = if ("hidden" in node.attrs || style["display"] == "none") View.GONE else View.VISIBLE
        native.isEnabled = "disabled" !in node.attrs
        when (native) {
            is ReplyApplicationCanvas -> native.bind(node)
            is CheckBox -> {
                native.isChecked = node.checked == true
                native.text = node.attrs["aria-label"] ?: node.attrs["name"].orEmpty()
            }
            is Button -> if (binding.kind == "select") {
                binding.options = options(node.children).take(48)
                native.text = binding.options.firstOrNull { it.value == node.value }?.title
                    ?: node.attrs["aria-label"] ?: "\u9009\u62e9"
                native.isEnabled = native.isEnabled && binding.options.any { !it.disabled }
                native.contentDescription = node.attrs["aria-label"]
            } else native.text = node.text().ifBlank {
                node.attrs["value"] ?: if (node.attrs["type"] == "reset") "\u91cd\u7f6e" else "\u786e\u5b9a"
            }
            is EditText -> {
                native.isEnabled = native.isEnabled && "readonly" !in node.attrs
                val value = node.value.orEmpty()
                if (!native.hasFocus() && native.text.toString() != value) native.setText(value)
                native.hint = node.attrs["placeholder"] ?: node.attrs["aria-label"]
                native.contentDescription = node.attrs["aria-label"]
            }
            is SeekBar -> {
                val min = scalar(node.attrs["min"]) ?: 0.0
                val max = scalar(node.attrs["max"]) ?: 100.0
                val requested = scalar(node.attrs["step"])?.takeIf { it > 0 } ?: 1.0
                val count = floor((max - min) / requested).coerceIn(1.0, 10_000.0).toInt()
                val step = if ((max - min) / requested > count + 1.0) (max - min) / count else requested
                val range = Range(min, step, count)
                binding.number = range
                native.max = count
                val current = scalar(node.value) ?: min
                native.progress = ((current - min) / range.step).roundToInt().coerceIn(0, count)
                native.contentDescription = node.attrs["aria-label"] ?: node.attrs["name"] ?: "\u6ed1\u5757"
            }
            is LinearLayout -> {
                native.setBackgroundColor(style["background-color"]?.let(::replyApplicationColor) ?: Color.TRANSPARENT)
                binding.children = reconcile(native, binding.children, node.children)
            }
            is TextView -> {
                val text = if (binding.kind == "static") node.attrs["alt"] ?: node.attrs["aria-label"]
                    ?: node.text().ifBlank { "\u5f53\u524d\u5143\u7d20\u4e0d\u53ef\u7528" } else node.text()
                if (native.text.toString() != text) native.text = text
                val heading = node.tag.length == 2 && node.tag[0] == 'h' && node.tag[1] in '1'..'6'
                native.textSize = profile.font(if (heading) 18 else 15)
                val typeface = if (node.tag in setOf("code", "pre", "kbd")) Typeface.MONOSPACE else Typeface.DEFAULT
                val bold = heading || node.tag in setOf("strong", "b", "th") || style["font-weight"] == "bold"
                val italic = node.tag in setOf("em", "i") || style["font-style"] == "italic"
                native.setTypeface(typeface, (if (bold) Typeface.BOLD else 0) or (if (italic) Typeface.ITALIC else 0))
                native.setTextColor(style["color"]?.let(::replyApplicationColor) ?: textColor)
                native.setBackgroundColor(style["background-color"]?.let(::replyApplicationColor) ?: Color.TRANSPARENT)
                native.gravity = when (style["text-align"]) {
                    "center" -> Gravity.CENTER_HORIZONTAL
                    "right", "end" -> Gravity.END
                    else -> Gravity.START
                }
                if (node.tag == "li") native.text = "\u2022 $text"
                if (binding.kind == "click-text") native.minHeight = dp(profile.touchTarget)
            }
        }
    }

    private fun choose(binding: Binding, native: Button, node: ReplyApplicationNode.Element) {
        val choices = binding.options
        popup?.dismiss()
        popup = PopupMenu(context, native).apply {
            choices.forEachIndexed { index, option ->
                menu.add(0, index, index, option.title).isEnabled = !option.disabled
            }
            setOnMenuItemClickListener { item ->
                val current = binding.node ?: return@setOnMenuItemClickListener false
                val option = choices.getOrNull(item.itemId) ?: return@setOnMenuItemClickListener false
                if (current.id != node.id || !native.isAttachedToWindow || option.disabled || option !in binding.options)
                    return@setOnMenuItemClickListener false
                emit(current, "input", value = option.value)
                emit(current, "change", value = option.value)
                true
            }
            show()
        }
    }

    private fun options(children: List<ReplyApplicationNode>): List<Option> = children.flatMap { child ->
        when {
            child !is ReplyApplicationNode.Element -> emptyList()
            child.tag == "option" -> {
                val text = child.text()
                listOf(Option(text, child.attrs["value"] ?: text, "disabled" in child.attrs))
            }
            child.tag == "optgroup" -> options(child.children).map { if ("disabled" in child.attrs) it.copy(disabled = true) else it }
            else -> emptyList()
        }
    }

    private fun stylesFor(node: ReplyApplicationNode.Element): Map<String, String> {
        val result = linkedMapOf<String, String>()
        val classes = node.attrs["class"].orEmpty().split(' ', '\t', '\n')
        for ((selector, values) in rules) {
            val matches = when (selector.first()) {
                '#' -> node.attrs["id"] == selector.substring(1)
                '.' -> selector.substring(1) in classes
                else -> node.tag == selector
            }
            if (matches) result.putAll(values)
        }
        node.attrs["style"]?.let { result.putAll(declarations(it)) }
        return result
    }

    private fun emit(node: ReplyApplicationNode.Element, type: String, value: String? = null,
        checked: Boolean? = null, key: String? = null) {
        if (!updating && "disabled" !in node.attrs) send(ReplyApplicationEvent(node.id, type, value, checked, key))
    }

    private val textColor = TextView(context).currentTextColor
    private fun dp(value: Int) = (value * context.resources.displayMetrics.density).roundToInt()
    private fun column() = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        importantForContentCapture = View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS
    }

    companion object {
        private val suppressed = setOf("base", "script", "style", "meta", "link", "template", "noscript",
            "embed", "frame", "frameset", "iframe", "object", "param", "portal", "source", "track", "picture")
        private val inlineTags = setOf("b", "strong", "em", "i", "u", "s", "code", "kbd", "span", "br", "small")
        private val textTags = inlineTags + setOf("p", "pre", "output", "li", "h1", "h2", "h3", "h4", "h5", "h6",
            "legend", "caption", "td", "th", "blockquote", "figcaption", "dt", "dd")
        private val cssRule = Regex("([^{}]{1,96})\\{([^{}]{0,1024})\\}")
        private val simpleSelector = Regex("[.#]?[A-Za-z][A-Za-z0-9_-]{0,47}")
        private val properties = setOf("background-color", "color", "text-align", "font-weight", "font-style", "display")
        private fun declarations(source: String) = source.split(';').mapNotNull { item ->
            val end = item.indexOf(':')
            if (end < 1) null else {
                val name = item.substring(0, end).trim().lowercase()
                val value = item.substring(end + 1).trim().lowercase()
                (name to value).takeIf { name in properties && value.length in 1..64 && '(' !in value }
            }
        }.toMap()
        private fun scalar(value: String?) = value?.toDoubleOrNull()?.takeIf { it.isFinite() && it in -1e9..1e9 }
    }
}
