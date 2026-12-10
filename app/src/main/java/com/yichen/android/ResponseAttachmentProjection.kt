package com.yichen.android

import org.json.JSONObject

private const val SAVED_NOTE_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

internal fun savedNoteAttachmentProblem(code: String?): Int? = when (code) {
    "mobile.response_attachment.saved_note_binding_changed" -> R.string.ui_saved_note_attachment_binding_changed
    "mobile.response_attachment.saved_note_permission_lost" -> R.string.ui_saved_note_attachment_permission_lost
    "mobile.response_attachment.saved_note_source_changed" -> R.string.ui_saved_note_attachment_source_changed
    else -> null
}

/** Display references only. The original response outbox resolves every export. */
internal data class ResponseAttachmentProjection(
    val responseId: String,
    val attachmentId: String,
    val filename: String,
    val mimeType: String?,
    val mediaType: String,
    val sizeBytes: Long?,
    val exportableHint: Boolean = false,
    val memeImageHint: Boolean = false,
) {
    init {
        require(responseId.isNotBlank() && responseId.length <= 256)
        require(attachmentId.isNotBlank() && attachmentId.length <= 256)
        require(filename.length <= 255 && filename.none { it.code < 32 || it.code == 127 })
        require(mediaType in setOf("file", "image", "audio", "video"))
        require(sizeBytes == null || sizeBytes >= 0)
        require(mimeType == null || mimeType.length <= 128)
    }

    fun toJson(): JSONObject = JSONObject().put("response_id", responseId).put("attachment_id", attachmentId)
        .put("filename", filename).put("mime_type", mimeType ?: JSONObject.NULL).put("media_type", mediaType)
        .put("size_bytes", sizeBytes ?: JSONObject.NULL)
        .put("exportable_hint", exportableHint)
        .put("meme_image_hint", memeImageHint)

    fun exportRequest(ticket: MobileBridgeScopeFence.Ticket): JSONObject = JSONObject()
        .put("response_id", responseId).put("attachment_id", attachmentId)
        .put("expected_auth_session_id", ticket.scope.session).put("expected_generation", ticket.scope.generation)

    fun suggestedFilename(): String = filename.replace(Regex("[\\p{Cntrl}/\\\\:*?\"<>|]"), "_")
        .take(120).trim().ifBlank { "attachment" }

    fun documentMime(): String = mimeType?.let(ChatMediaMime::canonical)?.takeIf {
        it.matches(Regex("[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+"))
    } ?: "application/octet-stream"

    fun verifiedLegacyNoteMime(availability: JSONObject): String? = SAVED_NOTE_DOCX_MIME.takeIf {
        exportableHint && mediaType == "file" && mimeType == "application/octet-stream" &&
            filename.endsWith(".docx") && availability.opt("available") == true &&
            availability.opt("verified_mime_type") == it
    }

    fun previewable(): Boolean = exportableHint && sizeBytes != null && sizeBytes in 1..16L * 1024 * 1024 &&
        ChatMediaMime.preview(mimeType.orEmpty(), filename).let { it.startsWith("image/") || it.startsWith("audio/") }

    companion object {
        fun displayName(attachment: JSONObject): String? =
            sequenceOf(attachment.optString("filename"), attachment.optString("display_name"))
                .firstOrNull { it.isNotBlank() && it != "null" }
                ?.filter { it.code >= 32 && it.code != 127 }?.take(255)?.takeIf { it.isNotBlank() }

        fun fromResponse(responseId: String, attachment: JSONObject): ResponseAttachmentProjection {
            val id = attachment.getString("attachment_id")
            val originalName = displayName(attachment) ?: id
            val size = if (attachment.isNull("size_bytes")) null else attachment.getLong("size_bytes")
            val metadata = attachment.optJSONObject("metadata")
            val locators = attachment.optJSONArray("locators")
            val source = metadata?.optString("source")
            val chart = source == "android_file_delivery" && attachment.optString("media_type") == "image" &&
                attachment.optString("mime_type") == "image/png"
            val systemImage = source == "android_system_image_delivery" && attachment.optString("media_type") == "image" &&
                attachment.optString("mime_type") == "image/jpeg" && size != null && size in 1..256L * 1024 &&
                locators?.length() == 1 && locators.optJSONObject(0)?.opt("temporary") == false
            val exportable = metadata != null && (source in setOf("android_ordinary_document", "android_meme_delivery") || chart || systemImage) &&
                metadata.optString("sha256").matches(Regex("[0-9a-f]{64}")) &&
                locators?.length() == 1 && locators.optJSONObject(0)?.optString("kind") == "local_path" &&
                size != null && size in 0..NewDocumentAttachmentStream.MAX_BYTES
            val meme = metadata?.optJSONObject("meme")
            val memeImage = exportable && attachment.optString("media_type") == "image" &&
                attachment.optString("mime_type") in setOf("image/png", "image/jpeg", "image/gif", "image/webp") &&
                meme?.opt("id") is String && meme.opt("category") is String && meme.opt("tags") is org.json.JSONArray &&
                meme.optString("variant") in setOf("small", "original")
            return ResponseAttachmentProjection(responseId, id,
                originalName.filter { it.code >= 32 && it.code != 127 }.take(255),
                attachment.optString("mime_type").takeUnless { it.isBlank() || it == "null" },
                attachment.optString("media_type", "file"),
                size, exportable, memeImage)
        }

        fun fromStored(value: String?): ResponseAttachmentProjection? = try {
            value?.let {
                val item = JSONObject(it)
                fromResponse(item.getString("response_id"), item).copy(exportableHint = item.opt("exportable_hint") == true,
                    memeImageHint = item.opt("meme_image_hint") == true)
            }
        } catch (_: Exception) { null }
    }
}

internal class ResponseAttachmentRequestCodes(
    private val readNext: () -> Int,
    private val commitNext: (Int) -> Boolean,
) {
    @Synchronized fun allocate(): Int {
        var next = readNext()
        while (next in retiredFixedRequests) next++
        check(isPickerRequest(next)) { "mobile.response_attachment.picker_request_unavailable" }
        check(commitNext(next + 1)) { "mobile.response_attachment.picker_request_unavailable" }
        return next
    }

    companion object {
        const val FIRST = 0x4000
        const val LAST = 0xfffe
        // Results from old Journal or diagnostic pickers must not authorize a new attachment save.
        private val retiredFixedRequests = setOf(19091, 19092, 19642)
        fun isPickerRequest(requestCode: Int): Boolean =
            requestCode in FIRST..LAST && requestCode !in retiredFixedRequests
    }
}

internal class ResponseAttachmentPicker(private val allocateRequestCode: () -> Int) {
    data class Pending(val attachment: ResponseAttachmentProjection, val ticket: MobileBridgeScopeFence.Ticket,
        val requestCode: Int)
    private var pending: Pending? = null

    fun begin(attachment: ResponseAttachmentProjection, ticket: MobileBridgeScopeFence.Ticket): Pending? {
        if (pending != null) return null
        return Pending(attachment, ticket, allocateRequestCode()).also { pending = it }
    }

    fun take(requestCode: Int, accepted: Boolean, fence: MobileBridgeScopeFence): Pending? {
        val selected = pending?.takeIf { it.requestCode == requestCode } ?: return null
        pending = null
        return selected.takeIf { accepted && fence.accepts(it.ticket) }
    }

    fun clear() { pending = null }
    fun hasPending(): Boolean = pending != null
}
