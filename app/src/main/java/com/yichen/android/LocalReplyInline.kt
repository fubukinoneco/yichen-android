package com.yichen.android

internal object LocalReplyInline {
    const val CITE_PREFIX = "[[cite:web-source:"
    private val citation = Regex("\\[\\[cite:web-source:([0-9a-f]{64})]]")
    private val htmlTag = Regex("</?([A-Za-z][A-Za-z0-9-]*)(?=[ \t/>])[^<>\n]{0,400}>")
    private val escape = """!"#$%&'()*+,-./:;<=>?@[\]^_`{|}~"""
    private const val MAX_LENGTH = 32 * 1024

    enum class Style { STRONG, EMPHASIS, STRIKE }
    enum class Script { BASE, SUPER, SUB }
    data class Symbol(val text: String, val script: Script = Script.BASE)
    sealed interface Part {
        data class Text(val value: String) : Part
        data class Styled(val style: Style, val content: List<Part>) : Part
        data class Code(val value: String) : Part
        data class Citation(val digest: String, val raw: String) : Part
        data class Math(val symbols: List<Symbol>) : Part
    }

    fun scan(source: String): List<Part> {
        if (source.isEmpty()) return emptyList()
        if (source.length > MAX_LENGTH) return listOf(Part.Text(source))
        val scanner = Scanner(source)
        val result = scanner.scan(0, source.length, 0)
        return if (scanner.work < 0) listOf(Part.Text(source)) else result
    }

    private class Scanner(private val source: String) {
        var work = source.length * 12 + 1024

        fun scan(start: Int, end: Int, depth: Int): List<Part> {
            val parts = mutableListOf<Part>()
            val text = StringBuilder()
            fun emit(part: Part) {
                if (text.isNotEmpty()) { parts.add(Part.Text(text.toString())); text.clear() }
                parts.add(part)
            }
            var i = start
            while (i < end && work-- >= 0) {
                val char = source[i]
                if (char == '\\' && i + 1 < end) {
                    val second = source[i + 1]
                    if (source.startsWith(CITE_PREFIX, i + 1)) {
                        val escaped = citation.matchAt(source, i + 1)
                        if (escaped != null && escaped.range.last < end) {
                            text.append(escaped.value); i = escaped.range.last + 1; continue
                        }
                    }
                    if (second == '(' || second == '[') {
                        val close = if (second == '(') "\\)" else "\\]"
                        val stop = seek(close, i + 2, minOf(end, i + 1026), second == '[')
                        if (stop >= 0) {
                            val raw = source.substring(i, stop + 2)
                            val symbols = formula(source.substring(i + 2, stop))
                            emit(if (symbols == null) Part.Text(raw) else Part.Math(symbols))
                            i = stop + 2
                            continue
                        }
                    } else if (second in escape) {
                        text.append(second); i += 2; continue
                    }
                }
                if (char == '\u0060') {
                    val begin = run(i, end, char)
                    val width = begin - i
                    val stop = ticks(begin, end, width)
                    if (stop >= 0) {
                        val raw = source.substring(begin, stop)
                        val code = if (raw.startsWith(' ') && raw.endsWith(' ') && raw.isNotBlank())
                            raw.drop(1).dropLast(1) else raw
                        emit(Part.Code(code))
                        i = stop + width
                        continue
                    }
                    // Malformed code is literal; markers in the attempted example are not authorized links.
                    val lineEnd = stopLine(begin, end)
                    text.append(source, i, lineEnd)
                    i = lineEnd
                    continue
                }
                if (char == '[' || char == '!' && source.getOrNull(i + 1) == '[') {
                    val mark = if (char == '[' && source.startsWith(CITE_PREFIX, i)) citation.matchAt(source, i) else null
                    if (mark != null && mark.range.last < end) {
                        val after = mark.range.last + 1
                        val next = beforeHorizontalEnd(after, end)
                        val linking = source.getOrNull(next) in listOf('(', ':') ||
                            source.getOrNull(next) == '[' && !source.startsWith(CITE_PREFIX, next)
                        if (!linking) {
                            emit(Part.Citation(mark.groupValues[1], mark.value)); i = after; continue
                        }
                    }
                    val open = if (char == '!') i + 1 else i
                    val finish = bracket(open, end)
                    text.append(source, i, finish)
                    i = finish
                    continue
                }
                if (char == '<') {
                    val finish = html(i, end)
                    if (finish > i) {
                        text.append(source, i, finish); i = finish; continue
                    }
                }
                if (depth < 5 && (char == '*' || char == '_' || char == '~')) {
                    val width = if (i + 1 < end && source[i + 1] == char) 2 else 1
                    val delimiter = source.substring(i, i + width)
                    val intraword = char == '_' && i > start && source[i - 1].isLetterOrDigit()
                    val inner = i + width
                    if (!intraword && (char != '~' || width == 2) && inner < end && !source[inner].isWhitespace()) {
                        val stop = emphasisClose(delimiter, inner, end)
                        if (stop >= 0) {
                            val style = if (char == '~') Style.STRIKE else if (width == 2) Style.STRONG else Style.EMPHASIS
                            emit(Part.Styled(style, scan(inner, stop, depth + 1)))
                            i = stop + width
                            continue
                        }
                    }
                }
                text.append(char)
                i++
            }
            if (text.isNotEmpty()) parts.add(Part.Text(text.toString()))
            return parts
        }

