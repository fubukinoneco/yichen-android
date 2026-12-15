package com.yichen.android.workspace.server

import org.json.JSONArray
import org.json.JSONObject
import java.util.Base64
import java.util.concurrent.atomic.AtomicLong
import com.yichen.android.workspace.WorkspaceContent
import com.yichen.android.workspace.WorkspaceContentProtocol
import com.yichen.android.workspace.WorkspaceFiles
import com.yichen.android.workspace.WorkspaceDeliveryState
import com.yichen.android.workspace.WorkspaceResponsePart
import com.yichen.android.workspace.WorkspaceResponseEvidence
import com.yichen.android.workspace.workspaceResponseEvidence

internal data class ServerMemberDiagnosticEvent(val stage: String, val code: String, val durationMillis: Long,
    val correlation: Long, val ok: Boolean, val context: Map<String, Any> = emptyMap())

/** Only fixed stages and codes cross this port. No request, DTO, exception or identifier is accepted. */
internal object ServerMemberDiagnostics {
    var sink: (ServerMemberDiagnosticEvent) -> Unit = {}
    private val sequence = AtomicLong()
    private val correlation = ThreadLocal<Long>()
    private val context = ThreadLocal<Map<String, Any>>()
    private val stages = setOf("native_authentication", "native_call", "dto_parse", "persistence", "owner_directory", "owner_operation")
    private val nativeStages = setOf("native_authentication", "native_persistence", "native_dto", "native_wire")
    private val nativeCodes = setOf("ok", "server_member.operation_failed", "server.account_credential_store_unavailable",
        "remote.unsupported_operation", "conversation.target_offline", "conversation.files_target_unsupported", "conversation.file_not_found",
        "server.account_credential_binding_invalid", "server.account_credential_invalid", "server.client_metadata_unavailable",
        "server.client_metadata_invalid", "server.client_response_invalid", "server.client_owner_stale", "server.account_login_required",
        "remote.authentication_rejected", "remote.authentication_result_invalid", "remote.authentication_binding_invalid",
        "remote.member_card_invalid", "remote.member_card_binding_invalid", "remote.connection_failed",
        "remote.capability_forbidden", "remote.session_expired", "server.policy_generation_changed", "server.membership_required",
        "remote.request_send_failed", "remote.response_receive_failed", "remote.response_invalid", "remote.response_binding_invalid",
        "remote.idempotency_response_invalid", "remote.capability_response_invalid", "remote.capability_response_binding_invalid",
        "remote.tls_rejected", "remote.client_configuration_failed", "remote.control_pool_busy", "remote.authentication_expired",
        "remote.challenge_rejected", "remote.challenge_proof_rejected", "remote.member_card_missing", "remote.account_grant_invalid",
        "remote.account_grant_expired", "remote.account_grant_binding_invalid", "server.client_request_invalid", "remote.request_invalid",
        "server.client_pending_limit", "server.message_effect_uncertain", "identity.authenticated_scope_mismatch",
        "server.client_remote_rejected", "server.appearance_recovery_unavailable", "server.maintenance_health_unavailable",
        "transfer.effect_uncertain", "transfer.integrity", "transfer.source_unavailable", "pixel_room.appearance_selection_changed",
        "pixel_room.appearance_invalid", "desktop.clock_unavailable", "desktop.random_unavailable")
    private val codes = setOf("remote.capability_response_invalid", "server_member.source_changed", "server_member.response_invalid",
        "server.client_response_invalid", "server.client_owner_stale", "server.client_pending_limit", "server.account_login_required",
        "server.account_credential_store_unavailable", "server.account_credential_binding_invalid", "server.account_credential_invalid",
        "remote.connection_failed", "remote.authentication_rejected", "remote.authentication_binding_invalid", "remote.authentication_result_invalid",
        "remote.member_card_invalid", "remote.member_card_binding_invalid", "remote.session_expired", "server_member.actor_kind_changed",
        "server_member.intent_capacity", "server_member.intent_store_invalid", "server_member.intent_result_invalid") + (nativeCodes - "ok")
    private val contextKeys = setOf("action", "effect", "recovery", "owner_epoch", "source_digest", "session_digest",
        "request_id", "correlation_id", "mutation_id", "dispatch_started", "granted_capabilities_bits")
    private val actions get() = ServerMemberAction.entries.map { it.wire }.toSet() + setOf("workspace.connection.keepalive",
        "pixel_room.appearance.own_probe", "pixel_room.appearance.publish.part", "pixel_room.appearance.publish.commit",
        "transfer.enqueue", "transfer.query", "transfer.renew_ticket", "transfer.resume", "transfer.verified_ranges", "transfer.finish_upload")
    private fun parseContext(row: JSONObject): Map<String, Any> {
        val value = mutableMapOf<String, Any>()
        for (key in contextKeys.filter { row.has(it) }) {
            value[key] = when (key) {
                "action" -> (row.opt(key) as? String)?.takeIf { it in actions } ?: serverInvalid()
                "effect" -> (row.opt(key) as? String)?.takeIf { it in setOf("read_only", "mutation") } ?: serverInvalid()
                "recovery" -> (row.opt(key) as? String)?.takeIf { it in setOf("read_only_once", "never_replay") } ?: serverInvalid()
                "source_digest", "session_digest" -> ServerMemberProtocol.hex(row, key, 64)
                "request_id", "correlation_id", "mutation_id" -> ServerMemberProtocol.hex(row, key)
                "owner_epoch" -> ServerMemberProtocol.number(row, key, true)
                "granted_capabilities_bits" -> ServerMemberProtocol.number(row, key).also { if (it > 255) serverInvalid() }
                "dispatch_started" -> ServerMemberProtocol.boolean(row, key)
                else -> serverInvalid()
            }
        }
        value["effect"]?.let { effect ->
            val expected = if (effect == "mutation") "never_replay" else "read_only_once"
            if (value["recovery"] != expected) serverInvalid()
        }
        return value.toMap()
    }
    fun <T> request(task: () -> T): T {
        val previous = correlation.get()
        if (previous == null) context.remove()
        correlation.set(previous ?: sequence.incrementAndGet())
        return try { task() } finally { if (previous == null) { correlation.remove(); context.remove() } else correlation.set(previous) }
    }
    fun native(raw: JSONObject) {
        if (!raw.has("diagnostics")) return
        val rows = raw.optJSONArray("diagnostics") ?: serverInvalid("server_member.response_invalid")
        if (rows.length() > 16) serverInvalid("server_member.response_invalid")
        val events = (0 until rows.length()).map { index ->
            val row = rows.optJSONObject(index) ?: serverInvalid("server_member.response_invalid")
            ServerMemberProtocol.keys(row, setOf("stage", "code", "duration_ms", "ok"), contextKeys)
            val stage = row.opt("stage") as? String ?: serverInvalid()
            val code = row.opt("code") as? String ?: serverInvalid()
            val duration = ServerMemberProtocol.number(row, "duration_ms")
            val ok = ServerMemberProtocol.boolean(row, "ok")
            if (stage !in nativeStages || code !in nativeCodes || duration > 3_600_000 || ok != (code == "ok")) serverInvalid()
            ServerMemberDiagnosticEvent(stage, code, duration, correlation.get() ?: sequence.incrementAndGet(), ok, parseContext(row))
        }
        events.lastOrNull { it.context.isNotEmpty() }?.let { context.set(it.context) }
        events.filter { !it.ok || it.stage in setOf("native_persistence", "native_authentication") ||
            it.stage == "native_wire" && (it.context["effect"] == "mutation" || it.context["action"] == "workspace.connection.keepalive") }.forEach {
            try { sink(it) } catch (_: Throwable) { /* Observation only. */ }
        }
    }
    fun <T> stage(stage: String, task: () -> T): T = request {
        require(stage in stages)
        val started = System.nanoTime()
        var failure: Throwable? = null
        try { task() } catch (error: Throwable) { failure = error; throw error }
        finally {
            // Successful background reads remain quiet, but every failing stage is correlated.
            if (stage in setOf("native_authentication", "persistence") || failure != null) {
                val code = if (failure == null) "ok" else (failure as? ServerMemberException)?.code?.takeIf { it in codes }
                    ?: "server_member.operation_failed"
                val event = ServerMemberDiagnosticEvent(stage, code, ((System.nanoTime() - started) / 1_000_000).coerceIn(0, 3_600_000),
                    correlation.get()!!, failure == null, context.get().orEmpty())
                try { sink(event) } catch (_: Throwable) { /* Diagnostics cannot alter a business outcome. */ }
            }
        }
    }
}

