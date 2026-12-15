package com.yichen.android

import com.yichen.android.LocalReplyExpression.Axis
import com.yichen.android.LocalReplyExpression.Companion.fixed
import com.yichen.android.LocalReplyExpression.Companion.items
import com.yichen.android.LocalReplyExpression.Companion.label
import com.yichen.android.LocalReplyExpression.Companion.optionalLabel
import com.yichen.android.LocalReplyExpression.Companion.range
import com.yichen.android.LocalReplyExpression.Companion.scalar
import com.yichen.android.LocalReplyExpression.Field
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.ln
import kotlin.math.log10
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.math.tan

internal object LocalReplyAdvanced {
    sealed interface Model : LocalReplyExpression { fun summary(): String }
    data class Link(val from: Int, val to: Int, val label: String?)
    data class Graph(override val title: String, val directed: Boolean, val names: List<String>,
        val edges: List<Link>) : Model {
        fun relation(edge: Link) = names[edge.from] + (if (directed) " \u2192 " else " \u2194 ") + names[edge.to] +
            (edge.label?.let { ": $it" } ?: "")
        override fun summary() = (names + edges.map(::relation)).joinToString("\n")
    }
    data class Branch(val name: String, val detail: String?, val children: List<Branch>)
    data class Tree(override val title: String, val roots: List<Branch>) : Model {
        override fun summary(): String {
            fun list(branches: List<Branch>, depth: Int): List<String> = branches.flatMap {
                listOf("  ".repeat(depth) + "\u2022 " + it.name + (it.detail?.let { name -> ": $name" } ?: "")) +
                    list(it.children, depth + 1)
            }
            return list(roots, 0).joinToString("\n")
        }
    }
    data class Formula(val display: String, val evaluate: (Map<String, Double>) -> Double)
    data class Function(override val title: String, val formula: Formula, val x: Axis, val y: Axis,
        val spans: List<List<Pair<Double, Double>>>) : Model {
        fun at(value: Double) = formula.evaluate(mapOf("x" to value)).takeIf(Double::isFinite)
        override fun summary() = "y = ${formula.display}"
    }

    data class Slider(val id: String, val field: Field, val step: Long)
    sealed interface Output {
        data class Number(val label: String, val unit: String, val expression: Formula) : Output
        data class Dots(val rows: Int, val columns: Int, val rowGap: Formula, val columnGap: Formula) : Output
    }
    data class Experiment(override val title: String, val sliders: List<Slider>, val views: List<Output>) : Model {
        override fun summary() = sliders.joinToString("\n") {
            "${it.field.name}: ${LocalReplyExpression.fixedText(it.field.initial)}"
        }
    }

    data class Move(val dx: Float, val dy: Float, val rotate: Float, val origin: Pair<Float, Float>,
        val opacity: Float?, val start: Float, val end: Float)
    data class PathStep(val command: String, val points: List<Float>)
    data class Graphic(val kind: String, val coordinates: List<Float>, val steps: List<PathStep>,
        val caption: String, val textAnchor: String, val fill: String, val stroke: String, val strokeWidth: Float,
        val opacity: Float, val move: Move?)
    data class Drawing(override val title: String, val description: String, val width: Float, val height: Float,
        val duration: Int, val shapes: List<Graphic>) : Model {
        val animated = shapes.any { it.move != null }
        override fun summary() = (listOf(description) + shapes.map(Graphic::caption)).filter(String::isNotBlank).joinToString("\n")
    }

    private val ids = Regex("[a-zA-Z][a-zA-Z0-9_-]{0,31}")
    private val paintNames = setOf("accent", "ink", "muted", "blue", "teal", "orange", "rose", "green", "red",
        "yellow", "white", "black", "none")
    private val rgb = Regex("#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})")
    private val functionUnary = setOf("neg", "abs", "sqrt", "exp", "ln", "log10", "sin", "cos", "tan", "floor", "ceil")
    private val functionBinary = setOf("+", "-", "*", "/", "^", "min", "max")
    private val experimentUnary = setOf("neg", "abs")
    private val experimentBinary = setOf("add", "sub", "mul", "div", "min", "max")

    fun parse(type: String, title: String, input: Map<*, *>): Model? = when (type) {
        "flow", "network" -> graph(title, type == "flow", input)
        "tree" -> tree(title, input)
        "function" -> function(title, input)
        "experiment" -> experiment(title, input)
        "drawing" -> drawing(title, input)
        else -> null
    }

