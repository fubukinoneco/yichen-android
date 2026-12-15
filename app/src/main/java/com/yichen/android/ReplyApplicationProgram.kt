package com.yichen.android

import android.util.JsonReader
import android.util.JsonToken
import java.io.StringReader
import java.math.BigDecimal
import kotlin.math.abs
import kotlin.math.floor

internal sealed interface ReplyApplicationProgram {
    val title: String
    val preview: String

    data class Html(override val title: String, override val preview: String, val html: String) :
        ReplyApplicationProgram

    class App private constructor(
        override val title: String,
        override val preview: String,
        private val initial: List<Any>,
        val controls: List<Control>,
        private val domains: Map<Int, Control.Input>,
    ) : ReplyApplicationProgram {
        fun start(): List<Any> = initial.toList()

        fun step(values: List<Any>, index: Int, incoming: Any? = null): List<Any>? {
            return when (val control = controls[index]) {
                is Control.Output -> values
                is Control.Button -> {
                    if (incoming != null || !control.enabled(values)) return values
                    // The entire action commits together; every expression reads the same prior values.
                    val next = values.toMutableList()
                    for ((slot, expression) in control.changes) {
                        val result = expression.read(values) ?: return null
                        if (domains[slot]?.accepts(result) == false) return null
                        next[slot] = result
                    }
                    next
                }
                is Control.Input -> {
                    if (incoming == null || !control.accepts(incoming) || values[control.slot] == incoming)
                        return values
                    values.toMutableList().also { it[control.slot] = incoming }
                }
            }
        }

        enum class Kind { NUMBER, BOOLEAN, TEXT }
        class Expr(val kind: Kind, val read: (List<Any>) -> Any?)

        sealed interface Control {
            val label: String
            data class Output(override val label: String, val expression: Expr) : Control
            data class Button(override val label: String, val condition: Expr?, val changes: Map<Int, Expr>) : Control {
                fun enabled(values: List<Any>) = condition == null || condition.read(values) == true
            }
            sealed interface Input : Control {
                val slot: Int
                fun accepts(value: Any): Boolean
            }
            data class Slider(override val label: String, override val slot: Int, val min: Long,
                val max: Long, val step: Long) : Input {
                val steps get() = (max - min) / step
                fun at(position: Long) = (min + position * step) / SCALE
                fun position(value: Any) = (requireNotNull(fixed(value)) - min) / step
                override fun accepts(value: Any): Boolean = fixed(value)?.let {
                    it in min..max && (it - min) % step == 0L
                } == true
            }
            data class Checkbox(override val label: String, override val slot: Int) : Input {
                override fun accepts(value: Any) = value is Boolean
            }
            data class Choice(override val label: String, override val slot: Int, val options: List<String>) : Input {
                override fun accepts(value: Any) = value is String && value in options
            }
        }

        companion object {
            private const val SCALE = 1_000_000.0
            private const val MAX_MAGNITUDE = 1_000_000_000.0
            private val variableName = Regex("[A-Za-z][A-Za-z0-9_-]{0,31}")
            private val binary = setOf("add", "sub", "mul", "div", "min", "max", "eq", "lt", "le")

            private fun kind(value: Any?): Kind? = when {
                value is Double && value.isFinite() && abs(value) <= MAX_MAGNITUDE -> Kind.NUMBER
                value is Boolean -> Kind.BOOLEAN
                value is String && value.length <= 128 -> Kind.TEXT
                else -> null
            }

            private fun fixed(value: Any?): Long? {
                if (value !is Double || kind(value) != Kind.NUMBER) return null
                val rounded = floor(value * SCALE + 0.5).toLong()
                return rounded.takeIf { it / SCALE == value }
            }

            fun read(data: Map<*, *>, title: String, preview: String): App? {
                if (!only(data, "type", "version", "title", "preview", "runtime", "state", "controls") ||
                    data["runtime"] != "yc-app-1") return null
                val variables = data["state"] as? Map<*, *> ?: return null
                val controls = (data["controls"] as? List<*>)?.takeIf { it.size in 1..12 } ?: return null
                if (variables.size > 12) return null
                val slots = linkedMapOf<String, Pair<Int, Kind>>()
                val initial = mutableListOf<Any>()
                for ((name, value) in variables) {
                    if (name !is String || !variableName.matches(name) || value == null) return null
                    val type = kind(value) ?: return null
                    slots[name] = initial.size to type
                    initial.add(if (value is Double && value == 0.0) 0.0 else value)
                }
                var nodes = 192
                fun expression(raw: Any?, depth: Int = 0): Expr? {
                    if (--nodes < 0 || depth > 8) return null
                    kind(raw)?.let { return Expr(it) { raw } }
                    val args = raw as? List<*> ?: return null
                    val op = args.firstOrNull() as? String ?: return null
                    if (op == "var" && args.size == 2) {
                        val slot = slots[args[1] as? String] ?: return null
                        return Expr(slot.second) { it[slot.first] }
                    }
                    if (op == "not" && args.size == 2) {
                        val value = expression(args[1], depth + 1)?.takeIf { it.kind == Kind.BOOLEAN } ?: return null
                        return Expr(Kind.BOOLEAN) { (value.read(it) as? Boolean)?.not() }
                    }
                    if (op == "if" && args.size == 4) {
                        val condition = expression(args[1], depth + 1)?.takeIf { it.kind == Kind.BOOLEAN }
                            ?: return null
                        val yes = expression(args[2], depth + 1) ?: return null
                        val no = expression(args[3], depth + 1)?.takeIf { it.kind == yes.kind } ?: return null
                        return Expr(yes.kind) { values ->
                            (condition.read(values) as? Boolean)?.let { if (it) yes.read(values) else no.read(values) }
                        }
                    }
                    if (op !in binary || args.size != 3) return null
                    val a = expression(args[1], depth + 1) ?: return null
                    val b = expression(args[2], depth + 1)?.takeIf { it.kind == a.kind } ?: return null
                    if (op != "eq" && a.kind != Kind.NUMBER) return null
                    val type = if (op == "eq" || op == "lt" || op == "le") Kind.BOOLEAN else Kind.NUMBER
                    return Expr(type) { values ->
                        val lhs = a.read(values) ?: return@Expr null
                        val rhs = b.read(values) ?: return@Expr null
                        if (op == "eq") {
                            if (lhs is Double && rhs is Double) lhs == rhs else lhs == rhs
                        } else numeric(op, lhs as Double, rhs as Double)
                    }
                }
                val parsed = mutableListOf<Control>()
                val domains = mutableMapOf<Int, Control.Input>()
                for (raw in controls) {
                    val row = raw as? Map<*, *> ?: return null
                    val label = label(row["label"], 96) ?: return null
                    val type = row["type"]
                    val control = when (type) {
                        "output" -> {
                            if (!only(row, "type", "label", "value")) return null
                            Control.Output(label, expression(row["value"]) ?: return null)
                        }
                        "button" -> {
                            if (!only(row, "type", "label", "set", "when")) return null
                            val changes = (row["set"] as? Map<*, *>)?.takeIf { it.size in 1..6 } ?: return null
                            val condition = if ("when" in row)
                                expression(row["when"])?.takeIf { it.kind == Kind.BOOLEAN } ?: return null else null
                            val assignments = linkedMapOf<Int, Expr>()
                            for ((key, value) in changes) {
                                val (slot, kind) = slots[key as? String] ?: return null
                                val next = expression(value)?.takeIf { it.kind == kind } ?: return null
                                assignments[slot] = next
                            }
                            Control.Button(label, condition, assignments)
                        }
                        else -> {
                            val (slot, kind) = slots[row["var"] as? String] ?: return null
                            if (slot in domains) return null
                            val input = when (type) {
                                "slider" -> {
                                    if (kind != Kind.NUMBER || !only(row, "type", "label", "var", "min", "max", "step"))
                                        return null
                                    val min = fixed(row["min"]) ?: return null
                                    val max = fixed(row["max"]) ?: return null
                                    val step = (if ("step" in row) fixed(row["step"]) else fixed(1.0)) ?: return null
                                    if (min >= max || step <= 0 || (max - min) % step != 0L) return null
                                    Control.Slider(label, slot, min, max, step)
                                }
                                "checkbox" -> {
                                    if (kind != Kind.BOOLEAN || !only(row, "type", "label", "var")) return null
                                    Control.Checkbox(label, slot)
                                }
                                "choice" -> {
                                    if (kind != Kind.TEXT || !only(row, "type", "label", "var", "options")) return null
                                    val options = (row["options"] as? List<*>)?.takeIf { it.size in 2..8 } ?: return null
                                    val names = options.map { label(it, 64) ?: return null }
                                    if (names.distinct().size != names.size) return null
                                    Control.Choice(label, slot, names)
                                }
                                else -> return null
                            }
                            if (!input.accepts(initial[slot])) return null
                            domains[slot] = input
                            input
                        }
                    }
                    parsed.add(control)
                }
                return App(title, preview, initial, parsed, domains)
            }

            private fun numeric(op: String, a: Double, b: Double): Any? {
                val value = when (op) {
                    "lt" -> return a < b
                    "le" -> return a <= b
                    "add" -> a + b
                    "sub" -> a - b
                    "mul" -> a * b
                    "div" -> a / b
                    "min" -> minOf(a, b)
                    "max" -> maxOf(a, b)
                    else -> return null
                }
                return value.takeIf { kind(it) == Kind.NUMBER }
            }
        }
    }

