package com.yichen.android.workspace

import org.json.JSONObject

internal data class OnlineSessionTarget(val kind: String, val id: String) {
    fun json() = JSONObject().put("kind", kind).put("${kind}_id", id)
}

internal data class OnlineSessionRef(val authority: String, val workspace: String, val id: String) {
    fun json() = JSONObject().put("authority", authority).put("source_workspace_id", workspace).put("conversation_id", id)
}

internal data class OnlineSession(val ref: OnlineSessionRef, val target: OnlineSessionTarget, val title: String,
    val state: String, val revision: Long, val created: Long, val updated: Long,
    val send: Boolean, val rename: Boolean, val close: Boolean)

internal data class OnlineSessionPage(val sessions: List<OnlineSession>, val next: String?)

// A list request covers the whole signed-in source, not just the contact that opened it.
// The owner retains the verified rows. This UI-thread coordinator only shares reads.
internal class OnlineSessionReads(
    private val source: () -> String,
    private val projection: () -> OnlineSessionPage?,
    private val fetch: (OnlineSessionTarget, String?, (Result<OnlineSessionPage>) -> Unit) -> Unit,
    private val now: () -> Long = { System.nanoTime() / 1_000_000L },
) {
    private class Read(val source: String, val cursor: String?) {
        val listeners = mutableListOf<(Result<OnlineSessionPage>) -> Unit>()
    }
    private var active: Read? = null
    private var attempted: String? = null
    private var failure: Throwable? = null
    private var lastSuccess = 0L
    val error get() = failure?.takeIf { attempted == source() }

    fun invalidate() {
        active = null
        attempted = null
        failure = null
    }

    fun recent(): OnlineSessionPage? = projection()?.takeIf {
        attempted == source() && failure == null && active == null && now() - lastSuccess in 0L..60_000L
    }

    fun ensure(target: OnlineSessionTarget, revisit: Boolean, changed: () -> Unit) {
        if (attempted == source() && (!revisit || error != null || recent() != null || active != null)) return
        read(target, null) { changed() }
    }

    fun read(target: OnlineSessionTarget, cursor: String?, complete: (Result<OnlineSessionPage>) -> Unit) {
        val key = source()
        val existing = active
        if (existing != null && existing.source == key && existing.cursor == cursor) {
            existing.listeners.add(complete)
            return
        }
        val request = Read(key, cursor)
        request.listeners.add(complete)
        active = request
        attempted = key
        fetch(target, cursor) { result ->
            if (active !== request) return@fetch
            active = null
            if (source() != key) { invalidate(); return@fetch }
            // Never promote a raw page after the owner has discarded its authority.
            val verified = result.mapCatching { checkNotNull(projection()) }
            failure = verified.exceptionOrNull()
            if (verified.isSuccess) lastSuccess = now()
            request.listeners.forEach { it(verified) }
        }
    }
}

