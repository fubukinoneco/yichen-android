package com.yichen.android

import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.time.LocalDate
import org.json.JSONArray
import org.json.JSONObject

/** The directory is the only journal store. This interface also permits failure-injected host tests. */
internal interface JournalDocumentProvider {
    data class Document(val key: String, val name: String, val directory: Boolean = false,
        val size: Long? = null, val write: Boolean = false, val rename: Boolean = false,
        val delete: Boolean = false)
    fun checkCurrent()
    fun canCreate(): Boolean
    fun children(): List<Document>
    fun read(document: Document, headerOnly: Boolean = false): ByteArray
    fun create(name: String): Document
    fun rename(document: Document, name: String): Document
    fun writeNew(document: Document, bytes: ByteArray)
    fun delete(document: Document): Boolean
}

internal class JournalDocumentFailure(val code: String, val uncertain: Boolean = false) : RuntimeException(code)

/** Recoverable multi-step file saves, deliberately not a transaction or a version history. */
internal class MobileJournalDocuments(private val provider: JournalDocumentProvider) {
    companion object {
        const val MAX_BYTES = 80 * 1024
        const val MAX_HEADER_BYTES = 2048
        private val ID = Regex("[0-9a-f]{32}")
        private val NAME = Regex("([0-9a-f]{32})(\\.backup|\\.pending)?\\.txt")
        private const val FORMAT = "yichen.journal/1"

        private fun fail(code: String, uncertain: Boolean = false): Nothing = throw JournalDocumentFailure(code, uncertain)
        private fun text(bytes: ByteArray): String = try {
            Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
        } catch (_: Exception) { fail("text_invalid") }

        private fun header(value: String, expectedId: String): JSONObject {
            val line = value.substringBefore('\n')
            if (line.toByteArray(Charsets.UTF_8).size > MAX_HEADER_BYTES) fail("format_unrecognized")
            val meta = try { JSONObject(line) } catch (_: Exception) { fail("format_unrecognized") }
            if (meta.keys().asSequence().toSet() != setOf("format", "id", "date", "title") ||
                meta.optString("format") != FORMAT || meta.optString("id") != expectedId ||
                meta.opt("date") !is String || meta.opt("title") !is String) fail("format_unrecognized")
            validateFields(meta.getString("date"), meta.getString("title"), "header", checkBody = false)
            return meta
        }

        private fun validateFields(date: String, title: String, body: String, checkBody: Boolean = true) {
            if (date.length != 10 || runCatching { LocalDate.parse(date).toString() == date }.getOrDefault(false).not() ||
                title.length > 120 || title.any { it.isISOControl() } ||
                checkBody && (body.length > 20000 || body.isBlank() || body.contains('\u0000')))
                fail("entry_invalid")
        }

        fun encode(id: String, date: String, title: String, body: String): String {
            if (!ID.matches(id)) fail("entry_invalid")
            validateFields(date, title, body)
            val value = "{\"format\":\"$FORMAT\",\"id\":" + JSONObject.quote(id) +
                ",\"date\":" + JSONObject.quote(date) + ",\"title\":" + JSONObject.quote(title) + "}\n\n" + body
            if (value.toByteArray(Charsets.UTF_8).size > MAX_BYTES) fail("entry_too_large")
            // Reject malformed UTF-16 rather than replacing a user's characters when encoding.
            if (text(value.toByteArray(Charsets.UTF_8)) != value) fail("text_invalid")
            return value
        }

        fun decode(raw: String, id: String): JSONObject {
            val meta = header(raw, id)
            val split = raw.indexOf("\n\n")
            if (split < 0 || split != raw.indexOf('\n')) fail("format_unrecognized")
            val body = raw.substring(split + 2)
            validateFields(meta.getString("date"), meta.getString("title"), body)
            return JSONObject().put("id", id).put("date", meta.getString("date"))
                .put("title", meta.getString("title")).put("body", body)
        }

        fun recoveryCandidate(raw: String): Boolean = raw.isEmpty() || raw.startsWith("{\"format\":\"$FORMAT\"")
    }

    private data class Group(val id: String, val main: JournalDocumentProvider.Document?,
        val backup: JournalDocumentProvider.Document?, val pending: JournalDocumentProvider.Document?) {
        val recovery: String? get() = if (backup != null) "backup" else if (pending != null) "pending" else null
    }

    private fun rows(): List<JournalDocumentProvider.Document> {
        provider.checkCurrent()
        return provider.children().also { provider.checkCurrent() }
    }

    private fun group(id: String, all: List<JournalDocumentProvider.Document> = rows()): Group {
        if (!ID.matches(id)) fail("entry_invalid")
        fun find(name: String): JournalDocumentProvider.Document? {
            val matches = all.filter { it.name.equals(name, ignoreCase = true) }
            if (matches.size > 1 || matches.any { it.name != name || it.directory }) fail("name_conflict")
            return matches.singleOrNull()
        }
        val result = Group(id, find("$id.txt"), find("$id.backup.txt"), find("$id.pending.txt"))
        if (result.backup != null && result.pending != null) fail("recovery_conflict")
        return result
    }

