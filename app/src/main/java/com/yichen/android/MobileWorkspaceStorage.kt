package com.yichen.android

import android.content.Context
import android.net.Uri
import android.os.Bundle
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.os.OperationCanceledException
import android.os.ParcelFileDescriptor
import android.provider.DocumentsContract
import android.util.AtomicFile
import android.util.Base64
import java.io.ByteArrayOutputStream
import java.io.File
import java.lang.ref.WeakReference
import java.util.UUID
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.nio.file.Files
import java.security.MessageDigest
import org.json.JSONObject
import org.json.JSONArray

/** Shared live SAF grant/tree boundary. It grants neither the model nor a renderer mutation authority. */
internal object MobileSafDocuments {
    fun requireCompleteQuery(cursor: android.database.Cursor) {
        val extras = cursor.extras
        val loading = extras.get(DocumentsContract.EXTRA_LOADING)
        if (loading != null && loading != false || extras.containsKey(DocumentsContract.EXTRA_ERROR))
            throw JournalDocumentFailure("provider_unavailable")
    }

    fun sameTree(left: Uri, right: Uri): Boolean = runCatching {
        left.scheme == "content" && right.scheme == "content" && left.authority == right.authority &&
            DocumentsContract.isTreeUri(left) && DocumentsContract.isTreeUri(right) &&
            DocumentsContract.getTreeDocumentId(left) == DocumentsContract.getTreeDocumentId(right)
    }.getOrDefault(false)

    fun trees(context: Context): List<Uri> = context.contentResolver.persistedUriPermissions
        .filter { it.isReadPermission && DocumentsContract.isTreeUri(it.uri) }.map { it.uri }

    fun requireTree(context: Context, tree: Uri, write: Boolean = false): Uri {
        if (tree.scheme != "content" || tree.authority == context.packageName ||
            tree.authority?.startsWith(context.packageName + ".") == true || !DocumentsContract.isTreeUri(tree))
            throw JournalDocumentFailure("system_permission_denied")
        val grant = context.contentResolver.persistedUriPermissions.singleOrNull { sameTree(it.uri, tree) && it.isReadPermission }
            ?: throw JournalDocumentFailure("system_permission_denied")
        if (write && !grant.isWritePermission) throw JournalDocumentFailure("system_write_permission_denied")
        return grant.uri
    }

    fun requireWithin(context: Context, tree: Uri, document: Uri, write: Boolean = false) {
        requireTree(context, tree, write)
        if (document.scheme != "content" || document.authority != tree.authority)
            throw JournalDocumentFailure("resource_outside_tree")
        val root = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        if (document != root && !DocumentsContract.isChildDocument(context.contentResolver, root, document))
            throw JournalDocumentFailure("resource_outside_tree")
    }
}

