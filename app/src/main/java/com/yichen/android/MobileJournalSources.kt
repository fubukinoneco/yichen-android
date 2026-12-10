package com.yichen.android

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.provider.DocumentsContract
import android.system.Os
import android.system.OsConstants
import android.util.AtomicFile
import java.io.File
import java.io.FileNotFoundException
import java.security.MessageDigest
import java.util.UUID
import org.json.JSONArray
import org.json.JSONObject

internal data class JournalPageRead(val data: JSONObject, val image: JournalPageRenderer.RenderedPage? = null)

/** Selected single-file sources only. All methods are confined to the workspace I/O queue. */
internal class MobileJournalSources(private val context: Context) {
    companion object {
        private const val FILE_LIMIT = 32
        private const val SOURCE_LIMIT = JournalPageRenderer.MAX_SOURCE_BYTES
        private const val BATCH_LIMIT = 256L * 1024 * 1024
        private const val SELECTION_TTL = 10 * 60 * 1000L
        private const val MAX_RECORD = 128 * 1024

        fun token() = UUID.randomUUID().toString().replace("-", "")
    }

    data class Owner(val root: File, val binding: String, val epoch: Long, val check: () -> Unit) {
        fun matches(other: Owner) = root == other.root && binding == other.binding && epoch == other.epoch
    }

    data class Original(val uri: Uri, val name: String, val fingerprint: String, val ref: String,
        val kind: String, val samsungOrder: String)

    data class Pick(val original: Original, val page: MobileJournalDocuments.Page)

    data class Preparation(val token: String, val kind: String, val picks: List<Pick>) {
        fun projection(): JSONObject = JSONObject().put("import_token", token).put("kind", kind)
            .put("pages", JSONArray(picks.mapIndexed { index, pick ->
                pick.page.summary(index + 1).put("filename", pick.original.name)
            }))
    }

    private data class Selection(val owner: Owner, val preparation: Preparation, val flags: Int, val expires: Long)
    private data class Fingerprint(val value: String, val size: Long)
    private data class Record(val original: Original, val pages: List<MobileJournalDocuments.Page>)
    private val selections = LinkedHashMap<String, Selection>()
    private val resolver get() = context.contentResolver

    private fun error(code: String): Nothing = throw JournalDocumentFailure(code)

    private fun requireUri(uri: Uri) {
        if (uri.scheme != "content" || uri.authority.isNullOrBlank() || uri.authority == context.packageName ||
            uri.authority!!.startsWith(context.packageName + ".") || uri.toString().length > 4096 ||
            DocumentsContract.isTreeUri(uri) || !DocumentsContract.isDocumentUri(context, uri))
            error("source_invalid")
    }

    fun prepare(owner: Owner, uris: List<Uri>, flags: Int, samsungOrder: String): Preparation {
        owner.check()
        requireOrder(samsungOrder)
        if (uris.size !in 1..FILE_LIMIT || uris.distinct().size != uris.size) error("source_selection_invalid")
        if (flags and Intent.FLAG_GRANT_READ_URI_PERMISSION == 0) error("source_permission_required")
        pruneSelections(owner)
        var budget = BATCH_LIMIT
        val picks = ArrayList<Pick>()
        for (uri in uris) {
            owner.check()
            requireUri(uri)
            if (flags and Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION == 0 && !MobilePersistedFileReads.hasRead(context, uri))
                error("source_permission_required")
            val name = sourceName(uri)
            val inspected = verified(owner, uri, null, false, minOf(budget, SOURCE_LIMIT)) { fingerprint, open ->
                val inspection = inspect(open, samsungOrder)
                val original = Original(uri, name, fingerprint.value, token(), inspection.kind, samsungOrder)
                budget -= fingerprint.size
                inspection.pages.map { page -> makePick(original, token(), page) }
            }
            picks += inspected
            if (picks.size > MobileJournalDocuments.MAX_SOURCE_PAGES) error("source_page_limit")
        }
        val kind = picks.firstOrNull()?.original?.kind ?: error("source_format_unsupported")
        if (picks.any { it.original.kind != kind } || uris.size > 1 && kind != "photo") error("source_selection_mixed")
        val prepared = Preparation(token(), kind, picks)
        owner.check()
        while (selections.size >= 8) selections.remove(selections.keys.first())
        selections[prepared.token] = Selection(owner, prepared, flags, SystemClock.elapsedRealtime() + SELECTION_TTL)
        return prepared
    }

