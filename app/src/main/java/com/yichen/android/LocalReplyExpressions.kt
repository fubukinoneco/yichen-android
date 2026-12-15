package com.yichen.android

import android.util.JsonReader
import android.util.JsonToken
import java.io.StringReader
import java.math.BigDecimal
import java.math.RoundingMode
import java.text.Normalizer
import java.util.Locale
import kotlin.math.abs

internal sealed interface LocalReplyExpression {
    val title: String

    enum class ChartKind { BAR, LINE, PIE, SCATTER }
    enum class Tone(val light: Int, val dark: Int) {
        TEAL(0x268377, 0x66c2b1), RED(0xbd6658, 0xee947f), BLUE(0x507eb5, 0x8aafe0),
        VIOLET(0x8069ab, 0xbf9ddd), AMBER(0xa77534, 0xe6b46c), GREEN(0x587f52, 0x9bc487),
        ROSE(0xae6382, 0xe296b6), SLATE(0x647783, 0xa0b5c6), INDIGO(0x5d65a0, 0xa4a9eb),
        GOLD(0x8b782b, 0xd9c56f), JADE(0x3c8568, 0x81cca0), PLUM(0x955c91, 0xd191cc);

        fun rgb(darkPaper: Boolean): Int = (if (darkPaper) dark else light) or -0x1000000
    }

    data class Point(val name: String, val x: Double, val y: Double, val tone: Tone = Tone.TEAL)
    data class Chart(override val title: String, val kind: ChartKind, val rows: List<Point>,
        val unit: String, val xLabel: String, val yLabel: String) : LocalReplyExpression {
        val total = if (kind == ChartKind.PIE) rows.sumOf(Point::y) else 0.0
        val yRange = range(rows.map(Point::y), kind == ChartKind.BAR,
            if (kind == ChartKind.BAR && rows.size <= 5) 0.18 else 0.08)
        val xRange = range(rows.map(Point::x))
        val pieStarts = if (kind == ChartKind.PIE) rows.runningFold(0.0) { sum, point -> sum + point.y / total }
            else emptyList()

        fun x(index: Int): Double = if (kind == ChartKind.SCATTER) xRange.fraction(rows[index].x)
            else (index + 0.5) / rows.size

        fun keys(query: String): List<Int> {
            val key = localReplySearch(query.trim())
            return rows.indices.filter { key.isEmpty() || localReplySearch(detail(it)).contains(key) }
        }

        fun detail(index: Int): String = rows[index].let { row ->
            val value = row.y.replyNumber() + if (unit.isEmpty()) "" else " $unit"
            when (kind) {
                ChartKind.SCATTER -> "${row.name.ifBlank { "#${index + 1}" }}: $xLabel ${row.x.replyNumber()}, $yLabel $value"
                ChartKind.PIE -> "${row.name}: $value (${share(index)})"
                else -> "${row.name}: $value"
            }
        }

        fun share(index: Int): String {
            val share = rows[index].y / total
            return when {
                share > 0 && share < 0.001 -> "<0.1%"
                share < 1 && share > 0.999 -> ">99.9%"
                else -> "${(kotlin.math.round(share * 1000) / 10).replyNumber()}%"
            }
        }
    }
    data class Axis(val lo: Double, val hi: Double) {
        fun fraction(value: Double): Double = (value - lo) / (hi - lo)
    }

    data class Table(override val title: String, val headers: List<String>,
        val rows: List<List<Any?>>) : LocalReplyExpression
    data class Field(val name: String, val initial: Long, val min: Long, val max: Long)
    data class Sum(override val title: String, val fields: List<Field>, val target: Long?,
        val unit: String) : LocalReplyExpression
    data class Quiz(override val title: String, val question: String, val options: List<String>,
        val answer: Int?, val explanation: String?) : LocalReplyExpression
    data class Timeline(override val title: String, val rows: List<List<String>>) : LocalReplyExpression
    data class Columns(override val title: String, val rows: List<Pair<String, String>>) : LocalReplyExpression
    data class Group(override val title: String, val views: List<LocalReplyExpression>) : LocalReplyExpression
    data class Program(override val title: String, val preview: String, val kind: String) : LocalReplyExpression
    data class Media(val ref: String) : LocalReplyExpression { override val title = "" }

