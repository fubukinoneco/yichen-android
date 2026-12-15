package com.yichen.android

internal enum class ReplyComposerAction {
    BOLD, ITALIC, STRIKE, INLINE_CODE, INLINE_MATH, DISPLAY_MATH,
    HEADING, QUOTE, BULLET, NUMBERED, CODE_BLOCK, TABLE, CLEAR, UNDO, REDO,
}

internal object ReplyComposerMarkdown {
    data class Selection(val anchor: Int, val focus: Int) {
        val first get() = minOf(anchor, focus)
        val last get() = maxOf(anchor, focus)
        fun directed(start: Int, end: Int) =
            if (anchor <= focus) Selection(start, end) else Selection(end, start)
    }
    data class Edit(val start: Int, val end: Int, val insert: String) {
        val delta get() = insert.length - (end - start)
    }
    data class Plan(val edits: List<Edit>, val selection: Selection) {
        fun applyTo(source: String): String = buildString {
            var cursor = 0
            edits.forEach { edit ->
                append(source, cursor, edit.start)
                append(edit.insert)
                cursor = edit.end
            }
            append(source, cursor, source.length)
        }

        fun inverse(source: String, previous: Selection): Plan {
            var shift = 0
            val reversed = edits.map { edit ->
                val target = edit.start + shift
                shift += edit.delta
                Edit(target, target + edit.insert.length, source.substring(edit.start, edit.end))
            }
            return Plan(merge(reversed), previous)
        }

        fun localReplacements(): List<Edit> {
            val completed = mutableListOf<Edit>()
            return edits.sortedBy { it.delta > 0 }.map { edit ->
                val shift = completed.sumOf { if (it.end <= edit.start) it.delta else 0 }
                completed.add(edit)
                edit.copy(start = edit.start + shift, end = edit.end + shift)
            }
        }
    }
    data class TableLabels(val first: String, val second: String, val cell: String)
    private data class Range(val start: Int, val end: Int) {
        val length get() = end - start
    }
    private data class Pairing(val open: Range, val close: Range)
    private data class Envelope(val open: String, val close: String)

    private const val TICK = '\u0060'
    // Very large selections remain editable; a single formatting tap should not issue thousands
    // of TextWatcher events (some hosts maintain attachment positions per event).
    private const val MAX_EDITS = 160
    private val heading = Regex("#{1,6}[ \t]+")
    private val bullet = Regex("[-+*][ \t]+")
    private val numbered = Regex("[0-9]{1,9}[.)][ \t]+")
    private val quote = Regex(">[ \t]*")
    private val lineActions = listOf(
        ReplyComposerAction.HEADING, ReplyComposerAction.QUOTE,
        ReplyComposerAction.BULLET, ReplyComposerAction.NUMBERED,
    )

    fun selection(text: CharSequence, anchor: Int, focus: Int): Selection {
        val a = if (anchor < 0) text.length else anchor
        val f = if (focus < 0) a else focus
        return Selection(safeOffset(text, a), safeOffset(text, f))
    }

    fun format(source: String, selection: Selection, kind: ReplyComposerAction,
        maxChars: Int, labels: TableLabels, countCodePoints: Boolean = false): Plan? {
        val pick = this.selection(source, selection.anchor, selection.focus)
        val result = when (kind) {
            ReplyComposerAction.BOLD, ReplyComposerAction.ITALIC, ReplyComposerAction.STRIKE,
            ReplyComposerAction.INLINE_CODE, ReplyComposerAction.INLINE_MATH -> inline(source, pick, kind)
            ReplyComposerAction.DISPLAY_MATH, ReplyComposerAction.CODE_BLOCK -> block(source, pick, kind)
            in lineActions -> lines(source, pick, kind)
            ReplyComposerAction.TABLE -> table(source, pick, labels)
            ReplyComposerAction.CLEAR -> clear(source, pick)
            else -> null
        } ?: return null
        if (result.edits.isEmpty() || result.edits.size > MAX_EDITS) return null
        val targetSize = if (countCodePoints) units(result.applyTo(source), true).toLong()
            else source.length.toLong() + result.edits.sumOf { it.delta }
        if (targetSize > maxChars) return null
        return result
    }

