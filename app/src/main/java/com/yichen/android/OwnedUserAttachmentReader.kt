package com.yichen.android

import android.os.ParcelFileDescriptor
import android.os.Process
import android.system.Os
import android.system.OsConstants
import android.system.StructStat
import java.io.ByteArrayOutputStream
import java.io.File
import java.security.MessageDigest

/** Fixed private uploads, pinned directories and fd, exact recorded size/hash, no path authority. */
internal object OwnedUserAttachmentReader {
    const val MAX_PREVIEW_BYTES = 16L * 1024 * 1024
    private fun directory(path: String): ParcelFileDescriptor {
        val fd = Os.open(path, OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW or OsConstants.O_NONBLOCK or OsConstants.O_CLOEXEC, 0)
        try {
            val stat = Os.fstat(fd)
            check(OsConstants.S_ISDIR(stat.st_mode) && stat.st_uid == Process.myUid()) { "mobile.attachments.source_invalid" }
            return ParcelFileDescriptor.dup(fd)
        } finally { Os.close(fd) }
    }
    private fun fingerprint(value: StructStat) = listOf(value.st_dev, value.st_ino, value.st_size, value.st_nlink,
        value.st_mtim.tv_sec, value.st_mtim.tv_nsec, value.st_ctim.tv_sec, value.st_ctim.tv_nsec)

    fun read(root: File, source: UserAttachmentProjection, maximumBytes: Long, checkpoint: () -> Unit,
        chunk: (ByteArray) -> Unit) {
        require(source.sizeBytes <= maximumBytes) { "mobile.attachments.preview_limit" }
        checkpoint()
        directory(root.absolutePath).use { owner -> directory("/proc/self/fd/${owner.fd}/documents").use { documents ->
            directory("/proc/self/fd/${documents.fd}/uploads").use { uploads ->
                val fd = Os.open("/proc/self/fd/${uploads.fd}/${source.basename}",
                    OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW or OsConstants.O_NONBLOCK or OsConstants.O_CLOEXEC, 0)
                try {
                    val before = Os.fstat(fd)
                    check(OsConstants.S_ISREG(before.st_mode) && before.st_uid == Process.myUid() &&
                        before.st_nlink == 1L && before.st_size == source.sizeBytes) { "mobile.attachments.source_changed" }
                    val digest = MessageDigest.getInstance("SHA-256")
                    val buffer = ByteArray(65536)
                    var position = 0L
                    while (position < source.sizeBytes) {
                        checkpoint()
                        val count = Os.pread(fd, buffer, 0, minOf(buffer.size.toLong(), source.sizeBytes - position).toInt(), position)
                        check(count > 0) { "mobile.attachments.source_changed" }
                        digest.update(buffer, 0, count)
                        chunk(if (count == buffer.size) buffer else buffer.copyOf(count))
                        position += count
                    }
                    checkpoint()
                    check(fingerprint(before) == fingerprint(Os.fstat(fd)) &&
                        digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) } == source.sha256) {
                        "mobile.attachments.source_changed"
                    }
                } finally { Os.close(fd) }
            }
        } }
    }
    fun bytes(root: File, source: UserAttachmentProjection, checkpoint: () -> Unit): ByteArray {
        require(source.sizeBytes in 1..MAX_PREVIEW_BYTES) { "mobile.attachments.preview_limit" }
        val output = ByteArrayOutputStream(source.sizeBytes.toInt())
        read(root, source, MAX_PREVIEW_BYTES, checkpoint) { output.write(it) }
        return output.toByteArray()
    }
}
