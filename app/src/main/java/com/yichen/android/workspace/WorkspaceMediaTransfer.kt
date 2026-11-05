package com.yichen.android.workspace

import org.json.JSONObject

/** Drives the original canonical task through the original authenticated socket. */
internal object WorkspaceMediaTransfer {
    fun download(link: WorkspaceTransport, peer: JSONObject, runtime: WorkspaceRuntimePort, message: WorkspaceMessage,
        partId: String): java.io.File {
        if (partId.startsWith("file:")) {
            val ref = message.files?.attachments?.singleOrNull { it.getJSONObject("file_ref").opt("file_id") == partId.removePrefix("file:") }
                ?.getJSONObject("file_ref") ?: throw WorkspaceException("workspace.file_source_invalid")
            val source = JSONObject().put("direction", "file_download").put("binding", JSONObject().put("version", 1)
                .put("scope", JSONObject().put("kind", "personal").put("workspace_id", peer.get("workspace_id")))
                .put("conversation_id", message.conversationId).put("message_id", message.id).put("file_ref", ref))
            return downloadReference(link, peer, runtime, source, ref)
        }
        val parts = message.content?.parts ?: throw WorkspaceException("workspace.media_publication_unsupported")
        val part = (0 until parts.length()).map { parts.getJSONObject(it) }.singleOrNull {
            it.opt("part_id") == partId && it.opt("kind") == "attachment"
        } ?: throw WorkspaceException("workspace.media_source_invalid")
        val media = part.getJSONObject("attachment").getJSONObject("media_ref")
        val source = JSONObject().put("direction", "download").put("binding", JSONObject().put("version", 1)
            .put("scope", JSONObject().put("kind", "personal").put("workspace_id", peer.get("workspace_id")))
            .put("conversation_id", message.conversationId).put("message_id", message.id).put("media_ref", media))
        return downloadReference(link, peer, runtime, source, media)
    }

    fun hydrateIssuedContent(link: WorkspaceTransport, peer: JSONObject, runtime: WorkspaceRuntimePort,
        captured: JSONObject): org.json.JSONArray {
        val issued = captured.getJSONObject("source")
        WorkspaceOriginProtocol.issued(issued)
        val content = WorkspaceContent.from(captured.getJSONObject("content"))
        require(issued.getJSONObject("event").getString("text") == WorkspaceContentProtocol.legacyBody(content.value()))
        val event = issued.getJSONObject("event")
        val results = org.json.JSONArray()
        for (index in 0 until content.parts.length()) {
            val part = content.parts.getJSONObject(index)
            if (part.getString("kind") != "attachment") continue
            val media = part.getJSONObject("attachment").getJSONObject("media_ref")
            val source = JSONObject().put("direction", "download").put("binding", JSONObject().put("version", 1)
                .put("scope", issued.getJSONObject("delivery").getJSONObject("scope"))
                .put("conversation_id", event.getJSONObject("conversation").get("id")).put("message_id", event.get("event_id"))
                .put("media_ref", media))
            downloadReference(link, peer, runtime, source, media, retainForRun = true)
            results.put(JSONObject().put("part_id", part.get("part_id")).put("media_ref", media))
        }
        return results
    }