    private fun graph(title: String, directed: Boolean, data: Map<*, *>): Graph? {
        val nodes = items(data["nodes"], 1, 16) {
            val row = (it as? List<*>)?.takeIf { values -> values.size == 2 } ?: return@items null
            val id = (row[0] as? String)?.takeIf(ids::matches) ?: return@items null
            id to (label(row[1], 96) ?: return@items null)
        } ?: return null
        val indexes = nodes.mapIndexed { index, (id, _) -> id to index }.toMap()
        if (indexes.size != nodes.size) return null
        val seen = mutableSetOf<Pair<Int, Int>>()
        val links = items(data["edges"], 0, 36) {
            val row = (it as? List<*>)?.takeIf { values -> values.size in 2..3 } ?: return@items null
            val from = indexes[row[0]] ?: return@items null
            val to = indexes[row[1]] ?: return@items null
            val next = if (row.size == 3) label(row[2], 120) ?: return@items null else null
            val key = if (directed || from <= to) from to to else to to from
            if (!seen.add(key)) return@items null
            Link(from, to, next)
        } ?: return null
        return Graph(title, directed, nodes.map { it.second }, links)
    }

    private fun tree(title: String, input: Map<*, *>): Tree? {
        var remaining = 64
        fun branch(value: Any?, depth: Int): Branch? {
            if (depth > 6 || --remaining < 0) return null
            val item = value as? Map<*, *> ?: return null
            val name = label(item["label"], 160) ?: return null
            val detail = if ("detail" in item) label(item["detail"], 480) ?: return null else null
            val children = if ("children" in item) items(item["children"], 0, 24) { branch(it, depth + 1) }
                ?: return null else emptyList()
            return Branch(name, detail, children)
        }
        return Tree(title, items(input["nodes"], 1, 24) { branch(it, 0) } ?: return null)
    }

    // Only the fixed arithmetic vocabulary is interpreted; no model text is compiled or evaluated as code.
    private class FormulaParser(private val variables: Set<String>, private val function: Boolean,
        private var remaining: Int) {
        fun parse(value: Any?, depth: Int = 0): Formula? {
            if (--remaining < 0 || depth > if (function) 12 else 8) return null
            (if (function) scalar(value) else value as? Double)?.let { number ->
                return Formula(number.replyNumber()) { number }
            }
            if (function && value == "x") return Formula("x") { it["x"] ?: Double.NaN }
            if (function && value == "e") return Formula("e") { Math.E }
            if (function && value == "pi") return Formula("\u03c0") { Math.PI }
            val row = value as? List<*> ?: return null
            val op = row.firstOrNull() as? String ?: return null
            if (!function && op == "var" && row.size == 2 && row[1] in variables) {
                val name = row[1] as String
                return Formula(name) { it[name] ?: Double.NaN }
            }
            if (row.size == 2 && op in (if (function) functionUnary else experimentUnary)) {
                val a = parse(row[1], depth + 1) ?: return null
                return Formula("$op(${a.display})") { values ->
                    val x = a.evaluate(values)
                    when (op) {
                        "neg" -> -x; "abs" -> abs(x); "sqrt" -> sqrt(x); "exp" -> exp(x)
                        "ln" -> ln(x); "log10" -> log10(x); "sin" -> sin(x); "cos" -> cos(x)
                        "tan" -> tan(x); "floor" -> floor(x); else -> ceil(x)
                    }
                }
            }
            if (row.size != 3 || op !in (if (function) functionBinary else experimentBinary)) return null
            val a = parse(row[1], depth + 1) ?: return null
            val b = parse(row[2], depth + 1) ?: return null
            return Formula(if (op in setOf("min", "max")) "$op(${a.display}, ${b.display})"
                else "(${a.display} $op ${b.display})") { values ->
                val x = a.evaluate(values)
                val y = b.evaluate(values)
                if (!x.isFinite() || !y.isFinite()) Double.NaN else when (op) {
                    "+", "add" -> x + y; "-", "sub" -> x - y; "*", "mul" -> x * y
                    "/", "div" -> if (y == 0.0) Double.NaN else x / y
                    "^" -> x.pow(y); "min" -> minOf(x, y); else -> maxOf(x, y)
                }
            }
        }
    }

