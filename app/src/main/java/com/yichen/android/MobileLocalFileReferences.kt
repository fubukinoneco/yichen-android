package com.yichen.android

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.provider.DocumentsContract
import android.util.AtomicFile
import org.json.JSONObject
import org.json.JSONArray
import java.io.File
import java.nio.file.Files
import java.util.UUID

/** Shared exact-file read leases. Never release a provider grant acquired outside this ledger. */
internal object MobilePersistedFileReads {
    private val grantLock = Any()

    private fun grantLedger(context: Context): AtomicFile {
        val dataRoot = context.dataDir.canonicalFile
        val root = context.noBackupFilesDir.canonicalFile
        check(root != dataRoot && root.toPath().startsWith(dataRoot.toPath())) { "mobile.attachments.reference_invalid" }
        val file = File(root, "local_file_reference_grants.json")
        check(!Files.isSymbolicLink(file.toPath()) && file.canonicalFile == file.absoluteFile) { "mobile.attachments.reference_invalid" }
        return AtomicFile(file)
    }

    private fun readGrants(context: Context): JSONObject {
        val ledger = grantLedger(context)
        if (!ledger.baseFile.exists()) return JSONObject()
        check(ledger.baseFile.length() in 1..1_048_576) { "mobile.attachments.reference_invalid" }
        return JSONObject(ledger.openRead().use { it.readBytes().toString(Charsets.UTF_8) })
    }

    fun writeJson(atomic: AtomicFile, value: JSONObject) {
        val output = atomic.startWrite()
        try { output.write(value.toString().toByteArray(Charsets.UTF_8)); atomic.finishWrite(output) }
        catch (error: Exception) { atomic.failWrite(output); throw error }
    }

    fun hasRead(context: Context, uri: Uri): Boolean =
        context.contentResolver.persistedUriPermissions.any { it.uri == uri && it.isReadPermission }

    fun acquire(context: Context, uri: Uri, token: String, flags: Int): Boolean = synchronized(grantLock) {
        require(uri.scheme == "content" && !DocumentsContract.isTreeUri(uri))
        val before = hasRead(context, uri)
        val grants = readGrants(context)
        var acquired = false
        try {
            if (!before && flags and Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION != 0 &&
                flags and Intent.FLAG_GRANT_READ_URI_PERMISSION != 0) {
                acquired = runCatching {
                    context.contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION); true
                }.getOrDefault(false)
            }
            if ((before || acquired) && (acquired || grants.has(uri.toString()))) {
                val tokens = grants.optJSONArray(uri.toString()) ?: JSONArray()
                if ((0 until tokens.length()).none { tokens.optString(it) == token }) tokens.put(token)
                grants.put(uri.toString(), tokens)
                writeJson(grantLedger(context), grants)
                val confirmed = readGrants(context).optJSONArray(uri.toString())
                check(confirmed != null && (0 until confirmed.length()).any { confirmed.optString(it) == token }) {
                    "mobile.attachments.reference_unavailable"
                }
            }
            before || acquired
        } catch (error: Exception) {
            if (acquired) runCatching {
                context.contentResolver.releasePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            throw error
        }
    }

    fun release(context: Context, uri: Uri, token: String) = synchronized(grantLock) {
        require(uri.scheme == "content" && !DocumentsContract.isTreeUri(uri))
        val grants = readGrants(context)
        val tokens = grants.optJSONArray(uri.toString()) ?: return@synchronized
        val retained = (0 until tokens.length()).map { tokens.getString(it) }.filter { it != token }
        if (retained.size == tokens.length()) return@synchronized
        if (retained.isEmpty()) {
            // Only an exact single-file READ grant originally acquired by this ingress is owned here.
            if (hasRead(context, uri))
                context.contentResolver.releasePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
            grants.remove(uri.toString())
        } else grants.put(uri.toString(), JSONArray(retained))
        writeJson(grantLedger(context), grants)
    }
}

