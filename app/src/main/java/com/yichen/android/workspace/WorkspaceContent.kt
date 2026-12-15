package com.yichen.android.workspace

import org.json.JSONArray
import org.json.JSONObject

/** Ordered public descriptors only. A media reference is never a local-library locator. */
internal data class WorkspaceContent(val json: String) {
    fun value() = JSONObject(json)
    val parts get() = value().getJSONArray("parts")
    val media get() = (0 until parts.length()).map { parts.getJSONObject(it) }
        .filter { it.getString("kind") == "attachment" }.map { it.getJSONObject("attachment").getJSONObject("media_ref") }
    companion object {
        fun from(value: JSONObject, message: Boolean = true): WorkspaceContent {
            WorkspaceContentProtocol.content(value, message)
            return WorkspaceContent(WorkspaceProtocol.canonical(value))
        }
    }
}

/** A private, current-identity owned snapshot prepared by the native library bridge. */
internal data class WorkspacePreparedMedia private constructor(val json: String) {
    fun value() = JSONObject(json)
    val attachment get() = value().getJSONObject("attachment")
    val mediaId get() = attachment.getJSONObject("media_ref").getString("media_id")
    val isSticker get() = attachment.getJSONObject("metadata").has("sticker")
    companion object {
        fun from(value: JSONObject): WorkspacePreparedMedia {
            require(value.keys().asSequence().toSet() == setOf("version", "attachment"))
            require(WorkspaceProtocol.integer(value, "version") == 1L)
            val metadata = value.getJSONObject("attachment").getJSONObject("metadata")
            require(metadata.length() == 0 || metadata.keys().asSequence().toSet() == setOf("sticker"))
            val content = JSONObject().put("version", 1).put("parts", JSONArray().put(JSONObject()
                .put("kind", "attachment").put("part_id", "image").put("attachment", value.getJSONObject("attachment"))))
            WorkspaceContentProtocol.content(content, true)
            return WorkspacePreparedMedia(WorkspaceProtocol.canonical(value))
        }
    }
}

internal data class WorkspacePositionedMedia(val offset: Int, val media: WorkspacePreparedMedia)

internal object WorkspaceHumanContent {
    fun build(text: String, media: List<WorkspacePreparedMedia>): WorkspaceContent =
        buildOrdered(text, media.map { WorkspacePositionedMedia(text.length, it) })

    fun buildOrdered(text: String, positioned: List<WorkspacePositionedMedia>): WorkspaceContent {
        val ordered = positioned.sortedBy { it.offset }
        val media = ordered.map { it.media }
        require(media.size in 1..4 && media.map { it.mediaId }.distinct().size == media.size)
        val parts = JSONArray()
        var cursor = 0
        var textParts = 0
        fun appendText(end: Int) {
            if (end > cursor) {
                val id = if (textParts++ == 0) "text" else "text-${textParts - 1}"
                parts.put(JSONObject().put("kind", "text").put("part_id", id).put("text", text.substring(cursor, end)))
            }
            cursor = end
        }
        for ((offset, image) in ordered) {
            appendText(safeOffset(text, offset))
            parts.put(JSONObject().put("kind", "attachment").put("part_id", "image-${image.mediaId}")
                .put("attachment", image.attachment))
        }
        appendText(text.length)
        return WorkspaceContent.from(JSONObject().put("version", 1).put("parts", parts))
    }

    fun safeOffset(text: String, offset: Int): Int = offset.coerceIn(0, text.length).let {
        if (it in 1 until text.length && text[it].isLowSurrogate() && text[it - 1].isHighSurrogate()) it - 1 else it
    }

    /** A caret at an image stays after the image when the user continues typing there. */
    fun editPositions(images: List<WorkspacePositionedMedia>, text: String, start: Int,
        removed: Int, inserted: Int): List<WorkspacePositionedMedia> = images.map { position ->
        val offset = when {
            position.offset <= start -> position.offset
            position.offset >= start + removed -> position.offset + inserted - removed
            else -> start
        }
        position.copy(offset = safeOffset(text, offset))
    }
}