/** Server member projections are not Personal authors or native device authority. */
internal data class ServerMemberSource(val serverId: String, val workspaceId: String, val memberId: String,
    val personId: String, val deviceId: String)
internal data class ServerMemberSelection(val serverId: String, val workspaceId: String, val label: String)
internal interface ServerMemberSelections {
    fun load(partition: String): List<ServerMemberSelection>
    fun remember(partition: String, selection: ServerMemberSelection): List<ServerMemberSelection>
}

internal data class ServerMemberSession(val ownerHandle: String, val nativeGeneration: Long,
    val source: ServerMemberSource, val displayName: String, val memberDisplayName: String?,
    val memberRoleId: String?, val memberRoleDisplayName: String?, val workspacePageJson: String, val epoch: Long = 1,
    val authentication: ServerMemberAuthentication? = null)

/** A verified native result observation, never a request for authority. */
internal data class ServerMemberAuthentication(val ownerHandle: String, val nativeGeneration: Long, val epoch: Long,
    val source: ServerMemberSource, val generation: Long, val grantedCapabilitiesBits: Int) {
    val presenceGranted get() = grantedCapabilitiesBits and (1 shl 4) != 0
    fun matches(session: ServerMemberSession) = ownerHandle == session.ownerHandle &&
        nativeGeneration == session.nativeGeneration && epoch == session.epoch && source == session.source
}

internal enum class ServerThreadKind(val wire: String) {
    PUBLIC_ROOM("public_room"), DIRECT("direct"), GROUP("group");
    companion object { fun from(value: String) = entries.singleOrNull { it.wire == value } ?: serverInvalid() }
}

internal data class ServerPixelPresence(val xPerMille: Long, val yPerMille: Long, val activity: String,
    val furnitureId: String?)
internal data class ServerPresence(val state: String, val statusText: String, val updatedAtUnixMillis: Long,
    val expiresAtUnixMillis: Long, val pixelRoom: ServerPixelPresence?)
internal data class ServerConversationMember(val memberId: String, val displayName: String, val roleId: String,
    val roleLabel: String, val isSelf: Boolean, val presence: ServerPresence?)
