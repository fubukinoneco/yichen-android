package com.yichen.android

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.StatFs
import android.util.AtomicFile
import android.system.Os
import android.system.OsConstants
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.nio.channels.FileChannel
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.OpenOption
import java.nio.file.StandardCopyOption
import java.nio.file.StandardOpenOption
import java.nio.file.attribute.BasicFileAttributes
import java.util.UUID

internal data class MobilePixelBinding(val root: File, val session: String, val generation: Long,
    val current: () -> Boolean) {
    fun matches(other: MobilePixelBinding?) = other != null && root == other.root && session == other.session &&
        generation == other.generation && current()
}

internal class MobilePixelSource(val key: String, val name: String, val character: MobilePixelCharacter.Character,
    val assets: List<MobilePixelCharacter.Asset>, val current: () -> Boolean,
    private val reader: (String) -> ByteArray) {
    fun manifestForNative(): String {
        check(current()) { "mobile.pixel.scope_changed" }
        return MobilePixelCharacter.manifest(MobilePixelCharacter.Manifest(character, assets))
            .toString(Charsets.UTF_8).also { check(current()) { "mobile.pixel.scope_changed" } }
    }

    fun readAsset(assetId: String): ByteArray {
        check(current()) { "mobile.pixel.scope_changed" }
        return reader(assetId).also { check(current()) { "mobile.pixel.scope_changed" } }
    }
}

internal interface PixelAppearanceCatalogFile {
    fun read(): ByteArray?
    fun write(bytes: ByteArray)
    fun checkpoint()
}

