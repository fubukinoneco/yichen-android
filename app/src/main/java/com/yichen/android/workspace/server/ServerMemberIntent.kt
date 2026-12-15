package com.yichen.android.workspace.server

import org.json.JSONArray
import org.json.JSONObject
import java.security.SecureRandom
import com.yichen.android.workspace.WorkspaceContent
import com.yichen.android.workspace.WorkspacePreparedMedia
import com.yichen.android.workspace.WorkspaceProtocol
import com.yichen.android.workspace.WorkspaceFiles
import com.yichen.android.workspace.RemoteMediaPayloadCache

internal enum class ServerSendState { ATTEMPTING, CONFIRMED, NO_EFFECT, UNKNOWN }

internal data class ServerSendIntent(val source: ServerMemberSource, val mutationId: String,
    val target: ServerMessageTarget, val body: String, val replyToMessageId: String?, val state: ServerSendState,
    val error: String? = null, val messageId: String? = null, val threadId: String? = null,
    val content: WorkspaceContent? = null, val mediaSources: List<WorkspacePreparedMedia> = emptyList(), val requestFingerprint: String? = null,
    val files: WorkspaceFiles? = null, val fileText: String? = null,
    val payloadCachePending: Boolean = false, val payloadUploadPhase: String? = null, val replyThreadId: String? = null) {
    fun request() = ServerMemberRequest.Send(mutationId, target, body, replyToMessageId)
    fun contentRequest() = ServerMemberRequest.ContentSend(request(), content ?: serverInvalid())
    fun fileRequest() = ServerMemberRequest.FileSend(mutationId, target, fileText ?: serverInvalid(), files ?: serverInvalid(), replyToMessageId)
}

/** Local durability only. Implementations must atomically replace, not append or enqueue work. */
internal interface ServerIntentPersistence {
    fun load(): String?
    fun save(value: String)
}

