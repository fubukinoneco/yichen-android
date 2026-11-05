package com.yichen.android

import android.content.Context
import android.graphics.BitmapFactory
import android.os.StatFs
import android.util.AtomicFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.util.UUID

internal data class MobilePetBinding(val root: File, val session: String, val generation: Long,
    val current: () -> Boolean) {
    fun matches(other: MobilePetBinding?) = other != null && root == other.root && session == other.session &&
        generation == other.generation && current()
}

internal data class MobilePetSource(val key: String, val name: String, val file: File? = null,
    val sizeBytes: Long = 0, val sha256: String = "", val current: () -> Boolean = { true })

internal interface PetCatalogFile {
    fun read(): ByteArray?
    fun write(bytes: ByteArray)
}

/** User packages are immutable copies. Only a confirmed atomic head selects or replaces them. */
internal class PetLibrary(workspace: File, private val catalog: PetCatalogFile,
    private val legacyEnabled: () -> Boolean, private val availableBytes: () -> Long) {
    data class Entry(val id: String, val materialId: String, val name: String, val description: String,
        val manifestBytes: Long, val manifestSha256: String, val atlasBytes: Long, val atlasSha256: String)
    data class Snapshot(val revision: Long, val enabled: Boolean, val selected: String, val entries: List<Entry>)
    class Prepared internal constructor(internal val materialId: String, internal val folder: File,
        val material: MobilePetPackage.Material) { internal var decoded = false }
    private val root = workspace.absoluteFile.also {
        require(it == it.canonicalFile && it.isDirectory) { "mobile.pet.root_invalid" }
    }
    private val folder = checked(File(root, "native_preferences/desktop_pets"))

    private fun checked(file: File): File = file.absoluteFile.also {
        require(it == it.canonicalFile && it != root && it.toPath().startsWith(root.toPath())) { "mobile.pet.path_invalid" }
    }

    private fun owned(materialId: String, pending: Boolean = false): File {
        require(materialId.matches(materialPattern)) { "mobile.pet.item_invalid" }
        return checked(File(folder, (if (pending) "pending-" else "") + materialId))
    }

    fun snapshot(): Snapshot = synchronized(lock) { snapshotLocked() }
    private fun snapshotLocked(ignoredNewMaterial: String? = null): Snapshot {
        checked(folder)
        val bytes = catalog.read()
        if (bytes == null) {
            check(folder.listFiles()?.none { it.name.matches(materialPattern) && it.name != ignoredNewMaterial } != false) {
                "mobile.pet.catalog_missing"
            }
            return Snapshot(0, legacyEnabled(), BUILTIN_ID, emptyList())
        }
        try {
            require(bytes.isNotEmpty() && bytes.size <= MAX_CATALOG_BYTES)
            val value = TtsVoicePackage.strictJson(bytes)
            require(value.keys().asSequence().toSet() == setOf("schema_version", "revision", "enabled", "selected", "entries") &&
                value.opt("schema_version") == 1 && value.opt("enabled") is Boolean && value.opt("selected") is String)
            val revision = number(value, "revision", 1L until Long.MAX_VALUE)
            val rows = value.getJSONArray("entries")
            require(rows.length() <= MAX_USER_PETS)
            val entries = (0 until rows.length()).map { index ->
                val row = rows.getJSONObject(index)
                require(row.keys().asSequence().toSet() == setOf("id", "material_id", "name", "description", "manifest_bytes",
                    "manifest_sha256", "atlas_bytes", "atlas_sha256"))
                require(listOf("id", "material_id", "name", "description", "manifest_sha256", "atlas_sha256").all { row.opt(it) is String })
                Entry(row.getString("id"), row.getString("material_id"), row.getString("name"), row.getString("description"),
                    number(row, "manifest_bytes", 1L..MobilePetPackage.MAX_MANIFEST_BYTES), row.getString("manifest_sha256"),
                    number(row, "atlas_bytes", 30L..MobilePetPackage.MAX_ATLAS_BYTES), row.getString("atlas_sha256")).also {
                    require(MobilePetPackage.validId(it.id) && it.materialId.matches(materialPattern) &&
                        MobilePetPackage.validText(it.name, 80) && MobilePetPackage.validText(it.description, 500) &&
                        it.manifestSha256.matches(hashPattern) && it.atlasSha256.matches(hashPattern))
                    checkedMaterial(it)
                }
            }
            require(entries.map { it.id }.distinct().size == entries.size &&
                entries.map { it.materialId }.distinct().size == entries.size)
            val selected = value.getString("selected")
            require(selected == BUILTIN_ID || entries.any { it.id == selected })
            return Snapshot(revision, value.getBoolean("enabled"), selected, entries)
        } catch (_: Exception) { error("mobile.pet.catalog_invalid") }
    }

    private fun number(row: JSONObject, key: String, range: LongRange): Long {
        val raw = row.opt(key)
        require((raw is Int || raw is Long) && (raw as Number).toLong() in range)
        return (raw as Number).toLong()
    }

    private fun checkedMaterial(entry: Entry): File {
        val material = owned(entry.materialId)
        require(material.isDirectory && material.listFiles()?.map { it.name }?.toSet() == MobilePetPackage.names)
        for ((name, size) in mapOf("pet.json" to entry.manifestBytes, "spritesheet.webp" to entry.atlasBytes)) {
            val file = checked(File(material, name))
            require(file.isFile && file.length() == size)
        }
        return material
    }

    private fun encode(state: Snapshot): ByteArray = JSONObject().put("schema_version", 1).put("revision", state.revision)
        .put("enabled", state.enabled).put("selected", state.selected).put("entries", JSONArray(state.entries.map {
            JSONObject().put("id", it.id).put("material_id", it.materialId).put("name", it.name).put("description", it.description)
                .put("manifest_bytes", it.manifestBytes).put("manifest_sha256", it.manifestSha256)
                .put("atlas_bytes", it.atlasBytes).put("atlas_sha256", it.atlasSha256)
        })).toString().toByteArray(Charsets.UTF_8).also { require(it.size <= MAX_CATALOG_BYTES) { "mobile.pet.catalog_limit" } }

    private fun save(before: Snapshot, next: Snapshot, current: () -> Boolean, newMaterial: String? = null) {
        check(snapshotLocked(newMaterial) == before && current()) { "mobile.pet.changed" }
        require(before.revision < Long.MAX_VALUE - 1 && next.revision == before.revision + 1) { "mobile.pet.catalog_limit" }
        checked(folder)
        check(folder.isDirectory || folder.mkdirs()) { "mobile.pet.space_unavailable" }
        catalog.write(encode(next))
        check(snapshotLocked() == next) { "mobile.pet.publication_unknown" }
    }

    fun setEnabled(before: Snapshot, enabled: Boolean, current: () -> Boolean): Snapshot = synchronized(lock) {
        before.copy(revision = before.revision + 1, enabled = enabled).also { save(before, it, current) }
    }

    fun select(before: Snapshot, id: String, current: () -> Boolean): Snapshot = synchronized(lock) {
        require(id == BUILTIN_ID || before.entries.any { it.id == id }) { "mobile.pet.item_invalid" }
        before.copy(revision = before.revision + 1, selected = id).also { save(before, it, current) }
    }

    fun selectedSource(before: Snapshot, binding: MobilePetBinding): MobilePetSource = synchronized(lock) {
        check(snapshotLocked() == before && binding.current()) { "mobile.pet.changed" }
        if (before.selected == BUILTIN_ID) MobilePetSource("${binding.session}:${binding.generation}:builtin", "", current = binding.current)
        else before.entries.single { it.id == before.selected }.let {
            MobilePetSource("${binding.session}:${binding.generation}:${it.materialId}", it.name,
                checked(File(checkedMaterial(it), "spritesheet.webp")), it.atlasBytes, it.atlasSha256, binding.current)
        }
    }

    fun prepare(source: InputStream, current: () -> Boolean): Prepared {
        snapshot()
        check(current()) { "mobile.pet.scope_changed" }
        val maximum = minOf(MobilePetPackage.MAX_ARCHIVE_BYTES, availableBytes() - SPACE_RESERVE_BYTES - MobilePetPackage.MAX_ATLAS_BYTES)
        check(maximum > 0L) { "mobile.pet.space_unavailable" }
        checked(folder)
        check(folder.isDirectory || folder.mkdirs()) { "mobile.pet.space_unavailable" }
        val materialId = UUID.randomUUID().toString().replace("-", "")
        val archive = checked(File(folder, "archive-$materialId.zip"))
        val pending = owned(materialId, true)
        check(archive.createNewFile() && pending.mkdir()) { "mobile.pet.copy_failed" }
        try {
            FileOutputStream(archive).use { output -> BoundedAttachmentCopy.copy(source, output, maximum, current); output.fd.sync() }
            val material = MobilePetPackage.unpack(archive, pending, current)
            check(current()) { "mobile.pet.scope_changed" }
            return Prepared(materialId, pending, material)
        } catch (error: Exception) {
            cleanupOwned(pending)
            throw error
        } finally { archive.delete() }
    }

    fun discard(value: Prepared) {
        if (value.folder == owned(value.materialId, true)) cleanupOwned(value.folder)
    }

    fun publish(before: Snapshot, value: Prepared, replace: Boolean, current: () -> Boolean): Snapshot = synchronized(lock) {
        require(value.decoded && value.folder == owned(value.materialId, true)) { "mobile.pet.not_prepared" }
        check(snapshotLocked() == before && current()) { "mobile.pet.changed" }
        val old = before.entries.singleOrNull { it.id == value.material.manifest.id }
        require((old == null && !replace && before.entries.size < MAX_USER_PETS) || (old != null && replace)) {
            "mobile.pet.replace_confirmation_required"
        }
        val material = owned(value.materialId)
        check(!material.exists() && value.folder.renameTo(material)) { "mobile.pet.copy_failed" }
        val definition = value.material
        val entry = Entry(definition.manifest.id, value.materialId, definition.manifest.displayName, definition.manifest.description,
            definition.manifestBytes, definition.manifestSha256, definition.atlasBytes, definition.atlasSha256)
        val next = before.copy(revision = before.revision + 1,
            entries = if (old == null) before.entries + entry else before.entries.map { if (it.id == old.id) entry else it })
        try { save(before, next, current, entry.materialId) }
        catch (error: Exception) {
            val observed = runCatching { snapshotLocked() }
            val absent = runCatching { catalog.read() == null }.getOrDefault(false)
            if (absent || observed.isSuccess && observed.getOrThrow().entries.none { it.materialId == entry.materialId }) cleanupOwned(material)
            throw error
        }
        old?.let { cleanupOwned(owned(it.materialId)) }
        next
    }

    fun remove(before: Snapshot, id: String, current: () -> Boolean): Snapshot = synchronized(lock) {
        val entry = before.entries.singleOrNull { it.id == id } ?: error("mobile.pet.item_invalid")
        val material = checkedMaterial(entry)
        val next = before.copy(revision = before.revision + 1,
            selected = if (before.selected == id) BUILTIN_ID else before.selected, entries = before.entries.filter { it.id != id })
        save(before, next, current)
        cleanupOwned(material)
        next
    }

    private fun cleanupOwned(directory: File) {
        val exact = checked(directory)
        if (!exact.exists()) return
        require(exact.parentFile == folder && (exact.name.matches(materialPattern) ||
            exact.name.removePrefix("pending-").matches(materialPattern))) { "mobile.pet.cleanup_invalid" }
        for (name in MobilePetPackage.names) {
            val file = checked(File(exact, name))
            if (file.exists()) check(file.isFile && file.delete()) { "mobile.pet.cleanup_failed" }
        }
        check(exact.listFiles()?.isEmpty() == true && exact.delete()) { "mobile.pet.cleanup_failed" }
    }

    companion object {
        const val BUILTIN_ID = "builtin:xiaochen"
        const val MAX_USER_PETS = 32
        const val MAX_CATALOG_BYTES = 128 * 1024
        const val SPACE_RESERVE_BYTES = 16L * 1024 * 1024
        private val materialPattern = Regex("[0-9a-f]{32}")
        private val hashPattern = Regex("[0-9a-f]{64}")
        private val lock = Any()
    }
}