    private fun raw(document: JournalDocumentProvider.Document): String {
        if (document.directory) fail("format_unrecognized")
        provider.checkCurrent()
        val bytes = provider.read(document)
        if (bytes.size > MAX_BYTES) fail("entry_too_large")
        provider.checkCurrent()
        return text(bytes)
    }

    private fun owned(document: JournalDocumentProvider.Document, id: String): Pair<String, JSONObject> {
        val raw = raw(document)
        return raw to decode(raw, id)
    }

    private fun verify(document: JournalDocumentProvider.Document, name: String, absentName: String? = null): JournalDocumentProvider.Document {
        val all = rows()
        val matches = all.filter { it.name.equals(name, ignoreCase = true) }
        if (document.name != name || document.directory || matches.size != 1 || matches.single().key != document.key)
            fail("provider_name_unconfirmed", true)
        if (absentName != null && all.any { it.name.equals(absentName, ignoreCase = true) })
            fail("rename_unconfirmed", true)
        return matches.single()
    }

    private fun requireUpdate(document: JournalDocumentProvider.Document) {
        if (!provider.canCreate() || !document.rename || !document.delete) fail("safe_update_unsupported")
    }

    private fun fresh(name: String, before: List<JournalDocumentProvider.Document>, changing: () -> Unit): JournalDocumentProvider.Document {
        if (!provider.canCreate()) fail("safe_update_unsupported")
        if (before.any { it.name.equals(name, ignoreCase = true) }) fail("name_conflict")
        provider.checkCurrent()
        changing()
        val created = provider.create(name)
        if (before.any { it.key == created.key } || created.size != 0L || !created.write || !created.rename || !created.delete)
            fail("new_file_unconfirmed", true)
        return verify(created, name)
    }

    fun list(offset: Int): JSONObject {
        if (offset < 0) fail("arguments_invalid")
        val all = rows()
        val ids = all.mapNotNull { NAME.matchEntire(it.name)?.groupValues?.get(1) }.distinct().sortedDescending()
        val unknown = all.filter { NAME.matchEntire(it.name) == null || it.directory }
        val ordered = ArrayList<JSONObject>()
        for (id in ids) {
            val item = JSONObject().put("id", id)
            try {
                val group = group(id, all)
                item.put("recovery", group.recovery ?: JSONObject.NULL)
                val candidate = group.main ?: group.backup ?: group.pending!!
                val meta = header(text(provider.read(candidate, headerOnly = true)), id)
                item.put("date", meta.getString("date")).put("title", meta.getString("title"))
            } catch (error: JournalDocumentFailure) {
                item.put("unavailable", error.code)
            } catch (_: Exception) { item.put("unavailable", "read_unavailable") }
            provider.checkCurrent()
            ordered.add(item)
        }
        ordered.sortWith(compareByDescending<JSONObject> { it.optString("date") }.thenByDescending { it.getString("id") })
        val entries = JSONArray(ordered.drop(offset).take(50))
        return JSONObject().put("entries", entries).put("total", ids.size)
            .put("next_offset", if (offset + 50 < ids.size) offset + 50 else JSONObject.NULL)
            .put("other_file_count", unknown.size).put("other_files", JSONArray(unknown.take(50).map { it.name }))
    }

    fun open(id: String): JSONObject {
        val group = group(id)
        if (group.main == null && group.recovery == null) fail("entry_not_found")
        val result = JSONObject().put("id", id).put("recovery_kind", group.recovery ?: JSONObject.NULL)
        fun projection(document: JournalDocumentProvider.Document?): Any {
            if (document == null) return JSONObject.NULL
            return try {
                val value = raw(document)
                val entry = runCatching { decode(value, id) }.getOrNull()
                JSONObject().put("text", value).put("entry", entry ?: JSONObject.NULL)
                    .put("recoverable_partial", entry == null && recoveryCandidate(value))
            } catch (_: Exception) { JSONObject().put("unreadable", true) }
        }
        result.put("current", projection(group.main))
            .put("recovery", projection(group.backup ?: group.pending))
        provider.checkCurrent()
        return result
    }

