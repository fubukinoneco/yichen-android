package com.yichen.android

internal object LocalReplyDocument {
    enum class Format { PARAGRAPH, HEADING, QUOTE, LIST, DISPLAY_MATH, LITERAL }
    enum class Align { START, CENTER, END }

    sealed interface Body {
        data class Text(val text: String, val format: Format = Format.PARAGRAPH, val level: Int = 0) : Body
        data class Code(val raw: String, val text: String, val language: String,
            val closedFence: Boolean = false) : Body {
            fun forDisplay(shared: Boolean): Pair<String, String> {
                val verbatim = language.equals("yc1", ignoreCase = true) || shared && !closedFence
                return (if (verbatim) raw.trimEnd('\n') else text) to
                    (if (shared && verbatim) "" else language)
            }
        }
        data class Table(val headers: List<String>, val rows: List<List<String>>, val align: List<Align>) : Body
        data class Widget(val source: String, val model: LocalReplyExpression) : Body
        data object Rule : Body
        data object Pending : Body
    }

    data class Block(val start: Int, val end: Int, val body: Body)
    data class Snapshot(val normalized: String, val blocks: List<Block>, val sealedTo: Int = 0,
        val sealedCount: Int = 0, val sealedBlocks: Int = 0, val sealedCost: Int = 0)

    const val MAX_LENGTH = 160 * 1024

    // Keep a full rich document in one row. An oversized document must stay
    // literal even after paging: a cut fence is never a new component.
    fun storageParts(text: String): List<String> {
        val part = MAX_LENGTH + 2
        if (text.length <= 2 * part) return listOf(text)
        return buildList {
            var start = 0
            while (text.length - start > 2 * part) {
                var end = start + part
                if (text[end - 1].isHighSurrogate() || text[end - 1] == '\r' && text[end] == '\n') end--
                add(text.substring(start, end))
                start = end
            }
            add(text.substring(start))
        }
    }
    private const val MAX_BLOCKS = 240
    private const val MAX_PARAGRAPH = 32 * 1024
    private const val MAX_WIDGETS = 16
    private const val MAX_VIEW_COST = 560
    private val exactYc = Regex("^\u0060{3}yc1[ \t]*$")
    private val exactClose = Regex("^\u0060{3}[ \t]*$")
    private val heading = Regex("^ {0,3}(#{1,6})(?:[ \t]+|$)(.*)$")
    private val headingEnd = Regex("[ \t]+#+[ \t]*$")
    private val setext = Regex("^ {0,3}(=+|-+)[ \t]*$")
    private val quote = Regex("^ {0,3}>[ \t]?")
    private val list = Regex("^ {0,3}([-+*]|[0-9]{1,9}[.)])[ \t]+(.*)$")
    private val cellRule = Regex(":?-{3,}:?")
    private val rawTag = Regex("^</?([A-Za-z][A-Za-z0-9-]*)(?=[ \t/>]|$)")
    private val rawSpecial = setOf("script", "pre", "style", "textarea")

    // A quote is a label for the original row, not another rich document to parse or execute.
    fun quotePreview(source: String, limit: Int = 72): String {
        val line = source.lineSequence().firstOrNull { it.isNotBlank() }?.trim() ?: return ""
        fence(line)?.let { return if (it.language.equals("yc1", true)) "[图表或互动内容]" else "[代码块]" }
        val title = heading.matchEntire(line)?.groupValues?.get(2)?.replace(headingEnd, "")?.trim() ?: line
        val label = title.removeSurrounding("**").removeSurrounding("__")
        if (label.codePointCount(0, label.length) <= limit) return label
        return label.substring(0, label.offsetByCodePoints(0, limit)).trimEnd() + "…"
    }