internal object WorkspaceContentProtocol {
    val operations = setOf("content_capabilities", "content_history_v1", "content_ai_publish_v1",
        "content_publish_v1", "content_receipt_v1", "content_event_source_v1")
    const val CAPABILITY = "conversation.media.v1"
    private val mimes = setOf("image/gif", "image/jpeg", "image/png", "image/webp")
    private fun invalid(): Nothing = throw WorkspaceException("workspace.media_content_invalid")
    private fun exact(value: JSONObject, vararg names: String) {
        if (value.keys().asSequence().toSet() != names.toSet()) invalid()
    }
    private fun integer(value: JSONObject, key: String): Long = WorkspaceProtocol.integer(value, key)
    private fun string(value: JSONObject, key: String, max: Int, visible: Boolean = false): String {
        val text = value.opt(key) as? String ?: invalid()
        if (text.isEmpty() || text.codePointCount(0, text.length) > max || visible &&
            (text.isBlank() || text.any { it.code < 32 || it.code in 127..159 })) invalid()
        return text
    }
    private fun hex(value: JSONObject, key: String, length: Int) {
        if (!string(value, key, length).matches(Regex("[0-9a-f]{$length}"))) invalid()
    }
    fun capabilities(value: JSONObject) {
        exact(value, "version", "capability", "mime_types", "max_media_bytes", "max_images", "max_parts")
        if (integer(value, "version") != 1L || value.opt("capability") != CAPABILITY ||
            integer(value, "max_media_bytes") != 32L * 1024 * 1024 || integer(value, "max_images") != 4L ||
            integer(value, "max_parts") != 40L) invalid()
        val types = value.optJSONArray("mime_types") ?: invalid()
        if (types.length() != mimes.size || (0 until types.length()).map { types.opt(it) }.toSet() != mimes) invalid()
    }
    fun media(value: JSONObject) {
        exact(value, "version", "media_id", "sha256", "byte_length", "mime_type", "width", "height", "animated")
        hex(value, "media_id", 32); hex(value, "sha256", 64)
        val width = integer(value, "width"); val height = integer(value, "height")
        if (integer(value, "version") != 1L || integer(value, "byte_length") !in 1..32L * 1024 * 1024 ||
            value.opt("mime_type") !in mimes || width !in 1..16_384 || height !in 1..16_384 ||
            width * height > 64L * 1024 * 1024 || value.opt("animated") !is Boolean ||
            value.opt("animated") == true && value.opt("mime_type") == "image/jpeg") invalid()
    }
    fun content(value: JSONObject, message: Boolean = false) {
        exact(value, "version", "parts")
        val parts = value.optJSONArray("parts") ?: invalid()
        if (integer(value, "version") != 1L || parts.length() !in 1..40) invalid()
        var images = 0
        val ids = HashSet<String>()
        for (index in 0 until parts.length()) {
            val part = parts.optJSONObject(index) ?: invalid()
            val id = string(part, "part_id", 128)
            if (id.any { it.code > 127 || it in " \t\n\r\u000b\u000c" } || !ids.add(id)) invalid()
            when (part.opt("kind")) {
                "text" -> { exact(part, "kind", "part_id", "text"); string(part, "text", 160_000) }
                "attachment" -> {
                    exact(part, "kind", "part_id", "attachment")
                    images++
                    val attachment = part.optJSONObject("attachment") ?: invalid()
                    exact(attachment, "media_ref", "display_name", "metadata")
                    string(attachment, "display_name", 255, true)
                    val ref = attachment.optJSONObject("media_ref") ?: invalid(); media(ref)
                    val metadata = attachment.optJSONObject("metadata") ?: invalid()
                    if (metadata.keys().asSequence().any { it !in setOf("meme", "sticker") } || metadata.has("meme") && metadata.has("sticker") ||
                        WorkspaceProtocol.canonical(metadata).toByteArray(Charsets.UTF_8).size > 16_000) invalid()
                    if (metadata.has("sticker")) {
                        val sticker = metadata.optJSONObject("sticker") ?: invalid(); exact(sticker, "id", "tags")
                        val id = string(sticker, "id", 128)
                        if (id.any { it.code > 127 || it in " \t\n\r\u000b\u000c" }) invalid()
                        val tags = sticker.optJSONArray("tags") ?: invalid()
                        if (tags.length() !in 1..64) invalid()
                        val seen = HashSet<String>()
                        for (index in 0 until tags.length()) {
                            val tag = tags.opt(index) as? String ?: invalid()
                            string(JSONObject().put("tag", tag), "tag", 32, true)
                            if (tag.trim() != tag || !seen.add(tag)) invalid()
                        }
                        small(ref)
                    }
                    if (metadata.has("meme")) {
                        val meme = metadata.optJSONObject("meme") ?: invalid()
                        exact(meme, "id", "category", "tags", "variant")
                        string(meme, "id", 128, true); string(meme, "category", 32, true)
                        val tags = meme.optJSONArray("tags") ?: invalid()
                        if (tags.length() > 64) invalid()
                        val seen = HashSet<String>()
                        for (tag in 0 until tags.length()) {
                            val raw = tags.opt(tag) as? String ?: invalid()
                            string(JSONObject().put("tag", raw), "tag", 32, true)
                            if (!seen.add(raw)) invalid()
                        }
                        if (meme.opt("variant") !in setOf("small", "original")) invalid()
                        if (meme.opt("variant") == "small") {
                            small(ref)
                        }
                    }
                }
                else -> invalid()
            }
        }
        val projection = legacyBody(value)
        if (images > 4 || projection.isBlank() || WorkspaceProtocol.canonical(value).toByteArray(Charsets.UTF_8).size > 160_000 ||
            message && (projection.length > 4000 || projection.toByteArray(Charsets.UTF_8).size > 16_000)) invalid()
    }
    private fun small(ref: JSONObject) {
        val animated = ref.getBoolean("animated")
        val edge = if (animated) 320L else 512L
        val size = if (animated) 1024L * 1024 else 512L * 1024
        if (integer(ref, "width") > edge || integer(ref, "height") > edge || integer(ref, "byte_length") > size) invalid()
    }
    fun legacyBody(value: JSONObject): String {
        val parts = value.getJSONArray("parts")
        return (0 until parts.length()).joinToString("") { index ->
            val part = parts.getJSONObject(index)
            if (part.getString("kind") == "text") part.getString("text") else {
                val attachment = part.getJSONObject("attachment")
                val meme = attachment.getJSONObject("metadata").optJSONObject("meme")
                val sticker = attachment.getJSONObject("metadata").optJSONObject("sticker")
                if (meme == null && sticker != null) "[\u8868\u60c5\u5305\uff1a${(0 until sticker.getJSONArray("tags").length()).joinToString("\uff1b") { sticker.getJSONArray("tags").getString(it) }}]"
                else if (meme == null) "[\u56fe\u7247\uff1a${attachment.getString("display_name")}]"
                else "[\u8868\u60c5\u5305\uff1a${meme.getString("category")}\uff1b${meme.getString("id")}]"
            }
        }
    }
    fun request(operation: String, value: JSONObject, clientVersion: String) {
        if (clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION) throw WorkspaceException("workspace.media_publication_unsupported")
        when (operation) {
            "content_capabilities" -> exact(value)
            "content_history_v1" -> WorkspaceProtocol.validateRequest("history", value, clientVersion)
            "content_event_source_v1" -> WorkspaceOriginProtocol.validateRequest("event_source", value)
            "content_publish_v1" -> {
                exact(value, "version", "request", "content")
                if (integer(value, "version") != 1L) invalid()
                val request = value.getJSONObject("request")
                WorkspaceProtocol.validateRequest("publish", request, clientVersion)
                hex(request, "mutation_id", 32)
                content(value.getJSONObject("content"), true)
                if (request.opt("body") != legacyBody(value.getJSONObject("content"))) invalid()
            }
            "content_receipt_v1" -> { exact(value, "mutation_id", "request_fingerprint"); hex(value, "mutation_id", 32); hex(value, "request_fingerprint", 64) }
            "content_ai_publish_v1" -> {
                WorkspaceOriginProtocol.validateRequest("ai_publish", value)
                val output = value.getJSONObject("output")
                exact(output, "version", "content")
                if (integer(output, "version") != 1L || WorkspaceProtocol.canonical(output).toByteArray(Charsets.UTF_8).size > 160_000) invalid()
                content(output.getJSONObject("content"))
            }
            else -> invalid()
        }
    }
    fun result(operation: String, request: JSONObject, value: JSONObject, clientVersion: String) {
        when (operation) {
            "content_capabilities" -> capabilities(value)
            "content_ai_publish_v1" -> WorkspaceOriginProtocol.validateResult("ai_publish", request, value)
            "content_event_source_v1" -> {
                exact(value, "version", "source", "content")
                if (integer(value, "version") != 1L) invalid()
                WorkspaceOriginProtocol.validateResult("event_source", request, value.getJSONObject("source"))
                content(value.getJSONObject("content"), true)
                if (value.getJSONObject("source").getJSONObject("event").opt("text") != legacyBody(value.getJSONObject("content"))) invalid()
            }
            "content_publish_v1", "content_receipt_v1" -> {
                val published = value.opt("status") == "published"
                if (published) exact(value, "version", "status", "mutation_id", "request_fingerprint", "message")
                else { exact(value, "version", "status", "mutation_id", "request_fingerprint"); if (value.opt("status") != "not_found") invalid() }
                val original = if (operation == "content_publish_v1") request.getJSONObject("request") else request
                val fingerprint = if (operation == "content_publish_v1") workspaceHash(WorkspaceProtocol.canonical(request)) else request.getString("request_fingerprint")
                if (integer(value, "version") != 1L || value.opt("mutation_id") != original.opt("mutation_id") ||
                    value.opt("request_fingerprint") != fingerprint) invalid()
                if (published) {
                    val message = WorkspaceMessage.fromContent(value.getJSONObject("message"))
                    WorkspaceProtocol.validateResult(if (operation == "content_publish_v1") "publish" else "receipt", original,
                        JSONObject().put("status", "published").put("mutation_id", value.get("mutation_id"))
                            .put("message", value.getJSONObject("message").getJSONObject("message")), clientVersion)
                    if (message.mutationId != original.opt("mutation_id") || message.author.kind != "human") invalid()
                    if (operation == "content_publish_v1" && (message.conversationId != original.opt("conversation_id") ||
                        message.body != original.opt("body") || message.content?.json != WorkspaceProtocol.canonical(request.getJSONObject("content")))) invalid()
                }
            }
            "content_history_v1" -> {
                exact(value, "version", "messages", "next_cursor")
                if (integer(value, "version") != 1L) invalid()
                val messages = value.optJSONArray("messages") ?: invalid()
                if (messages.length() > integer(request, "limit")) invalid()
                val legacy = JSONArray()
                for (index in 0 until messages.length()) {
                    val row = messages.optJSONObject(index) ?: invalid(); exact(row, "message", "content")
                    val message = row.optJSONObject("message") ?: invalid()
                    val content = row.optJSONObject("content") ?: invalid(); WorkspaceContentProtocol.content(content, true)
                    if (message.opt("body") != legacyBody(content)) invalid()
                    legacy.put(message)
                }
                WorkspaceProtocol.validateResult("history", request,
                    JSONObject().put("messages", legacy).put("next_cursor", value.get("next_cursor")), clientVersion)
            }
            else -> invalid()
        }
    }
}

