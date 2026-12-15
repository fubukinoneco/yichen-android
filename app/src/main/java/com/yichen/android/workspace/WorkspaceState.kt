package com.yichen.android.workspace

import org.json.JSONObject
import java.security.MessageDigest

internal enum class WorkspacePowerMode(val activeMillis: Long, val idleMillis: Long,
    val backgroundMillis: Long, val desiredTtlMillis: Long) {
    NORMAL(10_000, 5 * 60_000, 15 * 60_000, 35 * 60_000),
    SAVING(10_000, 10 * 60_000, 30 * 60_000, 12 * 60_000);

    fun interval(foreground: Boolean, remoteVisible: Boolean, activeUntil: Long, now: Long): Long =
        if (!foreground) backgroundMillis else if (remoteVisible && now < activeUntil) activeMillis else idleMillis
}

internal data class WorkspaceAuth(val partition: String, val session: String, val generation: Long) {
    companion object {
        fun from(value: JSONObject?): WorkspaceAuth? = runCatching {
            require(value != null)
            require(value.opt("authenticated") == true && value.opt("formal_ready") == true &&
                (!value.has("native_identity_unknown") || value.opt("native_identity_unknown") == false))
            val workspace = workspaceString(value, "workspace_database_key", 256)
            val person = workspaceString(value, "formal_person_id", 256)
            val principal = workspaceString(value, "native_principal_id", 512)
            val session = workspaceString(value, "auth_session_id", 256)
            val generation = workspaceLong(value, "generation").also { require(it >= 0) }
            WorkspaceAuth(workspaceHash(JSONObject().put("workspace", workspace).put("person", person)
                .put("principal", principal).toString()), session, generation)
        }.getOrNull()
    }
}

/** Worker-confined retry budget and version hint, never credential or readiness authority. */
internal class WorkspaceActivationAttempts {
    internal data class Source(val auth: WorkspaceAuth, val peerBinding: String) {
        companion object {
            fun from(auth: WorkspaceAuth, peer: WorkspacePeer) = Source(auth, WorkspaceProtocol.canonical(peer.json()))
        }
    }

    private var source: Source? = null
    private var attempted = false
    private var openedVersion3 = false
    private var failure: String? = null

    fun clear() { source = null; attempted = false; openedVersion3 = false; failure = null }

    private fun bind(current: Source) {
        if (source != current) {
            clear()
            source = current
        }
    }

    fun transportVersion(current: Source, requested: String): String {
        bind(current)
        return if (requested == WorkspaceOriginProtocol.CLIENT_VERSION && openedVersion3)
            WorkspaceOriginProtocol.CLIENT_VERSION else WorkspaceProtocol.CLIENT_VERSION
    }

    fun begin(current: Source): Boolean {
        bind(current)
        if (attempted) return false
        attempted = true; failure = null
        return true
    }

    fun rearm(current: Source) { bind(current); attempted = false; failure = null }

    fun failed(current: Source, code: String) {
        if (source == current && attempted) failure = code
    }

    fun connected(current: Source, version: String) {
        if (source == current && version == WorkspaceOriginProtocol.CLIENT_VERSION) {
            openedVersion3 = true; failure = null
        }
    }

    fun settlementOnly(current: Source, requested: String, actual: String): Boolean {
        bind(current)
        return requested == WorkspaceOriginProtocol.CLIENT_VERSION && actual == WorkspaceProtocol.CLIENT_VERSION && attempted
    }

    fun pendingError(current: Source): String? = failure.takeIf { source == current }
}

internal enum class WorkspaceFailureEffect { NOTICE_ONLY, OFFLINE, RETIRE }

/** Business/local failures do not contradict a previously accepted remote presence lease. */
internal object WorkspaceFailurePolicy {
    private val offline = setOf(
        "workspace.timeout", "workspace.connection_failed", "workspace.disconnected", "workspace.tls_rejected",
        "workspace.tls_identity_mismatch", "workspace.peer_certificate_invalid", "workspace.peer_binding_mismatch",
        "workspace.source_mismatch", "workspace.peer_signature_invalid", "workspace.peer_root_mismatch",
        "workspace.peer_license_invalid", "workspace.peer_certificate_rotation_required",
        "workspace.challenge_binding_mismatch", "workspace.session_binding_mismatch",
    )
    fun effect(code: String): WorkspaceFailureEffect = when {
        code == "workspace.device_revoked" -> WorkspaceFailureEffect.RETIRE
        code in offline -> WorkspaceFailureEffect.OFFLINE
        else -> WorkspaceFailureEffect.NOTICE_ONLY
    }
}