    private fun function(title: String, input: Map<*, *>): Function? {
        fun bounds(key: String): Axis? {
            val raw = input[key] as? List<*> ?: return null
            if (raw.size != 2) return null
            val lo = scalar(raw[0]) ?: return null
            val hi = scalar(raw[1]) ?: return null
            return Axis(lo, hi).takeIf { hi - lo >= 1e-12 }
        }
        val formula = FormulaParser(emptySet(), true, 64).parse(input["expression"]) ?: return null
        val x = if ("domain" in input) bounds("domain") ?: return null else Axis(-5.0, 5.0)
        fun at(value: Double) = formula.evaluate(mapOf("x" to value))
        val samples = (0..128).map { index ->
            val n = x.lo + (x.hi - x.lo) * (index / 128.0)
            n to at(n)
        }
        val finite = samples.map { it.second }.filter(Double::isFinite).map { it.coerceIn(-1e12, 1e12) }
        val y = if ("range" in input) bounds("range") ?: return null else
            if (finite.isEmpty()) Axis(-1.0, 1.0) else range(finite)
        val spans = mutableListOf<MutableList<Pair<Double, Double>>>()
        var span: MutableList<Pair<Double, Double>>? = null
        for ((argument, value) in samples) {
            if (value !in y.lo..y.hi) { span = null; continue }
            val previous = span?.lastOrNull()
            if (previous != null) {
                val mid = at((previous.first + argument) / 2)
                val jump = abs(y.fraction(value) - y.fraction(previous.second))
                if (mid !in y.lo..y.hi || jump > 0.55 ||
                    abs(y.fraction(mid) - (y.fraction(value) + y.fraction(previous.second)) / 2) > 0.16) span = null
            }
            val next = span ?: mutableListOf<Pair<Double, Double>>().also { spans.add(it); span = it }
            next.add(argument to value)
        }
        return Function(title, formula, x, y, spans)
    }

    private fun experiment(title: String, input: Map<*, *>): Experiment? {
        val sliders = items(input["inputs"], 1, 8) {
            val row = (it as? List<*>)?.takeIf { values -> values.size in 5..6 } ?: return@items null
            val id = (row[0] as? String)?.takeIf(ids::matches) ?: return@items null
            val name = label(row[1], 96) ?: return@items null
            val initial = fixed(row[2]) ?: return@items null
            val lo = fixed(row[3]) ?: return@items null
            val hi = fixed(row[4]) ?: return@items null
            val step = if (row.size == 6) fixed(row[5]) ?: return@items null else 1_000_000L
            if (step <= 0 || hi <= lo || initial !in lo..hi || (hi - lo) % step != 0L ||
                (initial - lo) % step != 0L) return@items null
            Slider(id, Field(name, initial, lo, hi), step)
        } ?: return null
        val names = sliders.map(Slider::id).toSet()
        if (names.size != sliders.size) return null
        val parser = FormulaParser(names, false, 160)
        val views = items(input["views"], 1, 6) {
            val view = it as? Map<*, *> ?: return@items null
            when (view["type"]) {
                "number" -> Output.Number(label(view["label"], 96) ?: return@items null,
                    optionalLabel(view, "unit", 20) ?: return@items null,
                    parser.parse(view["value"]) ?: return@items null)
                "dots" -> Output.Dots(integer(view["rows"], 1, 12) ?: return@items null,
                    integer(view["columns"], 1, 12) ?: return@items null,
                    parser.parse(view["rowGap"]) ?: return@items null, parser.parse(view["columnGap"]) ?: return@items null)
                else -> null
            }
        } ?: return null
        return Experiment(title, sliders, views)
    }

    private fun drawing(title: String, input: Map<*, *>): Drawing? {
        val size = if ("size" in input) pair(input["size"], 32f, 2048f) ?: return null else 400f to 240f
        if (size.first / size.second > 8 || size.second / size.first > 8) return null
        val duration = if ("duration" in input) integer(input["duration"], 100, 30_000) ?: return null else 2000
        val description = optionalLabel(input, "description", 240) ?: return null
        val shapes = items(input["elements"], 1, 48) { graphic(it as? Map<*, *> ?: return@items null) } ?: return null
        if (shapes.sumOf { maxOf(1, it.steps.size, it.coordinates.size / 2) } > 576 ||
            shapes.count { it.move != null } > 16) return null
        return Drawing(title, description, size.first, size.second, duration, shapes)
    }

