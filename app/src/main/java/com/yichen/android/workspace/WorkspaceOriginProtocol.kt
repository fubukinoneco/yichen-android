package com.yichen.android.workspace

import org.json.JSONArray
import org.json.JSONObject

/** Strict wire consistency only. Authority comes from the current native session and issued source. */
internal object WorkspaceOriginProtocol {
    const val CLIENT_VERSION = "yichen.pdi.client.v3"
    const val KEEPALIVE_OPERATION = "workspace.connection.keepalive"
    const val LIVE_POLL_OPERATION = "live_poll"
    const val ROSTER_OPERATION = "roster"
    const val CONTACT_GRACE_MILLIS = 20L * 60 * 1000
    private val V3_CAPABILITIES = listOf(
        "pdi.client_only.v1", "pdi.conversation.v1", "pdi.directory.v1", "pdi.pixel_ai_appearance.v1",
        "pdi.presence.v1", "pdi.profile.v1", "pdi.receipt.v1", "pdi.server_origin.v1", "pdi.standard_message.v1",
    )
    private val OPERATIONS = setOf("relay_scopes", "scope_status", "pull", "event_source", "ack", "ai_publish", "ai_receipt",
        KEEPALIVE_OPERATION, ROSTER_OPERATION)

    fun capabilities(version: String): List<String> = when (version) {
        WorkspaceProtocol.CLIENT_VERSION -> WorkspaceProtocol.CAPABILITIES
        CLIENT_VERSION -> V3_CAPABILITIES
        else -> WorkspaceProtocol.fail("incompatible")
    }

    fun handles(version: String, operation: String) = version == CLIENT_VERSION && operation in OPERATIONS

    fun humanProfileVersion(request: JSONObject): String {
        if (request.length() == 0) return WorkspaceProtocol.CLIENT_VERSION
        if (request.keys().asSequence().toSet() != setOf("client_version")) WorkspaceProtocol.fail("request_invalid")
        val version = request.opt("client_version") as? String ?: WorkspaceProtocol.fail("request_invalid")
        capabilities(version)
        return version
    }

    // Human publication and historical receipt identity stay device-scoped; relay actors are separate.
    fun nativeHumanActor(credential: JSONObject, version: String): String {
        capabilities(version)
        if (version == WorkspaceProtocol.CLIENT_VERSION) return WorkspaceProtocol.text(credential, "native_principal_id")
        val proof = JSONObject()
        for (name in listOf("person_id", "device_id", "source_workspace_id", "native_principal_id")) {
            proof.put(name, credential.opt(name) ?: invalid())
        }
        nativeAuthor(proof)
        return proof.getString("native_principal_id")
    }

    private fun invalid(): Nothing = WorkspaceProtocol.fail("protocol_invalid")
    private fun exact(value: JSONObject, vararg names: String) {
        if (value.keys().asSequence().toSet() != names.toSet()) invalid()
    }
    private fun objectAt(value: JSONObject, key: String) = value.optJSONObject(key) ?: invalid()
    private fun string(value: JSONObject, key: String, maximum: Int = 512): String =
        rawString(value, key).also { if (it.isEmpty() || it.codePointCount(0, it.length) > maximum || it.any { char -> char.code < 32 }) invalid() }
    private fun rawString(value: JSONObject, key: String): String =
        (value.opt(key) as? String ?: invalid()).also { WorkspaceProtocol.canonical(it) }
    private fun hex(value: JSONObject, key: String, size: Int): String =
        string(value, key, size).also { if (!it.matches(Regex("[0-9a-f]{$size}"))) invalid() }
    private fun same(left: Any?, right: Any?) {
        if (WorkspaceProtocol.canonical(left) != WorkspaceProtocol.canonical(right)) invalid()
    }
    private fun nullableObject(value: JSONObject, key: String, validate: (JSONObject) -> Unit): JSONObject? {
        if (!value.has(key)) invalid()
        if (value.isNull(key)) return null
        return objectAt(value, key).also(validate)
    }
    private fun digest(value: JSONObject) = WorkspaceProtocol.sha256(WorkspaceProtocol.canonical(value).toByteArray(Charsets.UTF_8))
    private fun sourceWorkspace(value: JSONObject) {
        val name = string(value, "source_workspace_id")
        if (name.toByteArray(Charsets.UTF_8).size > 512 || name.any { it.isWhitespace() || it.isISOControl() }) invalid()
    }

