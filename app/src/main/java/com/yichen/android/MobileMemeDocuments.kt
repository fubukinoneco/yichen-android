package com.yichen.android

import java.security.MessageDigest

/** Shared private-library value rules; no legacy SAF read or mutation capability. */
internal object MobileMemeDocuments {
    const val MAX_IMAGE_BYTES = 10 * 1024 * 1024
    const val MAX_CATALOG_BYTES = 2 * 1024 * 1024
    private val BLOB = Regex("[0-9a-f]{64}\\.(png|jpg|gif|webp|bmp)")
    fun validPath(path: String) = path == "catalog.json" ||
        path.startsWith("blobs/") && BLOB.matches(path.removePrefix("blobs/"))
    fun hash(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { "%02x".format(it.toInt() and 255) }
}