internal enum class WorkspaceDeliveryState(val wire: String) {
    DELIVERED("delivered"), FAILED("failed"), UNKNOWN("publication_uncertain")
}

internal data class WorkspaceResponsePart(val responseId: String, val ordinal: Long, val count: Long,
    val state: WorkspaceDeliveryState?, val errorCode: String?) {
    fun json(): JSONObject = JSONObject().put("response_id", responseId)
        .put("response_ordinal", ordinal).put("response_segment_count", count).also { part ->
            state?.let { part.put("response_delivery_status", it.wire) }
            errorCode?.let { part.put("response_error_code", it) }
        }

    companion object {
        fun read(value: JSONObject?): WorkspaceResponsePart? {
            value ?: return null
            val id = (value.opt("response_id") as? String)?.takeIf { it.length in 1..256 } ?: return null
            fun integer(key: String): Long? = when (val number = value.opt(key)) {
                is Int -> number.toLong()
                is Long -> number
                else -> null
            }
            val ordinal = integer("response_ordinal") ?: return null
            val count = integer("response_segment_count") ?: return null
            if (ordinal !in 0 until count || count > 9_007_199_254_740_991L) return null
            val state = if (!value.has("response_delivery_status")) null
                else WorkspaceDeliveryState.entries.singleOrNull { it.wire == value.opt("response_delivery_status") } ?: return null
            val errorCode = if (value.isNull("response_error_code")) null else value.opt("response_error_code") as? String ?: return null
            return WorkspaceResponsePart(id, ordinal, count, state, errorCode)
        }
    }
}