    companion object {
        const val HTML_BYTES = 128 * 1024
        const val MAX_SOURCE_CHARS = HTML_BYTES * 6 + 1024
        private val opening = Regex("\u0060{3}yc1[ \t]*")
        private val closing = Regex("\u0060{3}[ \t]*")

        fun parse(block: String): ReplyApplicationProgram? {
            if (block.length > MAX_SOURCE_CHARS) return null
            val source = block.replace("\r\n", "\n").removeSuffix("\n")
            val first = source.indexOf('\n')
            val last = source.lastIndexOf('\n')
            if (first < 0 || last <= first || !opening.matches(source.substring(0, first)) ||
                !closing.matches(source.substring(last + 1))) return null
            val data = ReplyApplicationJson.read(source.substring(first + 1, last), depth = 16, nodes = 2200) as? Map<*, *>
                ?: return null
            if ("version" in data && data["version"] != 1.0) return null
            val title = if ("title" in data) (data["title"] as? String)?.takeIf { it.length <= 128 }?.trim()
                ?: return null else ""
            val preview = label(data["preview"], 480) ?: return null
            return when (data["type"]) {
                "app" -> App.read(data, title, preview)
                "html" -> {
                    if (!only(data, "type", "version", "title", "preview", "html")) return null
                    val html = data["html"] as? String ?: return null
                    if (html.isBlank() || !replyApplicationBounded(html, HTML_BYTES)) return null
                    Html(title, preview, html)
                }
                else -> null
            }
        }
    }
}