    fun source(value: JSONObject) {
        exact(value, "person_id", "device_id", "source_workspace_id", "software_id")
        hex(value, "person_id", 64); hex(value, "device_id", 32); sourceWorkspace(value)
        if (value.opt("software_id") != "beichen") invalid()
    }

    fun hostSource(value: JSONObject) {
        exact(value, "person_id", "device_id", "source_workspace_id")
        hex(value, "person_id", 64); hex(value, "device_id", 32); sourceWorkspace(value)
    }

    fun connectionObservation(value: JSONObject) {
        exact(value, "connection_state", "last_authenticated_contact_at_unix_ms", "connected_until_unix_ms", "source_now_unix_ms")
        val contact = WorkspaceProtocol.integer(value, "last_authenticated_contact_at_unix_ms")
        val until = WorkspaceProtocol.integer(value, "connected_until_unix_ms")
        val now = WorkspaceProtocol.integer(value, "source_now_unix_ms")
        if (contact <= 0 || contact > Long.MAX_VALUE - CONTACT_GRACE_MILLIS ||
            until != contact + CONTACT_GRACE_MILLIS || now < contact) invalid()
        when (value.opt("connection_state")) {
            "connected" -> if (now > until) invalid()
            "disconnected" -> if (now <= until) invalid()
            else -> invalid()
        }
    }

    fun livePollRequest(value: JSONObject) {
        if (value.keys().asSequence().toSet() != setOf("conversation_id", "epoch"))
            WorkspaceProtocol.fail("request_invalid")
        val conversation = value.opt("conversation_id") as? String ?: WorkspaceProtocol.fail("request_invalid")
        val epoch = value.opt("epoch") as? String ?: WorkspaceProtocol.fail("request_invalid")
        if (!conversation.matches(Regex("[0-9a-f]{32}")) || epoch.length !in 1..128 ||
            epoch.any { it.code !in 33..126 }) WorkspaceProtocol.fail("request_invalid")
    }

    /** Wire data only. The original Transport separately binds the authenticated Host workspace. */
    fun livePollResult(request: JSONObject, value: JSONObject) {
        livePollRequest(request)
        exact(value, "epoch", "event")
        if (value.opt("epoch") != request.get("epoch")) invalid()
        nullableObject(value, "event") { event ->
            exact(event, "sequence", "channel", "workspace_id", "conversation_id", "message_id", "author_id", "role", "text")
            // Rust permits positive u64; this JVM wire boundary deliberately rejects values above Long.MAX_VALUE.
            if (WorkspaceProtocol.integer(event, "sequence") <= 0 || event.opt("channel") != "personal_framework" ||
                event.opt("role") !in setOf("user", "assistant")) invalid()
            for (key in listOf("workspace_id", "conversation_id", "message_id", "author_id")) {
                val identifier = rawString(event, key)
                if (identifier.isEmpty() || identifier.toByteArray(Charsets.UTF_8).size > 256 ||
                    identifier.any { it.isISOControl() }) invalid()
            }
            if (event.get("conversation_id") != request.get("conversation_id")) invalid()
            val text = rawString(event, "text")
            if (text.codePointCount(0, text.length) > 8192 || text.all(::contractWhitespace)) invalid()
        }
    }

    // Rust char::is_whitespace (Unicode White_Space), including NEL which Java's predicate omits.
    fun contractWhitespace(value: Char): Boolean = when (value.code) {
        in 0x09..0x0d, 0x20, 0x85, 0xa0, 0x1680, in 0x2000..0x200a, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000 -> true
        else -> false
    }