    fun paste(source: String, selection: Selection, plain: String, maxChars: Int,
        countCodePoints: Boolean = false): Plan? {
        val pick = this.selection(source, selection.anchor, selection.focus)
        val capacity = remaining(source, pick, maxChars, countCodePoints).coerceAtLeast(0)
        val count = if (countCodePoints)
            plain.offsetByCodePoints(0, minOf(capacity, units(plain, true)))
        else safeOffset(plain, minOf(plain.length, capacity))
        if (count == 0) return null
        val caret = pick.first + count
        return Plan(listOf(Edit(pick.first, pick.last, plain.substring(0, count))), Selection(caret, caret))
    }

    fun remaining(source: String, selection: Selection, maxChars: Int, countCodePoints: Boolean): Int =
        maxChars - units(source, countCodePoints) + (if (countCodePoints)
            source.codePointCount(selection.first, selection.last) else selection.last - selection.first)

    fun units(text: String, countCodePoints: Boolean) =
        if (countCodePoints) text.codePointCount(0, text.length) else text.length

    private fun inline(source: String, selection: Selection, kind: ReplyComposerAction): Plan? {
        var body = Range(selection.first, selection.last)
        if (kind !in listOf(ReplyComposerAction.INLINE_CODE, ReplyComposerAction.INLINE_MATH)) {
            var start = body.start
            var end = body.end
            while (start < end && source[start].isWhitespace()) start++
            while (end > start && source[end - 1].isWhitespace()) end--
            body = Range(start, end)
        }
        val chosen = source.substring(body.start, body.end)
        if (kind == ReplyComposerAction.INLINE_MATH && ('\n' in chosen || '\r' in chosen)) {
            return block(source, selection, ReplyComposerAction.DISPLAY_MATH)
        }
        if (kind != ReplyComposerAction.INLINE_MATH && kind != ReplyComposerAction.INLINE_CODE &&
            ('\n' in chosen || '\r' in chosen)) {
            val edits = mutableListOf<Edit>()
            var start = body.start
            while (start < body.end) {
                val next = source.indexOf('\n', start).takeIf { it >= 0 } ?: body.end
                val end = minOf(body.end, next).let {
                    if (it > start && source[it - 1] == '\r') it - 1 else it
                }
                val pick = Selection(start, end)
                if (source.substring(start, end).isNotBlank()) {
                    val nextEdits = inline(source, pick, kind)?.edits.orEmpty()
                    if (nextEdits.size + edits.size > MAX_EDITS) return null
                    edits.addAll(nextEdits)
                }
                start = next + 1
            }
            return mapped(merge(edits), selection)
        }
        val standard = when (kind) {
            ReplyComposerAction.BOLD -> Envelope("**", "**")
            ReplyComposerAction.ITALIC -> Envelope("*", "*")
            ReplyComposerAction.STRIKE -> Envelope("~~", "~~")
            ReplyComposerAction.INLINE_MATH -> Envelope("\\(", "\\)")
            else -> null
        }
        val alternate = when (kind) {
            ReplyComposerAction.BOLD -> Envelope("__", "__")
            ReplyComposerAction.ITALIC -> Envelope("_", "_")
            else -> null
        }
        val pairing = if (standard != null) listOfNotNull(standard, alternate).firstNotNullOfOrNull {
            paired(source, body, it, it.open.first().takeIf { char -> char != '\\' })
        } else pairedCode(source, body)
        if (pairing != null) return unwrap(pairing, selection)
        val envelope = if (alternate != null &&
            (source.getOrNull(body.start - 1) == '*' || source.getOrNull(body.end) == '*')) alternate
        else standard ?: run {
            val ticks = TICK.toString().repeat(longestTicks(chosen) + 1)
            val pad = if (chosen.startsWith(TICK) || chosen.endsWith(TICK) ||
                chosen.isNotBlank() && chosen.startsWith(' ') && chosen.endsWith(' ')) " " else ""
            Envelope(ticks + pad, pad + ticks)
        }
        return wrap(body, envelope, selection)
    }