    private fun downloadReference(link: WorkspaceTransport, peer: JSONObject, runtime: WorkspaceRuntimePort,
        source: JSONObject, media: JSONObject, retainForRun: Boolean = false): java.io.File {
        val binding = link.captureAppearanceTransportBinding(peer)
        fun invoke(command: JSONObject): JSONObject {
            check(binding.isCurrent())
            val result = runtime.invoke("conversation_media_download", JSONObject(binding.snapshotForNative()).put("command", command))
            check(binding.isCurrent())
            return result
        }
        fun capture() = invoke(JSONObject().put("kind", "capture").put("binding", source).put("retain_for_run", retainForRun))
        var captured = capture()
        val handle = captured.getString("task_handle")
        val identity = captured.getJSONObject("descriptor").getJSONObject("identity")
        fun action(kind: String) = JSONObject().put("action", kind).put("identity", identity)
        fun manage(action: JSONObject): JSONObject {
            val prepared = invoke(JSONObject().put("kind", "prepare").put("task_handle", handle).put("action", action))
            val data = link.exchangeAppearanceControl(binding, prepared.getString("request_json"))
            return invoke(JSONObject().put("kind", "decode").put("task_handle", handle)
                .put("prepared_handle", prepared.get("prepared_handle")).put("response_data", data))
        }
        var decoded = try { manage(action("query")) } catch (failure: WorkspaceException) {
            if (failure.outcomeUnknown || failure.code != "transfer.request_not_found") throw failure
            captured = capture()
            manage(JSONObject().put("action", "enqueue").put("request", captured.get("enqueue")))
        }
        var ticket = false
        var staged = false
        repeat(10) {
            val response = decoded.getJSONObject("response")
            when (response.getString("result")) {
                "enqueued", "ticket" -> { ticket = true; decoded = manage(action("query")) }
                "receiver_commit_accepted" -> {
                    val proof = invoke(JSONObject().put("kind", "download_commit").put("task_handle", handle))
                    decoded = manage(proof.getJSONObject("action"))
                }
                "task" -> {
                    val task = response.getJSONObject("task")
                    when (task.getString("state")) {
                        "completed" -> {
                            require(decoded.opt("completed") == true && !decoded.isNull("local_path"))
                            return java.io.File(decoded.getString("local_path")).also { require(it.isFile) }
                        }
                        "committing" -> {
                            if (response.isNull("acceptance")) throw WorkspaceException("transfer.effect_uncertain", true)
                            val proof = invoke(JSONObject().put("kind", "download_commit").put("task_handle", handle))
                            decoded = manage(proof.getJSONObject("action"))
                        }
                        "queued", "admitted", "transferring" -> {
                            if (!ticket) decoded = manage(action("renew_ticket"))
                            else {
                                if (!staged) {
                                    invoke(JSONObject().put("kind", "binary").put("task_handle", handle)).also {
                                        require(it.opt("staged") == true && it.opt("sha256") == media.get("sha256"))
                                    }
                                    staged = true
                                }
                                val proof = invoke(JSONObject().put("kind", "download_commit").put("task_handle", handle))
                                decoded = manage(proof.getJSONObject("action"))
                            }
                        }
                        else -> throw WorkspaceException("transfer.effect_uncertain", true)
                    }
                }
                else -> throw WorkspaceException("workspace.media_transfer_invalid")
            }
        }
        throw WorkspaceException("transfer.effect_uncertain", true)
    }

    fun uploadHuman(link: WorkspaceTransport, peer: JSONObject, runtime: WorkspaceRuntimePort, row: WorkspacePending) {
        val content = row.content ?: throw WorkspaceException("workspace.media_source_invalid")
        val sources = org.json.JSONArray(row.mediaSources.map { JSONObject().put("media_ref", it.attachment.getJSONObject("media_ref")) })
        upload(link, peer, runtime, JSONObject().put("output", JSONObject().put("version", 1).put("content", content.value()))
            .put("media_sources", sources), row.publishRequest())
    }

    fun uploadFiles(link: WorkspaceTransport, peer: JSONObject, runtime: WorkspaceRuntimePort, row: WorkspacePending) {
        val files = row.files ?: throw WorkspaceException("workspace.file_source_invalid")
        uploadReferences(link, peer, runtime, files.attachments.map { it.getJSONObject("file_ref") }, "conversation_file_human") {
            JSONObject().put("request", row.publishRequest())
        }
    }

    fun upload(link: WorkspaceTransport, peer: JSONObject, runtime: WorkspaceRuntimePort, claim: JSONObject,
        humanRequest: JSONObject? = null) {
        val sources = claim.optJSONArray("media_sources") ?: throw WorkspaceException("workspace.media_source_invalid")
        val output = claim.getJSONObject("output")
        val content = WorkspaceContent.from(output.getJSONObject("content"), false)
        require(sources.length() == content.media.size && sources.length() in 1..4)
        for (index in 0 until sources.length()) {
            require(WorkspaceProtocol.canonical(sources.getJSONObject(index).getJSONObject("media_ref")) ==
                WorkspaceProtocol.canonical(content.media[index]))
        }
        uploadReferences(link, peer, runtime, content.media, if (humanRequest == null) "conversation_media" else "conversation_media_human") {
            if (humanRequest == null) JSONObject().put("response_id", claim.get("response_id")).put("lease_id", claim.get("lease_id"))
            else JSONObject().put("request", humanRequest)
        }
    }