/** Workspace-owned immutable raw assets. The only mutable selection is the revision-checked atomic head. */
internal class PixelAppearanceLibrary(workspace: File, private val catalog: PixelAppearanceCatalogFile,
    private val availableBytes: () -> Long, private val defaultMaterial: () -> MobilePixelCharacter.Parsed,
    private val verifyDecoded: (ByteArray, Int, Int) -> Unit, private val cleanup: PixelAppearanceCatalogFile,
    private val scopeCurrent: () -> Boolean = { true }) {
    data class Entry(val id: String, val materialId: String, val name: String, val manifestBytes: Long,
        val manifestSha256: String, val assetBytes: Long)
    data class Snapshot(val revision: Long, val selected: String, val entries: List<Entry>)
    data class MutationResult(val snapshot: Snapshot, val cleanupPending: Boolean)
    class Prepared internal constructor(internal val owner: Any, internal val materialId: String,
        internal val folder: File, val material: MobilePixelCharacter.Parsed)
    private sealed class HeadCommit {
        object Committed : HeadCommit()
        data class Unchanged(val error: Exception) : HeadCommit()
        data class Unknown(val error: Exception) : HeadCommit()
    }

    private val root = workspace.absoluteFile.also {
        require(it == it.canonicalFile && it.isDirectory) { "mobile.pixel.root_invalid" }
    }
    private val folder = checked(File(root, "native_preferences/pixel_characters"))
    private val owner = Any()
    @Volatile private var observedHead: Snapshot? = null
    private data class CleanupPart(val name: String, val bytes: Long, val sha256: String)
    private data class CleanupRecord(val materialId: String, val directoryKey: String?, val parts: List<CleanupPart>,
        val pending: Boolean = false)
    @Volatile private var cleanupUnconfirmed = false

    private fun checked(file: File): File = file.absoluteFile.also {
        require(it == it.canonicalFile && it != root && it.toPath().startsWith(root.toPath())) {
            "mobile.pixel.path_invalid"
        }
    }

    private fun owned(id: String, pending: Boolean = false): File {
        require(id.matches(materialPattern)) { "mobile.pixel.material_invalid" }
        return checked(File(folder, (if (pending) "pending-" else "") + id))
    }

    fun snapshot(): Snapshot = synchronized(lock) {
        snapshotLocked().also { head ->
            if (root.path !in activeMutations) try { retryCleanup(head) } catch (_: Exception) { cleanupUnconfirmed = true }
        }
    }

    private fun <T> mutation(action: () -> T): T {
        val previous = activeMutations[root.path] ?: 0
        activeMutations[root.path] = previous + 1
        try { return action() } finally {
            if (previous == 0) activeMutations.remove(root.path) else activeMutations[root.path] = previous
        }
    }

    private fun directoryKey(directory: File): String? = Files.readAttributes(checked(directory).toPath(),
        BasicFileAttributes::class.java, LinkOption.NOFOLLOW_LINKS).fileKey()?.toString()?.let {
        MobilePixelCharacter.sha256(it.toByteArray(Charsets.UTF_8))
    }

    private fun cleanupRecords(): MutableList<CleanupRecord> {
        val bytes = cleanup.read() ?: return mutableListOf()
        require(bytes.size in 1..MAX_CATALOG_BYTES) { "mobile.pixel.cleanup_invalid" }
        val row = TtsVoicePackage.strictJson(bytes)
        require(row.keys().asSequence().toSet() == setOf("schema_version", "records") && row.opt("schema_version") == 1) {
            "mobile.pixel.cleanup_invalid"
        }
        val rows = row.getJSONArray("records")
        require(rows.length() <= MAX_USER_CHARACTERS * 2) { "mobile.pixel.cleanup_invalid" }
        val ids = mutableSetOf<String>()
        return (0 until rows.length()).map { index ->
            val value = rows.getJSONObject(index)
            require(value.keys().asSequence().toSet() - "pending" == setOf("material_id", "directory_key", "parts") &&
                (!value.has("pending") || value.opt("pending") is Boolean)) { "mobile.pixel.cleanup_invalid" }
            val id = value.getString("material_id")
            require(id.matches(materialPattern) && ids.add(id)) { "mobile.pixel.cleanup_invalid" }
            val key = if (value.isNull("directory_key")) null else value.getString("directory_key").also {
                require(it.matches(hashPattern)) { "mobile.pixel.cleanup_invalid" }
            }
            val parts = value.getJSONArray("parts"); val names = mutableSetOf<String>()
            require(parts.length() in 2..MobilePixelCharacter.MAX_ASSETS + 1) { "mobile.pixel.cleanup_invalid" }
            CleanupRecord(id, key, (0 until parts.length()).map { partIndex ->
                val part = parts.getJSONObject(partIndex)
                require(part.keys().asSequence().toSet() == setOf("name", "bytes", "sha256")) { "mobile.pixel.cleanup_invalid" }
                val name = part.getString("name")
                require((name == "character.json" || name.matches(imagePattern)) && names.add(name)) { "mobile.pixel.cleanup_invalid" }
                CleanupPart(name, number(part, "bytes", 1L..maxOf(MobilePixelCharacter.MAX_IMAGE_BYTES,
                    MobilePixelCharacter.MAX_MANIFEST_BYTES).toLong()), part.getString("sha256").also {
                    require(it.matches(hashPattern)) { "mobile.pixel.cleanup_invalid" }
                })
            }, value.optBoolean("pending")).also { require("character.json" in names) { "mobile.pixel.cleanup_invalid" } }
        }.toMutableList()
    }

    private fun writeCleanup(records: List<CleanupRecord>) {
        check(scopeCurrent()) { "mobile.pixel.scope_changed" }
        val bytes = JSONObject().put("schema_version", 1).put("records", JSONArray(records.map { record ->
            JSONObject().put("material_id", record.materialId).put("directory_key", record.directoryKey ?: JSONObject.NULL)
                .put("pending", record.pending)
                .put("parts", JSONArray(record.parts.map { part -> JSONObject().put("name", part.name)
                    .put("bytes", part.bytes).put("sha256", part.sha256) }))
        })).toString().toByteArray(Charsets.UTF_8)
        require(bytes.size in 1..MAX_CATALOG_BYTES) { "mobile.pixel.cleanup_limit" }
        cleanup.write(bytes)
        val observed = try { cleanup.read() } catch (error: Exception) {
            throw IllegalStateException("mobile.pixel.cleanup_unconfirmed", error)
        }
        check(observed?.contentEquals(bytes) == true) { "mobile.pixel.cleanup_unconfirmed" }
    }

    private fun recordCleanup(entry: Entry, manifest: MobilePixelCharacter.Manifest, source: File = owned(entry.materialId)) {
        check(scopeCurrent()) { "mobile.pixel.scope_changed" }
        val records = cleanupRecords()
        if (records.any { it.materialId == entry.materialId }) return
        val parts = listOf(CleanupPart("character.json", entry.manifestBytes, entry.manifestSha256)) + manifest.assets.map {
            CleanupPart("${it.id}.png", it.byteLength, it.sha256)
        }
        records.add(CleanupRecord(entry.materialId, directoryKey(source), parts, source == owned(entry.materialId, true)))
        writeCleanup(records)
    }

    private fun retryCleanup(head: Snapshot) {
        if (!scopeCurrent()) return
        check(snapshotLocked() == head) { "mobile.pixel.changed" }
        val raw = catalog.read()
        val headHash = raw?.let(MobilePixelCharacter::sha256)
        val records = cleanupRecords()
        if (records.isNotEmpty()) {
            catalog.checkpoint()
            check(scopeCurrent() && catalog.read()?.let(MobilePixelCharacter::sha256) == headHash) { "mobile.pixel.changed" }
        }
        cleanupUnconfirmed = false
        var remaining = 16
        for (record in records.toList()) {
            if (head.entries.any { it.materialId == record.materialId }) {
                records.remove(record); writeCleanup(records); continue
            }
            var done = true
            try {
                val published = owned(record.materialId)
                val pending = owned(record.materialId, true)
                require(!record.pending || !published.exists() || !pending.exists()) { "mobile.pixel.cleanup_invalid" }
                val directory = if (record.pending && !published.exists() && pending.exists()) pending else published
                if (directory.exists()) {
                    require(directory.isDirectory && (record.directoryKey == null || directoryKey(directory) == record.directoryKey)) {
                        "mobile.pixel.cleanup_invalid"
                    }
                    val names = record.parts.map { it.name }.toSet()
                    require(directory.listFiles()?.all { it.name in names } == true) { "mobile.pixel.cleanup_invalid" }
                    for (part in record.parts) {
                        check(scopeCurrent() && catalog.read()?.let(MobilePixelCharacter::sha256) == headHash) { "mobile.pixel.changed" }
                        val file = checked(File(directory, part.name))
                        if (!file.exists()) continue
                        if (remaining-- <= 0) { cleanupUnconfirmed = true; return }
                        val bytes = readBounded(file, if (part.name == "character.json") MobilePixelCharacter.MAX_MANIFEST_BYTES else MobilePixelCharacter.MAX_IMAGE_BYTES)
                        require(bytes.size.toLong() == part.bytes && MobilePixelCharacter.sha256(bytes) == part.sha256) {
                            "mobile.pixel.cleanup_invalid"
                        }
                        check(file.delete()) { "mobile.pixel.cleanup_failed" }
                    }
                    check(directory.listFiles()?.isEmpty() == true && directory.delete()) { "mobile.pixel.cleanup_failed" }
                }
            } catch (_: Exception) { done = false; cleanupUnconfirmed = true }
            if (done) { records.remove(record); writeCleanup(records) }
        }
    }

    private fun snapshotLocked(ignoredNewMaterial: String? = null): Snapshot {
        checked(folder)
        val bytes = catalog.read()
        if (bytes == null) {
            check(folder.listFiles()?.none { it.name.matches(materialPattern) && it.name != ignoredNewMaterial } != false) {
                "mobile.pixel.catalog_missing"
            }
            return Snapshot(0, BUILTIN_ID, emptyList()).also { observedHead = it }
        }
        try {
            require(bytes.size in 1..MAX_CATALOG_BYTES)
            val row = TtsVoicePackage.strictJson(bytes)
            require(row.keys().asSequence().toSet() == setOf("schema_version", "revision", "selected", "entries") &&
                row.opt("schema_version") == 1 && row.opt("selected") is String)
            val revision = number(row, "revision", 1L until Long.MAX_VALUE)
            val rows = row.getJSONArray("entries")
            require(rows.length() <= MAX_USER_CHARACTERS)
            val entries = (0 until rows.length()).map { index ->
                val value = rows.getJSONObject(index)
                require(value.keys().asSequence().toSet() == setOf("id", "material_id", "name", "manifest_bytes",
                    "manifest_sha256", "asset_bytes") &&
                    listOf("id", "material_id", "name", "manifest_sha256").all { value.opt(it) is String })
                Entry(value.getString("id"), value.getString("material_id"), value.getString("name"),
                    number(value, "manifest_bytes", 1L..MobilePixelCharacter.MAX_MANIFEST_BYTES), value.getString("manifest_sha256"),
                    number(value, "asset_bytes", 45L..MobilePixelCharacter.MAX_PACKAGE_BYTES)).also {
                    require(MobilePixelCharacter.validId(it.id) && it.materialId.matches(materialPattern) &&
                        it.manifestSha256.matches(hashPattern))
                    checkedMaterial(it)
                }
            }
            require(entries.map { it.id }.distinct().size == entries.size &&
                entries.map { it.materialId }.distinct().size == entries.size &&
                entries.sumOf { it.assetBytes + it.manifestBytes } <= MAX_LIBRARY_BYTES)
            val selected = row.getString("selected")
            require(selected == BUILTIN_ID || entries.any { it.id == selected })
            return Snapshot(revision, selected, entries).also { observedHead = it }
        } catch (_: Exception) { error("mobile.pixel.catalog_invalid") }
    }

    private fun number(row: JSONObject, key: String, range: LongRange): Long {
        val value = row.opt(key)
        require((value is Int || value is Long) && (value as Number).toLong() in range) { "mobile.pixel.catalog_invalid" }
        return (value as Number).toLong()
    }

    private fun readBounded(file: File, maximum: Int): ByteArray {
        val exact = checked(file)
        require(exact.isFile && exact.length() in 1L..maximum.toLong()) { "mobile.pixel.material_invalid" }
        return exact.inputStream().use { it.readNBytes(maximum + 1) }.also {
            require(it.size in 1..maximum) { "mobile.pixel.material_invalid" }
        }
    }

    private fun checkedMaterial(entry: Entry, directory: File = owned(entry.materialId)): MobilePixelCharacter.Manifest {
        val material = checked(directory)
        require(material.isDirectory) { "mobile.pixel.material_invalid" }
        val file = checked(File(material, "character.json"))
        require(file.length() == entry.manifestBytes) { "mobile.pixel.material_invalid" }
        val bytes = readBounded(file, MobilePixelCharacter.MAX_MANIFEST_BYTES)
        require(MobilePixelCharacter.sha256(bytes) == entry.manifestSha256) { "mobile.pixel.material_invalid" }
        val manifest = MobilePixelCharacter.readManifest(bytes)
        require(manifest.character.id == entry.id && manifest.character.name == entry.name &&
            manifest.assets.sumOf { it.byteLength } == entry.assetBytes &&
            material.listFiles()?.map { it.name }?.toSet() == manifest.assets.map { "${it.id}.png" }.toSet() + "character.json") {
            "mobile.pixel.material_invalid"
        }
        manifest.assets.forEach { asset ->
            val image = checked(File(material, "${asset.id}.png"))
            require(image.isFile && image.length() == asset.byteLength) { "mobile.pixel.material_invalid" }
        }
        return manifest
    }

    private fun encode(value: Snapshot): ByteArray = JSONObject().put("schema_version", 1).put("revision", value.revision)
        .put("selected", value.selected).put("entries", JSONArray(value.entries.map {
            JSONObject().put("id", it.id).put("material_id", it.materialId).put("name", it.name)
                .put("manifest_bytes", it.manifestBytes).put("manifest_sha256", it.manifestSha256).put("asset_bytes", it.assetBytes)
        })).toString().toByteArray(Charsets.UTF_8).also {
            require(it.size in 1..MAX_CATALOG_BYTES) { "mobile.pixel.catalog_limit" }
        }

    private fun save(before: Snapshot, next: Snapshot, current: () -> Boolean, newMaterial: String? = null): HeadCommit {
        val writeError = try {
            check(snapshotLocked(newMaterial) == before && current()) { "mobile.pixel.changed" }
            require(before.revision < Long.MAX_VALUE - 1 && next.revision == before.revision + 1) { "mobile.pixel.catalog_limit" }
            checked(folder)
            check(folder.isDirectory || folder.mkdirs()) { "mobile.pixel.space_unavailable" }
            catalog.write(encode(next))
            null
        } catch (error: Exception) { error }
        // A write exception is not a rollback receipt. Verify once, without retrying the mutation.
        val observed = try { snapshotLocked(newMaterial) } catch (error: Exception) {
            observedHead = null
            return HeadCommit.Unknown(IllegalStateException("mobile.pixel.publication_unknown", writeError ?: error).also {
                if (writeError != null) it.addSuppressed(error)
            })
        }
        return when (observed) {
            next -> HeadCommit.Committed
            before -> HeadCommit.Unchanged(writeError ?: IllegalStateException("mobile.pixel.copy_failed"))
            else -> {
                observedHead = null
                HeadCommit.Unknown(IllegalStateException("mobile.pixel.publication_unknown", writeError))
            }
        }
    }

    private fun HeadCommit.requireCommitted() {
        when (this) {
            HeadCommit.Committed -> Unit
            is HeadCommit.Unchanged -> throw error
            is HeadCommit.Unknown -> throw error
        }
    }

    fun select(before: Snapshot, id: String, current: () -> Boolean): Snapshot = synchronized(lock) {
        require(id == BUILTIN_ID || before.entries.any { it.id == id }) { "mobile.pixel.item_invalid" }
        check(snapshotLocked() == before && current()) { "mobile.pixel.changed" }
        if (id == before.selected) before else before.copy(revision = before.revision + 1, selected = id).also {
            save(before, it, current).requireCommitted()
        }
    }

    fun reset(before: Snapshot, current: () -> Boolean): Snapshot = select(before, BUILTIN_ID, current)

    fun selectedSource(before: Snapshot, binding: MobilePixelBinding): MobilePixelSource = synchronized(lock) {
        check(binding.root.absoluteFile == root && binding.current() && snapshotLocked() == before) { "mobile.pixel.changed" }
        // Rendering checks only the captured scope and our observed head. File CAS stays on the reader's worker.
        val valid = { binding.current() && observedHead == before }
        if (before.selected == BUILTIN_ID) {
            val parsed = defaultMaterial()
            require(parsed.character.id == MobilePixelCharacter.DEFAULT_ID) { "mobile.pixel.default_invalid" }
            check(valid()) { "mobile.pixel.changed" }
            MobilePixelSource("${binding.session}:${binding.generation}:${before.revision}:builtin", parsed.character.name,
                parsed.character, parsed.assets, valid) { id ->
                synchronized(lock) {
                    check(valid() && snapshotLocked() == before) { "mobile.pixel.changed" }
                    parsed.images[id]?.copyOf() ?: error("mobile.pixel.asset_not_found")
                }
            }
        } else {
            val entry = before.entries.single { it.id == before.selected }
            val manifest = checkedMaterial(entry)
            MobilePixelSource("${binding.session}:${binding.generation}:${before.revision}:${entry.materialId}", entry.name,
                manifest.character, manifest.assets, valid) { id ->
                synchronized(lock) {
                    check(valid() && snapshotLocked() == before) { "mobile.pixel.changed" }
                    val asset = manifest.assets.singleOrNull { it.id == id } ?: error("mobile.pixel.asset_not_found")
                    val bytes = readBounded(File(owned(entry.materialId), "${asset.id}.png"), MobilePixelCharacter.MAX_IMAGE_BYTES)
                    require(bytes.size.toLong() == asset.byteLength && MobilePixelCharacter.sha256(bytes) == asset.sha256) {
                        "mobile.pixel.material_invalid"
                    }
                    check(valid() && snapshotLocked() == before) { "mobile.pixel.changed" }
                    bytes
                }
            }
        }
    }

    private fun storedBytes(): Long {
        checked(folder)
        var bytes = 0L
        folder.listFiles()?.forEach { material ->
            if (material.name.matches(materialPattern) || material.name.startsWith("pending-") &&
                material.name.removePrefix("pending-").matches(materialPattern)) {
                val exact = checked(material)
                require(exact.isDirectory) { "mobile.pixel.material_invalid" }
                exact.listFiles()?.forEach { part ->
                    val file = checked(part)
                    require(file.isFile && (file.name == "character.json" || file.name.matches(imagePattern))) {
                        "mobile.pixel.material_invalid"
                    }
                    bytes = Math.addExact(bytes, file.length())
                }
            }
        }
        return bytes
    }

    fun prepare(source: InputStream, displayName: String, current: () -> Boolean): Prepared {
        val materialId = UUID.randomUUID().toString().replace("-", "")
        val pending = synchronized(lock) {
            snapshotLocked()
            check(current()) { "mobile.pixel.scope_changed" }
            val pendingCount = folder.listFiles()?.count { it.name.startsWith("pending-") } ?: 0
            require(pendingCount < 2) { "mobile.pixel.import_busy" }
            val reservation = (pendingCount + 1L) * (MobilePixelCharacter.MAX_PACKAGE_BYTES + MobilePixelCharacter.MAX_MANIFEST_BYTES)
            check(availableBytes() >= SPACE_RESERVE_BYTES + reservation) { "mobile.pixel.space_unavailable" }
            check(storedBytes() <= MAX_LIBRARY_BYTES - reservation) {
                "mobile.pixel.library_limit"
            }
            check(folder.isDirectory || folder.mkdirs()) { "mobile.pixel.space_unavailable" }
            owned(materialId, true).also { check(it.mkdir()) { "mobile.pixel.copy_failed" } }
        }
        try {
            val input = ByteArrayOutputStream()
            BoundedAttachmentCopy.copy(source, input, MobilePixelCharacter.MAX_PACKAGE_BYTES.toLong(), current)
            val parsed = MobilePixelCharacter.parse(input.toByteArray(), displayName, current, verifyDecoded)
            fun write(name: String, bytes: ByteArray) {
                check(current()) { "mobile.pixel.scope_changed" }
                val target = checked(File(pending, name))
                check(target.createNewFile()) { "mobile.pixel.copy_failed" }
                FileOutputStream(target).use { output -> output.write(bytes); output.fd.sync() }
            }
            for (asset in parsed.assets) write("${asset.id}.png", parsed.images.getValue(asset.id))
            write("character.json", MobilePixelCharacter.manifest(parsed))
            check(current()) { "mobile.pixel.scope_changed" }
            return Prepared(owner, materialId, pending, parsed)
        } catch (error: Exception) {
            cleanupAfterFailure(pending, error)
            throw error
        }
    }

    fun discard(value: Prepared) = synchronized(lock) {
        require(value.owner === owner && value.folder == owned(value.materialId, true)) { "mobile.pixel.prepared_invalid" }
        cleanupOwned(value.folder)
    }

    /** Imported identity replacement is explicit, while import and selection share the same CAS. */
    fun publish(before: Snapshot, value: Prepared, replace: Boolean, current: () -> Boolean): MutationResult = synchronized(lock) {
        require(value.owner === owner && value.folder == owned(value.materialId, true) && value.folder.isDirectory) {
            "mobile.pixel.prepared_invalid"
        }
        check(snapshotLocked() == before && current()) { "mobile.pixel.changed" }
        val old = before.entries.singleOrNull { it.id == value.material.character.id }
        require(old == null && !replace && before.entries.size < MAX_USER_CHARACTERS || old != null && replace) {
            "mobile.pixel.replace_confirmation_required"
        }
        val manifestFile = checked(File(value.folder, "character.json"))
        val bytes = readBounded(manifestFile, MobilePixelCharacter.MAX_MANIFEST_BYTES)
        val manifest = MobilePixelCharacter.readManifest(bytes)
        require(manifest.character == value.material.character && manifest.assets == value.material.assets) { "mobile.pixel.prepared_invalid" }
        for (asset in manifest.assets) {
            val image = readBounded(File(value.folder, "${asset.id}.png"), MobilePixelCharacter.MAX_IMAGE_BYTES)
            require(image.size.toLong() == asset.byteLength && MobilePixelCharacter.sha256(image) == asset.sha256) {
                "mobile.pixel.prepared_invalid"
            }
        }
        val material = owned(value.materialId)
        val entry = Entry(manifest.character.id, value.materialId, manifest.character.name, bytes.size.toLong(),
            MobilePixelCharacter.sha256(bytes), manifest.assets.sumOf { it.byteLength })
        val next = before.copy(revision = before.revision + 1, selected = entry.id,
            entries = if (old == null) before.entries + entry else before.entries.map { if (it.id == old.id) entry else it })
        checkedMaterial(entry, value.folder)
        check(next.entries.sumOf { it.assetBytes + it.manifestBytes } <= MAX_LIBRARY_BYTES) { "mobile.pixel.library_limit" }
        mutation {
            recordCleanup(entry, manifest, value.folder)
            old?.let { recordCleanup(it, checkedMaterial(it)) }
            check(!material.exists() && value.folder.renameTo(material)) { "mobile.pixel.copy_failed" }
            when (val committed = save(before, next, current, entry.materialId)) {
                HeadCommit.Committed -> MutationResult(next, cleanupAfterCommit())
                is HeadCommit.Unchanged -> {
                    cleanupAfterFailure(material, committed.error)
                    throw committed.error
                }
                is HeadCommit.Unknown -> throw committed.error
            }
        }
    }

    fun remove(before: Snapshot, id: String, current: () -> Boolean): MutationResult = synchronized(lock) {
        val entry = before.entries.singleOrNull { it.id == id } ?: error("mobile.pixel.item_invalid")
        val manifest = checkedMaterial(entry)
        val next = before.copy(revision = before.revision + 1,
            selected = if (id == before.selected) BUILTIN_ID else before.selected, entries = before.entries.filter { it.id != id })
        mutation {
            check(current()) { "mobile.pixel.scope_changed" }
            recordCleanup(entry, manifest)
            save(before, next, current).requireCommitted()
            MutationResult(next, cleanupAfterCommit())
        }
    }

    private fun cleanupAfterCommit(): Boolean = try {
        retryCleanup(snapshotLocked())
        cleanupUnconfirmed || cleanupRecords().isNotEmpty()
    } catch (_: Exception) { true }

    private fun cleanupAfterFailure(directory: File, primary: Exception) {
        try { cleanupOwned(directory) } catch (cleanup: Exception) { primary.addSuppressed(cleanup) }
    }

    private fun cleanupOwned(directory: File) {
        val exact = checked(directory)
        if (!exact.exists()) return
        require(exact.parentFile == folder && (exact.name.matches(materialPattern) || exact.name.startsWith("pending-") &&
            exact.name.removePrefix("pending-").matches(materialPattern))) { "mobile.pixel.cleanup_invalid" }
        val files = exact.listFiles() ?: error("mobile.pixel.cleanup_invalid")
        require(files.all { it.name == "character.json" || it.name.matches(imagePattern) }) { "mobile.pixel.cleanup_invalid" }
        files.forEach { file ->
            val checked = checked(file)
            check(checked.isFile && checked.delete()) { "mobile.pixel.cleanup_failed" }
        }
        check(exact.delete()) { "mobile.pixel.cleanup_failed" }
    }

    companion object {
        const val BUILTIN_ID = "builtin:xiaochen"
        const val MAX_USER_CHARACTERS = 64
        const val MAX_CATALOG_BYTES = 128 * 1024
        const val MAX_LIBRARY_BYTES = 256L * 1024 * 1024
        const val SPACE_RESERVE_BYTES = 16L * 1024 * 1024
        private val materialPattern = Regex("[0-9a-f]{32}")
        private val hashPattern = Regex("[0-9a-f]{64}")
        private val imagePattern = Regex("[0-9a-f]{32}\\.png")
        private val lock = Any()
        private val activeMutations = mutableMapOf<String, Int>()
    }
}