internal data class WorkspaceResponseEvidence(val contentComplete: Boolean, val delivery: WorkspaceDeliveryState)

internal fun workspaceResponseEvidence(parts: List<WorkspaceResponsePart>): WorkspaceResponseEvidence {
    val count = parts.firstOrNull()?.count ?: return WorkspaceResponseEvidence(false, WorkspaceDeliveryState.UNKNOWN)
    val complete = parts.size.toLong() == count && parts.all { it.count == count && it.ordinal in 0 until count } &&
        parts.map { it.ordinal }.distinct().size == parts.size
    val delivery = when {
        parts.any { it.state == WorkspaceDeliveryState.UNKNOWN } -> WorkspaceDeliveryState.UNKNOWN
        parts.any { it.state == WorkspaceDeliveryState.FAILED } -> WorkspaceDeliveryState.FAILED
        complete && parts.all { it.state == WorkspaceDeliveryState.DELIVERED } -> WorkspaceDeliveryState.DELIVERED
        else -> WorkspaceDeliveryState.UNKNOWN
    }
    return WorkspaceResponseEvidence(complete, delivery)
}

/** Ordinals are consecutive within the publication, not necessarily within the room. */
internal data class WorkspaceTextGroup<T>(val originalRows: List<T>, val text: String, val continuationIndices: List<Int>)
internal fun <T, K> workspaceCompleteTextGroups(rows: List<T>, key: (T) -> K?, part: (T) -> WorkspaceResponsePart?,
    text: (T) -> String?): Map<Int, WorkspaceTextGroup<T>> =
    rows.indices.filter { part(rows[it]) != null && key(rows[it]) != null }
        .groupBy { key(rows[it]) to requireNotNull(part(rows[it])).responseId }.values.mapNotNull { indices ->
            val originals = indices.map { rows[it] }
            val parts = originals.map { requireNotNull(part(it)) }
            if (workspaceResponseEvidence(parts).delivery != WorkspaceDeliveryState.DELIVERED ||
                parts.withIndex().any { (index, value) -> value.ordinal != index.toLong() }) return@mapNotNull null
            val exact = originals.map { text(it) ?: return@mapNotNull null }
            indices.first() to WorkspaceTextGroup(originals, exact.joinToString(""), indices.drop(1))
        }.toMap()

