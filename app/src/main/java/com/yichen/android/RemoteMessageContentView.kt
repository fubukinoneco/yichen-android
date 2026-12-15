package com.yichen.android

import android.content.Context
import android.view.View
import android.widget.LinearLayout
import android.widget.Toast
import com.yichen.android.workspace.WorkspaceException
import java.io.File
import org.json.JSONObject

internal typealias RemoteMessageMediaLoader = (String, String, (Result<File>) -> Unit) -> Unit
internal typealias RemoteMessageMediaAvailability = (String, String, (Result<Boolean>) -> Unit) -> Unit
internal typealias RemoteMessageSaver = (String, String, String, String, Long, () -> String?, (Result<Unit>) -> Unit) -> Unit

internal fun remoteMediaSaveNotice(result: Result<Unit>): Int {
    val failure = result.exceptionOrNull() ?: return R.string.ui_response_attachment_saved
    return when ((failure as? WorkspaceException)?.code) {
        "mobile.remote_file.cancelled" -> R.string.ui_chat_media_save_cancelled
        "mobile.remote_file.busy" -> R.string.ui_response_attachment_busy
        "mobile.remote_file.partial" -> R.string.ui_response_attachment_partial
        else -> R.string.ui_chat_media_save_failed
    }
}

/** Both remote protocols retain their original message+part authority and transfer lane. */
internal class RemoteMessageContentView(context: Context, profile: UiDisplayProfile,
    messageId: String, content: JSONObject, textView: (String) -> View,
    currentScope: () -> String?, presentationVisible: () -> Boolean,
    loadMedia: RemoteMessageMediaLoader?, saveMedia: RemoteMessageSaver? = null,
    fileAttachments: List<JSONObject>? = null, mediaAvailable: RemoteMessageMediaAvailability? = null,
    completeText: String? = null, allowSafeStatic: Boolean = false,
    appearance: ChatAppearanceValues? = null) : LinearLayout(context) {
    companion object {
        /** Remote content never receives local delivery, link or program callbacks. */
        fun shared(context: Context, profile: UiDisplayProfile, appearance: ChatAppearanceValues,
                   source: String, allowSafeStatic: Boolean): View {
            val ink = appearance.textColor()
            val size = appearance.textSize(profile.font(16))
            return if (!allowSafeStatic && source.contains("```yc1")) android.widget.TextView(context).apply {
                text = source
                setTextColor(ink)
                textSize = size
                typeface = android.graphics.Typeface.create(android.graphics.Typeface.SANS_SERIF, appearance.fontWeight, false)
                setTextIsSelectable(true)
            } else LocalReplyBody(context).apply {
                renderShared(source, ink, size, appearance.fontWeight)
            }
        }
    }
    private val media = mutableListOf<ChatMediaContentView>()
    init {
        orientation = VERTICAL; tag = "remote:content:$messageId"
        val items = mutableListOf<ChatMediaItem>()
        fun flush() {
            if (items.isEmpty()) return
            val batch = items.toList(); items.clear()
            addView(ChatMediaContentView(context, profile, batch, currentScope, presentationVisible,
                preflightRemotePreview = true).also(media::add),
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
                        if (source != null && currentScope() == source)
                            Toast.makeText(context, remoteMediaSaveNotice(result), Toast.LENGTH_LONG).show()
                    }
                } },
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
        fun body(value: String) = if (appearance == null) textView(value)
            else shared(context, profile, appearance, value, allowSafeStatic)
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
            else if (completeText != null && parts.all { it is OrderedConversationPart.Text }) {
                if (completeText.isNotEmpty()) addView(body(completeText))
            } else for (part in OrderedConversationParts.mergeAdjacentText(parts)) when (part) {
                is OrderedConversationPart.Text -> { flush(); addView(body(part.text).apply { tag = "remote:text:${part.partId}" }) }
                is OrderedConversationPart.Image -> items.add(item(part.partId, part.displayName, part.mimeType,
                    part.byteLength, part.automatic, true))
            }
        }
        flush()
    }
    fun syncVisibility() { media.forEach { it.syncVisibility() } }
    fun release() { media.forEach { it.release() } }
}
