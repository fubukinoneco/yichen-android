package com.yichen.android.workspace

import org.json.JSONArray
import org.json.JSONObject

internal fun interface WorkspaceRuntimePort {
    fun invoke(operation: String, payload: JSONObject): JSONObject
    fun prepareLocal() { throw WorkspaceException("workspace.runtime_prepare_unavailable") }
}

/** Confirms a previous write, never grants permission to receive. */
internal class WorkspaceAcceptanceReceipt {
    data class Key(val session: String, val permission: Long, val accepting: Boolean, val profile: String?)
    var confirmed: Key? = null

    fun matches(key: Key, observation: JSONObject?): Boolean {
        if (key != confirmed || observation == null) return false
        val expected = if (key.accepting) "eligible" else "disabled"
        val server = observation.getJSONObject("server").getString("state")
        return observation.getJSONObject("personal").getString("state") == expected &&
            (server == "absent" || server == expected)
    }
}

/** One existing source/session batch, not an owner, queue, transport or executor. */
internal class WorkspaceRuntimeDrain(
    private val runtime: WorkspaceRuntimePort,
    private val call: (String, JSONObject) -> JSONObject,
    private val active: () -> Boolean,
    private val failed: (Exception) -> Unit,
    private val validateAvatar: (String) -> Unit,
    private val sourceDevice: String,
    private val sourceWorkspace: String,
    private val clientVersion: String = WorkspaceProtocol.CLIENT_VERSION,
    private val captureIssuedSource: ((JSONObject) -> JSONObject)? = null,
    private val releaseIssuedSources: ((JSONArray) -> Unit)? = null,
    private val captureAcceptedSource: ((JSONObject) -> JSONObject)? = null,
    private val observeScopeStatus: ((JSONObject?) -> Unit)? = null,
    private val uploadMedia: ((JSONObject) -> Unit)? = null,
    private val hydrateMedia: ((JSONObject) -> JSONArray)? = null,
    private val observeUnconfirmedPublication: () -> Unit = {},
    private val acceptance: WorkspaceAcceptanceReceipt = WorkspaceAcceptanceReceipt(),
) {
    private var permissionRevision = -1L

    /** Activation settles only original accepted debt; it never discovers input. */
    fun settleAccepted(session: String) {
        check(active())
        outbound(session)
        check(active())
        reconcileAcknowledgements(session)
        check(active())
    }

    fun run(session: String, publishedProfileRevision: String?): String? {
        var published = publishedProfileRevision
        if (!active()) return published
        var enabled: Boolean? = null
        val canObserve = clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION && observeScopeStatus != null
        var priorStop: WorkspaceAcceptanceReceipt.Key? = null
        try {
            enabled = authorized(session)
            if (enabled == false) {
                // A real OFF edge must precede settlements and profile preparation.
                val key = WorkspaceAcceptanceReceipt.Key(session, permissionRevision, false, null)
                if (canObserve && acceptance.confirmed == key) priorStop = key else stopAccepting(session)
            }
        } catch (failure: Exception) {
            acceptance.confirmed = null
            failed(failure)
        }
        // Accepted output runs first: slow local preparation cannot consume its
        // entire bounded background batch or turn a metadata failure into loss.
        try { outbound(session) } catch (failure: Exception) { failed(failure) }
        try { reconcileAcknowledgements(session) } catch (failure: Exception) { failed(failure) }
        if (clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION) {
            try { reproveAcceptedSources(session) } catch (failure: Exception) { failed(failure) }
            try { reproveWorkbenchFeedback(session) } catch (failure: Exception) { failed(failure) }
        }
        var status: JSONObject? = null
        if (active() && clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION && observeScopeStatus != null) {
            try {
                val observation = call("scope_status", JSONObject())
                check(active())
                WorkspaceOriginProtocol.scopeStatus(observation)
                observeScopeStatus.invoke(observation)
                status = observation
            } catch (failure: Exception) {
                observeScopeStatus.invoke(null)
                // Old Hosts remain unknown, never disabled. The transport remembers unsupported once.
                if (failure !is WorkspaceException || failure.code != "workspace.operation_unsupported") failed(failure)
            }
        }
        try {
            if (!active()) return published
            if (priorStop != null && !acceptance.matches(priorStop, status)) stopAccepting(session)
            val binding = runtime.invoke("bind_peer", JSONObject().put("session_handle", session))
            check(active())
            if (clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION) {
                if (binding.keys().asSequence().toSet() != setOf("ready", "binding_kind") ||
                    binding.opt("ready") != true || binding.opt("binding_kind") != "native_session_readonly")
                    throw WorkspaceException("workspace.peer_binding_unconfirmed")
            } else if (binding.opt("registered") != true) throw WorkspaceException("workspace.peer_binding_unconfirmed")
            val profile = try { runtime.invoke("local_profile", JSONObject()) }
                catch (failure: WorkspaceException) {
                    if (enabled == false && failure.code == "workspace.profile_not_prepared") return published
                    throw failure
                }
            check(active())
            val revision = workspaceString(profile, "revision", 256)
            val name = workspaceString(profile, "display_name", 128)
            require(profile.has("avatar_data_url"))
            val avatar = workspaceAvatarString(profile)
            avatar?.let(validateAvatar)
            if (revision != published) {
                if (enabled == true) acceptance.confirmed = null
                val registered = call("profile_publish", JSONObject().put("revision", revision)
                    .put("display_name", name).put("avatar_data_url", avatar ?: JSONObject.NULL))
                check(active())
                require(registered.opt("registered") == true && workspaceString(registered, "revision", 256) == revision)
                published = revision
            }
            if (enabled == true && authorized(session)) {
                val key = WorkspaceAcceptanceReceipt.Key(session, permissionRevision, true, revision)
                if (!acceptance.matches(key, status)) {
                    acceptance.confirmed = null
                    val result = call("start_accepting", JSONObject().put("accepting", true))
                    check(active() && result.opt("accepting") == true)
                    acceptance.confirmed = key
                }
                check(active())
                receive(session)
            } else if (enabled == true) stopAccepting(session)
        } catch (failure: Exception) {
            failed(failure)
        }
        return published
    }

    private fun authorized(session: String): Boolean {
        val permission = runtime.invoke("receive_authorization", JSONObject().put("session_handle", session))
        check(active())
        permissionRevision = workspaceLong(permission, "revision").also { require(it >= 0) }
        return permission.opt("join_connected_servers") as? Boolean ?: error("workspace.invalid_receive_authorization")
    }

    private fun stopAccepting(session: String) {
        acceptance.confirmed = null
        val result = call("stop_accepting", JSONObject().put("accepting", false))
        check(active() && result.opt("accepting") == false)
        acceptance.confirmed = WorkspaceAcceptanceReceipt.Key(session, permissionRevision, false, null)
    }

    private fun receive(session: String) {
        if (clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION) {
            receiveOrigins(session)
            return
        }
        WorkspaceOriginProtocol.capabilities(clientVersion)
        val pulled = call("pull", JSONObject().put("cursor", JSONObject.NULL).put("limit", 40))
        check(active())
        val events = pulled.getJSONArray("events"); require(events.length() <= 40)
        val ids = (0 until events.length()).map { workspaceString(events.getJSONObject(it), "event_id", 256) }
        require(ids.distinct().size == ids.size)
        if (events.length() == 0) return
        val admitted = runtime.invoke("receive_events", JSONObject().put("session_handle", session).put("events", events))
        check(active())
        val accepted = admitted.getJSONArray("accepted_event_ids")
        val acceptedIds = (0 until accepted.length()).map { accepted.opt(it) as? String ?: error("workspace.invalid_acceptance") }
        require(acceptedIds.distinct().size == acceptedIds.size && acceptedIds.all { it in ids })
        if (acceptedIds.isNotEmpty()) acknowledgeLegacy(session, JSONArray(acceptedIds))
    }

    private fun receiveOrigins(session: String) {
        val capture = captureIssuedSource ?: throw WorkspaceException("workspace.issued_source_unavailable")
        val catalog = call("relay_scopes", JSONObject())
        check(active())
        WorkspaceOriginProtocol.relayScopes(catalog)
        val scopes = catalog.getJSONArray("scopes")
        for (index in 0 until scopes.length()) {
            if (!active()) return
            try {
            if (!authorized(session)) {
                stopAccepting(session)
                return
            }
            val request = JSONObject().put("scope", scopes.getJSONObject(index)).put("cursor", JSONObject.NULL).put("limit", 40)
            val pulled = call("pull", request)
            check(active())
            WorkspaceProtocol.validateResult("pull", request, pulled, clientVersion)
            val events = pulled.getJSONArray("events")
            if (events.length() == 0) continue
            val handles = JSONArray()
            val hydrated = JSONArray()
            val available = HashSet<String>()
            try {
            for (item in 0 until events.length()) {
                check(active())
                val issued = events.getJSONObject(item)
                val captured = capture(issued)
                val handle = workspaceString(captured, "source_handle", 256)
                handles.put(handle)
                check(active())
                captured.optJSONObject("content")?.let { content ->
                    require(WorkspaceProtocol.canonical(captured.getJSONObject("source")) == WorkspaceProtocol.canonical(issued))
                    WorkspaceContentProtocol.content(content, true)
                    require(WorkspaceContentProtocol.legacyBody(content) == issued.getJSONObject("event").getString("text"))
                    val parsed = WorkspaceContent.from(content)
                    if (parsed.media.isNotEmpty()) {
                        val media = (hydrateMedia ?: throw WorkspaceException("workspace.media_source_invalid"))(captured)
                        check(active())
                        require(media.length() == parsed.media.size)
                        val parts = parsed.parts
                        val attachments = (0 until parts.length()).map { parts.getJSONObject(it) }.filter { it.getString("kind") == "attachment" }
                        for (index in 0 until media.length()) {
                            val item = media.getJSONObject(index)
                            require(item.keys().asSequence().toSet() == setOf("part_id", "media_ref") &&
                                item.getString("part_id") == attachments[index].getString("part_id") &&
                                WorkspaceProtocol.canonical(item.getJSONObject("media_ref")) == WorkspaceProtocol.canonical(parsed.media[index]))
                        }
                        hydrated.put(JSONObject().put("source_handle", handle).put("source", issued).put("content", content).put("media_sources", media))
                    }
                }
                available.add(WorkspaceProtocol.canonical(issued.get("delivery")))
            }
            if (!authorized(session)) {
                stopAccepting(session)
                return
            }
            val admission = JSONObject().put("session_handle", session).put("source_handles", handles)
            if (hydrated.length() != 0) admission.put("hydrated_sources", hydrated)
            val admitted = runtime.invoke("receive_events", admission)
            check(active())
            val accepted = admitted.getJSONArray("accepted_deliveries")
            val ack = JSONObject().put("deliveries", accepted)
            if (accepted.length() == 0) continue
            WorkspaceProtocol.validateRequest("ack", ack, clientVersion)
            for (item in 0 until accepted.length()) require(WorkspaceProtocol.canonical(accepted.getJSONObject(item)) in available)
            // A durable accepted delivery keeps its original ACK even if discovery/OFF changes now.
            acknowledge(session, accepted)
            } finally {
                if (handles.length() != 0) try { releaseIssuedSources?.invoke(handles) }
                catch (failure: Exception) { failed(failure) }
            }
            } catch (failure: Exception) {
                failed(failure)
                if (!active()) return
            }
        }
    }

    private fun reconcileAcknowledgements(session: String) {
        if (!active()) return
        val pending = runtime.invoke("pending_acknowledgements", JSONObject().put("session_handle", session).put("limit", 40))
        check(active())
        if (clientVersion == WorkspaceProtocol.CLIENT_VERSION) {
            require(pending.keys().asSequence().toSet() == setOf("event_ids"))
            val ids = pending.getJSONArray("event_ids")
            if (ids.length() != 0) acknowledgeLegacy(session, ids)
            return
        }
        val deliveries = pending.getJSONArray("deliveries")
        if (deliveries.length() != 0) acknowledge(session, deliveries)
    }

    private fun acknowledgeLegacy(session: String, ids: JSONArray) {
        val request = JSONObject().put("event_ids", ids)
        WorkspaceProtocol.validateRequest("ack", request)
        val response = call("ack", request)
        check(active())
        WorkspaceProtocol.validateResult("ack", request, response)
        val confirmed = response.getJSONArray("acknowledged_event_ids")
        if (confirmed.length() != 0) runtime.invoke("settle_acknowledgements", JSONObject().put("session_handle", session)
            .put("event_ids", confirmed))
    }

    private fun reproveAcceptedSources(session: String) {
        if (!active()) return
        val pending = runtime.invoke("pending_source_reproofs", JSONObject().put("session_handle", session).put("limit", 40))
        check(active())
        require(pending.keys().asSequence().toSet() == setOf("items"))
        val items = pending.getJSONArray("items")
        require(items.length() <= 40)
        val runs = HashSet<String>()
        val deliveries = HashSet<String>()
        repeat(items.length()) { index ->
            val item = items.getJSONObject(index)
            require(item.keys().asSequence().toSet() == setOf("run_id", "delivery", "origin_route_version"))
            require(item.opt("origin_route_version") == "pdi.desktop.v2")
            require(runs.add(workspaceString(item, "run_id", 256)))
            val delivery = item.getJSONObject("delivery")
            WorkspaceOriginProtocol.delivery(delivery)
            require(deliveries.add(WorkspaceProtocol.canonical(delivery)))
        }
        if (items.length() == 0) return
        val capture = captureAcceptedSource ?: throw WorkspaceException("workspace.issued_source_unavailable")
        for (batch in scopeBatches(items) { it.getJSONObject("delivery") }) {
          if (!active()) return
          val handles = JSONArray()
          try {
            for (item in batch) {
                check(active())
                val captured = capture(item.getJSONObject("delivery"))
                val handle = workspaceString(captured, "source_handle", 256)
                handles.put(handle)
                check(active())
                val run = item.getString("run_id")
                val result = runtime.invoke("reprove_accepted_source", JSONObject().put("session_handle", session)
                    .put("source_handle", handle).put("run_id", run))
                check(active())
                require(result.keys().asSequence().toSet() == setOf("reproved", "run_id") &&
                    result.opt("reproved") == true && result.opt("run_id") == run)
            }
          } catch (failure: Exception) { failed(failure) }
          finally {
            if (handles.length() != 0) try { releaseIssuedSources?.invoke(handles) }
            catch (failure: Exception) { failed(failure) }
          }
        }
    }

    private fun reproveWorkbenchFeedback(session: String) {
        if (!active()) return
        val pending = runtime.invoke("pending_workbench_feedback_reproofs", JSONObject().put("session_handle", session).put("limit", 32))
        check(active())
        require(pending.keys().asSequence().toSet() == setOf("items"))
        val items = pending.getJSONArray("items")
        require(items.length() <= 32)
        val tasks = HashSet<String>()
        val feedbackRuns = HashSet<String>()
        repeat(items.length()) { index ->
            val item = items.getJSONObject(index)
            require(item.keys().asSequence().toSet() == setOf("task_id", "owner_run_id", "feedback_run_id", "delivery", "origin_route_version"))
            require(item.opt("origin_route_version") == "pdi.desktop.v2")
            require(tasks.add(workspaceString(item, "task_id", 256)))
            workspaceString(item, "owner_run_id", 256)
            if (!item.isNull("feedback_run_id")) require(feedbackRuns.add(workspaceString(item, "feedback_run_id", 256)))
            WorkspaceOriginProtocol.delivery(item.getJSONObject("delivery"))
        }
        if (items.length() == 0) return
        val capture = captureAcceptedSource ?: throw WorkspaceException("workspace.issued_source_unavailable")
        for (batch in scopeBatches(items) { it.getJSONObject("delivery") }) {
          if (!active()) return
          try {
          for (item in batch) {
            check(active())
            val captured = capture(item.getJSONObject("delivery"))
            val handle = workspaceString(captured, "source_handle", 256)
            try {
                check(active())
                val result = runtime.invoke("prepare_workbench_feedback", JSONObject().put("session_handle", session)
                    .put("source_handle", handle).put("task_id", item.get("task_id"))
                    .put("owner_run_id", item.get("owner_run_id")).put("feedback_run_id", item.get("feedback_run_id")))
                check(active())
                require(result.keys().asSequence().toSet() == setOf("prepared", "task_id", "owner_run_id", "feedback_run_id") &&
                    result.opt("prepared") == true && result.opt("task_id") == item.get("task_id") &&
                    result.opt("owner_run_id") == item.get("owner_run_id") && result.opt("feedback_run_id") == item.get("feedback_run_id"))
            } finally {
                try { releaseIssuedSources?.invoke(JSONArray().put(handle)) }
                catch (failure: Exception) { failed(failure) }
            }
          }
          } catch (failure: Exception) { failed(failure) }
        }
    }

    private fun acknowledge(session: String, deliveries: JSONArray) {
        WorkspaceProtocol.validateRequest("ack", JSONObject().put("deliveries", deliveries), clientVersion)
        // Preserve every original key, but never let an optional Server ACK poison Personal debt.
        for (batch in scopeBatches(deliveries) { it }) {
            if (!active()) return
            try {
                val request = JSONObject().put("deliveries", JSONArray(batch))
                val response = call("ack", request)
                check(active())
                WorkspaceProtocol.validateResult("ack", request, response, clientVersion)
                val confirmed = response.getJSONArray("acknowledged_deliveries")
                if (confirmed.length() != 0) runtime.invoke("settle_acknowledgements", JSONObject().put("session_handle", session).put("deliveries", confirmed))
            } catch (failure: Exception) { failed(failure) }
        }
    }

    private fun scopeBatches(items: JSONArray, delivery: (JSONObject) -> JSONObject): List<List<JSONObject>> =
        (0 until items.length()).map { items.getJSONObject(it) }
            .groupBy { WorkspaceProtocol.canonical(delivery(it).getJSONObject("scope")) }
            .values.sortedBy { if (delivery(it.first()).getJSONObject("scope").getString("kind") == "personal") 0 else 1 }

    private fun outbound(session: String) {
        if (!active()) return
        val claimed = runtime.invoke("claim_outbound", JSONObject().put("session_handle", session).put("limit", 16))
        val deliveries = claimed.getJSONArray("deliveries"); require(deliveries.length() <= 16)
        val ordered = (0 until deliveries.length()).map { deliveries.getJSONObject(it) }.sortedBy {
            if (it.optJSONObject("delivery")?.optJSONObject("scope")?.optString("kind") == "server") 1 else 0
        }
        for (delivery in ordered) {
            if (!active()) return
            val publication = workspaceString(delivery, "publication_id", 256)
            val responseId = workspaceString(delivery, "response_id", 256)
            val leaseId = workspaceString(delivery, "lease_id", 256)
            val eventId = workspaceString(delivery, "event_id", 256)
            val conversation = workspaceString(delivery, "conversation_id", 256)
            val sha = workspaceString(delivery, "output_sha256", 64).also { require(it.matches(Regex("[0-9a-f]{64}"))) }
            val receiptOnly = delivery.opt("receipt_only") as? Boolean ?: throw WorkspaceException("workspace.delivery_invalid")
            require(!delivery.has("legacy_unsupported") || delivery.opt("legacy_unsupported") is Boolean)
            val legacyUnsupported = delivery.opt("legacy_unsupported") == true
            val originDelivery = delivery.optJSONObject("delivery")
            if (delivery.has("delivery") && originDelivery == null) throw WorkspaceException("workspace.delivery_invalid")
            if (originDelivery != null) {
                require(clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION)
                WorkspaceOriginProtocol.delivery(originDelivery)
            } else require(clientVersion == WorkspaceProtocol.CLIENT_VERSION)
            fun settlement() = JSONObject().put("session_handle", session).put("response_id", responseId).put("lease_id", leaseId)
            fun notPublished(code: String, failure: Exception) {
                if (active() && failure is WorkspaceException && !failure.outcomeUnknown) {
                    runCatching { runtime.invoke("settle_outbound", settlement().put("accepted", false).put("error_code", code)) }
                        .onFailure { if (it !== failure) failure.addSuppressed(it) }
                }
            }
            var canReportUnsent = !legacyUnsupported && !receiptOnly
            try {
                val receiptRequest = JSONObject().put("publication_id", publication)
                originDelivery?.let { receiptRequest.put("delivery", it) }
                var result = call("ai_receipt", receiptRequest)
                require(workspaceString(result, "publication_id", 256) == publication)
                if (originDelivery != null) require(WorkspaceProtocol.canonical(result.getJSONObject("delivery")) ==
                    WorkspaceProtocol.canonical(originDelivery))
                val status = workspaceString(result, "status", 32)
                require(status in setOf("published", "not_found", "pending"))
                check(active())
                if (status != "published") {
                    val names = setOf("status", "publication_id") + if (originDelivery == null) emptySet() else setOf("delivery")
                    require(result.keys().asSequence().toSet() == names)
                    if (!legacyUnsupported && receiptOnly) {
                        observeUnconfirmedPublication()
                        continue
                    }
                    if (status != "not_found") continue
                    if (legacyUnsupported) {
                        runtime.invoke("settle_outbound", settlement().put("accepted", false)
                            .put("error_code", "workspace.legacy_publication_unsupported").put("publication_receipt", result))
                        continue
                    }
                    val publishRequest = JSONObject().put("publication_id", publication)
                        .put("event_id", eventId).put("conversation_id", conversation).put("output", delivery.getJSONObject("output"))
                        .put("output_sha256", sha)
                    originDelivery?.let { publishRequest.put("delivery", it) }
                    val output = delivery.getJSONObject("output")
                    val content = output.optJSONObject("content")
                    val publicationOperation = if (content != null) {
                        require(originDelivery != null && output.keys().asSequence().toSet() == setOf("version", "content") && output.opt("version") == 1)
                        WorkspaceContentProtocol.content(content)
                        WorkspaceContentProtocol.capabilities(call("content_capabilities", JSONObject()))
                        check(active())
                        (uploadMedia ?: throw WorkspaceException("workspace.media_transfer_unavailable"))(delivery)
                        check(active())
                        "content_ai_publish_v1"
                    } else {
                        require(!delivery.has("media_sources"))
                        "ai_publish"
                    }
                    // The native write must complete before the network mutation. A lost receipt
                    // can then leave only a lookup, even after this client and lease are replaced.
                    canReportUnsent = false
                    val permit = runtime.invoke("begin_outbound_publication", settlement()
                        .put("publication_receipt", result).put("output_sha256", sha))
                    require(permit.keys().asSequence().toSet() == setOf("dispatch_started") &&
                        permit.opt("dispatch_started") is Boolean)
                    if (permit.opt("dispatch_started") != true) {
                        observeUnconfirmedPublication()
                        continue
                    }
                    check(active())
                    try {
                        result = call(publicationOperation, publishRequest)
                    } catch (failure: WorkspaceException) {
                        notPublished("workspace.transport_dispatch_no_effect", failure)
                        throw failure
                    }
                }
                canReportUnsent = false
                require(workspaceString(result, "publication_id", 256) == publication)
                require(workspaceString(result, "status", 32) == "published")
                if (originDelivery != null) require(WorkspaceProtocol.canonical(result.getJSONObject("delivery")) ==
                    WorkspaceProtocol.canonical(originDelivery))
                require(workspaceString(result, "source_device_id", 256) == sourceDevice &&
                    workspaceString(result, "source_workspace_id", 256) == sourceWorkspace &&
                    workspaceString(result, "event_id", 256) == eventId &&
                    workspaceString(result, "conversation_id", 256) == conversation &&
                    workspaceString(result, "output_sha256", 64) == sha)
                workspaceString(result, "receipt_id", 256)
                check(active())
                runtime.invoke("settle_outbound", settlement().put("accepted", true).put("publication_receipt", result))
            } catch (failure: Exception) {
                if (canReportUnsent) notPublished("workspace.transport_not_published", failure)
                failed(failure)
                if (!active()) return
            }
        }
    }
}