internal class MobilePixelAppearanceStore(context: Context, private val binding: MobilePixelBinding) {
    private val app = context.applicationContext
    private val root = binding.root.absoluteFile.also {
        require(it == it.canonicalFile && it.isDirectory && it != app.filesDir.canonicalFile &&
            it.toPath().startsWith(app.filesDir.canonicalFile.toPath())) { "mobile.pixel.root_invalid" }
    }
    private val builtin by lazy {
        app.assets.open(MobilePixelCharacter.DEFAULT_ASSET).use { source ->
            val bytes = source.readNBytes(MobilePixelCharacter.MAX_PACKAGE_BYTES + 1)
            MobilePixelCharacter.parse(bytes, "Xiaochen", binding.current, ::verifyDecoded).also {
                require(it.character.id == MobilePixelCharacter.DEFAULT_ID) { "mobile.pixel.default_invalid" }
            }
        }
    }
    val library = PixelAppearanceLibrary(root, AtomicPixelAppearanceCatalogFile(File(root,
        "native_preferences/pixel_characters/catalog.json")), { StatFs(root.path).availableBytes }, { builtin }, ::verifyDecoded,
        AtomicPixelCleanupFile(File(root, "native_preferences/pixel_characters/cleanup.json")), binding.current)

    private fun verifyDecoded(bytes: ByteArray, width: Int, height: Int) {
        check(binding.current()) { "mobile.pixel.scope_changed" }
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        require(bounds.outWidth == width && bounds.outHeight == height && bounds.outMimeType == "image/png") {
            "mobile.pixel.png_decode_invalid"
        }
        val bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply {
            inSampleSize = 1; inScaled = false; inPreferredConfig = Bitmap.Config.ARGB_8888
        }) ?: error("mobile.pixel.png_decode_invalid")
        try {
            require(bitmap.width == width && bitmap.height == height && bitmap.allocationByteCount <= 2 * 1024 * 1024) {
                "mobile.pixel.png_decode_invalid"
            }
            check(binding.current()) { "mobile.pixel.scope_changed" }
        } finally { bitmap.recycle() }
    }
}

