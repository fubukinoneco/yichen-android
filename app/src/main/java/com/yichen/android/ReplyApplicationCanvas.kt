package com.yichen.android

import android.content.Context
import android.graphics.BlendMode
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.view.MotionEvent
import android.view.View
import kotlin.math.PI
import kotlin.math.roundToInt

internal class ReplyApplicationCanvas(context: Context, private val emit: (ReplyApplicationEvent) -> Unit) :
    View(context) {
    private var planeW = 300
    private var planeH = 150
    private var nodeId = 0L
    private var drawing = emptyList<ReplyApplicationDraw>()
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val path = Path()
    private val rect = RectF()
    private var pressX = 0f
    private var pressY = 0f

    init { isClickable = true; importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_YES }

    fun bind(node: ReplyApplicationNode.Element) {
        val w = node.attrs.getValue("width").toInt()
        val h = node.attrs.getValue("height").toInt()
        if (w != planeW || h != planeH) {
            planeW = w
            planeH = h
            requestLayout()
        }
        nodeId = node.id
        contentDescription = node.attrs["aria-label"] ?: "\u7ed8\u56fe"
        val next = node.canvas.orEmpty()
        if (next != drawing) { drawing = next; invalidate() }
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val width = resolveSize((planeW * resources.displayMetrics.density).roundToInt(), widthMeasureSpec)
        val height = (width.toDouble() * planeH / planeW).roundToInt()
            .coerceAtMost((540 * resources.displayMetrics.density).roundToInt())
        setMeasuredDimension(width, resolveSize(height, heightMeasureSpec))
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (!isEnabled || width <= 0 || height <= 0) return false
        val x = event.x * planeW / width
        val y = event.y * planeH / height
        fun send(type: String, buttons: Int) = emit(ReplyApplicationEvent(nodeId, type, x = x, y = y, buttons = buttons))
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> { pressX = event.x; pressY = event.y; send("pointerdown", 1); send("mousedown", 1) }
            MotionEvent.ACTION_MOVE -> send("pointermove", 1)
            MotionEvent.ACTION_UP -> {
                send("pointerup", 0)
                send("mouseup", 0)
                if (kotlin.math.hypot(event.x - pressX, event.y - pressY) <= resources.displayMetrics.density * 16) {
                    send("click", 0)
                    super.performClick()
                }
            }
            MotionEvent.ACTION_CANCEL -> send("pointercancel", 0)
            else -> return false
        }
        return true
    }

    override fun performClick(): Boolean {
        emit(ReplyApplicationEvent(nodeId, "click", x = planeW / 2f, y = planeH / 2f, buttons = 0))
        return super.performClick()
    }

    private data class Style(
        val fill: Int = Color.BLACK, val stroke: Int = Color.BLACK, val opacity: Float = 1f,
        val strokeWidth: Float = 1f, val font: Float = 10f, val align: Paint.Align = Paint.Align.LEFT,
        val cap: Paint.Cap = Paint.Cap.BUTT, val join: Paint.Join = Paint.Join.MITER,
        val miter: Float = 10f,
        val blend: BlendMode = BlendMode.SRC_OVER,
    )

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (width <= 0 || height <= 0 || drawing.isEmpty()) return
        val saved = canvas.saveLayer(0f, 0f, width.toFloat(), height.toFloat(), null)
        canvas.clipRect(0, 0, width, height)
        canvas.scale(width.toFloat() / planeW, height.toFloat() / planeH)
        var state = Style()
        var transform = Matrix()
        val stack = ArrayDeque<Pair<Style, Matrix>>()
        path.reset()
        fun style(stroke: Boolean) = paint.apply {
            style = if (stroke) Paint.Style.STROKE else Paint.Style.FILL
            color = if (stroke) state.stroke else state.fill
            alpha = (Color.alpha(color) * state.opacity).roundToInt()
            strokeWidth = state.strokeWidth
            strokeCap = state.cap
            strokeJoin = state.join
            strokeMiter = state.miter
            textSize = state.font
            textAlign = state.align
            blendMode = state.blend
        }
        fun transformed(draw: () -> Unit) {
            val restore = canvas.save()
            canvas.concat(transform)
            draw()
            canvas.restoreToCount(restore)
        }
        fun points(first: Float, second: Float) = floatArrayOf(first, second).apply { transform.mapPoints(this) }
        for (command in drawing) {
            fun n(index: Int) = command.number(index)
            when (command.op) {
                "set" -> state = configure(state, command)
                "save" -> if (stack.size < 32) { canvas.save(); stack.addLast(state to Matrix(transform)) }
                "restore" -> if (stack.isNotEmpty()) {
                    val restored = stack.removeLast()
                    state = restored.first
                    transform = restored.second
                    canvas.restore()
                }
                "translate" -> transform.preTranslate(n(0), n(1))
                "scale" -> transform.preScale(n(0).coerceIn(-32f, 32f), n(1).coerceIn(-32f, 32f))
                "rotate" -> transform.preRotate(degrees(n(0)))
                "setTransform" -> transform.setValues(floatArrayOf(n(0), n(2), n(4), n(1), n(3), n(5), 0f, 0f, 1f))
                "resetTransform" -> transform.reset()
                "beginPath" -> path.reset()
                "closePath" -> path.close()
                "moveTo", "lineTo" -> {
                    val p = points(n(0), n(1))
                    if (command.op == "moveTo" || path.isEmpty) path.moveTo(p[0], p[1]) else path.lineTo(p[0], p[1])
                }
                "quadraticCurveTo", "bezierCurveTo" -> {
                    val a = points(n(0), n(1))
                    val b = points(n(2), n(3))
                    if (path.isEmpty) path.moveTo(a[0], a[1])
                    if (command.op == "quadraticCurveTo") path.quadTo(a[0], a[1], b[0], b[1])
                    else {
                        val c = points(n(4), n(5))
                        path.cubicTo(a[0], a[1], b[0], b[1], c[0], c[1])
                    }
                }
                "rect", "roundRect" -> {
                    rect.set(n(0), n(1), n(0) + n(2), n(1) + n(3))
                    rect.sort()
                    val sub = Path()
                    val corner = if (command.args.size == 5) n(4) else 0f
                    sub.addRoundRect(rect, corner, corner, Path.Direction.CW)
                    path.addPath(sub, transform)
                }
                "arc", "ellipse" -> {
                    val isArc = command.op == "arc"
                    val ry = if (isArc) n(2) else n(3)
                    rect.set(n(0) - n(2), n(1) - ry, n(0) + n(2), n(1) + ry)
                    val start = degrees(n(if (isArc) 3 else 5))
                    val end = degrees(n(if (isArc) 4 else 6))
                    val backwards = command.args.lastOrNull() == true
                    val raw = end - start
                    val sweep = if (backwards) {
                        if (raw <= -360) -360f else -(((start - end) % 360 + 360) % 360)
                    } else {
                        if (raw >= 360) 360f else ((raw % 360 + 360) % 360)
                    }
                    val relative = Path().apply { addArc(rect, start % 360, sweep) }
                    val at = Matrix(transform)
                    if (!isArc) at.preRotate(degrees(n(4)), n(0), n(1))
                    path.addPath(relative, at)
                }
                "arcTo" -> {
                    val p = points(n(0), n(1))
                    if (path.isEmpty) path.moveTo(p[0], p[1]) else path.lineTo(p[0], p[1])
                }
                "fill", "clip" -> {
                    path.fillType = if (command.args.firstOrNull() == "evenodd") Path.FillType.EVEN_ODD else Path.FillType.WINDING
                    if (command.op == "fill") canvas.drawPath(path, style(false)) else canvas.clipPath(path)
                }
                "stroke" -> canvas.drawPath(path, style(true))
                "fillRect", "strokeRect", "clearRect" -> {
                    rect.set(n(0), n(1), n(0) + n(2), n(1) + n(3))
                    rect.sort()
                    transformed {
                        val brush = style(command.op == "strokeRect")
                        if (command.op == "clearRect") brush.blendMode = BlendMode.CLEAR
                        canvas.drawRect(rect, brush)
                    }
                }
                "fillText", "strokeText" -> transformed {
                    val brush = style(command.op == "strokeText")
                    if (command.args.size == 4) {
                        val size = brush.measureText(command.text(0))
                        if (size > n(3) && n(3) > 0) {
                            brush.textScaleX = n(3) / size
                        }
                    }
                    canvas.drawText(command.text(0), n(1), n(2), brush)
                    brush.textScaleX = 1f
                }
            }
            // Prevent a run of individually finite operations producing an unbounded native matrix.
            transform.getValues(matrixBuffer)
            if (matrixBuffer.any { !it.isFinite() } || matrixBuffer.take(6).any { kotlin.math.abs(it) > 8192 })
                transform.reset()
        }
        canvas.restoreToCount(saved)
    }

    private val matrixBuffer = FloatArray(9)
    private fun degrees(radians: Float) = (radians * (180 / PI)).toFloat()

    private fun configure(state: Style, command: ReplyApplicationDraw): Style = when (command.text(0)) {
        "fillStyle" -> replyApplicationColor(command.text(1))?.let { state.copy(fill = it) } ?: state
        "strokeStyle" -> replyApplicationColor(command.text(1))?.let { state.copy(stroke = it) } ?: state
        "lineWidth" -> state.copy(strokeWidth = command.number(1).coerceIn(0.05f, 256f))
        "globalAlpha" -> state.copy(opacity = command.number(1).coerceIn(0f, 1f))
        "miterLimit" -> state.copy(miter = command.number(1).coerceIn(1f, 128f))
        "font" -> fontSize.find(command.text(1))?.groupValues?.get(1)?.toFloatOrNull()
            ?.let { state.copy(font = it.coerceIn(6f, 96f)) } ?: state
        "lineCap" -> state.copy(cap = when (command.text(1)) {
            "round" -> Paint.Cap.ROUND; "square" -> Paint.Cap.SQUARE; else -> Paint.Cap.BUTT
        })
        "lineJoin" -> state.copy(join = when (command.text(1)) {
            "round" -> Paint.Join.ROUND; "bevel" -> Paint.Join.BEVEL; else -> Paint.Join.MITER
        })
        "textAlign" -> state.copy(align = when (command.text(1)) {
            "center" -> Paint.Align.CENTER; "right", "end" -> Paint.Align.RIGHT; else -> Paint.Align.LEFT
        })
        "globalCompositeOperation" -> state.copy(blend = when (command.text(1)) {
            "destination-out" -> BlendMode.DST_OUT
            "copy" -> BlendMode.SRC
            else -> BlendMode.SRC_OVER
        })
        else -> state
    }

    companion object {
        private val fontSize = Regex("(?:^|\\s)([0-9]{1,3}(?:\\.[0-9]{1,2})?)px(?:\\s|$)")
    }
}

