package com.yichen.android.workspace

import org.json.JSONArray
import org.json.JSONObject

/** Native participant identities are not AI contacts or Server member IDs. */
internal data class WorkspaceParticipantRef(val kind: String, val actorId: String,
    val deviceId: String, val workspaceId: String) {
    val key get() = "$kind\u0000$actorId\u0000$deviceId\u0000$workspaceId"
    fun json() = JSONObject().put("actor_kind", kind).put("actor_id", actorId)
        .put("source_device_id", deviceId).put("source_workspace_id", workspaceId)
    companion object {
        fun from(value: JSONObject): WorkspaceParticipantRef {
            WorkspaceGroups.fields(value, setOf("actor_kind", "actor_id", "source_device_id", "source_workspace_id"))
            val kind = WorkspaceProtocol.text(value, "actor_kind")
            if (kind !in setOf("human", "ai")) WorkspaceProtocol.fail()
            return WorkspaceParticipantRef(kind, WorkspaceGroups.hex(value, "actor_id", if (kind == "human") 64 else 32),
                WorkspaceGroups.hex(value, "source_device_id", 32), WorkspaceGroups.identifier(value, "source_workspace_id", 512))
        }
        fun native(value: JSONObject, clientVersion: String = WorkspaceProtocol.CLIENT_VERSION) = from(JSONObject().put("actor_kind", "human")
            .put("actor_id", WorkspaceOriginProtocol.nativeHumanActor(value,clientVersion)).put("source_device_id", value.get("device_id"))
            .put("source_workspace_id", value.get("source_workspace_id")))
    }
}

internal data class WorkspaceParticipant(val ref: WorkspaceParticipantRef, val name: String?, val accepting: Boolean?) {
    companion object {
        fun from(value: JSONObject): WorkspaceParticipant {
            WorkspaceGroups.fields(value, setOf("participant", "display_name", "accepting"))
            val ref = WorkspaceParticipantRef.from(value.optJSONObject("participant") ?: WorkspaceProtocol.fail())
            val name = if (value.isNull("display_name")) null else WorkspaceProtocol.text(value, "display_name", 128)
                .also { if (it.any(Character::isISOControl)) WorkspaceProtocol.fail() }
            val accepting = if (value.isNull("accepting")) null else value.opt("accepting") as? Boolean ?: WorkspaceProtocol.fail()
            if (ref.kind == "human" && accepting != null) WorkspaceProtocol.fail()
            return WorkspaceParticipant(ref, name, accepting)
        }
    }
}

/** Named-group metadata has its own projection; it never impersonates an AI profile. */
internal data class WorkspaceGroup(val conversationId: String, val name: String, val creator: WorkspaceParticipantRef,
    val memberCount: Int, val createdAtMillis: Long) {
    fun json() = JSONObject().put("conversation_id", conversationId).put("display_name", name).put("creator", creator.json())
        .put("member_count", memberCount).put("created_at_ms", createdAtMillis)
    companion object {
        fun from(value: JSONObject): WorkspaceGroup {
            WorkspaceGroups.fields(value, setOf("conversation_id", "display_name", "creator", "member_count", "created_at_ms"))
            val creator = WorkspaceParticipantRef.from(value.optJSONObject("creator") ?: WorkspaceProtocol.fail())
            val count = WorkspaceProtocol.integer(value, "member_count")
            val created = WorkspaceProtocol.integer(value, "created_at_ms")
            if (creator.kind != "human" || count !in 2..100 || created < 0) WorkspaceProtocol.fail()
            return WorkspaceGroup(WorkspaceGroups.hex(value, "conversation_id", 32), WorkspaceGroups.name(value), creator, count.toInt(), created)
        }
    }
}

internal sealed class WorkspaceGroupRequest {
    abstract val mutationId: String
    abstract val operation: String
    abstract fun json(): JSONObject
    val fingerprint get() = WorkspaceProtocol.sha256(WorkspaceProtocol.canonical(json()).toByteArray(Charsets.UTF_8))

    data class Create(override val mutationId: String, val displayName: String, val participants: List<WorkspaceParticipantRef>) : WorkspaceGroupRequest() {
        override val operation = "group_create"
        override fun json() = JSONObject().put("mutation_id", mutationId).put("display_name", displayName)
            .put("participants", JSONArray(participants.map { it.json() }))
    }
    data class Dissolve(override val mutationId: String, val conversationId: String) : WorkspaceGroupRequest() {
        override val operation = "group_dissolve"
        override fun json() = JSONObject().put("mutation_id", mutationId).put("conversation_id", conversationId)
    }
    companion object {
        fun from(operation: String, value: JSONObject): WorkspaceGroupRequest {
            // Historical journal decoder only; these operations are not transport callers.
            WorkspaceGroups.validateRequest(operation, value)
            return when (operation) {
                "group_create" -> Create(value.getString("mutation_id"), value.getString("display_name"),
                    value.getJSONArray("participants").let { refs ->
                        (0 until refs.length()).map { WorkspaceParticipantRef.from(refs.getJSONObject(it)) }
                    })
                "group_dissolve" -> Dissolve(value.getString("mutation_id"), value.getString("conversation_id"))
                else -> WorkspaceProtocol.fail("operation_unsupported")
            }
        }
    }
}