internal data class ServerDirectoryPage(val members: List<ServerConversationMember>, val nextAfterMemberId: String?,
    val publicHistoryVisibility: String, val currentBusinessAccountId: String?)
internal data class ServerGuestAi(val actorId: String, val ownerMemberId: String, val sourceWorkspaceId: String,
    val displayName: String, val avatarDataUrl: String?, val enabled: Boolean)
internal data class ServerGuestAiPage(val actors: List<ServerGuestAi>, val nextAfterActorId: String?)

internal data class ServerThread(val threadId: String, val kind: ServerThreadKind, val displayName: String,
    val peerMemberId: String?, val peerRoleId: String?, val peerRoleLabel: String?, val latestThreadSequence: Long,
    val latestWorkspaceEventSequence: Long, val lastReadThreadSequence: Long, val unreadCount: Long,
    val lastMessagePreview: String, val updatedAtUnixMillis: Long)
internal data class ServerThreadCursor(val snapshotWorkspaceEventSequence: Long,
    val beforeWorkspaceEventSequence: Long, val beforeThreadId: String)
internal data class ServerThreadPage(val threads: List<ServerThread>, val snapshotWorkspaceEventSequence: Long,
    val next: ServerThreadCursor?)
internal data class ServerThreadMembersPage(val threadId: String, val kind: ServerThreadKind,
    val creatorMemberId: String?, val members: List<ServerConversationMember>, val nextAfterMemberId: String?)

internal data class ServerMessage(val messageId: String, val threadId: String, val authorMemberId: String,
    val authorDisplayName: String, val authorRoleId: String, val authorRoleLabel: String, val authorRoleKind: String,
    val replyToMessageId: String?, val bodyText: String, val threadSequence: Long, val workspaceEventSequence: Long,
    val createdAtUnixMillis: Long, val extensionsJson: String, val content: WorkspaceContent? = null, val files: WorkspaceFiles? = null,
    val responsePart: ServerResponsePart? = null) {
    val responseScope: Triple<String, String, String>?
        get() = when (authorRoleId) {
            "framework", "guest_framework" -> Triple(threadId, authorMemberId, authorRoleId)
            else -> null
        }

    fun readResponsePart(value: JSONObject?): ServerResponsePart? = when (authorRoleId) {
        "framework" -> ServerResponsePart.read(value)
        "guest_framework" -> ServerResponsePart.read(value)?.takeIf {
            serverGuestResponseId.matches(it.responseId) && it.count in 2L..40L && it.state == ServerDeliveryState.DELIVERED
        }?.copy(errorCode = null)
        else -> null
    }

    fun cacheJson(): JSONObject {
        val message = JSONObject(extensionsJson).put("message_id", messageId).put("thread_id", threadId)
            .put("author_member_id", authorMemberId).put("author_display_name", authorDisplayName)
            .put("author_role_id", authorRoleId).put("author_role_label", authorRoleLabel).put("author_role_kind", authorRoleKind)
            .put("reply_to_message_id", replyToMessageId ?: JSONObject.NULL).put("body_text", bodyText)
            .put("thread_sequence", threadSequence).put("workspace_event_sequence", workspaceEventSequence)
            .put("created_at_unix_ms", createdAtUnixMillis)
        return JSONObject().put("message", message).also {
            content?.let { content -> it.put("content", content.value()) }
            files?.let { files -> it.put("files", files.value()) }
            responsePart?.let { part -> it.put("response_part", part.json()) }
        }
    }

    fun quote(): ServerMessageQuote {
        val line = bodyText.lineSequence().firstOrNull { it.isNotBlank() }?.trim().orEmpty()
        val end = line.offsetByCodePoints(0, minOf(120, line.codePointCount(0, line.length)))
        return ServerMessageQuote(messageId, authorDisplayName, line.substring(0, end))
    }
}
internal data class ServerMessageQuote(val messageId: String, val author: String, val excerpt: String)
internal fun ServerMessage.quotedMessage(visible: Map<String, ServerMessage>): ServerMessageQuote? =
    replyToMessageId?.let(visible::get)?.takeIf { it.threadId == threadId && it.threadSequence < threadSequence }?.quote()

internal typealias ServerDeliveryState = WorkspaceDeliveryState
internal typealias ServerResponsePart = WorkspaceResponsePart
internal typealias ServerResponseProgress = WorkspaceResponseEvidence
private val serverGuestResponseId = Regex("[0-9a-f]{32}")

/** Only roll up delivery for the visible projection; original rows and media anchors stay separate. */
internal fun serverResponseProgress(messages: List<ServerMessage>): Map<String, ServerResponseProgress> {
    val groups = messages.filter { it.responseScope != null && it.responsePart != null }
        .groupBy { it.responseScope to requireNotNull(it.responsePart).responseId }
    return buildMap {
        for (rows in groups.values) {
            val progress = workspaceResponseEvidence(rows.map { requireNotNull(it.responsePart) })
            rows.forEach { put(it.messageId, progress) }
        }
    }
}

internal data class ServerMessagePage(val threadId: String, val messages: List<ServerMessage>,
    val nextBeforeThreadSequence: Long?, val observationsJson: String, val metadataError: String? = null,
    val observedMessageIds: Set<String> = emptySet(), val observedAuthentication: ServerMemberAuthentication? = null)
