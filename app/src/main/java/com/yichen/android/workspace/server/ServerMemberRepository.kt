package com.yichen.android.workspace.server

import org.json.JSONObject
import org.json.JSONArray
import com.yichen.android.workspace.WorkspaceContentProtocol
import com.yichen.android.workspace.WorkspaceContent
import com.yichen.android.workspace.WorkspaceProtocol
import com.yichen.android.workspace.workspaceHash
import com.yichen.android.workspace.WorkspaceStore
import com.yichen.android.workspace.WorkspaceFiles
import com.yichen.android.workspace.WorkspaceFilesProtocol
import com.yichen.android.workspace.workspaceBoundHistory
import com.yichen.android.workspace.workspaceMergeHistory
import com.yichen.android.workspace.OnlineSession
import com.yichen.android.workspace.OnlineSessionMutation
import com.yichen.android.workspace.OnlineSessionPage
import com.yichen.android.workspace.OnlineSessionProtocol

/** The only conversation operations accepted by the Android-owned native port. */
internal sealed class ServerMemberRequest(val action: ServerMemberAction) {
    class SessionList(cursor: String?) : ServerMemberRequest(ServerMemberAction.SESSION_LIST) {
        private val payload = OnlineSessionProtocol.list(cursor).toString()
        override fun arguments() = JSONObject(payload)
    }
    class SessionMutation(val mutation: OnlineSessionMutation) : ServerMemberRequest(when (mutation.operation) {
        "session_create" -> ServerMemberAction.SESSION_CREATE
        "session_rename" -> ServerMemberAction.SESSION_RENAME
        "session_close" -> ServerMemberAction.SESSION_CLOSE
        else -> serverInvalid()
    }) {
        override val mutationId = ServerMemberProtocol.hex(mutation.request(), "mutation_id")
        override fun arguments() = mutation.request()
    }
    abstract fun arguments(): JSONObject
    open val mutationId: String? = null

    class ContentCapabilities : ServerMemberRequest(ServerMemberAction.CONTENT_CAPABILITIES) {
        override fun arguments() = JSONObject()
    }
    class ContentMessages(val threadId: String, val before: Long? = null, val limit: Int = 50) : ServerMemberRequest(ServerMemberAction.CONTENT_MESSAGES) {
        init { serverHex(threadId); require(before == null || before > 0); pageLimit(limit, 100) }
        override fun arguments() = JSONObject().put("thread_id", threadId)
            .put("before_thread_sequence", before ?: JSONObject.NULL).put("limit", limit)
    }
    class ContentPrepare(override val mutationId: String, val target: ServerMessageTarget) : ServerMemberRequest(ServerMemberAction.CONTENT_PREPARE) {
        init { serverHex(mutationId); target.json() }
        override fun arguments() = JSONObject().put("mutation_id", mutationId).put("target", target.json())
    }
    class ContentSend(val original: Send, val content: WorkspaceContent) : ServerMemberRequest(ServerMemberAction.CONTENT_SEND) {
        override val mutationId get() = original.mutationId
        init { if (WorkspaceContentProtocol.legacyBody(content.value()) != original.body) serverInvalid() }
        override fun arguments() = original.arguments().put("content", content.value())
        fun fingerprint(source: ServerMemberSource) = workspaceHash(WorkspaceProtocol.canonical(JSONObject()
            .put("workspace_id", source.workspaceId).put("content_id", ServerMemberProtocol.CONTENT_ID).put("action", action.wire)
            .put("effect", "mutation").put("idempotency_key", mutationId).put("arguments", arguments())))
    }
    class ContentReceipt(val original: ContentSend) : ServerMemberRequest(ServerMemberAction.CONTENT_RECEIPT) {
        override fun arguments() = original.arguments()
    }
    class FileCapabilities : ServerMemberRequest(ServerMemberAction.FILE_CAPABILITIES) { override fun arguments() = JSONObject() }
    class FilePrepare(val original: FileSend) : ServerMemberRequest(ServerMemberAction.FILE_PREPARE) {
        override val mutationId get() = original.mutationId
        override fun arguments() = JSONObject().put("mutation_id", original.mutationId).put("target", original.target.json())
    }
    class FileSend(override val mutationId: String, val target: ServerMessageTarget, val text: String, val files: WorkspaceFiles,
        val reply: String? = null) : ServerMemberRequest(ServerMemberAction.FILE_SEND) {
        init { serverHex(mutationId); target.json(); ServerMemberProtocol.body(files.legacyBody(text)); reply?.let(::serverHex) }
        override fun arguments() = JSONObject().put("mutation_id", mutationId).put("target", target.json())
            .put("reply_to_message_id", reply ?: JSONObject.NULL).put("text", text).put("files", files.value())
        fun fingerprint(source: ServerMemberSource) = workspaceHash(WorkspaceProtocol.canonical(JSONObject()
            .put("workspace_id", source.workspaceId).put("content_id", ServerMemberProtocol.CONTENT_ID).put("action", action.wire)
            .put("effect", "mutation").put("idempotency_key", mutationId).put("arguments", arguments())))
    }
    class FileReceipt(val original: ServerSendIntent) : ServerMemberRequest(ServerMemberAction.FILE_RECEIPT) {
        override fun arguments() = JSONObject().put("mutation_id", original.mutationId).put("request_fingerprint", original.requestFingerprint)
    }
    class FileMetadata(val conversation: String, val ids: List<String>) : ServerMemberRequest(ServerMemberAction.FILE_METADATA) {
        init { serverHex(conversation); require(ids.size <= 100 && ids.distinct().size == ids.size); ids.forEach(::serverHex) }
        override fun arguments() = JSONObject().put("conversation_id", conversation).put("message_ids", JSONArray(ids))
    }

