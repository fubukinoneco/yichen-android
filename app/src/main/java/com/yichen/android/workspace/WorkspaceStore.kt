package com.yichen.android.workspace

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.UUID

/** One durable, backup-excluded journal. Never shared with local ConversationStore or AI outbox. */
internal class WorkspaceStore(private val directory: File) {
    data class Preferences(val peers: List<WorkspacePeer> = emptyList(), val selected: String? = null,
        val receive: String? = null, val mode: WorkspacePowerMode = WorkspacePowerMode.NORMAL)
    private val file = File(directory, "workspace_client_v1.json")
    private var root = JSONObject().put("schema_version", 1).put("identities", JSONObject()).put("pending", JSONArray())
    private var loaded = false
    private val historyFile = File(directory, "workspace_history_v1.json")
    private var historyLoaded = false
    private val historyRows = LinkedHashMap<String, JSONObject>(8, .75f, true)

    /** Disposable display projection. This slot never loads or rewrites the human mutation journal. */
    @Synchronized fun history(identity: String, source: String, conversation: String): JSONObject? {
        loadHistory()
        return historyRows[historyKey(identity, source, conversation)]?.let { JSONObject(it.toString()) }
    }

    @Synchronized fun history(identity: String, source: String, conversation: String, messages: JSONArray, next: Any?, summary: JSONObject? = null) {
        loadHistory()
        val key = historyKey(identity, source, conversation)
        require(messages.length() <= MAX_HISTORY_MESSAGES)
        val row = JSONObject().put("identity", identity).put("source", source).put("conversation", conversation)
            .put("messages", JSONArray(messages.toString())).put("next", next ?: JSONObject.NULL)
        (summary ?: historyRows[key]?.optJSONObject("summary"))?.let { row.put("summary", JSONObject(it.toString())) }
        historyRows[key] = row
        while (historyRows.size > MAX_HISTORY_SCOPES || historyBytes() > MAX_HISTORY_BYTES) {
            val victim = historyRows.keys.firstOrNull { it != key } ?: key
            historyRows.remove(victim)
        }
        writeHistory()
    }
    @Synchronized fun historyIndex(identity: String, sourcePrefix: String): List<JSONObject> {
        loadHistory()
        return historyRows.values.filter { it.opt("identity") == identity && it.optString("source").startsWith(sourcePrefix) }
            .map { JSONObject().put("source", it.get("source")).put("conversation", it.get("conversation"))
                .put("summary", it.optJSONObject("summary") ?: JSONObject.NULL) }
    }

    @Synchronized fun discardHistory(identity: String, source: String, conversation: String) {
        loadHistory()
        if (historyRows.remove(historyKey(identity, source, conversation)) != null) writeHistory()
    }

    private fun historyKey(identity: String, source: String, conversation: String) =
        workspaceHash("$identity\u0000$source\u0000$conversation")

    private fun historyBytes() = historyRows.values.sumOf {
        it.toString().toByteArray(Charsets.UTF_8).size
    }

    private fun loadHistory() {
        if (historyLoaded) return
        historyLoaded = true
        if (directory.absoluteFile != directory.canonicalFile) return
        if (!historyFile.exists()) return
        runCatching {
            require(directory.absoluteFile == directory.canonicalFile && historyFile.length() in 1..MAX_HISTORY_FILE_BYTES.toLong())
            val bytes = historyFile.inputStream().use { it.readNBytes(MAX_HISTORY_FILE_BYTES + 1) }
            require(bytes.size <= MAX_HISTORY_FILE_BYTES)
            val saved = JSONObject(String(bytes, Charsets.UTF_8))
            require(saved.getInt("version") == 1)
            val rows = saved.getJSONArray("scopes")
            require(rows.length() <= MAX_HISTORY_SCOPES)
            for (index in 0 until rows.length()) runCatching {
                val row = rows.getJSONObject(index)
                val identity = workspaceString(row, "identity", 64)
                val source = row.getString("source").also { require(it.isNotBlank() && it.length <= 4096) }
                val conversation = workspaceString(row, "conversation", 512)
                require(row.getJSONArray("messages").length() <= MAX_HISTORY_MESSAGES && row.has("next"))
                historyRows[historyKey(identity, source, conversation)] = row
            }
            require(historyBytes() <= MAX_HISTORY_BYTES)
        }.onFailure { historyRows.clear() }
    }

