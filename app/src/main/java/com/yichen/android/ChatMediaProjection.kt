package com.yichen.android

/** Ordering is a view projection only; callers retain their original message/part order. */
internal data class ChatMediaDescriptor(val id: String, val displayName: String, val mimeType: String,
    val byteLength: Long, val compactImage: Boolean = false, val automaticImage: Boolean = true,
    val localReference: Boolean = false, val imageHint: Boolean = false) {
    val previewMime: String get() = ChatMediaMime.preview(mimeType, displayName)
    val isImage: Boolean get() = previewMime.startsWith("image/") || (imageHint && ChatMediaMime.generic(mimeType))
    val nameInTranscript: String? get() = displayName.takeUnless { isImage }
    val presentationRank: Int get() = when {
        previewMime.startsWith("image/") -> 0
        previewMime.startsWith("audio/") -> 1
        else -> 2
    }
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

internal object ChatMediaProjection {
    fun <T> ordered(items: List<T>, descriptor: (T) -> ChatMediaDescriptor,
        supportsImage: (String) -> Boolean = { true }): List<T> = items.sortedBy {
        val value = descriptor(it)
        if (value.previewMime.startsWith("image/") && !supportsImage(value.previewMime)) 2 else value.presentationRank
    }

    /** Text/status slots stay put; only one original batch's media slots are projected. */
    fun <T> mediaSlots(items: List<T>, group: (T) -> String?, descriptor: (T) -> ChatMediaDescriptor?,
        supportsImage: (String) -> Boolean = { true }): List<T> {
        val slots = linkedMapOf<String, MutableList<Int>>()
        items.forEachIndexed { index, item ->
            if (descriptor(item) != null) group(item)?.let { slots.getOrPut(it) { mutableListOf() }.add(index) }
        }
        val shown = items.toMutableList()
        for (positions in slots.values) {
            val media = ordered(positions.map(items::get), { requireNotNull(descriptor(it)) }, supportsImage)
            positions.forEachIndexed { index, position -> shown[position] = media[index] }
        }
        return shown
    }
}