    fun order(owner: Owner, id: String, order: String): Preparation {
        requireOrder(order)
        val selected = selection(owner, id)
        if (selected.preparation.kind != "samsung") error("source_order_invalid")
        val first = selected.preparation.picks.first().original
        if (first.samsungOrder == order) return selected.preparation
        val changed = verified(owner, first.uri, first.fingerprint, false) { _, open -> inspect(open, order) }
        val known = selected.preparation.picks.associateBy { it.page.source!!.number }
        if (changed.kind != "samsung" || changed.pages.map { it.sourcePage }.toSet() != known.keys)
            error("source_changed")
        val prepared = selected.preparation.copy(picks = changed.pages.map { page ->
            makePick(first.copy(samsungOrder = order), known.getValue(page.sourcePage).page.id, page)
        })
        owner.check()
        selections[id] = selected.copy(preparation = prepared)
        return prepared
    }

    fun prepared(owner: Owner, id: String): Preparation = selection(owner, id).preparation

    fun discard(owner: Owner, id: String) {
        owner.check()
        if (selections[id]?.owner?.matches(owner) == true) selections.remove(id)
    }

    private fun selection(owner: Owner, id: String): Selection {
        owner.check()
        pruneSelections(owner)
        return selections[id] ?: error("source_selection_expired")
    }

    private fun pruneSelections(owner: Owner) {
        val now = SystemClock.elapsedRealtime()
        selections.entries.removeAll { !it.value.owner.matches(owner) || it.value.expires <= now }
    }

    private fun inspect(open: () -> ParcelFileDescriptor, order: String): JournalPageRenderer.Inspection = try {
        JournalPageRenderer.inspect(open, order).also {
            if (it.kind !in setOf("photo", "samsung", "huawei") || it.pages.isEmpty() ||
                it.pages.size > MobileJournalDocuments.MAX_SOURCE_PAGES ||
                it.pages.map { page -> page.sourcePage }.toSet().size != it.pages.size)
                error("source_format_unsupported")
        }
    } catch (failure: JournalPageRenderer.Failure) { error(failure.code) }

    private fun makePick(original: Original, id: String, page: JournalPageRenderer.Page): Pick =
        Pick(original, MobileJournalDocuments.Page(id, source = MobileJournalDocuments.SourcePage(
            original.ref, page.sourcePage, page.width, page.height, page.limitation)))

    private fun requireOrder(order: String) {
        if (order !in setOf("ink-top", "source")) error("source_order_invalid")
    }