        private fun seek(needle: String, from: Int, end: Int, multiline: Boolean = false, ignoreCase: Boolean = false): Int {
            for (position in from..(end - needle.length)) {
                if (work-- < 0 || !multiline && source[position] == '\n') return -1
                if (source.regionMatches(position, needle, 0, needle.length, ignoreCase) &&
                    (position == 0 || source[position - 1] != '\\' || needle.startsWith('\\'))) return position
            }
            return -1
        }

        private fun emphasisClose(delimiter: String, start: Int, end: Int): Int {
            var i = start
            while (i < end && work-- >= 0) {
                when (source[i]) {
                    '\n' -> return -1
                    '\\' -> i += 2
                    '\u0060' -> {
                        val begin = run(i, end, '\u0060')
                        val stop = ticks(begin, end, begin - i)
                        if (stop < 0) return -1
                        i = stop + (begin - i)
                    }
                    '[' -> i = bracket(i, end)
                    '<' -> i = maxOf(i + 1, html(i, end))
                    else -> {
                        if (i > start && i + delimiter.length <= end && !source[i - 1].isWhitespace() &&
                            source.startsWith(delimiter, i) && (delimiter[0] != '_' ||
                                source.getOrNull(i + delimiter.length)?.isLetterOrDigit() != true)) return i
                        i++
                    }
                }
            }
            return -1
        }

        private fun ticks(start: Int, end: Int, width: Int): Int {
            var i = start
            while (i < end && work-- >= 0) {
                if (source[i] != '\u0060') { i++; continue }
                val next = run(i, end, '\u0060')
                if (next - i == width) return i
                i = next
            }
            return -1
        }

        private fun run(start: Int, end: Int, char: Char): Int {
            var i = start
            while (i < end && source[i] == char && work-- >= 0) i++
            return i
        }

        private fun stopLine(start: Int, end: Int): Int {
            var i = start
            while (i < end && source[i] != '\n' && work-- >= 0) i++
            return i
        }

        private fun beforeHorizontalEnd(start: Int, end: Int): Int {
            var i = start
            while (i < end && (source[i] == ' ' || source[i] == '\t') && work-- >= 0) i++
            return i
        }

        private fun bracket(start: Int, end: Int): Int {
            val lineEnd = stopLine(start, end)
            val after = balanced(start, lineEnd, '[', ']') ?: return lineEnd
            val next = beforeHorizontalEnd(after, lineEnd)
            return when (source.getOrNull(next)) {
                '(' -> balanced(next, lineEnd, '(', ')') ?: lineEnd
                '[' -> balanced(next, lineEnd, '[', ']') ?: lineEnd
                ':' -> lineEnd
                else -> after
            }
        }

        private fun balanced(start: Int, end: Int, open: Char, close: Char): Int? {
            var depth = 0
            var i = start
            while (i < end && work-- >= 0) {
                when (source[i]) {
                    '\\' -> i++
                    open -> depth++
                    close -> if (--depth == 0) return i + 1
                }
                i++
            }
            return null
        }