    private fun graphic(value: Map<*, *>): Graphic? {
        val kind = value["type"] as? String ?: return null
        val open = kind in setOf("line", "polyline", "path")
        fun color(key: String, default: String) = if (key !in value) default else (value[key] as? String)?.takeIf {
            it in paintNames || rgb.matches(it)
        }
        val fill = color("fill", if (open) "none" else if (kind == "text") "ink" else "accent") ?: return null
        val stroke = color("stroke", if (open) "ink" else "none") ?: return null
        val opacity = optional(value, "opacity", 1f, 0f, 1f) ?: return null
        val width = optional(value, "strokeWidth", 2f, 0f, 24f) ?: return null
        val motion = if ("motion" in value) move(value["motion"] as? Map<*, *> ?: return null) ?: return null else null
        fun coords(vararg names: String): List<Float>? {
            return names.map { name ->
                val min = if (name in setOf("width", "height", "r", "rx", "ry")) 0.001f else -8192f
                number(value[name], min, 8192f) ?: return null
            }
        }
        val caption = if (kind == "text") label(value["text"], 160) ?: return null else ""
        val anchor = if (kind != "text" || "anchor" !in value) "start" else
            (value["anchor"] as? String)?.takeIf { it in setOf("start", "middle", "end") } ?: return null
        var path = emptyList<PathStep>()
        val coordinates = when (kind) {
            "line" -> coords("x1", "y1", "x2", "y2")
            "rect" -> coords("x", "y", "width", "height")?.plus(optional(value, "rx", 0f, 0f, 8192f) ?: return null)
            "circle" -> coords("cx", "cy", "r")
            "ellipse" -> coords("cx", "cy", "rx", "ry")
            "text" -> coords("x", "y")?.plus(optional(value, "size", 16f, 6f, 96f) ?: return null)
            "polyline", "polygon" -> items(value["points"], if (kind == "polygon") 3 else 2, 96) {
                pair(it, -8192f, 8192f)
            }?.flatMap { listOf(it.first, it.second) }
            "path" -> {
                var openPath = false
                path = items(value["commands"], 2, 96) {
                    val step = it as? List<*> ?: return@items null
                    val command = step.firstOrNull() as? String ?: return@items null
                    if (!openPath && command != "M") return@items null
                    val length = when (command) { "M", "L" -> 2; "Q" -> 4; "C" -> 6; "Z" -> 0; else -> return@items null }
                    if (step.size != length + 1) return@items null
                    openPath = command != "Z"
                    PathStep(command, step.drop(1).map { n -> number(n, -8192f, 8192f) ?: return@items null })
                } ?: return null
                if (path.none { it.command in setOf("L", "Q", "C") }) return null
                emptyList()
            }
            else -> null
        } ?: return null
        return Graphic(kind, coordinates, path, caption, anchor, fill, stroke, width, opacity, motion)
    }

    private fun move(value: Map<*, *>): Move? {
        if (value.keys.any { it !in setOf("translate", "rotate", "origin", "opacity", "start", "end") }) return null
        val shift = if ("translate" in value) pair(value["translate"], -8192f, 8192f) ?: return null else 0f to 0f
        val origin = if ("origin" in value) pair(value["origin"], -8192f, 8192f) ?: return null else 0f to 0f
        val turn = optional(value, "rotate", 0f, -3600f, 3600f) ?: return null
        val opacity = if ("opacity" in value) number(value["opacity"], 0f, 1f) ?: return null else null
        val start = optional(value, "start", 0f, 0f, 1f) ?: return null
        val end = optional(value, "end", 1f, 0f, 1f) ?: return null
        if (end <= start || shift.first == 0f && shift.second == 0f && turn == 0f && opacity == null) return null
        return Move(shift.first, shift.second, turn, origin, opacity, start, end)
    }

    private fun pair(value: Any?, min: Float, max: Float): Pair<Float, Float>? {
        val pair = value as? List<*> ?: return null
        if (pair.size != 2) return null
        return (number(pair[0], min, max) ?: return null) to (number(pair[1], min, max) ?: return null)
    }
    private fun optional(value: Map<*, *>, key: String, default: Float, min: Float, max: Float) =
        if (key in value) number(value[key], min, max) else default
    private fun number(value: Any?, min: Float, max: Float) = (value as? Double)
        ?.takeIf { it in min.toDouble()..max.toDouble() }?.toFloat()
    private fun integer(value: Any?, min: Int, max: Int) = (value as? Double)?.let {
        it.toInt().takeIf { integer -> integer in min..max && integer.toDouble() == it }
    }
}