/** Worker-confined connection pacing, not remote approval, a session or a business retry. */
internal class WorkspaceConnectionRetries {
    private var source: WorkspaceActivationAttempts.Source? = null
    private var manualBlock: String? = null
    private var rateLimitedUntil = 0L

    fun clear() { source = null; manualBlock = null; rateLimitedUntil = 0L }

    private fun bind(current: WorkspaceActivationAttempts.Source) {
        if (source != current) { clear(); source = current }
    }

    fun failed(current: WorkspaceActivationAttempts.Source, code: String, now: Long) {
        if (code != PENDING && code != INCOMPATIBLE && code != LIMITED) return
        require(now >= 0)
        bind(current)
        if (code == PENDING || code == INCOMPATIBLE) manualBlock = code
        else if (rateLimitedUntil != Long.MAX_VALUE && now >= rateLimitedUntil) {
            // No retry_after is provided by this wire error. This is a conservative
            // client cooldown, not a prediction of the Host's rate/capacity window.
            rateLimitedUntil = if (now > Long.MAX_VALUE - RATE_COOLDOWN_MILLIS) Long.MAX_VALUE
                else now + RATE_COOLDOWN_MILLIS
        }
    }

    fun blocked(current: WorkspaceActivationAttempts.Source, now: Long): String? {
        require(now >= 0)
        bind(current)
        return when {
            rateLimitedUntil == Long.MAX_VALUE || now < rateLimitedUntil -> LIMITED
            else -> manualBlock
        }
    }

    fun rearm(current: WorkspaceActivationAttempts.Source) { bind(current); manualBlock = null }

    fun connected(current: WorkspaceActivationAttempts.Source) {
        if (source == current) { manualBlock = null; rateLimitedUntil = 0L }
    }

    fun delay(current: WorkspaceActivationAttempts.Source, now: Long, requested: Long): Long? {
        require(now >= 0 && requested >= 0)
        bind(current)
        if (manualBlock != null || rateLimitedUntil == Long.MAX_VALUE) return null
        return maxOf(requested, (rateLimitedUntil - now).coerceAtLeast(0))
    }

    companion object {
        private const val PENDING = "workspace.device_approval_pending"
        private const val INCOMPATIBLE = "workspace.incompatible"
        private const val LIMITED = "workspace.rate_limited"
        const val RATE_COOLDOWN_MILLIS = 60_000L
    }
}

/** Monotonic, process-local evidence. Neither UI reads nor power changes renew a lease. */
internal class WorkspacePresence {
    private var scope: String? = null
    private var epoch = -1L
    private var handshake = -1L
    private var acceptedUntil = 0L
    private var reachable = false

    fun reset(scope: String?, epoch: Long) {
        this.scope = scope; this.epoch = epoch; handshake = -1; acceptedUntil = 0; reachable = false
    }

    fun accept(scope: String, epoch: Long, handshake: Long, acceptedTtlMillis: Long, now: Long): Boolean {
        if (scope != this.scope || epoch != this.epoch || handshake <= this.handshake ||
            acceptedTtlMillis !in 1..MAX_ACCEPTED_TTL || now < 0) return false
        this.handshake = handshake
        acceptedUntil = maxOf(acceptedUntil, now + acceptedTtlMillis)
        reachable = true
        return true
    }

    fun failed(scope: String, epoch: Long) {
        if (this.scope == scope && this.epoch == epoch) reachable = false
    }

    fun failure(scope: String, epoch: Long, code: String): WorkspaceFailureEffect = WorkspaceFailurePolicy.effect(code).also {
        if (it != WorkspaceFailureEffect.NOTICE_ONLY) failed(scope, epoch)
    }

    fun refence(scope: String?, epoch: Long) {
        if (this.scope == scope) this.epoch = epoch else reset(scope, epoch)
    }

    fun online(now: Long): Boolean = reachable && now < acceptedUntil
    fun deadline(): Long = acceptedUntil

