package com.yichen.android

import org.json.JSONArray
import org.json.JSONObject

/** A reference to the exact native upload used by this Human message, never a library lookup. */
internal data class FrameworkStickerProjection private constructor(val token: String, val mimeType: String,
    val sizeBytes: Long, val sha256: String, private val stickerJson: String, val filename: String) {
    val tags: List<String> get() = JSONObject(stickerJson).getJSONArray("tags").let { values ->
        (0 until values.length()).map { values.getString(it) }
    }

    fun readRequest(): JSONObject = JSONObject().put("token", token).put("mime_type", mimeType)
        .put("size_bytes", sizeBytes).put("sha256", sha256).put("sticker", JSONObject(stickerJson))

    fun toJson(): JSONObject = readRequest().put("kind", "framework_sticker").put("version", 1)

    companion object {
        private val mimes = setOf("image/png", "image/jpeg", "image/gif", "image/webp")
        fun fromOwned(token: String, mimeType: String, sizeBytes: Long, sha256: String, sticker: JSONObject): FrameworkStickerProjection {
            require(token.matches(Regex("[0-9a-f]{32}")) && sha256.matches(Regex("[0-9a-f]{64}")))
            require(mimeType in mimes && sizeBytes in 1..1024L * 1024)
            require(sticker.keys().asSequence().toSet() == setOf("id", "tags"))
            val id = sticker.getString("id")
            require(id.matches(Regex("st_[0-9a-f]{32}")))
            val values = sticker.getJSONArray("tags")
            val tags = (0 until values.length()).map { values.get(it) as? String ?: error("Invalid sticker tag") }
            require(tags.size in 1..64 && tags.distinct().size == tags.size && tags.all {
                it == it.trim() && it.codePointCount(0, it.length) in 1..32 && it.none(Char::isISOControl)
            })
            // The registered filename is derived, not part of the persisted authority record.
            val suffix = if (mimeType == "image/jpeg") "jpg" else mimeType.substringAfter('/')
            return FrameworkStickerProjection(token, mimeType, sizeBytes, sha256,
                JSONObject().put("id", id).put("tags", JSONArray(tags)).toString(), "sticker-$id.$suffix")
        }

        fun fromStored(value: String?): FrameworkStickerProjection? = try {
            value?.let { raw ->
                val item = JSONObject(raw)
                require(item.keys().asSequence().toSet() == setOf("kind", "version", "token", "mime_type", "size_bytes", "sha256", "sticker"))
                require(item.opt("kind") == "framework_sticker" && item.opt("version") == 1)
                val size = item.opt("size_bytes")
                require(size is Int || size is Long)
                fromOwned(item.getString("token"), item.getString("mime_type"), item.getLong("size_bytes"),
                    item.getString("sha256"), item.getJSONObject("sticker"))
            }
        } catch (_: Exception) { null }
    }
}