private fun syncPixelDirectory(directory: File) {
    val descriptor = Os.open(directory.path, OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW, 0)
    try {
        check(OsConstants.S_ISDIR(Os.fstat(descriptor).st_mode)) { "mobile.pixel.path_invalid" }
        Os.fsync(descriptor)
    } finally { Os.close(descriptor) }
}

internal class AtomicPixelCleanupFile(file: File,
    private val syncDirectory: (File) -> Unit = ::syncPixelDirectory) : PixelAppearanceCatalogFile {
    private val base = file.absoluteFile
    private val pending = File(base.parentFile, "cleanup.pending")

    private fun checked(file: File, minimum: Long = 1) {
        require(file == file.canonicalFile && (!Files.exists(file.toPath(), LinkOption.NOFOLLOW_LINKS) ||
            Files.isRegularFile(file.toPath(), LinkOption.NOFOLLOW_LINKS) &&
            file.length() in minimum..PixelAppearanceLibrary.MAX_CATALOG_BYTES.toLong())) { "mobile.pixel.cleanup_invalid" }
    }

    override fun read(): ByteArray? {
        checked(base); checked(pending, 0)
        // The fixed pending file is uncommitted queue metadata, never a material or a head backup.
        if (pending.exists()) { Files.delete(pending.toPath()); syncDirectory(base.parentFile) }
        if (!base.exists()) return null
        return base.inputStream().use { it.readNBytes(PixelAppearanceLibrary.MAX_CATALOG_BYTES + 1) }.also {
            require(it.size in 1..PixelAppearanceLibrary.MAX_CATALOG_BYTES) { "mobile.pixel.cleanup_invalid" }
        }
    }

    override fun write(bytes: ByteArray) {
        require(bytes.size in 1..PixelAppearanceLibrary.MAX_CATALOG_BYTES) { "mobile.pixel.cleanup_invalid" }
        read()
        require(base.parentFile == base.parentFile.canonicalFile && base.parentFile.isDirectory) { "mobile.pixel.path_invalid" }
        FileChannel.open(pending.toPath(), setOf<OpenOption>(StandardOpenOption.CREATE_NEW,
            StandardOpenOption.WRITE, LinkOption.NOFOLLOW_LINKS)).use { channel ->
            val buffer = java.nio.ByteBuffer.wrap(bytes)
            while (buffer.hasRemaining()) channel.write(buffer)
            channel.force(true)
        }
        checked(base); checked(pending)
        Files.move(pending.toPath(), base.toPath(), StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE)
        syncDirectory(base.parentFile)
    }

    override fun checkpoint() { read(); if (base.parentFile.exists()) syncDirectory(base.parentFile) }
}