internal class MobilePetLibrary(context: Context, binding: MobilePetBinding, legacyEnabled: () -> Boolean) {
    private val root = binding.root.absoluteFile.also {
        require(it == it.canonicalFile && it.isDirectory && it != context.filesDir.canonicalFile &&
            it.toPath().startsWith(context.filesDir.canonicalFile.toPath())) { "mobile.pet.root_invalid" }
    }
    val library = PetLibrary(root, AtomicPetCatalogFile(File(root, "native_preferences/desktop_pets/catalog.json")),
        legacyEnabled, { StatFs(root.path).availableBytes })

    fun verifyDecoded(prepared: PetLibrary.Prepared, current: () -> Boolean) {
        val file = File(prepared.folder, "spritesheet.webp")
        MobilePetPackage.webpDimensions(file)
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.path, bounds)
        require(bounds.outWidth == MobilePetPackage.WIDTH && bounds.outHeight == MobilePetPackage.HEIGHT &&
            bounds.outMimeType == "image/webp") { "mobile.pet.atlas_invalid" }
        check(current()) { "mobile.pet.scope_changed" }
        val bitmap = BitmapFactory.decodeFile(file.path, BitmapFactory.Options().apply {
            inSampleSize = 1; inPreferredConfig = android.graphics.Bitmap.Config.ARGB_8888
        }) ?: error("mobile.pet.atlas_invalid")
        try {
            require(bitmap.width == MobilePetPackage.WIDTH && bitmap.height == MobilePetPackage.HEIGHT)
            val occupied = Array(11) { BooleanArray(8) }
            val line = IntArray(MobilePetPackage.WIDTH)
            var transparent = false
            for (y in 0 until bitmap.height) {
                check(current()) { "mobile.pet.scope_changed" }
                bitmap.getPixels(line, 0, line.size, 0, y, line.size, 1)
                for (x in line.indices) {
                    val alpha = line[x] ushr 24
                    if (alpha == 0) transparent = true
                    if (alpha >= 16) occupied[y / MobilePetPackage.CELL_HEIGHT][x / MobilePetPackage.CELL_WIDTH] = true
                }
            }
            require(transparent && MobilePetPackage.usedColumns.indices.all { row ->
                (0 until MobilePetPackage.usedColumns[row]).all { occupied[row][it] }
            }) { "mobile.pet.atlas_incomplete" }
            check(current()) { "mobile.pet.scope_changed" }
            prepared.decoded = true
        } finally { bitmap.recycle() }
    }
}