    fun parse(source: String, committed: Boolean, previous: Snapshot? = null, allowWidgets: Boolean = true): Snapshot {
        if (source.length > MAX_LENGTH) return Snapshot(source, listOf(
            Block(0, source.length, Body.Text(source, Format.LITERAL))))
        val normalized = source.replace("\r\n", "\n").replace('\r', '\n')
        // A sealed prefix ends after a closed independent yc1 fence. A terminal snapshot always reparses.
        val prefix = previous?.takeUnless { committed || !allowWidgets }?.takeIf { old ->
            old.sealedTo > 0 && normalized.regionMatches(0, old.normalized, 0, old.sealedTo)
        }
        val blocks = prefix?.blocks?.take(prefix.sealedBlocks)?.toMutableList() ?: mutableListOf()
        val floor = prefix?.sealedTo ?: 0
        val lines = lines(normalized, floor)
        var index = 0
        var count = prefix?.sealedCount ?: 0
        var sealedCount = count
        var sealedTo = floor
        var sealedBlocks = blocks.size
        var cost = prefix?.sealedCost ?: 0
        var sealedCost = cost
        fun add(first: Int, stop: Int, body: Body) {
            blocks.add(Block(lines[first].start, lines[stop - 1].end, body))
        }
        fun raw(first: Int, stop: Int) = normalized.substring(lines[first].start, lines[stop - 1].end)

        while (index < lines.size && blocks.size < MAX_BLOCKS) {
            val current = lines[index].text
            val first = index
            if (current.isBlank()) { index++; continue }
            val fenced = fence(current)
            if (fenced != null) {
                var close = index + 1
                while (close < lines.size && !fenced.closes(lines[close].text)) close++
                val closed = close < lines.size
                index = if (closed) close + 1 else close
                val content = normalized.substring(lines[first].end,
                    if (closed) lines[close].start else normalized.length).removeSuffix("\n")
                val whole = raw(first, index)
                val rich = allowWidgets && exactYc.matches(current) && ++count <= MAX_WIDGETS
                val definitive = closed && (lines[close].hasBreak || committed)
                val model = if (rich && definitive && exactClose.matches(lines[close].text))
                    LocalReplyExpression.parse(content) else null
                val weight = model?.let(::weight) ?: 0
                if (model != null && cost + weight <= MAX_VIEW_COST) {
                    cost += weight
                    add(first, index, Body.Widget(whole, model))
                    sealedTo = lines[close].end
                    sealedBlocks = blocks.size
                    sealedCount = count
                    sealedCost = cost
                } else if (!committed && fenced.language.equals("yc1", ignoreCase = true)) {
                    if (!definitive) add(first, index, Body.Pending)
                } else {
                    add(first, index, Body.Code(whole, content, fenced.language, closedFence = closed))
                }
                continue
            }
            val rawEnd = htmlEnd(lines, index)
            if (rawEnd != null) {
                index = rawEnd
                add(first, index, Body.Text(raw(first, index).removeSuffix("\n"), Format.LITERAL))
                continue
            }
            if (indented(current)) {
                while (index < lines.size && (indented(lines[index].text) || lines[index].text.isBlank())) index++
                add(first, index, Body.Code(raw(first, index), lines.subList(first, index)
                    .joinToString("\n") { it.text.removePrefix("    ").removePrefix("\t") }.trimEnd('\n'), ""))
                continue
            }
            tableStart(current, lines.getOrNull(index + 1)?.text)?.let { (headers, align) ->
                index += 2
                val rows = mutableListOf<List<String>>()
                var overflow = false
                while (index < lines.size && !beginsBlock(lines[index].text)) {
                    val row = cells(lines[index].text)?.takeIf { it.size <= headers.size } ?: break
                    if ((rows.size + 1) * headers.size <= 600 && rows.size < 120)
                        rows.add(row + List(headers.size - row.size) { "" })
                    else overflow = true
                    index++
                }
                val weight = headers.size * (1 + minOf(8, rows.size))
                if (overflow || cost + weight > MAX_VIEW_COST) {
                    add(first, index, Body.Text(raw(first, index).removeSuffix("\n"), Format.LITERAL))
                } else {
                    cost += weight
                    add(first, index, Body.Table(headers, rows, align))
                }
            }
            if (index != first) continue
            heading.matchEntire(current)?.let { match ->
                add(first, ++index, Body.Text(match.groupValues[2].replace(headingEnd, ""),
                    Format.HEADING, match.groupValues[1].length))
            }
            if (index != first) continue
            if (!beginsBlock(current)) {
                val underline = lines.getOrNull(first + 1)?.text?.let(setext::matchEntire)
                if (underline != null) {
                    index += 2
                    add(first, index, Body.Text(current, Format.HEADING, if (underline.groupValues[1][0] == '=') 1 else 2))
                    continue
                }
            }
            if (rule(current)) { add(first, ++index, Body.Rule); continue }
            if (quote.containsMatchIn(current)) {
                while (index < lines.size && quote.containsMatchIn(lines[index].text)) index++
                add(first, index, Body.Text(lines.subList(first, index).joinToString("\n") {
                    it.text.replaceFirst(quote, "")
                }, Format.QUOTE))
                continue
            }
            if (list.matches(current)) {
                while (index < lines.size && list.matches(lines[index].text) && !rule(lines[index].text)) index++
                add(first, index, Body.Text(lines.subList(first, index).joinToString("\n") { line ->
                    val item = list.matchEntire(line.text)!!
                    val marker = item.groupValues[1]
                    val text = item.groupValues[2]
                    when {
                        text.startsWith("[ ] ") -> "\u2610 " + text.drop(4)
                        text.startsWith("[x] ", true) -> "\u2611 " + text.drop(4)
                        marker.length == 1 -> "\u2022 $text"
                        else -> "$marker $text"
                    }
                }, Format.LIST))
                continue
            }
            val formula = displayMath(lines, first)
            if (formula != null) {
                index = formula
                add(first, index, Body.Text(raw(first, index).trim(), Format.DISPLAY_MATH))
                continue
            }
            index++
            while (index < lines.size && !beginsBlock(lines[index].text) &&
                tableStart(lines[index].text, lines.getOrNull(index + 1)?.text) == null) index++
            val prose = raw(first, index).removeSuffix("\n")
            add(first, index, Body.Text(prose, if (prose.length > MAX_PARAGRAPH) Format.LITERAL else Format.PARAGRAPH))
        }
        if (index < lines.size) add(index, lines.size, Body.Text(normalized.substring(lines[index].start), Format.LITERAL))
        return Snapshot(normalized, blocks, sealedTo, sealedCount, sealedBlocks, sealedCost)
    }

