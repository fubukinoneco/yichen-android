package com.yichen.android

import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.time.LocalDate
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener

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
    data class SourcePage(val reference: String, val number: Int, val width: Int, val height: Int,
        val limitation: String? = null)

    data class Page(val id: String, val body: String? = null, val source: SourcePage? = null) {
        fun summary(number: Int): JSONObject = JSONObject().put("page_id", id).put("page_number", number).also { row ->
            source?.let { row.put("source_page", it.number).put("width", it.width).put("height", it.height)
                .put("limitation", it.limitation ?: JSONObject.NULL) }
        }
    }

    data class Book(val id: String, val date: String, val title: String, val kind: String, val version: Int,
        val pages: List<Page>) {
        fun projection(): JSONObject = JSONObject().put("id", id).put("date", date).put("title", title)
            .put("kind", kind).put("format_version", version).put("page_count", pages.size)
            .put("pages", JSONArray(pages.mapIndexed { index, page -> page.summary(index + 1) }))
            .also { if (version == 1) it.put("body", pages.single().body) }
    }

    companion object {
        const val MAX_V1_BYTES = 80 * 1024
        const val MAX_BYTES = 256 * 1024
        const val MAX_HEADER_BYTES = 2048
        const val MAX_PAGE_BYTES = 64 * 1024
        const val MAX_PAGES = 256
        const val MAX_SOURCE_PAGES = 500
        private val ID = Regex("[0-9a-f]{32}")
        private val REVISION = Regex("[0-9a-f]{64}")
        private val LIMITATION = Regex("[a-z_]{1,80}")
        private val NAME = Regex("([0-9a-f]{32})(\\.backup|\\.pending)?\\.txt")
        private const val FORMAT_V1 = "yichen.journal/1"
        private const val FORMAT_V2 = "yichen.journal/2"
        private val kinds = setOf("text", "photo", "samsung", "huawei")

        fun validId(value: String): Boolean = ID.matches(value)
        fun validRevision(value: String): Boolean = REVISION.matches(value)
        fun revision(value: String): String = digest(value.toByteArray(Charsets.UTF_8))
        fun digest(bytes: ByteArray): String = hex(MessageDigest.getInstance("SHA-256").digest(bytes))
        fun hex(bytes: ByteArray): String = bytes.joinToString("") { (it.toInt() and 255).toString(16).padStart(2, '0') }

        private fun fail(code: String, uncertain: Boolean = false): Nothing = throw JournalDocumentFailure(code, uncertain)
        private fun text(bytes: ByteArray): String = try {
            Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
        } catch (_: Exception) { fail("text_invalid") }

        private fun header(value: String, expectedId: String): JSONObject {
            val line = value.substringBefore('\n')
            if (line.toByteArray(Charsets.UTF_8).size > MAX_HEADER_BYTES) fail("format_unrecognized")
            val meta = try { JSONObject(line) } catch (_: Exception) { fail("format_unrecognized") }
            val keys = meta.keys().asSequence().toSet()
            val base = setOf("format", "id", "date", "title")
            val format = meta.opt("format")
            if (when (format) {
                    FORMAT_V1 -> keys != base
                    FORMAT_V2 -> keys != base + setOf("kind", "page_count") || meta.opt("kind") !in kinds ||
                        (meta.opt("page_count") as? Int ?: 0) !in 1..MAX_PAGES
                    else -> true
                } || meta.opt("id") != expectedId ||
                meta.opt("date") !is String || meta.opt("title") !is String) fail("format_unrecognized")
            validateFields(meta.getString("date"), meta.getString("title"), "header", checkBody = false)
            return meta
        }

        private fun validateFields(date: String, title: String, body: String, checkBody: Boolean = true) {
            if (date.length != 10 || runCatching { LocalDate.parse(date).toString() == date }.getOrDefault(false).not() ||
                title.length > 120 || title.any { it.isISOControl() } ||
                checkBody && (body.length > 20000 || body.isBlank() || body.contains('\u0000') ||
                    body.toByteArray(Charsets.UTF_8).size > MAX_PAGE_BYTES))
                fail("entry_invalid")
        }

        fun encode(id: String, date: String, title: String, body: String): String {
            if (!ID.matches(id)) fail("entry_invalid")
            validateFields(date, title, body)
            val value = "{\"format\":\"$FORMAT_V1\",\"id\":" + JSONObject.quote(id) +
                ",\"date\":" + JSONObject.quote(date) + ",\"title\":" + JSONObject.quote(title) + "}\n\n" + body
            return bounded(value, MAX_V1_BYTES)
        }

        private fun bounded(value: String, limit: Int): String {
            val bytes = value.toByteArray(Charsets.UTF_8)
            if (bytes.size > limit) fail("entry_too_large")
            // Reject malformed UTF-16 rather than replacing a user's characters when encoding.
            if (text(bytes) != value) fail("text_invalid")
            return value
        }

        fun encodeBook(book: Book): String {
            validateBook(book)
            if (book.version == 1) return encode(book.id, book.date, book.title, book.pages.single().body!!)
            // Keep the format and ID first so a recognizable partially written file can be inspected.
            val header = "{\"format\":\"$FORMAT_V2\",\"id\":" + JSONObject.quote(book.id) +
                ",\"date\":" + JSONObject.quote(book.date) + ",\"title\":" + JSONObject.quote(book.title) +
                ",\"kind\":" + JSONObject.quote(book.kind) + ",\"page_count\":" + book.pages.size + "}"
            val pages = book.pages.map { page ->
                JSONObject().put("id", page.id).also { row ->
                    val source = page.source
                    if (source == null) row.put("body", page.body)
                    else row.put("source_ref", source.reference).put("source_page", source.number)
                        .put("width", source.width).put("height", source.height)
                        .put("limitation", source.limitation ?: JSONObject.NULL)
                }
            }
            return bounded(header + "\n\n" + JSONArray(pages), MAX_BYTES)
        }

        private fun validateBook(book: Book) {
            if (!ID.matches(book.id) || book.kind !in kinds || book.version !in 1..2 ||
                book.pages.size !in 1..MAX_PAGES || book.pages.map { it.id }.toSet().size != book.pages.size ||
                book.version == 1 && (book.kind != "text" || book.pages.size != 1 || book.pages.single().id != book.id))
                fail("entry_invalid")
            validateFields(book.date, book.title, "", checkBody = false)
            for (page in book.pages) {
                if (!ID.matches(page.id)) fail("entry_invalid")
                if (book.kind == "text") {
                    if (page.source != null || page.body == null) fail("entry_invalid")
                    validateFields(book.date, book.title, page.body)
                    if (book.version == 2) bounded(page.body, MAX_PAGE_BYTES)
                } else {
                    val source = page.source ?: fail("entry_invalid")
                    if (page.body != null || !ID.matches(source.reference) || source.number !in 1..MAX_SOURCE_PAGES ||
                        source.width !in 0..100000 || source.height !in 0..100000 ||
                        source.limitation != null && !LIMITATION.matches(source.limitation) ||
                        source.limitation == null && (source.width == 0 || source.height == 0))
                        fail("entry_invalid")
                }
            }
        }

        fun parse(raw: String, id: String): Book {
            val meta = header(raw, id)
            val split = raw.indexOf("\n\n")
            if (split < 0 || split != raw.indexOf('\n')) fail("format_unrecognized")
            val body = raw.substring(split + 2)
            val date = meta.getString("date")
            val title = meta.getString("title")
            if (meta.getString("format") == FORMAT_V1) {
                bounded(raw, MAX_V1_BYTES)
                return Book(id, date, title, "text", 1, listOf(Page(id, body))).also(::validateBook)
            }
            bounded(raw, MAX_BYTES)
            val kind = meta.getString("kind")
            val pages = try {
                if ('\u0000' in body) fail("format_unrecognized")
                val tokenizer = JSONTokener(body)
                val parsed = tokenizer.nextValue() as? JSONArray ?: fail("format_unrecognized")
                if (tokenizer.nextClean() != '\u0000') fail("format_unrecognized")
                if (parsed.length() != meta.getInt("page_count")) fail("format_unrecognized")
                (0 until parsed.length()).map { index ->
                    val row = parsed.getJSONObject(index)
                    val keys = row.keys().asSequence().toSet()
                    val pageId = row.opt("id") as? String ?: fail("format_unrecognized")
                    if (kind == "text") {
                        if (keys != setOf("id", "body")) fail("format_unrecognized")
                        Page(pageId, body = row.opt("body") as? String ?: fail("format_unrecognized"))
                    } else {
                        if (keys != setOf("id", "source_ref", "source_page", "width", "height", "limitation"))
                            fail("format_unrecognized")
                        Page(pageId, source = SourcePage(row.opt("source_ref") as? String ?: fail("format_unrecognized"),
                            row.opt("source_page") as? Int ?: fail("format_unrecognized"),
                            row.opt("width") as? Int ?: fail("format_unrecognized"),
                            row.opt("height") as? Int ?: fail("format_unrecognized"),
                            if (row.isNull("limitation")) null else row.opt("limitation") as? String ?: fail("format_unrecognized")))
                    }
                }
            } catch (error: JournalDocumentFailure) { throw error }
            catch (_: Exception) { fail("format_unrecognized") }
            catch (_: StackOverflowError) { fail("format_unrecognized") }
            return Book(id, date, title, kind, 2, pages).also(::validateBook)
        }

        fun decode(raw: String, id: String): JSONObject = parse(raw, id).projection()

        private fun recoveryCandidate(raw: String, id: String): Boolean {
            if (raw.isEmpty()) return true
            val prefix = listOf(FORMAT_V1, FORMAT_V2).map { "{\"format\":\"$it\"" }
                .firstOrNull(raw::startsWith) ?: return false
            val expected = prefix + ",\"id\":" + JSONObject.quote(id)
            return raw.startsWith(expected) || expected.startsWith(raw)
        }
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
                val v1 = meta.getString("format") == FORMAT_V1
                val limit = if (v1) MAX_V1_BYTES else MAX_BYTES
                if (candidate.size != null && candidate.size > limit) fail("entry_too_large")
                item.put("date", meta.getString("date")).put("title", meta.getString("title"))
                    .put("format_version", if (v1) 1 else 2).put("kind", if (v1) "text" else meta.getString("kind"))
                    .put("page_count", if (v1) 1 else meta.getInt("page_count"))
            } catch (error: JournalDocumentFailure) {
                item.put("unavailable", error.code)
            } catch (_: Exception) { item.put("unavailable", "read_unavailable") }
            provider.checkCurrent()
            ordered.add(item)
        }
        ordered.sortWith(compareByDescending<JSONObject> { it.optString("date") }.thenByDescending { it.getString("id") })
        val entries = JSONArray(ordered.drop(offset).take(50))
        return JSONObject().put("entries", entries).put("total", ids.size)
            .put("next_offset", if (offset < ids.size - 50) offset + 50 else JSONObject.NULL)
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
                JSONObject().put("revision", revision(value)).put("entry", entry ?: JSONObject.NULL)
                    .put("recoverable_partial", entry == null && recoveryCandidate(value, id))
                    .also { if (entry?.optInt("format_version") == 1 || entry == null &&
                        value.toByteArray(Charsets.UTF_8).size <= MAX_V1_BYTES &&
                        !value.startsWith("{\"format\":\"$FORMAT_V2\"")) it.put("text", value) }
            } catch (_: Exception) { JSONObject().put("unreadable", true) }
        }
        result.put("current", projection(group.main))
            .put("recovery", projection(group.backup ?: group.pending))
        provider.checkCurrent()
        return result
    }

    fun readBook(id: String, expectedRevision: String, copy: String? = null): Book {
        if (!validRevision(expectedRevision)) fail("arguments_invalid")
        val group = group(id)
        val document = when (copy) {
            null -> {
                if (group.recovery != null) fail("recovery_required")
                group.main ?: fail("entry_not_found")
            }
            "current", "recovery" -> {
                if (group.recovery == null) fail("recovery_not_found")
                (if (copy == "current") group.main else group.backup ?: group.pending) ?: fail("entry_not_found")
            }
            else -> fail("arguments_invalid")
        }
        val previous = raw(document)
        if (revision(previous) != expectedRevision) fail("entry_changed")
        return parse(previous, id).also { provider.checkCurrent() }
    }

    fun sourceReferences(id: String): Set<String> {
        val group = group(id)
        if (group.recovery != null) fail("recovery_required")
        return group.main?.let { parse(raw(it), id).pages.mapNotNull { page -> page.source?.reference }.toSet() } ?: emptySet()
    }

    fun save(id: String, date: String, title: String, body: String, original: String?): JSONObject =
        saveRaw(id, encode(id, date, title, body), original, compareRevision = false)

    fun saveBook(book: Book, original: String?): JSONObject {
        if (original != null && !validRevision(original)) fail("arguments_invalid")
        return saveRaw(book.id, encodeBook(book), original, compareRevision = true)
    }

    private fun saveRaw(id: String, next: String, original: String?, compareRevision: Boolean): JSONObject {
        var changed = false
        try {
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
        val previous = raw(main)
        if ((if (compareRevision) revision(previous) else previous) != original) fail("entry_changed")
        val previousBook = parse(previous, id)
        val nextBook = parse(next, id)
        if (previousBook.kind != nextBook.kind || previousBook.version > nextBook.version ||
            !compareRevision && previousBook.version != 1) fail("format_unrecognized")
        if (previous == next) return saved(id, next, "saved")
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

    private fun saved(id: String, value: String, state: String): JSONObject {
        val entry = decode(value, id)
        return JSONObject().put("state", state).put("entry", entry).put("revision", revision(value))
            .also { if (entry.getInt("format_version") == 1) it.put("original_text", value) }
    }

    fun delete(id: String, original: String, compareRevision: Boolean = false): JSONObject {
        var changed = false
        try {
        if (compareRevision && !validRevision(original)) fail("arguments_invalid")
        val group = group(id)
        if (group.recovery != null) fail("recovery_required")
        val main = group.main ?: fail("entry_not_found")
        val previous = owned(main, id).first
        if ((if (compareRevision) revision(previous) else previous) != original) fail("entry_changed")
        if (!main.delete) fail("delete_unsupported")
        provider.checkCurrent()
        changed = true
        if (!provider.delete(main) || rows().any { it.key == main.key || it.name.equals(main.name, true) })
            fail("delete_unconfirmed", true)
        return JSONObject().put("state", "deleted")
        } catch (error: JournalDocumentFailure) { throw JournalDocumentFailure(error.code, changed || error.uncertain) }
        catch (_: Exception) { throw JournalDocumentFailure("operation_unconfirmed", changed) }
    }

    fun recover(id: String, action: String, currentText: String?, recoveryText: String,
        compareRevision: Boolean = false): JSONObject {
        var changed = false
        try {
        if (compareRevision && (!validRevision(recoveryText) || currentText != null && !validRevision(currentText)))
            fail("arguments_invalid")
        val group = group(id)
        val recovery = group.backup ?: group.pending ?: fail("recovery_not_found")
        val held = raw(recovery)
        if ((if (compareRevision) revision(held) else held) != recoveryText) fail("entry_changed")
        val current = group.main?.let { raw(it) }
        if ((if (compareRevision) current?.let(::revision) else current) != currentText) fail("entry_changed")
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
                if (current != null && runCatching { decode(current, id) }.isFailure && !recoveryCandidate(current, id))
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
                if (runCatching { decode(held, id) }.isFailure && !recoveryCandidate(held, id)) fail("format_unrecognized")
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