internal data class ServerMessageSendResult(val thread: ServerThread, val message: ServerMessage)
internal enum class ServerActorKind { HUMAN, AI, UNKNOWN }
internal data class ServerRosterPage(val kinds: Map<String, ServerActorKind>, val nextAfterActorId: String?)

internal sealed class ServerMessageTarget {
    data object PublicRoom : ServerMessageTarget()
    data class DirectMember(val memberId: String) : ServerMessageTarget()
    data class DirectThread(val threadId: String) : ServerMessageTarget()
    data class Group(val threadId: String) : ServerMessageTarget()

    fun json(): JSONObject = when (this) {
        PublicRoom -> JSONObject().put("kind", "public_room")
        is DirectMember -> JSONObject().put("kind", "direct_member").put("member_id", serverHex(memberId))
        is DirectThread -> JSONObject().put("kind", "direct_thread").put("thread_id", serverHex(threadId))
        is Group -> JSONObject().put("kind", "group").put("thread_id", serverHex(threadId))
    }
}

internal enum class ServerMemberAction(val wire: String) {
    SESSION_LIST("conversation.session_list"), SESSION_CREATE("conversation.session_create"),
    SESSION_RENAME("conversation.session_rename"), SESSION_CLOSE("conversation.session_close"),
    DIRECTORY("conversation.directory"), GUEST_AI_DIRECTORY("conversation.guest_ai_directory"),
    THREADS("conversation.threads_list"), MESSAGES("conversation.messages_list"),
    THREAD_MEMBERS("conversation.thread_members"), SEND("conversation.message_send"),
    RECEIPT("conversation.message_receipt"), ROSTER("conversation.roster"), LIVE("conversation.live_poll"),
    READ("conversation.read_update"), PRESENCE("conversation.presence_update"),
    CONTENT_CAPABILITIES("conversation.content_capabilities"), CONTENT_MESSAGES("conversation.content_messages_list_v1"),
    CONTENT_PREPARE("conversation.content_prepare_v1"), CONTENT_SEND("conversation.content_message_send_v1"),
    CONTENT_RECEIPT("conversation.content_message_receipt_v1"),
    FILE_CAPABILITIES("conversation.file_capabilities_v1"), FILE_PREPARE("conversation.file_prepare_v1"),
    FILE_SEND("conversation.file_message_send_v1"), FILE_RECEIPT("conversation.file_message_receipt_v1"),
    FILE_METADATA("conversation.file_metadata_v1")
}

internal class ServerMemberException(val code: String, val outcomeUnknown: Boolean = false,
    cause: Throwable? = null) : RuntimeException(code, cause)

internal fun serverInvalid(code: String = "remote.capability_response_invalid"): Nothing = throw ServerMemberException(code)
internal fun serverHex(value: String, size: Int = 32): String = value.also {
    if (it.length != size || it.all { c -> c == '0' } || it.any { c -> c !in '0'..'9' && c !in 'a'..'f' }) serverInvalid()
}

/** Mirror the shared Server conversation validators, not PDI's differently shaped messages. */
internal object ServerMemberProtocol {
    const val CONTENT_ID = "server.conversation"
    const val MAX_RESULT_BYTES = 176 * 1024
    private val messageFields = setOf("message_id", "thread_id", "author_member_id", "author_display_name",
        "author_role_id", "author_role_label", "author_role_kind", "reply_to_message_id", "body_text",
        "thread_sequence", "workspace_event_sequence", "created_at_unix_ms")

    fun keys(value: JSONObject, required: Set<String>, optional: Set<String> = emptySet()) {
        val actual = value.keys().asSequence().toSet()
        if (!actual.containsAll(required) || !actual.all { it in required || it in optional }) serverInvalid()
    }

    fun text(value: JSONObject, key: String, max: Int, empty: Boolean = false): String {
        val raw = value.opt(key)
        if (raw !is String) serverInvalid()
        validateText(raw, max, empty)
        return raw
    }

    fun validateText(raw: String, max: Int, empty: Boolean = false) {
        if ((!empty && raw.isBlank()) || raw.codePointCount(0, raw.length) > max ||
            raw.codePoints().anyMatch { Character.isISOControl(it) } || !validUnicode(raw)) serverInvalid()
    }

    private fun validUnicode(raw: String): Boolean {
        var index = 0
        while (index < raw.length) {
            val c = raw[index++]
            if (Character.isHighSurrogate(c)) {
                if (index >= raw.length || !Character.isLowSurrogate(raw[index++])) return false
            } else if (Character.isLowSurrogate(c)) return false
        }
        return true
    }

    fun number(value: JSONObject, key: String, positive: Boolean = false): Long {
        val raw = value.opt(key)
        if (raw !is Int && raw !is Long) serverInvalid()
        return (raw as Number).toLong().also { if (it < 0 || positive && it == 0L) serverInvalid() }
    }

    fun nullableNumber(value: JSONObject, key: String, positive: Boolean = false): Long? =
        if (value.isNull(key)) null else number(value, key, positive)