    class Roster(val after: String? = null, val limit: Int = 100) : ServerMemberRequest(ServerMemberAction.ROSTER) {
        init { after?.let(::serverHex); pageLimit(limit, 100) }
        override fun arguments() = JSONObject().put("after_actor_id", after ?: JSONObject.NULL).put("limit", limit)
    }
    class Live(val threadId: String, val epoch: String) : ServerMemberRequest(ServerMemberAction.LIVE) {
        init { serverHex(threadId); require(epoch.isNotEmpty() && epoch.length <= 128 && epoch.all { it.code in 33..126 }) }
        override fun arguments() = JSONObject().put("thread_id", threadId).put("epoch", epoch)
    }
    class Read(override val mutationId: String, val threadId: String, val sequence: Long) : ServerMemberRequest(ServerMemberAction.READ) {
        init { serverHex(mutationId); serverHex(threadId); require(sequence >= 0) }
        override fun arguments() = JSONObject().put("mutation_id", mutationId).put("thread_id", threadId).put("last_read_thread_sequence", sequence)
    }
    class Presence(override val mutationId: String) : ServerMemberRequest(ServerMemberAction.PRESENCE) {
        init { serverHex(mutationId) }
        override fun arguments() = JSONObject().put("mutation_id", mutationId).put("presence", JSONObject()
            .put("state", "available").put("status_text", "").put("ttl_ms", 60_000).put("pixel_room", JSONObject.NULL))
    }
    class Receipt(val original: Send) : ServerMemberRequest(ServerMemberAction.RECEIPT) {
        override fun arguments() = original.arguments()
    }