internal sealed class WorkspaceGroupReceipt {
    abstract val mutationId: String
    abstract fun json(): JSONObject
    data class Created(override val mutationId: String, val group: WorkspaceGroup) : WorkspaceGroupReceipt() {
        override fun json() = JSONObject().put("status", "created").put("mutation_id", mutationId).put("group", group.json())
    }
    data class Dissolved(override val mutationId: String, val conversationId: String, val atMillis: Long) : WorkspaceGroupReceipt() {
        override fun json() = JSONObject().put("status", "dissolved").put("mutation_id", mutationId)
            .put("conversation_id", conversationId).put("dissolved_at_ms", atMillis)
    }
    data class NotFound(override val mutationId: String) : WorkspaceGroupReceipt() {
        override fun json() = JSONObject().put("status", "not_found").put("mutation_id", mutationId)
    }
    companion object {
        fun from(value: JSONObject): WorkspaceGroupReceipt {
            val id = WorkspaceGroups.identifier(value, "mutation_id", 256)
            return when (WorkspaceProtocol.text(value, "status")) {
                "created" -> {
                    WorkspaceGroups.fields(value, setOf("status", "mutation_id", "group"))
                    Created(id, WorkspaceGroup.from(value.optJSONObject("group") ?: WorkspaceProtocol.fail()))
                }
                "dissolved" -> {
                    WorkspaceGroups.fields(value, setOf("status", "mutation_id", "conversation_id", "dissolved_at_ms"))
                    val at = WorkspaceProtocol.integer(value, "dissolved_at_ms")
                    if (at < 0) WorkspaceProtocol.fail()
                    Dissolved(id, WorkspaceGroups.hex(value, "conversation_id", 32), at)
                }
                "not_found" -> {
                    WorkspaceGroups.fields(value, setOf("status", "mutation_id")); NotFound(id)
                }
                else -> WorkspaceProtocol.fail()
            }
        }
    }
}

internal data class WorkspaceGroupPending(val identity: String, val peerId: String, val deviceId: String,
    val workspaceId: String, val creator: WorkspaceParticipantRef, val request: WorkspaceGroupRequest,
    val fingerprint: String, val createdAtMillis: Long, val state: WorkspacePublication = WorkspacePublication.PENDING_MANUAL,
    val receipt: WorkspaceGroupReceipt? = null, val error: String? = null) {
    val mutationId get() = request.mutationId
    fun receiptRequest() = JSONObject().put("mutation_id", mutationId).put("expected_request_fingerprint", fingerprint)
}

internal object WorkspaceManualGroupMutation {
    fun decision(row: WorkspaceGroupPending, receipt: WorkspaceGroupReceipt, explicitTap: Boolean, verifiedOnline: Boolean): WorkspaceReceiptDecision {
        require(row.fingerprint == row.request.fingerprint && receipt.mutationId == row.mutationId) { "workspace.receipt_mismatch" }
        when (receipt) {
            is WorkspaceGroupReceipt.Created -> {
                val request = row.request as? WorkspaceGroupRequest.Create ?: error("workspace.receipt_mismatch")
                require(receipt.group.creator == row.creator && receipt.group.name == request.displayName.trim() &&
                    receipt.group.memberCount == request.participants.size + 1) { "workspace.receipt_mismatch" }
            }
            is WorkspaceGroupReceipt.Dissolved -> {
                val request = row.request as? WorkspaceGroupRequest.Dissolve ?: error("workspace.receipt_mismatch")
                require(receipt.conversationId == request.conversationId) { "workspace.receipt_mismatch" }
            }
            is WorkspaceGroupReceipt.NotFound -> return WorkspaceReceiptDecision.WAIT
        }
        return WorkspaceReceiptDecision.CONFIRMED
    }
}