    private fun block(source: String, selection: Selection, kind: ReplyComposerAction): Plan {
        val body = Range(selection.first, selection.last)
        val chosen = source.substring(body.start, body.end)
        val existing = if (kind == ReplyComposerAction.CODE_BLOCK) pairedCodeBlock(source, body)
        else paired(source, body, Envelope("\\[\n", "\n\\]")) ?: paired(source, body, Envelope("\\[\n", "\\]"))
        if (existing != null) return unwrap(existing, selection)
        val gap = blockGap(source, body)
        val prefix: String
        val suffix: String
        if (kind == ReplyComposerAction.CODE_BLOCK) {
            val fence = TICK.toString().repeat(maxOf(3, longestTicks(chosen) + 1))
            prefix = fence
            suffix = fence
        } else {
            prefix = "\\["
            suffix = "\\]"
        }
        return wrap(body, Envelope(gap.open + prefix + "\n",
            (if (chosen.endsWith('\n')) "" else "\n") + suffix + gap.close), selection)
    }

    private fun lines(source: String, selection: Selection, kind: ReplyComposerAction): Plan? {
        val ranges = touchedLines(source, selection) ?: return null
        val markers = ranges.map { line ->
            val start = linePrefixStart(source, line)
            val body = source.substring(start, line.end)
            Triple(start, marker(body, kind).orEmpty(), body.isNotBlank())
        }
        val populated = markers.filter { it.third }
        val remove = populated.isNotEmpty() && populated.all { it.second.isNotEmpty() }
        var ordinal = 1
        val edits = markers.mapNotNull { (start, old, hasContent) ->
            if (!hasContent && ranges.size > 1) null
            else {
                val new = if (remove) "" else when (kind) {
                    ReplyComposerAction.HEADING -> "## "
                    ReplyComposerAction.QUOTE -> "> "
                    ReplyComposerAction.NUMBERED -> (ordinal++).toString() + ". "
                    else -> "- "
                }
                if (old == new) null else Edit(start, start + old.length, new)
            }
        }
        return mapped(edits, selection)
    }

    private fun table(source: String, selection: Selection, labels: TableLabels): Plan? {
        val body = Range(selection.first, selection.last)
        val gap = blockGap(source, body)
        val header = gap.open + "| " + labels.first + " | " + labels.second + " |\n| --- | --- |\n"
        val first = body.start + gap.open.length + 2
        val last = first + labels.first.length
        if (body.length == 0) return Plan(listOf(Edit(body.start, body.end,
            header + "| " + labels.cell + " |  |" + gap.close)), Selection(first, last))
        val edits = mutableListOf(Edit(body.start, body.start, header + "| "))
        for (index in body.start until body.end) {
            val char = source[index]
            if (char == '|' || char == '\\') edits.add(Edit(index, index, "\\"))
            else if (char == '\n') {
                val newlineStart = if (index > body.start && source[index - 1] == '\r') index - 1 else index
                edits.add(Edit(newlineStart, newlineStart, " |  |"))
                edits.add(Edit(index + 1, index + 1, "| "))
            }
            if (edits.size >= MAX_EDITS) return null
        }
        edits.add(Edit(body.end, body.end, " |  |" + gap.close))
        return Plan(merge(edits), Selection(first, last))
    }

    private fun clear(source: String, selection: Selection): Plan? {
        val body = Range(selection.first, selection.last)
        val pair = pairedCodeBlock(source, body)
            ?: paired(source, body, Envelope("\\[\n", "\n\\]"))
            ?: paired(source, body, Envelope("\\[\n", "\\]"))
            ?: pairedCode(source, body)
            ?: listOf(Envelope("\\(", "\\)"), Envelope("**", "**"), Envelope("__", "__"),
                Envelope("~~", "~~"), Envelope("*", "*"), Envelope("_", "_")).firstNotNullOfOrNull {
                paired(source, body, it, it.open.first().takeIf { char -> char != '\\' })
            }
        if (pair != null) return unwrap(pair, selection)
        val ranges = touchedLines(source, selection) ?: return null
        if (body.length > 0 && (body.start > ranges.first().start || body.end < ranges.last().end)) return null
        val edits = ranges.mapNotNull { line ->
            val start = linePrefixStart(source, line)
            val text = source.substring(start, line.end)
            val found = lineActions.firstNotNullOfOrNull { marker(text, it) }
            found?.let { Edit(start, start + it.length, "") }
        }
        return mapped(edits, selection)
    }

