package com.yichen.android

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.ParcelFileDescriptor
import androidx.annotation.Keep
import java.io.File

internal object ResponseAttachmentDocuments {
    fun create(attachment: ResponseAttachmentProjection): Intent = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
        type = attachment.documentMime()
        addCategory(Intent.CATEGORY_OPENABLE)
        putExtra(Intent.EXTRA_TITLE, attachment.suggestedFilename())
        addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }
    fun create(filename: String, mimeType: String): Intent = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
        type = mimeType
        addCategory(Intent.CATEGORY_OPENABLE)
        putExtra(Intent.EXTRA_TITLE, filename.filter { !Character.isISOControl(it) && it != '/' && it != '\\' }.take(255).ifBlank { "document" })
        addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }
}

/** A user-selected empty document or a private, temporary viewer staging file. */
@Keep
internal class ResponseAttachmentSink private constructor(internal val destination: Uri?,
    maximumBytes: Long, private val current: () -> Boolean, open: () -> NewDocumentAttachmentStream.Target) {
    constructor(context: Context, destination: Uri, maximumBytes: Long = NewDocumentAttachmentStream.MAX_BYTES,
        current: () -> Boolean) : this(destination, maximumBytes, current, {
        require(destination.scheme == "content") { "mobile.response_attachment.destination_invalid" }
        val descriptor = context.applicationContext.contentResolver.openFileDescriptor(destination, "rw")
            ?: error("mobile.response_attachment.destination_unavailable")
        target(descriptor)
    })
    private val stream = NewDocumentAttachmentStream(open, maximumBytes, current)

    fun isCurrent(): Boolean = current()
    fun begin(sizeBytes: Long) = stream.begin(sizeBytes)
    fun writeChunk(bytes: ByteArray): Int = stream.writeChunk(bytes)
    fun finish(): Long = stream.finish()
    fun abort() = stream.abort()
    fun mayHavePartialContent(): Boolean = stream.mayHavePartialContent()
    fun completed(): Boolean = stream.completed()
    fun completedSize(): Long? = stream.completedSize()

    companion object {
        fun forTemporaryFile(file: File, maximumBytes: Long, current: () -> Boolean): ResponseAttachmentSink =
            ResponseAttachmentSink(null, maximumBytes, current) {
                target(ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_WRITE))
            }

        private fun target(descriptor: ParcelFileDescriptor): NewDocumentAttachmentStream.Target = try {
            val output = ParcelFileDescriptor.AutoCloseOutputStream(descriptor)
            NewDocumentAttachmentStream.Target(descriptor.statSize, output) { output.fd.sync() }
        } catch (error: Exception) {
            descriptor.close()
            throw error
        }
    }
}