    fun hex(value: JSONObject, key: String, size: Int = 32): String = serverHex(text(value, key, size), size)
    fun nullableHex(value: JSONObject, key: String): String? = if (value.isNull(key)) null else hex(value, key)
    fun nullableText(value: JSONObject, key: String, max: Int): String? = if (value.isNull(key)) null else text(value, key, max)
    fun role(value: JSONObject, key: String): String = text(value, key, 64).also {
        if (!it.matches(Regex("[a-z0-9_]{1,64}"))) serverInvalid()
    }
    fun boolean(value: JSONObject, key: String): Boolean = (value.opt(key) as? Boolean) ?: serverInvalid()
    fun objectAt(value: JSONObject, key: String): JSONObject = value.optJSONObject(key) ?: serverInvalid()
    private fun array(value: JSONObject, key: String, max: Int): List<JSONObject> {
        val raw = value.optJSONArray(key) ?: serverInvalid()
        if (raw.length() > max) serverInvalid()
        return (0 until raw.length()).map { raw.optJSONObject(it) ?: serverInvalid() }
    }

    fun session(value: JSONObject): ServerMemberSession {
        keys(value, setOf("owner_handle", "native_generation", "epoch", "server_id", "workspace_id", "member_id", "person_id",
            "device_id", "display_name", "member_display_name", "member_role_id", "member_role_display_name", "workspace_page"),
            setOf("verified_authentication"))
        val source = ServerMemberSource(hex(value, "server_id"), hex(value, "workspace_id"), hex(value, "member_id"),
            hex(value, "person_id", 64), hex(value, "device_id"))
        val page = objectAt(value, "workspace_page")
        val display = text(value, "display_name", 128)
        if (text(page, "workspace_id", 256) != source.workspaceId || text(page, "kind", 32) != "server" ||
            number(page, "schema_version") != 1L) serverInvalid()
        text(page, "display_name", 128)
        if (page.toString().toByteArray(Charsets.UTF_8).size > MAX_RESULT_BYTES) serverInvalid()
        val session = ServerMemberSession(hex(value, "owner_handle"), number(value, "native_generation", true), source,
            display, nullableText(value, "member_display_name", 128),
            if (value.isNull("member_role_id")) null else role(value, "member_role_id"),
            nullableText(value, "member_role_display_name", 128), page.toString(), number(value, "epoch", true))
        return session.copy(authentication = authentication(value, session))
    }

    fun authentication(value: JSONObject, expected: ServerMemberSession): ServerMemberAuthentication? {
        if (hex(value, "owner_handle") != expected.ownerHandle ||
            number(value, "native_generation", true) != expected.nativeGeneration ||
            number(value, "epoch", true) != expected.epoch) serverInvalid("server_member.source_changed")
        if (!value.has("verified_authentication")) return null
        val observation = objectAt(value, "verified_authentication")
        keys(observation, setOf("generation", "granted_capabilities_bits", "server_id", "workspace_id", "member_id", "person_id", "device_id"))
        val source = ServerMemberSource(hex(observation, "server_id"), hex(observation, "workspace_id"), hex(observation, "member_id"),
            hex(observation, "person_id", 64), hex(observation, "device_id"))
        if (source != expected.source) serverInvalid("server_member.source_changed")
        val bits = number(observation, "granted_capabilities_bits").also { if (it > 255) serverInvalid() }
        return ServerMemberAuthentication(expected.ownerHandle, expected.nativeGeneration, expected.epoch, source,
            number(observation, "generation", true), bits.toInt())
    }

    fun data(value: JSONObject, expected: ServerMemberSession, action: ServerMemberAction): JSONObject {
        keys(value, setOf("owner_handle", "native_generation", "epoch", "result"), setOf("verified_authentication"))
        if (text(value, "owner_handle", 256) != expected.ownerHandle ||
            number(value, "native_generation", true) != expected.nativeGeneration ||
            number(value, "epoch", true) != expected.epoch) serverInvalid("server_member.source_changed")
        val result = objectAt(value, "result")
        keys(result, setOf("content_id", "action", "data"))
        if (text(result, "content_id", 128) != CONTENT_ID || text(result, "action", 128) != action.wire) serverInvalid()
        val data = objectAt(result, "data")
        if (data.toString().toByteArray(Charsets.UTF_8).size > MAX_RESULT_BYTES) serverInvalid()
        authentication(value, expected)
        return data
    }

    private fun member(value: JSONObject, self: String): ServerConversationMember {
        keys(value, setOf("member_id", "display_name", "role_id", "role_label", "is_self", "presence"))
        val id = hex(value, "member_id")
        val isSelf = boolean(value, "is_self")
        if (isSelf != (id == self)) serverInvalid()
        return ServerConversationMember(id, text(value, "display_name", 128), role(value, "role_id"),
            text(value, "role_label", 128), isSelf, if (value.isNull("presence")) null else presence(objectAt(value, "presence")))
    }

    private fun presence(value: JSONObject): ServerPresence {
        keys(value, setOf("state", "status_text", "updated_at_unix_ms", "expires_at_unix_ms"), setOf("pixel_room"))
        val state = text(value, "state", 16)
        if (state !in setOf("available", "focusing", "busy", "away")) serverInvalid()
        val updated = number(value, "updated_at_unix_ms", true)
        val expires = number(value, "expires_at_unix_ms", true)
        if (expires < updated || expires - updated !in 10_000L..300_000L) serverInvalid()
        val pixel = if (value.isNull("pixel_room")) null else objectAt(value, "pixel_room").let {
            keys(it, setOf("x_per_mille", "y_per_mille", "activity", "furniture_id"))
            val x = number(it, "x_per_mille"); val y = number(it, "y_per_mille")
            val activity = text(it, "activity", 16); val furniture = nullableText(it, "furniture_id", 16)
            if (x !in 70L..930L || y !in 480L..840L || activity !in setOf("moving", "status", "furniture") ||
                (activity == "furniture") != (furniture != null) ||
                furniture != null && furniture !in setOf("bookshelf", "desk", "sofa", "tea_table")) serverInvalid()
            ServerPixelPresence(x, y, activity, furniture)
        }
        return ServerPresence(state, text(value, "status_text", 80, true), updated, expires, pixel)
    }

