package com.yichen.android

import android.system.Os
import android.system.OsConstants
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.nio.channels.FileChannel
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.OpenOption
import java.nio.file.StandardCopyOption
import java.nio.file.StandardOpenOption
import java.nio.file.attribute.BasicFileAttributes
import java.util.Base64
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

/** Identity-private image libraries. Historical migration receipts are retained, never resumed. */
internal class PrivateImageLibraryStore(runtimeRoot: File, private val namespace: String,
    private val current: () -> Unit, private val legacyLibraryPresent: () -> Boolean,
    private val scopeToken: String,
    private val syncDirectory: (File) -> Unit = ::syncAndroidDirectory,
    private val processToken: String = currentProcessToken(),
    private val processAlive: (String) -> Boolean = ::isProcessAlive,
    private val deleteFile: (File) -> Unit = { Files.delete(it.toPath()) }) {
    private data class Blob(val path: String, val sha: String, val size: Long)
    private data class Candidate(val blob: Blob, val kind: String, var key: String?)
    private data class Operation(val id: String, val process: String, val scope: String, var closed: Boolean,
        val candidates: MutableList<Candidate>, var catalogStaged: Boolean = false)
    private data class State(val binding: String, var migration: JSONObject, val operations: MutableList<Operation>,
        var catalogPublished: Boolean = false)

    private val runtime = runtimeRoot.absoluteFile.also {
        current()
        require(it == it.canonicalFile) { "image_private_root_invalid" }
        if (!it.exists()) {
            val parent = it.parentFile ?: fail("image_private_root_invalid")
            if (parent != parent.canonicalFile || !parent.isDirectory || !it.mkdir()) fail("image_private_root_invalid")
            syncDirectory(parent)
        }
        require(it.isDirectory) { "image_private_root_invalid" }
    }
    private val root = File(runtime, "image_libraries/$namespace").absoluteFile.also {
        require(namespace in setOf("memes", "framework_stickers") && validText(scopeToken) && validText(processToken))
        require(it == it.canonicalFile && it.toPath().startsWith(runtime.toPath()))
    }
    private val data = File(root, "data")
    private val control = File(root, "state.json")
    private val controlPending = File(root, "state.pending")
    private val processLock = locks.computeIfAbsent(root.path) { ReentrantLock() }
    fun call(operation: String, request: JSONObject): JSONObject = locked {
        when (operation) {
            "status" -> keys(request, emptySet())
            "begin", "finish" -> keys(request, setOf("binding_id", "operation_id"))
            "list" -> keys(request, setOf("binding_id"))
            "read" -> keys(request, setOf("binding_id", "path"))
            "write" -> keys(request, setOf("binding_id", "path", "content_base64", "expected_sha256", "transaction_id"))
            "delete" -> keys(request, setOf("binding_id", "path"), setOf("transaction_id"))
            else -> fail("operation_not_allowed")
        }
        if (operation != "status" && request.opt("binding_id") !is String) fail("arguments_invalid")
        if (operation in setOf("begin", "finish") && !ID.matches(request.optString("operation_id"))) fail("arguments_invalid")
        if (operation in setOf("read", "write", "delete")) requirePath(request.opt("path") as? String ?: fail("arguments_invalid"))
        if (operation == "write" && (request.opt("content_base64") !is String || !ID.matches(request.optString("transaction_id")))) fail("arguments_invalid")
        if (operation == "write" && (!request.isNull("expected_sha256") &&
                (request.opt("expected_sha256") !is String || !HASH.matches(request.getString("expected_sha256"))))) fail("arguments_invalid")
        val state = loadState()
        if (operation != "status" && request.optString("binding_id") != state.binding) fail("binding_changed")
        val ready = ensureReady(state)
        if (operation == "status") {
            keys(request, emptySet())
            return@locked JSONObject().put("state", ready ?: "ready").put("binding_id", state.binding)
                .put("storage", "internal").put("relative_path", "image_libraries/$namespace")
                .put("transactional", true).put("migration_phase", state.migration.optString("phase"))
                .put("migration_copied", state.migration.optJSONArray("objects")?.length() ?: 0)
                .put("migration_total", state.migration.optInt("total_refs"))
                .put("migration_cleaned", state.migration.optJSONArray("cleaned")?.length() ?: 0)
                .put("migration_work_pending", false)
                .put("migration_access_required", false)
                .put("migration_cleanup_error", if (state.migration.optString("phase") == "published") "migration_retired" else JSONObject.NULL)
                .put("migration_cleanup_pending", state.migration.optString("phase") == "published")
                .put("cleanup_pending", state.operations.any { it.closed && it.candidates.isNotEmpty() })
        }
        if (ready != null) fail(ready)
        when (operation) {
            "begin" -> {
                keys(request, setOf("binding_id", "operation_id"))
                val id = request.getString("operation_id"); if (!ID.matches(id)) fail("arguments_invalid")
                val found = state.operations.singleOrNull { it.id == id }
                if (found == null) {
                    if (state.operations.size >= MAX_OPERATIONS) fail("cleanup_capacity")
                    state.operations.add(Operation(id, processToken, scopeToken, false, mutableListOf()))
                    saveState(state)
                } else if (found.process != processToken || found.scope != scopeToken || found.closed) fail("transaction_changed")
                JSONObject().put("operation_id", id)
            }
            "finish" -> {
                keys(request, setOf("binding_id", "operation_id"))
                val id = request.getString("operation_id"); if (!ID.matches(id)) fail("arguments_invalid")
                state.operations.singleOrNull { it.id == id }?.let {
                    if (it.process != processToken || it.scope != scopeToken) fail("transaction_changed")
                    it.closed = true; saveState(state)
                }
                recoverOperations(state)
                JSONObject().put("finished", true).put("cleanup_pending", state.operations.any { it.id == id })
            }
            "read" -> {
                keys(request, setOf("binding_id", "path"))
                val path = request.getString("path"); requirePath(path)
                val bytes = readOptional(target(path), if (path == "catalog.json") MAX_CATALOG else MAX_IMAGE)
                JSONObject().put("exists", bytes != null).also { result -> bytes?.let {
                    result.put("content_base64", Base64.getEncoder().encodeToString(it))
                    if (path == "catalog.json") result.put("sha256", hash(it))
                } }
            }
            "list" -> {
                keys(request, setOf("binding_id"))
                val paths = mutableListOf<String>()
                if (regular(target("catalog.json"))) paths.add("catalog.json")
                checked(File(data, "blobs")).listFiles()?.filter { BLOB.matches(it.name) }?.sortedBy { it.name }?.forEach {
                    if (!regular(checked(it))) fail("image_private_invalid")
                    paths.add("blobs/${it.name}")
                }
                JSONObject().put("paths", JSONArray(paths))
            }
            "write" -> {
                keys(request, setOf("binding_id", "path", "content_base64", "expected_sha256", "transaction_id"))
                val path = request.getString("path"); requirePath(path)
                val op = activeOperation(state, request.getString("transaction_id"))
                val maximum = if (path == "catalog.json") MAX_CATALOG else MAX_IMAGE
                val encoded = request.getString("content_base64")
                if (encoded.length > maximum * 4L / 3 + 8) fail("file_too_large")
                val bytes = try { Base64.getDecoder().decode(encoded) } catch (_: Exception) { fail("arguments_invalid") }
                if (bytes.isEmpty() || bytes.size > maximum) fail("file_too_large")
                if (path == "catalog.json") writeCatalog(state, op, bytes, request.opt("expected_sha256") as? String)
                else {
                    if (!request.isNull("expected_sha256")) fail("arguments_invalid")
                    writeBlob(state, op, path, bytes)
                    JSONObject().put("written", true)
                }
            }
            "delete" -> {
                keys(request, setOf("binding_id", "path"), setOf("transaction_id"))
                val path = request.getString("path"); if (path == "catalog.json") fail("path_invalid"); requirePath(path)
                if (request.has("transaction_id")) activeOperation(state, request.getString("transaction_id"))
                val refs = references(readOptional(target("catalog.json"), MAX_CATALOG))
                if (path in refs) fail("image_in_use")
                val candidate = state.operations.flatMap { it.candidates }.firstOrNull { it.blob.path == path && it.kind == "removed" }
                    ?: fail("cleanup_unrecorded")
                val deleted = deleteCandidate(candidate)
                if (deleted) {
                    state.operations.forEach { it.candidates.removeAll { item -> item.blob.path == path } }
                    saveState(state)
                } else fail("cleanup_pending")
                JSONObject().put("deleted", true)
            }
            else -> fail("operation_not_allowed")
        }
    }

    private fun <T> locked(action: () -> T): T = processLock.withLock {
        current(); createDirectory(root)
        val lockFile = checked(File(root, ".library.lock"))
        FileChannel.open(lockFile.toPath(), setOf<OpenOption>(StandardOpenOption.READ, StandardOpenOption.WRITE,
            StandardOpenOption.CREATE, LinkOption.NOFOLLOW_LINKS)).use { channel -> channel.lock().use {
            current(); action()
        } }
    }

    private fun checked(file: File): File = file.absoluteFile.also {
        if (it != it.canonicalFile || it != root && !it.toPath().startsWith(root.toPath())) fail("image_private_path_invalid")
    }

    private fun createDirectory(file: File) {
        if (file == root) {
            val parent = File(runtime, "image_libraries")
            if (parent != parent.canonicalFile || parent.exists() && !parent.isDirectory) fail("image_private_path_invalid")
            if (!parent.isDirectory) {
                if (!parent.mkdir()) fail("image_private_unavailable")
                syncDirectory(runtime)
            }
        }
        val exact = checked(file)
        if (exact.exists() && !exact.isDirectory) fail("image_private_unavailable")
        if (!exact.isDirectory) {
            if (!exact.mkdir()) fail("image_private_unavailable")
            syncDirectory(exact.parentFile)
        }
        current()
    }

    private fun regular(file: File): Boolean {
        val exact = checked(file)
        if (!Files.exists(exact.toPath(), LinkOption.NOFOLLOW_LINKS)) return false
        val attrs = Files.readAttributes(exact.toPath(), BasicFileAttributes::class.java, LinkOption.NOFOLLOW_LINKS)
        if (!attrs.isRegularFile || attrs.isSymbolicLink) fail("image_private_invalid")
        return true
    }

    private fun fingerprint(file: File): String? = if (!regular(file)) null else
        Files.readAttributes(file.toPath(), BasicFileAttributes::class.java, LinkOption.NOFOLLOW_LINKS).let {
            "${it.fileKey()}:${it.size()}:${it.lastModifiedTime().toMillis()}"
        }

    private fun readOptional(file: File, maximum: Int): ByteArray? {
        if (!regular(file)) return null
        val before = fingerprint(file)
        val output = ByteArrayOutputStream()
        FileChannel.open(file.toPath(), setOf<OpenOption>(StandardOpenOption.READ, LinkOption.NOFOLLOW_LINKS)).use { input ->
            if (input.size() !in 1..maximum.toLong()) fail("image_private_invalid")
            val buffer = ByteBuffer.allocate(32 * 1024)
            while (true) {
                current(); buffer.clear(); val count = input.read(buffer)
                if (count < 0) break
                if (count == 0 || output.size() + count > maximum) fail("image_private_invalid")
                output.write(buffer.array(), 0, count)
            }
        }
        if (before != fingerprint(file)) fail("image_private_changed")
        return output.toByteArray()
    }

    private fun writeFresh(file: File, bytes: ByteArray) {
        current(); checked(file)
        FileChannel.open(file.toPath(), setOf<OpenOption>(StandardOpenOption.WRITE, StandardOpenOption.CREATE_NEW,
            LinkOption.NOFOLLOW_LINKS)).use { output ->
            var offset = 0
            while (offset < bytes.size) {
                current(); val count = minOf(32 * 1024, bytes.size - offset)
                val buffer = ByteBuffer.wrap(bytes, offset, count)
                while (buffer.hasRemaining()) if (output.write(buffer) <= 0) fail("image_private_write_failed")
                offset += count
            }
            output.force(true)
        }
        current()
    }

    private fun replace(file: File, pending: File, bytes: ByteArray) {
        if (Files.exists(pending.toPath(), LinkOption.NOFOLLOW_LINKS)) {
            if (!regular(pending)) fail("image_private_invalid")
            Files.delete(pending.toPath())
        }
        writeFresh(pending, bytes)
        current(); Files.move(pending.toPath(), file.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
        syncDirectory(file.parentFile); current()
    }

    private fun target(path: String): File { requirePath(path); return checked(File(data, path)) }
    private fun requirePath(path: String) { if (!MobileMemeDocuments.validPath(path)) fail("path_invalid") }
    private fun blob(path: String, sha: String, size: Long): Blob {
        if (!path.startsWith("blobs/") || !MobileMemeDocuments.validPath(path) || !HASH.matches(sha) ||
            path.substringAfter('/').substringBeforeLast('.') != sha || size !in 1..MAX_IMAGE.toLong()) fail("catalog_invalid")
        return Blob(path, sha, size)
    }

    private fun references(bytes: ByteArray?): Map<String, Blob> {
        if (bytes == null) return emptyMap()
        if (bytes.size !in 1..MAX_CATALOG) fail("catalog_invalid")
        val row = JSONObject(text(bytes))
        if (row.opt("schema_version") != 1 || !integer(row.opt("revision"), 0, Long.MAX_VALUE - 1)) fail("catalog_invalid")
        val items = row.getJSONArray("items")
        if (namespace == "memes") {
            if (row.keys().asSequence().toSet() != setOf("schema_version", "revision", "categories", "tags", "items", "command_profile")) fail("catalog_invalid")
            val categories = taxonomy(row.getJSONArray("categories")); val tags = taxonomy(row.getJSONArray("tags"))
            if (row.opt("command_profile") !is JSONObject) fail("catalog_invalid")
            for (index in 0 until items.length()) {
                val item = items.getJSONObject(index)
                if (item.opt("name") !is String || item.opt("enabled") !is Boolean || item.opt("deleted") !is Boolean ||
                    item.optString("category_id") !in categories) fail("catalog_invalid")
                val names = item.getJSONArray("tag_ids")
                for (i in 0 until names.length()) if (names.get(i) !is String || names.getString(i) !in tags) fail("catalog_invalid")
            }
        } else if (row.keys().asSequence().toSet() != setOf("schema_version", "revision", "items")) fail("catalog_invalid")
        val result = linkedMapOf<String, Blob>(); val ids = mutableSetOf<String>()
        for (index in 0 until items.length()) {
            val item = items.getJSONObject(index); val id = item.getString("id")
            if (!validText(id) || !ids.add(id)) fail("catalog_invalid")
            if (namespace == "framework_stickers") {
                if (!Regex("st_[0-9a-f]{32}").matches(id)) fail("catalog_invalid")
                val tags = item.getJSONArray("tags")
                if (tags.length() !in 1..64) fail("catalog_invalid")
                val known = mutableSetOf<String>()
                for (i in 0 until tags.length()) {
                    val tag = tags.get(i)
                    if (tag !is String || tag.trim() != tag || tag.codePointCount(0, tag.length) !in 1..32 ||
                        tag.any { it.code < 32 || it.code in 127..159 } || !known.add(tag)) fail("catalog_invalid")
                }
            }
            for (name in listOf("original", "small")) {
                if (item.isNull(name)) { if (name == "original") fail("catalog_invalid"); continue }
                val image = item.getJSONObject(name)
                if (!integer(image.opt("size_bytes"), 1, MAX_IMAGE.toLong()) || !integer(image.opt("width"), 1, 4096) ||
                    !integer(image.opt("height"), 1, 4096) || !integer(image.opt("frames"), 1, 200)) fail("catalog_invalid")
                val candidate = blob(image.getString("path"), image.getString("sha256"), image.getLong("size_bytes"))
                if (image.getString("mime_type") != MIME[candidate.path.substringAfterLast('.')]) fail("catalog_invalid")
                if (result[candidate.path]?.let { it != candidate } == true) fail("catalog_invalid")
                result[candidate.path] = candidate
            }
        }
        return result
    }

    private fun taxonomy(rows: JSONArray): Set<String> {
        val result = mutableSetOf<String>(); val names = mutableSetOf<String>()
        for (i in 0 until rows.length()) {
            val item = rows.getJSONObject(i)
            if (item.opt("id") !is String || !validText(item.getString("id")) || item.opt("name") !is String ||
                !validText(item.getString("name")) || item.opt("enabled") !is Boolean || !result.add(item.getString("id")) ||
                !names.add(item.getString("name"))) fail("catalog_invalid")
        }
        return result
    }

    private fun verifyBlob(file: File, blob: Blob): ByteArray {
        val bytes = readOptional(file, MAX_IMAGE) ?: fail("image_unavailable")
        if (bytes.size.toLong() != blob.size || hash(bytes) != blob.sha) fail("image_changed")
        return bytes
    }

    private fun loadState(): State {
        val bytes = readOptional(control, MAX_STATE)
        if (bytes == null) {
            if (data.exists()) fail("migration_conflict")
            if (controlPending.exists() || root.listFiles()?.any { it.name.startsWith("migration-") } != false)
                fail("migration_conflict")
            return State(UUID.randomUUID().toString(), JSONObject().put("phase", "uninitialized"), mutableListOf()).also(::saveState)
        }
        val json = JSONObject(text(bytes))
        val fields = json.keys().asSequence().toSet()
        if (fields - "catalog_published" != setOf("schema_version", "namespace", "binding_id", "migration", "operations") ||
            json.has("catalog_published") && json.opt("catalog_published") !is Boolean ||
            json.opt("schema_version") != 1 || json.optString("namespace") != namespace || !validText(json.optString("binding_id"))) fail("image_private_invalid")
        val operations = json.getJSONArray("operations")
        if (operations.length() > MAX_OPERATIONS) fail("image_private_invalid")
        val result = mutableListOf<Operation>(); val ids = mutableSetOf<String>()
        for (i in 0 until operations.length()) {
            val row = operations.getJSONObject(i); val id = row.getString("id")
            if (!ID.matches(id) || !ids.add(id) || !validText(row.getString("process")) || !validText(row.getString("scope")) || row.opt("closed") !is Boolean) fail("image_private_invalid")
            val candidates = row.getJSONArray("candidates"); if (candidates.length() > MAX_CANDIDATES) fail("image_private_invalid")
            val known = mutableSetOf<String>(); val values = mutableListOf<Candidate>()
            for (j in 0 until candidates.length()) {
                val value = candidates.getJSONObject(j); val candidate = blob(value.getString("path"), value.getString("sha256"), value.getLong("size_bytes"))
                val kind = value.getString("kind")
                if (kind !in setOf("new", "removed") || !known.add(candidate.path)) fail("image_private_invalid")
                values.add(Candidate(candidate, kind, value.optString("key").takeIf { it.isNotEmpty() }))
            }
            result.add(Operation(id, row.getString("process"), row.getString("scope"), row.getBoolean("closed"), values,
                row.optBoolean("catalog_staged")))
        }
        if (controlPending.exists()) { if (!regular(controlPending)) fail("image_private_invalid"); Files.delete(controlPending.toPath()) }
        return State(json.getString("binding_id"), json.getJSONObject("migration"), result,
            json.optBoolean("catalog_published") || json.getJSONObject("migration").optString("catalog_sha").isNotEmpty())
    }

    private fun saveState(state: State) {
        val json = JSONObject().put("schema_version", 1).put("namespace", namespace).put("binding_id", state.binding)
            .put("catalog_published", state.catalogPublished)
            .put("migration", state.migration).put("operations", JSONArray(state.operations.map { op ->
                JSONObject().put("id", op.id).put("process", op.process).put("scope", op.scope).put("closed", op.closed)
                    .put("catalog_staged", op.catalogStaged).put("candidates", JSONArray(op.candidates.map { value ->
                        JSONObject().put("path", value.blob.path).put("sha256", value.blob.sha).put("size_bytes", value.blob.size)
                            .put("kind", value.kind).put("key", value.key ?: JSONObject.NULL)
                    }))
            }))
        val bytes = json.toString().toByteArray(Charsets.UTF_8)
        if (bytes.size !in 1..MAX_STATE) fail("cleanup_capacity")
        replace(control, controlPending, bytes)
    }

    private fun activeOperation(state: State, id: String): Operation = state.operations.singleOrNull {
        it.id == id && !it.closed && it.process == processToken && it.scope == scopeToken
    } ?: fail("transaction_changed")

    private fun writeBlob(state: State, op: Operation, path: String, bytes: ByteArray) {
        val candidate = blob(path, hash(bytes), bytes.size.toLong()); val destination = target(path)
        if (regular(destination)) fail("file_exists")
        if (state.operations.any { other -> other.id != op.id && other.candidates.any { it.blob.path == path } }) fail("image_write_busy")
        if (op.candidates.any { it.blob.path == path }) fail("transaction_changed")
        if (op.candidates.size >= MAX_CANDIDATES) fail("cleanup_capacity")
        val recorded = Candidate(candidate, "new", null); op.candidates.add(recorded); saveState(state)
        val stage = checked(File(destination.parentFile, ".pending-${destination.name}"))
        if (stage.exists()) fail("recovery_required")
        writeFresh(stage, bytes)
        current(); Files.move(stage.toPath(), destination.toPath(), StandardCopyOption.ATOMIC_MOVE)
        syncDirectory(destination.parentFile); recorded.key = fingerprint(destination); saveState(state)
    }

    private fun writeCatalog(state: State, op: Operation, bytes: ByteArray, expected: String?): JSONObject {
        val old = readOptional(target("catalog.json"), MAX_CATALOG)
        if (old?.let(::hash) != expected) fail("catalog_changed")
        val before = references(old); val next = references(bytes)
        next.values.forEach { verifyBlob(target(it.path), it) }
        for ((path, value) in before) if (path !in next) {
            if (op.candidates.none { it.blob.path == path }) op.candidates.add(Candidate(value, "removed", fingerprint(target(path))))
        }
        if (op.candidates.size > MAX_CANDIDATES) fail("cleanup_capacity")
        op.catalogStaged = true; saveState(state)
        replace(target("catalog.json"), checked(File(data, ".catalog.pending")), bytes)
        state.catalogPublished = true; saveState(state)
        return JSONObject().put("written", true).put("sha256", hash(bytes))
    }

    private fun deleteCandidate(value: Candidate): Boolean {
        val file = target(value.blob.path)
        if (!regular(file)) return true
        if (value.key != null && value.key != fingerprint(file)) return false
        val bytes = readOptional(file, MAX_IMAGE) ?: return true
        if (hash(bytes) != value.blob.sha || bytes.size.toLong() != value.blob.size) return false
        current(); deleteFile(file); syncDirectory(file.parentFile)
        return true
    }

    private fun recoverOperations(state: State) {
        val raw = readOptional(target("catalog.json"), MAX_CATALOG)
        if (raw == null && state.catalogPublished) fail("catalog_missing")
        // Make the observed canonical head durable before removing any old, now-unreferenced blob.
        syncDirectory(data)
        var changed = false
        if (raw != null && !state.catalogPublished) { state.catalogPublished = true; changed = true }
        state.operations.forEach { op ->
            if (!op.closed && (op.scope != scopeToken || !processAlive(op.process))) { op.closed = true; changed = true }
        }
        if (changed) saveState(state)
        val refs = references(raw)
        var budget = 16
        for (op in state.operations.toList()) {
            if (!op.closed) continue
            for (candidate in op.candidates.toList()) {
                if (budget-- <= 0) break
                val safe = try {
                    if (candidate.blob.path in refs) true else deleteCandidate(candidate)
                } catch (_: Exception) { false }
                if (safe) {
                    val stage = checked(File(target(candidate.blob.path).parentFile, ".pending-${candidate.blob.path.substringAfterLast('/')}"))
                    if (stage.exists()) {
                        if (!regular(stage)) continue
                        current(); Files.delete(stage.toPath()); syncDirectory(stage.parentFile)
                    }
                    op.candidates.remove(candidate); saveState(state)
                }
            }
            if (op.catalogStaged && File(data, ".catalog.pending").exists()) {
                val stage = checked(File(data, ".catalog.pending")); if (!regular(stage)) continue
                current(); Files.delete(stage.toPath()); syncDirectory(data)
                op.catalogStaged = false; saveState(state)
            }
            if (op.candidates.isEmpty()) { state.operations.remove(op); saveState(state) }
        }
    }

    private fun ensureReady(state: State): String? {
        return try {
            when (state.migration.getString("phase")) {
                "uninitialized", "fresh" -> {
                    // Only a complete, read-only absence check permits a new empty private library.
                    if (legacyLibraryPresent()) return "migration_recovery_required"
                    ensureEmptyData()
                    state.migration.put("phase", "complete").put("reason", "no_legacy_library"); saveState(state)
                }
                "copying" -> return "migration_recovery_required"
                "published" -> {
                    val privateHead = readOptional(target("catalog.json"), MAX_CATALOG) ?: fail("catalog_missing")
                    references(privateHead).values.forEach { verifyBlob(target(it.path), it) }
                    syncDirectory(data)
                }
                "complete" -> Unit
                else -> fail("image_private_invalid")
            }
            recoverOperations(state)
            null
        } catch (error: JournalDocumentFailure) {
            if (error.code in setOf("scope_changed", "cancelled")) throw error
            if (state.migration.optString("phase") in setOf("published", "complete")) throw error
            if (error.code == "migration_conflict") "migration_conflict" else "migration_recovery_required"
        } catch (_: Exception) {
            if (state.migration.optString("phase") in setOf("published", "complete")) fail("image_private_invalid")
            "migration_recovery_required"
        }
    }

    private fun ensureEmptyData() {
        if (!data.exists()) createDirectory(data)
        if (data.listFiles()?.any { it.name != "blobs" } != false) fail("migration_conflict")
        val blobs = checked(File(data, "blobs"))
        if (!blobs.exists()) createDirectory(blobs)
        if (blobs.listFiles()?.isNotEmpty() != false) fail("migration_conflict")
    }

    companion object {
        private const val MAX_CATALOG = MobileMemeDocuments.MAX_CATALOG_BYTES
        private const val MAX_IMAGE = MobileMemeDocuments.MAX_IMAGE_BYTES
        private const val MAX_STATE = 4 * 1024 * 1024
        private const val MAX_OPERATIONS = 128
        private const val MAX_CANDIDATES = 4096
        private val BLOB = Regex("[0-9a-f]{64}\\.(png|jpg|gif|webp|bmp)")
        private val HASH = Regex("[0-9a-f]{64}")
        private val ID = Regex("[0-9a-f]{32}")
        private val MIME = mapOf("png" to "image/png", "jpg" to "image/jpeg", "gif" to "image/gif", "webp" to "image/webp", "bmp" to "image/bmp")
        private val locks = ConcurrentHashMap<String, ReentrantLock>()
        private fun hash(bytes: ByteArray) = MobileMemeDocuments.hash(bytes)
        private fun text(bytes: ByteArray): String = try {
            Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
        } catch (_: Exception) { fail("catalog_invalid") }
        private fun validText(value: String) = value.isNotBlank() && value.length <= 4096 && value.none { it.isISOControl() }
        private fun integer(value: Any?, minimum: Long, maximum: Long) = (value is Int || value is Long) && (value as Number).toLong() in minimum..maximum
        private fun fail(code: String): Nothing = throw JournalDocumentFailure(code)
        private fun keys(request: JSONObject, required: Set<String>, optional: Set<String> = emptySet()) {
            val actual = request.keys().asSequence().toSet()
            if (!actual.containsAll(required) || (actual - required - optional).isNotEmpty()) fail("arguments_invalid")
        }
        private fun currentProcessToken(): String {
            val pid = android.os.Process.myPid()
            val start = File("/proc/$pid/stat").readText().substringAfterLast(") ").split(' ').getOrNull(19) ?: ""
            return "$pid:$start"
        }
        private fun isProcessAlive(token: String): Boolean {
            val pid = token.substringBefore(':'); if (pid.isEmpty() || pid.any { !it.isDigit() }) return true
            if (token.substringAfter(':', "").isEmpty()) return true
            val path = File("/proc/$pid/stat").toPath()
            return try { String(Files.readAllBytes(path), Charsets.UTF_8).substringAfterLast(") ").split(' ').getOrNull(19) == token.substringAfter(':') }
            catch (_: java.nio.file.NoSuchFileException) { false }
            catch (_: Exception) { true }
        }
        private fun syncAndroidDirectory(directory: File) {
            val fd = Os.open(directory.path, OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW, 0)
            try {
                if (!OsConstants.S_ISDIR(Os.fstat(fd).st_mode)) fail("image_private_path_invalid")
                Os.fsync(fd)
            } finally { Os.close(fd) }
        }
    }
}
