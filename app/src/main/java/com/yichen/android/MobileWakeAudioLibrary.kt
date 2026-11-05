package com.yichen.android

import android.content.Context
import android.os.StatFs
import android.util.AtomicFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.util.UUID

internal data class MobileWakeAudioBinding(val root: File, val authSessionId: String, val generation: Long) {
    init { require(root.isAbsolute && authSessionId.isNotBlank() && generation >= 0L) }
}

internal interface WakeAudioCatalogFile {
    fun read(): ByteArray?
    fun write(bytes: ByteArray)
}

/** Owned files and the catalog remain under the stable identity root, not the login token. */
internal class WakeAudioLibrary(root: File, private val catalog: WakeAudioCatalogFile,
    private val legacyCue: () -> Int, private val availableBytes: () -> Long) {
    internal data class Entry(val id: String, val label: String, val sizeBytes: Long, val sha256: String)
    internal data class Snapshot(val selected: String, val entries: List<Entry>)
    internal class Prepared internal constructor(internal val id: String, internal val label: String,
        internal val file: File, internal val sizeBytes: Long, internal val sha256: String) {
        internal var playable = false
    }
    private val root = root.canonicalFile.also { check(it.isDirectory) { "mobile.wake.audio.root_unavailable" } }
    private val folder = File(this.root, "native_preferences/wake_prompts").canonicalFile.also {
        require(it.toPath().startsWith(this.root.toPath()) && it != this.root) { "mobile.wake.audio.root_invalid" }
    }

    fun snapshot(): Snapshot = synchronized(lock) { snapshotLocked() }

    private fun snapshotLocked(): Snapshot {
        val bytes = catalog.read()
        if (bytes == null) {
            check(folder.listFiles()?.none { it.name.matches(Regex("[0-9a-f]{32}\\.audio")) } != false) {
                "mobile.wake.audio.catalog_missing"
            }
            return Snapshot(presetId(legacyCue().coerceIn(0, 2)), emptyList())
        }
        require(bytes.isNotEmpty() && bytes.size <= MAX_CATALOG_BYTES) { "mobile.wake.audio.catalog_invalid" }
        try {
            val value = TtsVoicePackage.strictJson(bytes)
            require(value.keys().asSequence().toSet() == setOf("schema_version", "selected", "entries") &&
                value.opt("schema_version") == 1 && value.opt("selected") is String)
            val rows = value.getJSONArray("entries")
            val entries = (0 until rows.length()).map { index ->
                val row = rows.getJSONObject(index)
                require(row.keys().asSequence().toSet() == setOf("id", "label", "size_bytes", "sha256"))
                require(row.opt("id") is String && row.opt("label") is String && row.opt("sha256") is String &&
                    row.opt("size_bytes") is Number)
                Entry(row.getString("id"), row.getString("label"), row.getLong("size_bytes"), row.getString("sha256")).also {
                    require(it.id.matches(idPattern) && validLabel(it.label) && it.sizeBytes in 1..MAX_FILE_BYTES &&
                        it.sha256.matches(Regex("[0-9a-f]{64}")) && row.getDouble("size_bytes") == it.sizeBytes.toDouble())
                }
            }
            require(entries.map { it.id }.distinct().size == entries.size)
            val selected = value.getString("selected")
            require(presetIndex(selected) != null || entries.any { it.id == selected })
            return Snapshot(selected, entries)
        } catch (_: Exception) { error("mobile.wake.audio.catalog_invalid") }
    }

    private fun encode(value: Snapshot): ByteArray = JSONObject().put("schema_version", 1)
        .put("selected", value.selected).put("entries", JSONArray(value.entries.map {
            JSONObject().put("id", it.id).put("label", it.label).put("size_bytes", it.sizeBytes).put("sha256", it.sha256)
        })).toString().toByteArray(Charsets.UTF_8).also {
            require(it.size <= MAX_CATALOG_BYTES) { "mobile.wake.audio.catalog_limit" }
            require(runCatching { TtsVoicePackage.strictJson(it) }.isSuccess) { "mobile.wake.audio.catalog_limit" }
        }

    private fun save(value: Snapshot, current: () -> Boolean) {
        check(current()) { "mobile.wake.audio.scope_changed" }
        catalog.write(encode(value))
        check(current()) { "mobile.wake.audio.scope_changed" }
        check(snapshotLocked() == value) { "mobile.wake.audio.publication_unknown" }
    }

    private fun owned(id: String, suffix: String): File {
        require(id.matches(idPattern)) { "mobile.wake.audio.item_invalid" }
        val file = File(folder, "$id.$suffix")
        require(file.canonicalFile == file.absoluteFile && file.parentFile == folder) { "mobile.wake.audio.item_invalid" }
        return file
    }

    fun selectedFile(): File = synchronized(lock) {
        val state = snapshotLocked()
        val entry = state.entries.singleOrNull { it.id == state.selected } ?: error("mobile.wake.audio.item_invalid")
        checkedFile(entry)
    }

    private fun checkedFile(entry: Entry): File = owned(entry.id, "audio").also {
        check(it.isFile && it.length() == entry.sizeBytes) { "mobile.wake.audio.file_unavailable" }
    }

    fun select(id: String, current: () -> Boolean) = synchronized(lock) {
        val state = snapshotLocked()
        require(presetIndex(id) != null || state.entries.any { it.id == id }) { "mobile.wake.audio.item_invalid" }
        state.entries.singleOrNull { it.id == id }?.let { checkedFile(it) }
        save(state.copy(selected = id), current)
    }

    fun remove(id: String, current: () -> Boolean) = synchronized(lock) {
        val state = snapshotLocked()
        val entry = state.entries.singleOrNull { it.id == id } ?: error("mobile.wake.audio.item_invalid")
        val file = owned(entry.id, "audio")
        save(Snapshot(if (state.selected == id) presetId(legacyCue().coerceIn(0, 2)) else state.selected,
            state.entries.filter { it.id != id }), current)
        check(current()) { "mobile.wake.audio.scope_changed" }
        check(!file.exists() || file.delete()) { "mobile.wake.audio.cleanup_failed" }
    }

    fun prepare(source: InputStream, label: String, current: () -> Boolean): Prepared {
        require(validLabel(label)) { "mobile.wake.audio.item_invalid" }
        snapshot()
        check(current()) { "mobile.wake.audio.scope_changed" }
        val maximum = minOf(MAX_FILE_BYTES, availableBytes() - SPACE_RESERVE_BYTES)
        check(maximum > 0L) { "mobile.wake.audio.space_unavailable" }
        check(folder.isDirectory || folder.mkdirs()) { "mobile.wake.audio.space_unavailable" }
        val id = UUID.randomUUID().toString().replace("-", "")
        val file = owned(id, "pending")
        check(file.createNewFile()) { "mobile.wake.audio.copy_failed" }
        try {
            val measured = FileOutputStream(file).use { sink ->
                BoundedAttachmentCopy.copy(source, sink, maximum, current).also { sink.fd.sync() }
            }
            require(measured.bytes > 0L) { "mobile.wake.audio.empty" }
            return Prepared(id, label, file, measured.bytes, measured.sha256)
        } catch (error: Exception) {
            file.delete()
            val code = when (error.message) {
                "mobile.attachments.scope_changed" -> "mobile.wake.audio.scope_changed"
                "mobile.attachments.file_limit" -> if (maximum < MAX_FILE_BYTES) "mobile.wake.audio.space_unavailable" else "mobile.wake.audio.file_limit"
                else -> error.message?.takeIf { it.startsWith("mobile.wake.audio.") } ?: "mobile.wake.audio.copy_failed"
            }
            throw IllegalStateException(code, error)
        }
    }

    fun discard(value: Prepared) {
        if (value.file == owned(value.id, "pending")) value.file.delete()
    }

    fun publish(value: Prepared, current: () -> Boolean): Entry = synchronized(lock) {
        require(value.playable && value.file == owned(value.id, "pending") && value.file.isFile &&
            value.file.length() == value.sizeBytes) { "mobile.wake.audio.not_prepared" }
        val previous = snapshotLocked()
        check(current()) { "mobile.wake.audio.scope_changed" }
        require(previous.entries.none { it.id == value.id }) { "mobile.wake.audio.item_invalid" }
        val file = owned(value.id, "audio")
        check(!file.exists() && value.file.renameTo(file)) { "mobile.wake.audio.copy_failed" }
        val entry = Entry(value.id, value.label, value.sizeBytes, value.sha256)
        try {
            save(Snapshot(entry.id, previous.entries + entry), current)
            entry
        } catch (error: Exception) {
            // Remove only this copy when the canonical catalog proves it was not published.
            val observed = runCatching { snapshotLocked() }
            val absent = runCatching { catalog.read() == null }.getOrDefault(false)
            if (absent || observed.isSuccess && observed.getOrThrow().entries.none { it.id == entry.id }) file.delete()
            throw error
        }
    }

    companion object {
        const val MAX_FILE_BYTES = 256L * 1024 * 1024
        const val SPACE_RESERVE_BYTES = 16L * 1024 * 1024
        const val MAX_CATALOG_BYTES = 256 * 1024
        private val idPattern = Regex("[0-9a-f]{32}")
        private val lock = Any()
        fun presetId(index: Int): String { require(index in 0..2); return "preset:$index" }
        fun presetIndex(id: String): Int? = (0..2).firstOrNull { id == presetId(it) }
        private fun validLabel(value: String) = value.isNotBlank() && value.length <= 160 &&
            value.all { it >= ' ' && it != '\u007f' && it != '/' && it != '\\' }
    }
}