    companion object { const val MAX_ACCEPTED_TTL = 24 * 60 * 60_000L }
}

internal enum class WorkspacePublication(val wire: String) {
    PENDING_MANUAL("pending_manual"), ATTEMPTING("attempting"), CONFIRMED("confirmed"),
    PUBLICATION_UNCERTAIN("publication_uncertain");
    companion object { fun from(value: String) = entries.single { it.wire == value } }
}

internal data class WorkspaceAuthor(val actorId: String, val kind: String, val name: String,
    val deviceId: String, val workspaceId: String, val avatar: String?) {
    val key: String get() = "$deviceId\u0000$workspaceId\u0000$actorId"
    fun json(): JSONObject = JSONObject().put("actor_id", actorId).put("actor_kind", kind)
        .put("display_name", name).put("source_device_id", deviceId).put("source_workspace_id", workspaceId)
        .put("avatar_data_url", avatar ?: JSONObject.NULL)
    companion object {
        fun from(value: JSONObject): WorkspaceAuthor = WorkspaceAuthor(
            workspaceString(value, "actor_id", 256), workspaceString(value, "actor_kind", 16)
                .also { require(it in setOf("human", "ai")) },
            workspaceString(value, "display_name", 256), workspaceString(value, "source_device_id", 256),
            workspaceString(value, "source_workspace_id", 256), workspaceAvatarString(value))
    }
}

internal data class WorkspaceMessage(val id: String, val mutationId: String?, val conversationId: String,
    val body: String, val createdAtMillis: Long, val author: WorkspaceAuthor, val content: WorkspaceContent? = null,
    val files: WorkspaceFiles? = null, val replyToMessageId: String? = null, val responsePart: WorkspaceResponsePart? = null) {
    fun json(): JSONObject = JSONObject().put("message_id", id).put("mutation_id", mutationId ?: JSONObject.NULL)
        .put("conversation_id", conversationId).put("body", body).put("created_at_ms", createdAtMillis)
        .put("author", author.json()).also { result -> content?.let { result.put("content", it.value()) }; files?.let { result.put("files", it.value()) }
            replyToMessageId?.let { result.put("reply_to_message_id", it) } }
    fun cacheJson(): JSONObject = json().also { value ->
        value.getJSONObject("author").put("avatar_data_url", JSONObject.NULL)
        responsePart?.let { value.put("response_part", it.json()) }
    }
    companion object {
        fun from(value: JSONObject): WorkspaceMessage = WorkspaceMessage(
            workspaceString(value, "message_id", 256), workspaceOptionalString(value, "mutation_id", 256),
            workspaceString(value, "conversation_id", 256), workspaceString(value, "body", 16_000, allowBlank = true)
                .also { require(it.toByteArray(Charsets.UTF_8).size <= 64_000) },
            workspaceLong(value, "created_at_ms").also { require(it >= 0) },
            WorkspaceAuthor.from(value.getJSONObject("author")), value.optJSONObject("content")?.let { WorkspaceContent.from(it) },
            value.optJSONArray("files")?.let { WorkspaceFiles.from(it) }, WorkspacePresentationProtocol.replyId(value))

        fun fromCache(value: JSONObject): WorkspaceMessage = from(value).let { message ->
            if (message.author.kind == "ai") message.copy(responsePart = WorkspaceResponsePart.read(value.optJSONObject("response_part")))
            else message
        }

        fun fromFiles(value: JSONObject): WorkspaceMessage = from(value.getJSONObject("message"))
            .copy(files = WorkspaceFiles.from(value.getJSONArray("files")))

        fun fromContent(value: JSONObject): WorkspaceMessage {
            val content = WorkspaceContent.from(value.getJSONObject("content"))
            val message = from(value.getJSONObject("message"))
            require(message.body == WorkspaceContentProtocol.legacyBody(content.value()))
            return message.copy(content = content)
        }
    }
}

internal fun <T> workspaceAppendHistory(previous: List<T>, incoming: List<T>, id: (T) -> String): List<T> {
    val updates = incoming.associateBy(id)
    val existing = previous.map(id).toSet()
    return previous.map { updates[id(it)] ?: it } + updates.values.filter { id(it) !in existing }
}