    private fun weight(model: LocalReplyExpression): Int = when (model) {
        is LocalReplyExpression.Table -> model.headers.size.coerceAtLeast(2) * (1 + minOf(8, model.rows.size))
        is LocalReplyExpression.Group -> model.views.sumOf(::weight)
        is LocalReplyExpression.Chart -> if (model.kind == LocalReplyExpression.ChartKind.PIE) 4 * model.rows.size else 8
        is LocalReplyExpression.Sum -> 5 * model.fields.size
        is LocalReplyExpression.Quiz -> model.options.size + 5
        is LocalReplyExpression.Timeline -> 4 * model.rows.size
        is LocalReplyExpression.Columns -> 2 * model.rows.size
        is LocalReplyAdvanced.Experiment -> 3 * model.sliders.size + 2 * model.views.size
        else -> 8
    }

    fun mediaRefs(source: String): Set<String> = buildSet {
        for (block in parse(source, true).blocks) {
            val model = (block.body as? Body.Widget)?.model as? LocalReplyExpression.Media
            if (model != null) add(model.ref)
        }
    }

    /** Bare SHA-256 digests, in first display occurrence order. The host still proves each one. */
    fun citationRefs(source: String): Set<String> = buildSet {
        for (block in parse(source, true, allowWidgets = false).blocks) addAll(citationRefs(block.body))
    }

    fun citationRefs(body: Body): Set<String> {
        val text = when (body) {
            is Body.Text -> if (body.format in listOf(Format.PARAGRAPH, Format.HEADING, Format.LIST))
                listOf(body.text) else emptyList()
            is Body.Table -> body.headers + body.rows.flatten()
            else -> emptyList()
        }
        return buildSet {
            for (part in text) if (part.contains(LocalReplyInline.CITE_PREFIX)) {
                LocalReplyInline.citations(LocalReplyInline.scan(part)).forEach { add(it.digest) }
            }
        }
    }

    private data class Line(val start: Int, val end: Int, val text: String, val hasBreak: Boolean)
    private fun lines(source: String, start: Int): List<Line> = buildList {
        var position = start
        while (position < source.length) {
            val newline = source.indexOf('\n', position)
            val end = if (newline < 0) source.length else newline
            add(Line(position, if (newline < 0) end else end + 1, source.substring(position, end), newline >= 0))
            position = if (newline < 0) end else end + 1
        }
    }

    private data class Fence(val character: Char, val width: Int, val language: String) {
        fun closes(line: String): Boolean {
            val start = line.indexOfFirst { it != ' ' }
            if (start !in 0..3) return false
            var end = start
            while (end < line.length && line[end] == character) end++
            return end - start >= width && line.substring(end).all { it == ' ' || it == '\t' }
        }
    }