    class Directory(val after: String? = null, val limit: Int = 50) : ServerMemberRequest(ServerMemberAction.DIRECTORY) {
        init { after?.let(::serverHex); pageLimit(limit, 100) }
        override fun arguments() = JSONObject().put("after_member_id", after ?: JSONObject.NULL).put("limit", limit)
    }
    class Guests(val after: String? = null, val limit: Int = 32) : ServerMemberRequest(ServerMemberAction.GUEST_AI_DIRECTORY) {
        init { after?.let(::serverHex); pageLimit(limit, 32) }
        override fun arguments() = JSONObject().put("after_actor_id", after ?: JSONObject.NULL).put("limit", limit)
    }
    class Threads(val cursor: ServerThreadCursor? = null, val limit: Int = 32) : ServerMemberRequest(ServerMemberAction.THREADS) {
        init {
            pageLimit(limit, 64)
            cursor?.let {
                serverHex(it.beforeThreadId)
                require(it.snapshotWorkspaceEventSequence >= 0 && it.beforeWorkspaceEventSequence >= 0 &&
                    it.beforeWorkspaceEventSequence <= it.snapshotWorkspaceEventSequence)
            }
        }
        override fun arguments() = JSONObject()
            .put("snapshot_workspace_event_sequence", cursor?.snapshotWorkspaceEventSequence ?: JSONObject.NULL)
            .put("before_workspace_event_sequence", cursor?.beforeWorkspaceEventSequence ?: JSONObject.NULL)
            .put("before_thread_id", cursor?.beforeThreadId ?: JSONObject.NULL).put("limit", limit)
    }
    class Messages(val threadId: String, val before: Long? = null, val limit: Int = 50) : ServerMemberRequest(ServerMemberAction.MESSAGES) {
        init { serverHex(threadId); require(before == null || before > 0); pageLimit(limit, 100) }
        override fun arguments() = JSONObject().put("thread_id", threadId)
            .put("before_thread_sequence", before ?: JSONObject.NULL).put("limit", limit)
    }
    class Members(val threadId: String, val after: String? = null, val limit: Int = 50) : ServerMemberRequest(ServerMemberAction.THREAD_MEMBERS) {
        init { serverHex(threadId); after?.let(::serverHex); pageLimit(limit, 100) }
        override fun arguments() = JSONObject().put("thread_id", threadId)
            .put("after_member_id", after ?: JSONObject.NULL).put("limit", limit)
    }
    class Send(override val mutationId: String, val target: ServerMessageTarget, val body: String,
        val replyToMessageId: String? = null) : ServerMemberRequest(ServerMemberAction.SEND) {
        init { serverHex(mutationId); target.json(); ServerMemberProtocol.body(body); replyToMessageId?.let(::serverHex) }
        override fun arguments() = JSONObject().put("mutation_id", mutationId).put("target", target.json())
            .put("reply_to_message_id", replyToMessageId ?: JSONObject.NULL).put("body_text", body)
    }
    companion object {
        private fun pageLimit(value: Int, maximum: Int) { require(value in 1..maximum) }
    }
}

/** Native-only port; session JSON and UI fields are not authentication authority. */
internal interface ServerMemberPort {
    fun invoke(session: ServerMemberSession, request: ServerMemberRequest): JSONObject
}

internal data class ServerMemberThreadObservation(val page: ServerThreadPage, val authentication: ServerMemberAuthentication?)
internal data class ServerCachedThread(val source: String, val threadId: String, val title: String,
    val kind: ServerThreadKind, val peerId: String?)

internal class ServerMemberRepository(private val port: ServerMemberPort, private val historyStore: WorkspaceStore? = null) {
    @Volatile var historyIdentity: String? = null
    private val historySummaries = java.util.concurrent.ConcurrentHashMap<String, JSONObject>()
    private var contentSession: String? = null
    private var contentSupported: Boolean? = null
    private var filesSession: String? = null
    private var filesSupported: Boolean? = null
    private fun data(session: ServerMemberSession, request: ServerMemberRequest): JSONObject =
        ServerMemberDiagnostics.stage("dto_parse") { ServerMemberProtocol.data(port.invoke(session, request), session, request.action) }

    fun sessions(session: ServerMemberSession, cursor: String?): OnlineSessionPage {
        val request = ServerMemberRequest.SessionList(cursor)
        val data = data(session, request)
        ServerMemberProtocol.keys(data, setOf("result"))
        return OnlineSessionProtocol.page(request.arguments(),
            ServerMemberProtocol.objectAt(data, "result"), "server", session.source.workspaceId)
    }

    fun mutateSession(session: ServerMemberSession, mutation: OnlineSessionMutation): OnlineSession {
        val request = ServerMemberRequest.SessionMutation(mutation)
        OnlineSessionProtocol.request(mutation.operation, request.arguments(), "server", session.source.workspaceId)
        val data = try { data(session, request) } catch (failure: Exception) {
            if (failure is ServerMemberException && failure.code != "remote.capability_response_invalid" &&
                failure.code != "server_member.source_changed") throw failure
            throw ServerMemberException("remote.capability_response_invalid", true, failure)
        }
        return try {
            ServerMemberProtocol.keys(data, setOf("result"))
            OnlineSessionProtocol.receipt(mutation.operation, request.arguments(),
                ServerMemberProtocol.objectAt(data, "result"), "server", session.source.workspaceId)
                .also { if (it.target != mutation.target) serverInvalid("server_member.source_changed") }
        } catch (failure: Exception) { throw ServerMemberException("remote.capability_response_invalid", true, failure) }
    }

