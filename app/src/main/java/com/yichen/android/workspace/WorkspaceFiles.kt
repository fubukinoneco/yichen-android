package com.yichen.android.workspace

import org.json.JSONArray
import org.json.JSONObject

/** Human file descriptors are separate from the image-only content-v1 vocabulary. */
internal data class WorkspaceFiles private constructor(val json: String) {
    fun value() = JSONArray(json)
    val attachments get() = value().let { rows -> (0 until rows.length()).map { rows.getJSONObject(it) } }
    fun legacyBody(text: String): String = (listOf(text).filter { it.isNotBlank() } +
        attachments.map { "[\u6587\u4ef6\uff1a${it.getString("display_name")}]" }).joinToString("\n")
    fun textFromBody(body: String): String {
        val suffix = legacyBody("")
        return if (body == suffix) "" else body.removeSuffix("\n$suffix")
    }
    companion object {
        fun from(value: JSONArray): WorkspaceFiles {
            require(value.length() in 1..4) { "workspace.file_descriptor_invalid" }
            val ids = HashSet<String>()
            for (index in 0 until value.length()) {
                val attachment = value.getJSONObject(index)
                require(attachment.keys().asSequence().toSet() == setOf("file_ref", "display_name"))
                val name = attachment.getString("display_name")
                require(name.isNotBlank() && name.codePointCount(0, name.length) <= 255 && name.none { Character.isISOControl(it) })
                val ref = attachment.getJSONObject("file_ref")
                reference(ref)
                require(ids.add(ref.getString("file_id")))
            }
            return WorkspaceFiles(WorkspaceProtocol.canonical(value))
        }
        fun reference(value: JSONObject) {
            require(value.keys().asSequence().toSet() == setOf("version", "file_id", "sha256", "byte_length", "mime_type"))
            require(WorkspaceProtocol.integer(value, "version") == 1L &&
                value.getString("file_id").matches(Regex("[0-9a-f]{32}")) && value.getString("sha256").matches(Regex("[0-9a-f]{64}")) &&
                WorkspaceProtocol.integer(value, "byte_length") in 0..MAX_BYTES)
            val mime = value.getString("mime_type")
            require(mime.length <= 127 && '/' in mime && mime.all { it.code in 33..126 })
        }
        const val MAX_BYTES = 32L * 1024 * 1024
    }
}

