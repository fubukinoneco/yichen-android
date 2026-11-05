package com.yichen.android

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.ParcelFileDescriptor
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean

internal object CognitionArchiveDocuments {
    fun createArchive() = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
        type = "application/octet-stream"
        addCategory(Intent.CATEGORY_OPENABLE)
        putExtra(Intent.EXTRA_TITLE, "yichen-xingshi-${System.currentTimeMillis()}.yxm")
        addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }

    fun selectArchive() = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
        type = "*/*"
        addCategory(Intent.CATEGORY_OPENABLE)
        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }

    const val MAX_ARCHIVE_BYTES = 528L * 1024 * 1024
}

/** One outstanding human picker result, never a model-supplied destination. */
internal class CognitionArchiveSink(
    context: Context,
    private val destination: Uri,
    private val expectedSession: String,
    private val currentSession: () -> String,
) {
    private val context = context.applicationContext
    private val consumed = AtomicBoolean()

    fun copyArchive(path: String): Long {
        check(consumed.compareAndSet(false, true)) { "mobile.xingshi_backup.sink_consumed" }
        check(expectedSession.isNotBlank() && currentSession() == expectedSession) {
            "mobile.xingshi_backup.identity_changed"
        }
        require(destination.scheme == "content") { "mobile.xingshi_backup.destination_invalid" }
        val root = File(context.filesDir, "beichen/backup-staging").canonicalFile
        val source = File(path).canonicalFile
        require(source.isFile && source.path.startsWith(root.path + File.separator)) {
            "mobile.xingshi_backup.source_invalid"
        }
        val length = source.length()
        require(length in 1..CognitionArchiveDocuments.MAX_ARCHIVE_BYTES) { "mobile.xingshi_backup.archive_size_invalid" }
        val descriptor = context.contentResolver.openFileDescriptor(destination, "rw")
            ?: error("mobile.xingshi_backup.destination_unavailable")
        descriptor.use {
            require(it.statSize == 0L) { "mobile.xingshi_backup.destination_not_empty" }
            source.inputStream().use { input ->
                ParcelFileDescriptor.AutoCloseOutputStream(it).use { output ->
                    val buffer = ByteArray(64 * 1024)
                    var copied = 0L
                    while (true) {
                        check(currentSession() == expectedSession) { "mobile.xingshi_backup.identity_changed" }
                        val count = input.read(buffer)
                        if (count < 0) break
                        copied += count
                        require(copied <= length && copied <= CognitionArchiveDocuments.MAX_ARCHIVE_BYTES) {
                            "mobile.xingshi_backup.source_changed"
                        }
                        output.write(buffer, 0, count)
                    }
                    check(copied == length && currentSession() == expectedSession) {
                        "mobile.xingshi_backup.copy_incomplete"
                    }
                    output.flush()
                    output.fd.sync()
                    return copied
                }
            }
        }
    }
}

/** Read one human-selected SAF document only into an issued empty private candidate. */
internal class CognitionArchiveSource(
    context: Context,
    private val source: Uri,
    private val expectedSession: String,
    private val currentSession: () -> String,
) {
    private val context = context.applicationContext
    private val consumed = AtomicBoolean()

    fun copyArchive(path: String, maximumBytes: Long): Long {
        check(consumed.compareAndSet(false, true)) { "mobile.xingshi_backup.source_consumed" }
        check(expectedSession.isNotBlank() && currentSession() == expectedSession) {
            "mobile.xingshi_backup.identity_changed"
        }
        require(source.scheme == "content") { "mobile.xingshi_backup.document_source_invalid" }
        require(maximumBytes in 1..CognitionArchiveDocuments.MAX_ARCHIVE_BYTES) {
            "mobile.xingshi_backup.archive_size_invalid"
        }
        val root = File(context.filesDir, "beichen/backup-staging").canonicalFile
        val issued = File(path).absoluteFile
        val destination = issued.canonicalFile
        require(issued == destination && destination.parentFile == root && destination.isFile && destination.length() == 0L) {
            "mobile.xingshi_backup.private_candidate_invalid"
        }
        val inputDescriptor = context.contentResolver.openFileDescriptor(source, "r")
            ?: error("mobile.xingshi_backup.document_source_unavailable")
        inputDescriptor.use { inputFile ->
            require(inputFile.statSize < 0L || inputFile.statSize in 1..maximumBytes) {
                "mobile.xingshi_backup.archive_size_invalid"
            }
            ParcelFileDescriptor.AutoCloseInputStream(inputFile).use { input ->
                val outputDescriptor = ParcelFileDescriptor.open(destination, ParcelFileDescriptor.MODE_WRITE_ONLY)
                outputDescriptor.use { outputFile ->
                    require(outputFile.statSize == 0L) { "mobile.xingshi_backup.private_candidate_invalid" }
                    ParcelFileDescriptor.AutoCloseOutputStream(outputFile).use { output ->
                        val buffer = ByteArray(64 * 1024)
                        var copied = 0L
                        while (true) {
                            check(currentSession() == expectedSession) { "mobile.xingshi_backup.identity_changed" }
                            val boundedRead = minOf(buffer.size.toLong(), maximumBytes - copied + 1L).toInt()
                            val count = input.read(buffer, 0, boundedRead)
                            if (count < 0) break
                            copied += count
                            require(copied <= maximumBytes) { "mobile.xingshi_backup.archive_size_invalid" }
                            output.write(buffer, 0, count)
                        }
                        check(copied > 0L && currentSession() == expectedSession) {
                            "mobile.xingshi_backup.copy_incomplete"
                        }
                        output.flush()
                        output.fd.sync()
                        return copied
                    }
                }
            }
        }
    }
}
