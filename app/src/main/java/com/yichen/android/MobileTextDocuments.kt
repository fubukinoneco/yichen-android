package com.yichen.android

import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.util.UUID
import org.json.JSONArray
import org.json.JSONObject

internal class TextDocumentFailure(val code: String, val uncertain: Boolean = false,
    val recoveryNames: List<String> = emptyList()) : RuntimeException(code)

/** Owner-serialized, recoverable saves, not an atomic CAS against other Android apps. */
internal class MobileTextDocuments(private val provider: JournalDocumentProvider, private val scopeKey: String) {
    companion object {
        const val MAX_BYTES = 65536
        private val REVISION = Regex("[0-9a-f]{64}")
        private val SUFFIXES = setOf("txt", "md", "markdown", "json", "csv", "xml", "log", "yaml", "yml",
            "toml", "ini", "cfg", "html", "htm", "css", "js", "ts", "py", "sh", "bat", "ps1", "sql", "properties")
        private fun hash(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes)
            .joinToString("") { "%02x".format(it.toInt() and 255) }
        private fun decode(bytes: ByteArray): String = try {
            Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
        } catch (_: Exception) { throw TextDocumentFailure("text_encoding_unsupported") }
        private fun encode(value: String): ByteArray = try {
            val buffer = Charsets.UTF_8.newEncoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).encode(java.nio.CharBuffer.wrap(value))
            ByteArray(buffer.remaining()).also { buffer.get(it) }
        } catch (_: Exception) { throw TextDocumentFailure("text_encoding_unsupported") }
    }

    private data class Snapshot(val document: JournalDocumentProvider.Document, val bytes: ByteArray,
        val text: String, val bom: Boolean, val revision: String)

    private fun validName(name: String) {
        if (name.isBlank() || name.startsWith('.') || name.startsWith("yichen-edit-") ||
            name.any { it.isISOControl() || it == '/' || it == '\\' || it == ':' } ||
            name.toByteArray(Charsets.UTF_8).size > 120 || name.substringAfterLast('.', "").lowercase(java.util.Locale.ROOT) !in SUFFIXES)
            throw TextDocumentFailure("text_edit_path_unsupported")
    }

    private fun rows(): List<JournalDocumentProvider.Document> {
        provider.checkCurrent()
        return provider.children().also { provider.checkCurrent() }
    }

    private fun named(name: String, values: List<JournalDocumentProvider.Document> = rows()): JournalDocumentProvider.Document? {
        val matches = values.filter { it.name.equals(name, true) }
        if (matches.size > 1 || matches.any { it.name != name || it.directory }) throw TextDocumentFailure("name_conflict")
        return matches.singleOrNull()
    }

    private fun recoveryPrefix(name: String) = "yichen-edit-" + hash(name.toByteArray(Charsets.UTF_8)).take(24) + "-"
    private fun recoveries(name: String, values: List<JournalDocumentProvider.Document>): List<String> {
        val prefix = recoveryPrefix(name)
        return values.filter { it.name.startsWith(prefix) && (it.name.endsWith(".pending.txt") || it.name.endsWith(".recovery.txt")) }
            .map { it.name }.sorted().also { if (it.size > 16) throw TextDocumentFailure("text_recovery_too_many") }
    }

    private fun raw(document: JournalDocumentProvider.Document): ByteArray {
        if (document.directory || document.size != null && document.size > MAX_BYTES) throw TextDocumentFailure("text_too_large")
        provider.checkCurrent()
        val bytes = provider.read(document)
        provider.checkCurrent()
        if (bytes.size > MAX_BYTES) throw TextDocumentFailure("text_too_large")
        return bytes
    }

    private fun snapshot(name: String, values: List<JournalDocumentProvider.Document> = rows()): Snapshot {
        val document = named(name, values) ?: throw TextDocumentFailure("file_not_found")
        val bytes = raw(document)
        val current = named(name) ?: throw TextDocumentFailure("document_source_changed")
        if (current.key != document.key || current.size != document.size || !raw(current).contentEquals(bytes))
            throw TextDocumentFailure("document_source_changed")
        val text = decode(bytes)
        if ('\u0000' in text) throw TextDocumentFailure("text_encoding_unsupported")
        val bom = text.startsWith('\uFEFF')
        val revision = hash((scopeKey + "\u0000" + name + "\u0000" + document.key + "\u0000" + hash(bytes)).toByteArray(Charsets.UTF_8))
        return Snapshot(current, bytes, if (bom) text.drop(1) else text, bom, revision)
    }

    fun read(name: String, offset: Int = 0, maxChars: Int = 16000, expectedRevision: String? = null): JSONObject = synchronized(provider) {
        validName(name)
        if (offset < 0 || maxChars !in 1..32768 || offset > 0 && expectedRevision == null ||
            expectedRevision != null && !REVISION.matches(expectedRevision)) throw TextDocumentFailure("arguments_invalid")
        val values = rows()
        val recoveryNames = recoveries(name, values)
        val original = named(name, values)
        val source = original?.name ?: recoveryNames.singleOrNull { it.endsWith(".recovery.txt") }
            ?: throw TextDocumentFailure(if (recoveryNames.isEmpty()) "file_not_found" else "text_recovery_required",
                recoveryNames = recoveryNames)
        val current = snapshot(source, values)
        if (expectedRevision != null && expectedRevision != current.revision) throw TextDocumentFailure("revision_conflict")
        val count = current.text.codePointCount(0, current.text.length)
        if (offset > count) throw TextDocumentFailure("arguments_invalid")
        val end = minOf(count.toLong(), offset.toLong() + minOf(maxChars, 8192)).toInt()
        JSONObject().put("state", if (recoveryNames.isEmpty()) "ready" else "recovery_required")
            .put("read_source", if (original != null) "current" else "recovery")
            .put("revision", current.revision).put("size_bytes", current.bytes.size)
            .put("format", "utf-8").put("source_encoding", if (current.bom) "utf-8-sig" else "utf-8")
            .put("offset", offset).put("offset_unit", "extracted_characters")
            .put("text", current.text.substring(current.text.offsetByCodePoints(0, offset), current.text.offsetByCodePoints(0, end)))
            .put("next_offset", if (end < count) end else JSONObject.NULL)
            .put("recovery_paths", JSONArray(recoveryNames))
            .put("atomic_against_external_apps", false)
    }

    private fun verify(document: JournalDocumentProvider.Document, name: String, absent: String? = null): JournalDocumentProvider.Document {
        val values = rows()
        val actual = named(name, values)
        if (actual == null || actual.key != document.key || document.name != name || actual.directory ||
            absent != null && values.any { it.name.equals(absent, true) }) throw TextDocumentFailure("publication_unknown", true)
        return actual
    }

    fun save(name: String, text: String, expectedRevision: String, append: Boolean): JSONObject = synchronized(provider) {
        validName(name)
        if (!REVISION.matches(expectedRevision) || '\u0000' in text) throw TextDocumentFailure("arguments_invalid")
        val input = encode(text)
        if (input.size > MAX_BYTES) throw TextDocumentFailure("text_too_large")
        val initial = rows()
        val retained = recoveries(name, initial)
        if (retained.isNotEmpty()) throw TextDocumentFailure("text_recovery_required", recoveryNames = retained)
        val previous = snapshot(name, initial)
        if (previous.revision != expectedRevision) throw TextDocumentFailure("revision_conflict")
        val next = if (append) previous.bytes + input else if (previous.bom) byteArrayOf(-17, -69, -65) + input else input
        if (next.size > MAX_BYTES) throw TextDocumentFailure("text_too_large")
        if (next.contentEquals(previous.bytes)) return@synchronized saved(previous, "unchanged", false, emptyList())
        if (!provider.canCreate() || !previous.document.rename || !previous.document.delete)
            throw TextDocumentFailure("safe_update_unsupported")
        val prefix = recoveryPrefix(name) + UUID.randomUUID().toString().replace("-", "")
        val (pendingName, backupName) = prefix + ".pending.txt" to prefix + ".recovery.txt"
        val locations = listOf(pendingName, backupName)
        var changed = false
        try {
            if (named(pendingName) != null || named(backupName) != null) throw TextDocumentFailure("name_conflict")
            provider.checkCurrent()
            changed = true
            val pending = provider.create(pendingName)
            if (pending.key == previous.document.key || initial.any { it.key == pending.key } || pending.size != 0L ||
                !pending.write || !pending.rename || !pending.delete) throw TextDocumentFailure("safe_update_unsupported", true)
            verify(pending, pendingName)
            provider.writeNew(pending, next)
            if (!raw(verify(pending, pendingName)).contentEquals(next)) throw TextDocumentFailure("write_unconfirmed", true)
            val beforeCommit = snapshot(name)
            if (beforeCommit.revision != expectedRevision) {
                val clean = runCatching {
                    provider.delete(verify(pending, pendingName)) && named(pendingName) == null
                }.getOrDefault(false)
                changed = !clean
                throw TextDocumentFailure("revision_conflict", !clean)
            }
            // Never truncate the user's original. Keep it until the replacement was read back.
            provider.checkCurrent()
            val backup = verify(provider.rename(beforeCommit.document, backupName), backupName, name)
            if (!raw(backup).contentEquals(previous.bytes)) throw TextDocumentFailure("document_source_changed", true)
            if (named(name) != null) throw TextDocumentFailure("revision_conflict", true)
            provider.checkCurrent()
            val published = verify(provider.rename(verify(pending, pendingName), name), name, pendingName)
            val confirmed = snapshot(name)
            if (confirmed.document.key != published.key || !confirmed.bytes.contentEquals(next))
                throw TextDocumentFailure("write_unconfirmed", true)
            val clean = runCatching {
                provider.checkCurrent()
                raw(verify(backup, backupName)).contentEquals(previous.bytes) && provider.delete(backup) && named(backupName) == null
            }.getOrDefault(false)
            provider.checkCurrent()
            saved(confirmed, if (clean) "saved" else "saved_cleanup_required", true, if (clean) emptyList() else listOf(backupName))
        } catch (error: TextDocumentFailure) {
            throw TextDocumentFailure(error.code, changed || error.uncertain, if (changed) locations else error.recoveryNames)
        } catch (error: JournalDocumentFailure) {
            throw TextDocumentFailure(error.code, changed || error.uncertain, if (changed) locations else emptyList())
        } catch (_: Exception) {
            throw TextDocumentFailure("text_save_unconfirmed", changed, if (changed) locations else emptyList())
        }
    }

    private fun saved(snapshot: Snapshot, state: String, updated: Boolean, recoveryNames: List<String>) = JSONObject()
        .put("state", state).put("updated", updated).put("revision", snapshot.revision)
        .put("size_bytes", snapshot.bytes.size).put("source_encoding", if (snapshot.bom) "utf-8-sig" else "utf-8")
        .put("recovery_paths", JSONArray(recoveryNames)).put("atomic_against_external_apps", false)
}