internal object WorkspaceFilesProtocol {
    const val CAPABILITY = "conversation.files.v1"
    val operations = setOf("file_capabilities_v1", "file_prepare_v1", "file_publish_v1", "file_receipt_v1", "file_metadata_v1")
    /** The Host's business receipt hash is distinct from wire idempotency's full-payload hash. */
    fun fingerprint(value: JSONObject): String = workspaceHash(WorkspaceProtocol.canonical(JSONArray()
        .put("yichen.conversation.files.v1").put(value.getJSONObject("request")).put(value.getJSONArray("files"))))
    fun capabilities(value: JSONObject) {
        require(value.keys().asSequence().toSet() == setOf("version", "capability", "max_file_bytes", "max_files") &&
            WorkspaceProtocol.integer(value, "version") == 1L && value.opt("capability") == CAPABILITY &&
            WorkspaceProtocol.integer(value, "max_file_bytes") == WorkspaceFiles.MAX_BYTES && WorkspaceProtocol.integer(value, "max_files") == 4L)
    }
    fun request(operation: String, value: JSONObject, clientVersion: String) {
        require(clientVersion == WorkspaceOriginProtocol.CLIENT_VERSION) { "workspace.file_publication_unsupported" }
        val names = when (operation) {
            "file_capabilities_v1" -> emptySet()
            "file_prepare_v1" -> setOf("conversation_id")
            "file_publish_v1" -> setOf("version", "request", "files")
            "file_receipt_v1" -> setOf("mutation_id", "request_fingerprint")
            "file_metadata_v1" -> setOf("conversation_id", "message_ids")
            else -> error("workspace.file_descriptor_invalid")
        }
        require(value.keys().asSequence().toSet() == names)
        if ("conversation_id" in names) hex(value, "conversation_id", 32)
        if ("mutation_id" in names) hex(value, "mutation_id", 32)
        if ("request_fingerprint" in names) hex(value, "request_fingerprint", 64)
        if (operation == "file_publish_v1") {
            require(WorkspaceProtocol.integer(value, "version") == 1L)
            val original = value.getJSONObject("request")
            val keys = original.keys().asSequence().toSet()
            require(keys == setOf("conversation_id", "mutation_id", "body", "author") ||
                keys == setOf("conversation_id", "mutation_id", "body", "author", "reply_to_message_id"))
            WorkspaceProtocol.validateRequest("publish", original, clientVersion)
            hex(original, "conversation_id", 32); hex(original, "mutation_id", 32)
            val files = WorkspaceFiles.from(value.getJSONArray("files"))
            val body = original.getString("body")
            require(files.legacyBody(files.textFromBody(body)) == body)
        }
        if (operation == "file_metadata_v1") {
            val ids = value.getJSONArray("message_ids")
            require(ids.length() <= 100)
            val strings = (0 until ids.length()).map { ids.getString(it).also { id -> require(id.matches(Regex("[0-9a-f]{32}"))) } }
            require(strings.distinct().size == strings.size)
        }
    }
    fun metadata(value: JSONObject, conversation: String, ids: Set<String>): Map<String, WorkspaceFiles> {
        require(value.keys().asSequence().toSet() == setOf("version", "conversation_id", "messages") &&
            WorkspaceProtocol.integer(value, "version") == 1L && value.getString("conversation_id") == conversation)
        val rows = value.getJSONArray("messages")
        require(rows.length() <= ids.size)
        val result = LinkedHashMap<String, WorkspaceFiles>()
        for (index in 0 until rows.length()) {
            val row = rows.getJSONObject(index)
            require(row.keys().asSequence().toSet() == setOf("message_id", "files"))
            val id = row.getString("message_id")
            require(id in ids && result.put(id, WorkspaceFiles.from(row.getJSONArray("files"))) == null)
        }
        return result
    }
    fun result(operation: String, request: JSONObject, value: JSONObject, clientVersion: String) {
        when (operation) {
            "file_capabilities_v1" -> capabilities(value)
            "file_prepare_v1" -> require(value.keys().asSequence().toSet() == setOf("version", "conversation_id") &&
                WorkspaceProtocol.integer(value, "version") == 1L && value.opt("conversation_id") == request.opt("conversation_id"))
            "file_metadata_v1" -> metadata(value, request.getString("conversation_id"), request.getJSONArray("message_ids").let {
                (0 until it.length()).map { index -> it.getString(index) }.toSet()
            })
            "file_publish_v1", "file_receipt_v1" -> {
                val published = value.opt("status") == "published"
                val fields = setOf("version", "status", "mutation_id", "request_fingerprint") + if (published) setOf("message", "files") else emptySet()
                val original = if (operation == "file_publish_v1") request.getJSONObject("request") else request
                require(value.keys().asSequence().toSet() == fields && WorkspaceProtocol.integer(value, "version") == 1L &&
                    value.opt("mutation_id") == original.opt("mutation_id") && (published || value.opt("status") == "not_found"))
                val fingerprint = if (operation == "file_publish_v1") fingerprint(request) else request.getString("request_fingerprint")
                require(value.opt("request_fingerprint") == fingerprint)
                if (published) {
                    val message = WorkspaceMessage.fromFiles(value)
                    WorkspaceProtocol.validateResult(if (operation == "file_publish_v1") "publish" else "receipt", original,
                        JSONObject().put("status", "published").put("mutation_id", value.get("mutation_id")).put("message", value.get("message")), clientVersion)
                    require(message.mutationId == original.opt("mutation_id") && message.author.kind == "human")
                    if (operation == "file_publish_v1") require(message.conversationId == original.opt("conversation_id") &&
                        message.files == WorkspaceFiles.from(request.getJSONArray("files")) && message.body == original.getString("body"))
                }
            }
            else -> error("workspace.file_descriptor_invalid")
        }
    }
    private fun hex(value: JSONObject, key: String, length: Int) { require(value.getString(key).matches(Regex("[0-9a-f]{$length}"))) }
}