internal fun <T> workspaceMergeHistory(previous: List<T>, incoming: List<T>, older: Boolean, id: (T) -> String): List<T> {
    val page = incoming.distinctBy(id)
    if (page.isEmpty()) return previous
    val ids = page.map(id).toSet()
    return if (older) {
        val overlap = previous.indexOfLast { id(it) in ids }
        page + if (overlap < 0) previous else previous.drop(overlap + 1)
    } else {
        val overlap = previous.indexOfFirst { id(it) in ids }
        (if (overlap < 0) previous else previous.take(overlap)) + page
    }
}

internal fun <T> workspaceHistoryFits(messages: List<T>, bytes: (T) -> Int): Boolean =
    messages.size <= WorkspaceStore.MAX_HISTORY_MESSAGES &&
        messages.sumOf { bytes(it).toLong() } <= WorkspaceStore.MAX_HISTORY_BYTES

internal fun <T> workspaceBoundHistory(messages: List<T>, older: Boolean, bytes: (T) -> Int): List<T> {
    val rows = if (older) messages.take(WorkspaceStore.MAX_HISTORY_MESSAGES) else messages.takeLast(WorkspaceStore.MAX_HISTORY_MESSAGES)
    val sizes = rows.map(bytes)
    var total = sizes.sumOf { it.toLong() }
    var first = 0
    var end = rows.size
    while (total > WorkspaceStore.MAX_HISTORY_BYTES && first < end) {
        total -= if (older) sizes[--end] else sizes[first++]
    }
    return rows.subList(first, end).toList()
}

/** Personal cursors are opaque here: only a complete returned page supplies its oldest boundary. */
internal fun workspacePersonalHistory(previous: List<WorkspaceMessage>, previousNext: String?,
    pages: List<Pair<List<WorkspaceMessage>, String?>>, older: Boolean): Pair<List<WorkspaceMessage>, String?> {
    require(pages.isNotEmpty())
    val bytes = { message: WorkspaceMessage -> message.cacheJson().toString().toByteArray(Charsets.UTF_8).size }
    val incoming = pages.flatMap { it.first }
    val ids = incoming.map { it.id }.toSet()
    val keepsPrefix = !older && previous.indexOfFirst { it.id in ids } > 0
    val next = if (keepsPrefix) previousNext else pages.first().second
    val combined = workspaceMergeHistory(previous, incoming, older) { it.id }
    if (workspaceHistoryFits(combined, bytes)) return combined to next
    if (older) {
        val bounded = workspaceBoundHistory(combined, true, bytes)
        require(bounded.isNotEmpty())
        return bounded to next
    }
    var completePages = pages
    while (completePages.isNotEmpty() && !workspaceHistoryFits(completePages.flatMap { it.first }, bytes))
        completePages = completePages.drop(1)
    require(completePages.isNotEmpty())
    return completePages.flatMap { it.first }.distinctBy { it.id } to completePages.first().second
}

internal data class WorkspaceSourcePresence(val handshakeId: String, val untilUnixMillis: Long, val sourceNowUnixMillis: Long) {
    companion object {
        fun from(value: JSONObject): WorkspaceSourcePresence = WorkspaceSourcePresence(
            workspaceString(value, "handshake_id", 256), workspaceLong(value, "accepted_online_until_unix_ms"),
            workspaceLong(value, "source_now_unix_ms")).also {
                require(it.sourceNowUnixMillis >= 0 && it.untilUnixMillis >= 0 &&
                    it.untilUnixMillis - it.sourceNowUnixMillis <= WorkspacePresence.MAX_ACCEPTED_TTL)
            }
    }
}

internal data class WorkspaceSourceConnection(val connected: Boolean, val contactUnixMillis: Long,
    val untilUnixMillis: Long, val sourceNowUnixMillis: Long) {
    companion object {
        fun from(value: JSONObject): WorkspaceSourceConnection {
            WorkspaceOriginProtocol.connectionObservation(value)
            return WorkspaceSourceConnection(value.getString("connection_state") == "connected",
                WorkspaceProtocol.integer(value,"last_authenticated_contact_at_unix_ms"),
                WorkspaceProtocol.integer(value,"connected_until_unix_ms"), WorkspaceProtocol.integer(value,"source_now_unix_ms"))
        }
    }
}