internal object OnlineSessionProtocol {
    val mutations = setOf("session_create", "session_rename", "session_close")
    val operations = mutations + "session_list"
    private val hex = Regex("[0-9a-f]{32}")
    private fun demand(valid: Boolean) { if (!valid) WorkspaceProtocol.fail() }
    private fun keys(value: JSONObject, vararg expected: String) =
        demand(value.keys().asSequence().toSet() == expected.toSet())
    private fun obj(value: JSONObject, key: String) = value.optJSONObject(key) ?: WorkspaceProtocol.fail()
    private fun str(value: JSONObject, key: String) = value.opt(key) as? String ?: WorkspaceProtocol.fail()
    private fun bool(value: JSONObject, key: String) = value.opt(key) as? Boolean ?: WorkspaceProtocol.fail()
    private fun id(value: JSONObject, key: String) = str(value, key).also { demand(hex.matches(it)) }
    private fun num(value: JSONObject, key: String) = WorkspaceProtocol.integer(value, key).also { demand(it > 0) }
    fun title(raw: String) = raw.trim { it in '\u0009'..'\u000d' || it == '\u0020' || it == '\u0085' ||
        it == '\u00a0' || it == '\u1680' || it in '\u2000'..'\u200a' || it == '\u2028' || it == '\u2029' ||
        it == '\u202f' || it == '\u205f' || it == '\u3000' }.also { value ->
        if (value.isEmpty() || '\u0000' in value || value.codePointCount(0, value.length) > 128 ||
            value.codePoints().anyMatch { it in 0xd800..0xdfff }) WorkspaceProtocol.fail("session_title_invalid")
    }
    private fun name(value: JSONObject) = str(value, "title").also { demand(title(it) == it) }
    private fun cursor(value: JSONObject, key: String) = if (value.has(key) && value.isNull(key)) null
        else id(value, key)
    private fun target(value: JSONObject, authority: String): OnlineSessionTarget {
        val kind = if (authority == "personal") "actor" else "member"
        keys(value, "kind", "${kind}_id")
        demand(str(value, "kind") == kind)
        return OnlineSessionTarget(kind, id(value, "${kind}_id"))
    }
    private fun ref(value: JSONObject, authority: String, workspace: String?): OnlineSessionRef {
        keys(value, "authority", "source_workspace_id", "conversation_id")
        demand(str(value, "authority") == authority)
        val actual = str(value, "source_workspace_id")
        demand(actual.isNotEmpty() && actual.toByteArray(Charsets.UTF_8).size <= 512 &&
            actual.codePoints().noneMatch { Character.isISOControl(it) || it in 0xd800..0xdfff })
        if (workspace != null && workspace != actual) WorkspaceProtocol.fail("source_mismatch")
        return OnlineSessionRef(authority, actual, id(value, "conversation_id"))
    }
    fun request(operation: String, value: JSONObject, authority: String, workspace: String? = null) {
        when (operation) {
            "session_list" -> { keys(value, "state", "cursor"); demand(str(value, "state") in setOf("open", "closed")); cursor(value, "cursor") }
            "session_create" -> { keys(value, "mutation_id", "target", "title"); id(value, "mutation_id"); target(obj(value, "target"), authority); name(value) }
            "session_rename", "session_close" -> {
                val fields = arrayOf("mutation_id", "session", "expected_revision")
                if (operation == "session_rename") { keys(value, *fields, "title"); name(value) } else keys(value, *fields)
                id(value, "mutation_id"); ref(obj(value, "session"), authority, workspace); num(value, "expected_revision")
            }
            else -> WorkspaceProtocol.fail("operation_unsupported")
        }
    }
    private fun summary(value: JSONObject, authority: String, workspace: String?): OnlineSession {
        keys(value, "session", "target", "title", "state", "revision", "created_at_unix_ms", "updated_at_unix_ms", "capabilities")
        val state = str(value, "state").also { demand(it in setOf("open", "closed")) }
        val created = num(value, "created_at_unix_ms")
        val updated = num(value, "updated_at_unix_ms")
        val caps = obj(value, "capabilities")
        keys(caps, "send", "rename", "close")
        val send = bool(caps, "send"); val rename = bool(caps, "rename"); val close = bool(caps, "close")
        demand(updated >= created && (state == "open" || !(send || rename || close)))
        return OnlineSession(ref(obj(value, "session"), authority, workspace), target(obj(value, "target"), authority),
            name(value), state, num(value, "revision"), created, updated, send, rename, close)
    }
    fun page(request: JSONObject, data: JSONObject, authority: String, workspace: String?): OnlineSessionPage {
        keys(data, "sessions", "next_cursor")
        val entries = data.optJSONArray("sessions") ?: WorkspaceProtocol.fail()
        demand(entries.length() <= 100)
        val sessions = (0 until entries.length()).map { summary(entries.optJSONObject(it) ?: WorkspaceProtocol.fail(), authority, workspace) }
        val prior = cursor(request, "cursor")
        val ids = sessions.map { it.ref.id }
        demand(sessions.all { it.state == str(request, "state") } &&
            ids.zipWithNext().all { (left, right) -> left < right } &&
            (prior == null || ids.firstOrNull()?.let { prior < it } != false))
        val next = cursor(data, "next_cursor")
        demand(next == null || next == ids.lastOrNull())
        return OnlineSessionPage(sessions, next)
    }
    fun receipt(operation: String, request: JSONObject, data: JSONObject, authority: String, workspace: String?): OnlineSession {
        keys(data, "mutation_id", "session")
        demand(id(data, "mutation_id") == id(request, "mutation_id"))
        val session = summary(obj(data, "session"), authority, workspace)
        when (operation) {
            "session_create" -> demand(session.target == target(obj(request, "target"), authority) &&
                session.state == "open" && session.title == name(request) && session.revision == 1L)
            "session_rename", "session_close" -> {
                demand(session.ref == ref(obj(request, "session"), authority, workspace) && session.revision - 1 == num(request, "expected_revision"))
                if (operation == "session_rename") demand(session.state == "open" && session.title == name(request))
                else demand(session.state == "closed")
            }
            else -> WorkspaceProtocol.fail()
        }
        return session
    }
    fun list(cursor: String?) = JSONObject().put("state", "open").put("cursor", cursor ?: JSONObject.NULL)
}

