package com.yichen.android

import org.json.JSONObject

internal object MobileOfficeSheets {
    private const val NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    private const val TYPES = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    private const val MAX_CELLS = 20_000
    private val escapedToken = Regex("_(?=[xX][0-9A-Fa-f]{4}_)")
    private val columnNames = Array(128) { index ->
        if (index < 26) ('A' + index).toString()
        else "${'A' + (index / 26 - 1)}${'A' + index % 26}"
    }

    private enum class Kind(val xmlType: String) { TEXT("inlineStr"), NUMBER("n"), BOOLEAN("b"), EMPTY("") }
    private data class Cell(val kind: Kind, val value: String)
    private data class Sheet(val name: String, val rows: List<List<Cell>>)

    fun write(content: JSONObject, archive: MobileOfficeZip) {
        val sheets = sheets(content)
        val workbook = "xl/workbook.xml"
        val parts = sheets.indices.map { "worksheets/sheet${it + 1}.xml" }
        archive.contentTypes(listOf(
            workbook to "$TYPES.sheet.main+xml",
            "xl/styles.xml" to "$TYPES.styles+xml",
        ) + parts.map { "xl/$it" to "$TYPES.worksheet+xml" })
        archive.relationships("_rels/.rels", listOf("officeDocument" to workbook))
        archive.relationships("xl/_rels/workbook.xml.rels",
            parts.map { "worksheet" to it } + ("styles" to "styles.xml"))
        archive.xml(workbook, buildString {
            append("""<workbook xmlns="$NS" xmlns:r="${MobileOfficeZip.OFFICE_RELS}">""")
            append("<bookViews><workbookView/></bookViews><sheets>")
            sheets.forEachIndexed { index, sheet ->
                val id = index + 1
                append("""<sheet name="${spreadsheetText(sheet.name)}" sheetId="$id" r:id="rId$id"/>""")
            }
            append("</sheets></workbook>")
        })
        archive.xml("xl/styles.xml", styles)
        sheets.forEachIndexed { index, sheet -> archive.xml("xl/${parts[index]}", worksheet(sheet.rows)) }
    }

    private fun sheets(content: JSONObject): List<Sheet> {
        val input = MobileOfficeInput()
        input.fields(content, "sheets")
        val array = input.array(content.opt("sheets"), 1, 16)
        val names = mutableListOf<String>()
        var remainingCells = MAX_CELLS
        return List(array.length()) { index ->
            val value = array.opt(index) as? JSONObject ?: invalidOfficeContent()
            input.fields(value, "name", "rows")
            val name = input.string(value.opt("name"), 31, nonblank = true, singleLine = true)
            if (name.length > 31 || name.first() == '\'' || name.last() == '\'' || name.equals("History", true) ||
                name.any { it.isISOControl() || it in "[]:*?/\\" } || names.any { it.equals(name, true) }) invalidOfficeContent()
            names.add(name)
            val rows = input.array(value.opt("rows"), 1, 2000)
            Sheet(name, List(rows.length()) { row ->
                val cells = input.array(rows.opt(row), 1, 128)
                remainingCells -= cells.length()
                if (remainingCells < 0) invalidOfficeContent()
                List(cells.length()) { column ->
                    when (val cell = cells.opt(column)) {
                        null, JSONObject.NULL -> { input.empty(); Cell(Kind.EMPTY, "") }
                        is String -> Cell(Kind.TEXT, input.string(cell, 8192))
                        is Number -> Cell(Kind.NUMBER, input.number(cell))
                        is Boolean -> {
                            input.boolean(cell)
                            Cell(Kind.BOOLEAN, if (cell) "1" else "0")
                        }
                        else -> invalidOfficeContent()
                    }
                }
            })
        }
    }

    // SpreadsheetML decodes literal _xHHHH_ tokens; protect the underscore so text is decoded only once.
    private fun spreadsheetText(value: String): String = officeXmlText(escapedToken.replace(value, "_x005F_"))

    private fun columnWidth(value: String): Int {
        var longest = 0
        var line = 0
        var position = 0
        while (position < value.length) {
            val cp = value.codePointAt(position)
            line = when {
                cp == 10 || cp == 13 -> 0
                cp == 9 -> line + 4
                cp < 0x100 -> line + 1
                else -> line + 2
            }
            longest = maxOf(longest, line)
            if (longest >= 46) break
            position += Character.charCount(cp)
        }
        return (longest + 2).coerceIn(10, 48)
    }

    private fun worksheet(rows: List<List<Cell>>): String = buildString {
        val widths = IntArray(rows.maxOf { it.size }) { 10 }
        rows.forEach { row ->
            row.forEachIndexed { column, cell -> widths[column] = maxOf(widths[column], columnWidth(cell.value)) }
        }
        append("""<worksheet xmlns="$NS"><dimension ref="A1:${columnNames[widths.lastIndex]}${rows.size}"/>""")
        if (rows.size > 1) {
            append("""<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>""")
            append("""<selection pane="bottomLeft" activeCell="A2" sqref="A2"/></sheetView></sheetViews>""")
        }
        append("""<sheetFormatPr defaultRowHeight="17"/><cols>""")
        widths.forEachIndexed { index, width ->
            val column = index + 1
            append("""<col min="$column" max="$column" width="$width" customWidth="1"/>""")
        }
        append("</cols><sheetData>")
        rows.forEachIndexed { index, row ->
            val number = index + 1
            append("""<row r="$number">""")
            row.forEachIndexed { column, cell ->
                append("<c r=\"").append(columnNames[column]).append(number).append('"')
                if (index == 0) append(" s=\"1\"")
                when (cell.kind) {
                    Kind.EMPTY -> append("/>")
                    Kind.TEXT -> append(""" t="${cell.kind.xmlType}"><is><t xml:space="preserve">${spreadsheetText(cell.value)}</t></is></c>""")
                    Kind.NUMBER, Kind.BOOLEAN -> append(""" t="${cell.kind.xmlType}"><v>${cell.value}</v></c>""")
                }
            }
            append("</row>")
        }
        append("</sheetData></worksheet>")
    }

    private val styles = """
        <styleSheet xmlns="$NS">
          <fonts count="2">
            <font><sz val="11"/><color rgb="FF1F2B35"/><name val="Calibri"/><family val="2"/></font>
            <font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/><family val="2"/></font>
          </fonts>
          <fills count="3">
            <fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
            <fill><patternFill patternType="solid"><fgColor rgb="FF155654"/><bgColor indexed="64"/></patternFill></fill>
          </fills>
          <borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
          <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
          <cellXfs count="2">
            <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
            <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFill="1" applyFont="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
          </cellXfs>
          <cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
        </styleSheet>
    """.trimIndent()
}