internal fun replyApplicationBounded(value: String, bytes: Int) =
    value.length <= bytes && value.toByteArray(Charsets.UTF_8).size <= bytes

internal fun replyApplicationValue(value: Any?): String = when (value) {
    null -> "\u65e0\u6709\u6548\u7ed3\u679c"
    is Double -> BigDecimal.valueOf(value).stripTrailingZeros().toPlainString()
    is Boolean -> if (value) "\u662f" else "\u5426"
    else -> value.toString()
}

private fun label(value: Any?, limit: Int) = (value as? String)?.takeIf { it.length <= limit }
    ?.trim()?.takeIf { it.isNotEmpty() }
private fun only(value: Map<*, *>, vararg keys: String) = value.keys.all { it in keys }

internal object ReplyApplicationJson {
    private val number = Regex("-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")

    fun read(source: String, depth: Int, nodes: Int): Any? {
        if (!validLexemes(source)) return null
        return try {
            JsonReader(StringReader(source)).use { reader ->
                reader.isLenient = false
                var remaining = nodes
                fun next(level: Int): Any? {
                    require(level <= depth && --remaining >= 0)
                    return when (reader.peek()) {
                        JsonToken.BEGIN_OBJECT -> linkedMapOf<String, Any?>().also {
                            reader.beginObject()
                            while (reader.hasNext()) {
                                val key = reader.nextName()
                                require(key.length <= 256 && key !in it)
                                it[key] = next(level + 1)
                            }
                            reader.endObject()
                        }
                        JsonToken.BEGIN_ARRAY -> mutableListOf<Any?>().also {
                            reader.beginArray()
                            while (reader.hasNext()) it.add(next(level + 1))
                            reader.endArray()
                        }
                        JsonToken.STRING -> reader.nextString()
                        JsonToken.NUMBER -> reader.nextString().toDouble().also { require(it.isFinite()) }
                        JsonToken.BOOLEAN -> reader.nextBoolean()
                        JsonToken.NULL -> { reader.nextNull(); null }
                        else -> throw IllegalArgumentException("Expected a JSON value")
                    }
                }
                val result = next(0)
                result.takeIf { reader.peek() == JsonToken.END_DOCUMENT }
            }
        } catch (_: IllegalArgumentException) {
            null
        } catch (_: IllegalStateException) {
            null
        } catch (_: java.io.IOException) {
            null
        }
    }

    // Reject Android JsonReader's legacy non-JSON lexemes before structural decoding.
    private fun validLexemes(source: String): Boolean {
        var at = 0
        while (at < source.length) {
            when (val c = source[at++]) {
                ' ', '\t', '\n', '\r', '{', '}', '[', ']', ',', ':' -> Unit
                '"' -> {
                    while (at < source.length && source[at] != '"') {
                        val next = source[at++]
                        if (next < ' ') return false
                        if (next == '\\') when (source.getOrNull(at++)) {
                            '"', '\\', '/', 'b', 'f', 'n', 'r', 't' -> Unit
                            'u' -> repeat(4) {
                                val digit = source.getOrNull(at++) ?: return false
                                if (digit !in '0'..'9' && digit !in 'a'..'f' && digit !in 'A'..'F') return false
                            }
                            else -> return false
                        }
                    }
                    if (at++ >= source.length) return false
                }
                '-', in '0'..'9' -> {
                    val start = at - 1
                    while (at < source.length && source[at] in "0123456789+-.eE") at++
                    if (at - start > 64 || !number.matches(source.substring(start, at))) return false
                }
                't', 'f', 'n' -> {
                    val token = if (c == 't') "true" else if (c == 'f') "false" else "null"
                    if (!source.startsWith(token, at - 1)) return false
                    at += token.length - 1
                }
                else -> return false
            }
        }
        return true
    }
}
