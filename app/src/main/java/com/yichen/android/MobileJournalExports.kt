package com.yichen.android

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.StringReader
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.charset.CodingErrorAction
import java.util.Base64
import java.util.UUID
import java.util.zip.ZipInputStream
import javax.xml.parsers.SAXParserFactory
import org.json.JSONObject
import org.xml.sax.Attributes
import org.xml.sax.InputSource
import org.xml.sax.SAXException
import org.xml.sax.helpers.DefaultHandler

internal class JournalExportFailure(val code: String, val uncertain: Boolean = false,
    val pending: String? = null, val target: String? = null) : RuntimeException(code)

/** Validates and publishes the owned serializers' formats, never generic model file I/O. */
internal object MobileJournalExports {
    const val MAX_BYTES = 4 * 1024 * 1024
    const val CREATE_DOCX_MAX_BYTES = 256 * 1024
    const val DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    private const val NATIVE = "application/vnd.yichen.notebook+json"
    private const val WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    private const val TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
    private const val RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
    private const val OFFICE_DOCUMENT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
    private val required = setOf("[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/_rels/document.xml.rels")

    data class Validated(val name: String, val extension: String, val bytes: ByteArray)

    fun validate(name: String, mime: String, base64: String): Validated = validate(name, mime, base64, MAX_BYTES)

    fun validateNewDocx(name: String, base64: String): Validated =
        validate(name, DOCX, base64, CREATE_DOCX_MAX_BYTES, ignoreExtensionCase = true)

    private fun validate(name: String, mime: String, base64: String, maxBytes: Int,
        ignoreExtensionCase: Boolean = false): Validated {
        val extension = when (mime) {
            DOCX -> ".docx"
            NATIVE -> ".ycnote"
            else -> throw JournalExportFailure("export_mime_invalid")
        }
        if (!name.endsWith(extension, ignoreCase = ignoreExtensionCase) || name.startsWith('.') || name.trim() != name || name.length <= extension.length ||
            name.toByteArray(Charsets.UTF_8).size !in 1..120 ||
            name.any { it.isISOControl() || it in "/\\:*?\"<>|" }) throw JournalExportFailure("export_name_invalid")
        if (base64.isEmpty() || base64.length > (maxBytes + 2) / 3 * 4)
            throw JournalExportFailure("export_too_large")
        val bytes = try { Base64.getDecoder().decode(base64) }
        catch (_: IllegalArgumentException) { throw JournalExportFailure("export_invalid") }
        if (bytes.isEmpty() || bytes.size > maxBytes) throw JournalExportFailure("export_too_large")
        val valid = try {
            if (mime == DOCX) isDocx(bytes) else isNativeNote(bytes)
        } catch (_: Exception) { false }
        catch (_: StackOverflowError) { false }
        if (!valid) throw JournalExportFailure("export_invalid")
        return Validated(name, extension, bytes)
    }