internal fun replyApplicationColor(raw: String): Int? {
    val value = raw.trim().lowercase()
    if (value.length > 64) return null
    if (value == "transparent") return Color.TRANSPARENT
    val rgb = if (value.startsWith("rgb")) {
        val rgba = value.startsWith("rgba(")
        if ((!rgba && !value.startsWith("rgb(")) || !value.endsWith(')')) return null
        val components = value.substring(if (rgba) 5 else 4, value.length - 1).split(',').map(String::trim)
        if (components.size != (if (rgba) 4 else 3)) return null
        val r = components[0].toIntOrNull()?.takeIf { it in 0..255 } ?: return null
        val g = components[1].toIntOrNull()?.takeIf { it in 0..255 } ?: return null
        val b = components[2].toIntOrNull()?.takeIf { it in 0..255 } ?: return null
        val alpha = if (rgba) components[3].toFloatOrNull()?.takeIf { it in 0f..1f } ?: return null else 1f
        return Color.argb((alpha * 255).roundToInt(), r, g, b)
    } else if (value.startsWith('#') && value.length in 4..5) {
        "#" + value.substring(1).map { "$it$it" }.joinToString("")
    } else value
    val androidColor = if (rgb.startsWith('#') && rgb.length == 9) "#" + rgb.substring(7) + rgb.substring(1, 7) else rgb
    return try { Color.parseColor(androidColor) } catch (_: IllegalArgumentException) { null }
}