    private fun writeHistory() {
        // Cache failure is isolated from identity, draft and exact-receipt recovery.
        runCatching {
            check(directory.absoluteFile == directory.canonicalFile)
            check(directory.isDirectory || directory.mkdirs())
            val bytes = JSONObject().put("version", 1).put("scopes", JSONArray(historyRows.values.toList()))
                .toString().toByteArray(Charsets.UTF_8)
            require(bytes.size <= MAX_HISTORY_FILE_BYTES)
            val temporary = File(directory, "workspace_history_v1.json.tmp")
            try {
                FileOutputStream(temporary).use { output -> output.write(bytes); output.fd.sync() }
                Files.move(temporary.toPath(), historyFile.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
            } finally { temporary.delete() }
        }
    }

    @Synchronized fun load() {
        if (loaded) return
        require(directory.absoluteFile == directory.canonicalFile)
        if (file.exists()) {
            require(file.length() in 1..MAX_BYTES.toLong()) { "workspace.storage_invalid" }
            val bytes = file.inputStream().use { it.readNBytes(MAX_BYTES + 1) }
            require(bytes.size <= MAX_BYTES)
            val read = JSONObject(String(bytes, Charsets.UTF_8))
            require(read.getInt("schema_version") == 1 && read.opt("identities") is JSONObject && read.opt("pending") is JSONArray)
            val rows = read.getJSONArray("pending")
            val counts = mutableMapOf<String, Int>()
            for (index in 0 until rows.length()) {
                val value = rows.getJSONObject(index)
                val identity = workspaceString(value, "identity", 64)
                counts[identity] = (counts[identity] ?: 0) + 1
                require(counts.getValue(identity) <= MAX_PER_IDENTITY)
                if (isGroup(value)) {
                    val parsed = groupPendingFrom(value)
                    rows.put(index, groupPendingJson(if (parsed.state == WorkspacePublication.ATTEMPTING)
                        parsed.copy(state = WorkspacePublication.PUBLICATION_UNCERTAIN) else parsed))
                } else {
                    val parsed = pendingFrom(value)
                    rows.put(index, copyPayload(value, pendingJson(if (parsed.state == WorkspacePublication.ATTEMPTING)
                        parsed.copy(state = WorkspacePublication.PUBLICATION_UNCERTAIN) else parsed)))
                }
            }
            root = read
            // The in-memory recovery is persisted before any later publication is possible.
            write(root)
        }
        loaded = true
    }

    @Synchronized fun preferences(identity: String): Preferences {
        load()
        val value = root.getJSONObject("identities").optJSONObject(identity) ?: return Preferences()
        val peers = value.optJSONArray("peers") ?: JSONArray()
        require(peers.length() <= MAX_PEERS)
        return Preferences((0 until peers.length()).map { WorkspacePeer.verified(peers.getJSONObject(it)) },
            workspaceOptionalString(value, "selected", 128), workspaceOptionalString(value, "receive", 128),
            WorkspacePowerMode.valueOf(value.optString("mode", WorkspacePowerMode.NORMAL.name)))
    }

    @Synchronized fun preferences(identity: String, preferences: Preferences) = change { next ->
        require(preferences.peers.size <= MAX_PEERS && preferences.peers.map { it.id }.distinct().size == preferences.peers.size)
        require(preferences.selected == null || preferences.peers.any { it.id == preferences.selected })
        require(preferences.receive == null || preferences.peers.any { it.id == preferences.receive })
        val ids = next.getJSONObject("identities")
        val state = ids.optJSONObject(identity) ?: JSONObject().put("drafts", JSONObject())
        state.put("peers", JSONArray(preferences.peers.map { it.json() })).put("selected", preferences.selected ?: JSONObject.NULL)
            .put("receive", preferences.receive ?: JSONObject.NULL).put("mode", preferences.mode.name)
        ids.put(identity, state)
    }

    @Synchronized fun draft(identity: String, scope: String): String {
        load()
        return root.getJSONObject("identities").optJSONObject(identity)?.optJSONObject("drafts")?.optString(scope, "") ?: ""
    }

    @Synchronized fun fileDraft(identity: String, scope: String): WorkspaceFiles? {
        load()
        return root.getJSONObject("identities").optJSONObject(identity)?.optJSONObject("file_drafts")?.optJSONArray(scope)
            ?.let { runCatching { WorkspaceFiles.from(it) }.getOrNull() }
    }
    @Synchronized fun fileDraft(identity: String, scope: String, files: WorkspaceFiles?) = change { next ->
        val identities = next.getJSONObject("identities")
        val state = identities.optJSONObject(identity) ?: JSONObject()
        val drafts = state.optJSONObject("file_drafts") ?: JSONObject()
        if (files == null) drafts.remove(scope) else {
            require(drafts.has(scope) || drafts.length() < MAX_DRAFTS) { "workspace.draft_capacity" }
            drafts.put(scope, files.value())
        }
        state.put("file_drafts", drafts); identities.put(identity, state)
    }

    @Synchronized fun imageDraft(identity: String, scope: String): List<WorkspacePositionedMedia> {
        load()
        val state = root.getJSONObject("identities").optJSONObject(identity) ?: return emptyList()
        return readImageDraft(state, scope)
    }

    @Synchronized fun imageDraft(identity: String, scope: String, body: String, images: List<WorkspacePositionedMedia>) =
        change { next ->
            val identities = next.getJSONObject("identities")
            val state = identities.optJSONObject(identity) ?: JSONObject()
            require(state.optJSONObject("file_drafts")?.has(scope) != true || images.isEmpty())
            writeImageDraft(state, scope, body, images)
            identities.put(identity, state)
        }

    private fun readImageDraft(state: JSONObject, scope: String): List<WorkspacePositionedMedia> {
        val rows = state.optJSONObject("image_drafts")?.optJSONArray(scope) ?: return emptyList()
        require(rows.length() in 1..4)
        val images = (0 until rows.length()).map {
            val row = rows.getJSONObject(it)
            require(row.keys().asSequence().toSet() == setOf("offset", "media"))
            WorkspacePositionedMedia(row.getInt("offset"), WorkspacePreparedMedia.from(row.getJSONObject("media")))
        }
        return validateImageDraft(state.optJSONObject("drafts")?.optString(scope).orEmpty(), images)
    }

    private fun validateImageDraft(body: String, images: List<WorkspacePositionedMedia>): List<WorkspacePositionedMedia> {
        require(body.length <= MAX_CHARS && body.toByteArray(Charsets.UTF_8).size <= MAX_BODY_BYTES) { "workspace.message_too_large" }
        require(images.size <= 4 && images.map { it.media.mediaId }.distinct().size == images.size &&
            images.all { !it.media.isSticker && it.offset == WorkspaceHumanContent.safeOffset(body, it.offset) })
        return images.sortedBy { it.offset }
    }

    private fun writeImageDraft(state: JSONObject, scope: String, body: String, images: List<WorkspacePositionedMedia>) {
        val validated = validateImageDraft(body, images)
        val drafts = state.optJSONObject("drafts") ?: JSONObject()
        val media = state.optJSONObject("image_drafts") ?: JSONObject()
        if (body.isEmpty()) drafts.remove(scope) else {
            require(drafts.has(scope) || drafts.length() < MAX_DRAFTS) { "workspace.draft_capacity" }
            drafts.put(scope, body)
        }
        if (validated.isEmpty()) media.remove(scope) else {
            require(media.has(scope) || media.length() < MAX_DRAFTS) { "workspace.draft_capacity" }
            media.put(scope, JSONArray(validated.map { JSONObject().put("offset", it.offset).put("media", it.media.value()) }))
        }
        state.put("drafts", drafts).put("image_drafts", media)
    }

    /** Only a new, definitely rejected Human tap can remove its unaccepted row. */
    @Synchronized fun discardOfflineRejection(identity: String, mutationId: String): Boolean {
        var discarded = false
        change { next ->
            val rows = next.getJSONArray("pending")
            val index = (0 until rows.length()).indexOfFirst { rows.getJSONObject(it).let { row ->
                row.optString("identity") == identity && row.optString("mutation_id") == mutationId &&
                    row.optString("state") == WorkspacePublication.PENDING_MANUAL.wire &&
                    row.optString("error") in setOf("conversation.target_offline", "conversation.files_target_unsupported") && row.isNull("message") &&
                    (row.optJSONObject("payload_cache") == null || row.getJSONObject("payload_cache").getString("phase") == RemoteMediaPayloadCache.NOT_STARTED)
            } }
            if (index >= 0) {
                val original = rows.getJSONObject(index); val removed = pendingFrom(original)
                val state = next.getJSONObject("identities").optJSONObject(identity)
                if (removed.files != null) {
                    val peers = state?.optJSONArray("peers") ?: JSONArray()
                    val peer = (0 until peers.length()).map { WorkspacePeer.verified(peers.getJSONObject(it)) }.singleOrNull {
                        it.id == removed.peerId && it.deviceId == removed.deviceId && it.workspaceId == removed.workspaceId
                    }
                    if (original.has("payload_cache") && (state == null || peer == null)) return@change
                    if (peer != null && state != null) {
                        val scope = draftScope(peer, removed.conversationId)
                        val drafts = state.optJSONObject("drafts") ?: JSONObject(); drafts.put(scope, removed.fileText.orEmpty()); state.put("drafts", drafts)
                        val files = state.optJSONObject("file_drafts") ?: JSONObject(); files.put(scope, removed.files.value()); state.put("file_drafts", files)
                    }
                }
                rows.remove(index); discarded = true
            }
        }
        return discarded
    }

    /** An upload that has not started cannot have committed its image publication. The draft is independent. */
    @Synchronized fun discardUnstartedImage(row: WorkspacePending): Boolean {
        var discarded = false
        change { next ->
            val rows = next.getJSONArray("pending")
            val index = (0 until rows.length()).firstOrNull {
                val value = rows.getJSONObject(it)
                !isGroup(value) && value.optString("identity") == row.identity && value.optString("mutation_id") == row.mutationId
            } ?: return@change
            val value = rows.getJSONObject(index)
            val current = pendingFrom(value)
            if (current.requestFingerprint != row.requestFingerprint || current.state != WorkspacePublication.PENDING_MANUAL ||
                current.message != null || current.error == null || current.mediaSources.none { !it.isSticker } ||
                value.optJSONObject("payload_cache")?.opt("phase") != RemoteMediaPayloadCache.NOT_STARTED) return@change
            rows.remove(index); discarded = true
        }
        return discarded
    }

    @Synchronized fun directory(identity: String, peerId: String): JSONObject? {
        load()
        return root.getJSONObject("identities").optJSONObject(identity)?.optJSONObject("directories")
            ?.optJSONObject(peerId)?.let { JSONObject(it.toString()) }
    }

    @Synchronized fun directory(identity: String, peerId: String, value: JSONObject) = change { next ->
        val ids = next.getJSONObject("identities")
        val state = ids.optJSONObject(identity) ?: JSONObject()
        val directories = state.optJSONObject("directories") ?: JSONObject()
        require(directories.has(peerId) || directories.length() < MAX_PEERS)
        val compact = JSONObject(value.toString())
        val contacts = compact.getJSONArray("contacts")
        require(contacts.length() <= 128)
        for (index in 0 until contacts.length()) contacts.getJSONObject(index).remove("avatar_data_url")
        directories.put(peerId, compact); state.put("directories", directories); ids.put(identity, state)
    }

    @Synchronized fun draft(identity: String, scope: String, body: String) = change { next ->
        require(body.length <= MAX_CHARS && body.toByteArray(Charsets.UTF_8).size <= MAX_BODY_BYTES) { "workspace.message_too_large" }
        val ids = next.getJSONObject("identities")
        val state = ids.optJSONObject(identity) ?: JSONObject()
        val drafts = state.optJSONObject("drafts") ?: JSONObject()
        if (body.isEmpty()) drafts.remove(scope) else {
            require(drafts.has(scope) || drafts.length() < MAX_DRAFTS) { "workspace.draft_capacity" }
            drafts.put(scope, body)
        }
        state.put("drafts", drafts); ids.put(identity, state)
    }

    @Synchronized fun pending(identity: String): List<WorkspacePending> {
        load()
        val rows = root.getJSONArray("pending")
        return (0 until rows.length()).map { rows.getJSONObject(it) }.filterNot(::isGroup)
            .map(::pendingFrom).filter { it.identity == identity }
    }
    data class PayloadSnapshot(val rows: List<RemoteMediaPayloadCache.RecoveryRow>, val draftIds: Set<String>)
    private fun payloadRoot(): JSONObject {
        load()
        require(directory.absoluteFile == directory.canonicalFile && !Files.isSymbolicLink(file.toPath()))
        if (!file.exists()) return JSONObject().put("schema_version", 1).put("identities", JSONObject()).put("pending", JSONArray())
        require(file.length() in 1..MAX_BYTES.toLong())
        val bytes = file.inputStream().use { it.readNBytes(MAX_BYTES + 1) }; require(bytes.size <= MAX_BYTES)
        val fresh = JSONObject(String(bytes, Charsets.UTF_8)); require(fresh.getInt("schema_version") == 1 && fresh.opt("identities") is JSONObject)
        val rows = fresh.getJSONArray("pending")
        for (index in 0 until rows.length()) { val value = rows.getJSONObject(index); if (isGroup(value)) groupPendingFrom(value) else pendingFrom(value) }
        return fresh
    }
    @Synchronized fun payloadSnapshot(identity: String): PayloadSnapshot {
        val fresh = payloadRoot(); val rows = fresh.getJSONArray("pending")
        val result = (0 until rows.length()).map { rows.getJSONObject(it) }.filterNot(::isGroup).mapNotNull { value ->
            val row = pendingFrom(value); if (row.identity != identity || row.requestFingerprint == null) null else {
                val metadata = value.optJSONObject("payload_cache")
                RemoteMediaPayloadCache.RecoveryRow(row.mutationId, row.requestFingerprint, row.files, row.mediaSources, row.state.wire,
                    metadata?.getString("phase") ?: RemoteMediaPayloadCache.NOT_STARTED, metadata?.getBoolean("pending") == true)
            }
        }
        val state = fresh.getJSONObject("identities").optJSONObject(identity) ?: JSONObject()
        val drafts = state.optJSONObject("file_drafts") ?: JSONObject()
        val ids = drafts.keys().asSequence().flatMap { scope -> WorkspaceFiles.from(drafts.getJSONArray(scope)).attachments.asSequence() }
            .map { it.getJSONObject("file_ref").getString("file_id") }.toSet()
        val images = state.optJSONObject("image_drafts") ?: JSONObject()
        val imageIds = images.keys().asSequence().flatMap { scope -> readImageDraft(state, scope).asSequence().map { it.media.mediaId } }
        return PayloadSnapshot(result, ids + imageIds)
    }
    @Synchronized fun payloadPhase(identity: String, mutation: String, fingerprint: String, phase: String) {
        val fresh = payloadRoot(); val rows = fresh.getJSONArray("pending")
        val value = (0 until rows.length()).map { rows.getJSONObject(it) }.single { it.optString("identity") == identity && it.optString("mutation_id") == mutation }
        require(pendingFrom(value).requestFingerprint == fingerprint)
        val metadata = value.optJSONObject("payload_cache") ?: return
        require(metadata.getBoolean("pending") && phase in setOf(RemoteMediaPayloadCache.UPLOADING, RemoteMediaPayloadCache.UPLOADED))
        val previous = metadata.getString("phase")
        require(phase == RemoteMediaPayloadCache.UPLOADING || previous in setOf(RemoteMediaPayloadCache.UPLOADING, RemoteMediaPayloadCache.UPLOADED))
        if (previous != RemoteMediaPayloadCache.UPLOADED) metadata.put("phase", phase)
        publishPayloadRoot(fresh)
    }
    @Synchronized fun payloadAcknowledged(identity: String, mutation: String, fingerprint: String) {
        val fresh = payloadRoot(); val rows = fresh.getJSONArray("pending")
        val value = (0 until rows.length()).map { rows.getJSONObject(it) }.singleOrNull { it.optString("identity") == identity && it.optString("mutation_id") == mutation } ?: return
        val row = pendingFrom(value); require(row.requestFingerprint == fingerprint && row.state == WorkspacePublication.CONFIRMED)
        value.optJSONObject("payload_cache")?.put("pending", false)
        publishPayloadRoot(fresh)
    }
    private fun publishPayloadRoot(fresh: JSONObject) {
        try { write(fresh); root = fresh; loaded = true } catch (failure: Exception) { loaded = false; throw failure }
    }

    @Synchronized fun groupPending(identity: String): List<WorkspaceGroupPending> {
        load()
        val rows = root.getJSONArray("pending")
        return (0 until rows.length()).map { rows.getJSONObject(it) }.filter(::isGroup)
            .map(::groupPendingFrom).filter { it.identity == identity }
    }

    @Synchronized fun enqueue(identity: String, peer: WorkspacePeer, conversationId: String, body: String,
        author: WorkspaceAuthor, draftScope: String, now: Long, media: List<WorkspacePreparedMedia> = emptyList(),
        files: WorkspaceFiles? = null, orderedContent: WorkspaceContent? = null, replyToMessageId: String? = null,
        beforePersist: ((WorkspacePending) -> Unit)? = null): WorkspacePending {
        require(files == null || media.isEmpty())
        if (orderedContent != null) require(media.isNotEmpty() && media.all { !it.isSticker } &&
            orderedContent.media.map(WorkspaceProtocol::canonical) ==
            media.map { WorkspaceProtocol.canonical(it.attachment.getJSONObject("media_ref")) })
        val content = orderedContent ?: media.takeIf { it.isNotEmpty() }?.let { WorkspaceHumanContent.build(body, it) }
        val projected = files?.legacyBody(body) ?: content?.let { WorkspaceContentProtocol.legacyBody(it.value()) } ?: body
        require(projected.isNotBlank() && projected.length <= MAX_CHARS && projected.toByteArray(Charsets.UTF_8).size <= MAX_BODY_BYTES) {
            "workspace.message_too_large"
        }
        require(author.kind == "human")
        val initial = WorkspacePending(identity, peer.id, peer.deviceId, peer.workspaceId, conversationId,
            UUID.randomUUID().toString().let { if (content == null && files == null) it else it.replace("-", "") }, projected, now, author,
            content = content, mediaSources = media, files = files, fileText = body.takeIf { files != null },
            replyToMessageId = replyToMessageId)
        WorkspacePresentationProtocol.replyId(if (content != null || files != null) initial.publishRequest().getJSONObject("request") else initial.publishRequest())
        val row = when {
            files != null -> initial.copy(requestFingerprint = WorkspaceFilesProtocol.fingerprint(initial.publishRequest()))
            content != null -> initial.copy(requestFingerprint = workspaceHash(WorkspaceProtocol.canonical(initial.publishRequest())))
            else -> initial
        }
        beforePersist?.invoke(row)
        change { next ->
            val rows = next.getJSONArray("pending")
            // Confirmed records are a bounded receipt cache, not unsent work. Never evict pending/unknown work.
            val all = (0 until rows.length()).map { rows.getJSONObject(it) }.toMutableList()
            while (all.count { it.optString("identity") == identity } >= MAX_PER_IDENTITY) {
                val index = all.indexOfFirst { it.optString("identity") == identity && it.optString("state") == WorkspacePublication.CONFIRMED.wire && !payloadDebt(it) }
                require(index >= 0) { "workspace.pending_capacity" }; all.removeAt(index)
            }
            val serialized = pendingJson(row)
            if (beforePersist != null && (files != null || media.isNotEmpty())) serialized.put("payload_cache", JSONObject().put("pending", true).put("phase", RemoteMediaPayloadCache.NOT_STARTED))
            all.add(serialized); next.put("pending", JSONArray(all))
            if (content == null && replyToMessageId == null) next.getJSONObject("identities").optJSONObject(identity)?.optJSONObject("drafts")?.remove(draftScope)
            if (files != null && replyToMessageId == null) next.getJSONObject("identities").optJSONObject(identity)?.optJSONObject("file_drafts")?.remove(draftScope)
        }
        return row
    }

    @Synchronized fun transitionGroup(identity: String, mutationId: String, state: WorkspacePublication,
        receipt: WorkspaceGroupReceipt? = null, error: String? = null): WorkspaceGroupPending {
        var result: WorkspaceGroupPending? = null
        change(retainConfirmation = if (state == WorkspacePublication.CONFIRMED) identity to mutationId else null) { next ->
            val rows = next.getJSONArray("pending")
            val index = (0 until rows.length()).single { rows.getJSONObject(it).optString("identity") == identity &&
                rows.getJSONObject(it).optString("mutation_id") == mutationId }
            val before = groupPendingFrom(rows.getJSONObject(index))
            require(before.state != WorkspacePublication.CONFIRMED || state == WorkspacePublication.CONFIRMED)
            if (state == WorkspacePublication.CONFIRMED) require(receipt != null &&
                WorkspaceManualGroupMutation.decision(before, receipt, false, false) == WorkspaceReceiptDecision.CONFIRMED)
            result = before.copy(state = state, receipt = receipt ?: before.receipt, error = error)
            rows.put(index, groupPendingJson(result!!))
        }
        return result!!
    }

    @Synchronized fun transition(identity: String, mutationId: String, state: WorkspacePublication,
        message: WorkspaceMessage? = null, error: String? = null): WorkspacePending {
        var result: WorkspacePending? = null
        change(retainConfirmation = if (state == WorkspacePublication.CONFIRMED) identity to mutationId else null) { next ->
            val rows = next.getJSONArray("pending")
            val index = (0 until rows.length()).single { rows.getJSONObject(it).optString("identity") == identity &&
                rows.getJSONObject(it).optString("mutation_id") == mutationId }
            val original = rows.getJSONObject(index); val before = pendingFrom(original)
            require(before.state != WorkspacePublication.CONFIRMED || state == WorkspacePublication.CONFIRMED)
            if (state == WorkspacePublication.CONFIRMED) require(message != null && message.mutationId == mutationId &&
                message.conversationId == before.conversationId && message.body == before.body &&
                message.replyToMessageId == before.replyToMessageId &&
                message.author.actorId == before.author.actorId && message.author.kind == before.author.kind &&
                message.author.deviceId == before.author.deviceId && message.author.workspaceId == before.author.workspaceId)
            if (state == WorkspacePublication.CONFIRMED && before.content != null) require(message?.content == before.content)
            if (state == WorkspacePublication.CONFIRMED && before.files != null) require(message?.files == before.files)
            if (state == WorkspacePublication.CONFIRMED && before.mediaSources.any { !it.isSticker }) {
                val stored = next.getJSONObject("identities").optJSONObject(identity)
                if (stored != null) {
                    val scope = draftScope(before.peerId, before.deviceId, before.workspaceId, before.conversationId)
                    val images = readImageDraft(stored, scope)
                    val ids = before.mediaSources.map { it.mediaId }.toSet()
                    val remaining = images.filterNot { it.media.mediaId in ids }
                    if (remaining.size != images.size) {
                        val body = stored.optJSONObject("drafts")?.optString(scope).orEmpty()
                        val exact = WorkspaceHumanContent.buildOrdered(body, images) == before.content
                        writeImageDraft(stored, scope, if (exact) "" else body, remaining)
                    }
                }
            }
            if (state == WorkspacePublication.CONFIRMED && before.replyToMessageId != null && before.content == null) {
                val stored = next.getJSONObject("identities").optJSONObject(identity)
                if (stored != null) {
                    val scope = draftScope(before.peerId, before.deviceId, before.workspaceId, before.conversationId)
                    val drafts = stored.optJSONObject("drafts")
                    val fileDrafts = stored.optJSONObject("file_drafts")
                    val activeFiles = fileDrafts?.optJSONArray(scope)?.let { WorkspaceFiles.from(it) }
                    if (activeFiles == before.files && readImageDraft(stored, scope).isEmpty() &&
                        drafts?.optString(scope).orEmpty() == (before.fileText ?: before.body)) {
                        drafts?.remove(scope); fileDrafts?.remove(scope)
                    }
                }
            }
            result = before.copy(state = state, message = message ?: before.message, error = error)
            rows.put(index, copyPayload(original, pendingJson(result!!)))
        }
        return result!!
    }

    @Synchronized private fun change(retainConfirmation: Pair<String, String>? = null, block: (JSONObject) -> Unit) {
        load()
        val next = JSONObject(root.toString()); block(next)
        try { write(next, retainConfirmation); root = next } catch (failure: Exception) { loaded = false; throw failure }
    }

    private fun write(value: JSONObject, retainConfirmation: Pair<String, String>? = null) {
        var bytes = value.toString().toByteArray(Charsets.UTF_8)
        if (bytes.size > MAX_BYTES) {
            val rows = value.getJSONArray("pending")
            val candidates = (0 until rows.length()).map { rows.getJSONObject(it) }
                .filter { it.optString("state") == WorkspacePublication.CONFIRMED.wire && !payloadDebt(it) }
                .sortedBy { if (retainConfirmation == (it.optString("identity") to it.optString("mutation_id"))) 1 else 0 }
            for (candidate in candidates) {
                val index = (0 until rows.length()).single { rows.getJSONObject(it) === candidate }
                rows.remove(index)
                bytes = value.toString().toByteArray(Charsets.UTF_8)
                if (bytes.size <= MAX_BYTES) break
            }
            // With no older cache left, a newly verified receipt may evict its own confirmed cache.
            // This atomically removes the original pending row; source history remains authoritative.
        }
        require(bytes.size <= MAX_BYTES) { "workspace.pending_capacity" }
        check(directory.isDirectory || directory.mkdirs()) { "workspace.storage_unavailable" }
        val temporary = File(directory, "workspace_client_v1.json.tmp")
        try {
            FileOutputStream(temporary).use { output -> output.write(bytes); output.fd.sync() }
            Files.move(temporary.toPath(), file.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
        } catch (failure: Exception) {
            temporary.delete(); throw failure
        }
    }

    companion object {
        const val MAX_HISTORY_MESSAGES = 160
        const val MAX_HISTORY_SCOPES = 8
        const val MAX_HISTORY_BYTES = 2 * 1024 * 1024
        private const val MAX_HISTORY_FILE_BYTES = MAX_HISTORY_BYTES + 64 * 1024
        private val shared = mutableMapOf<String, WorkspaceStore>()
        @Synchronized fun shared(directory: File): WorkspaceStore = shared.getOrPut(directory.canonicalPath) { WorkspaceStore(directory) }
        const val MAX_PER_IDENTITY = 128
        const val MAX_BYTES = 2 * 1024 * 1024
        const val MAX_CHARS = 4000
        const val MAX_BODY_BYTES = 16_000
        const val MAX_PEERS = 16
        const val MAX_DRAFTS = 64
        fun draftScope(peer: WorkspacePeer, conversation: String) = draftScope(peer.id, peer.deviceId, peer.workspaceId, conversation)
        private fun draftScope(peerId: String, deviceId: String, workspaceId: String, conversation: String) =
            workspaceHash("$peerId\u0000$deviceId\u0000$workspaceId\u0000$conversation")
        private fun payloadDebt(value: JSONObject) = value.optJSONObject("payload_cache")?.optBoolean("pending") == true
        private fun copyPayload(before: JSONObject, after: JSONObject): JSONObject = after.also { target -> before.optJSONObject("payload_cache")?.let { target.put("payload_cache", JSONObject(it.toString())) } }
        private fun pendingJson(row: WorkspacePending): JSONObject = JSONObject().put("identity", row.identity).put("operation", "publish")
            .put("peer_id", row.peerId).put("source_device_id", row.deviceId).put("source_workspace_id", row.workspaceId)
            .put("conversation_id", row.conversationId).put("mutation_id", row.mutationId)
            .put("created_at_ms", row.createdAtMillis).put("state", row.state.wire)
            .put("message", row.message?.json() ?: JSONObject.NULL).put("error", row.error ?: JSONObject.NULL)
            .also {
                if (row.state == WorkspacePublication.CONFIRMED) require(row.message != null)
                row.replyToMessageId?.let { id -> it.put("reply_to_message_id", id) }
                if (row.state != WorkspacePublication.CONFIRMED || row.content != null || row.files != null) it.put("body", row.body).put("author", row.author.json())
                row.content?.let { content -> it.put("content", content.value()).put("request_fingerprint", row.requestFingerprint)
                    .put("media_sources", JSONArray(row.mediaSources.map { source -> source.value() })) }
                row.files?.let { files -> it.put("files", files.value()).put("file_text", row.fileText)
                    .put("request_fingerprint", row.requestFingerprint) }
            }
        private fun pendingFrom(value: JSONObject): WorkspacePending {
            require(!isGroup(value))
            val message = value.optJSONObject("message")?.let(WorkspaceMessage::from)
            val state = WorkspacePublication.from(workspaceString(value, "state", 32))
            val compact = state == WorkspacePublication.CONFIRMED && !value.has("body") && !value.has("author")
            if (compact) require(message != null)
            val row = WorkspacePending(
                workspaceString(value, "identity", 64), workspaceString(value, "peer_id", 128),
                workspaceString(value, "source_device_id", 256), workspaceString(value, "source_workspace_id", 256),
                workspaceString(value, "conversation_id", 256), workspaceString(value, "mutation_id", 256),
                (if (compact) message!!.body else workspaceString(value, "body", MAX_CHARS))
                    .also { require(it.length <= MAX_CHARS && it.toByteArray(Charsets.UTF_8).size <= MAX_BODY_BYTES) },
                workspaceLong(value, "created_at_ms"), if (compact) message!!.author else WorkspaceAuthor.from(value.getJSONObject("author")),
                state, message, workspaceOptionalString(value, "error", 256),
                value.optJSONObject("content")?.let { WorkspaceContent.from(it) },
                value.optJSONArray("media_sources")?.let { sources ->
                    require(sources.length() in 1..4)
                    (0 until sources.length()).map { WorkspacePreparedMedia.from(sources.getJSONObject(it)) }
                } ?: emptyList(), workspaceOptionalString(value, "request_fingerprint", 64),
                value.optJSONArray("files")?.let { WorkspaceFiles.from(it) },
                if (value.has("file_text")) value.getString("file_text") else null,
                WorkspacePresentationProtocol.replyId(value))
            if (message != null) require(message.replyToMessageId == row.replyToMessageId)
            if (row.content != null) {
                require(row.mutationId.matches(Regex("[0-9a-f]{32}")) && row.mediaSources.size == row.content.media.size &&
                    row.mediaSources.map { WorkspaceProtocol.canonical(it.attachment.getJSONObject("media_ref")) } ==
                    row.content.media.map { WorkspaceProtocol.canonical(it) } && row.body == WorkspaceContentProtocol.legacyBody(row.content.value()) &&
                    row.requestFingerprint == workspaceHash(WorkspaceProtocol.canonical(row.publishRequest())))
            } else if (row.files != null) {
                require(row.mediaSources.isEmpty() && row.fileText != null && row.mutationId.matches(Regex("[0-9a-f]{32}")) &&
                    row.body == row.files.legacyBody(row.fileText) && row.requestFingerprint == WorkspaceFilesProtocol.fingerprint(row.publishRequest()))
            } else require(row.mediaSources.isEmpty() && row.requestFingerprint == null && row.fileText == null)
            value.optJSONObject("payload_cache")?.let { metadata ->
                require(metadata.keys().asSequence().toSet() == setOf("pending", "phase") && metadata.opt("pending") is Boolean && row.requestFingerprint != null)
                require(metadata.getString("phase") in setOf(RemoteMediaPayloadCache.NOT_STARTED, RemoteMediaPayloadCache.UPLOADING, RemoteMediaPayloadCache.UPLOADED))
            }
            return row
        }

        private fun isGroup(value: JSONObject): Boolean = when (value.optString("operation", "publish")) {
            "publish" -> false
            "group_create", "group_dissolve" -> true
            else -> error("workspace.storage_invalid")
        }
        private fun groupPendingJson(row: WorkspaceGroupPending): JSONObject = JSONObject().put("identity", row.identity)
            .put("peer_id", row.peerId).put("source_device_id", row.deviceId).put("source_workspace_id", row.workspaceId)
            .put("operation", row.request.operation).put("mutation_id", row.mutationId).put("creator", row.creator.json())
            .put("request", row.request.json()).put("request_fingerprint", row.fingerprint).put("created_at_ms", row.createdAtMillis)
            .put("state", row.state.wire).put("receipt", row.receipt?.json() ?: JSONObject.NULL).put("error", row.error ?: JSONObject.NULL)

        private fun groupPendingFrom(value: JSONObject): WorkspaceGroupPending {
            require(isGroup(value))
            val request = WorkspaceGroupRequest.from(workspaceString(value, "operation", 32), value.getJSONObject("request"))
            require(request.mutationId == workspaceString(value, "mutation_id", 256)) { "workspace.storage_invalid" }
            val fingerprint = WorkspaceGroups.hex(value, "request_fingerprint", 64)
            require(fingerprint == request.fingerprint) { "workspace.storage_invalid" }
            val row = WorkspaceGroupPending(workspaceString(value, "identity", 64), workspaceString(value, "peer_id", 128),
                workspaceString(value, "source_device_id", 256), workspaceString(value, "source_workspace_id", 512),
                WorkspaceParticipantRef.from(value.getJSONObject("creator")), request, fingerprint, workspaceLong(value, "created_at_ms"),
                WorkspacePublication.from(workspaceString(value, "state", 32)),
                value.optJSONObject("receipt")?.let(WorkspaceGroupReceipt::from), workspaceOptionalString(value, "error", 256))
            require(row.creator.kind == "human")
            if (row.request is WorkspaceGroupRequest.Create) require(row.creator !in row.request.participants)
            if (row.state == WorkspacePublication.CONFIRMED) require(row.receipt != null &&
                WorkspaceManualGroupMutation.decision(row, row.receipt, false, false) == WorkspaceReceiptDecision.CONFIRMED)
            return row
        }
    }
}
