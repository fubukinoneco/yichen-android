package com.yichen.android

import java.io.InputStream
import java.io.OutputStream
import java.security.MessageDigest

internal object BoundedAttachmentCopy {
    internal data class Result(val bytes: Long, val sha256: String)
    fun copy(source: InputStream, sink: OutputStream, maximum: Long, current: () -> Boolean): Result {
        require(maximum >= 0L)
        val buffer = ByteArray(64 * 1024)
        val digest = MessageDigest.getInstance("SHA-256")
        var bytes = 0L
        while (true) {
            check(current()) { "mobile.attachments.scope_changed" }
            val count = source.read(buffer)
            if (count < 0) break
            check(count > 0) { "mobile.attachments.read_unavailable" }
            require(bytes + count <= maximum) { "mobile.attachments.file_limit" }
            check(current()) { "mobile.attachments.scope_changed" }
            sink.write(buffer, 0, count)
            digest.update(buffer, 0, count)
            bytes += count
        }
        check(current()) { "mobile.attachments.scope_changed" }
        return Result(bytes, digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) })
    }
}