/** A manual intent ledger, never an executor, retry queue, receipt resolver or Personal journal. */
internal class ServerMemberIntentLane(private val persistence: ServerIntentPersistence,
    private val newId: () -> String = ::newServerMutationId) {
    private var loaded = false
    private var intents = emptyList<ServerSendIntent>()

    @Synchronized fun snapshot(source: ServerMemberSource): List<ServerSendIntent> {
        ensureLoaded(durable = false)
        return intents.filter { it.source == source }
    }

    @Synchronized fun begin(source: ServerMemberSource, target: ServerMessageTarget, body: String,
        replyToMessageId: String? = null, content: WorkspaceContent? = null, media: List<WorkspacePreparedMedia> = emptyList(),
        files: WorkspaceFiles? = null, fileText: String? = null, replyThreadId: String? = null,
        beforePersist: ((ServerSendIntent) -> Unit)? = null): ServerSendIntent {
        ensureLoaded()
        if (intents.count { it.payloadCachePending || it.state == ServerSendState.ATTEMPTING || it.state == ServerSendState.UNKNOWN } >= 256)
            serverInvalid("server_member.intent_capacity")
        validateSource(source)
        val id = serverHex(newId())
        if (intents.any { it.mutationId == id }) serverInvalid("server_member.mutation_collision")
        val original = ServerSendIntent(source, id, target, body, replyToMessageId, ServerSendState.ATTEMPTING,
            content = content, mediaSources = media, files = files, fileText = fileText,
            payloadCachePending = beforePersist != null && (files != null || content != null),
            payloadUploadPhase = if (beforePersist != null && (files != null || content != null)) RemoteMediaPayloadCache.NOT_STARTED else null,
            replyThreadId = replyThreadId)
        val intent = when { files != null -> original.copy(requestFingerprint = original.fileRequest().fingerprint(source))
            content != null -> original.copy(requestFingerprint = original.contentRequest().fingerprint(source)); else -> original }
        intent.request()
        validateMedia(intent)
        beforePersist?.invoke(intent)
        commit(intents + intent)
        return intent
    }

    @Synchronized fun confirmed(intent: ServerSendIntent, result: ServerMessageSendResult): ServerSendIntent {
        val previous = currentAttempt(intent)
        if (result.message.authorMemberId != intent.source.memberId || result.message.bodyText != intent.body ||
            result.message.replyToMessageId != intent.replyToMessageId || result.message.threadId != result.thread.threadId ||
            (intent.replyThreadId != null && result.thread.threadId != intent.replyThreadId) ||
            result.message.content != intent.content || result.message.files != intent.files)
            serverInvalid("server_member.intent_result_invalid")
        val next = previous.copy(state = ServerSendState.CONFIRMED, messageId = result.message.messageId,
            threadId = result.thread.threadId)
        replace(next)
        return next
    }

    @Synchronized fun failed(intent: ServerSendIntent, failure: Throwable): ServerSendIntent {
        val previous = currentAttempt(intent)
        val known = failure as? ServerMemberException
        val code = known?.code?.takeIf { it.matches(Regex("[a-z][a-z0-9_.-]{1,160}")) }
            ?: "server_member.send_unknown"
        val next = previous.copy(state = if (known != null && !known.outcomeUnknown)
            ServerSendState.NO_EFFECT else ServerSendState.UNKNOWN, error = code)
        replace(next)
        return next
    }

    @Synchronized fun resolved(intent: ServerSendIntent, result: ServerMessageSendResult): ServerSendIntent {
        ensureLoaded()
        val previous = intents.singleOrNull { it.mutationId == intent.mutationId && it.source == intent.source }
            ?: serverInvalid("server_member.intent_missing")
        if (previous != intent || previous.state != ServerSendState.UNKNOWN) serverInvalid("server_member.intent_frozen")
        if (result.message.authorMemberId != intent.source.memberId || result.message.bodyText != intent.body ||
            result.message.replyToMessageId != intent.replyToMessageId || result.message.threadId != result.thread.threadId ||
            (intent.replyThreadId != null && result.thread.threadId != intent.replyThreadId) ||
            result.message.content != intent.content || result.message.files != intent.files)
            serverInvalid("server_member.intent_result_invalid")
        val next = previous.copy(state = ServerSendState.CONFIRMED, error = null,
            messageId = result.message.messageId, threadId = result.thread.threadId)
        replace(next)
        return next
    }
    @Synchronized fun payloadPhase(intent: ServerSendIntent, phase: String): ServerSendIntent {
        val previous = currentAttempt(intent)
        require(previous.payloadCachePending && phase in setOf(RemoteMediaPayloadCache.UPLOADING, RemoteMediaPayloadCache.UPLOADED))
        require(phase == RemoteMediaPayloadCache.UPLOADING && previous.payloadUploadPhase == RemoteMediaPayloadCache.NOT_STARTED ||
            phase == RemoteMediaPayloadCache.UPLOADED && previous.payloadUploadPhase == RemoteMediaPayloadCache.UPLOADING)
        return previous.copy(payloadUploadPhase = phase).also(::replace)
    }
    /** A new disk read is required after an atomic replacement may have succeeded before an exception. */
    @Synchronized fun payloadSnapshot(source: ServerMemberSource): List<ServerSendIntent> {
        ensureLoaded(durable = false)
        val raw = ServerMemberDiagnostics.stage("persistence") { persistence.load() }
        return (if (raw == null) emptyList() else decode(raw)).filter { it.source == source }
    }
    @Synchronized fun payloadAcknowledged(source: ServerMemberSource, mutation: String, fingerprint: String) {
        ensureLoaded()
        val raw = ServerMemberDiagnostics.stage("persistence") { persistence.load() }
        val fresh = if (raw == null) emptyList() else decode(raw)
        val row = fresh.singleOrNull { it.source == source && it.mutationId == mutation } ?: return
        require(row.requestFingerprint == fingerprint)
        if (!row.payloadCachePending || row.state !in setOf(ServerSendState.CONFIRMED, ServerSendState.NO_EFFECT)) return
        require(row.state == ServerSendState.CONFIRMED || row.payloadUploadPhase in setOf(RemoteMediaPayloadCache.NOT_STARTED, RemoteMediaPayloadCache.UPLOADED))
        val rebased = fresh.map { value ->
            val conservative = intents.singleOrNull { it.source == value.source && it.mutationId == value.mutationId }
            if (value.mutationId == row.mutationId && value.source == row.source) value.copy(payloadCachePending = false)
            else if (value.state == ServerSendState.ATTEMPTING && conservative?.state == ServerSendState.UNKNOWN)
                value.copy(state = conservative.state, error = conservative.error) else value
        }
        commit(rebased)
    }

    private fun currentAttempt(intent: ServerSendIntent): ServerSendIntent {
        ensureLoaded()
        val previous = intents.singleOrNull { it.mutationId == intent.mutationId } ?: serverInvalid("server_member.intent_missing")
        if (previous != intent || previous.state != ServerSendState.ATTEMPTING)
            serverInvalid("server_member.intent_frozen")
        return previous
    }
    private fun replace(value: ServerSendIntent) = commit(intents.map { if (it.mutationId == value.mutationId) value else it })
    private fun commit(next: List<ServerSendIntent>) {
        val retained = compact(next)
        try {
            ServerMemberDiagnostics.stage("persistence") { persistence.save(encode(retained)) }
        } catch (failure: Exception) {
            // The disk still has ATTEMPTING. Expose the same uncertainty now,
            // rather than making receipt reconciliation require an App restart.
            intents = intents.map { previous ->
                if (previous.state == ServerSendState.ATTEMPTING && next.any { it.mutationId == previous.mutationId && it != previous })
                    previous.copy(state = ServerSendState.UNKNOWN, error = "server_member.intent_persistence_unknown")
                else previous
            }
            loaded = false
            throw failure
        }
        intents = retained
    }
    private fun ensureLoaded(durable: Boolean = true) {
        if (loaded) return
        val raw = ServerMemberDiagnostics.stage("persistence") { persistence.load() }
        val restored = if (raw == null) emptyList() else decode(raw)
        // A process exit never proves that an in-flight write had no effect.
        val live = intents.filter { it.state == ServerSendState.ATTEMPTING }.map { it.source to it.mutationId }.toSet()
        val settled = compact(restored.map { if (it.state == ServerSendState.ATTEMPTING && (it.source to it.mutationId) !in live)
            it.copy(state = ServerSendState.UNKNOWN, error = "server_member.process_interrupted") else it })
        if (settled != restored) try { persistence.save(encode(settled)) } catch (failure: Exception) {
            intents = settled
            if (durable) throw failure
            return
        }
        intents = settled
        loaded = true
    }

    companion object {
        private fun compact(values: List<ServerSendIntent>): List<ServerSendIntent> {
            val terminalIds = values.filter { !it.payloadCachePending && (it.state == ServerSendState.CONFIRMED || it.state == ServerSendState.NO_EFFECT) }
                .takeLast(32).map { it.mutationId }.toSet()
            return values.filter { it.payloadCachePending || it.state == ServerSendState.ATTEMPTING || it.state == ServerSendState.UNKNOWN || it.mutationId in terminalIds }
        }
        private fun validateSource(value: ServerMemberSource) {
            serverHex(value.serverId); serverHex(value.workspaceId); serverHex(value.memberId)
            serverHex(value.personId, 64); serverHex(value.deviceId)
        }
        private fun validateMedia(value: ServerSendIntent) {
            value.replyThreadId?.let { thread ->
                serverHex(thread)
                if (value.replyToMessageId == null || value.threadId != null && value.threadId != thread ||
                    value.target is ServerMessageTarget.Group && value.target.threadId != thread ||
                    value.target is ServerMessageTarget.DirectThread && value.target.threadId != thread) serverInvalid()
            }
            val content = value.content
            if (value.files != null) {
                if (content != null || value.mediaSources.isNotEmpty() || value.fileText == null ||
                    value.body != value.files.legacyBody(value.fileText) || value.requestFingerprint != value.fileRequest().fingerprint(value.source)) serverInvalid()
            } else if (content == null) {
                if (value.mediaSources.isNotEmpty() || value.requestFingerprint != null) serverInvalid()
            } else {
                val attachments = (0 until content.parts.length()).map { content.parts.getJSONObject(it) }
                    .filter { it.getString("kind") == "attachment" }.map { it.getJSONObject("attachment") }
                if (value.requestFingerprint != value.contentRequest().fingerprint(value.source) ||
                    value.mediaSources.map { WorkspaceProtocol.canonical(it.attachment) } !=
                    attachments.map { WorkspaceProtocol.canonical(it) }) serverInvalid()
            }
            if (value.payloadUploadPhase != null && value.payloadUploadPhase !in setOf(RemoteMediaPayloadCache.NOT_STARTED, RemoteMediaPayloadCache.UPLOADING, RemoteMediaPayloadCache.UPLOADED)) serverInvalid()
            if (value.payloadCachePending && (value.payloadUploadPhase == null || value.files == null && value.content == null)) serverInvalid()
        }
        private fun encode(values: List<ServerSendIntent>): String = JSONObject().put("schema_version", 1)
            .put("intents", JSONArray().also { rows -> values.forEach { value ->
                val source = value.source
                rows.put(JSONObject().put("server_id", source.serverId).put("workspace_id", source.workspaceId)
                    .put("member_id", source.memberId).put("person_id", source.personId).put("device_id", source.deviceId)
                    .put("request", value.request().arguments()).put("state", value.state.name)
                    .put("error", value.error ?: JSONObject.NULL).put("message_id", value.messageId ?: JSONObject.NULL)
                    .put("thread_id", value.threadId ?: JSONObject.NULL))
                value.content?.let { content -> rows.getJSONObject(rows.length() - 1).put("content", content.value())
                    .put("media_sources", JSONArray(value.mediaSources.map { it.value() })).put("request_fingerprint", value.requestFingerprint) }
                value.files?.let { files -> rows.getJSONObject(rows.length() - 1).put("files", files.value())
                    .put("file_text", value.fileText).put("request_fingerprint", value.requestFingerprint) }
                value.payloadUploadPhase?.let { phase -> rows.getJSONObject(rows.length() - 1).put("payload_cache_pending", value.payloadCachePending).put("payload_upload_phase", phase) }
                value.replyThreadId?.let { rows.getJSONObject(rows.length() - 1).put("reply_thread_id", it) }
            } }).toString()

        private fun decode(raw: String): List<ServerSendIntent> {
            if (raw.toByteArray(Charsets.UTF_8).size > 5 * 1024 * 1024) serverInvalid("server_member.intent_store_invalid")
            val root = JSONObject(raw)
            ServerMemberProtocol.keys(root, setOf("schema_version", "intents"))
            if (ServerMemberProtocol.number(root, "schema_version") != 1L) serverInvalid()
            val rows = root.getJSONArray("intents")
            if (rows.length() > 288) serverInvalid()
            val values = (0 until rows.length()).map { index ->
                val row = rows.getJSONObject(index)
                ServerMemberProtocol.keys(row, setOf("server_id", "workspace_id", "member_id", "person_id", "device_id",
                    "request", "state", "error", "message_id", "thread_id"), setOf("content", "media_sources", "request_fingerprint", "files", "file_text", "payload_cache_pending", "payload_upload_phase", "reply_thread_id"))
                val source = ServerMemberSource(ServerMemberProtocol.hex(row, "server_id"),
                    ServerMemberProtocol.hex(row, "workspace_id"), ServerMemberProtocol.hex(row, "member_id"),
                    ServerMemberProtocol.hex(row, "person_id", 64), ServerMemberProtocol.hex(row, "device_id"))
                val request = row.getJSONObject("request")
                ServerMemberProtocol.keys(request, setOf("mutation_id", "target", "reply_to_message_id", "body_text"))
                val targetJson = request.getJSONObject("target")
                val target = when (targetJson.getString("kind")) {
                    "public_room" -> { ServerMemberProtocol.keys(targetJson, setOf("kind")); ServerMessageTarget.PublicRoom }
                    "direct_member" -> { ServerMemberProtocol.keys(targetJson, setOf("kind", "member_id"))
                        ServerMessageTarget.DirectMember(ServerMemberProtocol.hex(targetJson, "member_id")) }
                    "direct_thread" -> { ServerMemberProtocol.keys(targetJson, setOf("kind", "thread_id"))
                        ServerMessageTarget.DirectThread(ServerMemberProtocol.hex(targetJson, "thread_id")) }
                    "group" -> { ServerMemberProtocol.keys(targetJson, setOf("kind", "thread_id"))
                        ServerMessageTarget.Group(ServerMemberProtocol.hex(targetJson, "thread_id")) }
                    else -> serverInvalid()
                }
                val value = ServerSendIntent(source, ServerMemberProtocol.hex(request, "mutation_id"), target,
                    request.getString("body_text"), ServerMemberProtocol.nullableHex(request, "reply_to_message_id"),
                    ServerSendState.valueOf(row.getString("state")), ServerMemberProtocol.nullableText(row, "error", 162),
                    ServerMemberProtocol.nullableHex(row, "message_id"), ServerMemberProtocol.nullableHex(row, "thread_id"),
                    row.optJSONObject("content")?.let { WorkspaceContent.from(it) }, row.optJSONArray("media_sources")?.let { sources ->
                        if (sources.length() !in 1..4) serverInvalid()
                        (0 until sources.length()).map { WorkspacePreparedMedia.from(sources.getJSONObject(it)) }
                    } ?: emptyList(), if (row.has("request_fingerprint")) ServerMemberProtocol.hex(row, "request_fingerprint", 64) else null,
                    row.optJSONArray("files")?.let { WorkspaceFiles.from(it) }, if (row.has("file_text")) row.getString("file_text") else null,
                    if (row.has("payload_cache_pending")) (row.get("payload_cache_pending") as? Boolean ?: serverInvalid()) else false,
                    if (row.has("payload_upload_phase")) row.getString("payload_upload_phase") else null,
                    ServerMemberProtocol.nullableHex(row, "reply_thread_id"))
                value.request()
                validateMedia(value)
                if ((value.state == ServerSendState.CONFIRMED) != (value.messageId != null && value.threadId != null) ||
                    (value.messageId == null) != (value.threadId == null)) serverInvalid()
                value
            }
            if (values.map { it.mutationId }.distinct().size != values.size) serverInvalid()
            if (values.count { it.payloadCachePending || it.state == ServerSendState.ATTEMPTING || it.state == ServerSendState.UNKNOWN } > 256) serverInvalid()
            return values
        }
    }
}

internal fun newServerMutationId(): String {
    val bytes = ByteArray(16)
    val random = SecureRandom()
    do { random.nextBytes(bytes) } while (bytes.all { it == 0.toByte() })
    return bytes.joinToString("") { "%02x".format(it.toInt() and 255) }
}
