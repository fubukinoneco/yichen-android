package com.yichen.android

import android.graphics.Typeface
import android.text.InputFilter
import android.text.InputType
import android.text.Spanned
import android.text.method.LinkMovementMethod
import android.text.style.ClickableSpan
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.TextView

internal class LocalReplyWidget(private val ui: LocalReplyUi, private val owner: LocalReplyBody,
    private val model: LocalReplyExpression, private val source: String, private val index: Int,
    private var committed: Boolean) : LinearLayout(ui.context) {
    private val gates = mutableListOf<(Boolean) -> Unit>()

    init {
        orientation = VERTICAL
        setPadding(0, ui.dp(2), 0, ui.dp(2))
        modelView(this, model)
        if (model !is LocalReplyExpression.Chart && model !is LocalReplyExpression.Group &&
            model !is LocalReplyExpression.Program) ui.contextControl(this) { anchor -> actions(anchor) }
    }

    fun setCommitted(value: Boolean) {
        if (committed == value) return
        committed = value
        gates.forEach { it(value) }
    }

    private fun gate(update: (Boolean) -> Unit) {
        gates.add(update)
        update(committed)
    }

    private fun modelView(parent: LinearLayout, expression: LocalReplyExpression) {
        if (expression.title.isNotBlank()) ui.add(parent, ui.text(expression.title, strong = true,
            selectable = true).apply { isAccessibilityHeading = true })
        val view = when (expression) {
            is LocalReplyExpression.Chart -> LocalReplyChart(ui, owner, expression, source, index).also { chart ->
                gate(chart::setCommitted)
            }
            is LocalReplyExpression.Table -> LocalReplyTable(ui, owner, headers(expression),
                expression.rows.map { it.map(::cellText) }).also { table ->
                ui.contextControl(table) { anchor -> actions(anchor, listOf(
                    LocalReplyBody.Command(R.string.local_reply_data) { table.showData() })) }
            }
            is LocalReplyExpression.Sum -> sum(expression)
            is LocalReplyExpression.Quiz -> quiz(expression)
            is LocalReplyExpression.Timeline -> ui.column().apply {
                expression.rows.forEachIndexed { position, row ->
                    ui.add(this, ui.column().apply {
                        ui.add(this, ui.text(row[0], scale = 0.85f, strong = true))
                        ui.add(this, ui.text(row[1], selectable = true))
                        row.getOrNull(2)?.let { ui.add(this, ui.text(it, scale = 0.92f, selectable = true)) }
                    }, if (position == 0) 0 else 8)
                }
            }
            is LocalReplyExpression.Columns -> ui.column().apply {
                expression.rows.forEachIndexed { position, (name, detail) ->
                    ui.add(this, ui.text(name, strong = true, selectable = true), if (position == 0) 0 else 8)
                    ui.add(this, ui.text(detail, selectable = true))
                }
            }
            is LocalReplyExpression.Group -> ui.column().apply {
                expression.views.forEachIndexed { position, child ->
                    ui.add(this, ui.column().also { modelView(it, child) }, if (position == 0) 0 else 12)
                }
            }
            is LocalReplyAdvanced.Model -> LocalReplyAdvancedView(ui, owner, expression, source, index).also { renderer ->
                gate(renderer::setCommitted)
            }
            is LocalReplyExpression.Program -> ui.column().apply {
                ui.add(this, ui.text(expression.preview, selectable = true))
                val launch = owner.onOpenApp != null
                if (!launch) ui.add(this, ui.text(context.getString(R.string.local_reply_program_unavailable),
                    scale = 0.87f), 4)
                val sourceButton = ui.command(R.string.local_reply_source) { showSource() }
                val tools = ui.row().apply {
                    if (launch) addView(ui.command(R.string.local_reply_open_app) { owner.openProgram(source) },
                        LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
                    addView(sourceButton, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
                }
                ui.add(this, tools)
                gate { tools.visibility = if (it) View.VISIBLE else View.GONE }
            }
            is LocalReplyExpression.Media -> error("Media is placed by the bound message")
        }
        ui.add(parent, view, if (expression.title.isBlank()) 0 else 4)
    }

    private fun showSource() {
        if (owner.localActionsAvailable) owner.showDetails(context.getString(R.string.local_reply_source),
            owner.code(ui, source.trimEnd('\n')))
    }

    private fun actions(anchor: View, extra: List<LocalReplyBody.Command> = emptyList()): Boolean {
        if (!committed || !owner.localActionsAvailable) return false
        val summary = summary(model)
        return owner.menu(anchor, extra + buildList {
            if (owner.onFollowUp != null) add(LocalReplyBody.Command(R.string.local_reply_follow_up) {
                owner.followUp(index, summary)
            })
            add(LocalReplyBody.Command(R.string.local_reply_copy_readable) { owner.copy(summary) })
            add(LocalReplyBody.Command(R.string.local_reply_copy_source) { owner.copy(source) })
            add(LocalReplyBody.Command(R.string.local_reply_source, ::showSource))
        })
    }

    private fun headers(table: LocalReplyExpression.Table) = table.headers.ifEmpty {
        listOf(context.getString(R.string.local_reply_name), context.getString(R.string.local_reply_value))
    }

    private fun cellText(value: Any?): String = when (value) {
        null -> context.getString(R.string.local_reply_empty_value)
        true -> context.getString(R.string.local_reply_true_value)
        false -> context.getString(R.string.local_reply_false_value)
        is Double -> value.replyNumber()
        else -> value.toString()
    }

    private fun summary(item: LocalReplyExpression): String = listOf(item.title, when (item) {
        is LocalReplyExpression.Chart -> item.rows.indices.joinToString("\n", transform = item::detail)
        is LocalReplyExpression.Table -> (listOf(headers(item)) + item.rows.map { row ->
            row.map(::cellText)
        }).joinToString("\n") { it.joinToString("\t", transform = ::tsv) }
        is LocalReplyExpression.Sum -> item.fields.joinToString("\n") {
            "${it.name}: ${amount(it.initial, item.unit)}"
        } + "\n" + context.getString(R.string.local_reply_total, amount(item.fields.sumOf { it.initial }, item.unit))
        is LocalReplyExpression.Quiz -> (listOf(item.question) + item.options).joinToString("\n")
        is LocalReplyExpression.Timeline -> item.rows.joinToString("\n") { it.joinToString(" ") }
        is LocalReplyExpression.Columns -> item.rows.joinToString("\n") { "${it.first}: ${it.second}" }
        is LocalReplyExpression.Group -> item.views.joinToString("\n", transform = ::summary)
        is LocalReplyExpression.Program -> item.preview
        is LocalReplyExpression.Media -> ""
        is LocalReplyAdvanced.Model -> item.summary()
    }).filter(String::isNotBlank).joinToString("\n")

    private fun amount(value: Long, unit: String) = LocalReplyExpression.fixedText(value) +
        if (unit.isEmpty()) "" else " $unit"

    private fun sum(model: LocalReplyExpression.Sum): View = ui.column().apply {
        val total = ui.text(strong = true).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        val goal = ui.text(scale = 0.9f)
        val drafts = mutableListOf<EditText>()
        val problems = mutableListOf<TextView>()
        fun refresh() {
            val valid = model.fields.mapIndexed { position, field ->
                val value = LocalReplyExpression.fieldValue(drafts[position].text.toString(), field)
                problems[position].visibility = if (value == null && committed) View.VISIBLE else View.GONE
                value
            }
            val added = if (valid.all { it != null }) valid.filterNotNull().sum() else null
            total.text = context.getString(R.string.local_reply_total,
                added?.let { amount(it, model.unit) } ?: context.getString(R.string.local_reply_uncalculated))
            goal.text = if (added == null || model.target == null) "" else {
                val delta = added - model.target
                val gap = if (delta == 0L) context.getString(R.string.local_reply_target_equal)
                    else context.getString(if (delta < 0) R.string.local_reply_target_below else R.string.local_reply_target_above,
                        amount(kotlin.math.abs(delta), model.unit))
                context.getString(R.string.local_reply_target, amount(model.target, model.unit), gap)
            }
            goal.visibility = if (goal.text.isEmpty()) View.GONE else View.VISIBLE
        }
        model.fields.forEachIndexed { position, field ->
            val edit = ui.field().apply {
                id = View.generateViewId()
                inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL or
                    InputType.TYPE_NUMBER_FLAG_SIGNED
                filters = arrayOf(InputFilter.LengthFilter(18))
                typeface = Typeface.create(Typeface.SANS_SERIF, ui.weight, false)
                setText(LocalReplyExpression.fixedText(field.initial))
                gravity = Gravity.END or Gravity.CENTER_VERTICAL
            }
            drafts.add(edit)
            val label = ui.text(field.name).apply { labelFor = edit.id }
            val row = ui.row().apply {
                addView(label, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1.2f))
                addView(edit, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = ui.dp(8) })
            }
            ui.add(this, row, if (position == 0) 0 else 2)
            val problem = ui.text(context.getString(R.string.local_reply_range, amount(field.min, ""),
                amount(field.max, "")), scale = 0.8f).apply {
                setTextColor(ui.error)
                accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            }
            problems.add(problem)
            ui.add(this, problem)
        }
        val reset = ui.icon(R.drawable.ic_ui_refresh, R.string.local_reply_reset) {
            if (committed) model.fields.forEachIndexed { position, field ->
                drafts[position].setText(LocalReplyExpression.fixedText(field.initial))
            }
        }
        ui.add(this, ui.row().apply {
            addView(ui.column().apply { ui.add(this, total); ui.add(this, goal) },
                LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            addView(reset, LayoutParams(ui.dp(48), ui.dp(48)))
        }, 4)
        drafts.forEach { field -> field.onReplyTextChanged(::refresh) }
        gate { enabled ->
            drafts.forEachIndexed { position, edit -> edit.isEnabled = enabled &&
                model.fields[position].min != model.fields[position].max }
            reset.visibility = if (enabled) View.VISIBLE else View.GONE
            refresh()
        }
    }

    private fun quiz(model: LocalReplyExpression.Quiz): View = ui.column().apply {
        ui.add(this, ui.text(model.question, strong = true, selectable = true))
        val choices = RadioGroup(context).apply { orientation = VERTICAL }
        val ids = model.options.map { option ->
            val choice = RadioButton(context).apply {
                id = View.generateViewId()
                text = option
                letterSpacing = 0f
                textSize = ui.sp
                minHeight = ui.dp(48)
                setTextColor(ui.ink)
                buttonTintList = android.content.res.ColorStateList.valueOf(ui.action)
            }
            choices.addView(choice, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
            choice.id
        }
        ui.add(this, choices)
        val feedback = ui.text(scale = 0.9f).apply {
            visibility = View.GONE
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        var checked = false
        val check = ui.command(R.string.local_reply_check) {}
        val reset = ui.icon(R.drawable.ic_ui_refresh, R.string.local_reply_reset) { if (committed) choices.clearCheck() }
        val tools = ui.row().apply {
            if (model.answer != null) addView(check, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
            addView(reset, LayoutParams(ui.dp(48), ui.dp(48)))
        }
        ui.add(this, tools)
        ui.add(this, feedback)
        val refresh = {
            val selected = choices.checkedRadioButtonId != View.NO_ID
            check.isEnabled = committed && selected && !checked
            reset.isEnabled = committed && selected
        }
        check.setOnClickListener {
            if (committed && check.isEnabled) {
                val correct = ids.indexOf(choices.checkedRadioButtonId) == model.answer
                checked = true
                feedback.text = listOfNotNull(context.getString(if (correct) R.string.local_reply_correct
                    else R.string.local_reply_incorrect), model.explanation.takeIf { correct }).joinToString("\n")
                feedback.setTextColor(if (correct) ui.ink else ui.error)
                feedback.visibility = View.VISIBLE
                refresh()
            }
        }
        choices.setOnCheckedChangeListener { _, _ ->
            checked = false; feedback.visibility = View.GONE; refresh()
        }
        gate { enabled ->
            for (i in 0 until choices.childCount) choices.getChildAt(i).isEnabled = enabled
            tools.visibility = if (enabled) View.VISIBLE else View.GONE
            refresh()
        }
    }
}

internal class LocalReplyTable(private val ui: LocalReplyUi, private val owner: LocalReplyBody,
    private val headers: List<CharSequence>, private val rows: List<List<CharSequence>>,
    private val align: List<LocalReplyDocument.Align> = emptyList(), private val color: ((Int) -> Int)? = null,
    private val select: ((Int) -> Unit)? = null, private val selected: (() -> Int?)? = null,
    private val title: String = ui.context.getString(R.string.local_reply_data)) : LinearLayout(ui.context) {
    private val previewRows = 8

    init {
        orientation = VERTICAL
        addView(grid(rows.indices.take(previewRows)), gridViewportParams())
        if (rows.size > previewRows) addView(ui.command(R.string.local_reply_all_rows, ::showData),
            LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
    }

    fun showData() {
        owner.showDetails(title, fullData())
    }

    fun fullData(): View = ui.column().apply {
        val filter = ui.field().apply {
            setHint(R.string.local_reply_filter_table)
            contentDescription = context.getString(R.string.local_reply_filter_table)
            filters = arrayOf(InputFilter.LengthFilter(120))
        }
        val body = ui.column()
        val scope = ui.text(scale = 0.86f).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        val nav = ui.row()
        val pageSize = 20
        var page = 0
        var visible = rows.indices.toList()
        var refresh: () -> Unit = {}
        val prev = ui.command(R.string.local_reply_previous) { page--; refresh() }
        val next = ui.command(R.string.local_reply_next) { page++; refresh() }
        refresh = {
            val start = page * pageSize
            val positions = visible.drop(start).take(pageSize)
            body.removeAllViews()
            body.addView(grid(positions) { row -> select?.invoke(row); refresh() }, gridViewportParams())
            scope.text = context.getString(R.string.local_reply_rows, visible.size, rows.size)
            prev.isEnabled = page > 0
            next.isEnabled = start + pageSize < visible.size
            nav.visibility = if (visible.size > pageSize) View.VISIBLE else View.GONE
        }
        filter.onReplyTextChanged {
            val key = localReplySearch(filter.text.toString().trim())
            visible = rows.indices.filter { index -> rows[index].any { localReplySearch(it.toString()).contains(key) } }
            page = 0
            refresh()
        }
        nav.addView(prev, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        nav.addView(next, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        ui.add(this, filter)
        ui.add(this, scope, 4)
        ui.add(this, body, 4)
        ui.add(this, nav)
        refresh()
    }

    // A narrow grid must not put a horizontal touch surface over the empty part of the row.
    private fun gridViewportParams() = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)

    private fun grid(positions: List<Int>, selectRow: ((Int) -> Unit)? = select): View {
        val grid = ui.column()
        val width = ui.dp(if (headers.size <= 2) 116 else 100)
        fun row(cells: List<CharSequence>, index: Int?) {
            val line = ui.row().apply {
                gravity = Gravity.TOP
                setBackgroundColor(ui.tint(when {
                    index == null -> 0x13
                    index == selected?.invoke() -> 0x28
                    index % 2 == 0 -> 0x08
                    else -> 0
                }))
            }
            cells.forEachIndexed { column, content ->
                val showDot = index != null && column == 0 && color != null
                val text = ui.text(content, scale = 0.88f, strong = index == null, selectable = selectRow == null).apply {
                    setPadding(ui.dp(6), ui.dp(6), ui.dp(6), ui.dp(6))
                    gravity = when (align.getOrNull(column)) {
                        LocalReplyDocument.Align.CENTER -> Gravity.CENTER_HORIZONTAL
                        LocalReplyDocument.Align.END -> Gravity.END
                        else -> Gravity.START
                    }
                    isAccessibilityHeading = index == null
                    if (content is Spanned && content.getSpans(0, content.length, ClickableSpan::class.java).isNotEmpty())
                        movementMethod = LinkMovementMethod.getInstance()
                    if (index != null && selectRow != null) {
                        minimumHeight = ui.dp(48)
                        setOnClickListener { selectRow(index) }
                        isSelected = index == selected?.invoke()
                    }
                }
                if (showDot) {
                    val cell = ui.row().apply {
                        addView(View(context).apply {
                            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                            setBackgroundColor(color!!.invoke(index!!))
                        }, LayoutParams(ui.dp(8), ui.dp(8)).apply { marginStart = ui.dp(6) })
                        addView(text, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
                    }
                    line.addView(cell, LayoutParams(width, LayoutParams.WRAP_CONTENT))
                } else line.addView(text, LayoutParams(width, LayoutParams.WRAP_CONTENT))
            }
            ui.add(grid, line)
        }
        row(headers, null)
        positions.forEach { row(rows[it], it) }
        if (positions.isEmpty()) ui.add(grid, ui.text(context.getString(
            if (rows.isEmpty()) R.string.local_reply_no_data else R.string.local_reply_no_match), scale = 0.9f)
            .apply { setPadding(ui.dp(6), ui.dp(6), 0, ui.dp(6)) })
        return HorizontalScrollView(context).apply {
            isFillViewport = false
            isFocusable = true
            addView(grid, ViewGroup.LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
        }
    }
}

private fun tsv(text: String) = if (text.any { it in "\t\n\r\"" }) "\"" + text.replace("\"", "\"\"") + "\"" else text