/** Remember accepted source proofs, including recently superseded ones, so cached directory reads cannot renew them. */
internal class WorkspaceSourcePresenceLedger {
    private val deadlines = LinkedHashMap<String, Long>(512, .75f, true)
    fun clear() = deadlines.clear()
    fun accept(source: String, proof: WorkspaceSourcePresence?, now: Long): Long {
        if (proof == null) return 0
        val key = "$source\u0000${proof.handshakeId}"
        val deadline = deadlines[key] ?: (now + (proof.untilUnixMillis - proof.sourceNowUnixMillis).coerceAtLeast(0)).also {
            deadlines[key] = it
        }
        while (deadlines.size > 512) deadlines.remove(deadlines.keys.first())
        return deadline
    }

    fun acceptConnection(source: String, proof: WorkspaceSourceConnection?, now: Long): Long {
        if (proof == null) return 0
        val key = "connection\u0000$source\u0000${proof.contactUnixMillis}"
        if (!proof.connected) deadlines[key] = 0L
        val deadline = deadlines[key] ?: run {
            // The wire includes the exact twenty-minute endpoint; local UI uses an exclusive deadline.
            val remaining = proof.untilUnixMillis - proof.sourceNowUnixMillis + 1
            if (now < 0 || remaining !in 1..WorkspaceOriginProtocol.CONTACT_GRACE_MILLIS + 1 || now > Long.MAX_VALUE - remaining)
                WorkspaceProtocol.fail("presence_invalid")
            (now + remaining).also { deadlines[key] = it }
        }
        while (deadlines.size > 512) deadlines.remove(deadlines.keys.first())
        return deadline
    }
}

internal data class WorkspaceContact(val actorId: String?, val conversationId: String, val name: String,
    val deviceId: String, val workspaceId: String, val revision: String?, val avatar: String?, val public: Boolean = false,
    val sourcePresence: WorkspaceSourcePresence? = null, val acceptedPresenceUntilElapsedMillis: Long = 0,
    val sourceConnection: WorkspaceSourceConnection? = null) {
    val key get() = "$deviceId\u0000$workspaceId\u0000${actorId ?: "public"}"
    fun json(): JSONObject = JSONObject().put("actor_id", actorId ?: JSONObject.NULL).put("conversation_id", conversationId)
        .put("display_name", name).put("source_device_id", deviceId).put("source_workspace_id", workspaceId)
        .put("profile_revision", revision ?: JSONObject.NULL).put("avatar_data_url", avatar ?: JSONObject.NULL)
        .put("actor_kind", if (public) "public" else "ai")
    companion object {
        fun from(value: JSONObject, clientVersion: String = WorkspaceProtocol.CLIENT_VERSION): WorkspaceContact {
            require(workspaceString(value, "actor_kind", 16) == "ai")
            val connection = if (clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION) {
                if (!value.has("source_connection")) WorkspaceProtocol.fail()
                if (value.isNull("source_connection")) null else WorkspaceSourceConnection.from(
                    value.optJSONObject("source_connection") ?: WorkspaceProtocol.fail())
            } else null
            return WorkspaceContact(workspaceString(value, "actor_id", 256),
                workspaceString(value, "conversation_id", 256), workspaceString(value, "display_name", 256),
                workspaceString(value, "source_device_id", 256), workspaceString(value, "source_workspace_id", 256),
                workspaceString(value, "profile_revision", 256), workspaceAvatarString(value),
                sourcePresence = value.optJSONObject("source_presence")?.let(WorkspaceSourcePresence::from),
                sourceConnection = connection)
        }
    }
}

internal data class WorkspacePeer(val id: String, val label: String, val locator: String,
    val deviceId: String, val workspaceId: String, val serialized: String) {
    fun json() = JSONObject(serialized)
    companion object {
        fun verified(value: JSONObject): WorkspacePeer {
            workspaceString(value, "peer_handle", 512)
            require(value.has("invitation"))
            return WorkspacePeer(workspaceString(value, "id", 128), workspaceString(value, "label", 256),
                workspaceString(value, "locator", 2048), workspaceString(value, "source_device_id", 256),
                workspaceString(value, "source_workspace_id", 256), value.toString().also {
                    require(it.toByteArray(Charsets.UTF_8).size <= 96 * 1024)
                })
        }
    }
}

