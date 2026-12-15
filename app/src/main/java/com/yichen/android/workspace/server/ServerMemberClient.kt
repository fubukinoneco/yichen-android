package com.yichen.android.workspace.server

import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale

internal enum class ServerNativeOperation(val wire: String) {
    PREPARE("join_prepare"), SUBMIT("join_submit"), PASSWORD("connect_password"), REFRESH("connect_refresh"),
    RESTORE("restore"), STATUS("registration_status"), INVOKE("invoke"), KEEPALIVE("keepalive"), CLOSE("close"), MEDIA_DOWNLOAD("media_download"), MEDIA_UPLOAD("media_upload"),
    FILE_DOWNLOAD("file_download"), FILE_UPLOAD("file_upload")
}
internal interface ServerMemberNativePort {
    fun call(operation: ServerNativeOperation, payload: JSONObject, accountPassword: ByteArray = byteArrayOf(),
        joinPassword: ByteArray = byteArrayOf()): JSONObject
}
internal data class ServerRegistrationField(val id: String, val title: String, val description: String,
    val required: Boolean, val longText: Boolean, val order: Long)
internal data class ServerRegistrationPolicy(val revision: Long, val passwordRequired: Boolean,
    val fields: List<ServerRegistrationField>)
internal data class ServerPrepared(val ownerHandle: String, val nativeGeneration: Long, val epoch: Long,
    val serverId: String, val workspaceId: String, val displayName: String, val policy: ServerRegistrationPolicy)
internal data class ServerRegistrationStatus(val ownerHandle: String, val nativeGeneration: Long, val epoch: Long,
    val state: String, val applicationId: String?, val retryAfterUnixMillis: Long?, val pollAfterUnixMillis: Long?,
    val serverId: String?, val workspaceId: String?, val displayName: String?) {
    val limited get() = state == "submitted" && applicationId == null && retryAfterUnixMillis != null
}
internal sealed class ServerConnectionResult {
    data class Connected(val session: ServerMemberSession) : ServerConnectionResult()
    data class Waiting(val status: ServerRegistrationStatus) : ServerConnectionResult()
}

