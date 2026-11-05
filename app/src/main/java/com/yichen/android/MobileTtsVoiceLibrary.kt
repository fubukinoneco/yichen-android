package com.yichen.android

import android.content.Context
import android.os.StatFs
import android.util.AtomicFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.util.UUID

internal interface TtsVoiceCatalogFile {
    fun read(): ByteArray?
    fun write(bytes: ByteArray)
}

/** Immutable model copies and CAS catalog live in the existing identity's durable mobile runtime. */
internal class TtsVoiceLibrary(root: File, private val catalog: TtsVoiceCatalogFile,
    private val availableBytes: () -> Long) {
    data class Selection(val modelId: String, val speakerId: Int)
    data class Entry(val id: String, val name: String, val numSpeakers: Int, val sampleRate: Int,
        val defaultSpeaker: Int, val manifestSha256: String)
    data class Snapshot(val revision: Long, val selected: Selection, val entries: List<Entry>)
    class Prepared internal constructor(val id: String, val folder: File, val manifest: TtsVoicePackage.Manifest,
        val manifestSha256: String) {
        internal var nativeValidated = false
    }
    private val root = root.absoluteFile.also {
        require(it.canonicalFile == it && it.isDirectory) { "mobile.speech.voices.root_invalid" }
    }
    private val folder = File(this.root, "native_preferences/tts_voices").also {
        require(it.canonicalFile == it.absoluteFile) { "mobile.speech.voices.root_invalid" }
    }

    fun snapshot(): Snapshot = synchronized(lock) { read() }

    private fun read(): Snapshot {
        val bytes = catalog.read()
        if (bytes == null) {
            check(folder.listFiles()?.none { it.name.matches(idPattern) } != false) { "mobile.speech.voices.catalog_missing" }
            return Snapshot(0L, Selection(BUILTIN, LEGACY_SPEAKER), emptyList())
        }
        require(bytes.size in 1..MAX_CATALOG_BYTES) { "mobile.speech.voices.catalog_invalid" }
        try {
            val value = TtsVoicePackage.strictJson(bytes)
            require(value.keys().asSequence().toSet() == setOf("schema_version", "revision", "selected", "entries"))
            TtsVoicePackage.integer(value, "schema_version", 1L..1L)
            val revision = TtsVoicePackage.integer(value, "revision", 1L until Long.MAX_VALUE)
            val rows = value.getJSONArray("entries")
            require(rows.length() <= MAX_MODELS)
            val entries = (0 until rows.length()).map { index ->
                val row = rows.getJSONObject(index)
                require(row.keys().asSequence().toSet() == setOf("model_id", "name", "num_speakers", "sample_rate", "default_speaker", "manifest_sha256") &&
                    row.opt("model_id") is String && row.getString("model_id").matches(idPattern) &&
                    row.opt("name") is String && TtsVoicePackage.label(row.getString("name")) &&
                    row.opt("manifest_sha256") is String && row.getString("manifest_sha256").matches(hashPattern))
                val speakers = TtsVoicePackage.integer(row, "num_speakers", 1L..1024L).toInt()
                Entry(row.getString("model_id"), row.getString("name"), speakers,
                    TtsVoicePackage.integer(row, "sample_rate", 8000L..96000L).toInt(),
                    TtsVoicePackage.integer(row, "default_speaker", 0L until speakers.toLong()).toInt(), row.getString("manifest_sha256"))
            }
            require(entries.map { it.id }.distinct().size == entries.size)
            val selected = value.getJSONObject("selected")
            require(selected.keys().asSequence().toSet() == setOf("model_id", "speaker_id") && selected.opt("model_id") is String)
            val modelId = selected.getString("model_id")
            val count = if (modelId == BUILTIN) BUILTIN_SPEAKERS else entries.single { it.id == modelId }.numSpeakers
            return Snapshot(revision, Selection(modelId, TtsVoicePackage.integer(selected, "speaker_id", 0L until count.toLong()).toInt()), entries)
        } catch (_: Exception) { error("mobile.speech.voices.catalog_invalid") }
    }

    private fun entryJson(entry: Entry) = JSONObject().put("model_id", entry.id).put("name", entry.name)
        .put("num_speakers", entry.numSpeakers).put("sample_rate", entry.sampleRate).put("default_speaker", entry.defaultSpeaker)
        .put("manifest_sha256", entry.manifestSha256)

    private fun encode(state: Snapshot): ByteArray = JSONObject().put("schema_version", 1).put("revision", state.revision)
        .put("selected", JSONObject().put("model_id", state.selected.modelId).put("speaker_id", state.selected.speakerId))
        .put("entries", JSONArray(state.entries.map(::entryJson))).toString().toByteArray(Charsets.UTF_8).also {
            require(it.size <= MAX_CATALOG_BYTES) { "mobile.speech.voices.catalog_limit" }
        }

    private fun save(state: Snapshot, current: () -> Boolean): Snapshot {
        check(current()) { "mobile.speech.voices.scope_changed" }
        catalog.write(encode(state))
        check(current()) { "mobile.speech.voices.publication_unknown" }
        check(read() == state) { "mobile.speech.voices.publication_unknown" }
        return state
    }

    private fun cas(expected: Long): Snapshot {
        val state = read()
        require(expected >= 0L && state.revision == expected) { "mobile.speech.voices.revision_conflict" }
        require(state.revision < Long.MAX_VALUE - 1) { "mobile.speech.voices.catalog_limit" }
        return state
    }

    private fun owned(name: String): File = File(folder, name).also {
        require((name.matches(idPattern) || name.matches(Regex("(pending|archive)-[0-9a-f]{32}(\\.zip)?"))) &&
            it.canonicalFile == it.absoluteFile && it.parentFile == folder) { "mobile.speech.voices.path_invalid" }
    }

    fun projection(state: Snapshot = snapshot()): JSONObject = JSONObject().put("revision", state.revision)
        .put("selected", JSONObject().put("model_id", state.selected.modelId).put("speaker_id", state.selected.speakerId))
        .put("models", JSONArray(listOf(JSONObject().put("model_id", BUILTIN).put("name", "内置 VITS AISHELL-3")
            .put("num_speakers", BUILTIN_SPEAKERS).put("sample_rate", 8000).put("default_speaker", LEGACY_SPEAKER)
            .put("builtin", true)) + state.entries.map { entryJson(it).put("builtin", false) }))
        .put("profile", TtsVoicePackage.PROFILE).put("selection_scope", "android_builtin_speech")

    fun selected(): Pair<Selection, File?> = synchronized(lock) {
        val state = read()
        state.selected to if (state.selected.modelId == BUILTIN) null else verify(state.entries.single { it.id == state.selected.modelId })
    }

    fun verify(entry: Entry): File {
        val model = owned(entry.id)
        check(model.isDirectory) { "mobile.speech.voices.files_unavailable" }
        val manifestBytes = File(model, "voice.json").also { require(it.canonicalFile == it.absoluteFile) }
            .inputStream().use { TtsVoicePackage.boundedBytes(it, TtsVoicePackage.MAX_MANIFEST_BYTES) { true } }
        require(sha256(manifestBytes) == entry.manifestSha256) { "mobile.speech.voices.files_changed" }
        val manifest = TtsVoicePackage.manifest(manifestBytes)
        require(manifest.name == entry.name && manifest.numSpeakers == entry.numSpeakers && manifest.sampleRate == entry.sampleRate &&
            manifest.defaultSpeaker == entry.defaultSpeaker) { "mobile.speech.voices.files_changed" }
        for ((name, spec) in manifest.files) {
            val file = File(model, name)
            check(file.canonicalFile == file.absoluteFile && file.isFile && file.length() == spec.size) { "mobile.speech.voices.files_unavailable" }
            val measured = file.inputStream().use { input ->
                BoundedAttachmentCopy.copy(input, java.io.OutputStream.nullOutputStream(), spec.size) { true }
            }
            check(measured.bytes == spec.size && measured.sha256 == spec.sha256) { "mobile.speech.voices.files_changed" }
        }
        return model
    }

    fun select(expected: Long, modelId: String, speakerId: Int, current: () -> Boolean): Snapshot = synchronized(lock) {
        val state = cas(expected)
        val count = if (modelId == BUILTIN) BUILTIN_SPEAKERS else {
            val entry = state.entries.singleOrNull { it.id == modelId } ?: error("mobile.speech.voices.model_invalid")
            verify(entry); entry.numSpeakers
        }
        require(speakerId in 0 until count) { "mobile.speech.voices.speaker_invalid" }
        save(state.copy(revision = state.revision + 1, selected = Selection(modelId, speakerId)), current)
    }

    fun remove(expected: Long, modelId: String, current: () -> Boolean): Snapshot = synchronized(lock) {
        val state = cas(expected)
        require(state.entries.any { it.id == modelId }) { "mobile.speech.voices.model_invalid" }
        require(state.selected.modelId != modelId) { "mobile.speech.voices.selected_model_in_use" }
        val removed = owned(modelId)
        val updated = save(state.copy(revision = state.revision + 1, entries = state.entries.filter { it.id != modelId }), current)
        check(current()) { "mobile.speech.voices.publication_unknown" }
        // Only this unselected catalog item is removed, never user-selected source files or other models.
        check(deleteOwned(removed)) { "mobile.speech.voices.cleanup_failed" }
        updated
    }

    fun prepare(source: InputStream, expected: Long, current: () -> Boolean): Prepared {
        synchronized(lock) { require(cas(expected).entries.size < MAX_MODELS) { "mobile.speech.voices.catalog_limit" } }
        check(current()) { "mobile.speech.voices.scope_changed" }
        check(availableBytes() > 2 * TtsVoicePackage.MAX_ARCHIVE_BYTES + SPACE_RESERVE_BYTES) { "mobile.speech.voices.space_unavailable" }
        check(folder.isDirectory || folder.mkdirs()) { "mobile.speech.voices.space_unavailable" }
        val id = UUID.randomUUID().toString().replace("-", "")
        val archive = owned("archive-$id.zip")
        val pending = owned("pending-$id")
        require(archive.createNewFile() && pending.mkdir()) { "mobile.speech.voices.copy_failed" }
        try {
            FileOutputStream(archive).use { sink ->
                BoundedAttachmentCopy.copy(source, sink, TtsVoicePackage.MAX_ARCHIVE_BYTES, current)
                sink.fd.sync()
            }
            val manifest = TtsVoicePackage.unpack(archive, pending, current)
            val bytes = File(pending, "voice.json").readBytes()
            return Prepared(id, pending, manifest, sha256(bytes))
        } catch (error: Exception) { deleteOwned(pending); throw error }
        finally { archive.delete() }
    }

    fun discard(value: Prepared) { if (value.folder == owned("pending-${value.id}")) deleteOwned(value.folder) }

    fun publish(value: Prepared, expected: Long, current: () -> Boolean): Snapshot = synchronized(lock) {
        require(value.nativeValidated && value.folder == owned("pending-${value.id}")) { "mobile.speech.voices.native_validation_required" }
        val previous = cas(expected)
        require(previous.entries.size < MAX_MODELS && previous.entries.none { it.id == value.id }) { "mobile.speech.voices.catalog_limit" }
        check(current()) { "mobile.speech.voices.scope_changed" }
        val final = owned(value.id)
        require(!final.exists() && value.folder.renameTo(final)) { "mobile.speech.voices.copy_failed" }
        val manifest = value.manifest
        val entry = Entry(value.id, manifest.name, manifest.numSpeakers, manifest.sampleRate, manifest.defaultSpeaker, value.manifestSha256)
        try {
            verify(entry)
            save(previous.copy(revision = previous.revision + 1, entries = previous.entries + entry), current)
        } catch (error: Exception) {
            // A failed response is not proof of a failed atomic publication. Keep the copy if the catalog is unknown.
            val observed = runCatching { read() }
            val absent = runCatching { catalog.read() == null }.getOrDefault(false)
            if (absent || observed.isSuccess && observed.getOrThrow().entries.none { it.id == entry.id }) deleteOwned(final)
            throw error
        }
    }

    private fun deleteOwned(value: File): Boolean {
        require(value.parentFile == folder && value.canonicalFile == value.absoluteFile) { "mobile.speech.voices.path_invalid" }
        if (!value.exists()) return true
        if (!value.isDirectory) return value.delete()
        val children = value.listFiles() ?: return false
        require(children.all { it.name in TtsVoicePackage.names && it.canonicalFile == it.absoluteFile && it.isFile }) {
            "mobile.speech.voices.path_invalid"
        }
        return children.all { it.delete() } && value.delete()
    }

    companion object {
        const val BUILTIN = "builtin-vits-aishell3"
        const val LEGACY_SPEAKER = 66
        const val BUILTIN_SPEAKERS = 174
        const val MAX_CATALOG_BYTES = 128 * 1024
        const val MAX_MODELS = 32
        const val SPACE_RESERVE_BYTES = 32L * 1024 * 1024
        private val idPattern = Regex("[0-9a-f]{32}")
        private val hashPattern = Regex("[0-9a-f]{64}")
        private val lock = Any()
        private fun sha256(bytes: ByteArray) = java.security.MessageDigest.getInstance("SHA-256").digest(bytes)
            .joinToString("") { "%02x".format(it.toInt() and 255) }
    }
}

