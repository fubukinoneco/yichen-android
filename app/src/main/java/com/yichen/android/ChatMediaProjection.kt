package com.yichen.android

/** Display metadata only; the caller owns the original attachment and position. */
internal data class ChatMediaDescriptor(val id: String, val displayName: String, val mimeType: String,
    val byteLength: Long, val compactImage: Boolean = false, val automaticImage: Boolean = true,
    val localReference: Boolean = false, val imageHint: Boolean = false) {
    val previewMime: String get() = ChatMediaMime.preview(mimeType, displayName)
    val isImage: Boolean get() = previewMime.startsWith("image/") || (imageHint && ChatMediaMime.generic(mimeType))
    val nameInTranscript: String? get() = displayName.takeUnless { isImage }
}

/** Filename hints permit a bounded decode attempt, never certify file content. */
internal object ChatMediaMime {
    fun canonical(value: String) = when (val mime = value.substringBefore(';').trim().lowercase(java.util.Locale.ROOT)) {
        "image/jpg", "image/pjpeg" -> "image/jpeg"
        "image/x-png" -> "image/png"
        else -> mime
    }
    fun generic(value: String) = canonical(value) in setOf("", "application/octet-stream", "binary/octet-stream")
    fun preview(value: String, name: String): String {
        val mime = canonical(value)
        if (!generic(mime)) return mime
        return when (name.substringAfterLast('.', "").lowercase(java.util.Locale.ROOT)) {
            "jpg", "jpeg", "jpe" -> "image/jpeg"
            "png" -> "image/png"
            "gif" -> "image/gif"
            "webp" -> "image/webp"
            "bmp" -> "image/bmp"
            "heic", "heif" -> "image/heif"
            "avif" -> "image/avif"
            else -> mime
        }
    }
    fun equivalent(left: String, right: String) = canonical(left) == canonical(right)
}

