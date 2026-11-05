package com.yichen.android

import android.content.Context
import android.net.Uri
import android.os.Bundle
import android.os.CancellationSignal
import android.os.ParcelFileDescriptor
import android.provider.DocumentsContract
import java.io.ByteArrayOutputStream
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** The original SAF grant is the authority, never a URI supplied by the model. */
internal class MobileSafAuthorizedDocuments(private val context: Context, private val tree: Uri,
    private val signal: CancellationSignal, private val active: () -> Unit,
    private val registerClose: (() -> Unit) -> Unit, private val unregisterClose: (() -> Unit) -> Unit,
    private val closeResource: (() -> Unit) -> Unit, private val managedRoots: List<String>) : AuthorizedDocumentProvider {
    private val created = mutableSetOf<String>()
    private val columns = arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID,
        DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE,
        DocumentsContract.Document.COLUMN_SIZE, DocumentsContract.Document.COLUMN_LAST_MODIFIED,
        DocumentsContract.Document.COLUMN_FLAGS)

    override fun checkCurrent() {
        active()
        try { MobileSafDocuments.requireTree(context, tree) }
        catch (error: JournalDocumentFailure) { throw AuthorizedDocumentFailure(error.code) }
    }
    fun requireOutsideManaged(uri: Uri, includeAncestors: Boolean = false) {
        checkCurrent()
        MobileAuthorizedDocuments.requireOutsideManaged(uri.toString(), managedRoots, includeAncestors) { parent, child ->
            val left = Uri.parse(parent)
            val right = Uri.parse(child)
            left.authority == right.authority && (DocumentsContract.getDocumentId(left) == DocumentsContract.getDocumentId(right) ||
                DocumentsContract.isChildDocument(context.contentResolver, left, right))
        }
    }
    private fun within(uri: Uri, write: Boolean = false, metadataOnly: Boolean = false) {
        checkCurrent()
        try { MobileSafDocuments.requireWithin(context, tree, uri, write) }
        catch (error: JournalDocumentFailure) { throw AuthorizedDocumentFailure(error.code) }
        if (!metadataOnly) requireOutsideManaged(uri)
        active()
    }
    private fun decode(cursor: android.database.Cursor): AuthorizedDocumentProvider.Node {
        val uri = DocumentsContract.buildDocumentUriUsingTree(tree, cursor.getString(0))
        within(uri, metadataOnly = true)
        val name = cursor.getString(1) ?: throw AuthorizedDocumentFailure("provider_result_invalid")
        val mime = cursor.getString(2) ?: "application/octet-stream"
        val flags = if (cursor.isNull(5)) 0L else cursor.getLong(5)
        fun flag(value: Int) = flags and value.toLong() != 0L
        return AuthorizedDocumentProvider.Node(uri.toString(), name, mime == DocumentsContract.Document.MIME_TYPE_DIR,
            mime, if (cursor.isNull(3)) null else cursor.getLong(3), if (cursor.isNull(4)) null else cursor.getLong(4),
            flag(DocumentsContract.Document.FLAG_SUPPORTS_WRITE), flag(DocumentsContract.Document.FLAG_SUPPORTS_RENAME),
            flag(DocumentsContract.Document.FLAG_SUPPORTS_DELETE), flag(DocumentsContract.Document.FLAG_DIR_SUPPORTS_CREATE),
            flag(DocumentsContract.Document.FLAG_SUPPORTS_MOVE))
    }
    fun describeUri(uri: Uri): AuthorizedDocumentProvider.Node {
        within(uri)
        return context.contentResolver.query(uri, columns, Bundle(), signal)?.use { cursor ->
            MobileSafDocuments.requireCompleteQuery(cursor)
            if (!cursor.moveToFirst()) throw AuthorizedDocumentFailure("resource_unavailable")
            decode(cursor).also { within(uri) }
        } ?: throw AuthorizedDocumentFailure("provider_unavailable")
    }
    override fun describe(node: AuthorizedDocumentProvider.Node) = describeUri(Uri.parse(node.key))
    override fun children(directory: AuthorizedDocumentProvider.Node): List<AuthorizedDocumentProvider.Node> {
        val parent = Uri.parse(directory.key)
        within(parent)
        if (!describe(directory).directory) throw AuthorizedDocumentFailure("resource_not_directory")
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getDocumentId(parent))
        val result = ArrayList<AuthorizedDocumentProvider.Node>()
        context.contentResolver.query(children, columns, Bundle().apply {
            putInt(android.content.ContentResolver.QUERY_ARG_LIMIT, MobileAuthorizedDocuments.MAX_ENTRIES + 1)
        }, signal)?.use { cursor ->
            MobileSafDocuments.requireCompleteQuery(cursor)
            while (cursor.moveToNext()) {
                active()
                if (result.size >= MobileAuthorizedDocuments.MAX_ENTRIES) throw AuthorizedDocumentFailure("directory_budget_exhausted")
                result.add(decode(cursor))
            }
        } ?: throw AuthorizedDocumentFailure("provider_unavailable")
        within(parent)
        return result
    }
    private fun consume(node: AuthorizedDocumentProvider.Node, maximum: Long, chunk: (ByteArray, Int) -> Unit): Long {
        val uri = Uri.parse(node.key)
        within(uri)
        if (maximum < 0 || node.directory || node.size != null && node.size > maximum)
            throw AuthorizedDocumentFailure("hash_or_text_budget_exhausted")
        val descriptor = context.contentResolver.openFileDescriptor(uri, "r", signal)
            ?: throw AuthorizedDocumentFailure("read_unavailable")
        val current = AtomicReference<ParcelFileDescriptor?>(descriptor)
        val closing = AtomicBoolean(false)
        val closer: () -> Unit = { if (closing.compareAndSet(false, true)) closeResource {
            current.getAndSet(null)?.closeWithError("Yichen operation cancelled")
        } }
        var size = 0L
        try {
            registerClose(closer)
            ParcelFileDescriptor.AutoCloseInputStream(descriptor).use { input ->
                val buffer = ByteArray(32 * 1024)
                while (true) {
                    within(uri)
                    val count = input.read(buffer)
                    if (count < 0) break
                    size += count
                    if (size > maximum) throw AuthorizedDocumentFailure("hash_or_text_budget_exhausted")
                    chunk(buffer, count)
                }
            }
            within(uri)
            return size
        } finally {
            unregisterClose(closer)
            current.set(null)
            runCatching { descriptor.close() }
        }
    }
    override fun read(node: AuthorizedDocumentProvider.Node, maximum: Int): ByteArray {
        val output = ByteArrayOutputStream()
        consume(node, maximum.toLong()) { bytes, count -> output.write(bytes, 0, count) }
        return output.toByteArray()
    }
    override fun digest(node: AuthorizedDocumentProvider.Node, maximum: Long): Pair<Long, String> {
        val digest = MessageDigest.getInstance("SHA-256")
        val size = consume(node, maximum) { bytes, count -> digest.update(bytes, 0, count) }
        return size to digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) }
    }
    override fun create(parent: AuthorizedDocumentProvider.Node, name: String, mime: String,
        directory: Boolean): AuthorizedDocumentProvider.Node {
        val uri = Uri.parse(parent.key)
        within(uri, write = true)
        if (!describe(parent).create) throw AuthorizedDocumentFailure("creation_unsupported")
        val createdUri = DocumentsContract.createDocument(context.contentResolver, uri,
            if (directory) DocumentsContract.Document.MIME_TYPE_DIR else mime, name)
            ?: throw AuthorizedDocumentFailure("creation_unconfirmed", true)
        val result = describeUri(createdUri)
        created.add(result.key)
        within(createdUri, write = true)
        return result
    }
    override fun writeNew(node: AuthorizedDocumentProvider.Node, bytes: ByteArray) {
        val uri = Uri.parse(node.key)
        within(uri, write = true)
        val actual = describe(node)
        if (!created.remove(node.key) || actual.size != 0L || actual.directory || !actual.write)
            throw AuthorizedDocumentFailure("new_document_not_empty_or_owned", true)
        val descriptor = context.contentResolver.openFileDescriptor(uri, "w", signal)
            ?: throw AuthorizedDocumentFailure("write_unconfirmed", true)
        val current = AtomicReference<ParcelFileDescriptor?>(descriptor)
        val closing = AtomicBoolean(false)
        val closer: () -> Unit = { if (closing.compareAndSet(false, true)) closeResource {
            current.getAndSet(null)?.closeWithError("Yichen operation cancelled")
        } }
        try {
            registerClose(closer)
            ParcelFileDescriptor.AutoCloseOutputStream(descriptor).use { output ->
                var position = 0
                while (position < bytes.size) {
                    within(uri, write = true)
                    val count = minOf(4096, bytes.size - position)
                    output.write(bytes, position, count)
                    position += count
                }
                output.flush()
            }
            within(uri, write = true)
        } finally {
            unregisterClose(closer)
            current.set(null)
            runCatching { descriptor.close() }
        }
    }
    override fun rename(node: AuthorizedDocumentProvider.Node, name: String): AuthorizedDocumentProvider.Node {
        val uri = Uri.parse(node.key)
        within(uri, write = true)
        if (!describe(node).rename) throw AuthorizedDocumentFailure("rename_unsupported")
        val renamed = DocumentsContract.renameDocument(context.contentResolver, uri, name)
            ?: throw AuthorizedDocumentFailure("rename_unconfirmed", true)
        return describeUri(renamed).also { within(renamed, write = true) }
    }
    override fun move(node: AuthorizedDocumentProvider.Node, parent: AuthorizedDocumentProvider.Node,
        destination: AuthorizedDocumentProvider.Node): AuthorizedDocumentProvider.Node {
        val uri = Uri.parse(node.key)
        val parentUri = Uri.parse(parent.key)
        val destinationUri = Uri.parse(destination.key)
        within(uri, write = true); within(parentUri, write = true); within(destinationUri, write = true)
        if (!describe(node).move || !describe(destination).create) throw AuthorizedDocumentFailure("move_unsupported")
        if (uri == destinationUri || node.directory && DocumentsContract.isChildDocument(context.contentResolver, uri, destinationUri))
            throw AuthorizedDocumentFailure("destination_inside_source")
        val moved = DocumentsContract.moveDocument(context.contentResolver, uri, parentUri, destinationUri)
            ?: throw AuthorizedDocumentFailure("move_unconfirmed", true)
        return describeUri(moved).also { within(moved, write = true) }
    }
    override fun delete(node: AuthorizedDocumentProvider.Node): Boolean {
        val uri = Uri.parse(node.key)
        within(uri, write = true)
        if (!describe(node).delete) throw AuthorizedDocumentFailure("delete_unsupported")
        if (node.directory && children(node).isNotEmpty()) throw AuthorizedDocumentFailure("directory_not_empty")
        active()
        return DocumentsContract.deleteDocument(context.contentResolver, uri).also { checkCurrent() }
    }
}
