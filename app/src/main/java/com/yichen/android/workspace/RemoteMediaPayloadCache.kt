package com.yichen.android.workspace

import org.json.JSONObject

/** Local payload ownership only. This never calls a remote transfer or changes its receipt. */
internal object RemoteMediaPayloadCache {
    const val NOT_STARTED = "not_started"
    const val UPLOADING = "uploading"
    const val UPLOADED = "uploaded"
    data class RecoveryRow(val mutation: String, val fingerprint: String, val files: WorkspaceFiles?,
        val media: List<WorkspacePreparedMedia>, val status: String, val phase: String, val pending: Boolean)
    private data class Source(val path: String, val id: String, val origins: List<String>)
    private fun sources(files: WorkspaceFiles?, media: List<WorkspacePreparedMedia>): List<Source> =
        files?.attachments.orEmpty().map { attachment -> val ref = attachment.getJSONObject("file_ref"); val id = ref.getString("file_id")
            Source(path(ref, false), id, listOf("remote-draft:$id", "draft:$id")) } + media.map { prepared ->
            Source(mediaPath(prepared), prepared.mediaId, listOf("prepared:${prepared.mediaId}")) }
    fun command(cache: ((JSONObject) -> JSONObject)?, action: String, vararg fields: Pair<String, Any>) =
        cache?.invoke(JSONObject().put("action", action).also { value -> fields.forEach { value.put(it.first, it.second) } })
    fun scope(kind: String, workspace: String, conversation: String) = "$kind:$workspace:$conversation"
    fun path(reference: JSONObject, image: Boolean): String = "deliveries/${if (image) "sticker" else "file"}-${reference.getString("sha256")}.bin"
    fun mediaPath(media: WorkspacePreparedMedia): String {
        val reference = media.attachment.getJSONObject("media_ref")
        return if (media.isSticker) path(reference, true) else "deliveries/image-${reference.getString("sha256")}.bin"
    }
    fun draft(cache: ((JSONObject) -> JSONObject)?, files: WorkspaceFiles, scope: String) {
        files.attachments.forEach { attachment ->
            val ref = attachment.getJSONObject("file_ref"); val id = ref.getString("file_id")
            command(cache, "bind", "path" to path(ref, false), "lease" to "draft:$id", "next_lease" to "remote-draft:$id", "scope" to scope)
        }
    }
    fun retainImageDraft(cache: ((JSONObject) -> JSONObject)?, media: WorkspacePreparedMedia, scope: String) {
        require(!media.isSticker && cache != null)
        val reference = media.attachment.getJSONObject("media_ref")
        check(command(cache, "retain_image_draft", "scope" to scope, "media_id" to media.mediaId,
            "sha256" to reference.getString("sha256"), "size_bytes" to reference.getLong("byte_length"))?.opt("ok") == true) {
            "workspace.media_source_unavailable"
        }
    }
    fun releaseImageDraft(cache: ((JSONObject) -> JSONObject)?, id: String) {
        command(cache, "release", "lease" to "image-draft:$id")
        command(cache, "release", "lease" to "prepared:$id")
    }
    fun sending(cache: ((JSONObject) -> JSONObject)?, files: WorkspaceFiles?, media: List<WorkspacePreparedMedia>, mutation: String, scope: String,
        journal: String? = null, fingerprint: String? = null) {
        sources(files, media).forEach { source ->
            val origins = if (scope.startsWith("personal:") && source.path.startsWith("deliveries/image-"))
                listOf("image-draft:${source.id}") else source.origins
            origins.forEach { origin ->
            if (journal == null) command(cache, "bind", "path" to source.path, "lease" to origin, "next_lease" to "send:$mutation:${source.id}", "scope" to scope)
            else {
                val result = command(cache, "coordinate", "path" to source.path, "lease" to origin, "next_lease" to "send:$mutation:${source.id}", "scope" to scope,
                    "journal" to journal, "operation" to mutation, "fingerprint" to requireNotNull(fingerprint))
                if (origin.startsWith("image-draft:")) check(result?.opt("coordinated") == true) { "workspace.media_source_unavailable" }
            }
        } }
    }
    fun advance(cache: ((JSONObject) -> JSONObject)?, files: WorkspaceFiles?, media: List<WorkspacePreparedMedia>, mutation: String, phase: String) {
        sources(files, media).forEach { command(cache, "advance", "lease" to "send:$mutation:${it.id}", "phase" to phase) }
    }
    fun abort(cache: ((JSONObject) -> JSONObject)?, files: WorkspaceFiles?, media: List<WorkspacePreparedMedia>, mutation: String, draftIds: Set<String>) {
        sources(files, media).forEach { command(cache, "abort", "lease" to "send:$mutation:${it.id}", "keep_origin" to (it.id in draftIds)) }
    }
    /** Read-only original-journal evidence drives every recovery; absence alone never releases an effect-started owner. */
    fun reconcile(cache: ((JSONObject) -> JSONObject)?, journal: String, rows: List<RecoveryRow>, draftIds: Set<String>,
        current: () -> Boolean = { true }, acknowledge: (RecoveryRow) -> Unit) {
        if (cache == null) return
        fun checkCurrent() { check(current()) { "workspace.scope_changed" } }
        val byId = rows.associateBy { it.mutation }
        val observed = mutableMapOf<String, JSONObject>()
        fun matches(owner: JSONObject, row: RecoveryRow, source: Source): Boolean {
            val c = owner.optJSONObject("coordination") ?: return owner.optString("state") == "cached"
            val paths = owner.optJSONArray("paths") ?: return false
            return c.optString("journal") == journal && c.optString("operation") == row.mutation && c.optString("fingerprint") == row.fingerprint &&
                paths.length() == 1 && paths.getJSONObject(0).optString("path") == source.path
        }
        var after: String? = null
        do {
            checkCurrent()
            val page = cache(JSONObject().put("action", "owners").put("after", after ?: JSONObject.NULL).put("limit", 128))
            val owners = page.getJSONArray("owners")
            for (index in 0 until owners.length()) {
                checkCurrent()
                val owner = owners.getJSONObject(index); observed[owner.getString("lease")] = owner
                val coordination = owner.optJSONObject("coordination") ?: continue
                if (coordination.optString("journal") != journal) continue
                val row = byId[coordination.getString("operation")]
                val phase = coordination.getString("phase")
                if (row == null) {
                    if (phase !in setOf("preparing", "durable")) continue
                    val origin = coordination.getString("origin_lease")
                    val keep = origin.substringAfter(':', "") in draftIds
                    command(cache, "abort", "lease" to owner.getString("lease"), "keep_origin" to keep)
                } else {
                    val expected = sources(row.files, row.media).singleOrNull { "send:${row.mutation}:${it.id}" == owner.optString("lease") } ?: continue
                    if (!matches(owner, row, expected)) continue
                    command(cache, "advance", "lease" to owner.getString("lease"), "phase" to "durable")
                    if (row.phase == UPLOADED) command(cache, "advance", "lease" to owner.getString("lease"), "phase" to "effect_complete")
                }
            }
            after = page.optString("next").takeIf { !page.isNull("next") && it.isNotEmpty() }
        } while (after != null)
        for (row in rows.filter { it.pending }) {
            checkCurrent()
            if (sources(row.files, row.media).any { source -> observed["send:${row.mutation}:${source.id}"]?.let { !matches(it, row, source) } == true }) continue
            if (row.status == "confirmed") confirmed(cache, row.files, row.media, row.mutation)
            else if (row.status == "no_effect" && row.phase in setOf(NOT_STARTED, UPLOADED)) abort(cache, row.files, row.media, row.mutation, draftIds)
            else continue
            checkCurrent(); acknowledge(row)
        }
    }
    fun confirmed(cache: ((JSONObject) -> JSONObject)?, files: WorkspaceFiles?, media: List<WorkspacePreparedMedia>, mutation: String, scope: String? = null) {
        val ids = files?.attachments.orEmpty().map { it.getJSONObject("file_ref").getString("file_id") } + media.map { it.mediaId }
        if (scope != null) {
            files?.attachments?.forEach { attachment -> val ref = attachment.getJSONObject("file_ref"); val id = ref.getString("file_id")
                command(cache, "bind", "path" to path(ref, false), "lease" to "send:$mutation:$id", "next_lease" to "send:$mutation:$id", "scope" to scope) }
            media.forEach { prepared -> val id = prepared.mediaId
                command(cache, "bind", "path" to mediaPath(prepared), "lease" to "send:$mutation:$id", "next_lease" to "send:$mutation:$id", "scope" to scope) }
        }
        ids.forEach { command(cache, "settle", "lease" to "send:$mutation:$it") }
    }
    fun removeDraft(cache: ((JSONObject) -> JSONObject)?, fileId: String) {
        command(cache, "release", "lease" to "remote-draft:$fileId")
        command(cache, "release", "lease" to "draft:$fileId")
    }
    fun restoreFiles(cache: ((JSONObject) -> JSONObject)?, files: WorkspaceFiles?, mutation: String, scope: String) {
        files?.attachments?.forEach { attachment -> val ref = attachment.getJSONObject("file_ref"); val id = ref.getString("file_id")
            command(cache, "bind", "path" to path(ref, false), "lease" to "send:$mutation:$id", "next_lease" to "remote-draft:$id", "scope" to scope) }
    }
    fun receivedPath(kind: String, workspace: String, reference: JSONObject): String {
        val id = reference.optString("media_id").ifEmpty { reference.getString("file_id") }
        return "deliveries/${if (kind == "server") "server-$workspace" else "remote"}-$id-${reference.getString("sha256")}.bin"
    }
    fun available(cache: ((JSONObject) -> JSONObject)?, path: String): Boolean =
        command(cache, "inspect", "path" to path)?.optBoolean("expired") != true
}