    fun roster(session: ServerMemberSession, after: String? = null, limit: Int = 100): ServerRosterPage {
        val request = ServerMemberRequest.Roster(after, limit)
        return ServerMemberProtocol.roster(data(session, request), session, after, request.limit)
    }
    fun rosterKind(session: ServerMemberSession, actorId: String): ServerActorKind {
        val actor = java.math.BigInteger(serverHex(actorId), 16)
        // The roster cursor is exclusive and IDs are fixed-width lowercase hex.
        val before = actor.takeIf { it.signum() > 0 }?.subtract(java.math.BigInteger.ONE)?.toString(16)?.padStart(32, '0')
        return roster(session, before, limit = 1).kinds[actorId] ?: ServerActorKind.UNKNOWN
    }
    fun live(session: ServerMemberSession, threadId: String, epoch: String): String =
        ServerMemberProtocol.live(data(session, ServerMemberRequest.Live(threadId, epoch)), session, threadId)
    fun read(session: ServerMemberSession, threadId: String, sequence: Long, mutationId: String = newServerMutationId()) {
        val result = ServerMemberProtocol.objectAt(data(session, ServerMemberRequest.Read(mutationId, threadId, sequence)), "result")
        ServerMemberProtocol.keys(result, setOf("thread_id", "last_read_thread_sequence"))
        if (ServerMemberProtocol.hex(result, "thread_id") != threadId ||
            ServerMemberProtocol.number(result, "last_read_thread_sequence") < sequence) serverInvalid()
    }
    fun presence(session: ServerMemberSession) {
        val result = ServerMemberProtocol.objectAt(data(session, ServerMemberRequest.Presence(newServerMutationId())), "result")
        ServerMemberProtocol.keys(result, setOf("member_id", "presence"))
        if (ServerMemberProtocol.hex(result, "member_id") != session.source.memberId) serverInvalid()
    }
    fun receipt(session: ServerMemberSession, intent: ServerSendIntent): ServerMessageSendResult? {
        if (session.source != intent.source) serverInvalid("server_member.source_changed")
        if (intent.files != null) {
            val receipt = ServerMemberProtocol.objectAt(data(session, ServerMemberRequest.FileReceipt(intent)), "receipt")
            ServerMemberProtocol.keys(receipt, setOf("version", "mutation_id", "request_fingerprint", "result", "expires_at_unix_ms"))
            if (ServerMemberProtocol.number(receipt, "version") != 1L || receipt.opt("mutation_id") != intent.mutationId ||
                receipt.opt("request_fingerprint") != intent.requestFingerprint) serverInvalid()
            if (receipt.isNull("result")) {
                if (!receipt.isNull("expires_at_unix_ms")) serverInvalid()
                return null
            }
            ServerMemberProtocol.number(receipt, "expires_at_unix_ms", true)
            return fileSent(receipt.getJSONObject("result"), session, intent)
        }
        if (intent.content != null) {
            val receipt = ServerMemberProtocol.objectAt(data(session, ServerMemberRequest.ContentReceipt(intent.contentRequest())), "receipt")
            ServerMemberProtocol.keys(receipt, setOf("version", "mutation_id", "request_fingerprint", "result", "expires_at_unix_ms"))
            if (ServerMemberProtocol.number(receipt, "version") != 1L || receipt.opt("mutation_id") != intent.mutationId ||
                receipt.opt("request_fingerprint") != intent.requestFingerprint) serverInvalid()
            if (receipt.isNull("result")) {
                if (!receipt.isNull("expires_at_unix_ms")) serverInvalid()
                return null
            }
            ServerMemberProtocol.number(receipt, "expires_at_unix_ms", true)
            return ServerMemberProtocol.contentSent(JSONObject().put("result", receipt.getJSONObject("result")), session,
                intent.target, intent.body, intent.replyToMessageId, intent.content)
        }
        val receipt = ServerMemberProtocol.objectAt(data(session, ServerMemberRequest.Receipt(intent.request())), "receipt")
        ServerMemberProtocol.keys(receipt, setOf("mutation_id", "request_fingerprint", "result", "expires_at_unix_ms"))
        if (ServerMemberProtocol.hex(receipt, "mutation_id") != intent.mutationId) serverInvalid()
        ServerMemberProtocol.hex(receipt, "request_fingerprint", 64)
        if (receipt.isNull("result")) {
            if (!receipt.isNull("expires_at_unix_ms")) serverInvalid()
            return null
        }
        ServerMemberProtocol.number(receipt, "expires_at_unix_ms", true)
        return ServerMemberProtocol.sent(JSONObject().put("result", receipt.getJSONObject("result")), session,
            intent.target, intent.body, intent.replyToMessageId)
    }

