package com.yichen.android.workspace

import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.CharBuffer
import java.nio.charset.CodingErrorAction

/** Pure C2 metadata boundaries. No transport, source authority or content-version oracle. */
internal object WorkspaceAppearanceMetadata {
    const val DESCRIBE = "pdi.appearance.describe"
    const val MANIFEST_READ = "pdi.appearance.manifest.read"
    const val PART_BYTES = 16 * 1024
    const val MAX_MANIFEST_BYTES = 512 * 1024
    private val completionSeal = Any()
    private val lowerHash = Regex("[0-9a-f]{64}")

    data class Request internal constructor(val operation: String, val payload: JSONObject)

    sealed interface DescribeRead {
        fun request(): Request
        fun accept(reply: JSONObject): Description
    }

    sealed interface Description {
        val contentVersion: String?
        val selectionRevision: String?
        val totalByteLength: Int
        val uniqueUploadedAssetBytes: Long
    }

    /** Completion proves only exact metadata assembly; native content validation is still required. */
    sealed interface RawManifest {
        val sourceRef: JSONObject
        val contentVersion: String
        val selectionRevision: String
        val totalByteLength: Int
        fun bytes(): ByteArray
    }

    sealed interface Read {
        fun nextRequest(): Request
        fun accept(reply: JSONObject): RawManifest?
        fun cancel()
    }

    // scopeStamp is caller-owned identity for this read projection, not a grant.
    fun describe(hostSourceRef: JSONObject, sourceRef: JSONObject, scopeStamp: Any): DescribeRead {
        val host = host(hostSourceRef)
        val source = source(sourceRef)
        if (host.person != source.person) invalid("source_mismatch")
        return Describer(Key(host, source, scopeStamp))
    }

    fun begin(description: Description): Read {
        val snapshot = description as? Snapshot ?: invalid()
        if (snapshot.contentVersion == null) throw WorkspaceException("pixel_room.appearance_not_published")
        return Assembler(snapshot, null)
    }

    // Deliberately has no production caller or public verified setter. A future
    // original native wire validator must own the one closed handoff here.
    @Suppress("unused")
    private fun beginRetained(description: Description, raw: RawManifest): Read {
        val snapshot = description as? Snapshot ?: invalid()
        val completed = raw as? CompletedRaw ?: invalid()
        if (completed.seal !== completionSeal) invalid()
        if (snapshot.key.scopeStamp !== completed.snapshot.key.scopeStamp) invalid("scope_changed")
        if (snapshot.key.host != completed.snapshot.key.host || snapshot.key.source != completed.snapshot.key.source)
            invalid("source_mismatch")
        if (snapshot.contentVersion == null || snapshot.contentVersion != completed.contentVersion ||
            snapshot.selectionRevision != completed.selectionRevision || snapshot.totalByteLength != completed.totalByteLength) invalid()
        return Assembler(snapshot, Retained(completed))
    }

    private data class Host(val person: String, val device: String, val workspace: String)
    private data class Source(val person: String, val device: String, val workspace: String) {
        fun json() = JSONObject().put("person_id", person).put("device_id", device)
            .put("source_workspace_id", workspace).put("software_id", "beichen")
    }
    private class Key(val host: Host, val source: Source, val scopeStamp: Any)
    private class Snapshot(val key: Key, override val contentVersion: String?,
        override val selectionRevision: String?, override val totalByteLength: Int,
        override val uniqueUploadedAssetBytes: Long) : Description

    private class CompletedRaw(val snapshot: Snapshot, private val content: ByteArray) : RawManifest {
        val seal = completionSeal
        override val sourceRef get() = snapshot.key.source.json()
        override val contentVersion get() = snapshot.contentVersion ?: invalid()
        override val selectionRevision get() = snapshot.selectionRevision ?: invalid()
        override val totalByteLength get() = content.size
        override fun bytes() = content.copyOf()
        fun boundaryEnd(offset: Int, maximum: Int): Int {
            if (offset !in 0..content.size || offset < content.size && continuation(content[offset])) invalid()
            var end = minOf(offset + maximum, content.size)
            while (end < content.size && continuation(content[end])) end--
            return end
        }
    }
    private class Retained(val raw: CompletedRaw)

    private class Describer(private val key: Key) : DescribeRead {
        private var requested = false
        private var consumed = false
        override fun request(): Request {
            if (requested || consumed) invalid()
            requested = true
            return Request(DESCRIBE, JSONObject().put("source_ref", key.source.json()))
        }
        override fun accept(reply: JSONObject): Description {
            if (!requested || consumed) invalid()
            consumed = true
            exact(reply, "source_ref", "content_version", "selection_revision", "total_byte_length", "unique_uploaded_asset_bytes")
            echo(reply, key.source)
            val version = nullableVersion(reply, "content_version")
            val revision = nullableVersion(reply, "selection_revision")
            val length = unsigned(reply, "total_byte_length")
            val uploaded = unsigned(reply, "unique_uploaded_asset_bytes")
            if (version == null) {
                if (revision != null || length != 0L || uploaded != 0L) invalid()
            } else if (revision != version || length !in 1L..MAX_MANIFEST_BYTES.toLong()) invalid()
            return Snapshot(key, version, revision, length.toInt(), uploaded)
        }
    }