    private fun marker(line: String, kind: ReplyComposerAction): String? {
        val pattern = when (kind) {
            ReplyComposerAction.HEADING -> heading
            ReplyComposerAction.QUOTE -> quote
            ReplyComposerAction.BULLET -> bullet
            else -> numbered
        }
        return pattern.matchAt(line, 0)?.value
    }

    private fun linePrefixStart(source: String, line: Range): Int {
        var start = line.start
        while (start < line.end && source[start] in " \t") start++
        // Leave intentionally indented code indentation alone; an inserted marker belongs
        // before it rather than inside code syntax.
        return if (start - line.start < 4 && '\t' !in source.substring(line.start, start)) start else line.start
    }

    private fun touchedLines(source: String, selection: Selection): List<Range>? {
        val from = source.lastIndexOf('\n', selection.first - 1) + 1
        val probe = if (selection.last > selection.first && source[selection.last - 1] == '\n')
            selection.last - 1 else selection.last
        val finish = source.indexOf('\n', probe).takeIf { it >= 0 } ?: source.length
        var pos = from
        val result = mutableListOf<Range>()
        while (pos <= finish) {
            val end = source.indexOf('\n', pos).takeIf { it >= 0 } ?: source.length
            result.add(Range(pos, if (end > pos && source[end - 1] == '\r') end - 1 else end))
            if (result.size > MAX_EDITS) return null
            pos = end + 1
        }
        return result
    }

    private fun pairedCode(source: String, body: Range): Pairing? {
        if ('\n' in source.substring(body.start, body.end)) return null
        var opening = 0
        while (source.getOrNull(body.start + opening) == TICK) opening++
        var outside = body.start - if (source.getOrNull(body.start - 1) == ' ') 2 else 1
        val stop = outside
        while (source.getOrNull(outside) == TICK) outside--
        return listOf(opening, stop - outside).distinct().filter { it > 0 }.firstNotNullOfOrNull { width ->
            val ticks = TICK.toString().repeat(width)
            listOf(Envelope(ticks + " ", " " + ticks), Envelope(ticks, ticks)).firstNotNullOfOrNull envelope@{
                val match = paired(source, body, it, TICK) ?: return@envelope null
                val payload = source.substring(match.open.end, match.close.start)
                if (longestTicks(payload) < width) match else null
            }
        }
    }

    private fun pairedCodeBlock(source: String, body: Range): Pairing? {
        val start = source.lastIndexOf('\n', body.start - 2) + 1
        val outside = if (source.getOrNull(body.start - 1) == '\n')
            source.substring(start, body.start - 1).takeIf { it.length >= 3 && it.all { char -> char == TICK } }
        else null
        val inside = source.substring(body.start, body.end).takeWhile { it == TICK }.takeIf { it.length >= 3 }
        return listOfNotNull(outside, inside).distinct().firstNotNullOfOrNull { fence ->
            val pairing = paired(source, body, Envelope(fence + "\n", "\n" + fence))
                ?: paired(source, body, Envelope(fence + "\n", fence))
            pairing?.takeIf {
                (it.open.start == 0 || source[it.open.start - 1] == '\n') &&
                    (it.close.end == source.length || source[it.close.end] == '\n') &&
                    '\n' == source.getOrNull(it.close.end - fence.length - 1) &&
                    source.substring(it.open.end, it.close.start).lineSequence().none { line -> line == fence }
            }
        }
    }