    companion object {
        private const val MAX_LENGTH = 16_384
        private const val SCALAR = 1e12
        private val MEDIA_REF = Regex("(?:att_[0-9a-f]{32}|artifact:[0-9a-f]{64})")
        private val NAMED_TONES = mapOf(
            "\u9752" to Tone.TEAL, "\u9752\u7eff" to Tone.TEAL, "\u7ea2" to Tone.RED,
            "\u84dd" to Tone.BLUE, "\u7d2b" to Tone.VIOLET, "\u6a59" to Tone.AMBER,
            "\u7eff" to Tone.GREEN, "\u7c89" to Tone.ROSE, "\u7070" to Tone.SLATE,
            "\u975b" to Tone.INDIGO, "\u9ec4" to Tone.GOLD, "\u7fe0" to Tone.JADE,
            "\u7d2b\u7ea2" to Tone.PLUM,
        )
        private val CATEGORY_SUFFIX = Regex("[\u7ec4\u961f\u7c7b]$")
        private val GROUP_VIEWS = setOf("bar", "line", "pie", "table")
        private val MEDIA_KEYS = setOf("version", "type", "ref")
        private val JSON_NUMBER = Regex("-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")

        fun parse(source: String): LocalReplyExpression? {
            if (source.length > MAX_LENGTH || !strictLexemes(source)) return null
            return try {
                val reader = JsonReader(StringReader(source))
                reader.use {
                    @Suppress("DEPRECATION")
                    it.isLenient = false
                    val data = StrictObject(it).read()
                    if (it.peek() != JsonToken.END_DOCUMENT) null else parseView(data)
                }
            } catch (_: IllegalArgumentException) {
                null
            } catch (_: IllegalStateException) {
                null
            } catch (_: java.io.IOException) {
                null
            }
        }

        // Android's strict reader still accepts a few legacy lexemes. Keep the wire syntax strict.
        private fun strictLexemes(source: String): Boolean {
            var i = 0
            while (i < source.length) when (val c = source[i++]) {
                ' ', '\t', '\n', '\r', '{', '}', '[', ']', ',', ':' -> Unit
                '"' -> {
                    while (i < source.length && source[i] != '"') {
                        val n = source[i++]
                        if (n < ' ') return false
                        if (n == '\\') {
                            when (source.getOrNull(i++)) {
                                '"', '\\', '/', 'b', 'f', 'n', 'r', 't' -> Unit
                                'u' -> repeat(4) {
                                    val digit = source.getOrNull(i++) ?: return false
                                    if (digit !in '0'..'9' && digit !in 'a'..'f' && digit !in 'A'..'F') return false
                                }
                                else -> return false
                            }
                        }
                    }
                    if (i++ >= source.length) return false
                }
                't', 'f', 'n' -> {
                    val literal = when (c) { 't' -> "true"; 'f' -> "false"; else -> "null" }
                    if (!source.startsWith(literal, i - 1)) return false
                    i += literal.length - 1
                }
                '-', in '0'..'9' -> {
                    val start = i - 1
                    while (i < source.length && source[i] in "0123456789+-.eE") i++
                    if (!JSON_NUMBER.matches(source.substring(start, i))) return false
                }
                else -> return false
            }
            return true
        }

        private fun parseView(data: Map<*, *>): LocalReplyExpression? {
            if ("version" in data && data["version"] != 1.0) return null
            val type = data["type"] as? String ?: return null
            val title = if ("title" in data) (data["title"] as? String)?.takeIf { it.length <= 128 }
                ?: return null else ""
            return when (type) {
                "bar", "line", "pie", "scatter" -> parseChart(type, title, data)
                "table" -> parseTable(title, data)
                "sum" -> parseSum(title, data)
                "quiz" -> parseQuiz(title, data)
                "timeline" -> Timeline(title, items(data["items"], 1, 32) {
                    val row = (it as? List<*>)?.takeIf { row -> row.size in 2..3 } ?: return@items null
                    val whenText = label(row[0], 48) ?: return@items null
                    val name = label(row[1], 160) ?: return@items null
                    val detail = if (row.size == 3) label(row[2], 600) ?: return@items null else null
                    listOfNotNull(whenText, name, detail)
                } ?: return null)
                "columns" -> Columns(title, items(data["columns"], 2, 4) {
                    val row = (it as? List<*>)?.takeIf { row -> row.size == 2 } ?: return@items null
                    val name = label(row[0], 120) ?: return@items null
                    name to (label(row[1], 800) ?: return@items null)
                } ?: return null)
                "group" -> {
                    val values = data["values"] as? Map<*, *> ?: return null
                    val views = items(data["views"], 1, 4) {
                        val node = it as? Map<*, *> ?: return@items null
                        if ("values" in node || node["type"] !in GROUP_VIEWS) return@items null
                        parseView(node + ("values" to values))
                    } ?: return null
                    Group(title, views)
                }
                "app", "html" -> {
                    val preview = label(data["preview"], 480) ?: return null
                    if (type == "app") {
                        val state = data["state"] as? Map<*, *> ?: return null
                        val controls = data["controls"] as? List<*> ?: return null
                        if (data["runtime"] != "yc-app-1" || state.isEmpty() || state.size > 32 ||
                            controls.size !in 1..32 || controls.any { it !is Map<*, *> }) return null
                    } else if ((data["html"] as? String).isNullOrBlank()) return null
                    Program(title, preview, type)
                }
                "media" -> {
                    val ref = (data["ref"] as? String)?.takeIf(MEDIA_REF::matches) ?: return null
                    if (data.keys.any { it !in MEDIA_KEYS }) return null
                    Media(ref)
                }
                else -> LocalReplyAdvanced.parse(type, title, data)
            }
        }

        private fun parseChart(type: String, title: String, data: Map<*, *>): Chart? {
            val kind = ChartKind.valueOf(type.uppercase(Locale.ROOT))
            val pie = kind == ChartKind.PIE
            val scatter = kind == ChartKind.SCATTER
            val unit = optionalLabel(data, "unit", 16) ?: return null
            val xLabel = optionalLabel(data, "xLabel", 42, if (scatter) "x" else "") ?: return null
            val yLabel = optionalLabel(data, "yLabel", 42, if (scatter) "y" else "") ?: return null
            val values = data["values"]
            val entries = if (scatter) data["points"] else if (values is Map<*, *>)
                values.entries.map { listOf(it.key, it.value) } else values
            val points = items(entries, 1, if (pie) 12 else 96) {
                val row = it as? List<*> ?: return@items null
                if (scatter) {
                    if (row.size !in 2..3) return@items null
                    val name = if (row.size == 3) label(row[2], 80) ?: return@items null else ""
                    Point(name, scalar(row[0]) ?: return@items null, scalar(row[1]) ?: return@items null)
                } else {
                    if (row.size != 2) return@items null
                    val label = label(row[0], 80) ?: return@items null
                    val y = scalar(row[1]) ?: return@items null
                    if (pie && y < 0) return@items null
                    Point(label, 0.0, y)
                }
            } ?: return null
            if (pie && points.none { it.y > 0 }) return null
            val categorical = pie || kind == ChartKind.BAR
            val tones = if (categorical) categoryTones(points, data["colors"] as? Map<*, *>) else emptyMap()
            val tone = if (categorical) Tone.TEAL else tone(data["color"]) ?: Tone.TEAL
            return Chart(title, kind, points.mapIndexed { index, point ->
                point.copy(x = if (scatter) point.x else index.toDouble(), tone = tones[point.name] ?: tone)
            }, unit, xLabel, yLabel)
        }

        private fun categoryTones(points: List<Point>, overrides: Map<*, *>?): Map<String, Tone> {
            val names = points.map(Point::name).distinct().sorted()
            val assigned = linkedMapOf<String, Tone>()
            for (name in names) {
                val short = CATEGORY_SUFFIX.replace(name.trim().lowercase(Locale.ROOT), "").removeSuffix("\u8272")
                (tone(overrides?.get(name)) ?: NAMED_TONES[short] ?: tone(short))?.let { assigned[name] = it }
            }
            val reserved = assigned.values.toSet()
            val palette = Tone.entries.filterNot { it in reserved } + Tone.entries.filter { it in reserved }
            var fallback = 0
            for (name in names) if (name !in assigned) assigned[name] = palette[fallback++ % palette.size]
            return assigned
        }

        private fun parseTable(title: String, data: Map<*, *>): Table? {
            if ("values" in data) {
                val values = data["values"] as? Map<*, *> ?: return null
                if (values.size !in 1..120 || "columns" in data || "rows" in data) return null
                val rows = values.entries.map { (key, value) ->
                    val name = label(key, 96) ?: return null
                    listOf(name, value as? Double ?: return null)
                }
                return Table(title, emptyList(), rows)
            }
            val columns = items(data["columns"], 1, 12) { label(it, 96) } ?: return null
            if (columns.toSet().size != columns.size) return null
            val rows = items(data["rows"], 0, minOf(120, 600 / columns.size)) {
                (it as? List<*>)?.takeIf { row -> row.size == columns.size && row.all { value ->
                    value == null || value is Boolean || value is Double || value is String && value.length <= 400
                } }
            } ?: return null
            return Table(title, columns, rows)
        }

        private fun parseSum(title: String, data: Map<*, *>): Sum? {
            val fields = items(data["inputs"], 1, 12) {
                val row = (it as? List<*>)?.takeIf { row -> row.size == 4 } ?: return@items null
                val name = label(row[0], 96) ?: return@items null
                val initial = fixed(row[1]) ?: return@items null
                val min = fixed(row[2]) ?: return@items null
                val max = fixed(row[3]) ?: return@items null
                if (initial !in min..max) return@items null
                Field(name, initial, min, max)
            } ?: return null
            if (fields.map(Field::name).toSet().size != fields.size) return null
            val target = if ("target" in data) fixed(data["target"]) ?: return null else null
            return Sum(title, fields, target, optionalLabel(data, "unit", 20) ?: return null)
        }

        private fun parseQuiz(title: String, data: Map<*, *>): Quiz? {
            val question = label(data["question"], 360) ?: return null
            val options = items(data["options"], 2, 8) { label(it, 240) } ?: return null
            if (options.toSet().size != options.size) return null
            val answer = if ("answer" in data) (data["answer"] as? Double)?.let { n ->
                n.toInt().takeIf { it in options.indices && it.toDouble() == n }
            } ?: return null else null
            val explanation = if ("explanation" in data) {
                if (answer == null) return null
                label(data["explanation"], 800) ?: return null
            } else null
            return Quiz(title, question, options, answer, explanation)
        }

        private fun tone(value: Any?) = Tone.entries.firstOrNull { it.name.lowercase(Locale.ROOT) == value }
        internal fun scalar(value: Any?) = (value as? Double)?.takeIf { it in -SCALAR..SCALAR }
        internal fun label(value: Any?, max: Int) = (value as? String)?.takeIf {
            it.length <= max && it.isNotBlank() && it.none(Char::isISOControl)
        }
        internal fun optionalLabel(data: Map<*, *>, key: String, max: Int, default: String = "") =
            if (key in data) label(data[key], max) else default
        internal fun fixed(value: Any?): Long? = (value as? Double)?.takeIf { abs(it) <= 100_000_000 }?.let {
            try { BigDecimal.valueOf(it).setScale(6, RoundingMode.UNNECESSARY).unscaledValue().longValueExact() }
            catch (_: ArithmeticException) { null }
        }

        fun fixedText(value: Long) = BigDecimal.valueOf(value, 6).stripTrailingZeros().toPlainString()

        fun fieldValue(text: String, field: Field): Long? {
            if (!Regex("[+-]?(?:[0-9]{1,9}(?:[.,][0-9]{0,6})?|[.,][0-9]{1,6})").matches(text)) return null
            return try {
                BigDecimal(text.replace(',', '.')).setScale(6).unscaledValue().longValueExact()
                    .takeIf { it in field.min..field.max }
            } catch (_: ArithmeticException) { null }
        }

        internal fun <T> items(value: Any?, min: Int, max: Int, decode: (Any?) -> T?): List<T>? {
            if (value !is List<*> || value.size !in min..max) return null
            return value.map { decode(it) ?: return null }
        }

        internal fun range(values: List<Double>, zero: Boolean = false, padding: Double = 0.08): Axis {
            val min = if (zero) minOf(0.0, values.min()) else values.min()
            val max = if (zero) maxOf(0.0, values.max()) else values.max()
            if (min == max) {
                if (max == 0.0 && zero) return Axis(0.0, 1.0)
                val pad = if (max == 0.0) 1.0 else maxOf(abs(max) * 0.1, Math.ulp(max))
                return Axis(min - pad, max + pad)
            }
            val pad = (max - min) * padding
            return Axis(if (zero && min == 0.0) 0.0 else min - pad, if (zero && max == 0.0) 0.0 else max + pad)
        }
    }
}