internal data class WorkspacePending(val identity: String, val peerId: String, val deviceId: String,
    val workspaceId: String, val conversationId: String, val mutationId: String, val body: String,
    val createdAtMillis: Long, val author: WorkspaceAuthor, val state: WorkspacePublication = WorkspacePublication.PENDING_MANUAL,
    val message: WorkspaceMessage? = null, val error: String? = null,
    val content: WorkspaceContent? = null, val mediaSources: List<WorkspacePreparedMedia> = emptyList(),
    val requestFingerprint: String? = null, val files: WorkspaceFiles? = null, val fileText: String? = null,
    val replyToMessageId: String? = null) {
    fun publishRequest(): JSONObject {
        val request = JSONObject().put("conversation_id", conversationId).put("mutation_id", mutationId)
            .put("body", body).put("author", author.json())
        replyToMessageId?.let { request.put("reply_to_message_id", it) }
        files?.let { return JSONObject().put("version", 1).put("request", request).put("files", it.value()) }
        return content?.let { JSONObject().put("version", 1).put("request", request).put("content", it.value()) } ?: request
    }
    fun receiptRequest() = JSONObject().put("mutation_id", mutationId).also {
        if (content != null || files != null) it.put("request_fingerprint", requestFingerprint)
    }
}

internal enum class WorkspaceReceiptDecision { CONFIRMED, WAIT, PUBLISH_SAME_ID }

/** The only publication permission is an explicit tap after a new verified handshake and receipt lookup. */
internal object WorkspaceManualPublication {
    fun decision(row: WorkspacePending, receipt: JSONObject, explicitTap: Boolean, verifiedOnline: Boolean): WorkspaceReceiptDecision {
        require(workspaceString(receipt, "mutation_id", 256) == row.mutationId)
        return when (workspaceString(receipt, "status", 32)) {
            "published" -> {
                val message = if (row.files != null) WorkspaceMessage.fromFiles(receipt)
                    else if (row.content == null) WorkspaceMessage.from(receipt.getJSONObject("message"))
                    else WorkspaceMessage.fromContent(receipt.getJSONObject("message"))
                require(message.mutationId == row.mutationId && message.conversationId == row.conversationId && message.body == row.body &&
                    message.replyToMessageId == row.replyToMessageId)
                if (row.content != null) require(receipt.opt("version") == 1 && receipt.opt("request_fingerprint") == row.requestFingerprint &&
                    message.content == row.content)
                if (row.files != null) require(receipt.opt("version") == 1 && receipt.opt("request_fingerprint") == row.requestFingerprint && message.files == row.files)
                require(message.author.kind == "human" && message.author.actorId == row.author.actorId &&
                    message.author.deviceId == row.author.deviceId && message.author.workspaceId == row.author.workspaceId)
                WorkspaceReceiptDecision.CONFIRMED
            }
            "pending" -> WorkspaceReceiptDecision.WAIT
            "not_found" -> {
                if (row.content != null || row.files != null) require(receipt.opt("version") == 1 && receipt.opt("request_fingerprint") == row.requestFingerprint)
                if (explicitTap && verifiedOnline && !((row.content != null || row.files != null || row.replyToMessageId != null) &&
                        row.state == WorkspacePublication.PUBLICATION_UNCERTAIN))
                    WorkspaceReceiptDecision.PUBLISH_SAME_ID else WorkspaceReceiptDecision.WAIT
            }
            else -> error("workspace.invalid_receipt")
        }
    }
}

internal data class WorkspaceCachedConversation(val conversationId: String, val title: String, val kind: String)
internal data class WorkspaceReplyQuote(val messageId: String, val author: String, val excerpt: String)
internal fun WorkspaceMessage.replyQuote(): WorkspaceReplyQuote {
    val line = (content?.pureText() ?: body).lineSequence().firstOrNull { it.isNotBlank() }?.trim().orEmpty()
    val end = line.offsetByCodePoints(0, minOf(120, line.codePointCount(0, line.length)))
    return WorkspaceReplyQuote(id, author.name, line.substring(0, end))
}