    fun directory(session: ServerMemberSession, after: String? = null): ServerDirectoryPage {
        val request = ServerMemberRequest.Directory(after)
        return ServerMemberDiagnostics.stage("dto_parse") { ServerMemberProtocol.directory(data(session, request), session, after, request.limit) }
    }
    fun guests(session: ServerMemberSession, after: String? = null): ServerGuestAiPage {
        val request = ServerMemberRequest.Guests(after)
        return ServerMemberDiagnostics.stage("dto_parse") { ServerMemberProtocol.guests(data(session, request), after, request.limit) }
    }
    fun threads(session: ServerMemberSession, cursor: ServerThreadCursor? = null): ServerThreadPage = threadsObserved(session, cursor).page
    fun threadsObserved(session: ServerMemberSession, cursor: ServerThreadCursor? = null): ServerMemberThreadObservation {
        val request = ServerMemberRequest.Threads(cursor)
        val raw = port.invoke(session, request)
        return ServerMemberDiagnostics.stage("dto_parse") {
            val page = ServerMemberProtocol.threads(ServerMemberProtocol.data(raw, session, request.action), cursor, request.limit)
            rememberThreads(session, page.threads)
            ServerMemberThreadObservation(page, ServerMemberProtocol.authentication(raw, session))
        }
    }
    fun messages(session: ServerMemberSession, threadId: String, before: Long? = null,
        displayed: List<ServerMessage> = emptyList()): ServerMessagePage {
        val identity = historyIdentity
        val cached = cachedMessages(historySource(session), threadId, identity)
        val anchor = cached?.messages.orEmpty().associateBy { it.messageId }
        var cursor = before
        val incoming = mutableListOf<ServerMessage>()
        val observed = linkedMapOf<ServerMemberAuthentication?, MutableSet<String>>()
        var page: ServerMessagePage
        var metadataError: String? = null
        var joined = false
        do {
            page = messagePage(session, threadId, cursor)
            metadataError = metadataError ?: page.metadataError
            incoming.addAll(0, page.messages)
            observed.getOrPut(page.observedAuthentication) { mutableSetOf() }
                .addAll(page.messages.map { it.messageId })
            joined = joined || page.messages.any { it.messageId in anchor }
            cursor = page.nextBeforeThreadSequence
        } while (before == null && cursor != null && incoming.size < WorkspaceStore.MAX_HISTORY_MESSAGES &&
            (anchor.isNotEmpty() && !joined || needsGuestResponsePrefix(incoming, anchor)))
        val previous = when {
            before != null -> displayed.ifEmpty { cached?.messages.orEmpty() }
            anchor.isNotEmpty() && !joined -> emptyList()
            else -> cached?.messages.orEmpty()
        }
        require(previous.all { it.threadId == threadId })
        val merged = workspaceMergeHistory(previous, incoming, before != null) { it.messageId }
        val cachedFirst = cached?.messages?.firstOrNull()?.threadSequence
        val keepsCachedPrefix = before == null && joined && cachedFirst != null &&
            incoming.first().threadSequence > cachedFirst
        val next = if (keepsCachedPrefix) cached?.nextBeforeThreadSequence
            ?: cachedFirst?.takeIf { it > 1 && page.nextBeforeThreadSequence != null }
            else page.nextBeforeThreadSequence
        val latestAuthentication = observed.keys.maxByOrNull { it?.generation ?: 0 }
        val observedIds = observed[latestAuthentication].orEmpty()
        val result = boundedPage(page.copy(messages = merged, nextBeforeThreadSequence = next,
            metadataError = metadataError, observedAuthentication = latestAuthentication,
            observedMessageIds = observedIds), before != null)
        if (before == null) cache(session, result, identity)
        return result
    }

    private fun needsGuestResponsePrefix(incoming: List<ServerMessage>, cached: Map<String, ServerMessage>): Boolean {
        // The final publication can stamp earlier, already cached rows. Re-read
        // them using an admitted history cursor, never fetch by response ID.
        val groups = incoming.filter { it.authorRoleId == "guest_framework" && it.responsePart != null }
            .groupBy { it.responseScope to requireNotNull(it.responsePart).responseId }
        return groups.values.any { rows ->
            val first = requireNotNull(rows.first().responsePart)
            first.ordinal > 0 && rows.size.toLong() == first.count - first.ordinal &&
                rows.withIndex().all { (offset, row) ->
                    val part = requireNotNull(row.responsePart)
                    part.count == first.count && part.ordinal == first.ordinal + offset
                } && rows.any { cached[it.messageId]?.responsePart != it.responsePart }
        }
    }

