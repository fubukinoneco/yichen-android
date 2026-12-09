package com.yichen.android

import android.app.Activity
import android.content.ClipData
import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.Process
import android.os.SystemClock
import android.provider.OpenableColumns
import android.system.Os
import android.system.OsConstants
import android.webkit.MimeTypeMap
import java.io.File
import java.io.FileNotFoundException
import java.util.Locale
import java.util.UUID

internal typealias ChatMediaOpenReader = (() -> Boolean, (Result<ChatMediaOpenSource>) -> Unit) -> Unit

internal class ChatMediaOpenSource(val byteLength: Long?, val current: () -> Boolean,
    val openRead: () -> ParcelFileDescriptor, private val dispose: () -> Unit = {}) : AutoCloseable {
    override fun close() { dispose() }

    companion object {
        fun file(file: File, size: Long, current: () -> Boolean, dispose: () -> Unit = {}) =
            ChatMediaOpenSource(size, current, openRead = {
                val fd = Os.open(file.absolutePath,
                    OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW or OsConstants.O_NONBLOCK or OsConstants.O_CLOEXEC, 0)
                try {
                    val stat = Os.fstat(fd)
                    check(OsConstants.S_ISREG(stat.st_mode) && stat.st_uid == Process.myUid() && stat.st_size == size)
                    ParcelFileDescriptor.dup(fd)
                } finally { Os.close(fd) }
            }, dispose = dispose)
    }
}

/** Non-exported; Android grants individual viewer intents access to one short-lived, read-only URI. */
internal class ChatMediaOpenProvider : ContentProvider() {
    override fun onCreate(): Boolean {
        // A dead process cannot redeem old tokens. Retire only this provider's abandoned staging files.
        runCatching {
            val root = stagingRoot(requireNotNull(context))
            root.listFiles { _, name -> name.startsWith("attachment-") && name.endsWith(".bin") }
                ?.forEach { if (it.isFile) it.delete() }
        }
        return true
    }

    override fun getType(uri: Uri): String? = lookup(uri)?.mimeType
    override fun getTypeAnonymous(uri: Uri): String? = null

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?,
        selectionArgs: Array<out String>?, sortOrder: String?): Cursor? {
        val entry = lookup(uri) ?: return null
        val columns = projection ?: arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
        return MatrixCursor(columns, 1).apply {
            addRow(columns.map { when (it) {
                OpenableColumns.DISPLAY_NAME -> entry.name
                OpenableColumns.SIZE -> entry.source.byteLength
                else -> null
            } })
        }
    }

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        if (mode != "r") throw FileNotFoundException("Read only")
        val entry = lookup(uri) ?: throw FileNotFoundException("Attachment unavailable")
        val file = try { entry.source.openRead() }
        catch (_: Exception) { throw FileNotFoundException("Attachment unavailable") }
        if (runCatching {
            (Os.fcntlInt(file.fileDescriptor, OsConstants.F_GETFL, 0) and OsConstants.O_ACCMODE) == OsConstants.O_RDONLY &&
                lookup(uri) === entry
        }.getOrDefault(false)) return file
        runCatching { file.close() }
        throw FileNotFoundException("Attachment unavailable")
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri? = throw UnsupportedOperationException("Read only")
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Int =
        throw UnsupportedOperationException("Read only")
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int =
        throw UnsupportedOperationException("Read only")

    companion object {
        private const val TTL_MS = 5 * 60 * 1000L
        private const val MAX_OPEN_FILES = 4
        private data class Lease(val name: String, val mimeType: String, val source: ChatMediaOpenSource, val deadline: Long)
        private val leases = linkedMapOf<Uri, Lease>()
        private val main = Handler(Looper.getMainLooper())

        private fun lookup(uri: Uri): Lease? {
            val entry = synchronized(leases) { leases[uri] } ?: return null
            return entry.takeIf { SystemClock.elapsedRealtime() < entry.deadline &&
                runCatching { entry.source.current() }.getOrDefault(false) }
        }

        private fun stagingRoot(context: Context): File =
            File(context.cacheDir.canonicalFile, "chat-open").also { check(it.canonicalFile == it.absoluteFile) }

        fun stage(context: Context, size: Long, maximum: Long, preparing: () -> Boolean, scopeCurrent: () -> Boolean,
            copy: (ResponseAttachmentSink) -> Unit): ChatMediaOpenSource {
            check(preparing())
            require(size in 0..maximum)
            val root = stagingRoot(context)
            check(root.isDirectory || root.mkdir() || root.isDirectory)
            val file = File.createTempFile("attachment-", ".bin", root)
            var ready = false
            try {
                val sink = ResponseAttachmentSink.forTemporaryFile(file, maximum, preparing)
                try { copy(sink); check(sink.completedSize() == size && preparing()) }
                finally { sink.abort() }
                ready = true
                return ChatMediaOpenSource.file(file, size, scopeCurrent) { file.delete() }
            } finally { if (!ready) file.delete() }
        }

        /** Takes ownership of the source even when no viewer is installed. */
        fun view(context: Context, descriptor: ChatMediaDescriptor, source: ChatMediaOpenSource) {
            val app = context.applicationContext
            val uri = Uri.Builder().scheme("content").authority(app.packageName + ".chat_media_open")
                .appendPath("open").appendPath(UUID.randomUUID().toString()).build()
            var launched = false
            try {
                check(source.current())
                val name = descriptor.displayName.substringAfterLast('/').substringAfterLast('\\')
                    .filterNot(Character::isISOControl).take(255).ifBlank { "attachment" }
                val declared = ChatMediaMime.preview(descriptor.mimeType, name)
                val mime = if (ChatMediaMime.generic(declared)) MimeTypeMap.getSingleton()
                    .getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase(Locale.ROOT))
                    ?: "application/octet-stream" else declared
                val evicted = synchronized(leases) {
                    leases[uri] = Lease(name, mime, source, SystemClock.elapsedRealtime() + TTL_MS)
                    leases.keys.first().takeIf { leases.size > MAX_OPEN_FILES }
                }
                evicted?.let { revoke(app, it) }
                val intent = Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime).apply {
                    clipData = ClipData.newRawUri(null, uri)
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    if (generateSequence(context) { (it as? ContextWrapper)?.baseContext }.none { it is Activity })
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                context.startActivity(intent)
                launched = true
                main.postDelayed({ revoke(app, uri) }, TTL_MS)
            } finally {
                if (!launched && !revoke(app, uri)) source.close()
            }
        }

        internal fun revoke(context: Context, uri: Uri): Boolean {
            val entry = synchronized(leases) { leases.remove(uri) } ?: return false
            runCatching { context.revokeUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
            entry.source.close()
            return true
        }
    }
}