internal class AtomicPetCatalogFile(file: File) : PetCatalogFile {
    private val catalog = AtomicFile(file.absoluteFile)
    override fun read(): ByteArray? {
        val base = catalog.baseFile
        val files = listOf(base, File(base.path + ".bak"), File(base.path + ".new"))
        require(files.filter { it.exists() }.all { it == it.canonicalFile && it.isFile &&
            it.length() in 1..PetLibrary.MAX_CATALOG_BYTES }) { "mobile.pet.catalog_invalid" }
        // Never let AtomicFile's legacy recovery delete a newer, corrupt or unknown user's head.
        check(!files[1].exists() && !files[2].exists()) { "mobile.pet.publication_unknown" }
        if (files.none { it.exists() }) return null
        return catalog.openRead().use { it.readNBytes(PetLibrary.MAX_CATALOG_BYTES + 1) }.also {
            require(it.isNotEmpty() && it.size <= PetLibrary.MAX_CATALOG_BYTES) { "mobile.pet.catalog_invalid" }
        }
    }
    override fun write(bytes: ByteArray) {
        require(bytes.isNotEmpty() && bytes.size <= PetLibrary.MAX_CATALOG_BYTES) { "mobile.pet.catalog_invalid" }
        read() // Refuse both legacy backups and unconfirmed new heads before startWrite can recover them.
        val stream = catalog.startWrite()
        try { stream.write(bytes); stream.fd.sync(); catalog.finishWrite(stream) }
        catch (error: Exception) { catalog.failWrite(stream); throw error }
    }
}
