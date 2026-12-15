package com.yichen.android

import android.animation.ValueAnimator
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.text.TextPaint
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.animation.LinearInterpolator
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.SeekBar
import com.yichen.android.LocalReplyAdvanced.Model
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.roundToInt
import kotlin.math.roundToLong
import kotlin.math.sin
import kotlin.math.sqrt

internal class LocalReplyAdvancedView(private val ui: LocalReplyUi, private val owner: LocalReplyBody,
    private val model: Model, private val source: String, private val index: Int,
    private val enlarged: Boolean = false) : LinearLayout(ui.context) {
    private val gates = mutableListOf<(Boolean) -> Unit>()
    private var interactive = false
    private var animator: ValueAnimator? = null

    init {
        orientation = VERTICAL
        ui.add(this, when (model) {
            is LocalReplyAdvanced.Tree -> ui.text(model.summary(), selectable = true)
            is LocalReplyAdvanced.Graph -> graph(model)
            is LocalReplyAdvanced.Function -> function(model)
            is LocalReplyAdvanced.Drawing -> drawing(model)
            is LocalReplyAdvanced.Experiment -> experiment(model)
        })
        if (model is LocalReplyAdvanced.Tree || model is LocalReplyAdvanced.Experiment)
            ui.contextControl(this) { anchor -> actions(anchor, null) }
    }

    fun setCommitted(value: Boolean) {
        if (interactive == value) return
        interactive = value
        if (!value) animator?.cancel()
        gates.forEach { it(value) }
    }

    private fun gate(apply: (Boolean) -> Unit) { gates.add(apply); apply(interactive) }

    override fun onDetachedFromWindow() {
        animator?.cancel()
        animator = null
        super.onDetachedFromWindow()
    }

    override fun onVisibilityAggregated(isVisible: Boolean) {
        super.onVisibilityAggregated(isVisible)
        if (!isVisible) animator?.cancel()
    }

    private fun label(): String = model.title.ifBlank {
        context.getString(when (model) {
            is LocalReplyAdvanced.Graph, is LocalReplyAdvanced.Tree -> R.string.local_reply_graph
            is LocalReplyAdvanced.Function -> R.string.local_reply_function
            is LocalReplyAdvanced.Drawing -> R.string.local_reply_drawing
            is LocalReplyAdvanced.Experiment -> R.string.local_reply_actions
        })
    }

    private fun actions(anchor: View, picture: View?): Boolean = owner.menu(anchor, buildList {
        if (!enlarged && picture != null) add(LocalReplyBody.Command(R.string.local_reply_zoom) {
            val full = LocalReplyAdvancedView(ui, owner, model, source, index, enlarged = true)
            full.setCommitted(interactive)
            owner.showDetails(label(), full)
        })
        if (interactive && owner.localActionsAvailable) {
            if (picture != null && owner.onSaveChart != null)
                add(LocalReplyBody.Command(R.string.local_reply_save_chart) { save(picture) })
            val summary = model.summary().ifBlank { label() }
            if (owner.onFollowUp != null) add(LocalReplyBody.Command(R.string.local_reply_follow_up) {
                owner.followUp(index, summary)
            })
            add(LocalReplyBody.Command(R.string.local_reply_copy_readable) {
                if (owner.localActionsAvailable) owner.copy(summary)
            })
            add(LocalReplyBody.Command(R.string.local_reply_copy_source) {
                if (owner.localActionsAvailable) owner.copy(source)
            })
            add(LocalReplyBody.Command(R.string.local_reply_source) {
                if (owner.localActionsAvailable) owner.showDetails(context.getString(R.string.local_reply_source),
                    owner.code(ui, source.trimEnd('\n')))
            })
        }
    })

    private fun frame(view: View, height: Int, capture: View = view): View = FrameLayout(context).apply {
        val viewportWidth = if (view is HorizontalScrollView) LayoutParams.WRAP_CONTENT else LayoutParams.MATCH_PARENT
        addView(view, FrameLayout.LayoutParams(viewportWidth, height))
        val more = ui.icon(R.drawable.ic_ui_more_vertical, R.string.local_reply_actions) { actions(it, capture) }
        addView(more, FrameLayout.LayoutParams(ui.dp(48), ui.dp(48), Gravity.END or Gravity.TOP))
        if (enlarged) gate { more.visibility = if (it) View.VISIBLE else View.GONE }
        ui.contextControl(view) { actions(it, capture) }
    }

    private fun save(view: View) {
        if (!owner.localActionsAvailable || view.width <= 0 || view.height <= 0) return
        val w = view.width.toFloat()
        val h = view.height.toFloat()
        val scale = minOf(1f, 2048 / w, 4096 / h, sqrt(4_000_000f / (w * h)))
        var pending: Bitmap? = null
        try {
            val result = Bitmap.createBitmap((w * scale).roundToInt().coerceAtLeast(1),
                (h * scale).roundToInt().coerceAtLeast(1), Bitmap.Config.ARGB_8888)
            pending = result
            Canvas(result).apply { drawColor(ui.paper); scale(scale, scale); view.draw(this) }
            owner.deliverChart(result)
            pending = null
        } catch (_: IllegalArgumentException) { owner.exportFailed() }
        catch (_: OutOfMemoryError) { owner.exportFailed() }
        finally { pending?.recycle() }
    }

    private fun graph(model: LocalReplyAdvanced.Graph): View = ui.column().apply {
        val count = model.names.size
        val incoming = IntArray(count)
        val rank = IntArray(count)
        model.edges.forEach { incoming[it.to]++ }
        val visited = incoming.indices.filter { incoming[it] == 0 }.toMutableList()
        var head = 0
        while (head < visited.size) {
            val next = visited[head++]
            for (edge in model.edges) if (edge.from == next) {
                rank[edge.to] = maxOf(rank[edge.to], rank[next] + 1)
                if (--incoming[edge.to] == 0) visited.add(edge.to)
            }
        }
        val layered = model.directed && visited.size == count
        val placements = Array(count) { 0f to 0f }
        val extent: Pair<Int, Int>
        if (layered) {
            val groups = (0..rank.max()).map { level -> rank.indices.filter { rank[it] == level } }
            val columns = groups.maxOf { it.size }
            extent = maxOf(248, columns * 126) to (groups.size * 88 + 40)
            groups.forEachIndexed { y, nodes ->
                nodes.forEachIndexed { x, node ->
                    placements[node] = (extent.first / 2f + (x - (nodes.size - 1) / 2f) * 126) to (64f + y * 88)
                }
            }
        } else {
            val radius = if (count < 2) 0 else maxOf(64.0, 55 * count / PI).toInt()
            extent = (2 * radius + 140) to (2 * radius + 100)
            for (i in 0 until count) {
                val angle = PI * (2.0 * i / count - 0.5)
                placements[i] = (extent.first / 2f + radius * cos(angle).toFloat()) to
                    (extent.second / 2f + radius * sin(angle).toFloat())
            }
        }
        val view = painting(label()) { canvas, brush, _, _ ->
            val unit = resources.displayMetrics.density
            canvas.save()
            canvas.scale(unit, unit)
            for (edge in model.edges) {
                val (fx, fy) = placements[edge.from]
                val (tx, ty) = placements[edge.to]
                brush.color = ui.tint(0x9a)
                brush.strokeWidth = 1.5f
                if (edge.from == edge.to) {
                    brush.style = Paint.Style.STROKE
                    canvas.drawCircle(fx - 22, fy - 20, 17f, brush)
                    brush.style = Paint.Style.FILL
                } else {
                    val dx = tx - fx
                    val dy = ty - fy
                    val boundary = maxOf(kotlin.math.abs(dx) / 50, kotlin.math.abs(dy) / 19).coerceAtLeast(1f)
                    val a = tx - dx / boundary
                    val b = ty - dy / boundary
                    canvas.drawLine(fx, fy, a, b, brush)
                    if (model.directed) {
                        val length = hypot(dx, dy).coerceAtLeast(1f)
                        val vx = dx / length
                        val vy = dy / length
                        val arrow = Path().apply {
                            moveTo(a, b)
                            lineTo(a - vx * 10 - vy * 4, b - vy * 10 + vx * 4)
                            lineTo(a - vx * 10 + vy * 4, b - vy * 10 - vx * 4)
                            close()
                        }
                        canvas.drawPath(arrow, brush)
                    }
                }
            }
            brush.textSize = ui.pixels(0.82f) / unit
            brush.textAlign = Paint.Align.CENTER
            for (i in placements.indices) {
                val (x, y) = placements[i]
                brush.color = ui.paper
                canvas.drawRoundRect(x - 50, y - 18, x + 50, y + 18, 5f, 5f, brush)
                brush.color = ui.tint(0x88)
                brush.strokeWidth = 1f
                brush.style = Paint.Style.STROKE
                canvas.drawRoundRect(x - 50, y - 18, x + 50, y + 18, 5f, 5f, brush)
                brush.style = Paint.Style.FILL
                brush.color = ui.ink
                val label = TextUtils.ellipsize(model.names[i], brush, 90f, TextUtils.TruncateAt.END).toString()
                canvas.drawText(label, x, y + brush.textSize * 0.34f, brush)
            }
            canvas.restore()
        }
        // HorizontalScrollView measures width with UNSPECIFIED; a plain View needs an intrinsic width.
        view.minimumWidth = ui.dp(extent.first)
        val graphHeight = ui.dp(extent.second)
        val scroll = HorizontalScrollView(context).apply {
            addView(view, ViewGroup.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, graphHeight))
        }
        ui.add(this, frame(scroll, graphHeight, view))
        ui.add(this, ui.text(model.summary(), scale = 0.87f, selectable = true), 4)
    }

    private fun function(model: LocalReplyAdvanced.Function): View = ui.column().apply {
        ui.add(this, ui.text(model.summary(), strong = true, selectable = true))
        var x = if (0.0 in model.x.lo..model.x.hi) 0.0 else model.x.lo + (model.x.hi - model.x.lo) / 2
        val status = ui.text(scale = 0.9f, selectable = true).apply {
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        val view = painting(context.getString(R.string.local_reply_function)) { canvas, brush, width, height ->
            val area = RectF(ui.dp(10).toFloat(), ui.dp(33).toFloat(),
                width - ui.dp(10).toFloat(), height - ui.dp(30).toFloat())
            if (area.width() <= 0 || area.height() <= 0) return@painting
            fun px(n: Double) = area.left + area.width() * model.x.fraction(n).toFloat()
            fun py(n: Double) = area.bottom - area.height() * model.y.fraction(n).toFloat()
            brush.color = ui.tint(0x34)
            brush.style = Paint.Style.STROKE
            canvas.drawRect(area, brush)
            if (0.0 in model.x.lo..model.x.hi) canvas.drawLine(px(0.0), area.top, px(0.0), area.bottom, brush)
            if (0.0 in model.y.lo..model.y.hi) canvas.drawLine(area.left, py(0.0), area.right, py(0.0), brush)
            brush.color = ui.action
            brush.strokeWidth = ui.dp(2).toFloat()
            for (segment in model.spans) {
                val (a, b) = segment.first()
                if (segment.size == 1) canvas.drawCircle(px(a), py(b), brush.strokeWidth, brush)
                else canvas.drawPath(Path().apply {
                    moveTo(px(a), py(b))
                    for (i in 1 until segment.size) lineTo(px(segment[i].first), py(segment[i].second))
                }, brush)
            }
            brush.strokeWidth = 1f
            brush.color = ui.tint(0x80)
            canvas.drawLine(px(x), area.top, px(x), area.bottom, brush)
            brush.style = Paint.Style.FILL
            val y = model.at(x)
            if (y != null && y in model.y.lo..model.y.hi) {
                brush.color = ui.action; canvas.drawCircle(px(x), py(y), ui.dp(4).toFloat(), brush)
            }
            brush.color = ui.ink
            brush.textSize = ui.pixels(0.74f)
            val yLimits = "y: ${model.y.lo.replyNumber()} .. ${model.y.hi.replyNumber()}"
            val xLimits = "x: ${model.x.lo.replyNumber()} .. ${model.x.hi.replyNumber()}"
            canvas.drawText(TextUtils.ellipsize(yLimits, brush, (area.width() - ui.dp(45)).coerceAtLeast(1f),
                TextUtils.TruncateAt.END).toString(), area.left, area.top - ui.dp(7), brush)
            canvas.drawText(TextUtils.ellipsize(xLimits, brush, area.width(), TextUtils.TruncateAt.END).toString(),
                area.left, area.bottom + brush.textSize * 1.25f, brush)
        }
        fun refresh() {
            val y = model.at(x)
            val value = y?.replyNumber() ?: context.getString(R.string.local_reply_undefined)
            status.text = "x = ${x.replyNumber()}; y = $value" +
                if (y != null && y !in model.y.lo..model.y.hi)
                    " (${context.getString(R.string.local_reply_sample_outside)})" else ""
            view.invalidate()
        }
        val slider = slider(context.getString(R.string.local_reply_sample), 256,
            (model.x.fraction(x) * 256).roundToInt()) { position ->
            x = model.x.lo + (model.x.hi - model.x.lo) * (position / 256.0)
            refresh()
        }
        ui.add(this, frame(view, ui.dp(if (enlarged) 315 else 220)))
        if (model.spans.isEmpty()) ui.add(this, ui.text(context.getString(R.string.local_reply_no_samples), scale = 0.9f))
        ui.add(this, slider)
        ui.add(this, status)
        gate { slider.visibility = if (it) View.VISIBLE else View.GONE }
        refresh()
    }

    private fun slider(label: String, limit: Int, initial: Int, changed: (Int) -> Unit) = SeekBar(context).apply {
        minHeight = ui.dp(48)
        contentDescription = label
        max = limit
        progress = initial
        progressTintList = android.content.res.ColorStateList.valueOf(ui.action)
        thumbTintList = android.content.res.ColorStateList.valueOf(ui.action)
        setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onStartTrackingTouch(seekBar: SeekBar) = Unit
            override fun onStopTrackingTouch(seekBar: SeekBar) = Unit
            override fun onProgressChanged(seekBar: SeekBar, progress: Int, fromUser: Boolean) = changed(progress)
        })
    }

    private fun drawing(model: LocalReplyAdvanced.Drawing): View = ui.column().apply {
        var elapsed = 0
        val picture = painting(label()) { canvas, brush, w, height ->
            val h = height - ui.dp(8).toFloat()
            val scale = minOf(w / model.width, h / model.height)
            if (scale <= 0) return@painting
            canvas.save()
            canvas.translate((w - model.width * scale) / 2, (h - model.height * scale) / 2)
            canvas.scale(scale, scale)
            canvas.clipRect(0f, 0f, model.width, model.height)
            for (element in model.shapes) shape(canvas, brush, element, elapsed.toFloat() / model.duration)
            canvas.restore()
        }
        ui.add(this, frame(picture, ui.dp(if (enlarged) 320 else 225)))
        if (model.summary().isNotBlank()) ui.add(this, ui.text(model.summary(), scale = 0.87f, selectable = true))
        if (!model.animated) return@apply
        val position = slider(context.getString(R.string.local_reply_progress), model.duration, 0) {
            elapsed = it; picture.invalidate()
        }
        val play = ui.command(R.string.local_reply_play) {}
        val reset = ui.icon(R.drawable.ic_ui_refresh, R.string.local_reply_reset) {
            animator?.cancel(); animator = null; position.progress = 0; play.setText(R.string.local_reply_play)
        }
        play.setOnClickListener {
            if (!interactive || !owner.localActionsAvailable) return@setOnClickListener
            val current = animator
            if (current?.isRunning == true) {
                current.cancel()
                animator = null
                play.setText(R.string.local_reply_play)
            } else {
                if (elapsed >= model.duration) position.progress = 0
                play.setText(R.string.local_reply_pause)
                animator = ValueAnimator.ofInt(elapsed, model.duration).apply {
                    duration = (model.duration - elapsed).toLong()
                    interpolator = LinearInterpolator()
                    addListener(object : android.animation.AnimatorListenerAdapter() {
                        override fun onAnimationCancel(animation: android.animation.Animator) {
                            play.setText(R.string.local_reply_play)
                        }
                    })
                    addUpdateListener { tick ->
                        position.progress = tick.animatedValue as Int
                        if (position.progress >= model.duration) play.setText(R.string.local_reply_play)
                    }
                    start()
                }
            }
        }
        ui.add(this, position)
        val buttons = ui.row().apply {
            addView(play, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT))
            addView(reset, LayoutParams(ui.dp(48), ui.dp(48)))
        }
        ui.add(this, buttons)
        gate { enabled ->
            position.visibility = if (enabled) View.VISIBLE else View.GONE
            buttons.visibility = if (enabled) View.VISIBLE else View.GONE
        }
    }

    private fun shape(canvas: Canvas, brush: TextPaint, shape: LocalReplyAdvanced.Graphic, fraction: Float) {
        val p = shape.coordinates
        canvas.save()
        var alpha = shape.opacity
        shape.move?.let { move ->
            val position = ((fraction - move.start) / (move.end - move.start)).coerceIn(0f, 1f)
            canvas.translate(move.dx * position, move.dy * position)
            canvas.rotate(move.rotate * position, move.origin.first, move.origin.second)
            move.opacity?.let { alpha *= 1 + (it - 1) * position }
        }
        val path = if (shape.kind in setOf("polygon", "polyline", "path")) Path().apply {
            if (shape.kind == "path") for (step in shape.steps) {
                val s = step.points
                when (step.command) {
                    "M" -> moveTo(s[0], s[1]); "L" -> lineTo(s[0], s[1]); "Q" -> quadTo(s[0], s[1], s[2], s[3])
                    "C" -> cubicTo(s[0], s[1], s[2], s[3], s[4], s[5]); "Z" -> close()
                }
            } else {
                moveTo(p[0], p[1])
                for (i in 2 until p.size step 2) lineTo(p[i], p[i + 1])
                if (shape.kind == "polygon") close()
            }
        } else null
        fun draw(paint: String, style: Paint.Style) {
            if (paint == "none") return
            brush.color = drawingColor(paint)
            brush.alpha = (Color.alpha(brush.color) * alpha).roundToInt()
            brush.style = style
            brush.strokeWidth = shape.strokeWidth
            when (shape.kind) {
                "line" -> if (style == Paint.Style.STROKE) canvas.drawLine(p[0], p[1], p[2], p[3], brush)
                "rect" -> canvas.drawRoundRect(p[0], p[1], p[0] + p[2], p[1] + p[3], p[4], p[4], brush)
                "circle" -> canvas.drawCircle(p[0], p[1], p[2], brush)
                "ellipse" -> canvas.drawOval(p[0] - p[2], p[1] - p[3], p[0] + p[2], p[1] + p[3], brush)
                "text" -> {
                    brush.textSize = p[2]
                    brush.textAlign = when (shape.textAnchor) {
                        "middle" -> Paint.Align.CENTER; "end" -> Paint.Align.RIGHT; else -> Paint.Align.LEFT
                    }
                    canvas.drawText(shape.caption, p[0], p[1], brush)
                }
                else -> if (path != null) canvas.drawPath(path, brush)
            }
        }
        draw(shape.fill, Paint.Style.FILL)
        if (shape.strokeWidth > 0) draw(shape.stroke, Paint.Style.STROKE)
        canvas.restore()
    }

    private fun drawingColor(color: String): Int = when (color) {
        "accent" -> ui.action; "ink" -> ui.ink; "muted" -> ui.tint(0xb0)
        "white" -> Color.WHITE; "black" -> Color.BLACK
        "blue" -> 0xff4c80b9.toInt(); "teal" -> 0xff26847c.toInt(); "orange" -> 0xffb06540.toInt()
        "rose" -> 0xffb35776.toInt(); "green" -> 0xff59805a.toInt(); "red" -> 0xffba554e.toInt()
        "yellow" -> 0xffad8b39.toInt()
        else -> Color.parseColor(if (color.length == 4) "#" + color.drop(1).flatMap { listOf(it, it) }.joinToString("")
            else color)
    }

    private fun experiment(model: LocalReplyAdvanced.Experiment): View = ui.column().apply {
        val current = model.sliders.associate { it.id to it.field.initial }.toMutableMap()
        val outputs = mutableListOf<() -> Unit>()
        val controls = mutableListOf<Pair<SeekBar, Int>>()
        for (item in model.sliders) {
            val steps = (item.field.max - item.field.min) / item.step
            val count = minOf(steps, 4096L).toInt()
            val initial = ((item.field.initial - item.field.min).toDouble() / (item.field.max - item.field.min) * count)
                .roundToInt()
            val value = ui.text(item.field.name + ": " + LocalReplyExpression.fixedText(item.field.initial))
            ui.add(this, value, 4)
            val control = slider(item.field.name, count, initial) { index ->
                val fixed = item.field.min + (index.toDouble() * steps / count).roundToLong() * item.step
                current[item.id] = fixed
                value.text = item.field.name + ": " + LocalReplyExpression.fixedText(fixed)
                outputs.forEach { it() }
            }
            controls.add(control to initial)
            ui.add(this, control)
            gate { control.visibility = if (it) View.VISIBLE else View.GONE }
        }
        fun evaluate(formula: LocalReplyAdvanced.Formula): Double? =
            formula.evaluate(current.mapValues { it.value / 1_000_000.0 }).takeIf(Double::isFinite)
        fun format(value: Double?) = value?.replyNumber() ?: context.getString(R.string.local_reply_undefined)
        for (target in model.views) when (target) {
            is LocalReplyAdvanced.Output.Number -> {
                val output = ui.text(strong = true).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
                val update = {
                    val value = evaluate(target.expression)
                    output.text = target.label + ": " + format(value) + if (value == null || target.unit.isBlank()) ""
                        else " " + target.unit
                }
                ui.add(this, output, 4)
                outputs.add(update)
            }
            is LocalReplyAdvanced.Output.Dots -> {
                val info = ui.text(scale = 0.9f)
                var rowGap: Double? = null
                var columnGap: Double? = null
                val plane = painting("") { canvas, brush, width, height ->
                    val dy = rowGap?.takeIf { it in 8.0..64.0 }?.toFloat() ?: return@painting
                    val dx = columnGap?.takeIf { it in 8.0..64.0 }?.toFloat() ?: return@painting
                    val workW = (target.columns - 1) * dx
                    val workH = (target.rows - 1) * dy
                    val fit = minOf(resources.displayMetrics.density,
                        (width - ui.dp(16)) / (workW + 10), (height - ui.dp(12)) / (workH + 10))
                    if (fit <= 0) return@painting
                    brush.color = ui.action
                    val x = (width - workW * fit) / 2
                    val y = (height - workH * fit) / 2
                    for (r in 0 until target.rows) for (c in 0 until target.columns)
                        canvas.drawCircle(x + c * dx * fit, y + r * dy * fit, 3 * fit, brush)
                }
                val update = {
                    rowGap = evaluate(target.rowGap)
                    columnGap = evaluate(target.columnGap)
                    info.text = context.getString(R.string.local_reply_dot_values, target.rows, target.columns,
                        format(rowGap), format(columnGap))
                    plane.invalidate()
                }
                addView(plane, LayoutParams(LayoutParams.MATCH_PARENT, ui.dp(124)))
                ui.add(this, info)
                outputs.add(update)
            }
        }
        val reset = ui.icon(R.drawable.ic_ui_refresh, R.string.local_reply_reset) {
            controls.forEach { (seek, initial) -> seek.progress = initial }
            for (slider in model.sliders) current[slider.id] = slider.field.initial
            outputs.forEach { it() }
        }
        addView(reset, LayoutParams(ui.dp(48), ui.dp(48)))
        gate { reset.visibility = if (it) View.VISIBLE else View.GONE }
        outputs.forEach { it() }
    }

    private fun painting(label: String, paint: (Canvas, TextPaint, Float, Float) -> Unit) = object : View(ui.context) {
        private val brush = TextPaint(Paint.ANTI_ALIAS_FLAG)
        init {
            contentDescription = label.takeIf(String::isNotEmpty)
            if (label.isEmpty()) importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            brush.reset()
            brush.isAntiAlias = true
            // Canvas can be translated by the host or scaled for export; render in this View's coordinates.
            val count = canvas.save()
            canvas.clipRect(0, 0, width, height)
            paint(canvas, brush, width.toFloat(), height.toFloat())
            canvas.restoreToCount(count)
        }
    }
}