    private fun ordered(ids: List<String>, after: String?, next: String?) {
        if (ids.zipWithNext().any { it.first >= it.second } || after != null && ids.any { it <= after } ||
            next != null && next != ids.lastOrNull()) serverInvalid()
    }

    private fun businessAccountDisplay(value: Any?): String? {
        val raw = value as? String ?: return null
        // Match Desktop isVisible(value, 128), including ECMAScript trim whitespace.
        if (raw.codePointCount(0, raw.length) > 128 || raw.all {
            when (it.code) {
                0x0009, 0x000A, 0x000B, 0x000C, 0x000D, 0x0020, 0x00A0, 0x1680,
                in 0x2000..0x200A, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF -> true
                else -> false
            }
        } || raw.any { it.code < 32 || it.code == 127 }) return null
        return raw
    }

    fun directory(data: JSONObject, session: ServerMemberSession, after: String?, limit: Int): ServerDirectoryPage {
        keys(data, setOf("directory"), setOf("current_business_account_id"))
        val page = objectAt(data, "directory")
        keys(page, setOf("members", "next_after_member_id", "public_history_visibility"))
        val members = array(page, "members", limit).map { member(it, session.source.memberId) }
        val next = nullableHex(page, "next_after_member_id")
        ordered(members.map { it.memberId }, after, next)
        val visibility = text(page, "public_history_visibility", 64)
        if (visibility != "all_active_members") serverInvalid()
        val account = businessAccountDisplay(data.opt("current_business_account_id"))
        return ServerDirectoryPage(members.toList(), next, visibility, account)
    }

    fun roster(data: JSONObject, session: ServerMemberSession, after: String?, limit: Int): ServerRosterPage {
        keys(data, setOf("roster"))
        val page = objectAt(data, "roster")
        keys(page, setOf("version", "server_id", "workspace_id", "audience", "source_now_unix_ms", "entries", "next_after_actor_id"))
        if (number(page, "version") != 1L || hex(page, "server_id") != session.source.serverId ||
            hex(page, "workspace_id") != session.source.workspaceId || text(page, "audience", 32) != "current_projection") serverInvalid()
        number(page, "source_now_unix_ms", true)
        val kinds = array(page, "entries", limit).associate { entry ->
            keys(entry, setOf("actor_id", "display_name", "is_self", "connection", "source"))
            val id = hex(entry, "actor_id")
            text(entry, "display_name", 128)
            if (boolean(entry, "is_self") != (id == session.source.memberId)) serverInvalid()
            val source = objectAt(entry, "source")
            val kind = when (text(source, "kind", 32)) {
                "member" -> { if (hex(source, "member_id") != id || text(source, "status", 32) != "active") serverInvalid(); ServerActorKind.HUMAN }
                "guest_ai", "native_software", "host_framework" -> ServerActorKind.AI
                else -> serverInvalid()
            }
            id to kind
        }
        val next = nullableHex(page, "next_after_actor_id")
        ordered(kinds.keys.toList(), after, next)
        return ServerRosterPage(kinds, next)
    }

    fun live(data: JSONObject, session: ServerMemberSession, threadId: String): String {
        keys(data, setOf("projection"))
        val projection = objectAt(data, "projection")
        keys(projection, setOf("epoch", "event"))
        val epoch = text(projection, "epoch", 256)
        if (!projection.isNull("event")) {
            val event = objectAt(projection, "event")
            if (text(event, "workspace_id", 256) != session.source.workspaceId ||
                text(event, "conversation_id", 256) != threadId) serverInvalid()
        }
        return epoch
    }

    fun guests(data: JSONObject, after: String?, limit: Int): ServerGuestAiPage {
        keys(data, setOf("actors", "next_after_actor_id"))
        val actors = array(data, "actors", limit).map {
            keys(it, setOf("actor_id", "owner_member_id", "source_workspace_id", "display_name", "avatar_data_url", "enabled"))
            val avatar = nullableText(it, "avatar_data_url", 32_768)?.also { url ->
                val prefix = listOf("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,")
                    .firstOrNull(url::startsWith) ?: serverInvalid()
                val bytes = try { Base64.getDecoder().decode(url.substring(prefix.length)) } catch (_: Exception) { serverInvalid() }
                if (url.toByteArray(Charsets.UTF_8).size > 32_768 || bytes.isEmpty()) serverInvalid()
            }
            ServerGuestAi(hex(it, "actor_id"), hex(it, "owner_member_id"), hex(it, "source_workspace_id"),
                text(it, "display_name", 128), avatar, boolean(it, "enabled"))
        }
        val next = nullableHex(data, "next_after_actor_id")
        ordered(actors.map { it.actorId }, after, next)
        return ServerGuestAiPage(actors.toList(), next)
    }