internal class MobileTtsVoiceLibrary(context: Context, root: File) {
    private val root = root.canonicalFile.also {
        require(it != context.filesDir.canonicalFile && it.toPath().startsWith(context.filesDir.canonicalFile.toPath())) {
            "mobile.speech.voices.root_invalid"
        }
    }
    private val catalogFile = File(this.root, "native_preferences/tts_voices/catalog.json").also {
        require(it.canonicalFile == it.absoluteFile) { "mobile.speech.voices.root_invalid" }
    }
    private val catalog = AtomicFile(catalogFile)
    val library = TtsVoiceLibrary(this.root, object : TtsVoiceCatalogFile {
        override fun read(): ByteArray? {
            val backup = File(catalogFile.path + ".bak")
            val pending = File(catalogFile.path + ".new")
            if (listOf(catalogFile, backup, pending).none { it.exists() }) return null
            for (file in listOf(catalogFile, backup, pending)) if (file.exists()) {
                require(file.absoluteFile == file.canonicalFile && file.isFile && file.length() <= TtsVoiceLibrary.MAX_CATALOG_BYTES) {
                    "mobile.speech.voices.catalog_invalid"
                }
            }
            // openRead also restores a legacy backup destructively; preserve ambiguous heads.
            check(!pending.exists() && !backup.exists()) { "mobile.speech.voices.catalog_publication_unknown" }
            try {
                return catalog.openRead().use { TtsVoicePackage.boundedBytes(it, TtsVoiceLibrary.MAX_CATALOG_BYTES) { true } }
            } catch (_: Exception) { error("mobile.speech.voices.catalog_invalid") }
        }
        override fun write(bytes: ByteArray) {
            require(catalogFile.canonicalFile == catalogFile.absoluteFile) { "mobile.speech.voices.root_invalid" }
            check(!File(catalogFile.path + ".new").exists() && !File(catalogFile.path + ".bak").exists()) {
                "mobile.speech.voices.catalog_publication_unknown"
            }
            val stream = catalog.startWrite()
            try { stream.write(bytes); stream.fd.sync(); catalog.finishWrite(stream) }
            catch (error: Exception) { catalog.failWrite(stream); throw error }
        }
    }, { StatFs(this.root.path).availableBytes })
}