internal fun WorkspaceContent.pureText(): String? = parts.let { rows ->
    if ((0 until rows.length()).all { rows.getJSONObject(it).opt("kind") == "text" })
        (0 until rows.length()).joinToString("") { rows.getJSONObject(it).getString("text") } else null
}
internal data class WorkspaceSnapshot(val revision: Long = 0, val identity: String? = null,
    val selectedPeerId: String? = null, val receivePeerId: String? = null, val peers: List<WorkspacePeer> = emptyList(),
    val mode: WorkspacePowerMode = WorkspacePowerMode.NORMAL, val online: Boolean = false,
    val acceptedOnlineUntilElapsedMillis: Long = 0, val contacts: List<WorkspaceContact> = emptyList(),
    val selectedContact: WorkspaceContact? = null, val messages: List<WorkspaceMessage> = emptyList(),
    val pending: List<WorkspacePending> = emptyList(), val draft: String = "", val busy: Boolean = false,
    val error: String? = null, val historyHasMore: Boolean = false, val directoryHasMore: Boolean = false,
    val scopeEpoch: Long = 0, val groups: List<WorkspaceGroup> = emptyList(), val selectedGroup: WorkspaceGroup? = null,
    val groupsHasMore: Boolean = false, val groupPending: List<WorkspaceGroupPending> = emptyList(),
    val localParticipant: WorkspaceParticipantRef? = null, val draftFiles: WorkspaceFiles? = null,
    val cachedConversations: List<WorkspaceCachedConversation> = emptyList(), val selectedCachedConversation: WorkspaceCachedConversation? = null,
    val selectedSession: OnlineSession? = null, val draftImages: List<WorkspacePositionedMedia> = emptyList(),
    val replyableIds: Set<String> = emptySet(), val reply: WorkspaceReplyQuote? = null,
    val roster: WorkspaceRoster? = null, val onlineSessionPage: OnlineSessionPage? = null) {
    fun rosterEntry(contact: WorkspaceContact) = contact.actorId?.let { roster?.find(contact.deviceId, contact.workspaceId, it) }
    fun isLocal(contact: WorkspaceContact) = localParticipant?.let {
        it.deviceId == contact.deviceId && it.workspaceId == contact.workspaceId
    } == true
    val selectedConversationId get() = selectedSession?.ref?.id ?: selectedGroup?.conversationId ?: selectedContact?.conversationId ?: selectedCachedConversation?.conversationId
    val selectedConversationName get() = selectedSession?.title ?: selectedGroup?.name ?: selectedContact?.name ?: selectedCachedConversation?.title
    val canSend get() = selectedConversationId != null && selectedCachedConversation == null && selectedSession?.send != false &&
        selectedContact?.let(::rosterEntry)?.accepting != false
    val receivedFileScope: String?
        get() {
            val conversation = selectedConversationId ?: return null
            val source = selectedPeerId ?: return null
            val partition = identity ?: return null
            if (selectedCachedConversation != null) return null
            return "$partition\u0000$source\u0000$scopeEpoch\u0000$conversation"
        }
    val outgoingFileScope get() = receivedFileScope.takeIf { canSend }
    val hasReceiveIntent get() = identity != null && receivePeerId != null
    val backgroundIntervalMillis get() = mode.backgroundMillis
}

internal fun workspaceString(value: JSONObject, key: String, max: Int, allowBlank: Boolean = false): String =
    (value.opt(key) as? String)?.also {
        require(it.length <= max && (allowBlank || it.isNotBlank()) && '\u0000' !in it)
    } ?: error("workspace.invalid_$key")
internal fun workspaceOptionalString(value: JSONObject, key: String, max: Int): String? =
    if (!value.has(key) || value.isNull(key)) null else workspaceString(value, key, max)
internal fun workspaceLong(value: JSONObject, key: String): Long {
    require(value.opt(key) is Int || value.opt(key) is Long)
    return value.getLong(key)
}
internal fun workspaceAvatarString(value: JSONObject): String? = workspaceOptionalString(value, "avatar_data_url", 44_000)
    ?.takeIf { it.startsWith("data:image/png;base64,") || it.startsWith("data:image/jpeg;base64,") ||
        it.startsWith("data:image/webp;base64,") }
internal fun workspaceHash(value: String): String = MessageDigest.getInstance("SHA-256")
    .digest(value.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