/** Mirrors conversation_personal_groups.rs and interconnect_pdi.rs, including strict typed references. */
internal object WorkspaceGroups {
    fun fields(value: JSONObject, expected: Set<String>) {
        if (value.keys().asSequence().toSet() != expected) WorkspaceProtocol.fail()
    }
    fun identifier(value: JSONObject, key: String, bytes: Int): String = WorkspaceProtocol.text(value, key, bytes).also {
        if (it.toByteArray(Charsets.UTF_8).size > bytes || it.any(Character::isISOControl)) WorkspaceProtocol.fail("request_invalid")
    }
    fun hex(value: JSONObject, key: String, length: Int): String = WorkspaceProtocol.text(value, key, length).also {
        if (!it.matches(Regex("[0-9a-f]{$length}"))) WorkspaceProtocol.fail("request_invalid")
    }
    fun name(value: JSONObject): String = WorkspaceProtocol.text(value, "display_name", 256).also {
        if (it.isBlank() || it.codePointCount(0, it.length) > 128 || it.any(Character::isISOControl)) WorkspaceProtocol.fail("request_invalid")
        WorkspaceProtocol.canonical(it)
    }
    private fun cursor(value: JSONObject) {
        if (!value.has("next_cursor")) WorkspaceProtocol.fail()
        if (!value.isNull("next_cursor")) hex(value, "next_cursor", 32)
    }
    fun validateRequest(operation: String, payload: JSONObject) {
        when (operation) {
            "participants", "groups", "group_members" -> {
                if (WorkspaceProtocol.integer(payload, "limit") !in 1..40) WorkspaceProtocol.fail("request_invalid")
                if (payload.has("cursor") && !payload.isNull("cursor")) hex(payload, "cursor", 32)
                if (operation == "group_members") hex(payload, "conversation_id", 32)
            }
            "group_create" -> {
                fields(payload, setOf("mutation_id", "display_name", "participants"))
                identifier(payload, "mutation_id", 256); name(payload)
                val refs = payload.optJSONArray("participants") ?: WorkspaceProtocol.fail("request_invalid")
                if (refs.length() !in 1..99) WorkspaceProtocol.fail("request_invalid")
                val seen = HashSet<WorkspaceParticipantRef>()
                for (index in 0 until refs.length()) {
                    if (!seen.add(WorkspaceParticipantRef.from(refs.optJSONObject(index) ?: WorkspaceProtocol.fail())))
                        WorkspaceProtocol.fail("request_invalid")
                }
            }
            "group_dissolve" -> {
                fields(payload, setOf("mutation_id", "conversation_id"))
                identifier(payload, "mutation_id", 256); hex(payload, "conversation_id", 32)
            }
            "group_receipt" -> {
                identifier(payload, "mutation_id", 256)
                if (payload.has("expected_request_fingerprint") && !payload.isNull("expected_request_fingerprint"))
                    hex(payload, "expected_request_fingerprint", 64)
            }
        }
    }
    fun validateResult(operation: String, request: JSONObject, data: JSONObject) {
        when (operation) {
            "participants", "groups", "group_members" -> {
                val members = operation != "groups"
                val name = if (members) "participants" else "groups"
                fields(data, if (operation == "group_members") setOf("conversation_id", "creator", name, "next_cursor")
                    else setOf(name, "directory_revision", "next_cursor"))
                val rows = data.optJSONArray(name) ?: WorkspaceProtocol.fail()
                if (rows.length() > WorkspaceProtocol.integer(request, "limit")) WorkspaceProtocol.fail("capacity_exceeded")
                val seen = HashSet<String>()
                for (index in 0 until rows.length()) {
                    val row = rows.optJSONObject(index) ?: WorkspaceProtocol.fail()
                    val key = if (members) WorkspaceParticipant.from(row).ref.key else WorkspaceGroup.from(row).conversationId
                    if (!seen.add(key)) WorkspaceProtocol.fail()
                }
                if (operation == "group_members") {
                    if (hex(data, "conversation_id", 32) != hex(request, "conversation_id", 32)) WorkspaceProtocol.fail()
                    if (WorkspaceParticipantRef.from(data.optJSONObject("creator") ?: WorkspaceProtocol.fail()).kind != "human") WorkspaceProtocol.fail()
                } else identifier(data, "directory_revision", 256)
                cursor(data)
            }
            else -> {
                val receipt = WorkspaceGroupReceipt.from(data)
                if (receipt.mutationId != identifier(request, "mutation_id", 256)) WorkspaceProtocol.fail("receipt_mismatch")
                when (receipt) {
                    is WorkspaceGroupReceipt.Created -> {
                        if (operation == "group_dissolve") WorkspaceProtocol.fail("receipt_mismatch")
                        if (operation == "group_create" && (receipt.group.name != request.getString("display_name").trim() ||
                            receipt.group.memberCount != request.getJSONArray("participants").length() + 1)) WorkspaceProtocol.fail("receipt_mismatch")
                    }
                    is WorkspaceGroupReceipt.Dissolved -> if (operation == "group_create" || (operation == "group_dissolve" &&
                        receipt.conversationId != request.getString("conversation_id"))) WorkspaceProtocol.fail("receipt_mismatch")
                    is WorkspaceGroupReceipt.NotFound -> if (operation != "group_receipt") WorkspaceProtocol.fail("receipt_mismatch")
                }
            }
        }
    }
}
