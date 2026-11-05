package com.yichen.android

import org.json.JSONObject

/** Presentation-only projection of a validated ordered message, with no storage locator. */
internal sealed interface OrderedConversationPart {
    val partId: String
    data class Text(override val partId: String, val text: String) : OrderedConversationPart
    data class Image(override val partId: String, val displayName: String, val mimeType: String,
        val width: Int, val height: Int, val byteLength: Long = 0, val automatic: Boolean = false) : OrderedConversationPart
}

internal object OrderedConversationParts {
    fun from(content: JSONObject): List<OrderedConversationPart> {
        val parts = content.getJSONArray("parts")
        val ids = HashSet<String>()
        return (0 until parts.length()).map { index ->
            val part = parts.getJSONObject(index)
            val id = part.getString("part_id")
            require(id.isNotBlank() && ids.add(id)) { "workspace.media_content_invalid" }
            when (part.getString("kind")) {
                "text" -> OrderedConversationPart.Text(id, part.getString("text"))
                "attachment" -> {
                    val attachment = part.getJSONObject("attachment")
                    val ref = attachment.getJSONObject("media_ref")
                    OrderedConversationPart.Image(id, attachment.getString("display_name"), ref.getString("mime_type"),
                        ref.getInt("width"), ref.getInt("height"), ref.getLong("byte_length"),
                        attachment.getJSONObject("metadata").let { it.has("meme") || it.has("sticker") })
                }
                else -> error("workspace.media_content_invalid")
            }
        }
    }
}