/** Identity-owned binding metadata and one bounded I/O queue; journal bodies never enter private storage. */
internal class MobileWorkspaceStorage(context: Context, private val authenticated: () -> Boolean,
    private val identitySession: () -> String, private val foreground: () -> Boolean) {
    private val context = requireNotNull(context.applicationContext)
    private val main = Handler(Looper.getMainLooper())
    private val worker = ThreadPoolExecutor(1, 1, 30L, TimeUnit.SECONDS, ArrayBlockingQueue<Runnable>(8),
        { work -> Thread(work, "Yichen-journal-files").apply { isDaemon = true } }, ThreadPoolExecutor.AbortPolicy())
        .apply { allowCoreThreadTimeOut(true) }
    private data class Scope(val root: File, val session: String, val generation: Long, val epoch: Long)
    private data class Binding(val tree: Uri, val id: String)
    @Volatile private var scope: Scope? = null
    @Volatile private var closed = false
    @Volatile private var epoch = 0L
    @Volatile private var access = WeakReference<DeviceAccess>(null)
    @Volatile private var currentBinding: Binding? = null
    @Volatile private var bindingReady = false
    private var prepared: Pair<Scope, String>? = null
    private val documentCancellation = ThreadLocal<CancellationSignal?>()

    fun bind(access: DeviceAccess) { this.access = WeakReference(access); access.bindWorkspaceStorage(this) }
    fun unbind(access: DeviceAccess) {
        if (this.access.get() === access) this.access = WeakReference(null)
        access.unbindWorkspaceStorage(this)
    }

    fun bindRoot(root: File?, session: String, generation: Long) {
        check(Looper.myLooper() == Looper.getMainLooper())
        val prior = scope
        val canonical = root?.canonicalFile
        if (canonical != null) require(canonical.toPath().startsWith(context.filesDir.canonicalFile.toPath()))
        if (prior?.root == canonical && prior?.session == session && prior?.generation == generation) return
        epoch += 1
        currentBinding = null; bindingReady = false
        scope = if (canonical != null && session.isNotBlank() && generation > 0 && authenticated() && identitySession() == session)
            Scope(canonical, session, generation, epoch) else null
        scope?.let { expected -> enqueue { initialize(expected) } }
    }

    fun invalidate() {
        epoch += 1
        scope = scope?.copy(epoch = epoch)
    }

    fun close() { closed = true; scope = null; currentBinding = null; bindingReady = false; access = WeakReference(null); worker.shutdown() }

    fun workFolderGranted(): Boolean? {
        if (!bindingReady || scope == null) return null
        val tree = currentBinding?.tree ?: return false
        return runCatching { MobileSafDocuments.requireTree(context, tree, write = true); true }.getOrDefault(false)
    }

    internal data class DirectoryUiBinding(val tree: Uri?, val epoch: Long)

    fun directoryUiBinding(session: String): DirectoryUiBinding? {
        val expected = scope ?: return null
        if (closed || !bindingReady || expected.session != session || !authenticated() || identitySession() != session)
            return null
        val tree = currentBinding?.tree
        return if (scope == expected) DirectoryUiBinding(tree, expected.epoch) else null
    }

    private fun check(expected: Scope) {
        if (closed || scope != expected || !authenticated() || identitySession() != expected.session)
            throw JournalDocumentFailure("scope_changed")
        if (documentCancellation.get()?.isCanceled == true) throw JournalDocumentFailure("cancelled")
    }

    private fun metadata(expected: Scope) = AtomicFile(File(expected.root, "workspace_storage_binding.json"))

    private fun binding(expected: Scope): Binding? {
        check(expected)
        val file = metadata(expected)
        if (!file.baseFile.exists() && !File(file.baseFile.path + ".bak").exists()) return null
        try {
            val bytes = file.openRead().use { it.readNBytes(4097) }
            if (bytes.size > 4096) throw JournalDocumentFailure("binding_invalid")
            val value = JSONObject(String(bytes, Charsets.UTF_8))
            if (value.keys().asSequence().toSet() != setOf("tree", "binding_id") ||
                value.opt("tree") !is String || value.opt("binding_id") !is String || value.getString("binding_id").isBlank())
                throw JournalDocumentFailure("binding_invalid")
            return Binding(Uri.parse(value.getString("tree")), value.getString("binding_id"))
        } catch (error: JournalDocumentFailure) { throw error }
        catch (_: Exception) { throw JournalDocumentFailure("binding_unavailable") }
    }

    private fun persist(expected: Scope, value: Binding) {
        check(expected)
        if (!expected.root.isDirectory && !expected.root.mkdirs()) throw JournalDocumentFailure("binding_unavailable")
        val file = metadata(expected)
        val output = file.startWrite()
        try {
            output.write(JSONObject().put("tree", value.tree.toString()).put("binding_id", value.id)
                .toString().toByteArray(Charsets.UTF_8))
            check(expected)
            file.finishWrite(output)
        } catch (error: Exception) { file.failWrite(output); throw error }
    }

    private fun enqueue(action: () -> Unit): Boolean = try {
        worker.execute { runCatching(action) }; true
    } catch (_: java.util.concurrent.RejectedExecutionException) { false }

    private fun initialize(expected: Scope) {
        var failure: String? = null
        try {
            val value = resolveBinding(expected)
            check(expected); currentBinding = value; bindingReady = true
            if (value != null && workFolderGranted() == true) prepareDirectories(expected, value)
            for (library in ImageLibrary.entries) {
                privateImageLibrary(expected, library).call("status", JSONObject())
            }
        } catch (error: Exception) {
            if (scope == expected) bindingReady = true
            failure = (error as? JournalDocumentFailure)?.code ?: "directory_unavailable"
        } finally {
            val code = failure
            main.post { if (scope == expected && !closed) {
                access.get()?.refresh(); access.get()?.guideIfNeeded()
                if (code != null) access.get()?.workspaceInitializationFailed(code)
            } }
        }
    }

    // An additional read grant is not an explicit work-folder choice, even when it is the only grant.
    private fun resolveBinding(expected: Scope): Binding? = binding(expected)

    private fun prepareDirectories(expected: Scope, value: Binding) {
        if (prepared == (expected to value.id)) return
        for (names in listOf(listOf("beichendata", "documents"), listOf("beichendata", "日志")))
            directory(expected, value, names, create = true)
        prepared = expected to value.id
    }

    fun systemGrantsChanged() {
        invalidate()
        scope?.let { expected -> enqueue { initialize(expected) } }
    }

    fun confirmTree(tree: Uri, session: String, selectionEpoch: Long, reply: (String?) -> Unit) {
        val current = scope
        if (current == null || current.session != session || current.epoch != selectionEpoch) { reply("scope_changed"); return }
        // A human's explicit rebinding fences an already running I/O operation before it can continue.
        invalidate()
        val expected = scope ?: run { reply("scope_changed"); return }
        if (!enqueue {
            val error = runCatching {
                check(expected)
                val granted = MobileSafDocuments.requireTree(context, tree, write = true)
                val prior = binding(expected)
                val next = if (prior != null && MobileSafDocuments.sameTree(prior.tree, granted)) prior
                    else Binding(granted, UUID.randomUUID().toString())
                prepareDirectories(expected, next)
                persist(expected, next)
                check(expected); currentBinding = next; bindingReady = true
            }.exceptionOrNull()
            main.post { if (scope == expected && !closed) reply((error as? JournalDocumentFailure)?.code ?: if (error != null) "directory_unavailable" else null) }
        }) reply("busy")
    }

    fun chooseDirectory(session: String): Boolean {
        val expected = scope ?: return false
        if (session != expected.session || !foreground()) return false
        val tree = binding(expected)?.tree
        return main.post {
            if (scope == expected && foreground() && !closed) access.get()?.chooseWorkspaceDirectory(this, session, tree, expected.epoch)
        }
    }

    fun isSelectionCurrent(session: String, selectionEpoch: Long): Boolean = scope?.let {
        !closed && it.session == session && it.epoch == selectionEpoch && authenticated() && identitySession() == session
    } == true

    fun requestDirectorySelection(session: String): Boolean {
        val expected = scope ?: return false
        if (expected.session != session || !foreground()) return false
        return enqueue { check(expected); chooseDirectory(session) }
    }

    fun callJson(session: String, generation: Long, operation: String, arguments: String): String {
        val expected = scope
        if (expected == null || expected.session != session || expected.generation != generation ||
            !foreground() || Looper.myLooper() == Looper.getMainLooper()) return failure("scope_changed")
        return try {
            worker.submit<String> {
                var completed = false
                try {
                    check(expected)
                    val request = JSONObject(arguments)
                    val result = call(expected, operation, request)
                    completed = true
                    check(expected)
                    JSONObject().put("ok", true).put("data", result).toString()
                } catch (error: JournalDocumentFailure) { failure(error.code, error.uncertain || completed &&
                    operation in setOf("journal.entries.save", "journal.entries.delete", "journal.entries.recover")) }
                catch (_: Exception) { failure("operation_unconfirmed", operation in setOf("journal.entries.save", "journal.entries.delete", "journal.entries.recover")) }
            }.get()
        } catch (_: java.util.concurrent.RejectedExecutionException) { failure("busy") }
        catch (_: Exception) { failure("operation_unconfirmed", true) }
    }

    private enum class ImageLibrary(val prefix: String, val errorPrefix: String, val namespace: String, val folders: List<String>) {
        MEMES("meme.storage.", "mobile.memes.", "memes", listOf("beichendata", "memes")),
        STICKERS("sticker.storage.", "mobile.framework_stickers.", "framework_stickers", listOf("beichendata", "framework", "stickers"))
    }

    /** The two capabilities have fixed, separate roots; callers cannot supply a directory. */
    fun memeCallJson(session: String, generation: Long, operation: String, arguments: String): String =
        imageStorageCallJson(session, generation, operation, arguments, ImageLibrary.MEMES)

    fun frameworkStickerCallJson(session: String, generation: Long, operation: String, arguments: String): String =
        imageStorageCallJson(session, generation, operation, arguments, ImageLibrary.STICKERS)

    /** Ordinary documents stay under this one fixed module root, never an arbitrary granted tree. */
    fun documentCallJson(session: String, generation: Long, operation: String, arguments: String,
        cancellation: CancellationSignal? = null): String {
        val expected = scope
        fun failed(code: String, unknown: Boolean = false, recoveryPaths: List<String> = emptyList()) = JSONObject().put("ok", false)
            .put("error_code", "mobile.documents.$code").put("outcome_unknown", unknown).also {
                if (recoveryPaths.isNotEmpty()) it.put("recovery_paths", JSONArray(recoveryPaths))
                    .put("recovery_presence", "inspect_before_recovery")
            }.toString()
        if (expected == null || expected.session != session || expected.generation != generation ||
            Looper.myLooper() == Looper.getMainLooper()) return failed("scope_changed")
        if (operation !in setOf("status", "list", "describe", "create_text", "create_directory", "publish_directory", "prepare_delete", "delete",
                "read_text_for_update", "update_text", "append_text"))
            return failed("operation_not_allowed")
        return try {
            worker.submit<String> {
                var completed = false
                documentCancellation.set(cancellation)
                try {
                    check(expected)
                    if (arguments.toByteArray(Charsets.UTF_8).size > 400 * 1024) throw JournalDocumentFailure("arguments_invalid")
                    val result = documentCall(expected, operation, JSONObject(arguments))
                    completed = true
                    check(expected)
                    JSONObject().put("ok", true).put("data", result).toString()
                } catch (error: TextDocumentFailure) { failed(error.code, error.uncertain, error.recoveryNames) }
                catch (error: JournalDocumentFailure) { failed(error.code, error.uncertain || completed &&
                    operation in setOf("create_text", "create_directory", "publish_directory", "delete", "update_text", "append_text")) }
                catch (error: Exception) {
                    failed(if (operation == "describe" && error is OperationCanceledException) "cancelled" else "operation_unconfirmed",
                        operation in setOf("create_text", "create_directory", "publish_directory", "delete", "update_text", "append_text"))
                }
                finally { documentCancellation.remove() }
            }.get()
        } catch (_: java.util.concurrent.RejectedExecutionException) { failed("busy") }
        catch (_: Exception) { failed("operation_unconfirmed", operation in setOf("create_text", "create_directory", "publish_directory", "delete", "update_text", "append_text")) }
    }

    /** A read-only SAF descriptor, not a content URI reinterpreted as a filesystem path. */
    fun openWorkspaceDocument(session: String, generation: Long, bindingId: String, path: String,
        documentUri: String, cancellation: CancellationSignal? = null): ParcelFileDescriptor {
        val expected = scope ?: throw JournalDocumentFailure("scope_changed")
        if (expected.session != session || expected.generation != generation || Looper.myLooper() == Looper.getMainLooper())
            throw JournalDocumentFailure("scope_changed")
        return worker.submit<ParcelFileDescriptor> {
            documentCancellation.set(cancellation)
            try {
                val value = documentBinding(expected, bindingId)
                val (parent, item) = documentTarget(expected, value, documentParts(path))
                if (item.key != documentUri || item.directory) throw JournalDocumentFailure("document_source_changed")
                check(expected)
                val descriptor = context.contentResolver.openFileDescriptor(Uri.parse(item.key), "r", cancellation)
                    ?: throw JournalDocumentFailure("read_unavailable")
                try {
                    check(expected); MobileSafDocuments.requireWithin(context, value.tree, parent)
                    check(expected)
                    descriptor
                } catch (error: Exception) { descriptor.close(); throw error }
            } finally { documentCancellation.remove() }
        }.get()
    }

    private fun documentBinding(expected: Scope, id: String): Binding {
        val value = binding(expected) ?: throw JournalDocumentFailure("authorization_required")
        if (value.id != id) throw JournalDocumentFailure("binding_changed")
        MobileSafDocuments.requireTree(context, value.tree)
        return value
    }

    private fun documentParts(path: String, root: Boolean = false): List<String> {
        if (path.isEmpty() && root) return emptyList()
        val parts = path.split('/')
        if (path.isEmpty() || path.toByteArray(Charsets.UTF_8).size > 464 || parts.size > 8 ||
            parts.any { it.isEmpty() || it.startsWith('.') || it.toByteArray(Charsets.UTF_8).size > 120 } ||
            path.any { it.isISOControl() || it == '\\' || it == ':' }) throw JournalDocumentFailure("path_invalid")
        return parts
    }

    private fun documentFolder(expected: Scope, value: Binding, parts: List<String>): Uri? =
        directory(expected, value, listOf("beichendata", "documents") + parts, create = false)

    private fun matchingDocument(expected: Scope, value: Binding, parent: Uri, name: String): JournalDocumentProvider.Document? {
        val rows = childDocuments(expected, value.tree, parent).filter { it.name.equals(name, true) }
        if (rows.size > 1 || rows.any { it.name != name }) throw JournalDocumentFailure("name_conflict")
        return rows.singleOrNull()
    }

    private fun documentTarget(expected: Scope, value: Binding, parts: List<String>): Pair<Uri, JournalDocumentProvider.Document> {
        val parent = documentFolder(expected, value, parts.dropLast(1)) ?: throw JournalDocumentFailure("file_not_found")
        return parent to (matchingDocument(expected, value, parent, parts.last()) ?: throw JournalDocumentFailure("file_not_found"))
    }

    private fun documentDescription(expected: Scope, value: Binding, path: String, digest: Boolean = false): JSONObject {
        val (parent, item) = documentTarget(expected, value, documentParts(path))
        if (item.directory) throw JournalDocumentFailure("file_not_readable_text")
        val uri = Uri.parse(item.key)
        val modified = context.contentResolver.query(uri, arrayOf(DocumentsContract.Document.COLUMN_LAST_MODIFIED),
            Bundle(), documentCancellation.get())?.use {
            if (!it.moveToFirst()) throw JournalDocumentFailure("document_source_changed")
            if (it.isNull(0)) JSONObject.NULL else it.getLong(0)
        } ?: throw JournalDocumentFailure("provider_unavailable")
        val result = JSONObject().put("binding_id", value.id).put("path", path).put("uri", item.key)
            .put("parent_uri", parent.toString()).put("name", item.name).put("size_bytes", item.size ?: JSONObject.NULL)
            .put("last_modified", modified)
        if (digest) {
            if (!item.delete) throw JournalDocumentFailure("delete_unsupported")
            if (item.size == null || item.size > 100L * 1024 * 1024) throw JournalDocumentFailure("delete_file_too_large")
            val sha = MessageDigest.getInstance("SHA-256")
            var size = 0L
            context.contentResolver.openInputStream(uri)?.use { input ->
                val buffer = ByteArray(32 * 1024)
                while (true) {
                    check(expected); MobileSafDocuments.requireWithin(context, value.tree, uri)
                    val count = input.read(buffer)
                    if (count < 0) break
                    if (count == 0) throw JournalDocumentFailure("provider_read_stalled")
                    size += count
                    if (size > item.size) throw JournalDocumentFailure("delete_source_changed")
                    sha.update(buffer, 0, count)
                }
            } ?: throw JournalDocumentFailure("read_unavailable")
            if (size != item.size || documentDescription(expected, value, path).toString() != result.toString())
                throw JournalDocumentFailure("delete_source_changed")
            result.put("sha256", sha.digest().joinToString("") { "%02x".format(it.toInt() and 255) })
        }
        check(expected)
        return result
    }

    private fun createDocumentDirectory(expected: Scope, value: Binding, parent: Uri, name: String): Uri {
        val before = childDocuments(expected, value.tree, parent)
        if (before.any { it.name.equals(name, true) }) throw JournalDocumentFailure("already_exists")
        if (!canCreate(expected, value.tree, parent)) throw JournalDocumentFailure("safe_update_unsupported")
        check(expected)
        val created = DocumentsContract.createDocument(context.contentResolver, parent, DocumentsContract.Document.MIME_TYPE_DIR, name)
            ?: throw JournalDocumentFailure("directory_creation_unconfirmed", true)
        try {
            val actual = matchingDocument(expected, value, parent, name)
            if (actual == null || actual.key != created.toString() || !actual.directory || before.any { it.key == actual.key })
                throw JournalDocumentFailure("directory_creation_unconfirmed", true)
        } catch (_: Exception) { throw JournalDocumentFailure("directory_creation_unconfirmed", true) }
        return created
    }

    private fun createDocumentFile(expected: Scope, value: Binding, parent: Uri, name: String, input: java.io.InputStream,
        size: Long): JournalDocumentProvider.Document {
        val before = childDocuments(expected, value.tree, parent)
        if (before.any { it.name.equals(name, true) }) throw JournalDocumentFailure("already_exists")
        if (!canCreate(expected, value.tree, parent)) throw JournalDocumentFailure("safe_update_unsupported")
        val provider = SafJournalProvider(expected, value, parent, 16 * 1024 * 1024) { "application/octet-stream" }
        val pendingName = ".yichen-document-" + UUID.randomUUID().toString()
        var changed = false
        try {
            changed = true
            val pending = provider.create(pendingName)
            if (pending.directory || pending.size != 0L || !pending.write || !pending.rename || before.any { it.key == pending.key })
                throw JournalDocumentFailure("new_file_unconfirmed", true)
            val sha = MessageDigest.getInstance("SHA-256")
            var count = 0L
            context.contentResolver.openOutputStream(Uri.parse(pending.key), "w")?.use { output ->
                val buffer = ByteArray(32 * 1024)
                while (true) {
                    check(expected); MobileSafDocuments.requireTree(context, value.tree, write = true)
                    val read = input.read(buffer)
                    if (read < 0) break
                    if (read == 0) throw JournalDocumentFailure("provider_read_stalled")
                    count += read
                    if (count > size) throw JournalDocumentFailure("document_source_changed")
                    sha.update(buffer, 0, read); output.write(buffer, 0, read)
                }
                output.flush()
            } ?: throw JournalDocumentFailure("write_unconfirmed", true)
            if (count != size || !MessageDigest.getInstance("SHA-256").digest(provider.read(pending)).contentEquals(sha.digest()))
                throw JournalDocumentFailure("write_unconfirmed", true)
            if (matchingDocument(expected, value, parent, name) != null) throw JournalDocumentFailure("already_exists", true)
            val published = provider.rename(pending, name)
            val checked = matchingDocument(expected, value, parent, name)
            if (checked == null || checked.key != published.key || checked.directory || checked.size != size ||
                childDocuments(expected, value.tree, parent).any { it.key == pending.key && it.name == pendingName })
                throw JournalDocumentFailure("publication_unknown", true)
            return checked
        } catch (error: JournalDocumentFailure) { throw JournalDocumentFailure(error.code, changed || error.uncertain) }
        catch (_: Exception) { throw JournalDocumentFailure("publication_unknown", changed) }
    }

    private fun publishDocumentDirectory(expected: Scope, value: Binding, source: File, parent: Uri, name: String, targetPath: String) {
        val staging = File(expected.root, "workspace_document_staging").canonicalFile
        val canonical = source.canonicalFile
        if (!canonical.toPath().startsWith(staging.toPath()) || canonical == staging || !canonical.isDirectory)
            throw JournalDocumentFailure("staging_invalid")
        var checked = source.toPath().toAbsolutePath()
        while (checked.startsWith(staging.toPath())) {
            if (Files.isSymbolicLink(checked)) throw JournalDocumentFailure("staging_invalid")
            if (checked == staging.toPath()) break
            checked = checked.parent ?: throw JournalDocumentFailure("staging_invalid")
        }
        val nodes = ArrayList<File>()
        var bytes = 0L
        fun inspect(directory: File, depth: Int) {
            if (depth > 8) throw JournalDocumentFailure("archive_budget_exceeded")
            for (child in directory.listFiles() ?: throw JournalDocumentFailure("staging_invalid")) {
                check(expected)
                if (Files.isSymbolicLink(child.toPath()) || child.canonicalFile.parentFile != directory.canonicalFile)
                    throw JournalDocumentFailure("staging_invalid")
                val relative = canonical.toPath().relativize(child.toPath()).joinToString("/")
                documentParts("$targetPath/$relative")
                nodes.add(child)
                if (nodes.size > 512) throw JournalDocumentFailure("archive_budget_exceeded")
                if (child.isDirectory) inspect(child, depth + 1)
                else if (!child.isFile || child.length() > 16L * 1024 * 1024) throw JournalDocumentFailure("archive_budget_exceeded")
                else { bytes += child.length(); if (bytes > 64L * 1024 * 1024) throw JournalDocumentFailure("archive_budget_exceeded") }
            }
        }
        inspect(canonical, 0)
        if (matchingDocument(expected, value, parent, name) != null) throw JournalDocumentFailure("already_exists")
        val pendingName = ".yichen-unpack-" + UUID.randomUUID().toString()
        var changed = false
        try {
            val pending = createDocumentDirectory(expected, value, parent, pendingName); changed = true
            val folders = hashMapOf(canonical to pending)
            for (node in nodes) {
                val destination = folders[node.parentFile] ?: throw JournalDocumentFailure("staging_invalid")
                if (node.isDirectory) folders[node] = createDocumentDirectory(expected, value, destination, node.name)
                else node.inputStream().use { createDocumentFile(expected, value, destination, node.name, it, node.length()) }
            }
            if (matchingDocument(expected, value, parent, name) != null) throw JournalDocumentFailure("already_exists", true)
            if (!queryDocument(expected, value.tree, pending).rename) throw JournalDocumentFailure("safe_update_unsupported", true)
            check(expected); MobileSafDocuments.requireTree(context, value.tree, write = true)
            val published = DocumentsContract.renameDocument(context.contentResolver, pending, name)
                ?: throw JournalDocumentFailure("publication_unknown", true)
            val actual = matchingDocument(expected, value, parent, name)
            if (actual == null || actual.key != published.toString() || !actual.directory || matchingDocument(expected, value, parent, pendingName) != null)
                throw JournalDocumentFailure("publication_unknown", true)
        } catch (error: JournalDocumentFailure) { throw JournalDocumentFailure(error.code, changed || error.uncertain) }
        catch (_: Exception) { throw JournalDocumentFailure("publication_unknown", changed) }
    }

    private fun documentCall(expected: Scope, operation: String, request: JSONObject): JSONObject {
        fun keys(vararg names: String) {
            if (request.keys().asSequence().toSet() != names.toSet()) throw JournalDocumentFailure("arguments_invalid")
        }
        fun string(name: String) = request.opt(name) as? String ?: throw JournalDocumentFailure("arguments_invalid")
        if (operation == "status") {
            keys()
            val value = binding(expected) ?: return JSONObject().put("state", "authorization_required")
            MobileSafDocuments.requireTree(context, value.tree)
            val writable = runCatching { MobileSafDocuments.requireTree(context, value.tree, write = true); true }.getOrDefault(false)
            return JSONObject().put("state", if (writable) "ready" else "write_authorization_required").put("binding_id", value.id)
        }
        val value = documentBinding(expected, string("binding_id"))
        val path = string("path")
        val parts = documentParts(path, root = operation == "list")
        if (operation in setOf("describe", "prepare_delete")) {
            keys("binding_id", "path")
            if (operation == "prepare_delete") MobileSafDocuments.requireTree(context, value.tree, write = true)
            return documentDescription(expected, value, path, digest = operation == "prepare_delete")
        }
        if (operation == "list") {
            keys("binding_id", "path", "after_name", "limit")
            val limit = request.opt("limit") as? Int ?: throw JournalDocumentFailure("arguments_invalid")
            val after = if (request.isNull("after_name")) null else string("after_name")
            if (limit !in 1..50 || after != null && documentParts(after).size != 1) throw JournalDocumentFailure("arguments_invalid")
            val folder = documentFolder(expected, value, parts)
            val rows = (folder?.let { childDocuments(expected, value.tree, it) } ?: emptyList()).filter {
                !it.name.startsWith('.') && runCatching { documentParts(it.name).size == 1 }.getOrDefault(false) && (after == null || it.name > after)
            }.sortedBy { it.name }
            val page = rows.take(limit)
            return JSONObject().put("path", path).put("entries", JSONArray().also { entries -> page.forEach {
                entries.put(JSONObject().put("name", it.name).put("kind", if (it.directory) "directory" else "file")
                    .put("size_bytes", if (it.directory) JSONObject.NULL else it.size ?: JSONObject.NULL))
            } }).put("next_after_name", if (rows.size > limit) page.last().name else JSONObject.NULL)
        }
        if (operation in setOf("read_text_for_update", "update_text", "append_text")) {
            if (operation != "read_text_for_update") MobileSafDocuments.requireTree(context, value.tree, write = true)
            val parent = documentFolder(expected, value, parts.dropLast(1)) ?: throw JournalDocumentFailure("file_not_found")
            val originalMime = if (operation == "read_text_for_update") "text/plain" else {
                val item = matchingDocument(expected, value, parent, parts.last()) ?: throw JournalDocumentFailure("file_not_found")
                context.contentResolver.getType(Uri.parse(item.key))?.takeIf {
                    it.matches(Regex("[a-zA-Z0-9.+-]+/[a-zA-Z0-9.+-]+"))
                } ?: "text/plain"
            }
            val provider = SafJournalProvider(expected, value, parent, MobileTextDocuments.MAX_BYTES) { originalMime }
            val editor = MobileTextDocuments(provider, value.id + "\u0000" + path)
            fun recoveryPath(name: String) = (parts.dropLast(1) + name).joinToString("/")
            try {
                val result = if (operation == "read_text_for_update") {
                    keys("binding_id", "path", "offset", "max_chars", "expected_revision")
                    val offset = request.opt("offset") as? Int ?: throw JournalDocumentFailure("arguments_invalid")
                    val maxChars = request.opt("max_chars") as? Int ?: throw JournalDocumentFailure("arguments_invalid")
                    editor.read(parts.last(), offset, maxChars,
                        if (request.isNull("expected_revision")) null else string("expected_revision"))
                } else {
                    keys("binding_id", "path", "text", "expected_revision")
                    documentParts(recoveryPath("yichen-edit-" + "0".repeat(24) + "-" + "0".repeat(32) + ".recovery.txt"))
                    editor.save(parts.last(), string("text"), string("expected_revision"), operation == "append_text")
                }
                val recovery = result.getJSONArray("recovery_paths")
                result.put("recovery_paths", JSONArray((0 until recovery.length()).map { recoveryPath(recovery.getString(it)) }))
                return result.put("path", path)
            } catch (error: TextDocumentFailure) {
                throw TextDocumentFailure(error.code, error.uncertain, error.recoveryNames.map(::recoveryPath))
            }
        }
        MobileSafDocuments.requireTree(context, value.tree, write = true)
        if (operation == "delete") {
            keys("binding_id", "path", "candidate")
            val frozen = request.optJSONObject("candidate") ?: throw JournalDocumentFailure("arguments_invalid")
            val current = documentDescription(expected, value, path, digest = true)
            val strings = setOf("binding_id", "path", "uri", "parent_uri", "name", "sha256")
            val numbers = setOf("size_bytes", "last_modified")
            if (frozen.keys().asSequence().toSet() != current.keys().asSequence().toSet() ||
                strings.any { frozen.opt(it) !is String || frozen.getString(it) != current.getString(it) } ||
                numbers.any { frozen.isNull(it) != current.isNull(it) || !current.isNull(it) &&
                    (frozen.opt(it) !is Number || frozen.getLong(it) != current.getLong(it)) })
                throw JournalDocumentFailure("delete_source_changed")
            check(expected); MobileSafDocuments.requireWithin(context, value.tree, Uri.parse(current.getString("uri")), write = true)
            try {
                if (!DocumentsContract.deleteDocument(context.contentResolver, Uri.parse(current.getString("uri"))))
                    throw JournalDocumentFailure("delete_outcome_unknown", true)
                if (childDocuments(expected, value.tree, Uri.parse(current.getString("parent_uri"))).any { it.key == current.getString("uri") })
                    throw JournalDocumentFailure("delete_outcome_unknown", true)
                check(expected)
                return JSONObject().put("path", path).put("deleted", true).put("exists", false)
                    .put("sha256", current.getString("sha256")).put("size_bytes", current.getLong("size_bytes"))
            } catch (_: Exception) { throw JournalDocumentFailure("delete_outcome_unknown", true) }
        }
        val parent = documentFolder(expected, value, parts.dropLast(1)) ?: throw JournalDocumentFailure("file_not_found")
        when (operation) {
            "create_text" -> {
                keys("binding_id", "path", "text")
                val bytes = string("text").toByteArray(Charsets.UTF_8)
                if (bytes.size > 65536) throw JournalDocumentFailure("text_too_large")
                bytes.inputStream().use { createDocumentFile(expected, value, parent, parts.last(), it, bytes.size.toLong()) }
                return JSONObject().put("path", path).put("created", true).put("size_bytes", bytes.size)
            }
            "create_directory" -> {
                keys("binding_id", "path")
                createDocumentDirectory(expected, value, parent, parts.last())
                return JSONObject().put("path", path).put("created", true)
            }
            "publish_directory" -> {
                keys("binding_id", "path", "source_directory")
                publishDocumentDirectory(expected, value, File(string("source_directory")), parent, parts.last(), path)
                return JSONObject().put("path", path).put("created", true)
            }
            else -> throw JournalDocumentFailure("operation_not_allowed")
        }
    }

    private fun imageStorageCallJson(session: String, generation: Long, operation: String, arguments: String, library: ImageLibrary): String {
        val expected = scope
        fun failure(code: String, uncertain: Boolean = false) = JSONObject().put("ok", false)
            .put("error_code", library.errorPrefix + code).put("outcome_unknown", uncertain).toString()
        if (!operation.startsWith(library.prefix)) return failure("operation_not_allowed")
        val action = operation.removePrefix(library.prefix)
        if (expected == null || expected.session != session || expected.generation != generation ||
            Looper.myLooper() == Looper.getMainLooper()) return failure("scope_changed")
        return try {
            worker.submit<String> {
                var completed = false
                try {
                    check(expected)
                    if (arguments.length > (MobileMemeDocuments.MAX_IMAGE_BYTES * 4L / 3L + 4096L))
                        throw JournalDocumentFailure("arguments_invalid")
                    val result = imageStorageCall(expected, action, JSONObject(arguments), library)
                    completed = true; check(expected)
                    JSONObject().put("ok", true).put("data", result).toString()
                } catch (error: JournalDocumentFailure) { failure(error.code, error.uncertain || completed &&
                    action in setOf("write", "delete")) }
                catch (_: Exception) { failure("operation_unconfirmed", action in setOf("write", "delete")) }
            }.get()
        } catch (_: java.util.concurrent.RejectedExecutionException) { failure("busy") }
        catch (_: Exception) { failure("operation_unconfirmed", action in setOf("write", "delete")) }
    }

    private fun imageStorageCall(expected: Scope, operation: String, request: JSONObject, library: ImageLibrary): JSONObject {
        return privateImageLibrary(expected, library).call(operation, request)
    }

    private fun privateImageLibrary(expected: Scope, library: ImageLibrary): PrivateImageLibraryStore {
        check(expected)
        val token = MobileMemeDocuments.hash("${expected.session}\u0000${expected.generation}\u0000${expected.epoch}".toByteArray(Charsets.UTF_8))
        return PrivateImageLibraryStore(expected.root, library.namespace, { check(expected) },
            { legacyImageLibraryPresent(expected, library) }, scopeToken = token)
    }

    private fun legacyImageLibraryPresent(expected: Scope, library: ImageLibrary): Boolean {
        check(expected)
        val value = binding(expected) ?: return false
        val folder = directory(expected, value, library.folders, create = false) ?: return false
        // Retired migration has no read, copy or delete capability; inspect only the fixed catalog names.
        val rows = childDocuments(expected, value.tree, folder)
        if (rows.any { it.name.isBlank() || it.name.any(Char::isISOControl) })
            throw JournalDocumentFailure("provider_result_invalid")
        val catalogs = setOf("catalog.json", "catalog.pending.json", "catalog.backup.json")
        return rows.any { row -> catalogs.any { row.name.equals(it, ignoreCase = true) } }
    }

    private fun failure(code: String, uncertain: Boolean = false) = JSONObject().put("ok", false)
        .put("error_code", "mobile.journal.$code").put("outcome_unknown", uncertain).toString()

    private fun call(expected: Scope, operation: String, request: JSONObject): JSONObject {
        fun keys(required: Set<String>, optional: Set<String> = emptySet()) {
            val actual = request.keys().asSequence().toSet()
            if (!actual.containsAll(required) || (actual - required - optional).isNotEmpty()) throw JournalDocumentFailure("arguments_invalid")
        }
        fun string(name: String): String = (request.opt(name) as? String) ?: throw JournalDocumentFailure("arguments_invalid")
        if (operation == "journal.storage.choose") {
            keys(emptySet())
            if (!chooseDirectory(expected.session)) throw JournalDocumentFailure("selection_unavailable")
            return JSONObject().put("selection_pending", true)
        }
        if (operation == "journal.storage.status") {
            keys(emptySet())
            val value = resolveBinding(expected)
            if (value == null) return JSONObject().put("state", if (MobileSafDocuments.trees(context).isEmpty()) "authorization_required" else "selection_required")
            val writable = context.contentResolver.persistedUriPermissions.any {
                MobileSafDocuments.sameTree(it.uri, value.tree) && it.isReadPermission && it.isWritePermission }
            MobileSafDocuments.requireTree(context, value.tree)
            return JSONObject().put("state", if (writable) "ready" else "write_authorization_required")
                .put("binding_id", value.id).put("folder", DocumentsContract.getTreeDocumentId(value.tree))
                .put("relative_path", "beichendata/日志")
        }
        val value = binding(expected) ?: throw JournalDocumentFailure("authorization_required")
        if (string("binding_id") != value.id) throw JournalDocumentFailure("binding_changed")
        val writing = operation in setOf("journal.entries.save", "journal.entries.delete", "journal.entries.recover")
        val folder = directory(expected, value, listOf("beichendata", "日志"), create = writing)
        if (folder == null && operation == "journal.entries.list") {
            keys(setOf("binding_id"), setOf("offset"))
            if (request.has("offset") && (request.opt("offset") !is Int || request.getInt("offset") < 0))
                throw JournalDocumentFailure("arguments_invalid")
            return JSONObject().put("entries", JSONArray()).put("total", 0).put("next_offset", JSONObject.NULL)
                .put("other_file_count", 0).put("other_files", JSONArray())
        }
        val provider = SafJournalProvider(expected, value, folder ?: throw JournalDocumentFailure("entry_not_found"))
        val journal = MobileJournalDocuments(provider)
        return when (operation) {
            "journal.entries.list" -> {
                keys(setOf("binding_id"), setOf("offset"))
                val offset = if (request.has("offset")) request.opt("offset") as? Int ?: throw JournalDocumentFailure("arguments_invalid") else 0
                journal.list(offset)
            }
            "journal.entries.open" -> { keys(setOf("binding_id", "id")); journal.open(string("id")) }
            "journal.entries.save" -> {
                keys(setOf("binding_id", "id", "date", "title", "body", "original_text"))
                val original = if (request.isNull("original_text")) null else string("original_text")
                journal.save(string("id"), string("date"), string("title"), string("body"), original)
            }
            "journal.entries.delete" -> {
                keys(setOf("binding_id", "id", "original_text")); journal.delete(string("id"), string("original_text"))
            }
            "journal.entries.recover" -> {
                keys(setOf("binding_id", "id", "action", "current_text", "recovery_text"))
                journal.recover(string("id"), string("action"), if (request.isNull("current_text")) null else string("current_text"), string("recovery_text"))
            }
            else -> throw JournalDocumentFailure("operation_not_allowed")
        }
    }

    private fun queryDocument(expected: Scope, tree: Uri, uri: Uri): JournalDocumentProvider.Document {
        check(expected); MobileSafDocuments.requireWithin(context, tree, uri)
        context.contentResolver.query(uri, arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME,
            DocumentsContract.Document.COLUMN_MIME_TYPE, DocumentsContract.Document.COLUMN_SIZE,
            DocumentsContract.Document.COLUMN_FLAGS), Bundle(), documentCancellation.get())?.use { cursor ->
            MobileSafDocuments.requireCompleteQuery(cursor)
            if (!cursor.moveToFirst()) throw JournalDocumentFailure("document_unavailable")
            val flags = cursor.getLong(3)
            val name = cursor.getString(0) ?: throw JournalDocumentFailure("provider_result_invalid")
            if (name.isBlank() || name.any { it.isISOControl() }) throw JournalDocumentFailure("provider_result_invalid")
            check(expected)
            val result = JournalDocumentProvider.Document(uri.toString(), name,
                cursor.getString(1) == DocumentsContract.Document.MIME_TYPE_DIR,
                if (cursor.isNull(2)) null else cursor.getLong(2),
                flags and DocumentsContract.Document.FLAG_SUPPORTS_WRITE.toLong() != 0L,
                flags and DocumentsContract.Document.FLAG_SUPPORTS_RENAME.toLong() != 0L,
                flags and DocumentsContract.Document.FLAG_SUPPORTS_DELETE.toLong() != 0L)
            MobileSafDocuments.requireCompleteQuery(cursor)
            return result
        }
        throw JournalDocumentFailure("provider_unavailable")
    }

    private fun childDocuments(expected: Scope, tree: Uri, parent: Uri): List<JournalDocumentProvider.Document> {
        check(expected); MobileSafDocuments.requireWithin(context, tree, parent)
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getDocumentId(parent))
        val result = ArrayList<JournalDocumentProvider.Document>()
        context.contentResolver.query(children, arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID,
            DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE,
            DocumentsContract.Document.COLUMN_SIZE, DocumentsContract.Document.COLUMN_FLAGS),
            Bundle(), documentCancellation.get())?.use { cursor ->
            MobileSafDocuments.requireCompleteQuery(cursor)
            while (cursor.moveToNext()) {
                check(expected)
                if (result.size >= 10000) throw JournalDocumentFailure("directory_too_large")
                val uri = DocumentsContract.buildDocumentUriUsingTree(tree, cursor.getString(0))
                val flags = cursor.getLong(4)
                result.add(JournalDocumentProvider.Document(uri.toString(), cursor.getString(1) ?: "",
                    cursor.getString(2) == DocumentsContract.Document.MIME_TYPE_DIR,
                    if (cursor.isNull(3)) null else cursor.getLong(3),
                    flags and DocumentsContract.Document.FLAG_SUPPORTS_WRITE.toLong() != 0L,
                    flags and DocumentsContract.Document.FLAG_SUPPORTS_RENAME.toLong() != 0L,
                    flags and DocumentsContract.Document.FLAG_SUPPORTS_DELETE.toLong() != 0L))
            }
            MobileSafDocuments.requireCompleteQuery(cursor)
        } ?: throw JournalDocumentFailure("provider_unavailable")
        check(expected)
        return result
    }

    private fun canCreate(expected: Scope, tree: Uri, directory: Uri): Boolean {
        check(expected); MobileSafDocuments.requireWithin(context, tree, directory, write = true)
        return context.contentResolver.query(directory, arrayOf(DocumentsContract.Document.COLUMN_FLAGS), Bundle(), null)?.use {
            MobileSafDocuments.requireCompleteQuery(it)
            it.moveToFirst() && it.getLong(0) and DocumentsContract.Document.FLAG_DIR_SUPPORTS_CREATE.toLong() != 0L
        } ?: false
    }

    private fun directory(expected: Scope, value: Binding, create: Boolean): Uri =
        directory(expected, value, listOf("beichendata", "日志"), create) ?: throw JournalDocumentFailure("directory_unavailable")

    private fun directory(expected: Scope, value: Binding, names: List<String>, create: Boolean): Uri? {
        check(expected)
        val tree = MobileSafDocuments.requireTree(context, value.tree)
        var parent = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        if (!queryDocument(expected, tree, parent).directory) throw JournalDocumentFailure("directory_unavailable")
        for (name in names) {
            val before = childDocuments(expected, tree, parent)
            val found = before.filter { it.name.equals(name, ignoreCase = true) }
            if (found.size > 1 || found.any { it.name != name || !it.directory }) throw JournalDocumentFailure("directory_name_conflict")
            if (found.size == 1) { parent = Uri.parse(found.single().key); continue }
            if (!create) return null
            if (!canCreate(expected, tree, parent)) throw JournalDocumentFailure("safe_update_unsupported")
            check(expected); MobileSafDocuments.requireWithin(context, tree, parent, write = true)
            val created = DocumentsContract.createDocument(context.contentResolver, parent, DocumentsContract.Document.MIME_TYPE_DIR, name)
                ?: throw JournalDocumentFailure("directory_creation_unconfirmed", true)
            val actual = queryDocument(expected, tree, created)
            val after = childDocuments(expected, tree, parent).filter { it.name.equals(name, ignoreCase = true) }
            if (actual.name != name || !actual.directory || before.any { it.key == actual.key } ||
                after.size != 1 || after.single().key != actual.key) throw JournalDocumentFailure("directory_creation_unconfirmed", true)
            parent = created
        }
        check(expected)
        return parent
    }

    private inner class SafJournalProvider(private val expected: Scope, private val binding: Binding,
        private val directory: Uri, private val maxBytes: Int = MobileJournalDocuments.MAX_BYTES,
        private val mimeType: (String) -> String = { "text/plain" }) : JournalDocumentProvider {
        override fun checkCurrent() {
            check(expected)
            // All binding changes use this queue and first advance the volatile scope epoch.
            MobileSafDocuments.requireTree(context, binding.tree)
        }
        private fun writable() { checkCurrent(); MobileSafDocuments.requireTree(context, binding.tree, write = true) }
        private fun direct(document: JournalDocumentProvider.Document): Uri {
            checkCurrent()
            val uri = Uri.parse(document.key)
            val current = queryDocument(expected, binding.tree, uri)
            if (current.name != document.name || current.directory ||
                !DocumentsContract.isChildDocument(context.contentResolver, directory, uri))
                throw JournalDocumentFailure("document_changed")
            return uri
        }
        override fun canCreate() = canCreate(expected, binding.tree, directory)
        override fun children(): List<JournalDocumentProvider.Document> { checkCurrent(); return childDocuments(expected, binding.tree, directory) }
        override fun read(document: JournalDocumentProvider.Document, headerOnly: Boolean): ByteArray {
            val uri = direct(document)
            val limit = if (headerOnly) MobileJournalDocuments.MAX_HEADER_BYTES else maxBytes
            val output = ByteArrayOutputStream()
            context.contentResolver.openInputStream(uri)?.use { stream ->
                val buffer = ByteArray(if (headerOnly) 256 else if (maxBytes > MobileJournalDocuments.MAX_BYTES) 32 * 1024 else 4096)
                while (output.size() <= limit) {
                    checkCurrent()
                    val count = stream.read(buffer, 0, minOf(buffer.size, limit + 1 - output.size()))
                    if (count < 0) break
                    if (count == 0) throw JournalDocumentFailure("provider_read_stalled")
                    val newline = if (headerOnly) (0 until count).firstOrNull { buffer[it] == 10.toByte() } else null
                    output.write(buffer, 0, newline ?: count)
                    if (newline != null) break
                }
            } ?: throw JournalDocumentFailure("read_unavailable")
            checkCurrent()
            if (output.size() > limit) throw JournalDocumentFailure("entry_too_large")
            return output.toByteArray()
        }
        override fun create(name: String): JournalDocumentProvider.Document {
            writable()
            val created = DocumentsContract.createDocument(context.contentResolver, directory, mimeType(name), name)
                ?: throw JournalDocumentFailure("file_creation_unconfirmed", true)
            return queryDocument(expected, binding.tree, created)
        }
        override fun rename(document: JournalDocumentProvider.Document, name: String): JournalDocumentProvider.Document {
            val uri = direct(document); writable()
            val renamed = DocumentsContract.renameDocument(context.contentResolver, uri, name)
                ?: throw JournalDocumentFailure("rename_unconfirmed", true)
            return queryDocument(expected, binding.tree, renamed)
        }
        override fun writeNew(document: JournalDocumentProvider.Document, bytes: ByteArray) {
            val uri = direct(document); writable()
            if (queryDocument(expected, binding.tree, uri).size != 0L) throw JournalDocumentFailure("new_file_unconfirmed", true)
            context.contentResolver.openOutputStream(uri, "w")?.use { output ->
                var position = 0
                while (position < bytes.size) {
                    writable()
                    val count = minOf(if (maxBytes > MobileJournalDocuments.MAX_BYTES) 32 * 1024 else 4096, bytes.size - position)
                    output.write(bytes, position, count); position += count
                }
                writable(); output.flush()
            } ?: throw JournalDocumentFailure("write_unconfirmed", true)
        }
        override fun delete(document: JournalDocumentProvider.Document): Boolean {
            val uri = direct(document); writable()
            if (childDocuments(expected, binding.tree, directory).none { it.key == document.key && it.name == document.name })
                throw JournalDocumentFailure("document_changed")
            if (!queryDocument(expected, binding.tree, uri).delete) throw JournalDocumentFailure("delete_unsupported")
            return DocumentsContract.deleteDocument(context.contentResolver, uri)
        }
    }
}
