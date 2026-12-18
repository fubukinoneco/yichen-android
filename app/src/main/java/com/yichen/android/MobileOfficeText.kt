package com.yichen.android

import org.json.JSONObject

internal object MobileOfficeText {
    private const val MIME = "application/vnd.oasis.opendocument.text"
    private const val OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
    private const val TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
    private const val STYLE = "urn:oasis:names:tc:opendocument:xmlns:style:1.0"
    private const val FO = "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
    private const val MANIFEST = "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"

    fun write(content: JSONObject, archive: MobileOfficeZip) {
        val input = MobileOfficeInput()
        input.fields(content, "title", "text")
        val title = input.string(content.opt("title"), 120, nonblank = true, singleLine = true)
        val body = input.string(content.opt("text"), 20_000, nonblank = true)
        archive.stored("mimetype", MIME.toByteArray(Charsets.US_ASCII))
        archive.xml("content.xml", buildString {
            append("""<office:document-content xmlns:office="$OFFICE" xmlns:text="$TEXT" office:version="1.2">""")
            append("""<office:body><office:text><text:h text:style-name="Title" text:outline-level="1">""")
            paragraphText(title)
            append("</text:h>")
            for (paragraph in officeParagraphs(body)) {
                append("""<text:p text:style-name="Body">""")
                paragraphText(paragraph)
                append("</text:p>")
            }
            append("</office:text></office:body></office:document-content>")
        })
        archive.xml("styles.xml", styles)
        archive.xml("META-INF/manifest.xml", """
            <manifest:manifest xmlns:manifest="$MANIFEST" manifest:version="1.2">
              <manifest:file-entry manifest:full-path="/" manifest:media-type="$MIME" manifest:version="1.2"/>
              <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>
              <manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>
            </manifest:manifest>
        """.trimIndent())
    }

    private fun StringBuilder.paragraphText(text: String) {
        // ODF collapses bare spaces; explicit space/tab elements preserve indentation and trailing blanks.
        var cursor = 0
        while (cursor < text.length) {
            val start = cursor
            when (text[cursor]) {
                '\t' -> { append("<text:tab/>"); cursor++ }
                ' ' -> {
                    while (cursor < text.length && text[cursor] == ' ') cursor++
                    val count = cursor - start
                    if (count == 1) append("<text:s/>") else append("""<text:s text:c="$count"/>""")
                }
                else -> {
                    while (cursor < text.length && text[cursor] != ' ' && text[cursor] != '\t') cursor++
                    append(officeXmlText(text.substring(start, cursor)))
                }
            }
        }
    }

    private val styles = """
        <office:document-styles xmlns:office="$OFFICE" xmlns:style="$STYLE" xmlns:fo="$FO" office:version="1.2">
          <office:styles>
            <style:style style:name="Title" style:family="paragraph" style:master-page-name="Standard">
              <style:paragraph-properties fo:margin-bottom="0.45cm" fo:keep-with-next="always"/>
              <style:text-properties fo:font-size="20pt" style:font-size-asian="20pt" fo:font-weight="bold"
                style:font-weight-asian="bold" fo:color="#204645"/>
            </style:style>
            <style:style style:name="Body" style:family="paragraph">
              <style:paragraph-properties fo:margin-bottom="0.12cm" fo:line-height="125%"/>
              <style:text-properties fo:font-size="11pt" style:font-size-asian="11pt" fo:color="#1F2B35"/>
            </style:style>
          </office:styles>
          <office:automatic-styles>
            <style:page-layout style:name="A4">
              <style:page-layout-properties fo:page-width="21cm" fo:page-height="29.7cm" style:print-orientation="portrait"
                fo:margin-top="2.2cm" fo:margin-right="2.2cm" fo:margin-bottom="2.2cm" fo:margin-left="2.2cm"/>
            </style:page-layout>
          </office:automatic-styles>
          <office:master-styles><style:master-page style:name="Standard" style:page-layout-name="A4"/></office:master-styles>
        </office:document-styles>
    """.trimIndent()
}