    private fun uploadReferences(link: WorkspaceTransport, peer: JSONObject, runtime: WorkspaceRuntimePort,
        references: List<JSONObject>, operation: String, arguments: () -> JSONObject) {
        for (index in references.indices) {
            val binding = link.captureAppearanceTransportBinding(peer)
            fun invoke(command: JSONObject): JSONObject {
                check(binding.isCurrent())
                val payload = JSONObject(binding.snapshotForNative()).put("command", command)
                val extra = arguments()
                extra.keys().forEach { payload.put(it, extra.get(it)) }
                val result = runtime.invoke(operation, payload)
                check(binding.isCurrent())
                return result
            }
            fun capture() = invoke(JSONObject().put("kind", "capture").put("media_index", index))
            var captured = capture()
            val handle = workspaceString(captured, "task_handle", 256)
            val descriptor = captured.getJSONObject("descriptor")
            val identity = descriptor.getJSONObject("identity")
            fun action(kind: String) = JSONObject().put("action", kind).put("identity", identity)
            fun manage(action: JSONObject): JSONObject {
                val prepared = invoke(JSONObject().put("kind", "prepare").put("task_handle", handle).put("action", action))
                val response = link.exchangeAppearanceControl(binding, prepared.getString("request_json"))
                return invoke(JSONObject().put("kind", "decode").put("task_handle", handle)
                    .put("prepared_handle", prepared.get("prepared_handle")).put("response_data", response))
                    .getJSONObject("response")
            }
            var response = try { manage(action("query")) } catch (failure: WorkspaceException) {
                if (failure.outcomeUnknown || failure.code != "transfer.request_not_found") throw failure
                // Query proved no task. Reuse exactly this frozen original
                // canonical operation, never mint a replacement transfer ID.
                captured = capture()
                require(captured.getString("task_handle") == handle)
                manage(JSONObject().put("action", "enqueue").put("request", captured.get("enqueue")))
            }
            var ticket = response.optString("result") in setOf("enqueued", "ticket")
            var uploaded = false
            var finished = captured.opt("finish_started") == true
            var completed = false
            repeat(12) {
                if (completed) return@repeat
                when (response.getString("result")) {
                    "enqueued", "ticket" -> { ticket = true; response = manage(action("query")) }
                    "task" -> {
                        val task = response.getJSONObject("task")
                        when (task.getString("state")) {
                            "completed" -> {
                                require(!response.isNull("receipt"))
                                completed = true
                            }
                            "queued", "admitted", "transferring" -> {
                                if (finished) throw WorkspaceException("transfer.effect_uncertain", true)
                                if (!ticket) response = manage(action("renew_ticket"))
                                else if (uploaded && task.getLong("verified_bytes") == descriptor.getLong("total_bytes")) {
                                    finished = true
                                    response = manage(action("finish_upload").put("expected_revision", task.get("revision")))
                                } else {
                                    var after: Any = JSONObject.NULL
                                    var pages = 0
                                    do {
                                        if (++pages > 2) throw WorkspaceException("workspace.media_transfer_invalid")
                                        val page = manage(action("verified_ranges").put("expected_revision", task.get("revision"))
                                            .put("after_offset", after).put("limit", 256)).getJSONObject("page")
                                        after = page.get("next_after_offset")
                                    } while (after != JSONObject.NULL)
                                    if (after != JSONObject.NULL) throw WorkspaceException("workspace.media_transfer_invalid")
                                    val staged = invoke(JSONObject().put("kind", "binary").put("task_handle", handle))
                                    require(staged.opt("staged") == true && staged.opt("sha256") == references[index].get("sha256"))
                                    uploaded = true
                                    response = manage(action("query"))
                                }
                            }
                            else -> throw WorkspaceException("transfer.effect_uncertain", true)
                        }
                    }
                    else -> throw WorkspaceException("workspace.media_transfer_invalid")
                }
            }
            if (!completed) throw WorkspaceException("transfer.effect_uncertain", true)
        }
    }
}
