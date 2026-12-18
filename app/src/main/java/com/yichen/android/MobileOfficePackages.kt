package com.yichen.android

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.math.BigDecimal
import java.util.zip.CRC32
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import org.json.JSONArray
import org.json.JSONObject

/** Serializers for owned, structured content. No paths, templates, or incoming package bytes. */
internal object MobileOfficePackages {
    fun build(format: String, content: JSONObject): ByteArray {
        val output = ByteArrayOutputStream()
        try {
            ZipOutputStream(output).use { zip ->
                val archive = MobileOfficeZip(zip)
                when (format) {
                    "xlsx" -> MobileOfficeSheets.write(content, archive)
                    "pptx" -> MobileOfficeSlides.write(content, archive)
                    "odt" -> MobileOfficeText.write(content, archive)
                    else -> invalidOfficeContent()
                }
            }
        } catch (_: IOException) {
            throw JournalExportFailure("export_invalid")
        }
        if (output.size() !in 1..MobileJournalExports.MAX_BYTES) {
            throw JournalExportFailure("export_too_large")
        }
        return output.toByteArray()
    }
}

internal fun invalidOfficeContent(): Nothing = throw JournalExportFailure("arguments_invalid")

/** Meter the same compact UTF-8 JSON shape used at the bridge, without reserializing it. */
internal class MobileOfficeInput {
    private var remaining = 256 * 1024

    private fun charge(size: Int) {
        if (size > remaining) throw JournalExportFailure("export_too_large")
        remaining -= size
    }

    fun fields(value: JSONObject, vararg names: String) {
        if (value.length() != names.size || names.any { !value.has(it) }) invalidOfficeContent()
        charge(2 + (names.size - 1).coerceAtLeast(0) + names.sumOf { it.length + 3 })
    }

    fun array(value: Any?, min: Int, max: Int): JSONArray {
        if (value !is JSONArray || value.length() !in min..max) invalidOfficeContent()
        charge(2 + (value.length() - 1).coerceAtLeast(0))
        return value
    }

    fun string(value: Any?, max: Int, nonblank: Boolean = false, singleLine: Boolean = false): String {
        if (value !is String || nonblank && value.isBlank() || value.length > max * 2) invalidOfficeContent()
        var count = 0
        var cost = 2
        var position = 0
        while (position < value.length) {
            val cp = value.codePointAt(position)
            if (++count > max || singleLine && cp in SINGLE_LINE_FORBIDDEN) invalidOfficeContent()
            cost += when (cp) {
                9, 10, 13, 34, 92 -> 2
                in 0x20..0x7f -> 1
                in 0x80..0x7ff -> 2
                in 0x800..0xd7ff, in 0xe000..0xfffd -> 3
                in 0x10000..0x10ffff -> 4
                else -> invalidOfficeContent()
            }
            position += Character.charCount(cp)
        }
        charge(cost)
        return value
    }

    fun empty() { charge(4) }

    fun boolean(value: Boolean) { charge(if (value) 4 else 5) }

    fun number(value: Number): String {
        val source = value.toString()
        charge(source.length)
        val decimal = try { BigDecimal(source).stripTrailingZeros() }
        catch (_: NumberFormatException) { invalidOfficeContent() }
        catch (_: ArithmeticException) { invalidOfficeContent() }
        val magnitude = decimal.abs()
        if (magnitude.signum() != 0 && (magnitude.precision() > 15 ||
                magnitude < MIN_SPREADSHEET_NUMBER || magnitude > MAX_SPREADSHEET_NUMBER)) invalidOfficeContent()
        return decimal.toString()
    }

    private companion object {
        val SINGLE_LINE_FORBIDDEN = setOf(9, 10, 13, 0x85, 0x2028, 0x2029)
        val MIN_SPREADSHEET_NUMBER = BigDecimal("2.22507385850721E-308")
        val MAX_SPREADSHEET_NUMBER = BigDecimal("9.99999999999999E307")
    }
}

internal class MobileOfficeZip(private val zip: ZipOutputStream) {
    private var bodySize = 0

    fun xml(path: String, content: String) =
        stored(path, ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n" + content).toByteArray(Charsets.UTF_8))

    fun stored(path: String, bytes: ByteArray) {
        bodySize += bytes.size
        if (bodySize > MobileJournalExports.MAX_BYTES) throw JournalExportFailure("export_too_large")
        // Stored entries have a 1:1 inflate ratio and let ODT put its mimetype first, without a ZIP extra field.
        val part = ZipEntry(path).apply {
            method = ZipEntry.STORED
            time = 1577836800000L
            size = bytes.size.toLong()
            compressedSize = size
            crc = CRC32().apply { update(bytes) }.value
        }
        zip.putNextEntry(part)
        zip.write(bytes)
        zip.closeEntry()
    }

    fun contentTypes(overrides: List<Pair<String, String>>) {
        xml("[Content_Types].xml", buildString {
            append("""<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">""")
            append("""<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>""")
            append("""<Default Extension="xml" ContentType="application/xml"/>""")
            for ((part, type) in overrides) append("""<Override PartName="/$part" ContentType="$type"/>""")
            append("</Types>")
        })
    }

    fun relationships(path: String, targets: List<Pair<String, String>>) {
        xml(path, buildString {
            append("""<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">""")
            targets.forEachIndexed { index, (type, target) ->
                append("""<Relationship Id="rId${index + 1}" Type="$OFFICE_RELS/$type" Target="$target"/>""")
            }
            append("</Relationships>")
        })
    }

    companion object {
        const val OFFICE_RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    }
}

internal fun officeXmlText(value: String): String = buildString(value.length) {
    for (character in value) when (character) {
        '&' -> append("&amp;")
        '<' -> append("&lt;")
        '>' -> append("&gt;")
        '"' -> append("&quot;")
        '\'' -> append("&apos;")
        '\r' -> append("&#13;")
        '\n' -> append("&#10;")
        '\t' -> append("&#9;")
        else -> append(character)
    }
}

internal fun officeParagraphs(value: String): List<String> = value.replace("\r\n", "\n").replace('\r', '\n').split('\n')