    private fun messagePage(session: ServerMemberSession, threadId: String, before: Long?): ServerMessagePage {
        val content = supportsContent(session)
        val limit = 50
        val request = if (content) ServerMemberRequest.ContentMessages(threadId, before, limit) else ServerMemberRequest.Messages(threadId, before, limit)
        val raw = port.invoke(session, request)
        val page = ServerMemberDiagnostics.stage("dto_parse") {
            val data = ServerMemberProtocol.data(raw, session, request.action)
            val parsed = if (content) ServerMemberProtocol.contentMessages(data, threadId, before, limit)
                else ServerMemberProtocol.messages(data, threadId, before, limit)
            parsed.copy(observedAuthentication = ServerMemberProtocol.authentication(raw, session))
        }
        if (page.messages.isEmpty()) return page
        return runCatching {
            if (!supportsFiles(session)) page else {
                val ids = page.messages.map { it.messageId }
                val metadata = ServerMemberProtocol.objectAt(data(session, ServerMemberRequest.FileMetadata(threadId, ids)), "metadata")
                val files = WorkspaceFilesProtocol.metadata(metadata, threadId, ids.toSet())
                page.copy(messages = page.messages.map { it.copy(files = files[it.messageId]) })
            }
        }.getOrElse { page.copy(metadataError = (it as? ServerMemberException)?.code ?: "server_member.file_metadata_unavailable") }
    }
    private fun historySource(session: ServerMemberSession) = session.source.let {
        "server\u0000${it.serverId}\u0000${it.workspaceId}\u0000${it.memberId}\u0000${it.personId}\u0000${it.deviceId}"
    }
    fun rememberThreads(session: ServerMemberSession, threads: List<ServerThread>) {
        for (thread in threads) historySummaries[historySource(session) + "\u0000" + thread.threadId] = JSONObject()
            .put("title", thread.displayName).put("kind", thread.kind.wire).put("peer_id", thread.peerMemberId ?: JSONObject.NULL)
        while (historySummaries.size > 128) historySummaries.remove(historySummaries.keys.first())
    }
    fun cachedIndex(serverId: String, workspaceId: String): List<ServerCachedThread> {
        val identity = historyIdentity ?: return emptyList()
        val prefix = "server\u0000$serverId\u0000$workspaceId\u0000"
        return historyStore?.historyIndex(identity, prefix).orEmpty().mapNotNull { row -> runCatching {
            val summary = row.getJSONObject("summary")
            val source = row.getString("source")
            val fields = source.split('\u0000')
            require(fields.size == 6 && fields[1] == serverId && fields[2] == workspaceId)
            serverHex(fields[3]); serverHex(fields[4], 64); serverHex(fields[5])
            val thread = serverHex(row.getString("conversation"))
            val kind = ServerThreadKind.from(summary.getString("kind"))
            val peer = if (summary.isNull("peer_id")) null else serverHex(summary.getString("peer_id"))
            require((kind == ServerThreadKind.DIRECT) == (peer != null))
            ServerCachedThread(source, thread, ServerMemberProtocol.text(summary, "title", 128), kind, peer)
        }.getOrNull() }
    }
    fun clearCachedSource(serverId: String, workspaceId: String, identity: String): Int {
        serverHex(serverId); serverHex(workspaceId)
        val store = historyStore ?: return 0
        val prefix = "server\u0000$serverId\u0000$workspaceId\u0000"
        val keys = store.historyIndex(identity, prefix).map { row ->
            val source = row.getString("source")
            val fields = source.split('\u0000')
            require(fields.size == 6 && fields[1] == serverId && fields[2] == workspaceId)
            serverHex(fields[3]); serverHex(fields[4], 64); serverHex(fields[5])
            source to serverHex(row.getString("conversation"))
        }
        keys.forEach { (source, conversation) ->
            store.discardHistory(identity, source, conversation)
            historySummaries.remove("$source\u0000$conversation")
        }
        return keys.size
    }
    fun cachedMessages(session: ServerMemberSession, threadId: String): ServerMessagePage? {
        return cachedMessages(historySource(session), threadId)
    }
    fun cachedMessages(source: String, threadId: String, identity: String? = historyIdentity): ServerMessagePage? {
        if (identity == null) return null
        val saved = historyStore?.history(identity, source, threadId) ?: return null
        return runCatching {
            val rows = saved.getJSONArray("messages")
            val messages = (0 until rows.length()).map { index ->
                val row = rows.getJSONObject(index)
                val message = ServerMemberProtocol.message(row.getJSONObject("message"))
                message.copy(content = row.optJSONObject("content")?.let { WorkspaceContent.from(it) },
                    files = row.optJSONArray("files")?.let { WorkspaceFiles.from(it) },
                    responsePart = message.readResponsePart(row.optJSONObject("response_part")))
            }
            require(messages.size <= WorkspaceStore.MAX_HISTORY_MESSAGES && messages.all { it.threadId == threadId } &&
                messages.map { it.messageId }.distinct().size == messages.size &&
                messages.zipWithNext().all { (a, b) -> a.threadSequence < b.threadSequence })
            val next = if (saved.isNull("next")) null else ServerMemberProtocol.number(saved, "next", true)
            require(next == null || next == messages.firstOrNull()?.threadSequence)
            ServerMessagePage(threadId, messages, next, "{}")
        }.getOrElse { historyStore.discardHistory(identity, source, threadId); null }
    }
    @Synchronized fun cache(session: ServerMemberSession, page: ServerMessagePage, identity: String? = historyIdentity) {
        if (identity == null) return
        val source = historySource(session)
        // A confirmed publish can reach this slot before an older latest-page read finishes.
        val latest = page.messages.maxOfOrNull { it.threadSequence } ?: 0L
        val newer = cachedMessages(source, page.threadId, identity)?.messages.orEmpty()
            .filter { it.threadSequence > latest }
        val bounded = boundedPage(page.copy(messages = (page.messages + newer).distinctBy { it.messageId }.sortedBy { it.threadSequence }), false)
        historyStore?.history(identity, source, page.threadId, JSONArray(bounded.messages.map { it.cacheJson() }), bounded.nextBeforeThreadSequence,
            historySummaries[source + "\u0000" + page.threadId])
    }
    @Synchronized fun cachePublished(session: ServerMemberSession, sent: ServerMessageSendResult, identity: String?) {
        rememberThreads(session, listOf(sent.thread))
        val before = cachedMessages(historySource(session), sent.thread.threadId, identity)
        cache(session, ServerMessagePage(sent.thread.threadId, before?.messages.orEmpty() + sent.message,
            before?.nextBeforeThreadSequence ?: sent.message.threadSequence.takeIf { before == null && it > 1 }, "{}"), identity)
    }
    private fun boundedPage(page: ServerMessagePage, older: Boolean): ServerMessagePage {
        val messages = workspaceBoundHistory(page.messages, older) { it.cacheJson().toString().toByteArray(Charsets.UTF_8).size }
        val first = messages.firstOrNull()
        val prefixDropped = first != null && first.messageId != page.messages.firstOrNull()?.messageId
        val next = if (first != null && (prefixDropped || page.nextBeforeThreadSequence != null)) first.threadSequence
            else page.nextBeforeThreadSequence
        return page.copy(messages = messages, nextBeforeThreadSequence = next)
    }
    fun supportsContent(session: ServerMemberSession): Boolean {
        val key = "${session.ownerHandle}:${session.epoch}:${session.nativeGeneration}"
        if (contentSession != key) { contentSession = key; contentSupported = null }
        if (contentSupported == null) {
            contentSupported = try {
                WorkspaceContentProtocol.capabilities(data(session, ServerMemberRequest.ContentCapabilities()))
                true
            } catch (failure: ServerMemberException) {
                if (failure.code !in setOf("remote.unsupported_operation", "workspace.operation_unsupported")) throw failure
                false
            }
        }
        return contentSupported == true
    }
    fun supportsFiles(session: ServerMemberSession): Boolean {
        val key = "${session.ownerHandle}:${session.epoch}:${session.nativeGeneration}"
        if (filesSession != key) { filesSession = key; filesSupported = null }
        if (filesSupported == null) filesSupported = try {
            WorkspaceFilesProtocol.capabilities(ServerMemberProtocol.objectAt(data(session, ServerMemberRequest.FileCapabilities()), "capabilities")); true
        } catch (failure: ServerMemberException) {
            if (failure.code !in setOf("remote.unsupported_operation", "workspace.operation_unsupported")) throw failure
            false
        }
        return filesSupported == true
    }
    fun prepareFiles(session: ServerMemberSession, intent: ServerSendIntent): String {
        if (session.source != intent.source || !supportsFiles(session)) throw ServerMemberException("server.files_unsupported")
        val result = ServerMemberProtocol.objectAt(data(session, ServerMemberRequest.FilePrepare(intent.fileRequest())), "result")
        ServerMemberProtocol.keys(result, setOf("version", "conversation_id"))
        if (ServerMemberProtocol.number(result, "version") != 1L) serverInvalid()
        return explicitThread(intent.target, ServerMemberProtocol.hex(result, "conversation_id"))
    }
    fun sendFiles(session: ServerMemberSession, intent: ServerSendIntent): ServerMessageSendResult {
        val raw = try { data(session, intent.fileRequest()) } catch (failure: ServerMemberException) { throw failure }
        catch (failure: Exception) { throw ServerMemberException("server_member.send_unknown", true, failure) }
        return try { fileSent(ServerMemberProtocol.objectAt(raw, "result"), session, intent) }
        catch (failure: Exception) { throw ServerMemberException("server_member.send_unknown", true, failure) }
    }
    private fun fileSent(value: JSONObject, session: ServerMemberSession, intent: ServerSendIntent): ServerMessageSendResult {
        ServerMemberProtocol.keys(value, setOf("version", "thread", "message", "files"))
        val files = WorkspaceFiles.from(value.getJSONArray("files"))
        if (ServerMemberProtocol.number(value, "version") != 1L || files != intent.files) serverInvalid()
        val sent = ServerMemberProtocol.sent(JSONObject().put("result", JSONObject().put("thread", value.get("thread")).put("message", value.get("message"))),
            session, intent.target, intent.body, intent.replyToMessageId)
        return sent.copy(message = sent.message.copy(files = files))
    }
    fun prepareContent(session: ServerMemberSession, intent: ServerSendIntent): String {
        if (session.source != intent.source || !supportsContent(session)) throw ServerMemberException("server.media_unsupported")
        val result = ServerMemberProtocol.objectAt(data(session, ServerMemberRequest.ContentPrepare(intent.mutationId, intent.target)), "result")
        ServerMemberProtocol.keys(result, setOf("version", "thread_id"))
        if (ServerMemberProtocol.number(result, "version") != 1L) serverInvalid()
        return explicitThread(intent.target, ServerMemberProtocol.hex(result, "thread_id"))
    }
    private fun explicitThread(target: ServerMessageTarget, received: String): String {
        if (target is ServerMessageTarget.DirectThread && target.threadId != received) serverInvalid("server_member.source_changed")
        return received
    }
    fun sendContent(session: ServerMemberSession, intent: ServerSendIntent): ServerMessageSendResult {
        val request = intent.contentRequest()
        val raw = try { port.invoke(session, request) } catch (failure: ServerMemberException) { throw failure }
        catch (failure: Exception) { throw ServerMemberException("server_member.send_unknown", true, failure) }
        return try { ServerMemberProtocol.contentSent(ServerMemberProtocol.data(raw, session, request.action), session,
            intent.target, intent.body, intent.replyToMessageId, intent.content!!) }
        catch (failure: Exception) { throw ServerMemberException("server_member.send_unknown", true, failure) }
    }
    fun members(session: ServerMemberSession, threadId: String, after: String? = null): ServerThreadMembersPage {
        val request = ServerMemberRequest.Members(threadId, after)
        return ServerMemberDiagnostics.stage("dto_parse") { ServerMemberProtocol.members(data(session, request), session, threadId, after, request.limit) }
    }
    fun send(session: ServerMemberSession, request: ServerMemberRequest.Send): ServerMessageSendResult {
        val raw = try { port.invoke(session, request) } catch (failure: ServerMemberException) { throw failure }
        catch (failure: Exception) { throw ServerMemberException("server_member.send_unknown", true, failure) }
        return try { ServerMemberDiagnostics.stage("dto_parse") { ServerMemberProtocol.sent(ServerMemberProtocol.data(raw, session, request.action),
            session, request.target, request.body, request.replyToMessageId) } }
        catch (failure: Exception) { throw ServerMemberException("server_member.send_unknown", true, failure) }
    }
}