    fun relayScopes(value: JSONObject) {
        exact(value, "version", "host_source_ref", "target_source_ref", "scopes")
        if (WorkspaceProtocol.integer(value, "version") != 1L) invalid()
        val host = objectAt(value, "host_source_ref").also(::hostSource)
        source(objectAt(value, "target_source_ref"))
        val scopes = value.optJSONArray("scopes") ?: invalid()
        if (scopes.length() > 2) invalid()
        val seen = HashSet<String>()
        for (index in 0 until scopes.length()) {
            val selector = scopes.optJSONObject(index) ?: invalid()
            scope(selector)
            val kind = selector.getString("kind")
            if (!seen.add(kind) || (kind == "personal" && (index != 0 ||
                    selector.get("workspace_id") != host.get("source_workspace_id")))) invalid()
        }
    }

    /** Observation is not admission authority; every actual operation still reauthorizes. */
    fun scopeStatus(value: JSONObject) {
        exact(value, "version", "host_source_ref", "target_source_ref", "personal", "server")
        if (WorkspaceProtocol.integer(value, "version") != 1L) invalid()
        val host = objectAt(value, "host_source_ref").also(::hostSource)
        val target = objectAt(value, "target_source_ref").also(::source)
        if (host.get("person_id") != target.get("person_id")) invalid()
        for (kind in listOf("personal", "server")) {
            val status = objectAt(value, kind)
            exact(status, "state", "scope", "code")
            val selector = nullableObject(status, "scope", ::scope)
            if (selector != null && (selector.get("kind") != kind || (kind == "personal" &&
                    selector.get("workspace_id") != host.get("source_workspace_id")))) invalid()
            when (status.opt("state")) {
                "eligible", "disabled" -> if (selector == null || !status.isNull("code")) invalid()
                "absent" -> if (kind != "server" || selector != null || !status.isNull("code")) invalid()
                "unavailable" -> if (status.opt("code") !in setOf("workspace.business_unavailable",
                    "workspace.source_mismatch", "workspace.access_denied", "workspace.legacy_settlement_required")) invalid()
                else -> invalid()
            }
        }
    }

    private fun nativeAuthor(value: JSONObject) {
        exact(value, "person_id", "device_id", "source_workspace_id", "native_principal_id")
        val person = hex(value, "person_id", 64)
        val device = hex(value, "device_id", 32)
        string(value, "source_workspace_id")
        val principal = hex(value, "native_principal_id", 64)
        val expected = WorkspaceProtocol.sha256(("yichen.native-device-principal.v1\u0000" + person + "\u0000" + device).toByteArray(Charsets.UTF_8))
        if (principal != expected) invalid()
    }

    fun scope(value: JSONObject) {
        when (value.opt("kind")) {
            "personal" -> { exact(value, "kind", "workspace_id"); string(value, "workspace_id") }
            "server" -> { exact(value, "kind", "server_id", "workspace_id"); hex(value, "server_id", 32); hex(value, "workspace_id", 32) }
            else -> invalid()
        }
    }

    private fun origin(value: JSONObject): JSONObject {
        if (WorkspaceProtocol.integer(value, "version") != 1L) invalid()
        hex(value, "actor_ref", 32)
        val scope = JSONObject().put("kind", value.opt("kind")).put("workspace_id", value.opt("workspace_id"))
        when (value.opt("kind")) {
            "personal" -> {
                exact(value, "version", "kind", "workspace_id", "actor_ref", "native_author", "source_ref")
                val author = nullableObject(value, "native_author", ::nativeAuthor)
                val software = nullableObject(value, "source_ref", ::source)
                if ((author == null) == (software == null)) invalid()
            }
            "server" -> {
                exact(value, "version", "kind", "server_id", "workspace_id", "actor_ref", "verified_native_owner", "source_ref")
                scope.put("server_id", value.opt("server_id"))
                if (nullableObject(value, "verified_native_owner", ::nativeAuthor) != null &&
                    nullableObject(value, "source_ref", ::source) != null) invalid()
                // Validate the nullable software arm even when the human arm is absent.
                nullableObject(value, "source_ref", ::source)
            }
            else -> invalid()
        }
        scope(scope)
        return scope
    }

