package com.yichen.android

import android.graphics.BlendMode
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import java.nio.ByteBuffer
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt

import com.yichen.android.JournalPageRenderer.Failure

/** Huawei Notes Exporter (MIT) PENCILENGINE decoder and calibrated brush geometry, ported to Canvas. */
internal object JournalHuaweiInk {
    private const val VERSION_1 = 0x10000
    private const val VERSION_2 = 0x10001
    private const val VERSION_3_STROKE = 0x10002
    private const val FIRST_STROKE = 0x88
    private const val POINT_BYTES = 36
    private val magic = "PENCILENGINE".toByteArray(Charsets.US_ASCII)

    private data class Point(val x: Float, val y: Float, val pressure: Float, val minimum: Float, val state: Int)
    private data class Brush(val scale: Float, val pressure: Boolean = false, val darken: Boolean = false,
                             val pencil: Boolean = false, val spray: Boolean = false)
    private val brushes = mapOf(
        0 to Brush(1f, pressure = true),
        1 to Brush(0.8f, pressure = true),
        2 to Brush(0.8f),
        3 to Brush(0.5f, pressure = true, darken = true),
        4 to Brush(1f, spray = true),
        5 to Brush(0.95f, darken = true),
        11 to Brush(1.3f, darken = true, pencil = true),
        12 to Brush(2.7f),
        13 to Brush(1.3f),
    )