internal object WorkspacePresentationProtocol {
    const val CAPABILITIES = "presentation_capabilities_v1"
    const val HISTORY = "presentation_history_v1"
    val operations = setOf(CAPABILITIES, HISTORY)
    private val id = Regex("[0-9a-f]{32}")

    fun replyId(message: JSONObject): String? = if (!message.has("reply_to_message_id")) null
        else (message.opt("reply_to_message_id") as? String)?.takeIf(id::matches) ?: WorkspaceProtocol.fail()

    fun capabilities(value: JSONObject) {
        if (value.keys().asSequence().toSet() != setOf("version", "reply_to_message_id", "message_parts") ||
            WorkspaceProtocol.integer(value, "version") != 1L || value.opt("reply_to_message_id") != true ||
            value.opt("message_parts") != true) WorkspaceProtocol.fail()
    }

    fun request(operation: String, value: JSONObject, clientVersion: String) {
        if (clientVersion != WorkspaceOriginProtocol.CLIENT_VERSION) WorkspaceProtocol.fail("operation_unsupported")
        if (operation == CAPABILITIES) {
            if (value.length() != 0) WorkspaceProtocol.fail("request_invalid")
        } else WorkspaceContentProtocol.request("content_history_v1", value, clientVersion)
    }

    fun result(operation: String, request: JSONObject, value: JSONObject, clientVersion: String) {
        if (operation == CAPABILITIES) { capabilities(value); return }
        val keys = value.keys().asSequence().toSet()
        if (keys != setOf("version", "messages", "next_cursor") && keys != setOf("version", "messages", "next_cursor", "message_parts"))
            WorkspaceProtocol.fail()
        if (value.has("message_parts") && value.optJSONObject("message_parts") == null) WorkspaceProtocol.fail()
        WorkspaceContentProtocol.result("content_history_v1", request, JSONObject(value.toString()).apply { remove("message_parts") }, clientVersion)
        val rows = messages(value)
        if (rows.map { it.id }.distinct().size != rows.size) WorkspaceProtocol.fail()
    }

    fun messages(value: JSONObject): List<WorkspaceMessage> {
        val rows = value.getJSONArray("messages")
        val parts = value.optJSONObject("message_parts")
        return (0 until rows.length()).map { index ->
            val row = WorkspaceMessage.fromContent(rows.getJSONObject(index))
            val part = if (row.author.kind == "ai" && id.matches(row.id)) WorkspaceResponsePart.read(parts?.optJSONObject(row.id))
                ?.takeIf { id.matches(it.responseId) && it.count in 2L..40L && it.state == WorkspaceDeliveryState.DELIVERED } else null
            row.copy(responsePart = part)
        }
    }
}