    fun thread(value: JSONObject): ServerThread {
        keys(value, setOf("thread_id", "kind", "display_name", "peer_member_id", "peer_role_id", "peer_role_label",
            "latest_thread_sequence", "latest_workspace_event_sequence", "last_read_thread_sequence", "unread_count",
            "last_message_preview", "updated_at_unix_ms"))
        val kind = ServerThreadKind.from(text(value, "kind", 16))
        val peer = nullableHex(value, "peer_member_id")
        val peerRole = if (value.isNull("peer_role_id")) null else role(value, "peer_role_id")
        val label = nullableText(value, "peer_role_label", 128)
        if (kind == ServerThreadKind.DIRECT && (peer == null || peerRole == null || label == null) ||
            kind != ServerThreadKind.DIRECT && (peer != null || peerRole != null || label != null)) serverInvalid()
        val latest = number(value, "latest_thread_sequence"); val event = number(value, "latest_workspace_event_sequence")
        val read = number(value, "last_read_thread_sequence"); val unread = number(value, "unread_count")
        if (read > latest || unread != latest - read || (latest == 0L) != (event == 0L)) serverInvalid()
        return ServerThread(hex(value, "thread_id"), kind, text(value, "display_name", 128), peer, peerRole, label,
            latest, event, read, unread, text(value, "last_message_preview", 240, true), number(value, "updated_at_unix_ms", true))
    }

    fun threads(data: JSONObject, cursor: ServerThreadCursor?, limit: Int): ServerThreadPage {
        keys(data, setOf("thread_page"))
        val page = objectAt(data, "thread_page")
        keys(page, setOf("threads", "snapshot_workspace_event_sequence", "next_before_workspace_event_sequence", "next_before_thread_id"))
        val snapshot = number(page, "snapshot_workspace_event_sequence")
        if (cursor != null && cursor.snapshotWorkspaceEventSequence != snapshot) serverInvalid()
        val threads = array(page, "threads", limit).map(::thread)
        if (threads.map { it.threadId }.distinct().size != threads.size || threads.any { it.latestWorkspaceEventSequence > snapshot }) serverInvalid()
        fun later(a: ServerThread, b: ServerThread): Boolean = a.latestWorkspaceEventSequence > b.latestWorkspaceEventSequence ||
            a.latestWorkspaceEventSequence == b.latestWorkspaceEventSequence && a.threadId < b.threadId
        if (threads.zipWithNext().any { !later(it.first, it.second) } || cursor != null && threads.any {
            it.latestWorkspaceEventSequence > cursor.beforeWorkspaceEventSequence ||
                it.latestWorkspaceEventSequence == cursor.beforeWorkspaceEventSequence && it.threadId <= cursor.beforeThreadId }) serverInvalid()
        val sequence = nullableNumber(page, "next_before_workspace_event_sequence")
        val id = nullableHex(page, "next_before_thread_id")
        if ((sequence == null) != (id == null) || id != null &&
            (threads.lastOrNull()?.threadId != id || threads.lastOrNull()?.latestWorkspaceEventSequence != sequence)) serverInvalid()
        return ServerThreadPage(threads.toList(), snapshot,
            if (sequence == null || id == null) null else ServerThreadCursor(snapshot, sequence, id))
    }

    fun members(data: JSONObject, session: ServerMemberSession, threadId: String, after: String?, limit: Int): ServerThreadMembersPage {
        keys(data, setOf("member_page"))
        val page = objectAt(data, "member_page")
        keys(page, setOf("thread_id", "kind", "creator_member_id", "members", "next_after_member_id"))
        if (hex(page, "thread_id") != threadId) serverInvalid()
        val kind = ServerThreadKind.from(text(page, "kind", 16))
        val creator = nullableHex(page, "creator_member_id")
        if ((kind == ServerThreadKind.GROUP) != (creator != null)) serverInvalid()
        val members = array(page, "members", limit).map { member(it, session.source.memberId) }
        val next = nullableHex(page, "next_after_member_id")
        ordered(members.map { it.memberId }, after, next)
        return ServerThreadMembersPage(threadId, kind, creator, members.toList(), next)
    }

    fun body(value: String, framework: Boolean = false): String = value.also {
        if (!validUnicode(it) || it.codePointCount(0, it.length) > 4_000 || it.toByteArray(Charsets.UTF_8).size > 16_000 ||
            if (framework) it.isEmpty() else it.isBlank() || it.codePoints().anyMatch { c ->
                Character.isISOControl(c) && c != 9 && c != 10 && c != 13 }) serverInvalid()
    }

    fun message(value: JSONObject): ServerMessage {
        if (!value.keys().asSequence().toSet().containsAll(messageFields)) serverInvalid()
        val role = role(value, "author_role_id")
        val roleKind = text(value, "author_role_kind", 32)
        if (roleKind !in setOf("core_administrator", "administrator", "member", "custom")) serverInvalid()
        val rawBody = value.opt("body_text") as? String ?: serverInvalid()
        val extensions = JSONObject()
        value.keys().asSequence().filter { it !in messageFields }.forEach { extensions.put(it, value.get(it)) }
        return ServerMessage(hex(value, "message_id"), hex(value, "thread_id"), hex(value, "author_member_id"),
            text(value, "author_display_name", 128), role, text(value, "author_role_label", 128), roleKind,
            nullableHex(value, "reply_to_message_id"), body(rawBody, role == "framework"), number(value, "thread_sequence", true),
            number(value, "workspace_event_sequence", true), number(value, "created_at_unix_ms", true), extensions.toString())
    }