    private fun fence(line: String): Fence? {
        val start = line.indexOfFirst { it != ' ' }
        if (start !in 0..3) return null
        val char = line[start]
        if (char != '\u0060' && char != '~') return null
        var end = start
        while (end < line.length && line[end] == char) end++
        if (end - start < 3) return null
        val info = line.substring(end).trim()
        if (char == '\u0060' && char in info) return null
        return Fence(char, end - start, info.takeWhile { !it.isWhitespace() }.take(40))
    }

    private fun indented(line: String) = line.startsWith("    ") || line.take(4).trimStart(' ').startsWith('\t')

    private fun rule(line: String): Boolean {
        val trimmed = line.trim()
        val mark = trimmed.firstOrNull() ?: return false
        return (mark == '-' || mark == '*' || mark == '_') && trimmed.count { it == mark } >= 3 &&
            trimmed.all { it == mark || it == ' ' || it == '\t' }
    }

    private fun beginsBlock(line: String): Boolean = line.isBlank() || indented(line) || fence(line) != null ||
        heading.matches(line) || quote.containsMatchIn(line) || list.matches(line) || rule(line) ||
        line.trimStart().let { rawTag.containsMatchIn(it) || it.startsWith("<!") || it.startsWith("<?") ||
            it.startsWith("\\[") }

    private fun htmlEnd(lines: List<Line>, first: Int): Int? {
        val line = lines[first].text.trimStart(' ')
        if (lines[first].text.length - line.length > 3) return null
        val finish = when {
            line.startsWith("<!--") -> "-->"
            line.startsWith("<![CDATA[") -> "]]>"
            line.startsWith("<?") -> "?>"
            line.startsWith("<!") -> ">"
            else -> null
        }
        if (finish != null) {
            var i = first
            while (i < lines.size && !lines[i].text.contains(finish)) i++
            return minOf(i + 1, lines.size)
        }
        val tag = rawTag.find(line)?.groupValues?.get(1)?.lowercase() ?: return null
        var i = first
        if (tag in rawSpecial && !line.startsWith("</")) {
            val close = Regex("</" + tag + "[ \t]*>", RegexOption.IGNORE_CASE)
            while (i < lines.size && !close.containsMatchIn(lines[i].text)) i++
            return minOf(i + 1, lines.size)
        }
        do { i++ } while (i < lines.size && !lines[i].text.isBlank())
        return i
    }

    private fun displayMath(lines: List<Line>, first: Int): Int? {
        val line = lines[first].text.trim()
        if (!line.startsWith("\\[")) return null
        if (line.length > 4 && line.endsWith("\\]")) return first + 1
        if (line != "\\[") return null
        var i = first + 1
        var length = 0
        while (i < lines.size && length < 1024 && lines[i].text.trim() != "\\]") {
            if (fence(lines[i].text) != null || lines[i].text.isBlank()) return null
            length += lines[i++].text.length + 1
        }
        return if (i < lines.size && i > first + 1 && length <= 1024 && lines[i].text.trim() == "\\]") i + 1 else null
    }

    private fun tableStart(header: String, separator: String?): Pair<List<String>, List<Align>>? {
        if (separator == null || '|' !in header || beginsBlock(header)) return null
        val headers = cells(header) ?: return null
        val dividers = cells(separator) ?: return null
        if (headers.size != dividers.size || !dividers.all(cellRule::matches)) return null
        return headers to dividers.map {
            when {
                it.startsWith(':') && it.endsWith(':') -> Align.CENTER
                it.endsWith(':') -> Align.END
                else -> Align.START
            }
        }
    }

    private fun cells(line: String): List<String>? {
        if ('|' !in line || line.length > 6600) return null
        val text = line.trim().removePrefix("|")
        val parts = mutableListOf<String>()
        val cell = StringBuilder()
        var i = 0
        var code = 0
        while (i < text.length) {
            val char = text[i]
            if (char == '\\' && text.getOrNull(i + 1) == '|') { cell.append('|'); i += 2; continue }
            if (char == '\u0060') {
                var end = i + 1
                while (text.getOrNull(end) == char) end++
                val width = end - i
                if (code == width) code = 0 else if (code == 0) code = width
                cell.append(text, i, end); i = end; continue
            }
            if (char == '|' && code == 0) {
                parts.add(cell.toString().trim()); cell.clear()
                if (parts.size > 12) return null
            } else cell.append(char)
            i++
        }
        if (!text.endsWith('|') || text.endsWith("\\|") || code != 0) parts.add(cell.toString().trim())
        return parts.takeIf { it.size in 1..12 && it.all { value -> value.length <= 400 } }
    }
}