    fun draw(canvas: Canvas, bytes: ByteArray, width: Float, height: Float, inkWidth: Int, ratio: Double) {
        ensure(bytes.size >= FIRST_STROKE && magic.indices.all { bytes[it] == magic[it] })
        val data = ByteBuffer.wrap(bytes)
        val fileVersion = data.getInt(0x10)
        val strokes = data.getInt(0x70)
        ensure(fileVersion == VERSION_1 || fileVersion == VERSION_2)
        ensure(data.getInt(0x80) == inkWidth && inkWidth in 1..100_000 && strokes in 0..20_000)
        val transform = Transform(width / inkWidth, (height * ratio / inkWidth).toFloat())
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            strokeCap = Paint.Cap.ROUND
            strokeJoin = Paint.Join.ROUND
        }
        val path = Path()
        var offset = FIRST_STROKE
        var pointsUsed = 0
        var recordVersion: Int? = null
        var remainingDabs = 100_000
        repeat(strokes) {
            ensure(offset <= bytes.size - 0xb8 && data.getInt(offset) == 0x30 && data.getInt(offset + 4) == 0)
            val version = data.getInt(offset + 8)
            ensure(version in VERSION_1..VERSION_3_STROKE && (recordVersion == null || recordVersion == version))
            recordVersion = version
            val count = data.getInt(offset + 0xa8)
            ensure(count in 0..(260_000 - pointsUsed) && data.getInt(offset + 0xac) == POINT_BYTES)
            pointsUsed += count
            val begin = offset + if (version == VERSION_1) 0xb4 else 0xb8
            val pointEnd = begin + count * POINT_BYTES
            val next = if (version == VERSION_1) {
                offset.toLong() + 0x30 + (data.getInt(offset + 0x0c).toLong() and 0xffffffffL)
            } else pointEnd.toLong()
            ensure(next in pointEnd.toLong()..bytes.size.toLong())

            val brush = brushes[data.getInt(offset + 0x74)] ?: throw Failure("huawei_unsupported_pen")
            val red = channel(data.getFloat(offset + 0x84))
            val green = channel(data.getFloat(offset + 0x80))
            val blue = channel(data.getFloat(offset + 0x7c))
            val opacity = data.getFloat(offset + 0x88)
            ensure(opacity.isFinite() && opacity in 0f..1f)
            val alpha = if (opacity == 0f) 1f else opacity
            val nominal = data.getFloat(offset + 0x90)
            ensure(nominal.isFinite() && nominal > 0 && nominal <= 2 * inkWidth)
            val points = List(count) { i -> decodePoint(data, begin + i * POINT_BYTES, version) }
            ensure(validStates(points))
            if (points.isNotEmpty()) {
                if (brush.spray) {
                    remainingDabs -= drawSpray(canvas, paint, points, nominal, alpha, red, green, blue,
                        transform, remainingDabs)
                } else {
                    drawStroke(canvas, paint, path, points, brush, nominal, alpha, red, green, blue, transform)
                }
            }
            offset = next.toInt()
        }
        val remaining = bytes.size - offset
        if (!(remaining >= 40 && data.getInt(offset) == 40 && data.getInt(offset + 4) == 3 &&
                data.getInt(offset + 12) == remaining - 40)) {
            ensure(when (recordVersion ?: fileVersion) {
                VERSION_1 -> remaining == 40
                VERSION_2 -> remaining == 72
                else -> false
            })
        }
    }

    private fun ensure(condition: Boolean) {
        if (!condition) throw Failure("huawei_unsupported_ink")
    }

    private fun channel(value: Float): Int {
        ensure(value.isFinite())
        return (value.coerceIn(0f, 1f) * 255).roundToInt()
    }

    private fun decodePoint(data: ByteBuffer, position: Int, version: Int): Point {
        val xOffset = if (version == VERSION_1) 4 else 0
        val p = position + xOffset
        val x = data.getFloat(p)
        val y = data.getFloat(p + 4)
        val pressure = data.getFloat(p + 12)
        val minimum = data.getFloat(p + 24)
        ensure(x.isFinite() && y.isFinite() && abs(x) <= 10_000_000f && abs(y) <= 10_000_000f &&
            pressure.isFinite() && minimum.isFinite())
        return Point(x, y, pressure.coerceIn(0f, 1f), minimum.coerceIn(0f, 1f), data.getInt(p + 28))
    }

    private fun validStates(points: List<Point>): Boolean = when (points.size) {
        0 -> true
        1 -> points[0].state == 4 || points[0].state == 5
        else -> points.all { it.state == 4 } || (points.first().state == 4 &&
            points.last().state in 5..6 && (1 until points.lastIndex).all { points[it].state == 6 })
    }

    private data class Transform(val sx: Float, val sy: Float) {
        val strokeScale get() = (sx + sy) * 0.5f
    }

    private data class Control(val x1: Float, val y1: Float, val x2: Float, val y2: Float)

    private fun control(points: List<Point>, index: Int): Control {
        val start = points[index]
        val end = points[index + 1]
        val previous = points[max(0, index - 1)]
        val next = points[min(points.lastIndex, index + 2)]
        return Control(start.x + (end.x - previous.x) / 6, start.y + (end.y - previous.y) / 6,
            end.x - (next.x - start.x) / 6, end.y - (next.y - start.y) / 6)
    }

    private fun addCurve(path: Path, points: List<Point>, i: Int, t: Transform) {
        val c = control(points, i)
        val end = points[i + 1]
        path.cubicTo(c.x1 * t.sx, c.y1 * t.sy, c.x2 * t.sx, c.y2 * t.sy, end.x * t.sx, end.y * t.sy)
    }

    private fun drawStroke(
        canvas: Canvas, paint: Paint, path: Path, points: List<Point>, brush: Brush,
        nominal: Float, alpha: Float, red: Int, green: Int, blue: Int, t: Transform,
    ) {
        // The same stroke may be split into segments. Darken keeps translucent
        // joins from overpainting and changing the color of the original line.
        val darken = brush.darken || alpha < 1
        paint.blendMode = if (darken) BlendMode.DARKEN else null
        fun width(p: Point): Float {
            val factor = if (brush.pressure) p.minimum + (1 - p.minimum) * p.pressure else 1f
            return max(0.35f, nominal * brush.scale * factor) * t.strokeScale
        }
        fun opacity(p: Point): Float = alpha * if (brush.pencil) (p.pressure * 2.4f).coerceIn(0.15f, 1f) else 1f
        fun color(value: Float) {
            fun mix(c: Int) = (255 - value * (255 - c)).roundToInt()
            paint.color = if (darken) Color.rgb(mix(red), mix(green), mix(blue)) else Color.rgb(red, green, blue)
        }
        val first = points.first()
        if (points.size == 1) {
            paint.style = Paint.Style.FILL
            color(opacity(first))
            canvas.drawCircle(first.x * t.sx, first.y * t.sy, width(first) / 2, paint)
        } else {
            paint.style = Paint.Style.STROKE
            if (!brush.pressure && !brush.pencil) {
                paint.strokeWidth = width(first)
                color(opacity(first))
                path.rewind()
                path.moveTo(first.x * t.sx, first.y * t.sy)
                for (i in 0 until points.lastIndex) addCurve(path, points, i, t)
                canvas.drawPath(path, paint)
            } else {
                for (i in 0 until points.lastIndex) {
                    val start = points[i]
                    val end = points[i + 1]
                    paint.strokeWidth = (width(start) + width(end)) / 2
                    color((opacity(start) + opacity(end)) / 2)
                    path.rewind()
                    path.moveTo(start.x * t.sx, start.y * t.sy)
                    addCurve(path, points, i, t)
                    canvas.drawPath(path, paint)
                }
            }
        }
    }

    private fun drawSpray(
        canvas: Canvas, paint: Paint, points: List<Point>, width: Float, opacity: Float,
        red: Int, green: Int, blue: Int, t: Transform, limit: Int,
    ): Int {
        paint.blendMode = null
        paint.style = Paint.Style.FILL
        val diameter = max(0.35, width.toDouble())
        val spacing = diameter * 0.12
        val radii = DoubleArray(4) { diameter * 0.5 * (1 - 0.4 * it / 3) }
        val layers = radii.sumOf { 2 * it } / spacing
        val alpha = 1 - (1 - opacity.toDouble()).pow(8 / layers)
        paint.color = Color.argb((255 * alpha).roundToInt(), red, green, blue)
        var count = 0
        fun stamp(x: Double, y: Double) {
            if (count >= limit) throw Failure("render_limits_exceeded")
            for (radius in radii) {
                canvas.drawCircle((x * t.sx).toFloat(), (y * t.sy).toFloat(),
                    (radius * t.strokeScale).toFloat(), paint)
            }
            count++
        }
        stamp(points[0].x.toDouble(), points[0].y.toDouble())
        var carried = 0.0
        for (i in 0 until points.lastIndex) {
            val start = points[i]
            val end = points[i + 1]
            val control = control(points, i)
            var previousX = start.x.toDouble()
            var previousY = start.y.toDouble()
            for (step in 1..8) {
                val u = step / 8.0
                val v = 1 - u
                val x = v * v * v * start.x + 3 * v * v * u * control.x1 + 3 * v * u * u * control.x2 + u * u * u * end.x
                val y = v * v * v * start.y + 3 * v * v * u * control.y1 + 3 * v * u * u * control.y2 + u * u * u * end.y
                var distance = hypot(x - previousX, y - previousY)
                while (carried + distance >= spacing) {
                    val fraction = (spacing - carried) / distance
                    previousX += (x - previousX) * fraction
                    previousY += (y - previousY) * fraction
                    stamp(previousX, previousY)
                    distance = hypot(x - previousX, y - previousY)
                    carried = 0.0
                }
                carried += distance
                previousX = x
                previousY = y
            }
        }
        return count
    }
}