    fun delivery(value: JSONObject) {
        exact(value, "scope", "recipient_actor_ref", "target_source_ref", "event_id", "event_sha256", "origin_sha256")
        scope(objectAt(value, "scope")); hex(value, "recipient_actor_ref", 32)
        source(objectAt(value, "target_source_ref")); hex(value, "event_id", 32)
        hex(value, "event_sha256", 64); hex(value, "origin_sha256", 64)
    }

    fun issued(value: JSONObject) {
        exact(value, "event", "delivery", "directory_revision")
        rawString(value, "directory_revision")
        val event = objectAt(value, "event")
        exact(event, "event_id", "actor", "conversation", "text", "timestamp_ms", "origin")
        val id = hex(event, "event_id", 32)
        val actor = objectAt(event, "actor")
        exact(actor, "kind", "account_id", "display_name")
        string(actor, "display_name", 256)
        val account = string(actor, "account_id", 64)
        if (!account.matches(Regex("(?:[0-9a-f]{32}|[0-9a-f]{64})"))) invalid()
        val conversation = objectAt(event, "conversation")
        exact(conversation, "id", "kind"); hex(conversation, "id", 32)
        if (conversation.opt("kind") !in setOf("direct", "group")) invalid()
        val body = rawString(event, "text")
        if (body.isBlank() || body.length > 4000 || body.toByteArray(Charsets.UTF_8).size > 16000 ||
            WorkspaceProtocol.integer(event, "timestamp_ms") !in 1 until 253402300800000L) invalid()
        val origin = objectAt(event, "origin")
        val scope = origin(origin)
        val native = origin.optJSONObject(if (origin.opt("kind") == "personal") "native_author" else "verified_native_owner")
        val software = origin.optJSONObject("source_ref")
        when (actor.opt("kind")) {
            "bot" -> if (native != null || software == null || account.length != 32) invalid()
            "user" -> {
                if (software != null) invalid()
                if (native != null) { if (account != native.getString("person_id")) invalid() }
                else if (origin.opt("kind") == "personal" || account != origin.getString("actor_ref")) invalid()
            }
            else -> invalid()
        }
        val delivery = objectAt(value, "delivery").also(::delivery)
        same(delivery.get("scope"), scope)
        if (id != delivery.getString("event_id") || digest(event) != delivery.getString("event_sha256") ||
            digest(origin) != delivery.getString("origin_sha256")) invalid()
    }

    private fun cursor(value: JSONObject, expectedScope: JSONObject) {
        exact(value, "version", "scope", "after_sequence")
        if (WorkspaceProtocol.integer(value, "version") != 1L ||
            !rawString(value, "after_sequence").matches(Regex("0|[1-9][0-9]*"))) invalid()
        scope(objectAt(value, "scope")); same(value.get("scope"), expectedScope)
    }

    private fun deliveries(value: JSONObject, key: String, minimum: Int): List<JSONObject> {
        val items = value.optJSONArray(key) ?: invalid()
        if (items.length() !in minimum..40) invalid()
        val seen = HashSet<String>()
        return (0 until items.length()).map { index ->
            val item = items.optJSONObject(index) ?: invalid()
            delivery(item)
            val identity = WorkspaceProtocol.canonical(item.get("scope")) + ":" + item.getString("recipient_actor_ref") + ":" + item.getString("event_id")
            if (!seen.add(identity)) invalid()
            item
        }
    }