    private fun paired(source: String, body: Range, tokens: Envelope, exactRun: Char? = null): Pairing? {
        fun at(start: Int, closeStart: Int): Pairing? {
            val end = closeStart + tokens.close.length
            val inner = start + tokens.open.length
            if (start < 0 || inner > closeStart || end > source.length ||
                !source.startsWith(tokens.open, start) || !source.startsWith(tokens.close, closeStart) ||
                escaped(source, start) || escaped(source, closeStart)) return null
            if (inner == closeStart) {
                if (exactRun != null && (source.getOrNull(start - 1) == exactRun ||
                        source.getOrNull(end) == exactRun)) return null
                return Pairing(Range(start, inner), Range(closeStart, end))
            }
            if (exactRun != null && (source.getOrNull(start - 1) == exactRun ||
                source.getOrNull(end) == exactRun ||
                tokens.open.last() == exactRun && source.getOrNull(inner) == exactRun ||
                tokens.close.first() == exactRun && source.getOrNull(closeStart - 1) == exactRun)) return null
            val emphasis = exactRun in listOf('*', '_', '~')
            if (emphasis && (source[inner].isWhitespace() || source[closeStart - 1].isWhitespace() ||
                    source.substring(inner, closeStart).contains('\n'))) return null
            if (emphasis || tokens.open.startsWith('\\')) {
                var earlier = source.indexOf(tokens.close.trimStart('\n'), inner)
                while (earlier in inner until closeStart) {
                    if (!escaped(source, earlier) && (!emphasis ||
                            source.getOrNull(earlier - 1) != exactRun &&
                            source.getOrNull(earlier + tokens.close.length) != exactRun)) return null
                    earlier = source.indexOf(tokens.close.trimStart('\n'), earlier + 1)
                }
            }
            return Pairing(Range(start, inner), Range(closeStart, end))
        }
        return at(body.start - tokens.open.length, body.end)
            ?: if (body.length > 0) at(body.start, body.end - tokens.close.length) else null
    }

    private fun escaped(source: String, at: Int): Boolean {
        var offset = at - 1
        while (source.getOrNull(offset) == '\\') offset--
        return (at - offset - 1) % 2 != 0
    }

    private fun unwrap(pairing: Pairing, selection: Selection): Plan = mapped(
        listOf(Edit(pairing.open.start, pairing.open.end, ""), Edit(pairing.close.start, pairing.close.end, "")),
        selection,
    )

    private fun wrap(body: Range, envelope: Envelope, selection: Selection): Plan {
        val start = body.start + envelope.open.length
        val edits = if (body.length == 0) listOf(Edit(body.start, body.end, envelope.open + envelope.close))
            else listOf(Edit(body.start, body.start, envelope.open), Edit(body.end, body.end, envelope.close))
        return Plan(edits, selection.directed(start, start + body.length))
    }

    private fun mapped(edits: List<Edit>, selection: Selection): Plan {
        fun offset(at: Int, after: Boolean): Int {
            var shift = 0
            for (edit in edits) {
                if (at < edit.start || at == edit.start && !after) break
                if (at <= edit.end) return edit.start + shift + edit.insert.length
                shift += edit.delta
            }
            return at + shift
        }
        val from = offset(selection.first, true)
        val to = offset(selection.last, selection.first == selection.last ||
            edits.none { it.start == selection.last && it.end == selection.last })
        return Plan(edits, selection.directed(minOf(from, to), maxOf(from, to)))
    }

    private fun merge(edits: List<Edit>): List<Edit> {
        val result = mutableListOf<Edit>()
        for (edit in edits) {
            val last = result.lastOrNull()
            if (last != null && edit.start == last.end) {
                result[result.lastIndex] = Edit(last.start, edit.end, last.insert + edit.insert)
            } else {
                result.add(edit)
            }
        }
        return result
    }

    private fun blockGap(source: String, body: Range): Envelope {
        val before = when {
            body.start == 0 || source.getOrNull(body.start - 1) == '\n' &&
                source.getOrNull(body.start - 2) == '\n' -> ""
            source.getOrNull(body.start - 1) == '\n' -> "\n"
            else -> "\n\n"
        }
        val after = when {
            body.end == source.length || source.getOrNull(body.end) == '\n' &&
                source.getOrNull(body.end + 1) == '\n' -> ""
            source.getOrNull(body.end) == '\n' || source.getOrNull(body.end) == '\r' &&
                source.getOrNull(body.end + 1) == '\n' -> "\n"
            else -> "\n\n"
        }
        return Envelope(before, after)
    }

    private fun longestTicks(text: String): Int {
        var longest = 0
        var current = 0
        for (char in text) {
            if (char == TICK) longest = maxOf(longest, ++current) else current = 0
        }
        return longest
    }

    private fun safeOffset(text: CharSequence, position: Int): Int = position.coerceIn(0, text.length).let {
        if (it in 1 until text.length && text[it].isLowSurrogate() && text[it - 1].isHighSurrogate()) it - 1 else it
    }
}