    fun save(id: String, date: String, title: String, body: String, original: String?): JSONObject {
        var changed = false
        try {
        val next = encode(id, date, title, body)
        val before = rows()
        val group = group(id, before)
        if (group.recovery != null) fail("recovery_required")
        if (group.main == null && original != null || group.main != null && original == null) fail("entry_changed")
        if (group.main == null) {
            val pending = fresh("$id.pending.txt", before) { changed = true }
            provider.checkCurrent()
            provider.writeNew(pending, next.toByteArray(Charsets.UTF_8))
            if (raw(pending) != next) fail("write_unconfirmed", true)
            provider.checkCurrent()
            val main = provider.rename(pending, "$id.txt")
            verify(main, "$id.txt", "$id.pending.txt")
            if (raw(main) != next) fail("write_unconfirmed", true)
            return saved(id, next, "saved")
        }
        val main = group.main
        val previous = owned(main, id).first
        if (previous != original) fail("entry_changed")
        requireUpdate(main)
        provider.checkCurrent()
        changed = true
        val backup = provider.rename(main, "$id.backup.txt")
        val held = verify(backup, "$id.backup.txt", "$id.txt")
        if (raw(held) != previous) fail("backup_unconfirmed", true)
        val replacement = fresh("$id.txt", rows()) { changed = true }
        provider.checkCurrent()
        provider.writeNew(replacement, next.toByteArray(Charsets.UTF_8))
        if (raw(replacement) != next) fail("write_unconfirmed", true)
        // Once read-back succeeds, cleanup failure is not a failed save and must not invite a repeat.
        val clean = try {
            provider.checkCurrent()
            if (raw(held) != previous) false else provider.delete(held) && rows().none { it.key == held.key || it.name == held.name }
        } catch (_: Exception) { false }
        provider.checkCurrent()
        return saved(id, next, if (clean) "saved" else "saved_cleanup_required")
        } catch (error: JournalDocumentFailure) { throw JournalDocumentFailure(error.code, changed || error.uncertain) }
        catch (_: Exception) { throw JournalDocumentFailure("operation_unconfirmed", changed) }
    }

    private fun saved(id: String, value: String, state: String): JSONObject = JSONObject().put("state", state)
        .put("entry", decode(value, id)).put("original_text", value)

    fun delete(id: String, original: String): JSONObject {
        var changed = false
        try {
        val group = group(id)
        if (group.recovery != null) fail("recovery_required")
        val main = group.main ?: fail("entry_not_found")
        if (owned(main, id).first != original) fail("entry_changed")
        if (!main.delete) fail("delete_unsupported")
        provider.checkCurrent()
        changed = true
        if (!provider.delete(main) || rows().any { it.key == main.key || it.name.equals(main.name, true) })
            fail("delete_unconfirmed", true)
        return JSONObject().put("state", "deleted")
        } catch (error: JournalDocumentFailure) { throw JournalDocumentFailure(error.code, changed || error.uncertain) }
        catch (_: Exception) { throw JournalDocumentFailure("operation_unconfirmed", changed) }
    }

    fun recover(id: String, action: String, currentText: String?, recoveryText: String): JSONObject {
        var changed = false
        try {
        val group = group(id)
        val recovery = group.backup ?: group.pending ?: fail("recovery_not_found")
        val held = raw(recovery)
        if (held != recoveryText) fail("entry_changed")
        val current = group.main?.let { raw(it) }
        if (current != currentText) fail("entry_changed")
        when (action) {
            "keep_current" -> {
                if (group.main == null || !recovery.delete) fail("recovery_action_invalid")
                decode(current!!, id)
                decode(held, id)
                provider.checkCurrent()
                changed = true
                if (!provider.delete(recovery) || rows().any { it.key == recovery.key || it.name == recovery.name })
                    fail("cleanup_unconfirmed", true)
                return saved(id, current!!, "saved")
            }
            "restore_backup", "use_pending" -> {
                if (action == "restore_backup" && group.backup == null ||
                    action == "use_pending" && (group.pending == null || group.main != null)) fail("recovery_action_invalid")
                decode(held, id)
                if (current != null && runCatching { decode(current, id) }.isFailure && !recoveryCandidate(current))
                    fail("format_unrecognized")
                if (!recovery.rename || group.main?.delete == false) fail("safe_update_unsupported")
                group.main?.let {
                    provider.checkCurrent()
                    changed = true
                    if (!provider.delete(it) || rows().any { row -> row.key == it.key || row.name == it.name })
                        fail("delete_unconfirmed", true)
                }
                provider.checkCurrent()
                changed = true
                val restored = provider.rename(recovery, "$id.txt")
                verify(restored, "$id.txt", recovery.name)
                if (raw(restored) != held) fail("recovery_unconfirmed", true)
                return saved(id, held, "saved")
            }
            "discard_pending" -> {
                if (group.pending == null || group.main != null || !recovery.delete) fail("recovery_action_invalid")
                if (runCatching { decode(held, id) }.isFailure && !recoveryCandidate(held)) fail("format_unrecognized")
                provider.checkCurrent()
                changed = true
                if (!provider.delete(recovery) || rows().any { it.key == recovery.key || it.name == recovery.name })
                    fail("cleanup_unconfirmed", true)
                return JSONObject().put("state", "discarded")
            }
            else -> fail("recovery_action_invalid")
        }
        } catch (error: JournalDocumentFailure) { throw JournalDocumentFailure(error.code, changed || error.uncertain) }
        catch (_: Exception) { throw JournalDocumentFailure("operation_unconfirmed", changed) }
    }
}
