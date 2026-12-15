package com.yichen.android

import android.app.AlertDialog
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Typeface
import android.text.InputFilter
import android.text.TextPaint
import android.text.TextUtils
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.widget.FrameLayout
import android.widget.LinearLayout
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

internal class LocalReplyChart(private val ui: LocalReplyUi, private val owner: LocalReplyBody,
    private val spec: LocalReplyExpression.Chart, private val source: String, private val index: Int,
    private val state: State = State(), private val enlarged: Boolean = false) : LinearLayout(ui.context) {
    data class State(var query: String = "", var selected: Int? = null)
    private val title = spec.title.ifBlank { context.getString(when (spec.kind) {
        LocalReplyExpression.ChartKind.BAR -> R.string.local_reply_bar
        LocalReplyExpression.ChartKind.LINE -> R.string.local_reply_line
        LocalReplyExpression.ChartKind.PIE -> R.string.local_reply_pie
        LocalReplyExpression.ChartKind.SCATTER -> R.string.local_reply_scatter
    }) }
    private val pie = spec.kind == LocalReplyExpression.ChartKind.PIE
    private val scatter = spec.kind == LocalReplyExpression.ChartKind.SCATTER
    private val bar = spec.kind == LocalReplyExpression.ChartKind.BAR
    private val readout = ui.text(scale = 0.9f, selectable = true).apply {
        accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
    }
    private val filterState = ui.text(scale = 0.83f)
    private val legend = ui.column()
    private val plot = Plot()
    private val more = ui.icon(R.drawable.ic_ui_more_vertical, R.string.local_reply_actions, ::openMenu)
    private var committed = false
    private var shown = spec.keys(state.query)

    init {
        orientation = VERTICAL
        val box = FrameLayout(context)
        val largeFontSpace = ((ui.pixels(0.75f) - ui.dp(13)).coerceAtLeast(0f) * 4).roundToInt()
        box.addView(plot, FrameLayout.LayoutParams(LayoutParams.MATCH_PARENT,
            ui.dp(if (enlarged) 310 else 226) + largeFontSpace))
        box.addView(more, FrameLayout.LayoutParams(ui.dp(48), ui.dp(48), Gravity.END or Gravity.TOP))
        ui.add(this, box)
        ui.add(this, readout)
        ui.add(this, filterState)
        if (pie) ui.add(this, legend, 4)
        ui.contextControl(plot) { anchor -> openMenu(anchor); true }
        plot.contentDescription = title
        refresh()
    }

    fun setCommitted(value: Boolean) { if (committed != value) { committed = value; refresh() } }

    private fun pick(value: Int?) {
        if (!committed || !owner.localActionsAvailable || value !in shown) return
        state.selected = value.takeUnless { it == state.selected }
        refresh()
    }

    private fun refresh() {
        shown = spec.keys(state.query)
        val selected = state.selected?.takeIf { it in shown }
        more.visibility = if (enlarged && !committed) View.GONE else View.VISIBLE
        readout.text = selected?.let(spec::detail).orEmpty()
        readout.visibility = if (selected != null) View.VISIBLE else View.GONE
        plot.contentDescription = if (selected == null) title else "$title. ${spec.detail(selected)}"
        filterState.text = context.getString(if (shown.isEmpty()) R.string.local_reply_no_match
            else R.string.local_reply_points, shown.size, spec.rows.size)
        filterState.visibility = if (state.query.isBlank()) View.GONE else View.VISIBLE
        if (pie) {
            legend.removeAllViews()
            for (index in shown) {
                val row = ui.row().apply {
                    if (committed) minimumHeight = ui.dp(48)
                    if (index == selected) setBackgroundColor(ui.tint(0x14))
                    isSelected = index == selected
                }
                val color = spec.rows[index].tone.rgb(ui.darkPaper)
                val size = maxOf(ui.dp(24), (ui.pixels(0.78f) * 1.55f).roundToInt())
                val swatch = ui.text((index + 1).toString(), scale = 0.78f, strong = true).apply {
                    gravity = Gravity.CENTER
                    setTextColor(contrastInk(color))
                    setBackgroundColor(color)
                    importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                }
                row.addView(swatch, LayoutParams(size, LayoutParams.WRAP_CONTENT))
                row.addView(ui.text(spec.detail(index), scale = 0.86f, selectable = !committed),
                    LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = ui.dp(8) })
                if (committed) row.setOnClickListener { pick(index) }
                ui.add(legend, row, if (committed) 0 else 4)
            }
        }
        plot.invalidate()
    }

    private fun openMenu(anchor: View) {
        val full = committed && owner.localActionsAvailable
        val commands = buildList {
            if (!enlarged) add(LocalReplyBody.Command(R.string.local_reply_zoom) {
                val zoom = LocalReplyChart(ui, owner, spec, source, index, state, enlarged = true)
                zoom.setCommitted(committed)
                owner.showDetails(title, zoom, ::refresh)
            })
            if (full) {
                add(LocalReplyBody.Command(R.string.local_reply_data, ::showData))
                add(LocalReplyBody.Command(R.string.local_reply_filter, ::filter))
                if (state.query.isNotBlank()) add(LocalReplyBody.Command(R.string.local_reply_clear_filter) {
                    if (owner.localActionsAvailable) { state.query = ""; refresh() }
                })
                if (owner.onSaveChart != null) add(LocalReplyBody.Command(R.string.local_reply_save_chart, ::save))
                val readable = { (listOf(title) + shown.map(spec::detail)).joinToString("\n") }
                if (owner.onFollowUp != null) add(LocalReplyBody.Command(R.string.local_reply_follow_up) {
                    owner.followUp(index, readable())
                })
                add(LocalReplyBody.Command(R.string.local_reply_copy_readable) {
                    if (owner.localActionsAvailable) owner.copy(readable())
                })
                add(LocalReplyBody.Command(R.string.local_reply_copy_source) {
                    if (owner.localActionsAvailable) owner.copy(source)
                })
                add(LocalReplyBody.Command(R.string.local_reply_source) {
                    if (owner.localActionsAvailable) owner.showDetails(context.getString(R.string.local_reply_source),
                        owner.code(ui, source.trimEnd('\n')))
                })
            }
        }
        owner.menu(anchor, commands)
    }

    private fun filter() {
        if (!owner.localActionsAvailable) return
        val input = ui.field().apply {
            setHint(R.string.local_reply_filter)
            filters = arrayOf(InputFilter.LengthFilter(120))
            setText(state.query)
            setSelection(text.length)
        }
        val panel = ui.column().apply {
            setPadding(ui.dp(20), ui.dp(6), ui.dp(20), 0)
            ui.add(this, input)
        }
        owner.dialog(AlertDialog.Builder(context).setTitle(R.string.local_reply_filter).setView(panel)
            .setNegativeButton(android.R.string.cancel, null).setPositiveButton(R.string.local_reply_apply) { _, _ ->
                if (owner.localActionsAvailable) { state.query = input.text.toString(); refresh() }
            })
    }

    private fun showData() {
        if (!owner.localActionsAvailable) return
        val positions = shown.toList()
        val headings = listOf(context.getString(R.string.local_reply_name)) +
            if (scatter) listOf(spec.xLabel) else emptyList()
        val value = spec.yLabel.ifBlank { context.getString(R.string.local_reply_value) } +
            if (spec.unit.isEmpty()) "" else " (${spec.unit})"
        val table = LocalReplyTable(ui, owner, headings + value +
            if (pie) listOf(context.getString(R.string.local_reply_share)) else emptyList(), positions.map { index ->
            val row = spec.rows[index]
            listOf(name(index)) + (if (scatter) listOf(row.x.replyNumber()) else emptyList()) + row.y.replyNumber() +
                if (pie) listOf(spec.share(index)) else emptyList()
        }, color = if (bar || pie) ({ row -> spec.rows[positions[row]].tone.rgb(ui.darkPaper) }) else null,
            select = { row -> pick(positions[row]) },
            selected = { state.selected?.let(positions::indexOf)?.takeIf { it >= 0 } })
        owner.showDetails(context.getString(R.string.local_reply_data), table.fullData())
    }

    private fun save() {
        if (!owner.localActionsAvailable || plot.width < 1 || plot.height < 1) return
        val layers = listOf(plot, readout, legend).filter { it.visibility == View.VISIBLE && it.height > 0 }
        val width = plot.width.toFloat()
        val height = layers.sumOf { it.height }.toFloat()
        val scale = minOf(1f, 2048f / width, 4096f / height, sqrt(4_000_000f / (width * height)))
        var bitmap: Bitmap? = null
        try {
            val image = Bitmap.createBitmap((width * scale).roundToInt().coerceAtLeast(1),
                (height * scale).roundToInt().coerceAtLeast(1), Bitmap.Config.ARGB_8888)
            bitmap = image
            Canvas(image).apply {
                drawColor(ui.paper)
                scale(scale, scale)
                for (view in layers) {
                    view.draw(this)
                    translate(0f, view.height.toFloat())
                }
            }
            owner.deliverChart(image)
            bitmap = null
        } catch (_: IllegalArgumentException) { owner.exportFailed() }
        catch (_: OutOfMemoryError) { owner.exportFailed() }
        finally { bitmap?.recycle() }
    }

    private fun name(index: Int) = spec.rows[index].name.ifBlank {
        context.getString(R.string.local_reply_point_name, index + 1)
    }

    private fun contrastInk(color: Int) = if (android.graphics.Color.luminance(color) > 0.179)
        android.graphics.Color.BLACK else android.graphics.Color.WHITE

    private inner class Plot : View(ui.context) {
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        private val textPaint = TextPaint(Paint.ANTI_ALIAS_FLAG)
        private val plane = RectF()
        private val circle = RectF()
        private val path = Path()
        private var tap: Pair<Float, Float>? = null

        init { isClickable = true; isFocusable = true }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            if (width < ui.dp(68) || height < ui.dp(80)) return
            textPaint.typeface = Typeface.create(Typeface.SANS_SERIF, ui.weight, false)
            textPaint.textSize = ui.pixels(0.75f)
            textPaint.color = ui.ink
            if (pie) drawPie(canvas) else drawCartesian(canvas)
        }

        private fun drawPie(canvas: Canvas) {
            val r = min(width * 0.42f, (height - ui.dp(22)) * 0.48f)
            val cx = width / 2f
            val cy = height / 2f + ui.dp(5)
            circle.set(cx - r, cy - r, cx + r, cy + r)
            paint.style = Paint.Style.FILL
            paint.color = ui.tint(0x18)
            canvas.drawCircle(cx, cy, r, paint)
            for (i in shown) {
                val start = spec.pieStarts[i] * 360.0 - 90.0
                val sweep = (spec.pieStarts[i + 1] - spec.pieStarts[i]) * 360.0
                if (sweep <= 1e-8) continue
                paint.color = spec.rows[i].tone.rgb(ui.darkPaper)
                canvas.drawArc(circle, start.toFloat(), sweep.toFloat(), true, paint)
                if (i == state.selected) {
                    paint.style = Paint.Style.STROKE
                    paint.strokeWidth = ui.dp(2).toFloat()
                    paint.color = ui.ink
                    canvas.drawArc(circle, start.toFloat(), sweep.toFloat(), true, paint)
                    paint.style = Paint.Style.FILL
                }
                if (sweep >= 16 && r >= ui.dp(30)) {
                    val at = Math.toRadians(start + sweep / 2)
                    val x = cx + r * cos(at).toFloat() * 0.68f
                    val y = cy + r * sin(at).toFloat() * 0.68f
                    textPaint.color = contrastInk(spec.rows[i].tone.rgb(ui.darkPaper))
                    label(canvas, (i + 1).toString(), x, y + textPaint.textSize * 0.34f, r * 0.45f, Paint.Align.CENTER)
                }
            }
        }

        private fun drawCartesian(canvas: Canvas) {
            val axis = spec.yRange
            val topText = textPaint.textSize
            val ticks = listOf(axis.lo, axis.lo + (axis.hi - axis.lo) / 2, axis.hi)
            val available = width.toFloat()
            val left = maxOf(ui.dp(30).toFloat(), minOf(available * 0.26f,
                ticks.maxOf { textPaint.measureText(it.tick()) } + ui.dp(8)))
            plane.set(left, maxOf(ui.dp(36).toFloat(), topText * 2), available - ui.dp(7),
                height - maxOf(ui.dp(38).toFloat(), topText * 2.7f))
            if (plane.width() < 2 || plane.height() < 2) return
            val zero = y(0.0).coerceIn(plane.top, plane.bottom)
            val yUnit = spec.yLabel.ifBlank { spec.unit }
            if (yUnit.isNotEmpty()) label(canvas, yUnit, 0f, topText + ui.dp(5), available - ui.dp(56), Paint.Align.LEFT)
            paint.style = Paint.Style.STROKE
            paint.strokeWidth = maxOf(1f, ui.dp(1).toFloat())
            for (value in ticks) {
                val y = y(value)
                paint.color = ui.tint(0x22)
                canvas.drawLine(plane.left, y, plane.right, y, paint)
                label(canvas, value.tick(), plane.left - ui.dp(4), y + topText * 0.36f,
                    plane.left - ui.dp(4), Paint.Align.RIGHT)
            }
            if (axis.lo <= 0 && axis.hi >= 0) {
                paint.color = ui.tint(0x66)
                canvas.drawLine(plane.left, zero, plane.right, zero, paint)
            }
            if (scatter) for (i in 0..2) {
                val fraction = i / 2f
                val value = spec.xRange.lo + (spec.xRange.hi - spec.xRange.lo) * fraction
                val x = if (i == 2) plane.right else plane.left + plane.width() * fraction
                label(canvas, value.tick(), x, plane.bottom + topText * 1.3f, plane.width() * 0.4f,
                    when (i) { 0 -> Paint.Align.LEFT; 2 -> Paint.Align.RIGHT; else -> Paint.Align.CENTER })
            } else {
                val step = if (spec.rows.size <= 4) 1 else (spec.rows.size + 3) / 4
                val slot = plane.width() * step / spec.rows.size
                for (i in shown) if (i % step == 0) {
                    val x = x(i)
                    label(canvas, name(i), x, plane.bottom + topText * 1.3f,
                        min(slot * 0.92f, 2 * min(x, available - x)), Paint.Align.CENTER)
                }
            }
            if (spec.xLabel.isNotEmpty()) label(canvas, spec.xLabel, plane.right,
                height - ui.dp(3).toFloat(), plane.width(), Paint.Align.RIGHT)
            canvas.save()
            canvas.clipRect(plane.left, plane.top - topText, plane.right, plane.bottom + 1f)
            val band = min(plane.width() / spec.rows.size * 0.62f, ui.dp(48).toFloat())
            if (!pie && !scatter && !bar) {
                path.reset()
                var last = -2
                for (i in shown) {
                    if (i == last + 1) path.lineTo(x(i), y(spec.rows[i].y)) else path.moveTo(x(i), y(spec.rows[i].y))
                    last = i
                }
                paint.strokeWidth = ui.dp(2).toFloat()
                paint.color = spec.rows.first().tone.rgb(ui.darkPaper)
                canvas.drawPath(path, paint)
            }
            for (i in shown) {
                val row = spec.rows[i]
                val cx = x(i)
                val cy = y(row.y)
                paint.color = row.tone.rgb(ui.darkPaper)
                paint.style = Paint.Style.FILL
                if (bar) {
                    val minY = min(cy, zero)
                    val maxY = maxOf(minY + 1.5f, maxOf(cy, zero))
                    canvas.drawRoundRect(cx - band / 2, minY, cx + band / 2, maxY,
                        min(ui.dp(3).toFloat(), band / 3), min(ui.dp(3).toFloat(), band / 3), paint)
                    if (i == state.selected) {
                        paint.style = Paint.Style.STROKE
                        paint.strokeWidth = ui.dp(2).toFloat()
                        paint.color = ui.ink
                        canvas.drawRect(cx - band / 2, minY, cx + band / 2, maxY, paint)
                    }
                    if (spec.rows.size <= 5) {
                        val labelY = if (row.y >= 0) cy - ui.dp(4) else cy + topText
                        label(canvas, row.y.replyNumber(), cx, labelY.coerceIn(plane.top - ui.dp(3), plane.bottom),
                            plane.width() / spec.rows.size * 0.94f, Paint.Align.CENTER)
                    }
                } else {
                    if (i == state.selected) {
                        val color = paint.color
                        paint.color = ui.ink
                        canvas.drawCircle(cx, cy, ui.dp(7).toFloat(), paint)
                        paint.color = color
                    }
                    canvas.drawCircle(cx, cy, ui.dp(4).toFloat(), paint)
                }
            }
            canvas.restore()
        }

        private fun label(canvas: Canvas, text: String, x: Float, baseline: Float, max: Float, align: Paint.Align) {
            if (max <= 4f) return
            textPaint.textAlign = align
            val label = TextUtils.ellipsize(text, textPaint, max, TextUtils.TruncateAt.END).toString()
            canvas.drawText(label, x, baseline, textPaint)
        }

        private fun x(index: Int) = plane.left + plane.width() * spec.x(index).toFloat()
        private fun y(value: Double) = plane.bottom - plane.height() * spec.yRange.fraction(value).toFloat()

        private fun Double.tick(): String = if (this == 0.0) "0" else java.math.BigDecimal.valueOf(this)
            .round(java.math.MathContext(4)).stripTrailingZeros().toString()

        override fun onTouchEvent(event: MotionEvent): Boolean {
            if (event.actionMasked == MotionEvent.ACTION_UP) tap = event.x to event.y
            if (event.actionMasked == MotionEvent.ACTION_CANCEL) tap = null
            return super.onTouchEvent(event)
        }

        override fun performClick(): Boolean {
            val handled = super.performClick()
            val pointer = tap.also { tap = null }
            if (pointer == null) {
                if (committed) pick(shown.firstOrNull())
                return handled || committed
            }
            val (x, y) = pointer
            val at = when {
                pie -> {
                    val px = x - circle.centerX()
                    val py = y - circle.centerY()
                    if (hypot(px, py) > circle.width() / 2) null else {
                        val turn = (atan2(py, px).toDouble() / (2 * Math.PI) + 1.25) % 1.0
                        shown.firstOrNull { turn >= spec.pieStarts[it] && turn < spec.pieStarts[it + 1] }
                    }
                }
                !plane.contains(x, y) -> null
                bar -> shown.firstOrNull { abs(x - x(it)) <= plane.width() / spec.rows.size * 0.5f }
                else -> shown.minByOrNull { hypot(x - x(it), y - y(spec.rows[it].y)) }?.takeIf {
                    hypot(x - x(it), y - y(spec.rows[it].y)) < ui.dp(24)
                }
            }
            if (at != null) pick(at)
            return handled || at != null
        }

        override fun onKeyUp(keyCode: Int, event: KeyEvent): Boolean {
            if (committed && shown.isNotEmpty() && owner.localActionsAvailable) {
                val at = shown.indexOf(state.selected)
                val target = when (keyCode) {
                    KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_DPAD_UP -> if (at <= 0) shown.lastIndex else at - 1
                    KeyEvent.KEYCODE_DPAD_RIGHT, KeyEvent.KEYCODE_DPAD_DOWN -> (at + 1) % shown.size
                    KeyEvent.KEYCODE_MOVE_HOME -> 0
                    KeyEvent.KEYCODE_MOVE_END -> shown.lastIndex
                    else -> null
                }
                if (target != null) { state.selected = shown[target]; refresh(); return true }
            }
            return super.onKeyUp(keyCode, event)
        }
    }
}