        private fun html(start: Int, end: Int): Int {
            if (source.startsWith("<!--", start)) {
                val close = seek("-->", start + 4, end, multiline = true)
                return if (close < 0) end else close + 3
            }
            val tag = htmlTag.matchAt(source, start) ?: return start
            val after = tag.range.last + 1
            if (after > end || tag.value.startsWith("</") || tag.value.endsWith("/>")) return minOf(end, after)
            val closing = "</" + tag.groupValues[1]
            val stop = seek(closing, after, end, multiline = true, ignoreCase = true)
            if (stop < 0) return stopLine(after, end)
            val finish = seek(">", stop + closing.length, end)
            return if (finish < 0) end else finish + 1
        }
    }

    // A deliberately small, data-only subset. Unsupported TeX is kept in its original delimiters.
    private val commands = mapOf(
        "alpha" to "\u03b1", "beta" to "\u03b2", "gamma" to "\u03b3", "delta" to "\u03b4",
        "theta" to "\u03b8", "lambda" to "\u03bb", "mu" to "\u03bc", "pi" to "\u03c0",
        "sigma" to "\u03c3", "phi" to "\u03c6", "omega" to "\u03c9", "Delta" to "\u0394",
        "Sigma" to "\u03a3", "Omega" to "\u03a9", "times" to "\u00d7", "cdot" to "\u22c5",
        "div" to "\u00f7", "pm" to "\u00b1", "leq" to "\u2264", "geq" to "\u2265",
        "neq" to "\u2260", "approx" to "\u2248", "infty" to "\u221e", "sum" to "\u2211",
        "prod" to "\u220f", "int" to "\u222b", "to" to "\u2192", "in" to "\u2208",
        "left" to "", "right" to "",
    )

    fun formula(value: String): List<Symbol>? {
        if (value.isBlank() || value.length > 1024) return null
        val parser = Formula(value.trim())
        val symbols = parser.run()
        return symbols.takeIf { parser.done() && it.isNotEmpty() }
    }

    private class Formula(private val value: String) {
        private var i = 0
        private var valid = true
        fun done() = valid && i == value.length
        fun run(): List<Symbol> = tokens(Script.BASE, 0)

        private fun tokens(script: Script, depth: Int): List<Symbol> = buildList {
            if (depth > 8) { valid = false; return@buildList }
            while (valid && i < value.length && value[i] != '}') addAll(token(script, depth))
        }

        private fun argument(script: Script, depth: Int): List<Symbol> {
            if (depth > 8) { valid = false; return emptyList() }
            while (value.getOrNull(i)?.isWhitespace() == true) i++
            if (value.getOrNull(i) != '{') {
                if (i >= value.length || value[i] in "_^}") { valid = false; return emptyList() }
                return token(script, depth)
            }
            i++
            val body = tokens(script, depth)
            if (value.getOrNull(i) != '}' || body.isEmpty()) valid = false else i++
            return body
        }

        private fun token(script: Script, depth: Int): List<Symbol> {
            val char = value[i++]
            return when (char) {
                '^', '_' -> if (script == Script.BASE) argument(if (char == '^') Script.SUPER else Script.SUB, depth + 1)
                    else { valid = false; emptyList() }
                '{' -> { i--; argument(script, depth + 1) }
                '\\' -> {
                    val start = i
                    while (value.getOrNull(i)?.let { it in 'A'..'Z' || it in 'a'..'z' } == true) i++
                    val command = value.substring(start, i)
                    when {
                        command == "frac" -> {
                            val a = argument(script, depth + 1)
                            val b = argument(script, depth + 1)
                            listOf(Symbol("(", script)) + a + Symbol(")\u2044(", script) + b + Symbol(")", script)
                        }
                        command == "sqrt" -> listOf(Symbol("\u221a(", script)) +
                            argument(script, depth + 1) + Symbol(")", script)
                        command in commands -> listOf(Symbol(commands.getValue(command), script))
                        command.isEmpty() && value.getOrNull(i) in listOf('%', '{', '}', '_', '#', ' ', ',') ->
                            listOf(Symbol(value[i++].toString(), script))
                        else -> { valid = false; emptyList() }
                    }
                }
                else -> listOf(Symbol(if (char.isWhitespace()) " " else char.toString(), script))
            }
        }
    }

    fun citations(parts: List<Part>): Sequence<Part.Citation> = parts.asSequence().flatMap {
        when (it) {
            is Part.Citation -> sequenceOf(it)
            is Part.Styled -> citations(it.content)
            else -> emptySequence()
        }
    }
}