    fun validateRequest(operation: String, value: JSONObject) {
        when (operation) {
            KEEPALIVE_OPERATION, ROSTER_OPERATION -> if (value.length() != 0) WorkspaceProtocol.fail("request_invalid")
            "relay_scopes", "scope_status" -> if (value.length() != 0) WorkspaceProtocol.fail("invalid_request")
            "pull" -> {
                exact(value, "scope", "cursor", "limit")
                val scope = objectAt(value, "scope").also(::scope)
                if (WorkspaceProtocol.integer(value, "limit") !in 1..40) invalid()
                nullableObject(value, "cursor") { cursor(it, scope) }
            }
            "event_source" -> { exact(value, "delivery"); delivery(objectAt(value, "delivery")) }
            "ack" -> { exact(value, "deliveries"); deliveries(value, "deliveries", 1) }
            "ai_receipt" -> {
                exact(value, "publication_id", "delivery"); string(value, "publication_id", 256)
                delivery(objectAt(value, "delivery"))
            }
            "ai_publish" -> {
                exact(value, "publication_id", "event_id", "conversation_id", "output", "output_sha256", "delivery")
                string(value, "publication_id", 256); hex(value, "event_id", 32); hex(value, "conversation_id", 32)
                val delivery = objectAt(value, "delivery").also(::delivery)
                if (value.get("event_id") != delivery.get("event_id")) invalid()
                val output = objectAt(value, "output")
                if (hex(value, "output_sha256", 64) != digest(output)) invalid()
            }
            else -> invalid()
        }
    }

    fun validateResult(operation: String, request: JSONObject, value: JSONObject) {
        validateRequest(operation, request)
        when (operation) {
            KEEPALIVE_OPERATION -> {
                exact(value, "host_source_ref", "source_ref", "observed_at_unix_ms")
                val host = objectAt(value, "host_source_ref").also(::hostSource)
                val source = objectAt(value, "source_ref").also(::source)
                if (host.get("person_id") != source.get("person_id") ||
                    WorkspaceProtocol.integer(value, "observed_at_unix_ms") <= 0) invalid()
            }
            "relay_scopes" -> relayScopes(value)
            "scope_status" -> scopeStatus(value)
            ROSTER_OPERATION -> WorkspaceRoster.validateWire(value)
            "pull" -> {
                exact(value, "events", "next_cursor")
                val events = value.optJSONArray("events") ?: invalid()
                if (events.length().toLong() > WorkspaceProtocol.integer(request, "limit")) invalid()
                val references = JSONArray()
                for (index in 0 until events.length()) {
                    val source = events.optJSONObject(index) ?: invalid()
                    issued(source)
                    val delivery = source.getJSONObject("delivery")
                    same(delivery.get("scope"), request.get("scope"))
                    references.put(delivery)
                }
                deliveries(JSONObject().put("deliveries", references), "deliveries", 0)
                nullableObject(value, "next_cursor") { cursor(it, request.getJSONObject("scope")) }
            }
            "event_source" -> {
                issued(value); same(value.get("delivery"), request.get("delivery"))
            }
            "ack" -> {
                exact(value, "acknowledged_deliveries")
                val expected = deliveries(request, "deliveries", 1).map(WorkspaceProtocol::canonical).toSet()
                if (deliveries(value, "acknowledged_deliveries", 0).any { WorkspaceProtocol.canonical(it) !in expected }) invalid()
            }
            "ai_publish", "ai_receipt" -> {
                if (value.opt("publication_id") != request.opt("publication_id")) invalid()
                val delivery = objectAt(value, "delivery").also(::delivery)
                same(delivery, request.get("delivery"))
                when (value.opt("status")) {
                    "not_found" -> {
                        exact(value, "status", "publication_id", "delivery")
                        if (operation == "ai_publish") invalid()
                    }
                    "published" -> {
                        exact(value, "status", "publication_id", "receipt_id", "source_workspace_id", "source_device_id",
                            "event_id", "conversation_id", "output_sha256", "delivery")
                        string(value, "receipt_id", 256); string(value, "source_workspace_id"); hex(value, "source_device_id", 32)
                        hex(value, "event_id", 32); hex(value, "conversation_id", 32); hex(value, "output_sha256", 64)
                        if (value.get("event_id") != delivery.get("event_id")) invalid()
                        if (operation == "ai_publish") for (key in listOf("event_id", "conversation_id", "output_sha256")) same(value.get(key), request.get(key))
                    }
                    else -> invalid()
                }
            }
            else -> invalid()
        }
    }
}