internal class MobileWakeAudioLibrary(context: Context, binding: MobileWakeAudioBinding) {
    private val root = binding.root.canonicalFile.also {
        val privateRoot = context.filesDir.canonicalFile
        require(it.isDirectory && it != privateRoot && it.toPath().startsWith(privateRoot.toPath())) { "mobile.wake.audio.root_invalid" }
    }
    internal val library = WakeAudioLibrary(root, AtomicWakePreferencesFile(File(root, "native_preferences/wake_prompts/catalog.json")),
        { MobileWakePrompt.selection(context) }, { StatFs(root.path).availableBytes })

    fun snapshot() = library.snapshot()
    fun selectedFile() = library.selectedFile()
    fun select(id: String, current: () -> Boolean) = library.select(id, current)
    fun remove(id: String, current: () -> Boolean) = library.remove(id, current)
}

internal class AtomicWakePreferencesFile(file: File) : WakeAudioCatalogFile {
    private val catalog = AtomicFile(file)
    override fun read(): ByteArray? {
        val base = catalog.baseFile
        val files = listOf(base, File(base.path + ".bak"), File(base.path + ".new"))
        if (files.none { it.exists() }) return null
        require(files.filter { it.exists() }.all { it.canonicalFile == it.absoluteFile && it.isFile &&
            it.length() in 1..WakeAudioLibrary.MAX_CATALOG_BYTES }) { "mobile.wake.audio.catalog_invalid" }
        // An interrupted write is not a fresh store; do not let openRead erase its evidence.
        check(!files[2].exists() && !files[1].exists()) { "mobile.wake.audio.publication_unknown" }
        try {
            return catalog.openRead().use { input -> ByteArrayOutputStream().use { output ->
                BoundedAttachmentCopy.copy(input, output, WakeAudioLibrary.MAX_CATALOG_BYTES.toLong()) { true }
                output.toByteArray()
            } }
        } catch (_: Exception) { error("mobile.wake.audio.catalog_invalid") }
    }
    override fun write(bytes: ByteArray) {
        check(!File(catalog.baseFile.path + ".new").exists() && !File(catalog.baseFile.path + ".bak").exists()) {
            "mobile.wake.audio.publication_unknown"
        }
        val stream = catalog.startWrite()
        try {
            stream.write(bytes)
            stream.fd.sync()
            catalog.finishWrite(stream)
        } catch (error: Exception) { catalog.failWrite(stream); throw error }
    }
}