    private class Assembler(private val snapshot: Snapshot, private val retained: Retained?) : Read {
        private var offset = 0
        private var pending = false
        private var finished = false
        private var failed = false
        private var cancelled = false
        private var buffer = if (retained == null) ByteArrayOutputStream(minOf(PART_BYTES, snapshot.totalByteLength)) else null

        override fun nextRequest(): Request {
            live()
            if (pending || finished) invalid()
            pending = true
            return Request(MANIFEST_READ, JSONObject().put("source_ref", snapshot.key.source.json())
                .put("content_version", snapshot.contentVersion).put("byte_offset", offset).put("max_bytes", PART_BYTES)
                .put("known_version", retained?.raw?.contentVersion ?: JSONObject.NULL))
        }

        override fun accept(reply: JSONObject): RawManifest? {
            live()
            if (!pending || finished) invalid()
            pending = false
            try {
                exact(reply, "source_ref", "content_version", "selection_revision", "total_byte_length",
                    "byte_offset", "next_byte_offset", "eof", "cached", "fragment")
                echo(reply, snapshot.key.source)
                if (reply.opt("content_version") != snapshot.contentVersion ||
                    reply.opt("selection_revision") != snapshot.selectionRevision ||
                    unsigned(reply, "total_byte_length") != snapshot.totalByteLength.toLong() ||
                    unsigned(reply, "byte_offset") != offset.toLong()) invalid()
                val next = unsigned(reply, "next_byte_offset")
                val eof = reply.opt("eof") as? Boolean ?: invalid()
                val cached = reply.opt("cached") as? Boolean ?: invalid()
                val fragment = reply.opt("fragment") as? String ?: invalid()
                if (next > snapshot.totalByteLength || eof != (next == snapshot.totalByteLength.toLong())) invalid()
                if (retained != null) {
                    if (!cached || fragment.isNotEmpty() ||
                        next != retained.raw.boundaryEnd(offset, PART_BYTES).toLong()) invalid()
                    finished = true
                    return retained.raw
                }
                if (cached || fragment.isEmpty() || fragment.length > PART_BYTES) invalid()
                val bytes = utf8(fragment)
                if (bytes.size > PART_BYTES || next != offset.toLong() + bytes.size || next <= offset) invalid()
                val output = buffer ?: invalid()
                output.write(bytes)
                offset = next.toInt()
                if (!eof) return null
                val complete = output.toByteArray()
                if (complete.size != snapshot.totalByteLength) invalid()
                strictUtf8(complete)
                buffer = null
                finished = true
                return CompletedRaw(snapshot, complete)
            } catch (error: Exception) {
                failed = true
                buffer = null
                throw error
            }
        }

        override fun cancel() {
            cancelled = true
            pending = false
            buffer = null
        }
        private fun live() {
            if (cancelled) invalid("scope_changed")
            if (failed) invalid()
        }
    }

    private fun exact(value: JSONObject, vararg fields: String) {
        if (value.keys().asSequence().toSet() != fields.toSet()) invalid()
    }
    private fun unsigned(value: JSONObject, name: String): Long {
        val number = value.opt(name)
        if (number !is Int && number !is Long) invalid()
        return (number as Number).toLong().also { if (it < 0) invalid() }
    }
    private fun nullableVersion(value: JSONObject, name: String): String? {
        if (value.isNull(name)) return null
        return (value.opt(name) as? String ?: invalid()).also { if (!lowerHash.matches(it)) invalid() }
    }
    private fun host(value: JSONObject): Host {
        exact(value, "person_id", "device_id", "source_workspace_id")
        val parsed = source(JSONObject().put("person_id", value.opt("person_id"))
            .put("device_id", value.opt("device_id")).put("source_workspace_id", value.opt("source_workspace_id"))
            .put("software_id", "beichen"))
        return Host(parsed.person, parsed.device, parsed.workspace)
    }
    private fun source(value: JSONObject): Source {
        WorkspaceOriginProtocol.source(value)
        return Source(value.getString("person_id"), value.getString("device_id"), value.getString("source_workspace_id"))
    }
    private fun echo(value: JSONObject, expected: Source) {
        val actual = value.optJSONObject("source_ref") ?: invalid()
        if (source(actual) != expected) invalid("source_mismatch")
    }
    private fun utf8(value: String): ByteArray = try {
        val bytes = Charsets.UTF_8.newEncoder().onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT).encode(CharBuffer.wrap(value))
        ByteArray(bytes.remaining()).also { bytes.get(it) }
    } catch (error: Exception) { throw WorkspaceException("workspace.protocol_invalid", false, error) }
    private fun strictUtf8(value: ByteArray) {
        try {
            Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(value))
        } catch (error: Exception) { throw WorkspaceException("workspace.protocol_invalid", false, error) }
    }
    private fun continuation(value: Byte) = (value.toInt() and 0xc0) == 0x80
    private fun invalid(code: String = "protocol_invalid"): Nothing = throw WorkspaceException("workspace.$code")
}
