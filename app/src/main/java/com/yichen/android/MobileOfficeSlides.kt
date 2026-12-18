package com.yichen.android

import org.json.JSONObject

internal object MobileOfficeSlides {
    private const val P = "http://schemas.openxmlformats.org/presentationml/2006/main"
    private const val A = "http://schemas.openxmlformats.org/drawingml/2006/main"
    private const val TYPES = "application/vnd.openxmlformats-officedocument.presentationml"
    private const val THEME = "application/vnd.openxmlformats-officedocument.theme+xml"
    private const val EMU_PER_POINT = 12_700
    private const val PAGE_WIDTH = 960
    private const val PAGE_HEIGHT = 540
    private const val BOX_X = 48
    private const val BOX_WIDTH = PAGE_WIDTH - 2 * BOX_X
    private const val TITLE_Y = 42
    private const val TITLE_HEIGHT = 94
    private const val BODY_Y = 154
    private const val BODY_HEIGHT = 344
    private const val TAB_POINTS = 36
    private const val NAMESPACES = "xmlns:p=\"$P\" xmlns:a=\"$A\" xmlns:r=\"${MobileOfficeZip.OFFICE_RELS}\""
    private const val GROUP = """
        <p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
        <p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>
          <a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
    """
    private const val COLOR_MAP_OVERRIDE = "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>"

    private data class Slide(val title: String, val lines: List<String>, val titleSize: Int, val bodySize: Int)

    fun write(content: JSONObject, archive: MobileOfficeZip) {
        val slides = slides(content)
        val presentation = "ppt/presentation.xml"
        val master = "slideMasters/slideMaster1.xml"
        val layout = "slideLayouts/slideLayout1.xml"
        val theme = "theme/theme1.xml"
        val parts = slides.indices.map { "slides/slide${it + 1}.xml" }
        archive.contentTypes(listOf(
            presentation to "$TYPES.presentation.main+xml",
            "ppt/$master" to "$TYPES.slideMaster+xml",
            "ppt/$layout" to "$TYPES.slideLayout+xml",
            "ppt/$theme" to THEME,
        ) + parts.map { "ppt/$it" to "$TYPES.slide+xml" })
        archive.relationships("_rels/.rels", listOf("officeDocument" to presentation))
        archive.relationships("ppt/_rels/presentation.xml.rels", listOf("slideMaster" to master) +
            parts.map { "slide" to it })
        archive.relationships("ppt/slideMasters/_rels/slideMaster1.xml.rels",
            listOf("slideLayout" to "../$layout", "theme" to "../$theme"))
        archive.relationships("ppt/slideLayouts/_rels/slideLayout1.xml.rels", listOf("slideMaster" to "../$master"))
        archive.xml(presentation, buildString {
            append("""<p:presentation $NAMESPACES>""")
            append("""<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>""")
            slides.indices.forEach { append("""<p:sldId id="${256 + it}" r:id="rId${2 + it}"/>""") }
            append("""</p:sldIdLst><p:sldSz cx="${PAGE_WIDTH * EMU_PER_POINT}" cy="${PAGE_HEIGHT * EMU_PER_POINT}"/>""")
            append("""<p:notesSz cx="6858000" cy="9144000"/></p:presentation>""")
        })
        archive.xml("ppt/$master", masterXml)
        archive.xml("ppt/$layout", layoutXml)
        archive.xml("ppt/$theme", themeXml)
        slides.forEachIndexed { index, slide ->
            archive.xml("ppt/${parts[index]}", slideXml(slide))
            archive.relationships("ppt/slides/_rels/slide${index + 1}.xml.rels", listOf("slideLayout" to "../$layout"))
        }
    }

    private fun slides(content: JSONObject): List<Slide> {
        val input = MobileOfficeInput()
        input.fields(content, "slides")
        val array = input.array(content.opt("slides"), 1, 60)
        return List(array.length()) { index ->
            val item = array.opt(index) as? JSONObject ?: invalidOfficeContent()
            input.fields(item, "title", "text")
            val title = input.string(item.opt("title"), 80, nonblank = true, singleLine = true)
            val lines = officeParagraphs(input.string(item.opt("text"), 1200))
            Slide(title, lines,
                fit(listOf(title), TITLE_HEIGHT, 34, 30, 26, 22),
                fit(lines, BODY_HEIGHT, 22, 20, 18, 16, 14, 12))
        }
    }

    private fun fit(paragraphs: List<String>, height: Int, vararg sizes: Int): Int {
        for (size in sizes) {
            val maxLines = (height - 7) * 100 / lineHeight(size)
            var lines = 0
            for (paragraph in paragraphs) {
                lines += visualLines(paragraph, size, maxLines)
                if (lines > maxLines) break
            }
            if (lines <= maxLines) return size
        }
        // Do not silently truncate or generate unreadably small text for a dense slide.
        invalidOfficeContent()
    }

    private fun lineHeight(size: Int) = size * 128