internal data class OnlineSessionMutation(val operation: String, val target: OnlineSessionTarget,
    val frozenRequest: String) {
    fun request() = JSONObject(frozenRequest)

    companion object {
        fun create(target: OnlineSessionTarget, title: String) = OnlineSessionMutation("session_create", target,
            JSONObject().put("mutation_id", WorkspaceProtocol.id()).put("target", target.json())
                .put("title", OnlineSessionProtocol.title(title)).toString())
        fun edit(session: OnlineSession, title: String?) = OnlineSessionMutation(
            if (title == null) "session_close" else "session_rename", session.target,
            JSONObject().put("mutation_id", WorkspaceProtocol.id()).put("session", session.ref.json())
                .put("expected_revision", session.revision).also { request ->
                    title?.let { request.put("title", OnlineSessionProtocol.title(it)) }
                }.toString())
    }
}

internal data class OnlineSessionPendingWrite(val mutation: OnlineSessionMutation, val attemptId: String?) {
    fun json() = JSONObject().put("operation", mutation.operation).put("request", mutation.frozenRequest)
        .put("attempt_id", attemptId ?: JSONObject.NULL).toString()

    companion object {
        fun read(raw: String, target: OnlineSessionTarget): OnlineSessionPendingWrite {
            val value = JSONObject(raw)
            return OnlineSessionPendingWrite(
                OnlineSessionMutation(value.getString("operation"), target, value.getString("request")),
                value.opt("attempt_id") as? String)
        }
    }
}

internal enum class OnlineSessionAttemptOutcome { VERIFIED_RECEIPT, NO_EFFECT_THIS_ATTEMPT, UNKNOWN }

internal class OnlineSessionWriteAttempt private constructor(
    val entry: OnlineSessionPendingWrite, private val replay: Boolean,
) {
    fun resolves(latest: OnlineSessionPendingWrite?, outcome: OnlineSessionAttemptOutcome): Boolean =
        latest?.mutation == entry.mutation && when (outcome) {
            OnlineSessionAttemptOutcome.VERIFIED_RECEIPT -> true
            OnlineSessionAttemptOutcome.NO_EFFECT_THIS_ATTEMPT -> !replay && latest.attemptId == entry.attemptId
            OnlineSessionAttemptOutcome.UNKNOWN -> false
        }

    companion object {
        fun start(mutation: OnlineSessionMutation, previous: OnlineSessionPendingWrite?): OnlineSessionWriteAttempt? {
            if (previous != null && previous.mutation != mutation) return null
            return OnlineSessionWriteAttempt(OnlineSessionPendingWrite(mutation, WorkspaceProtocol.id()), previous != null)
        }
    }
}

internal class OnlineSessionDirectory {
    // Scoped to the active authenticated source and target, including across page refreshes.
    private val observed = mutableMapOf<OnlineSessionRef, OnlineSession>()
    var rows: List<OnlineSession> = emptyList()
        private set

    fun applyReceipt(receipt: OnlineSession) {
        val known = observed[receipt.ref]
        if (known != null && (known.state == "closed" || known.revision > receipt.revision ||
                known.revision == receipt.revision && receipt.state == "open")) return
        // Replayed mutation receipts can advance metadata but cannot restore a prior grant.
        observed[receipt.ref] = if (known == null || receipt.state == "closed") receipt else receipt.copy(
            send = known.send && receipt.send, rename = known.rename && receipt.rename, close = known.close && receipt.close)
        project(rows.map { it.ref } + receipt.ref)
    }

    fun applyPage(page: List<OnlineSession>, append: Boolean) {
        page.forEach { row ->
            val known = observed[row.ref]
            if (known == null || known.state != "closed" && known.revision <= row.revision) {
                // The latest accepted list can change capabilities without changing metadata.
                observed[row.ref] = row
            }
        }
        project(if (append) rows.map { it.ref } + page.map { it.ref } else page.map { it.ref })
    }

    private fun project(refs: List<OnlineSessionRef>) {
        rows = refs.distinct().mapNotNull { ref -> observed[ref]?.takeIf { it.state == "open" } }
            .sortedByDescending { it.updated }
    }
}