    private fun text(bytes: ByteArray): String = Charsets.UTF_8.newDecoder()
        .onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT)
        .decode(ByteBuffer.wrap(bytes)).toString()

    private fun isNativeNote(bytes: ByteArray): Boolean {
        val value = JSONObject(text(bytes))
        if (value.opt("format") != "yichen-notebook" || value.opt("version") != 1 || value.opt("documentVersion") != 1)
            return false
        val doc = value.getJSONObject("document")
        val content = doc.getJSONObject("content")
        val main = content.getJSONArray("main")
        return doc.opt("id") is String && doc.opt("title") is String && doc.opt("revision") == 0 &&
            doc.getJSONObject("page").opt("paper") == "A4" && doc.getJSONArray("leaves").length() == 0 &&
            content.getJSONArray("header").length() == 0 && content.getJSONArray("footer").length() == 0 &&
            main.length() > 0 && main.getJSONObject(0).opt("type") == "title" &&
            (0 until main.length()).all { main.optJSONObject(it)?.opt("value") is String }
    }

    private fun isDocx(bytes: ByteArray): Boolean {
        // The trusted serializer uses a four-entry, non-ZIP64 package with no comment.
        if (bytes.size < 22) return false
        val zip = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        val end = bytes.size - 22
        if (zip.getInt(end) != 0x06054b50 || zip.getShort(end + 4).toInt() != 0 || zip.getShort(end + 6).toInt() != 0 ||
            zip.getShort(end + 8).toInt() != required.size || zip.getShort(end + 10).toInt() != required.size ||
            zip.getShort(end + 20).toInt() != 0) return false
        val central = zip.getInt(end + 16)
        if (central !in 1..(end - 46) || zip.getInt(end + 12) != end - central) return false
        var offset = central
        val names = HashSet<String>()
        repeat(required.size) {
            if (offset > end - 46 || zip.getInt(offset) != 0x02014b50) return false
            val nameSize = zip.getShort(offset + 28).toInt() and 65535
            val extraSize = zip.getShort(offset + 30).toInt() and 65535
            val commentSize = zip.getShort(offset + 32).toInt() and 65535
            val next = offset + 46 + nameSize + extraSize + commentSize
            if (next > end) return false
            val name = text(bytes.copyOfRange(offset + 46, offset + 46 + nameSize))
            if (name !in required || !names.add(name)) return false
            offset = next
        }
        if (offset != end) return false
        var remaining = 16 * 1024 * 1024
        ZipInputStream(ByteArrayInputStream(bytes, 0, central)).use { stream ->
            while (true) {
                val entry = stream.nextEntry ?: break
                if (entry.isDirectory || !names.remove(entry.name)) return false
                val output = ByteArrayOutputStream()
                val buffer = ByteArray(32 * 1024)
                while (true) {
                    val count = stream.read(buffer)
                    if (count < 0) break
                    if (count == 0 || count > remaining) return false
                    remaining -= count
                    output.write(buffer, 0, count)
                }
                if (!validateXml(entry.name, text(output.toByteArray()))) return false
            }
        }
        return names.isEmpty()
    }

    private fun validateXml(part: String, xml: String): Boolean {
        // Decode to characters first so alternate encodings cannot disguise entity declarations.
        if ("<!DOCTYPE" in xml || "<!ENTITY" in xml) return false
        val root = when (part) {
            "word/document.xml" -> WORD to "document"
            "[Content_Types].xml" -> TYPES to "Types"
            else -> RELS to "Relationships"
        }
        var depth = 0
        var found = part == "word/_rels/document.xml.rels"
        val handler = object : DefaultHandler() {
            override fun startElement(uri: String, localName: String, qualified: String, attributes: Attributes) {
                depth++
                if (depth > 64 || depth == 1 && (uri to localName) != root) throw SAXException("invalid_document")
                if (part == "word/document.xml" && depth == 2 && uri == WORD && localName == "body") found = true
                if (part == "[Content_Types].xml" && depth == 2 && uri == TYPES && localName == "Override" &&
                    attributes.getValue("PartName") == "/word/document.xml" &&
                    attributes.getValue("ContentType") == "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml")
                    found = true
                if (uri == RELS && localName == "Relationship") {
                    if (attributes.getValue("TargetMode") != null) throw SAXException("external_relationship")
                    if (part == "_rels/.rels" && attributes.getValue("Type") == OFFICE_DOCUMENT &&
                        attributes.getValue("Target") == "word/document.xml") found = true
                }
            }
            override fun endElement(uri: String, localName: String, qualified: String) { depth-- }
            override fun resolveEntity(publicId: String?, systemId: String?): InputSource = throw SAXException("external_entity")
        }
        SAXParserFactory.newInstance().apply { isNamespaceAware = true }.newSAXParser()
            .parse(InputSource(StringReader(xml)), handler)
        return found && depth == 0
    }

    fun publish(provider: JournalDocumentProvider, file: Validated, chooseAlternateName: Boolean = true): JSONObject {
        provider.checkCurrent()
        val before = provider.children()
        val occupied = before.map { it.name }.toSet()
        val name = if (!chooseAlternateName) {
            if (occupied.any { it.equals(file.name, true) }) throw JournalExportFailure("already_exists")
            file.name
        } else (0..99).asSequence().map { attempt ->
            if (attempt == 0) file.name else file.name.removeSuffix(file.extension) + " ($attempt)" + file.extension
        }.firstOrNull { candidate -> occupied.none { it.equals(candidate, true) } }
            ?: throw JournalExportFailure("export_name_conflict")
        if (!provider.canCreate()) throw JournalExportFailure("safe_update_unsupported")
        val pendingPrefix = if (chooseAlternateName) ".yichen-journal-" else ".yichen-document-"
        val pendingName = pendingPrefix + UUID.randomUUID().toString() + file.extension
        var changing = false
        try {
            provider.checkCurrent()
            if (provider.children().any { it.name.equals(pendingName, true) }) throw JournalExportFailure("export_name_conflict")
            changing = true
            val pending = provider.create(pendingName)
            if (pending.directory || pending.name != pendingName || pending.size != 0L || !pending.write || !pending.rename ||
                before.any { it.key == pending.key }) throw JournalExportFailure("export_creation_unconfirmed")
            val created = provider.children().filter { it.name.equals(pendingName, true) }
            if (created.size != 1 || created.single().key != pending.key || created.single().name != pendingName)
                throw JournalExportFailure("export_creation_unconfirmed")
            provider.writeNew(pending, file.bytes)
            if (!provider.read(pending).contentEquals(file.bytes)) throw JournalExportFailure("export_write_unconfirmed")
            provider.checkCurrent()
            val beforeRename = provider.children()
            if (beforeRename.any { it.name.equals(name, true) }) throw JournalExportFailure("export_name_conflict")
            val published = provider.rename(pending, name)
            val after = provider.children()
            val final = after.filter { it.name.equals(name, true) }
            if (after.any { it.name.equals(pendingName, true) } || final.size != 1 || final.single().key != published.key ||
                !chooseAlternateName && beforeRename.any { it.key == published.key && it.key != pending.key } ||
                final.single().name != name || final.single().size != file.bytes.size.toLong() ||
                !provider.read(final.single()).contentEquals(file.bytes)) throw JournalExportFailure("export_write_unconfirmed")
            provider.checkCurrent()
            return JSONObject().put("state", "saved").put("readback_verified", true).put("filename", name)
                .put("relative_path", "beichendata/documents/$name").put("sha256", MobileJournalDocuments.digest(file.bytes))
                .put("document_fingerprint", MobileJournalDocuments.digest(final.single().key.toByteArray(Charsets.UTF_8)))
        } catch (error: Exception) {
            val code = when (error) {
                is JournalExportFailure -> error.code
                is JournalDocumentFailure -> error.code
                else -> "export_write_unconfirmed"
            }
            throw JournalExportFailure(code, changing, pendingName.takeIf { changing }, name.takeIf { changing })
        }
    }
}
