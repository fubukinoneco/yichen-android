package com.yichen.android

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.provider.OpenableColumns
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.lang.ref.WeakReference
import java.util.UUID
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

/** System-picker files and explicit framework stickers use the original single-use handles. */
internal class MobileUserAttachmentPort(context: Context, private val foreground: () -> Boolean,
    private val payloadCache: ((JSONObject, String, Long) -> JSONObject)? = null,
    private val localFiles: MobileLocalFileReferences? = null) {
    internal data class Scope(val authSessionId: String, val sessionId: String, val generation: Long) {
        init { require(authSessionId.isNotBlank() && sessionId.isNotBlank() && generation >= 0L) }
    }
    internal data class Binding(val root: File, val scope: Scope)
    internal data class Sticker(val id: String, val tags: List<String>) {
        fun toJson() = JSONObject().put("id", id).put("tags", JSONArray(tags))
    }
    internal data class Prepared(val token: String, val filename: String, val mediaType: String,
        val mimeType: String, val size: Long, val sha256: String, val ownedFile: File?, val sticker: Sticker? = null,
        val localReference: MobileLocalFileReferences.Source? = null) {
        val file: File get() = checkNotNull(ownedFile) { "mobile.attachments.not_owned_upload" }
        val isSticker: Boolean get() = sticker != null
        val isLocalReference: Boolean get() = localReference != null
        fun stickerDescriptorJson(): String? = sticker?.toJson()?.toString()
        fun reference(): JSONObject {
            if (isLocalReference) return JSONObject().put("kind", "android_local_reference")
                .put("attachment_id", "att_$token").put("resource_ref", localReference!!.resourceRef)
                .put("filename", filename).put("mime_type", mimeType).put("media_type", mediaType)
                .put("size_bytes", localReference.size ?: JSONObject.NULL).put("contents_included", false)
            return JSONObject().put("attachment_id", "att_$token").put("media_type", mediaType)
            .put("filename", filename).put("mime_type", mimeType).put("size_bytes", size)
            .put("locators", JSONArray().put(JSONObject().put("kind", "local_path").put("value", file.absolutePath)))
            .put("metadata", JSONObject().put("source", if (isSticker) "android_framework_sticker" else "android_system_document")
                .put("sha256", sha256).also { value -> sticker?.let { value.put("sticker", it.toJson()) } })
        }
    }
    internal class CopyRequest internal constructor(internal val uris: List<Uri>, private val binding: Binding,
        private val expiresAt: Long, internal val grantFlags: Int = 0) {
        internal fun matches(root: File, scope: Scope) = binding == Binding(root, scope) && SystemClock.elapsedRealtime() < expiresAt
    }
    private data class Pick(val activity: WeakReference<Activity>, val binding: Binding, val expiresAt: Long)
    private val context = context.applicationContext
    private val lock = ReentrantLock()
    @Volatile private var binding: Binding? = null
    private var picker: Pick? = null
    private var admittedCopy: CopyRequest? = null
    private val ready = linkedMapOf<String, Pair<Binding, Prepared>>()
    private val retainedDrafts = mutableSetOf<Binding>()
    private var copiesInProgress = 0
    private var storageCleanupLease: String? = null
    private val retiredDrafts = mutableListOf<Pair<Binding, String>>()
    private val retiredReferences = mutableListOf<Pair<Binding, String>>()

    private fun cache(current: Binding, command: JSONObject): JSONObject? =
        payloadCache?.invoke(command, current.scope.authSessionId, current.scope.generation)

    private fun releaseDraft(current: Binding, item: Prepared) {
        if (item.isLocalReference) retiredReferences.add(current to item.token)
        else { item.file.delete(); retiredDrafts.add(current to item.token) }
    }

    fun flushRetiredPayloads() {
        check(Looper.myLooper() != Looper.getMainLooper())
        val pending = lock.withLock { retiredDrafts.toList().also { retiredDrafts.clear() } }
        val references = lock.withLock { retiredReferences.toList().also { retiredReferences.clear() } }
        references.forEach { (owner, token) -> runCatching {
            localFiles?.discard(token, owner.root, owner.scope.authSessionId, owner.scope.generation)
        }.onFailure { lock.withLock { retiredReferences.add(owner to token) } } }
        for ((current, token) in pending) {
            runCatching { cache(current, JSONObject().put("action", "release").put("lease", "draft:$token")) }
            // A ready handle may have a partial bookkeeping handoff, but was never exposed to admission.
            runCatching { cache(current, JSONObject().put("action", "release").put("lease", "handoff:$token")) }
        }
    }

    fun hasRetiredReferences(): Boolean = lock.withLock { retiredReferences.isNotEmpty() }

    private fun requirePayloadAvailable(current: Binding, basename: String) {
        val state = cache(current, JSONObject().put("action", "inspect").put("path", "uploads/$basename"))
        check(state?.optBoolean("expired") != true) { "mobile.chat_media.expired" }
    }

    fun payloadAvailabilityJson(basename: String, sessionId: String, authSessionId: String, generation: Long): String = try {
        check(Looper.myLooper() != Looper.getMainLooper())
        require(basename.matches(Regex("[0-9a-f]{32}\\.[a-z0-9]{1,10}"))) { "mobile.attachments.request_invalid" }
        val current = lock.withLock { currentBinding(sessionId, authSessionId, generation) }
        check(foreground()) { "mobile.attachments.scope_changed" }
        val state = cache(current, JSONObject().put("action", "inspect").put("path", "uploads/$basename"))
        JSONObject().put("ok", true).put("data", JSONObject().put("available", state?.optBoolean("expired") != true)).toString()
    } catch (error: Exception) { stickerFailure(error) }

    fun bind(root: File?, scope: Scope?) {
        checkMain()
        val next = if (root != null && scope != null) Binding(root.canonicalFile.also {
            require(it.toPath().startsWith(context.filesDir.canonicalFile.toPath()))
        }, scope) else null
        lock.withLock {
            if (binding == next) return
            if (next == null || binding?.scope?.authSessionId != next.scope.authSessionId ||
                binding?.scope?.generation != next.scope.generation) retainedDrafts.clear()
            binding = next
            picker = null
            admittedCopy = null
            val removed = ready.filterValues { it.first != next && it.first !in retainedDrafts }.keys
            removed.forEach { token -> ready.remove(token)?.let { releaseDraft(it.first, it.second) } }
            if (next != null) retainedDrafts.remove(next)
        }
    }

    /** Only the explicit chart-analysis action parks an unrelated conversation's pending files. */
    fun retainDraftForAnalysis(): Boolean {
        checkMain()
        return lock.withLock {
            val current = binding ?: return@withLock false
            if (storageCleanupLease != null || picker != null || admittedCopy != null || copiesInProgress != 0) return@withLock false
            if (ready.values.any { it.first == current }) retainedDrafts.add(current)
            true
        }
    }

    fun beginPicker(activity: Activity): Boolean {
        checkMain()
        val current = binding ?: return false
        if (!foreground() || activity.isFinishing || activity.isDestroyed) return false
        lock.withLock {
            if (storageCleanupLease != null || picker != null || ready.size >= MAX_FILES) return false
            picker = Pick(WeakReference(activity), current, SystemClock.elapsedRealtime() + PICKER_MS)
        }
        return try {
            activity.startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true), REQUEST_CODE)
            true
        } catch (_: Exception) { lock.withLock { picker = null }; false }
    }

    fun pickerResult(activity: Activity, requestCode: Int, resultCode: Int, data: Intent?): CopyRequest? {
        checkMain()
        require(requestCode == REQUEST_CODE)
        val selected = lock.withLock { picker.also { picker = null } } ?: return null
        if (selected.activity.get() !== activity || binding != selected.binding ||
            SystemClock.elapsedRealtime() >= selected.expiresAt || resultCode != Activity.RESULT_OK || data == null) return null
        val uris = data.clipData?.let { values ->
            require(values.itemCount in 1..MAX_FILES) { "mobile.attachments.count_limit" }
            (0 until values.itemCount).map { values.getItemAt(it).uri }
        } ?: listOfNotNull(data.data)
        require(uris.isNotEmpty() && uris.size <= MAX_FILES && uris.distinct().size == uris.size &&
            uris.all { it.scheme == "content" }) { "mobile.attachments.picker_result_invalid" }
        return CopyRequest(uris, selected.binding, selected.expiresAt, data.flags).also { lock.withLock {
            check(storageCleanupLease == null) { "mobile.attachments.storage_cleanup_busy" }
            admittedCopy = it
        } }
    }

    fun beginShared(selection: AndroidShareIngress.Selection): CopyRequest {
        checkMain()
        val current = checkNotNull(binding) { "mobile.attachments.scope_changed" }
        check(foreground()) { "mobile.attachments.foreground_required" }
        require(selection.uris.isNotEmpty() && selection.uris.size <= MAX_FILES) { "mobile.attachments.share_invalid" }
        return lock.withLock {
            check(storageCleanupLease == null && picker == null && admittedCopy == null && copiesInProgress == 0) {
                "mobile.attachments.storage_cleanup_busy"
            }
            require(ready.size + selection.uris.size <= MAX_FILES) { "mobile.attachments.count_limit" }
            CopyRequest(selection.uris, current, SystemClock.elapsedRealtime() + PICKER_MS, selection.grantFlags)
                .also { admittedCopy = it }
        }
    }

    fun hasPendingPicker(): Boolean = lock.withLock { picker != null }
    fun snapshot(): List<Prepared> = lock.withLock { ready.values.filter { it.first == binding }.map { it.second } }
    fun remove(token: String) {
        checkMain()
        lock.withLock { if (ready[token]?.first == binding) ready.remove(token)?.let { releaseDraft(it.first, it.second) } }
    }
    fun detach(activity: Activity) {
        checkMain()
        lock.withLock { if (picker?.activity?.get() === activity) picker = null }
    }

    fun beginStorageCleanupJson(authSessionId: String, generation: Long): String {
        if (!lock.tryLock()) return cleanupFailure()
        try {
            val scope = binding?.scope
            if (storageCleanupLease != null || picker != null || admittedCopy != null || copiesInProgress != 0 || ready.isNotEmpty() ||
                scope != null && (scope.authSessionId != authSessionId || scope.generation != generation)) return cleanupFailure()
            val token = UUID.randomUUID().toString()
            storageCleanupLease = token
            return JSONObject().put("ok", true).put("token", token).toString()
        } finally { lock.unlock() }
    }

    fun endStorageCleanup(token: String): Boolean = lock.withLock {
        if (storageCleanupLease != token) return false
        storageCleanupLease = null
        true
    }

    /** Fixed OS-owned cache roots; only the original cleanup lease can obtain this capability. */
    fun storageCacheRootsJson(token: String, authSessionId: String, generation: Long): String = lock.withLock {
        val scope = binding?.scope
        if (storageCleanupLease != token || scope != null &&
            (scope.authSessionId != authSessionId || scope.generation != generation)) return cleanupFailure()
        try {
            val root = context.dataDir.canonicalFile
            val codeCache = context.codeCacheDir.absoluteFile
            check(codeCache.name == "code_cache" && codeCache.parentFile.canonicalFile == root)
            JSONObject().put("ok", true).put("data_root", root.path)
                .put("code_cache_name", "code_cache").toString()
        } catch (_: Exception) {
            JSONObject().put("ok", false).put("error_code", "mobile.storage.files.cache_roots_unavailable").toString()
        }
    }

    private fun cleanupFailure() = JSONObject().put("ok", false)
        .put("error_code", "mobile.storage.files.busy").toString()

    /** Runs on the existing owner worker. No second queue, thread or inference path. */
    fun copyPicked(request: CopyRequest): List<Prepared> {
        check(Looper.myLooper() != Looper.getMainLooper())
        flushRetiredPayloads()
        lock.withLock {
            check(storageCleanupLease == null) { "mobile.attachments.storage_cleanup_busy" }
            check(admittedCopy === request) { "mobile.attachments.picker_result_invalid" }
            admittedCopy = null
            copiesInProgress++
        }
        try {
        val current = binding ?: error("mobile.attachments.scope_changed")
        fun valid() = binding == current && request.matches(current.root, current.scope)
        check(valid()) { "mobile.attachments.scope_changed" }
        val retained = snapshot()
        require(retained.size + request.uris.size <= MAX_FILES) { "mobile.attachments.count_limit" }
        var total = retained.filterNot { it.isLocalReference }.sumOf { it.size }
        val folder = File(current.root, "documents/uploads").canonicalFile
        check(folder.toPath().startsWith(current.root.toPath()) && (folder.isDirectory || folder.mkdirs()))
        val copied = mutableListOf<Prepared>()
        try {
            for (uri in request.uris) {
                check(valid()) { "mobile.attachments.scope_changed" }
                var name = ""
                var declaredSize: Long? = null
                context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { cursor ->
                    if (cursor.moveToFirst()) {
                        val index = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                        if (index >= 0) name = cursor.getString(index).orEmpty()
                        val sizeIndex = cursor.getColumnIndex(OpenableColumns.SIZE)
                        if (sizeIndex >= 0 && !cursor.isNull(sizeIndex)) declaredSize = cursor.getLong(sizeIndex).takeIf { it >= 0 }
                    }
                }
                name = name.filter { it >= ' ' && it != '\u007f' && it != '/' && it != '\\' }.take(160).ifBlank { "document" }
                val mime = context.contentResolver.getType(uri)?.lowercase()?.takeIf {
                    it.matches(Regex("[a-z0-9.+-]+/[a-z0-9.+-]+"))
                } ?: UserFileIngressPolicy.mimeWhenUnknown(name)
                val media = ChatMediaMime.preview(mime, name).substringBefore('/').takeIf { it in setOf("image", "audio", "video") } ?: "file"
                if (!UserFileIngressPolicy.copies(name, mime)) {
                    val registry = checkNotNull(localFiles) { "mobile.attachments.reference_unavailable" }
                    val source = registry.register(uri, current.scope.sessionId, name, mime, declaredSize,
                        request.grantFlags, current.scope.authSessionId, current.scope.generation)
                    copied.add(Prepared(source.token, name, media, mime, declaredSize ?: -1L, "", null, localReference = source))
                    continue
                }
                require(declaredSize == null || declaredSize!! <= MAX_FILE_BYTES) { "mobile.attachments.file_limit" }
                val token = UUID.randomUUID().toString().replace("-", "")
                val suffix = name.substringAfterLast('.', "").lowercase().takeIf { it.matches(Regex("[a-z0-9]{1,10}")) } ?: "bin"
                val file = File(folder, "$token.$suffix")
                cache(current, JSONObject().put("action", "reserve").put("path", "uploads/${file.name}")
                    .put("lease", "draft:$token").put("scope", "local:${current.scope.sessionId}"))
                check(file.createNewFile())
                try {
                    val measured = context.contentResolver.openInputStream(uri)?.use { source ->
                        FileOutputStream(file).use { sink ->
                            BoundedAttachmentCopy.copy(source, sink, minOf(MAX_FILE_BYTES, MAX_TOTAL_BYTES - total), ::valid).also { sink.fd.sync() }
                        }
                    } ?: error("mobile.attachments.read_unavailable")
                    cache(current, JSONObject().put("action", "commit").put("path", "uploads/${file.name}")
                        .put("lease", "draft:$token").put("sha256", measured.sha256).put("size_bytes", measured.bytes))
                    total += measured.bytes
                    copied.add(Prepared(token, name, media, mime, measured.bytes, measured.sha256, file))
                } catch (error: Exception) {
                    file.delete()
                    runCatching { cache(current, JSONObject().put("action", "release").put("lease", "draft:$token")) }
                    throw error
                }
            }
            lock.withLock {
                check(valid()) { "mobile.attachments.scope_changed" }
                copied.forEach { ready[it.token] = current to it }
            }
            return copied.toList()
        } catch (error: Exception) {
            copied.forEach { item ->
                if (item.isLocalReference) runCatching {
                    localFiles?.discard(item.token, current.root, current.scope.authSessionId, current.scope.generation)
                } else {
                    item.file.delete()
                    runCatching { cache(current, JSONObject().put("action", "release").put("lease", "draft:${item.token}")) }
                }
            }
            throw error
        }
        } finally { lock.withLock { copiesInProgress-- } }
    }

    /** Only the independent framework library supplies bytes here; no path or URI is accepted. */
    fun registerSticker(content: ByteArray, mimeType: String, stickerJson: String, sessionId: String,
        authSessionId: String, generation: Long): String = try {
        check(Looper.myLooper() != Looper.getMainLooper())
        flushRetiredPayloads()
        require(content.size.toLong() in 1..MAX_STICKER_BYTES && mimeType in STICKER_SUFFIXES) {
            "mobile.attachments.sticker_invalid"
        }
        val sticker = parseSticker(stickerJson)
        val current = lock.withLock {
            check(foreground()) { "mobile.attachments.foreground_required" }
            check(storageCleanupLease == null && copiesInProgress == 0 && picker == null && admittedCopy == null) {
                "mobile.attachments.storage_cleanup_busy"
            }
            val selected = currentBinding(sessionId, authSessionId, generation)
            require(ready.size < MAX_FILES && ready.values.filterNot { it.second.isLocalReference }.sumOf { it.second.size } + content.size <= MAX_TOTAL_BYTES) {
                "mobile.attachments.count_limit"
            }
            copiesInProgress++
            selected
        }
        try {
            fun valid() = binding == current && foreground()
            check(valid()) { "mobile.attachments.scope_changed" }
            val folder = File(current.root, "documents/uploads").canonicalFile
            check(folder.toPath().startsWith(current.root.toPath()) && (folder.isDirectory || folder.mkdirs()))
            val token = UUID.randomUUID().toString().replace("-", "")
            val suffix = STICKER_SUFFIXES.getValue(mimeType)
            val file = File(folder, "$token.$suffix")
            val digest = java.security.MessageDigest.getInstance("SHA-256").digest(content)
                .joinToString("") { "%02x".format(it.toInt() and 0xff) }
            cache(current, JSONObject().put("action", "reserve").put("path", "uploads/${file.name}")
                .put("sha256", digest).put("size_bytes", content.size).put("lease", "draft:$token")
                .put("scope", "local:${current.scope.sessionId}"))
            check(file.createNewFile())
            try {
                val measured = ByteArrayInputStream(content).use { source ->
                    FileOutputStream(file).use { sink ->
                        BoundedAttachmentCopy.copy(source, sink, MAX_STICKER_BYTES, ::valid).also { sink.fd.sync() }
                    }
                }
                val prepared = Prepared(token, "sticker-${sticker.id}.$suffix", "image", mimeType,
                    measured.bytes, measured.sha256, file, sticker)
                cache(current, JSONObject().put("action", "commit").put("path", "uploads/${file.name}").put("lease", "draft:$token"))
                lock.withLock {
                    check(valid()) { "mobile.attachments.scope_changed" }
                    ready[token] = current to prepared
                }
                JSONObject().put("ok", true).put("data", JSONObject().put("token", token)).toString()
            } catch (error: Exception) {
                file.delete()
                runCatching { cache(current, JSONObject().put("action", "release").put("lease", "draft:$token")) }
                throw error
            }
        } finally { lock.withLock { copiesInProgress-- } }
    } catch (error: Exception) { stickerFailure(error) }

    /** Read an original typed local message snapshot, not the current library or AI outbox. */
    fun readStickerPreviewJson(descriptorJson: String, sessionId: String, authSessionId: String,
        generation: Long): String = try {
        check(Looper.myLooper() != Looper.getMainLooper())
        require(descriptorJson.length <= 16_384) { "mobile.attachments.sticker_invalid" }
        val descriptor = JSONObject(descriptorJson)
        require(descriptor.keys().asSequence().toSet() == setOf("token", "mime_type", "size_bytes", "sha256", "sticker")) {
            "mobile.attachments.sticker_invalid"
        }
        val token = descriptor.getString("token")
        val mime = descriptor.getString("mime_type")
        val declared = descriptor.get("size_bytes")
        val size = descriptor.getLong("size_bytes")
        val digest = descriptor.getString("sha256")
        require(token.matches(Regex("[0-9a-f]{32}")) && mime in STICKER_SUFFIXES &&
            (declared is Int || declared is Long) && size in 1..MAX_STICKER_BYTES && digest.matches(Regex("[0-9a-f]{64}"))) {
            "mobile.attachments.sticker_invalid"
        }
        parseSticker(descriptor.getJSONObject("sticker").toString())
        val current = lock.withLock { currentBinding(sessionId, authSessionId, generation) }
        fun valid() = binding == current && foreground()
        check(valid()) { "mobile.attachments.scope_changed" }
        val folder = File(current.root, "documents/uploads").canonicalFile
        val file = File(folder, "$token.${STICKER_SUFFIXES.getValue(mime)}")
        requirePayloadAvailable(current, file.name)
        check(folder.toPath().startsWith(current.root.toPath()) && file.canonicalFile == file.absoluteFile &&
            file.isFile && file.length() == size) { "mobile.attachments.sticker_unavailable" }
        val output = ByteArrayOutputStream(size.toInt())
        val measured = file.inputStream().use { source ->
            BoundedAttachmentCopy.copy(source, output, MAX_STICKER_BYTES, ::valid)
        }
        check(measured.bytes == size && measured.sha256 == digest && file.length() == size && valid()) {
            "mobile.attachments.sticker_changed"
        }
        JSONObject().put("ok", true).put("data", JSONObject().put("mime_type", mime)
            .put("content_base64", Base64.encodeToString(output.toByteArray(), Base64.NO_WRAP))).toString()
    } catch (error: Exception) { stickerFailure(error) }

    fun readAttachmentPreviewJson(source: UserAttachmentProjection, sessionId: String, authSessionId: String,
        generation: Long): String { return try {
        check(Looper.myLooper() != Looper.getMainLooper())
        require(ChatMediaMime.preview(source.mimeType, source.filename).let { it.startsWith("image/") || it.startsWith("audio/") }) {
            "mobile.attachments.preview_unsupported"
        }
        val current = lock.withLock { currentBinding(sessionId, authSessionId, generation) }
        if (source.localReference) {
            require(source.sizeBytes in 1..OwnedUserAttachmentReader.MAX_PREVIEW_BYTES) { "mobile.attachments.preview_unsupported" }
            val registry = checkNotNull(localFiles) { "mobile.attachments.reference_unavailable" }
            val original = registry.source(source.token, sessionId, authSessionId, generation)
            require(original.name == source.filename && original.mime == source.mimeType && original.size == source.sizeBytes) {
                "mobile.attachments.reference_changed"
            }
            val output = ByteArrayOutputStream()
            registry.open(original, authSessionId, generation).use { descriptor ->
                android.os.ParcelFileDescriptor.AutoCloseInputStream(descriptor).use { input ->
                    BoundedAttachmentCopy.copy(input, output, OwnedUserAttachmentReader.MAX_PREVIEW_BYTES) {
                        binding == current && foreground()
                    }
                }
            }
            check(output.size().toLong() == source.sizeBytes) { "mobile.attachments.reference_changed" }
            return JSONObject().put("ok", true).put("data", JSONObject().put("mime_type", source.mimeType)
                .put("content_base64", Base64.encodeToString(output.toByteArray(), Base64.NO_WRAP))).toString()
        }
        requirePayloadAvailable(current, source.basename)
        val bytes = OwnedUserAttachmentReader.bytes(current.root, source) {
            check(binding == current && foreground()) { "mobile.attachments.scope_changed" }
        }
        JSONObject().put("ok", true).put("data", JSONObject().put("mime_type", source.mimeType)
            .put("content_base64", Base64.encodeToString(bytes, Base64.NO_WRAP))).toString()
    } catch (error: Exception) { stickerFailure(error) } }

    fun referenceAvailabilityJson(source: UserAttachmentProjection, sessionId: String, authSessionId: String, generation: Long): String {
        check(Looper.myLooper() != Looper.getMainLooper())
        lock.withLock { currentBinding(sessionId, authSessionId, generation) }
        require(source.localReference)
        val available = runCatching {
            val registry = checkNotNull(localFiles)
            val original = registry.source(source.token, sessionId, authSessionId, generation)
            check(original.name == source.filename && original.mime == source.mimeType && (original.size ?: -1L) == source.sizeBytes)
            registry.open(original, authSessionId, generation).use { }
        }
        lock.withLock { currentBinding(sessionId, authSessionId, generation) }
        return JSONObject().put("ok", true).put("data", JSONObject().put("available", available.isSuccess)
            .put("reference", true).put("reason", if (available.isSuccess) JSONObject.NULL else "original_file_unavailable_or_read_permission_expired")).toString()
    }

    fun openReferenceForViewing(source: UserAttachmentProjection, sessionId: String, authSessionId: String, generation: Long,
        scopeCurrent: () -> Boolean): () -> ParcelFileDescriptor {
        check(Looper.myLooper() != Looper.getMainLooper())
        require(source.localReference)
        val bound = lock.withLock { currentBinding(sessionId, authSessionId, generation) }
        val registry = checkNotNull(localFiles) { "mobile.attachments.reference_unavailable" }
        val original = registry.source(source.token, sessionId, authSessionId, generation)
        require(original.name == source.filename && original.mime == source.mimeType && (original.size ?: -1L) == source.sizeBytes) {
            "mobile.attachments.reference_changed"
        }
        fun current() = binding == bound && scopeCurrent()
        check(current())
        return { check(current()); registry.open(original, authSessionId, generation) }
    }

    fun copyAttachmentToSink(source: UserAttachmentProjection, sessionId: String, authSessionId: String,
        generation: Long, sink: ResponseAttachmentSink): Long {
        check(Looper.myLooper() != Looper.getMainLooper())
        val current = lock.withLock { currentBinding(sessionId, authSessionId, generation) }
        if (source.localReference) {
            require(source.sizeBytes in 0..MAX_FILE_BYTES) { "mobile.attachments.file_limit" }
            val registry = checkNotNull(localFiles) { "mobile.attachments.reference_unavailable" }
            val original = registry.source(source.token, sessionId, authSessionId, generation)
            require(original.size == source.sizeBytes && original.name == source.filename && original.mime == source.mimeType) {
                "mobile.attachments.reference_changed"
            }
            val destination = requireNotNull(sink.destination)
            val sameDocument = original.uri == destination || runCatching {
                original.uri.authority == destination.authority && android.provider.DocumentsContract.getDocumentId(original.uri) ==
                    android.provider.DocumentsContract.getDocumentId(destination)
            }.getOrDefault(false)
            require(!sameDocument) { "mobile.attachments.source_mutation_denied" }
            fun checkpoint() { check(binding == current && sink.isCurrent()) { "mobile.attachments.scope_changed" } }
            checkpoint()
            registry.open(original, authSessionId, generation).use { descriptor ->
                android.os.ParcelFileDescriptor.AutoCloseInputStream(descriptor).use { input ->
                    checkpoint(); sink.begin(source.sizeBytes)
                    val buffer = ByteArray(32 * 1024)
                    var total = 0L
                    while (true) {
                        checkpoint()
                        val count = input.read(buffer)
                        if (count < 0) break
                        require(count > 0 && count <= source.sizeBytes - total) { "mobile.attachments.reference_changed" }
                        sink.writeChunk(buffer.copyOf(count)); total += count
                    }
                    require(total == source.sizeBytes) { "mobile.attachments.reference_changed" }
                }
            }
            checkpoint()
            return sink.finish()
        }
        requirePayloadAvailable(current, source.basename)
        fun checkpoint() { check(binding == current && sink.isCurrent()) { "mobile.attachments.scope_changed" } }
        checkpoint(); sink.begin(source.sizeBytes)
        OwnedUserAttachmentReader.read(current.root, source, MAX_FILE_BYTES, ::checkpoint) { sink.writeChunk(it) }
        checkpoint()
        return sink.finish()
    }

    private fun currentBinding(sessionId: String, authSessionId: String, generation: Long): Binding {
        val current = checkNotNull(binding) { "mobile.attachments.scope_changed" }
        check(current.scope.sessionId == sessionId && current.scope.authSessionId == authSessionId &&
            current.scope.generation == generation) { "mobile.attachments.scope_changed" }
        return current
    }

    private fun parseSticker(value: String): Sticker {
        require(value.length <= 16_384) { "mobile.attachments.sticker_invalid" }
        val descriptor = JSONObject(value)
        require(descriptor.keys().asSequence().toSet() == setOf("id", "tags")) { "mobile.attachments.sticker_invalid" }
        val id = descriptor.getString("id")
        val tags = descriptor.getJSONArray("tags")
        require(id.matches(Regex("st_[0-9a-f]{32}")) && tags.length() in 1..64) { "mobile.attachments.sticker_invalid" }
        val names = (0 until tags.length()).map { index ->
            val tag = tags.get(index)
            require(tag is String && tag == tag.trim() && tag.codePointCount(0, tag.length) in 1..32 &&
                tag.none { it.code < 32 || it.code in 127..159 }) { "mobile.attachments.sticker_invalid" }
            tag
        }
        require(names.distinct().size == names.size) { "mobile.attachments.sticker_invalid" }
        return Sticker(id, names.toList())
    }

    private fun stickerFailure(error: Exception) = JSONObject().put("ok", false)
        .put("error_code", error.message?.takeIf { it.startsWith("mobile.attachments.") || it == "mobile.chat_media.expired" }
            ?: "mobile.attachments.sticker_invalid").toString()

    /** Single-use native handles, never caller-provided paths, URIs or permission booleans. */
    fun consumeAttachmentsJson(tokensJson: String, sessionId: String, authSessionId: String, generation: Long): String = try {
        require(tokensJson.length <= 1024)
        val values = JSONArray(tokensJson)
        require(values.length() in 1..MAX_FILES)
        val tokens = (0 until values.length()).map { values.getString(it).also { token -> require(token.matches(Regex("[0-9a-f]{32}"))) } }
        require(tokens.distinct().size == tokens.size)
        lock.withLock {
            check(storageCleanupLease == null) { "mobile.attachments.storage_cleanup_busy" }
            val current = checkNotNull(binding) { "mobile.attachments.scope_changed" }
            check(current.scope.sessionId == sessionId && current.scope.authSessionId == authSessionId &&
                current.scope.generation == generation) { "mobile.attachments.scope_changed" }
            val selected = tokens.map { token -> checkNotNull(ready[token]) { "mobile.attachments.token_invalid" }.also {
                check(it.first == current && (it.second.isLocalReference || it.second.file.isFile && it.second.file.parentFile.canonicalFile ==
                    File(current.root, "documents/uploads").canonicalFile)) { "mobile.attachments.scope_changed" }
            }.second }
            // Persist the handoff before exposing bytes to a possibly unknown admission.
            selected.forEach { item ->
                if (item.isLocalReference) {
                    val registry = checkNotNull(localFiles) { "mobile.attachments.reference_unavailable" }
                    val source = registry.source(item.token, sessionId, authSessionId, generation)
                    registry.handoff(source, authSessionId, generation)
                } else cache(current, JSONObject().put("action", "bind").put("path", "uploads/${item.file.name}")
                    .put("lease", "draft:${item.token}").put("next_lease", "handoff:${item.token}")
                    .put("scope", "local:$sessionId"))
            }
            selected.forEach { ready.remove(it.token) }
            JSONObject().put("ok", true).put("attachments", JSONArray(selected.map { it.reference() })).toString()
        }
    } catch (error: Exception) {
        JSONObject().put("ok", false).put("error_code", error.message?.takeIf { it.startsWith("mobile.attachments.") }
            ?: "mobile.attachments.request_invalid").toString()
    }

    private fun checkMain() = check(Looper.myLooper() == Looper.getMainLooper())
    companion object {
        const val REQUEST_CODE = 811
        const val MAX_FILES = 8
        const val MAX_FILE_BYTES = UserAttachmentProjection.MAX_BYTES
        const val MAX_TOTAL_BYTES = 1024L * 1024 * 1024
        const val MAX_STICKER_BYTES = 1024L * 1024
        private val STICKER_SUFFIXES = mapOf("image/png" to "png", "image/jpeg" to "jpg", "image/gif" to "gif", "image/webp" to "webp")
        private const val PICKER_MS = 30L * 60 * 1000
    }
}