    fun messages(data: JSONObject, threadId: String, before: Long?, limit: Int): ServerMessagePage =
        readMessagePage(data, threadId, before, limit, guestParts = false)

    private fun readMessagePage(data: JSONObject, threadId: String, before: Long?, limit: Int, guestParts: Boolean): ServerMessagePage {
        keys(data, setOf("message_page"), setOf("framework_runs", "runs_next_cursor", "run_request_ids", "framework_state_error", "message_parts"))
        val page = objectAt(data, "message_page")
        keys(page, setOf("thread_id", "messages", "next_before_thread_sequence"))
        if (hex(page, "thread_id") != threadId) serverInvalid()
        val messages = array(page, "messages", limit).map(::message)
        if (messages.map { it.messageId }.distinct().size != messages.size ||
            messages.any { it.threadId != threadId || before != null && it.threadSequence >= before } ||
            messages.zipWithNext().any { it.first.threadSequence >= it.second.threadSequence ||
                it.first.workspaceEventSequence >= it.second.workspaceEventSequence }) serverInvalid()
        val next = nullableNumber(page, "next_before_thread_sequence", true)
        if (next != null && next != messages.firstOrNull()?.threadSequence) serverInvalid()
        val observations = JSONObject()
        data.keys().asSequence().filter { it != "message_page" && it != "message_parts" }.forEach { observations.put(it, data.get(it)) }
        val parts = data.optJSONObject("message_parts")
        val projected = messages.map { message ->
            if (guestParts || message.authorRoleId == "framework")
                message.copy(responsePart = message.readResponsePart(parts?.optJSONObject(message.messageId)))
            else message
        }
        return ServerMessagePage(threadId, projected, next, observations.toString())
    }

    fun contentMessages(data: JSONObject, threadId: String, before: Long?, limit: Int): ServerMessagePage {
        keys(data, setOf("message_page"), setOf("message_parts"))
        val page = objectAt(data, "message_page")
        keys(page, setOf("version", "thread_id", "messages", "next_before_thread_sequence"))
        if (number(page, "version") != 1L) serverInvalid()
        val content = LinkedHashMap<String, WorkspaceContent>()
        val legacy = JSONArray()
        for (row in array(page, "messages", limit)) {
            keys(row, setOf("message", "content"))
            val message = objectAt(row, "message")
            val value = try { WorkspaceContent.from(objectAt(row, "content")) }
                catch (failure: Exception) { throw ServerMemberException("server_member.response_invalid", cause = failure) }
            val id = hex(message, "message_id")
            if (message.opt("body_text") != WorkspaceContentProtocol.legacyBody(value.value()) || content.put(id, value) != null) serverInvalid()
            legacy.put(message)
        }
        val result = readMessagePage(JSONObject().put("message_page", JSONObject().put("thread_id", page.get("thread_id"))
            .put("messages", legacy).put("next_before_thread_sequence", page.get("next_before_thread_sequence")))
            .put("message_parts", data.optJSONObject("message_parts")), threadId, before, limit, guestParts = true)
        return result.copy(messages = result.messages.map { it.copy(content = content.getValue(it.messageId)) })
    }

    fun sent(data: JSONObject, session: ServerMemberSession, target: ServerMessageTarget, text: String,
        reply: String?): ServerMessageSendResult {
        keys(data, setOf("result"))
        val value = objectAt(data, "result")
        keys(value, setOf("thread", "message"))
        val thread = thread(objectAt(value, "thread")); val message = message(objectAt(value, "message"))
        if (thread.threadId != message.threadId || thread.latestThreadSequence != message.threadSequence ||
            thread.latestWorkspaceEventSequence != message.workspaceEventSequence ||
            message.authorMemberId != session.source.memberId || message.bodyText != text || message.replyToMessageId != reply) serverInvalid()
        when (target) {
            ServerMessageTarget.PublicRoom -> if (thread.kind != ServerThreadKind.PUBLIC_ROOM) serverInvalid()
            is ServerMessageTarget.DirectMember -> if (thread.kind != ServerThreadKind.DIRECT || thread.peerMemberId != target.memberId) serverInvalid()
            is ServerMessageTarget.DirectThread -> if (thread.kind != ServerThreadKind.DIRECT || thread.threadId != target.threadId) serverInvalid()
            is ServerMessageTarget.Group -> if (thread.kind != ServerThreadKind.GROUP || thread.threadId != target.threadId) serverInvalid()
        }
        return ServerMessageSendResult(thread, message)
    }
    fun contentSent(data: JSONObject, session: ServerMemberSession, target: ServerMessageTarget, text: String,
        reply: String?, expected: WorkspaceContent): ServerMessageSendResult {
        keys(data, setOf("result"))
        val value = objectAt(data, "result"); keys(value, setOf("version", "thread", "message"))
        if (number(value, "version") != 1L) serverInvalid()
        val row = objectAt(value, "message"); keys(row, setOf("message", "content"))
        val content = WorkspaceContent.from(objectAt(row, "content"))
        if (content != expected || WorkspaceContentProtocol.legacyBody(content.value()) != text) serverInvalid()
        val result = sent(JSONObject().put("result", JSONObject().put("thread", value.get("thread")).put("message", row.get("message"))),
            session, target, text, reply)
        return result.copy(message = result.message.copy(content = content))
    }
}
