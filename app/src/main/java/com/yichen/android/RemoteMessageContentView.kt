package com.yichen.android

import android.content.Context
import android.view.View
import android.widget.LinearLayout
import java.io.File
import org.json.JSONObject

internal typealias RemoteMessageMediaLoader = (String, String, (Result<File>) -> Unit) -> Unit
internal typealias RemoteMessageMediaAvailability = (String, String, (Result<Boolean>) -> Unit) -> Unit
internal typealias RemoteMessageSaver = (String, String, String, String, Long, () -> String?, (Result<Unit>) -> Unit) -> Unit

/** Both remote protocols retain their original message+part authority and transfer lane. */
internal class RemoteMessageContentView(context: Context, profile: UiDisplayProfile,
    messageId: String, content: JSONObject, textView: (String) -> View,
    currentScope: () -> String?, presentationVisible: () -> Boolean,
    loadMedia: RemoteMessageMediaLoader?, saveMedia: RemoteMessageSaver? = null,
    fileAttachments: List<JSONObject>? = null, mediaAvailable: RemoteMessageMediaAvailability? = null) : LinearLayout(context) {
    private val media = mutableListOf<ChatMediaContentView>()
    init {
        orientation = VERTICAL; tag = "remote:content:$messageId"
        val items = mutableListOf<ChatMediaItem>()
        fun flush() {
            if (items.isEmpty()) return
            val batch = items.toList(); items.clear()
            addView(ChatMediaContentView(context, profile, batch, currentScope, presentationVisible).also(media::add),
                LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        }
        fun item(partId: String, name: String, mime: String, size: Long, compact: Boolean, automatic: Boolean): ChatMediaItem {
            val descriptor = ChatMediaDescriptor(partId, name, mime, size, compact, automatic)
            return ChatMediaItem(descriptor,
                read = loadMedia?.let { loader -> { complete ->
                    loader(messageId, partId) { result -> complete(result.map { ChatMediaPayload(mime, file = it) }) }
                } },
                save = saveMedia?.let { saver -> {
                    val source = currentScope()
                    saver(messageId, partId, name, mime, size, currentScope) { result ->
                    if (source != null && currentScope() == source) android.widget.Toast.makeText(context,
                        if (result.isSuccess) "已保存" else if (result.exceptionOrNull()?.message?.contains("cancelled") == true) "已取消"
                        else "保存未完成，请检查所选位置与来源连接", android.widget.Toast.LENGTH_LONG).show()
                } } },
                availability = mediaAvailable?.let { available -> { complete ->
                    available(messageId, partId) { result -> complete(result.map { ChatMediaAvailability(it) }) }
                } },
                openInSystem = loadMedia?.let { loader -> { pending, complete ->
                    val scope = currentScope()
                    if (scope == null || !pending()) complete(Result.failure(IllegalStateException("mobile.chat_media.scope_changed")))
                    else loader(messageId, partId) { result -> complete(result.mapCatching { file ->
                        check(pending() && currentScope() == scope) { "mobile.chat_media.scope_changed" }
                        ChatMediaOpenSource.file(file, size, current = { currentScope() == scope })
                    }) }
                } })
        }
        if (fileAttachments != null) {
            for (file in fileAttachments) {
                val ref = file.getJSONObject("file_ref")
                val mime = ref.getString("mime_type")
                val size = ref.getLong("byte_length")
                // This user-requested display consumer retains the original file transfer authority.
                // Only bounded, supported images may read automatically while visible.
                val preview = size in 1..ChatMediaDecoder.MAX_BYTES &&
                    ChatMediaDecoder.supportsImage(ChatMediaMime.preview(mime, file.getString("display_name")))
                items.add(item("file:${ref.getString("file_id")}", file.getString("display_name"),
                    mime, size, false, preview))
            }
        } else {
            val parts = runCatching { OrderedConversationParts.from(content) }.getOrNull()
            if (parts == null) addView(textView(context.getString(R.string.ui_meme_remote_content_unavailable)))
            else for (part in parts) when (part) {
                is OrderedConversationPart.Text -> { flush(); addView(textView(part.text).apply { tag = "remote:text:${part.partId}" }) }
                is OrderedConversationPart.Image -> items.add(item(part.partId, part.displayName, part.mimeType,
                    part.byteLength, part.automatic, true))
            }
        }
        flush()
    }
    fun syncVisibility() { media.forEach { it.syncVisibility() } }
    fun release() { media.forEach { it.release() } }
}