/** Identity-owned URI metadata, never a payload cache, directory grant or model-supplied path. */
internal class MobileLocalFileReferences(context: Context, private val authenticated: () -> Boolean,
    private val identitySession: () -> String) {
    private val context = context.applicationContext
    internal data class Scope(val root: File, val auth: String, val generation: Long)
    internal data class Source(val token: String, val uri: Uri, val conversation: String, val name: String,
        val mime: String, val size: Long?, val persisted: Boolean, val issuingAuth: String, val issuingGeneration: Long) {
        val resourceRef get() = "android-resource-$token"
    }
    internal data class Bound(val source: Source, val scope: Scope, val run: String, val issuedAt: Long)
    internal data class TreePath(val tree: Uri, val document: Uri, val parent: Uri?, val names: List<String>)
    private data class Handoff(val source: Source, val scope: Scope)
    @Volatile private var scope: Scope? = null
    private val lock = Any()
    private val handoffs = linkedMapOf<String, Handoff>()
    private val runs = linkedMapOf<String, Bound>()

    fun bind(root: File?, auth: String, generation: Long) {
        check(Looper.myLooper() == Looper.getMainLooper())
        val next = if (root != null && auth.isNotBlank() && generation > 0) Scope(root.canonicalFile, auth, generation) else null
        next?.let { require(it.root.toPath().startsWith(context.filesDir.canonicalFile.toPath())) }
        if (scope != next) { synchronized(lock) { handoffs.clear(); runs.clear(); scope = next } }
    }

    fun invalidate() = synchronized(lock) { handoffs.clear(); runs.clear() }
    fun cancelRun(auth: String, run: String) = synchronized(lock) {
        runs.entries.removeAll { it.value.scope.auth == auth && it.value.run == run }
    }

    private fun current(auth: String, generation: Long): Scope {
        val value = scope
        check(value != null && value.auth == auth && value.generation == generation &&
            authenticated() && identitySession() == auth) { "mobile.attachments.scope_changed" }
        return value
    }

    private fun metadata(current: Scope, token: String): File {
        require(token.matches(Regex("[0-9a-f]{32}"))) { "mobile.attachments.reference_invalid" }
        val folder = File(current.root, "state/local_file_references")
        check(folder.canonicalFile == folder.absoluteFile && folder.toPath().startsWith(current.root.toPath())) {
            "mobile.attachments.reference_invalid"
        }
        val file = File(folder, "$token.json")
        check(file.canonicalFile == file.absoluteFile) { "mobile.attachments.reference_invalid" }
        return file
    }

    fun register(uri: Uri, conversation: String, name: String, mime: String, size: Long?, flags: Int,
        auth: String, generation: Long): Source {
        check(Looper.myLooper() != Looper.getMainLooper())
        val current = current(auth, generation)
        require(uri.scheme == "content" && !uri.authority.isNullOrBlank() && !DocumentsContract.isTreeUri(uri) &&
            uri.toString().length <= 4096 && conversation.isNotBlank() && conversation.length <= 128 &&
            name.isNotBlank() && name.length <= 160 && mime.length <= 128) { "mobile.attachments.reference_invalid" }
        context.contentResolver.openFileDescriptor(uri, "r")?.use { } ?: error("mobile.attachments.read_unavailable")
        check(this.current(auth, generation) == current) { "mobile.attachments.scope_changed" }
        val token = UUID.randomUUID().toString().replace("-", "")
        val file = metadata(current, token)
        // The sender may advertise WRITE. This entry deliberately takes READ for this file only.
        val persisted = MobilePersistedFileReads.acquire(context, uri, token, flags)
        val source = Source(token, uri, conversation, name, mime, size?.takeIf { it >= 0 }, persisted, auth, generation)
        val value = JSONObject().put("version", 1).put("uri", uri.toString()).put("conversation", conversation)
            .put("filename", name).put("mime_type", mime).put("size_bytes", source.size ?: JSONObject.NULL)
            .put("persisted", persisted).put("auth", auth).put("generation", generation).put("phase", "draft")
        try {
            check(file.parentFile.isDirectory || file.parentFile.mkdirs()) { "mobile.attachments.reference_unavailable" }
            MobilePersistedFileReads.writeJson(AtomicFile(file), value)
            check(this.current(auth, generation) == current) { "mobile.attachments.scope_changed" }
        } catch (error: Exception) {
            AtomicFile(file).delete(); runCatching { MobilePersistedFileReads.release(context, uri, token) }; throw error
        }
        return source
    }

    fun source(token: String, conversation: String, auth: String, generation: Long, sentOnly: Boolean = false): Source {
        check(Looper.myLooper() != Looper.getMainLooper())
        val current = current(auth, generation)
        val file = metadata(current, token)
        check(file.isFile && file.length() in 1..16_384) { "mobile.attachments.reference_unavailable" }
        val value = JSONObject(AtomicFile(file).openRead().use { it.readBytes().toString(Charsets.UTF_8) })
        if (sentOnly) check(value.optString("phase") == "history") { "mobile.attachments.reference_unavailable" }
        val source = Source(token, Uri.parse(value.getString("uri")), value.getString("conversation"),
            value.getString("filename"), value.getString("mime_type"),
            if (value.isNull("size_bytes")) null else value.getLong("size_bytes"), value.getBoolean("persisted"),
            value.getString("auth"), value.getLong("generation"))
        check(value.getInt("version") == 1 && source.uri.scheme == "content" && !DocumentsContract.isTreeUri(source.uri) &&
            source.conversation == conversation && source.name.length <= 160 &&
            source.mime.matches(Regex("[a-z0-9.+-]+/[a-z0-9.+-]+"))) { "mobile.attachments.reference_invalid" }
        check(source.persisted || source.issuingAuth == auth && source.issuingGeneration == generation || treePath(source) != null) {
            "mobile.attachments.reference_permission_expired"
        }
        check(this.current(auth, generation) == current) { "mobile.attachments.scope_changed" }
        return source
    }

    fun open(source: Source, auth: String, generation: Long, cancellation: android.os.CancellationSignal? = null,
        sentOnly: Boolean = false): ParcelFileDescriptor {
        val original = this.source(source.token, source.conversation, auth, generation, sentOnly)
        check(original == source) { "mobile.attachments.reference_changed" }
        val document = treePath(source)?.document ?: source.uri
        val descriptor = try { context.contentResolver.openFileDescriptor(document, "r", cancellation) }
        catch (_: SecurityException) { error("mobile.attachments.reference_permission_expired") }
            ?: error("mobile.attachments.reference_unavailable")
        try {
            current(auth, generation)
            cancellation?.throwIfCanceled()
            return descriptor
        } catch (error: Exception) { descriptor.close(); throw error }
    }

    fun discard(token: String, root: File, auth: String, generation: Long) {
        check(Looper.myLooper() != Looper.getMainLooper())
        val current = Scope(root.canonicalFile, auth, generation)
        require(current.root.toPath().startsWith(context.filesDir.canonicalFile.toPath()))
        synchronized(lock) {
            if (runs.containsKey("android-resource-$token")) return
            handoffs.remove("android-resource-$token")
        }
        val file = metadata(current, token)
        if (!file.isFile || file.length() !in 1..16_384) return
        val value = JSONObject(AtomicFile(file).openRead().use { it.readBytes().toString(Charsets.UTF_8) })
        if (value.optString("phase") != "draft" || value.optString("auth") != auth || value.optLong("generation") != generation) return
        MobilePersistedFileReads.release(context, Uri.parse(value.getString("uri")), token)
        AtomicFile(file).delete()
    }

    /** Native consumption is single-use; binding is deferred until the original runtime admits its real Run. */
    fun handoff(source: Source, auth: String, generation: Long) = synchronized(lock) {
        val current = current(auth, generation)
        check(!handoffs.containsKey(source.resourceRef) && !runs.containsKey(source.resourceRef)) {
            "mobile.attachments.token_invalid"
        }
        val file = metadata(current, source.token)
        val value = JSONObject(AtomicFile(file).openRead().use { it.readBytes().toString(Charsets.UTF_8) })
        MobilePersistedFileReads.writeJson(AtomicFile(file), value.put("phase", "history"))
        handoffs[source.resourceRef] = Handoff(source, current)
    }

    fun bindRun(auth: String, generation: Long, run: String, conversation: String, references: List<String>) = synchronized(lock) {
        val current = current(auth, generation)
        require(run.isNotBlank() && run.length <= 256 && references.size in 1..8 && references.distinct().size == references.size)
        val values = references.map { reference ->
            val already = runs[reference]
            if (already != null) {
                check(already.scope == current && already.run == run && already.source.conversation == conversation) {
                    "mobile.attachments.reference_binding_invalid"
                }
                return@map already
            }
            val item = handoffs[reference]
            check(item != null && item.scope == current && item.source.conversation == conversation) {
                "mobile.attachments.reference_binding_invalid"
            }
            Bound(item.source, current, run, SystemClock.elapsedRealtime())
        }
        values.forEach { runs[it.source.resourceRef] = it; handoffs.remove(it.source.resourceRef) }
        while (runs.size > 128) runs.remove(runs.keys.first())
    }

    fun bound(auth: String, generation: Long, run: String, reference: String): Bound? = synchronized(lock) {
        val current = current(auth, generation)
        runs[reference]?.also {
            check(it.scope == current && it.run == run && SystemClock.elapsedRealtime() - it.issuedAt < 10 * 60 * 1000L) {
                "mobile.attachments.reference_binding_invalid"
            }
        }
    }

    fun hasBound(reference: String): Boolean = synchronized(lock) { runs.containsKey(reference) }

    /** Actual provider parentage and IDs, never URI-prefix/path guessing. Unprovable paths remain file-only. */
    fun treePath(source: Source): TreePath? {
        if (!DocumentsContract.isDocumentUri(context, source.uri)) return null
        val id = DocumentsContract.getDocumentId(source.uri)
        for (tree in MobileSafDocuments.trees(context).filter { it.authority == source.uri.authority }) {
            val found = runCatching {
                val document = DocumentsContract.buildDocumentUriUsingTree(tree, id)
                MobileSafDocuments.requireWithin(context, tree, document)
                val ids = requireNotNull(DocumentsContract.findDocumentPath(context.contentResolver, document)).path
                check(ids.size in 2..9 && ids.first() == DocumentsContract.getTreeDocumentId(tree) && ids.last() == id)
                val names = ids.drop(1).map { child ->
                    val uri = DocumentsContract.buildDocumentUriUsingTree(tree, child)
                    context.contentResolver.query(uri, arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME), null, null, null)?.use {
                        check(it.moveToFirst()); it.getString(0)
                    } ?: error("mobile.attachments.reference_unavailable")
                }
                MobileAuthorizedDocuments.validPath(names)
                TreePath(tree, document, DocumentsContract.buildDocumentUriUsingTree(tree, ids[ids.lastIndex - 1]), names)
            }.getOrNull()
            if (found != null) return found
        }
        return null
    }
}
