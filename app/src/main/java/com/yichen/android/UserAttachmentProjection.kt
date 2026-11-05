package com.yichen.android

import org.json.JSONObject

/** Presentation reference to one picker-owned upload. Never an arbitrary path or a run grant. */
internal data class UserAttachmentProjection(val token: String, val basename: String, val filename: String,
    val mimeType: String, val mediaType: String, val sizeBytes: Long, val sha256: String, val batchId: String = token,
    val localReference: Boolean = false) {
    init {
        require(token.matches(Regex("[0-9a-f]{32}")))
        require(batchId.matches(Regex("[0-9a-f]{32}")))
        require(if (localReference) basename.isEmpty() else basename.matches(Regex("${token}\\.[a-z0-9]{1,10}")))
        require(filename.isNotBlank() && filename.length <= 255 && filename.none { it.code < 32 || it.code == 127 })
        require(mimeType.matches(Regex("[a-z0-9.+-]+/[a-z0-9.+-]+")))
        require(mediaType in setOf("file", "image", "audio", "video"))
        require(if (localReference) sizeBytes >= -1 && sha256.isEmpty()
            else sizeBytes in 0..MAX_BYTES && sha256.matches(Regex("[0-9a-f]{64}")))
    }
    fun toJson(): JSONObject {
        if (localReference) return JSONObject().put("projection_kind", "user_local_reference").put("token", token)
            .put("filename", filename).put("mime_type", mimeType).put("media_type", mediaType)
            .put("size_bytes", sizeBytes).put("batch_id", batchId)
        return JSONObject().put("projection_kind", "user_attachment").put("token", token)
            .put("basename", basename).put("filename", filename).put("mime_type", mimeType)
            .put("media_type", mediaType).put("size_bytes", sizeBytes).put("sha256", sha256).put("batch_id", batchId)
    }

    companion object {
        const val MAX_BYTES = 256L * 1024 * 1024
        fun fromStored(value: String?): UserAttachmentProjection? = try {
            value?.let { JSONObject(it) }?.takeIf { it.optString("projection_kind") in setOf("user_attachment", "user_local_reference") }?.let {
                val reference = it.getString("projection_kind") == "user_local_reference"
                UserAttachmentProjection(it.getString("token"), if (reference) "" else it.getString("basename"), it.getString("filename"),
                    it.getString("mime_type"), it.getString("media_type"), it.getLong("size_bytes"), if (reference) "" else it.getString("sha256"),
                    it.optString("batch_id", it.getString("token")), reference)
            }
        } catch (_: Exception) { null }
    }
}