internal class AtomicPixelAppearanceCatalogFile(file: File,
    private val syncDirectory: (File) -> Unit = ::syncPixelDirectory) : PixelAppearanceCatalogFile {
    private val catalog = AtomicFile(file.absoluteFile)
    override fun read(): ByteArray? {
        val base = catalog.baseFile
        val files = listOf(base, File(base.path + ".bak"), File(base.path + ".new"))
        require(files.filter { it.exists() }.all { it == it.canonicalFile && it.isFile &&
            it.length() in 1..PixelAppearanceLibrary.MAX_CATALOG_BYTES }) { "mobile.pixel.catalog_invalid" }
        // Do not let legacy recovery overwrite an unconfirmed or damaged user selection.
        check(!files[1].exists() && !files[2].exists()) { "mobile.pixel.publication_unknown" }
        if (files.none { it.exists() }) return null
        return catalog.openRead().use { it.readNBytes(PixelAppearanceLibrary.MAX_CATALOG_BYTES + 1) }.also {
            require(it.size in 1..PixelAppearanceLibrary.MAX_CATALOG_BYTES) { "mobile.pixel.catalog_invalid" }
        }
    }

    override fun write(bytes: ByteArray) {
        require(bytes.size in 1..PixelAppearanceLibrary.MAX_CATALOG_BYTES) { "mobile.pixel.catalog_invalid" }
        read()
        val stream = catalog.startWrite()
        try { stream.write(bytes); stream.fd.sync(); catalog.finishWrite(stream) }
        catch (error: Exception) {
            try { catalog.failWrite(stream) } catch (rollback: Exception) { error.addSuppressed(rollback) }
            throw error
        }
    }

    override fun checkpoint() {
        read()
        val parent = catalog.baseFile.parentFile
        if (parent.exists()) syncDirectory(parent)
    }
}