    private fun sourceName(uri: Uri): String {
        return try {
            resolver.query(uri, arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_FLAGS),
                Bundle(), null)?.use { cursor ->
                MobileSafDocuments.requireCompleteQuery(cursor)
                if (!cursor.moveToFirst()) error("source_missing")
                val flags = cursor.getLong(1)
                if (flags and DocumentsContract.Document.FLAG_VIRTUAL_DOCUMENT.toLong() != 0L) error("source_non_seekable")
                cursor.getString(0)?.filterNot(Char::isISOControl)?.trim()?.take(160)?.takeIf { it.isNotEmpty() }
            } ?: error("source_unavailable")
        } catch (_: SecurityException) { error("source_permission_required") }
        catch (_: FileNotFoundException) { sourceNotFound(uri) }
    }

    private fun sourceNotFound(uri: Uri): Nothing {
        val present = try {
            resolver.query(uri, arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID), Bundle(), null)?.use { cursor ->
                MobileSafDocuments.requireCompleteQuery(cursor)
                val result = cursor.moveToFirst()
                MobileSafDocuments.requireCompleteQuery(cursor)
                result
            }
        } catch (_: SecurityException) { error("source_permission_required") }
        catch (_: Exception) { null }
        error(if (present == false) "source_missing" else "source_unavailable")
    }

    private fun fingerprint(owner: Owner, descriptor: ParcelFileDescriptor, budget: Long): Fingerprint {
        val fd = descriptor.fileDescriptor
        try { Os.lseek(fd, 0, OsConstants.SEEK_SET) } catch (_: Exception) { error("source_non_seekable") }
        if (budget <= 0 || descriptor.statSize > budget) error("source_too_large")
        val digest = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(64 * 1024)
        var size = 0L
        while (true) {
            owner.check()
            val count = try { Os.read(fd, buffer, 0, buffer.size) } catch (_: Exception) { error("source_unavailable") }
            if (count <= 0) break
            size += count
            if (size > budget) error("source_too_large")
            digest.update(buffer, 0, count)
        }
        if (size <= 0) error("source_empty")
        Os.lseek(fd, 0, OsConstants.SEEK_SET)
        return Fingerprint(MobileJournalDocuments.hex(digest.digest()), size)
    }

    private fun openSource(owner: Owner, uri: Uri, persisted: Boolean): ParcelFileDescriptor {
        owner.check()
        if (persisted && !MobilePersistedFileReads.hasRead(context, uri)) error("source_permission_required")
        return try { resolver.openFileDescriptor(uri, "r") ?: error("source_unavailable") }
        catch (_: SecurityException) { error("source_permission_required") }
        catch (_: FileNotFoundException) { sourceNotFound(uri) }
    }

    // Read twice on the same descriptor around rendering. No stat-only trust or on-disk snapshots.
    private fun <T> verified(owner: Owner, uri: Uri, expected: String?, persisted: Boolean, budget: Long = SOURCE_LIMIT,
        use: (Fingerprint, () -> ParcelFileDescriptor) -> T): T =
        openSource(owner, uri, persisted).use { descriptor ->
            val before = fingerprint(owner, descriptor, budget)
            if (expected != null && expected != before.value) error("source_changed")
            val result = try {
                Result.success(use(before) {
                    owner.check()
                    ParcelFileDescriptor.dup(descriptor.fileDescriptor)
                })
            } catch (failure: JournalPageRenderer.Failure) {
                Result.failure(failure)
            }
            if (fingerprint(owner, descriptor, budget) != before) error("source_changed")
            if (persisted && !MobilePersistedFileReads.hasRead(context, uri)) error("source_permission_required")
            owner.check()
            result.getOrThrow()
        }

    fun readPrepared(owner: Owner, id: String, pageId: String, region: JournalPageRenderer.Region?, maxEdge: Int): JournalPageRead {
        val picks = selection(owner, id).preparation.picks
        val index = picks.indexOfFirst { it.page.id == pageId }
        if (index < 0) error("page_not_found")
        val pick = picks[index]
        return render(page = pick.page, number = index + 1) {
            renderSource(owner, pick.original, pick.page.source!!, false, region, maxEdge)
        }
    }

    fun read(owner: Owner, book: MobileJournalDocuments.Book, page: MobileJournalDocuments.Page, number: Int,
        region: JournalPageRenderer.Region?, maxEdge: Int): JournalPageRead {
        if (page.body != null) {
            owner.check()
            if (region != null) error("arguments_invalid")
            return JournalPageRead(page.summary(number).put("state", "ready").put("kind", "text").put("text", page.body))
        }
        val source = page.source ?: error("format_unrecognized")
        return render(page, number) {
            val original = resolve(owner, book, page)
            renderSource(owner, original, source, true, region, maxEdge)
        }
    }

    private fun render(page: MobileJournalDocuments.Page, number: Int,
        read: () -> JournalPageRenderer.RenderedPage): JournalPageRead {
        val metadata = page.summary(number).put("kind", "image").put("limitation", JSONObject.NULL)
        return try {
            val image = read()
            JournalPageRead(metadata.put("state", "ready").put("warning", image.warning), image)
        } catch (failure: JournalDocumentFailure) {
            if (failure.code !in setOf("source_missing", "source_permission_required", "source_unavailable",
                    "source_changed", "source_too_large", "source_empty", "source_non_seekable"))
                throw failure
            JournalPageRead(metadata.put("state", when (failure.code) {
                "source_too_large", "source_empty", "source_non_seekable" -> "source_unavailable"
                else -> failure.code
            }).put("reason", failure.code))
        } catch (failure: JournalPageRenderer.Failure) {
            val state = when (failure.code) {
                "source_changed" -> "source_changed"
                "source_unavailable", "source_unreadable", "source_too_large", "source_unseekable",
                "source_not_readonly" -> "source_unavailable"
                else -> "page_unsupported"
            }
            JournalPageRead(metadata.put("state", state).put("reason", failure.code)
                .put("limitation", if (state == "page_unsupported") failure.code else JSONObject.NULL))
        }
    }

    private fun renderSource(owner: Owner, original: Original, source: MobileJournalDocuments.SourcePage,
        persisted: Boolean, region: JournalPageRenderer.Region?, maxEdge: Int): JournalPageRenderer.RenderedPage =
        verified(owner, original.uri, original.fingerprint, persisted) { _, open ->
            // The record and SHA-256 bind the original and page. Its old
            // capability assessment is only a hint, never a permanent veto.
            val expected = JournalPageRenderer.Page(source.number, source.width, source.height)
            JournalPageRenderer.read(open, source.number, original.samsungOrder, region, maxEdge, expectedPage = expected)
        }

    fun verify(owner: Owner, book: MobileJournalDocuments.Book, pages: List<MobileJournalDocuments.Page>) {
        val sources = pages.filter { it.source != null }.map { resolve(owner, book, it) }.distinctBy { it.ref }
        for (original in sources) {
            openSource(owner, original.uri, true).use {
                if (fingerprint(owner, it, SOURCE_LIMIT).value != original.fingerprint) error("source_changed")
                if (!MobilePersistedFileReads.hasRead(context, original.uri)) error("source_permission_required")
            }
        }
        owner.check()
    }

    /** Persist metadata only after explicit Save and before the recoverable journal write. */
    fun <T> commit(owner: Owner, selectionId: String, bookId: String, picks: List<Pick>, save: () -> T): T {
        val selection = selection(owner, selectionId)
        val created = mutableListOf<Original>()
        var saving = false
        try {
            for ((original, pages) in picks.groupBy { it.original }) {
                owner.check()
                openSource(owner, original.uri, false).use {
                    if (fingerprint(owner, it, SOURCE_LIMIT).value != original.fingerprint) error("source_changed")
                }
                val file = recordFile(owner, bookId, original.ref)
                if (file.baseFile.exists() || File(file.baseFile.path + ".bak").exists()) error("source_reference_conflict")
                if (!MobilePersistedFileReads.acquire(context, original.uri, original.ref, selection.flags))
                    error("source_permission_required")
                created.add(original)
                if (!MobilePersistedFileReads.hasRead(context, original.uri)) error("source_permission_required")
                owner.check()
                val row = JSONObject().put("version", 1).put("uri", original.uri.toString()).put("name", original.name)
                    .put("sha256", original.fingerprint).put("kind", original.kind).put("samsung_order", original.samsungOrder)
                    .put("pages", JSONArray(pages.mapIndexed { index, pick -> pick.page.summary(index + 1) }))
                if (!file.baseFile.parentFile.isDirectory && !file.baseFile.parentFile.mkdirs())
                    error("source_registry_unavailable")
                MobilePersistedFileReads.writeJson(file, row)
                if (record(owner, bookId, original.ref) != Record(original, pages.map { it.page }))
                    error("source_registry_unavailable")
            }
            // Never leave a usable token for a repeated write after any possible manifest mutation.
            saving = true
            val result = save()
            selections.remove(selectionId)
            return result
        } catch (failure: Exception) {
            val unknown = saving && (failure !is JournalDocumentFailure || failure.uncertain)
            if (unknown) selections.remove(selectionId)
            else for (original in created) runCatching { removeRecord(owner, bookId, original) }
            if (failure is JournalDocumentFailure) throw failure
            throw JournalDocumentFailure("source_registry_unavailable", unknown)
        }
    }

    private fun resolve(owner: Owner, book: MobileJournalDocuments.Book, page: MobileJournalDocuments.Page): Original {
        val expected = page.source ?: error("format_unrecognized")
        val record = record(owner, book.id, expected.reference) ?: error("source_permission_required")
        if (book.kind != record.original.kind || page !in record.pages) error("source_changed")
        return record.original
    }

    private fun folder(owner: Owner, book: String): File {
        if (!MobileJournalDocuments.validId(book)) error("entry_invalid")
        val binding = MobileJournalDocuments.revision(owner.binding)
        val path = File(owner.root, "state/journal_sources/$binding/$book")
        if (path.canonicalFile != path.absoluteFile) error("source_registry_unavailable")
        return path
    }

    private fun recordFile(owner: Owner, book: String, ref: String): AtomicFile {
        if (!MobileJournalDocuments.validId(ref)) error("source_invalid")
        val path = File(folder(owner, book), "$ref.json")
        if (path.canonicalFile != path.absoluteFile) error("source_registry_unavailable")
        return AtomicFile(path)
    }

    private fun record(owner: Owner, book: String, ref: String): Record? {
        owner.check()
        val file = recordFile(owner, book, ref)
        if (!file.baseFile.exists() && !File(file.baseFile.path + ".bak").exists()) return null
        return try {
            val bytes = file.openRead().use { it.readNBytes(MAX_RECORD + 1) }
            if (bytes.size > MAX_RECORD) error("source_registry_unavailable")
            val row = JSONObject(bytes.toString(Charsets.UTF_8))
            val original = Original(Uri.parse(row.getString("uri")), row.getString("name"), row.getString("sha256"),
                ref, row.getString("kind"), row.getString("samsung_order"))
            requireUri(original.uri)
            if (row.getInt("version") != 1 || !MobileJournalDocuments.validRevision(original.fingerprint) ||
                original.kind !in setOf("photo", "samsung", "huawei")) error("source_registry_unavailable")
            requireOrder(original.samsungOrder)
            val pages = row.getJSONArray("pages")
            if (pages.length() !in 1..MobileJournalDocuments.MAX_PAGES) error("source_registry_unavailable")
            Record(original, (0 until pages.length()).map { index ->
                val item = pages.getJSONObject(index)
                MobileJournalDocuments.Page(item.getString("page_id"), source = MobileJournalDocuments.SourcePage(
                    ref, item.getInt("source_page"), item.getInt("width"), item.getInt("height"),
                    if (item.isNull("limitation")) null else item.getString("limitation")))
            })
        } catch (_: Exception) { error("source_registry_unavailable") }
    }

    private fun removeRecord(owner: Owner, book: String, original: Original) {
        MobilePersistedFileReads.release(context, original.uri, original.ref)
        recordFile(owner, book, original.ref).delete()
    }

    /** Clean metadata/leases only after a confirmed mutation without unresolved recovery. */
    fun pruneBook(owner: Owner, book: String, keep: Set<String>) {
        owner.check()
        val directory = folder(owner, book)
        for (name in directory.list().orEmpty()) {
            val ref = name.removeSuffix(".json")
            if (ref == name || !MobileJournalDocuments.validId(ref) || ref in keep) continue
            owner.check()
            val item = record(owner, book, ref) ?: continue
            removeRecord(owner, book, item.original)
        }
        if (keep.isEmpty()) directory.delete()
    }
}