/** Fixed private ABI adapter. It never accepts card/session/current JSON supplied by a page. */
internal class ServerMemberClient(private val native: ServerMemberNativePort,
    private val locatorValidator: (String) -> Unit) : ServerMemberPort {
    private fun call(operation: ServerNativeOperation, payload: JSONObject, password: ByteArray = byteArrayOf(),
        joinPassword: ByteArray = byteArrayOf(), mutationId: String? = null): JSONObject {
        val mayWrite = mutationId != null || operation == ServerNativeOperation.SUBMIT
        val raw = ServerMemberDiagnostics.stage("native_call") {
            native.call(operation, payload, password, joinPassword).also { result ->
                try { ServerMemberDiagnostics.native(result) } catch (failure: Exception) {
                    throw ServerMemberException("server_member.response_invalid", mayWrite, failure)
                }
                if (result.opt("ok") == false) throw ServerMemberException(
                    (result.opt("error") as? String)?.takeIf { it.matches(Regex("[a-z][a-z0-9_.-]{1,160}")) }
                        ?: "server_member.operation_failed", result.opt("effect") == "unknown" || result.opt("error") == "transfer.effect_uncertain" || mayWrite &&
                        !(result.opt("effect") == "no_effect" && (mutationId == null || result.opt("mutation_id") == mutationId)))
            }
        }
        if (raw.opt("ok") == false) {
            val code = (raw.opt("error") as? String)?.takeIf { it.matches(Regex("[a-z][a-z0-9_.-]{1,160}")) }
                ?: "server_member.operation_failed"
            val noEffect = raw.opt("effect") == "no_effect" &&
                (mutationId == null || raw.opt("mutation_id") == mutationId)
            throw ServerMemberException(code, raw.opt("effect") == "unknown" || code == "transfer.effect_uncertain" || mayWrite && !noEffect)
        }
        if (raw.opt("ok") != true || raw.optJSONObject("result") == null)
            throw ServerMemberException("server_member.response_invalid", mayWrite)
        return raw.getJSONObject("result")
    }
    fun prepare(invitationCode: String, locator: String? = null): ServerPrepared {
        require(invitationCode.isNotBlank() && invitationCode.toByteArray(Charsets.UTF_8).size <= 384 * 1024)
        val payload = JSONObject().put("invitation_code", invitationCode)
        locator?.let {
            try { locatorValidator(it) } catch (failure: Exception) {
                throw ServerMemberException("server_member.locator_invalid", cause = failure)
            }
            payload.put("locator", it)
        }
        return prepared(call(ServerNativeOperation.PREPARE, payload))
    }
    fun password(prepared: ServerPrepared, accountName: String, password: ByteArray): ServerConnectionResult =
        connection(call(ServerNativeOperation.PASSWORD, selector(prepared).put("account_name", normalizedAccountName(accountName)), password), prepared)
    fun refresh(prepared: ServerPrepared, status: Boolean = false): ServerConnectionResult =
        connection(call(if (status) ServerNativeOperation.STATUS else ServerNativeOperation.REFRESH, selector(prepared)), prepared)
    fun registrationStatus(previous: ServerRegistrationStatus): ServerConnectionResult {
        val value = call(ServerNativeOperation.STATUS, JSONObject().put("owner_handle", previous.ownerHandle).put("epoch", previous.epoch))
        val result = connection(value, null)
        if (ServerMemberProtocol.hex(value, "owner_handle") != previous.ownerHandle ||
            ServerMemberProtocol.number(value, "native_generation", true) != previous.nativeGeneration ||
            ServerMemberProtocol.number(value, "epoch", true) != previous.epoch) serverInvalid("server_member.source_changed")
        return result
    }
    fun restore(serverId: String, workspaceId: String): ServerConnectionResult = connection(call(ServerNativeOperation.RESTORE,
        JSONObject().put("server_id", serverHex(serverId)).put("workspace_id", serverHex(workspaceId))), null)
    fun submit(prepared: ServerPrepared, nickname: String, accountName: String, answers: Map<String, String>,
        password: ByteArray, joinPassword: ByteArray): ServerRegistrationStatus {
        try { ServerMemberProtocol.validateText(nickname, 128) } catch (failure: ServerMemberException) {
            throw ServerMemberException("server_member.nickname_invalid", cause = failure)
        }
        val account = normalizedAccountName(accountName)
        val fields = prepared.policy.fields.associateBy { it.id }
        if (answers.keys.any { it !in fields }) throw ServerMemberException("server_member.registration_field_invalid")
        if (fields.values.any { it.required && answers[it.id].isNullOrBlank() })
            throw ServerMemberException("server_member.registration_field_required")
        val values = JSONArray()
        answers.toSortedMap().forEach { (id, value) ->
            val field = fields.getValue(id)
            if (value.codePointCount(0, value.length) > if (field.longText) 2_000 else 256)
                throw ServerMemberException("server_member.registration_field_too_long")
            values.put(JSONObject().put("field_id", id).put("value", value))
        }
        val value = call(ServerNativeOperation.SUBMIT, selector(prepared).put("nickname", nickname)
            .put("account_name", account).put("registration_policy_revision", prepared.policy.revision)
            .put("registration_answers", values), password, joinPassword)
        return try { status(value, prepared) } catch (failure: Exception) {
            throw ServerMemberException((failure as? ServerMemberException)?.code ?: "server_member.response_invalid",
                outcomeUnknown = true, cause = failure)
        }
    }
    override fun invoke(session: ServerMemberSession, request: ServerMemberRequest): JSONObject = call(ServerNativeOperation.INVOKE,
        JSONObject().put("owner_handle", session.ownerHandle).put("epoch", session.epoch)
            .put("call", JSONObject().put("action", request.action.wire).put("arguments", request.arguments())),
        mutationId = request.mutationId)
    fun keepalive(session: ServerMemberSession): ServerMemberAuthentication? {
        val value = call(ServerNativeOperation.KEEPALIVE, JSONObject().put("owner_handle", session.ownerHandle).put("epoch", session.epoch))
        ServerMemberProtocol.keys(value, setOf("owner_handle", "native_generation", "epoch", "result"), setOf("verified_authentication"))
        if (ServerMemberProtocol.hex(value, "owner_handle") != session.ownerHandle ||
            ServerMemberProtocol.number(value, "native_generation", true) != session.nativeGeneration ||
            ServerMemberProtocol.number(value, "epoch", true) != session.epoch ||
            ServerMemberProtocol.objectAt(value, "result").length() != 0) serverInvalid("server_member.source_changed")
        return ServerMemberProtocol.authentication(value, session)
    }
    fun close(ownerHandle: String, epoch: Long) {
        call(ServerNativeOperation.CLOSE, JSONObject().put("owner_handle", serverHex(ownerHandle)).put("epoch", epoch))
    }
    fun media(session: ServerMemberSession, message: ServerMessage, partId: String): java.io.File {
        if (partId.startsWith("file:")) return file(session, message, partId.removePrefix("file:"))
        val parts = message.content?.parts ?: throw ServerMemberException("server.media_unsupported")
        val part = (0 until parts.length()).map { parts.getJSONObject(it) }.singleOrNull {
            it.opt("part_id") == partId && it.opt("kind") == "attachment"
        } ?: serverInvalid("server_member.response_invalid")
        val ref = part.getJSONObject("attachment").getJSONObject("media_ref")
        val source = session.source
        val binding = JSONObject().put("version", 1).put("scope", JSONObject().put("kind", "server")
            .put("server_id", source.serverId).put("workspace_id", source.workspaceId))
            .put("conversation_id", message.threadId).put("message_id", message.messageId).put("media_ref", ref)
        val value = call(ServerNativeOperation.MEDIA_DOWNLOAD, JSONObject().put("owner_handle", session.ownerHandle)
            .put("epoch", session.epoch).put("binding", binding))
        ServerMemberProtocol.keys(value, setOf("owner_handle", "native_generation", "epoch", "media_ref", "local_path"))
        if (value.opt("owner_handle") != session.ownerHandle || ServerMemberProtocol.number(value, "native_generation") != session.nativeGeneration ||
            ServerMemberProtocol.number(value, "epoch") != session.epoch ||
            com.yichen.android.workspace.WorkspaceProtocol.canonical(value.getJSONObject("media_ref")) !=
            com.yichen.android.workspace.WorkspaceProtocol.canonical(ref)) serverInvalid("server_member.source_changed")
        return java.io.File(value.getString("local_path")).also { if (!it.isFile) serverInvalid("server_member.response_invalid") }
    }
    private fun file(session: ServerMemberSession, message: ServerMessage, fileId: String): java.io.File {
        val ref = message.files?.attachments?.singleOrNull { it.getJSONObject("file_ref").opt("file_id") == fileId }
            ?.getJSONObject("file_ref") ?: serverInvalid("server_member.response_invalid")
        val source = session.source
        val binding = JSONObject().put("version", 1).put("scope", JSONObject().put("kind", "server")
            .put("server_id", source.serverId).put("workspace_id", source.workspaceId))
            .put("conversation_id", message.threadId).put("message_id", message.messageId).put("file_ref", ref)
        val value = call(ServerNativeOperation.FILE_DOWNLOAD, JSONObject().put("owner_handle", session.ownerHandle)
            .put("epoch", session.epoch).put("binding", binding))
        ServerMemberProtocol.keys(value, setOf("owner_handle", "native_generation", "epoch", "file_ref", "local_path"))
        if (value.opt("owner_handle") != session.ownerHandle || ServerMemberProtocol.number(value, "native_generation") != session.nativeGeneration ||
            ServerMemberProtocol.number(value, "epoch") != session.epoch ||
            com.yichen.android.workspace.WorkspaceProtocol.canonical(value.getJSONObject("file_ref")) !=
                com.yichen.android.workspace.WorkspaceProtocol.canonical(ref)) serverInvalid("server_member.source_changed")
        return java.io.File(value.getString("local_path")).also { if (!it.isFile) serverInvalid("server_member.response_invalid") }
    }
    fun uploadFiles(session: ServerMemberSession, intent: ServerSendIntent, threadId: String) {
        if (session.source != intent.source || intent.files == null) serverInvalid("server_member.source_changed")
        for (attachment in intent.files.attachments) {
            val ref = attachment.getJSONObject("file_ref")
            val source = session.source
            val binding = JSONObject().put("version", 1).put("scope", JSONObject().put("kind", "server")
                .put("server_id", source.serverId).put("workspace_id", source.workspaceId)).put("conversation_id", serverHex(threadId))
                .put("publication", JSONObject().put("kind", "human").put("mutation_id", intent.mutationId)).put("file_ref", ref)
            val value = call(ServerNativeOperation.FILE_UPLOAD, JSONObject().put("owner_handle", session.ownerHandle).put("epoch", session.epoch).put("binding", binding))
            ServerMemberProtocol.keys(value, setOf("owner_handle", "native_generation", "epoch", "file_ref", "completed"))
            if (value.opt("owner_handle") != session.ownerHandle || ServerMemberProtocol.number(value, "native_generation") != session.nativeGeneration ||
                ServerMemberProtocol.number(value, "epoch") != session.epoch || value.opt("completed") != true ||
                com.yichen.android.workspace.WorkspaceProtocol.canonical(value.getJSONObject("file_ref")) !=
                    com.yichen.android.workspace.WorkspaceProtocol.canonical(ref)) serverInvalid("server_member.source_changed")
        }
    }
    fun uploadImages(session: ServerMemberSession, intent: ServerSendIntent, threadId: String) {
        if (session.source != intent.source || intent.content == null || intent.mediaSources.size !in 1..4) serverInvalid("server_member.source_changed")
        val source = session.source
        for (media in intent.mediaSources) {
            val ref = media.attachment.getJSONObject("media_ref")
            val binding = JSONObject().put("version", 1).put("scope", JSONObject().put("kind", "server")
                .put("server_id", source.serverId).put("workspace_id", source.workspaceId)).put("conversation_id", serverHex(threadId))
                .put("publication", JSONObject().put("kind", "human").put("mutation_id", intent.mutationId)).put("media_ref", ref)
            val arguments = JSONObject().put("owner_handle", session.ownerHandle).put("epoch", session.epoch).put("binding", binding)
            if (!media.isSticker) arguments.put("selected_image", true)
            val value = call(ServerNativeOperation.MEDIA_UPLOAD, arguments)
            ServerMemberProtocol.keys(value, setOf("owner_handle", "native_generation", "epoch", "media_ref", "completed"))
            if (value.opt("owner_handle") != session.ownerHandle || ServerMemberProtocol.number(value, "native_generation") != session.nativeGeneration ||
                ServerMemberProtocol.number(value, "epoch") != session.epoch || value.opt("completed") != true ||
                com.yichen.android.workspace.WorkspaceProtocol.canonical(value.getJSONObject("media_ref")) !=
                    com.yichen.android.workspace.WorkspaceProtocol.canonical(ref)) serverInvalid("server_member.source_changed")
        }
    }
    private fun selector(value: ServerPrepared) = JSONObject().put("owner_handle", value.ownerHandle).put("epoch", value.epoch)
    private fun normalizedAccountName(value: String): String = value.trim().lowercase(Locale.ROOT).also {
        if (!it.matches(Regex("[a-z0-9_.-]{3,64}"))) throw ServerMemberException("server_member.account_name_invalid")
    }
    private fun connection(value: JSONObject, expected: ServerPrepared?): ServerConnectionResult = ServerMemberDiagnostics.stage("dto_parse") { if (value.has("state"))
        ServerConnectionResult.Waiting(status(value, expected)) else {
        val session = ServerMemberProtocol.session(value)
        if (expected != null && (session.ownerHandle != expected.ownerHandle || session.epoch != expected.epoch ||
                session.nativeGeneration != expected.nativeGeneration || session.source.serverId != expected.serverId ||
                session.source.workspaceId != expected.workspaceId)) serverInvalid("server_member.source_changed")
        ServerConnectionResult.Connected(session)
    } }
    private fun status(value: JSONObject, expected: ServerPrepared?): ServerRegistrationStatus =
        ServerMemberDiagnostics.stage("dto_parse") { parseStatus(value, expected) }
    private fun parseStatus(value: JSONObject, expected: ServerPrepared?): ServerRegistrationStatus {
        ServerMemberProtocol.keys(value, setOf("owner_handle", "native_generation", "epoch", "state"),
            setOf("application_id", "retry_after_unix_ms", "poll_after_unix_ms", "server_id", "workspace_id", "display_name"))
        val handle = ServerMemberProtocol.hex(value, "owner_handle")
        val generation = ServerMemberProtocol.number(value, "native_generation", true)
        val epoch = ServerMemberProtocol.number(value, "epoch", true)
        if (expected != null && (handle != expected.ownerHandle || generation != expected.nativeGeneration || epoch != expected.epoch))
            serverInvalid("server_member.source_changed")
        val state = ServerMemberProtocol.text(value, "state", 32)
        if (state !in setOf("submitted", "pending_review", "approved", "rejected", "expired", "withdrawn")) serverInvalid()
        val serverId = ServerMemberProtocol.nullableHex(value, "server_id")
        val workspaceId = ServerMemberProtocol.nullableHex(value, "workspace_id")
        val displayName = ServerMemberProtocol.nullableText(value, "display_name", 128)
        if (listOf(serverId, workspaceId, displayName).count { it != null } !in setOf(0, 3) || expected != null && serverId != null &&
            (serverId != expected.serverId || workspaceId != expected.workspaceId || displayName != expected.displayName)) serverInvalid()
        return ServerRegistrationStatus(handle, generation, epoch, state, ServerMemberProtocol.nullableHex(value, "application_id"),
            ServerMemberProtocol.nullableNumber(value, "retry_after_unix_ms", true),
            ServerMemberProtocol.nullableNumber(value, "poll_after_unix_ms", true), serverId, workspaceId, displayName)
    }
    private fun prepared(value: JSONObject): ServerPrepared = ServerMemberDiagnostics.stage("dto_parse") { parsePrepared(value) }
    private fun parsePrepared(value: JSONObject): ServerPrepared {
        ServerMemberProtocol.keys(value, setOf("owner_handle", "native_generation", "epoch", "server_id", "workspace_id",
            "display_name", "registration_policy"))
        val workspace = ServerMemberProtocol.hex(value, "workspace_id")
        val policy = value.getJSONObject("registration_policy")
        ServerMemberProtocol.keys(policy, setOf("schema_version", "workspace_id", "revision", "password_required", "fields"))
        if (ServerMemberProtocol.number(policy, "schema_version") != 1L || ServerMemberProtocol.hex(policy, "workspace_id") != workspace) serverInvalid()
        val rows = policy.getJSONArray("fields")
        if (rows.length() !in 1..32) serverInvalid()
        val fields = (0 until rows.length()).map { index ->
            val row = rows.getJSONObject(index)
            ServerMemberProtocol.keys(row, setOf("field_id", "title", "description", "required", "input_kind", "sort_order"))
            val id = ServerMemberProtocol.text(row, "field_id", 64)
            if (!id.matches(Regex("[a-z0-9_]{1,64}"))) serverInvalid()
            val kind = ServerMemberProtocol.text(row, "input_kind", 16)
            if (kind !in setOf("short_text", "long_text")) serverInvalid()
            val order = ServerMemberProtocol.number(row, "sort_order")
            if (order > 65535) serverInvalid()
            ServerRegistrationField(id, ServerMemberProtocol.text(row, "title", 80),
                ServerMemberProtocol.text(row, "description", 512, true), ServerMemberProtocol.boolean(row, "required"),
                kind == "long_text", order)
        }
        if (fields.map { it.id }.distinct().size != fields.size || fields.none { it.id == "user_nickname" } ||
            fields.zipWithNext().any { (a, b) -> a.order > b.order || a.order == b.order && a.id >= b.id }) serverInvalid()
        return ServerPrepared(ServerMemberProtocol.hex(value, "owner_handle"), ServerMemberProtocol.number(value, "native_generation", true),
            ServerMemberProtocol.number(value, "epoch", true), ServerMemberProtocol.hex(value, "server_id"), workspace,
            ServerMemberProtocol.text(value, "display_name", 128), ServerRegistrationPolicy(ServerMemberProtocol.number(policy, "revision", true),
                ServerMemberProtocol.boolean(policy, "password_required"), fields.sortedWith(compareBy({ it.order }, { it.id }))))
    }
}