    private fun visualLines(text: String, font: Int, limit: Int): Int {
        // Conservative width per glyph, plus room for punctuation, fallback fonts, and wrap differences.
        val width = (BOX_WIDTH - 28) * 100
        var lines = 1
        var used = 0
        var word = 0
        fun place(advance: Int) {
            if (advance > width) lines = limit + 1
            else if (used + advance > width) { lines++; used = advance }
            else used += advance
        }
        var position = 0
        while (position < text.length && lines <= limit) {
            val cp = text.codePointAt(position)
            val separator = cp == 0x85 || cp == 0x2028 || cp == 0x2029
            val space = cp == 0x20 || cp == 9 || cp == 0x3000
            val ideograph = cp in 0x2e80..0x9fff || cp in 0xac00..0xd7a3 || cp in 0xf900..0xfaff ||
                cp in 0xff00..0xffef || cp in 0x1f000..0x1faff || cp in 0x20000..0x323af
            if (separator || space || ideograph) {
                place(word)
                word = 0
                when {
                    separator -> { used = 0; lines++ }
                    cp == 9 -> place(TAB_POINTS * 100)
                    cp == 0x20 -> place(font * 60)
                    else -> place(font * 114)
                }
            } else word += font * if (cp <= 0x7f) 100 else 116
            position += Character.charCount(cp)
        }
        place(word)
        return lines
    }

    private fun slideXml(slide: Slide): String = buildString {
        append("""<p:sld $NAMESPACES><p:cSld><p:spTree>$GROUP""")
        textBox(2, "Title", TITLE_Y, TITLE_HEIGHT, listOf(slide.title), slide.titleSize, "204645", bold = true)
        textBox(3, "Body", BODY_Y, BODY_HEIGHT, slide.lines, slide.bodySize, "1F2B35", bold = false)
        append("</p:spTree></p:cSld>$COLOR_MAP_OVERRIDE</p:sld>")
    }

    private fun StringBuilder.textBox(id: Int, name: String, top: Int, height: Int, paragraphs: List<String>,
        font: Int, color: String, bold: Boolean) {
        append("""<p:sp><p:nvSpPr><p:cNvPr id="$id" name="$name"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr>""")
        append("""<a:xfrm><a:off x="${BOX_X * EMU_PER_POINT}" y="${top * EMU_PER_POINT}"/>""")
        append("""<a:ext cx="${BOX_WIDTH * EMU_PER_POINT}" cy="${height * EMU_PER_POINT}"/></a:xfrm>""")
        append("""<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/><a:ln><a:noFill/></a:ln></p:spPr>""")
        append("""<p:txBody><a:bodyPr wrap="square" lIns="0" tIns="0" rIns="0" bIns="0" anchor="t"><a:noAutofit/></a:bodyPr><a:lstStyle/>""")
        val attributes = "lang=\"zh-CN\" sz=\"${font * 100}\" b=\"${if (bold) 1 else 0}\""
        val appearance = """<a:solidFill><a:srgbClr val="$color"/></a:solidFill>$fontTypes"""
        for (line in paragraphs) {
            append("""<a:p><a:pPr defTabSz="${TAB_POINTS * EMU_PER_POINT}"><a:lnSpc><a:spcPts val="${lineHeight(font)}"/></a:lnSpc>""")
            append("""<a:spcBef><a:spcPts val="0"/></a:spcBef><a:spcAft><a:spcPts val="0"/></a:spcAft><a:buNone/></a:pPr>""")
            if (line.isNotEmpty()) append("""<a:r><a:rPr $attributes>$appearance</a:rPr><a:t>${officeXmlText(line)}</a:t></a:r>""")
            append("""<a:endParaRPr $attributes>$appearance</a:endParaRPr></a:p>""")
        }
        append("</p:txBody></p:sp>")
    }

    private val masterXml = """
        <p:sldMaster $NAMESPACES>
          <p:cSld name="Yichen">
            <p:bg><p:bgPr><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>
            <p:spTree>$GROUP</p:spTree>
          </p:cSld>
          <p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2"
            accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>
          <p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>
          <p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles>
        </p:sldMaster>
    """.trimIndent()

    private val layoutXml = """
        <p:sldLayout $NAMESPACES type="blank" preserve="1">
          <p:cSld name="Blank"><p:spTree>$GROUP</p:spTree></p:cSld>$COLOR_MAP_OVERRIDE
        </p:sldLayout>
    """.trimIndent()

    private const val fontTypes = """<a:latin typeface="Arial"/><a:ea typeface="Microsoft YaHei"/><a:cs typeface="Arial"/>"""

    private val themeXml = buildString {
        append("""<a:theme xmlns:a="$A" name="Yichen"><a:themeElements><a:clrScheme name="Yichen">""")
        val colors = listOf("dk1" to "1F2B35", "lt1" to "FFFFFF", "dk2" to "204645", "lt2" to "F2F6F5",
            "accent1" to "155654", "accent2" to "BA641F", "accent3" to "436BA2", "accent4" to "686B3F",
            "accent5" to "365359", "accent6" to "985E6B", "hlink" to "245990", "folHlink" to "6B4665")
        for ((name, color) in colors) append("""<a:$name><a:srgbClr val="$color"/></a:$name>""")
        append("""</a:clrScheme><a:fontScheme name="Yichen"><a:majorFont>$fontTypes</a:majorFont>""")
        append("""<a:minorFont>$fontTypes</a:minorFont></a:fontScheme><a:fmtScheme name="Yichen">""")
        val fill = """<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>"""
        append("<a:fillStyleLst>${fill.repeat(3)}</a:fillStyleLst><a:lnStyleLst>")
        for (width in listOf(9525, 12700, 19050)) append("""<a:ln w="$width">$fill<a:prstDash val="solid"/></a:ln>""")
        append("</a:lnStyleLst><a:effectStyleLst>")
        repeat(3) { append("<a:effectStyle><a:effectLst/></a:effectStyle>") }
        append("</a:effectStyleLst><a:bgFillStyleLst>${fill.repeat(3)}</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>")
    }
}