// Bound recursive work before a model-supplied record can reach any renderer.
private class StrictObject(private val reader: JsonReader) {
    private var remaining = 2200

    fun read(): Map<String, Any?> = record(0)

    private fun record(depth: Int): Map<String, Any?> {
        val value = linkedMapOf<String, Any?>()
        reader.beginObject()
        while (reader.hasNext()) {
            val key = reader.nextName()
            require(key.length <= 400 && key !in value)
            value[key] = next(depth + 1)
        }
        reader.endObject()
        return value
    }

    private fun next(depth: Int): Any? {
        require(depth <= 16 && --remaining >= 0)
        return when (reader.peek()) {
            JsonToken.BEGIN_OBJECT -> record(depth)
            JsonToken.BEGIN_ARRAY -> {
                reader.beginArray()
                val value = mutableListOf<Any?>()
                while (reader.hasNext()) value.add(next(depth + 1))
                reader.endArray()
                value
            }
            JsonToken.NUMBER -> reader.nextString().also { require(it.length <= 48) }.toDouble()
                .also { require(it.isFinite()) }
            JsonToken.STRING -> reader.nextString()
            JsonToken.BOOLEAN -> reader.nextBoolean()
            JsonToken.NULL -> { reader.nextNull(); null }
            else -> throw IllegalArgumentException("Expected a JSON value")
        }
    }
}

internal fun Double.replyNumber(): String {
    if (this == 0.0) return "0"
    val decimal = BigDecimal.valueOf(this).stripTrailingZeros()
    return if (abs(this) in 0.0001..1e15) decimal.toPlainString() else decimal.toString()
}

internal fun localReplySearch(value: String): String =
    Normalizer.normalize(value, Normalizer.Form.NFKC).lowercase(Locale.ROOT)
