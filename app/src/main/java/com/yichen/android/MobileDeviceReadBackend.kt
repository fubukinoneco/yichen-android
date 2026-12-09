package com.yichen.android

import android.Manifest
import android.content.Context
import android.content.ContentUris
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.os.CancellationSignal
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.os.Environment
import android.os.storage.StorageManager
import android.system.ErrnoException
import android.system.OsConstants
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.util.Base64
import java.util.concurrent.Executors
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.io.OutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.util.UUID
import org.json.JSONArray
import org.json.JSONObject

/** Process-owned granted resources. Original Run/business authorization stays in the host executor. */
internal class MobileDeviceReadBackend(context: Context,
    private val authenticated: () -> Boolean, private val identitySession: () -> String) {
    private val context = requireNotNull(context.applicationContext)
    internal val localFiles = MobileLocalFileReferences(context, authenticated, identitySession)
    companion object {
        private const val PAGE_SIZE = 50
        private const val AGENT_TEXT_BYTES = 65536
        private const val AGENT_IMAGE_BYTES = 256 * 1024
        private const val AGENT_DIRECTORY_ENTRIES = 1000
        private const val AGENT_TIMEOUT_MS = 30_000L
        private const val AGENT_HANDLE_TTL_MS = 10 * 60 * 1000L
        private val AUTHORIZED_DOCUMENT_OPERATIONS = setOf("authorized_document_inspect", "authorized_document_read_text",
            "authorized_document_create_text", "authorized_document_create_directory", "authorized_document_update_text",
            "authorized_document_append_text", "authorized_document_rename", "authorized_document_move", "authorized_document_delete")
        private val AUTHORIZED_DOCUMENT_WRITES = AUTHORIZED_DOCUMENT_OPERATIONS -
            setOf("authorized_document_inspect", "authorized_document_read_text")
    }
    @Volatile private var disposed = false
    private val agentTimer = Executors.newSingleThreadScheduledExecutor()
    private val agentCancellation = Executors.newSingleThreadExecutor()
    private val resourceCloser = ThreadPoolExecutor(2, 2, 30L, TimeUnit.SECONDS,
        ArrayBlockingQueue<Runnable>(16), { task -> Thread(task, "Yichen-device-close").apply { isDaemon = true } },
        ThreadPoolExecutor.AbortPolicy()).apply { allowCoreThreadTimeOut(true) }
    private val pendingCancellation = LinkedHashSet<CancellationSignal>()
    private var cancellationScheduled = false
    private data class RunKey(val session: String, val runId: String)
    private class AgentOperation(val key: RunKey, @Volatile var epoch: Long, val deadline: Long) {
        val cancelled = AtomicBoolean(false)
        val closeOnCancel = AtomicReference<(() -> Unit)?>(null)
    }
    private val agentSignals = LinkedHashMap<CancellationSignal, AgentOperation>()
    private val cancelledRuns = LinkedHashMap<RunKey, Long>()
    private var agentSession = ""
    private var agentEpoch = 0L
    private data class AgentGrantScope(val images: Boolean, val selected: Boolean, val trees: Set<Uri>, val writableTrees: Set<Uri>,
        val allFiles: Boolean, val sharedRoots: Set<MobileSharedFiles.Root>)
    private var agentGrants: AgentGrantScope? = null
    private data class PrivateUploadScope(val root: File, val session: String, val generation: Long)
    @Volatile private var privateUploadScope: PrivateUploadScope? = null
    private data class AgentUpload(val binding: PrivateUploadScope, val source: MobileUploadImageDecoder.Source,
        val attachmentId: String, val conversation: Boolean)
    private data class SharedResource(val root: MobileSharedFiles.Root, val file: File)
    private data class AgentResource(val session: String, val run: String, val uri: Uri,
        val tree: Uri?, val name: String, val mime: String, val directory: Boolean,
        val size: Long?, val issuedAt: Long = SystemClock.elapsedRealtime(), val upload: AgentUpload? = null,
        val shared: SharedResource? = null, val safParent: Uri? = null, val safPath: List<String>? = null,
        val selectedFile: MobileLocalFileReferences.Bound? = null)
    private data class AgentPage(val session: String, val run: String, val operation: String,
        val argumentKey: String, val position: Long, val issuedAt: Long = SystemClock.elapsedRealtime())
    private val agentResources = LinkedHashMap<String, AgentResource>()
    private val agentPages = LinkedHashMap<String, AgentPage>()
    private val authorizedDocumentsLock = Any()
    @Volatile private var workspaceBinding: ((String) -> MobileWorkspaceStorage.DirectoryUiBinding?)? = null
    private class AgentReadFailure(val code: String, val uncertain: Boolean = false) : RuntimeException(code)

    internal fun bindWorkspaceBinding(resolver: (String) -> MobileWorkspaceStorage.DirectoryUiBinding?) {
        workspaceBinding = resolver
    }

    fun close() {
        disposed = true
        localFiles.invalidate()
        privateUploadScope = null
        invalidate()
        agentTimer.shutdownNow()
        agentCancellation.shutdown()
        resourceCloser.shutdown()
    }

    fun invalidate() = invalidateReads(null)

    /** Main's actual identity lifecycle only; a tool request cannot choose this root. */
    fun bindPrivateUploadRoot(root: File?, session: String, generation: Long) {
        check(Looper.myLooper() == Looper.getMainLooper())
        val next = if (root != null && session.isNotBlank() && generation > 0) {
            val canonical = root.canonicalFile
            require(canonical.toPath().startsWith(context.filesDir.canonicalFile.toPath()))
            require(authenticated() && identitySession() == session)
            PrivateUploadScope(canonical, session, generation)
        } else null
        if (next != privateUploadScope) {
            privateUploadScope = next
            localFiles.bind(root, session, generation)
            invalidate()
        }
    }

    private fun privateBinding(session: String, generation: Long? = null, expected: PrivateUploadScope? = null): PrivateUploadScope {
        agentIdentity(session)
        val current = privateUploadScope ?: throw AgentReadFailure("private_uploads_unavailable")
        if (current.session != session || generation != null && current.generation != generation ||
            expected != null && current != expected) throw AgentReadFailure("private_upload_scope_changed")
        return current
    }

    fun cancelRun(session: String, runId: String) {
        if (session.isBlank() || runId.isBlank() || runId.length > 256) return
        val key = RunKey(session, runId)
        localFiles.cancelRun(session, runId)
        val signals = synchronized(agentSignals) {
            pruneCancelledRuns()
            cancelledRuns[key] = SystemClock.elapsedRealtime()
            while (cancelledRuns.size > 256) cancelledRuns.remove(cancelledRuns.keys.first())
            agentSignals.filterValues { it.key == key }.also { matching ->
                matching.values.forEach { it.cancelled.set(true) }
            }.keys.toList()
        }
        requestCancellation(signals)
        synchronized(agentResources) {
            agentResources.entries.removeAll { it.value.session == session && it.value.run == runId }
            agentPages.entries.removeAll { it.value.session == session && it.value.run == runId }
        }
    }

    private fun pruneCancelledRuns() {
        val now = SystemClock.elapsedRealtime()
        cancelledRuns.entries.removeAll { now - it.value > AGENT_HANDLE_TTL_MS }
    }

    private fun invalidateReads(except: CancellationSignal?) {
        synchronized(agentResources) {
            agentResources.clear(); agentPages.clear(); agentSession = ""; agentGrants = null; agentEpoch += 1
        }
        val signals = synchronized(agentSignals) { agentSignals.keys.filter { it !== except } }
        requestCancellation(signals)
    }

    private fun requestCancellation(signals: Collection<CancellationSignal>) {
        if (signals.isEmpty()) return
        val operations = synchronized(agentSignals) {
            signals.mapNotNull { agentSignals[it] }.also { values -> values.forEach { it.cancelled.set(true) } }
        }
        // These hooks only enqueue close work. Neither a timer nor an identity/UI callback performs provider I/O.
        operations.forEach { runCatching { it.closeOnCancel.get()?.invoke() } }
        val schedule = synchronized(pendingCancellation) {
            pendingCancellation.addAll(signals)
            if (cancellationScheduled) false else { cancellationScheduled = true; true }
        }
        if (!schedule) return
        try {
            // Provider cancellation can block independently of closing an already returned pipe.
            agentCancellation.execute {
                while (true) {
                    val batch = synchronized(pendingCancellation) {
                        if (pendingCancellation.isEmpty()) { cancellationScheduled = false; null }
                        else pendingCancellation.toList().also { pendingCancellation.clear() }
                    } ?: break
                    batch.forEach { runCatching { it.cancel() } }
                }
            }
        } catch (_: java.util.concurrent.RejectedExecutionException) {
            synchronized(pendingCancellation) { pendingCancellation.clear(); cancellationScheduled = false }
        }
    }

    private fun enqueueResourceClose(action: () -> Unit) {
        try { resourceCloser.execute { runCatching(action) } }
        catch (_: java.util.concurrent.RejectedExecutionException) {
            // The local cancellation fence remains closed; never fake physical completion or close on the caller.
        }
    }

    private fun installCancellationCloser(signal: CancellationSignal, close: () -> Unit) {
        val cancelled = synchronized(agentSignals) {
            val operation = agentSignals[signal] ?: throw AgentReadFailure("read_scope_changed")
            operation.closeOnCancel.set(close)
            operation.cancelled.get() || SystemClock.elapsedRealtime() >= operation.deadline
        }
        if (cancelled) close()
    }

    private fun clearCancellationCloser(signal: CancellationSignal, close: () -> Unit) {
        synchronized(agentSignals) { agentSignals[signal]?.closeOnCancel?.compareAndSet(close, null) }
    }

    private fun agentCancellationValid(signal: CancellationSignal): AgentOperation {
        signal.throwIfCanceled()
        val operation = synchronized(agentSignals) { agentSignals[signal] }
            ?: throw AgentReadFailure("read_scope_changed")
        if (operation.cancelled.get() || SystemClock.elapsedRealtime() >= operation.deadline) {
            requestCancellation(listOf(signal))
            throw android.os.OperationCanceledException()
        }
        return operation
    }

    /** Called only through the task-bound original executor. No business permission is minted here. */
    fun agentReadJson(expectedSession: String, runId: String, operation: String, argumentsJson: String): String =
        agentRead(expectedSession, runId, operation, argumentsJson)

    fun agentUploadedImagesJson(expectedSession: String, runId: String, generation: Long, uploads: String, arguments: String): String =
        agentRead(expectedSession, runId, "uploaded_images_list", arguments, uploads, generation)

    /** Host-only finite media decode: existing Run-issued SAF reference, no raw URI or new grant. */
    internal fun openAgentMediaDescriptor(session: String, run: String, reference: String,
        cancellation: CancellationSignal?): android.os.ParcelFileDescriptor {
        agentIdentity(session)
        cancellation?.throwIfCanceled()
        val resource = agentResource(session, run, reference)
        if (resource.tree == null && resource.selectedFile == null || resource.directory || resource.upload != null || resource.shared != null ||
            !(resource.mime.startsWith("audio/") || resource.mime.startsWith("video/") || resource.mime == "application/octet-stream"))
            throw AgentReadFailure("resource_not_media")
        val selected = resource.selectedFile
        if (selected == null) agentSafAllowed(requireNotNull(resource.tree), resource.uri)
        val descriptor = if (selected != null) localFiles.open(selected.source, session, selected.scope.generation, cancellation)
            else context.contentResolver.openFileDescriptor(resource.uri, "r", cancellation)
            ?: throw AgentReadFailure("resource_unavailable")
        try {
            agentIdentity(session)
            cancellation?.throwIfCanceled()
            if (selected != null) {
                privateBinding(session, selected.scope.generation)
                localFiles.bound(session, selected.scope.generation, run, reference)
            } else agentSafAllowed(requireNotNull(resource.tree), resource.uri)
            return descriptor
        } catch (error: Exception) { descriptor.close(); throw error }
    }

    private fun agentRead(expectedSession: String, runId: String, operation: String, argumentsJson: String,
        uploads: String? = null, generation: Long? = null): String {
        val signal = CancellationSignal()
        var timeout: java.util.concurrent.ScheduledFuture<*>? = null
        var createdFile = false
        return try {
            agentIdentity(expectedSession)
            val maxArguments = if (operation == "external_create_text" || operation in AUTHORIZED_DOCUMENT_OPERATIONS) 400 * 1024 else 2048
            if (runId.isBlank() || runId.length > 256 || argumentsJson.toByteArray(Charsets.UTF_8).size > maxArguments)
                throw AgentReadFailure("arguments_invalid")
            if (Looper.myLooper() == Looper.getMainLooper()) throw AgentReadFailure("arguments_invalid")
            val arguments = JSONObject(argumentsJson)
            val enteringEpoch = synchronized(agentResources) { agentEpoch }
            val active = AgentOperation(RunKey(expectedSession, runId), enteringEpoch,
                SystemClock.elapsedRealtime() + AGENT_TIMEOUT_MS)
            synchronized(agentSignals) {
                pruneCancelledRuns()
                if (cancelledRuns.containsKey(active.key) || agentSignals.values.any { it.key == active.key && it.cancelled.get() })
                    throw AgentReadFailure("run_cancelled")
                agentSignals[signal] = active
            }
            timeout = agentTimer.schedule({ requestCancellation(listOf(signal)) }, AGENT_TIMEOUT_MS, TimeUnit.MILLISECONDS)
            val grants = agentGrantScope()
            agentCancellationValid(signal)
            synchronized(agentResources) {
                if (agentEpoch != enteringEpoch) throw AgentReadFailure("read_scope_changed")
            }
            val changed = synchronized(agentResources) { agentSession != expectedSession || agentGrants != grants }
            if (changed) invalidateReads(signal)
            val epoch = synchronized(agentResources) {
                if (disposed) throw AgentReadFailure("identity_session_changed")
                if (agentEpoch != enteringEpoch + (if (changed) 1L else 0L)) throw AgentReadFailure("read_scope_changed")
                agentSession = expectedSession; agentGrants = grants
                val now = SystemClock.elapsedRealtime()
                agentResources.entries.removeAll { now - it.value.issuedAt > AGENT_HANDLE_TTL_MS }
                agentPages.entries.removeAll { now - it.value.issuedAt > AGENT_HANDLE_TTL_MS }
                agentEpoch
            }
            synchronized(agentSignals) { active.epoch = epoch }
            agentActive(expectedSession, signal)
            val output = when (operation) {
                "images_list" -> agentImages(expectedSession, runId, arguments, signal)
                "uploaded_images_list" -> agentUploadedImages(expectedSession, runId, generation, uploads, arguments, signal)
                "directories_list" -> agentDirectories(expectedSession, runId, arguments, signal)
                "directory_browse" -> agentDirectory(expectedSession, runId, arguments, signal)
                "image_read" -> agentImage(expectedSession, runId, arguments, signal)
                "document_read_text" -> agentText(expectedSession, runId, arguments, signal)
                "external_create_text" -> agentCreateText(expectedSession, runId, arguments, signal).also { createdFile = true }
                else -> if (operation in AUTHORIZED_DOCUMENT_OPERATIONS)
                    agentAuthorizedDocuments(expectedSession, runId, operation, arguments, signal)
                        .also { if (operation in AUTHORIZED_DOCUMENT_WRITES) createdFile = true }
                    else throw AgentReadFailure("operation_unsupported")
            }
            agentIdentity(expectedSession)
            if (agentGrantScope() != grants) {
                invalidate()
                throw AgentReadFailure("system_permission_changed")
            }
            agentActive(expectedSession, signal)
            JSONObject().put("status", "succeeded").put("output", output).toString()
        } catch (error: Exception) {
            if (error is SecurityException || error is AgentReadFailure && error.code in setOf(
                    "system_permission_denied", "system_permission_changed", "resource_outside_tree")) invalidate()
            val code = when (error) {
                is AgentReadFailure -> error.code
                is AuthorizedDocumentFailure -> error.code
                is MobileUploadImageDecoder.Failure -> error.code
                is MobileSharedFiles.Failure -> error.code
                is SecurityException -> "system_permission_denied"
                is android.os.OperationCanceledException -> "cancelled_or_timed_out"
                is java.nio.charset.CharacterCodingException -> "utf8_invalid"
                is org.json.JSONException -> "arguments_invalid"
                else -> "native_read_unavailable"
            }
            MobileDiagnosticLog.record("device.read_failed", "operation=$operation code=$code error=${error.javaClass.simpleName}")
            JSONObject().put("status", if (createdFile || error is AgentReadFailure && error.uncertain ||
                error is AuthorizedDocumentFailure && error.uncertain) "uncertain" else "failed")
                .put("error_code", code).also {
                    if (error is AuthorizedDocumentFailure && error.recoveryNames.isNotEmpty())
                        it.put("recovery_names", JSONArray(error.recoveryNames))
                }.toString()
        } finally {
            timeout?.cancel(false)
            synchronized(agentSignals) { agentSignals.remove(signal) }
        }
    }

    private fun agentIdentity(session: String) {
        val current = try { if (disposed || !authenticated()) "" else identitySession() } catch (_: Exception) { "" }
        if (current.isBlank() || session.isBlank() || session != current) {
            val stale = synchronized(agentResources) { agentSession.isNotEmpty() && agentSession != current }
            if (stale) invalidate()
            throw AgentReadFailure("identity_session_changed")
        }
    }

    private fun agentActive(session: String, signal: CancellationSignal) {
        agentCancellationValid(signal)
        agentIdentity(session)
        agentEpochValid(session, signal)
    }

    private fun agentEpochValid(session: String, signal: CancellationSignal) {
        val epoch = agentCancellationValid(signal).epoch
        synchronized(agentResources) {
            if (agentSession != session || agentEpoch != epoch)
                throw AgentReadFailure("read_scope_changed")
        }
    }

    private fun agentArguments(arguments: JSONObject, required: Set<String>, optional: Set<String> = emptySet()) {
        val keys = arguments.keys().asSequence().toSet()
        if (!keys.containsAll(required) || (keys - required - optional).isNotEmpty())
            throw AgentReadFailure("arguments_invalid")
    }

    private fun agentString(arguments: JSONObject, key: String): String {
        val value = arguments.opt(key)
        if (value !is String || value.isBlank() || value.length > 256 || value.any { it.code < 32 })
            throw AgentReadFailure("arguments_invalid")
        return value
    }

    private fun agentLimit(arguments: JSONObject): Int {
        val value = arguments.opt("limit") ?: 20
        if (value !is Int || value !in 1..PAGE_SIZE) throw AgentReadFailure("arguments_invalid")
        return value
    }

    private fun agentPosition(session: String, run: String, operation: String, key: String,
        arguments: JSONObject): Long? {
        if (!arguments.has("cursor") || arguments.isNull("cursor")) return null
        val token = agentString(arguments, "cursor")
        val page = synchronized(agentResources) { agentPages[token] }
        if (page == null || page.session != session || page.run != run || page.operation != operation || page.argumentKey != key)
            throw AgentReadFailure("cursor_binding_invalid")
        return page.position
    }

    private fun agentNext(session: String, run: String, operation: String, key: String, position: Long,
        signal: CancellationSignal): String {
        val token = "android-page-" + UUID.randomUUID().toString().replace("-", "")
        synchronized(agentResources) {
            agentEpochValid(session, signal)
            while (agentPages.size >= 128) agentPages.remove(agentPages.keys.first())
            agentPages[token] = AgentPage(session, run, operation, key, position)
        }
        return token
    }

    private fun agentEntry(resource: AgentResource, signal: CancellationSignal): JSONObject {
        val token = "android-resource-" + UUID.randomUUID().toString().replace("-", "")
        synchronized(agentResources) {
            agentEpochValid(resource.session, signal)
            while (agentResources.size >= 512) agentResources.remove(agentResources.keys.first())
            agentResources[token] = resource
        }
        return JSONObject().put("resource_ref", token).put("display_name", resource.name)
            .put("kind", if (resource.directory) "directory" else if (resource.mime.startsWith("image/")) "image" else "file")
            .put("mime_type", resource.mime).put("size_bytes", resource.size ?: JSONObject.NULL)
    }

    private fun agentResource(session: String, run: String, token: String): AgentResource {
        val resource = synchronized(agentResources) { agentResources[token] } ?: run {
            if (!localFiles.hasBound(token)) throw AgentReadFailure("resource_binding_invalid")
            val scope = privateBinding(session)
            val selected = localFiles.bound(session, scope.generation, run, token) ?: throw AgentReadFailure("resource_binding_invalid")
            val path = localFiles.treePath(selected.source)
            AgentResource(session, run, path?.document ?: selected.source.uri, path?.tree, selected.source.name,
                selected.source.mime, false, selected.source.size, selected.issuedAt, safParent = path?.parent,
                safPath = path?.names, selectedFile = selected)
        }
        if (resource == null || resource.session != session || resource.run != run
            || SystemClock.elapsedRealtime() - resource.issuedAt > AGENT_HANDLE_TTL_MS)
            throw AgentReadFailure("resource_binding_invalid")
        return resource
    }

    private fun agentUploadedImages(session: String, run: String, generation: Long?, uploads: String?,
        arguments: JSONObject, signal: CancellationSignal): JSONObject {
        agentArguments(arguments, emptySet(), setOf("limit", "cursor", "name_contains", "conversation_uploads"))
        val conversation = arguments.opt("conversation_uploads") ?: false
        if (conversation !is Boolean || conversation && (arguments.has("cursor") || arguments.has("name_contains")))
            throw AgentReadFailure("arguments_invalid")
        if (generation == null || uploads == null || uploads.toByteArray(Charsets.UTF_8).size > 64 * 1024)
            throw AgentReadFailure("private_upload_binding_invalid")
        val binding = privateBinding(session, generation)
        val values = JSONArray(uploads)
        val limit = agentLimit(arguments)
        if (values.length() > 64 || conversation && values.length() > limit)
            throw AgentReadFailure("private_upload_budget_exceeded")
        val seen = HashSet<String>()
        val resources = (0 until values.length()).map { index ->
            agentActive(session, signal)
            val value = values.getJSONObject(index)
            agentArguments(value, setOf("attachment_id", "path", "filename", "mime_type", "size_bytes", "sha256"))
            val id = value.opt("attachment_id") as? String ?: throw AgentReadFailure("private_upload_binding_invalid")
            val path = value.opt("path") as? String ?: throw AgentReadFailure("private_upload_binding_invalid")
            val name = value.opt("filename") as? String ?: throw AgentReadFailure("private_upload_binding_invalid")
            val mime = value.opt("mime_type") as? String ?: throw AgentReadFailure("private_upload_binding_invalid")
            val sha = value.opt("sha256") as? String ?: throw AgentReadFailure("private_upload_binding_invalid")
            val size = value.opt("size_bytes")
            val basename = path.removePrefix("uploads/")
            val previewMime = if (conversation) ChatMediaMime.preview(mime, name).let {
                if (ChatMediaMime.generic(it)) ChatMediaMime.preview(mime, basename) else it
            } else mime
            if (!id.matches(Regex("att_[0-9a-f]{32}")) || !seen.add(id) ||
                !path.matches(Regex("uploads/${id.removePrefix("att_")}\\.[a-z0-9]{1,10}")) ||
                name.toByteArray(Charsets.UTF_8).size > 96 || name.any { it.code < 32 } ||
                mime.toByteArray(Charsets.UTF_8).size > 64 || !previewMime.startsWith("image/") ||
                size !is Int && size !is Long || !sha.matches(Regex("[0-9a-f]{64}")))
                throw AgentReadFailure("private_upload_binding_invalid")
            val bytes = (size as Number).toLong()
            val maxBytes = if (conversation) UserAttachmentProjection.MAX_BYTES else MobileUploadImageDecoder.MAX_SOURCE_BYTES
            if (bytes !in 0..maxBytes) throw AgentReadFailure("private_upload_budget_exceeded")
            AgentResource(session, run, Uri.EMPTY, null, name.ifBlank { "image" }, previewMime, false, bytes,
                upload = AgentUpload(binding, MobileUploadImageDecoder.Source(basename, bytes, sha), id, conversation))
        }
        val nameContains = if (arguments.has("name_contains")) arguments.opt("name_contains") as? String
            ?: throw AgentReadFailure("arguments_invalid") else ""
        if (nameContains.length > 120) throw AgentReadFailure("arguments_invalid")
        val rows = resources.filter { it.name.contains(nameContains, ignoreCase = true) }
        val key = agentHash(uploads.toByteArray(Charsets.UTF_8)) + ":" + nameContains
        val offset = (agentPosition(session, run, "uploaded_images_list", key, arguments) ?: 0).toInt()
        if (offset !in 0..rows.size) throw AgentReadFailure("cursor_binding_invalid")
        val selected = rows.drop(offset).take(limit)
        privateBinding(session, generation, binding)
        val more = offset + selected.size < rows.size
        return JSONObject().put("entries", JSONArray().also { array ->
            selected.forEach { resource ->
                val entry = agentEntry(resource, signal)
                if (conversation) entry.put("attachment_id", requireNotNull(resource.upload).attachmentId)
                array.put(entry)
            }
        })
            .put("next_cursor", if (more) agentNext(session, run, "uploaded_images_list", key, (offset + limit).toLong(), signal) else JSONObject.NULL)
            .put("truncated", more).put("system_scope", if (conversation) "conversation_uploads" else "task_uploads")
    }

    private fun agentMediaScope(): String = when {
        granted(Manifest.permission.READ_MEDIA_IMAGES) -> "all_images"
        granted(Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED) -> "selected_images"
        else -> throw AgentReadFailure("system_permission_denied")
    }

    private fun agentMediaVisible(ids: List<Long>, signal: CancellationSignal) {
        agentMediaScope()
        if (ids.isEmpty()) return
        val args = Bundle().apply {
            putString(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION,
                "${MediaStore.Images.Media._ID} IN (${ids.joinToString(",") { "?" }})")
            putStringArray(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS, ids.map { it.toString() }.toTypedArray())
            putInt(android.content.ContentResolver.QUERY_ARG_LIMIT, PAGE_SIZE + 1)
        }
        val visible = HashSet<Long>()
        context.contentResolver.query(MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
            arrayOf(MediaStore.Images.Media._ID), args, signal)?.use { cursor ->
            while (visible.size <= PAGE_SIZE && cursor.moveToNext()) { agentCancellationValid(signal); visible.add(cursor.getLong(0)) }
        } ?: throw AgentReadFailure("provider_unavailable")
        if (!visible.containsAll(ids)) throw AgentReadFailure("system_permission_denied")
    }

    private fun agentImages(session: String, run: String, arguments: JSONObject, signal: CancellationSignal): JSONObject {
        agentArguments(arguments, emptySet(), setOf("limit", "cursor", "name_contains"))
        val limit = agentLimit(arguments)
        val query = if (arguments.has("name_contains")) arguments.opt("name_contains") else ""
        if (query !is String || query.length > 120 || query.any { it.code < 32 }) throw AgentReadFailure("arguments_invalid")
        val before = agentPosition(session, run, "images_list", query, arguments)
        val scope = agentMediaScope()
        val selection = ArrayList<String>()
        val values = ArrayList<String>()
        if (before != null) { selection.add("${MediaStore.Images.Media._ID} < ?"); values.add(before.toString()) }
        if (query.isNotEmpty()) {
            selection.add("${MediaStore.Images.Media.DISPLAY_NAME} LIKE ? ESCAPE '\\'")
            values.add("%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        }
        val args = Bundle().apply {
            putString(android.content.ContentResolver.QUERY_ARG_SQL_SORT_ORDER, "${MediaStore.Images.Media._ID} DESC")
            putInt(android.content.ContentResolver.QUERY_ARG_LIMIT, limit + 1)
            if (selection.isNotEmpty()) {
                putString(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION, selection.joinToString(" AND "))
                putStringArray(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS, values.toTypedArray())
            }
        }
        val rows = ArrayList<Pair<Long, AgentResource>>()
        context.contentResolver.query(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, arrayOf(
            MediaStore.Images.Media._ID, MediaStore.Images.Media.DISPLAY_NAME, MediaStore.Images.Media.MIME_TYPE,
            MediaStore.Images.Media.SIZE), args, signal)?.use { cursor ->
            while (rows.size <= limit && cursor.moveToNext()) {
                agentCancellationValid(signal)
                val id = cursor.getLong(0)
                val name = cursor.getString(1) ?: "image"
                val mime = cursor.getString(2) ?: "image/jpeg"
                if (!mime.startsWith("image/")) throw AgentReadFailure("provider_result_invalid")
                rows.add(id to AgentResource(session, run, ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, id),
                    null, agentName(name), mime, false, if (cursor.isNull(3)) null else cursor.getLong(3).coerceAtLeast(0)))
            }
        } ?: throw AgentReadFailure("provider_unavailable")
        agentMediaVisible(rows.take(limit).map { it.first }, signal)
        if (agentMediaScope() != scope) throw AgentReadFailure("system_permission_changed")
        return JSONObject().put("entries", JSONArray().also { array -> rows.take(limit).forEach { array.put(agentEntry(it.second, signal)) } })
            .put("next_cursor", if (rows.size > limit) agentNext(session, run, "images_list", query, rows[limit - 1].first, signal) else JSONObject.NULL)
            .put("truncated", rows.size > limit).put("system_scope", scope)
    }

    private fun agentName(value: String): String {
        if (value.isEmpty() || value.toByteArray(Charsets.UTF_8).size > 512 || value.any { it.code < 32 })
            throw AgentReadFailure("provider_result_invalid")
        return value
    }

    private fun agentSafAllowed(tree: Uri, uri: Uri) {
        try { MobileSafDocuments.requireWithin(context, tree, uri) }
        catch (error: JournalDocumentFailure) { throw AgentReadFailure(error.code) }
    }

    private fun agentDocument(session: String, run: String, tree: Uri, uri: Uri, signal: CancellationSignal): AgentResource {
        agentSafAllowed(tree, uri)
        context.contentResolver.query(uri, arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME,
            DocumentsContract.Document.COLUMN_MIME_TYPE, DocumentsContract.Document.COLUMN_SIZE), Bundle(), signal)?.use { cursor ->
            if (!cursor.moveToFirst()) throw AgentReadFailure("resource_unavailable")
            val mime = cursor.getString(1) ?: "application/octet-stream"
            return AgentResource(session, run, uri, tree, agentName(cursor.getString(0) ?: "document"), mime,
                mime == DocumentsContract.Document.MIME_TYPE_DIR, if (cursor.isNull(2)) null else cursor.getLong(2).coerceAtLeast(0))
        }
        throw AgentReadFailure("provider_unavailable")
    }

    private fun agentDirectories(session: String, run: String, arguments: JSONObject, signal: CancellationSignal): JSONObject {
        agentArguments(arguments, emptySet(), setOf("limit", "cursor"))
        val limit = agentLimit(arguments)
        val offset = (agentPosition(session, run, "directories_list", "", arguments) ?: 0).toInt()
        if (offset !in 0 until AGENT_DIRECTORY_ENTRIES) throw AgentReadFailure("page_budget_exhausted")
        val roots = trees().sortedBy { it.toString() }
        val shared = sharedRoots().sortedBy { it.directory.path }
        val total = roots.size + shared.size
        val rows = (offset until minOf(offset + limit, total)).map { index ->
            if (index < roots.size) {
                val tree = roots[index]
                agentDocument(session, run, tree,
                    DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree)), signal)
                    .copy(safPath = emptyList())
            } else {
                val root = shared[index - roots.size]
                sharedResource(session, run, root, root.directory, signal).copy(name = "共享存储 ${root.directory.name}")
            }
        }
        rows.forEach { if (it.tree != null) agentSafAllowed(it.tree, it.uri) else sharedAllowed(it, signal) }
        val more = offset + rows.size < total
        return JSONObject().put("entries", JSONArray().also { array -> rows.forEach { array.put(agentEntry(it, signal)) } })
            .put("next_cursor", if (more && offset + limit < AGENT_DIRECTORY_ENTRIES)
                agentNext(session, run, "directories_list", "", (offset + limit).toLong(), signal) else JSONObject.NULL)
            .put("truncated", more)
    }

    private fun agentDirectory(session: String, run: String, arguments: JSONObject, signal: CancellationSignal): JSONObject {
        agentArguments(arguments, setOf("resource_ref"), setOf("limit", "cursor"))
        val token = agentString(arguments, "resource_ref")
        val directory = agentResource(session, run, token)
        if (directory.shared != null) return agentSharedDirectory(directory, token, arguments, signal)
        if (!directory.directory || directory.tree == null) throw AgentReadFailure("resource_not_directory")
        val limit = agentLimit(arguments)
        val offset = (agentPosition(session, run, "directory_browse", token, arguments) ?: 0).toInt()
        if (offset < 0 || offset + limit > AGENT_DIRECTORY_ENTRIES) throw AgentReadFailure("page_budget_exhausted")
        agentSafAllowed(directory.tree, directory.uri)
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(directory.tree, DocumentsContract.getDocumentId(directory.uri))
        val rows = ArrayList<AgentResource>()
        // Some SAF providers ignore paging args. Client work remains capped at 1000 entries.
        val args = Bundle().apply { putInt(android.content.ContentResolver.QUERY_ARG_LIMIT, offset + limit + 1) }
        context.contentResolver.query(children, arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID,
            DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE,
            DocumentsContract.Document.COLUMN_SIZE), args, signal)?.use { cursor ->
            if (offset > 0) cursor.moveToPosition(offset - 1)
            while (rows.size <= limit && cursor.moveToNext()) {
                agentCancellationValid(signal)
                val uri = DocumentsContract.buildDocumentUriUsingTree(directory.tree, cursor.getString(0))
                agentSafAllowed(directory.tree, uri)
                val mime = cursor.getString(2) ?: "application/octet-stream"
                rows.add(AgentResource(session, run, uri, directory.tree, agentName(cursor.getString(1) ?: "document"), mime,
                    mime == DocumentsContract.Document.MIME_TYPE_DIR, if (cursor.isNull(3)) null else cursor.getLong(3).coerceAtLeast(0),
                    safParent = directory.uri, safPath = directory.safPath?.plus(agentName(cursor.getString(1) ?: "document"))))
            }
        } ?: throw AgentReadFailure("provider_unavailable")
        agentSafAllowed(directory.tree, directory.uri)
        val more = rows.size > limit
        return JSONObject().put("entries", JSONArray().also { array -> rows.take(limit).forEach { array.put(agentEntry(it, signal)) } })
            .put("next_cursor", if (more && offset + limit < AGENT_DIRECTORY_ENTRIES)
                agentNext(session, run, "directory_browse", token, (offset + limit).toLong(), signal) else JSONObject.NULL)
            .put("truncated", more)
    }

    private fun agentAuthorizedDocuments(session: String, run: String, operation: String,
        arguments: JSONObject, signal: CancellationSignal): JSONObject = synchronized(authorizedDocumentsLock) {
        val action = operation.removePrefix("authorized_document_")
        val required = when (action) {
            "inspect" -> setOf("resource_ref")
            "read_text" -> setOf("resource_ref")
            "create_text" -> setOf("resource_ref", "filename", "text")
            "create_directory" -> setOf("resource_ref", "name")
            "update_text", "append_text" -> setOf("resource_ref", "text", "expected_revision")
            "rename" -> setOf("resource_ref", "name", "expected_revision")
            "move" -> setOf("resource_ref", "destination_ref", "expected_revision")
            "delete" -> setOf("resource_ref", "expected_revision")
            else -> throw AuthorizedDocumentFailure("operation_unsupported")
        }
        agentArguments(arguments, required,
            if (action == "read_text") setOf("offset", "max_chars", "expected_revision") else emptySet())
        val source = agentResource(session, run, agentString(arguments, "resource_ref"))
        val tree = source.tree ?: throw AuthorizedDocumentFailure(
            if (source.selectedFile != null) "file_permission_required" else "saf_resource_required")
        if (source.shared != null || source.upload != null || source.safPath == null)
            throw AuthorizedDocumentFailure("saf_resource_required")
        if (operation in AUTHORIZED_DOCUMENT_WRITES) {
            try { MobileSafDocuments.requireTree(context, tree, write = true) }
            catch (error: JournalDocumentFailure) { throw AuthorizedDocumentFailure(error.code) }
        }
        val resolve = workspaceBinding ?: throw AuthorizedDocumentFailure("workspace_protection_unavailable")
        val workBinding = resolve(session) ?: throw AuthorizedDocumentFailure("workspace_protection_unavailable")
        fun active() {
            agentActive(session, signal)
            if (resolve(session) != workBinding) throw AuthorizedDocumentFailure("workspace_protection_changed")
        }
        val managed = authorizedManagedRoots(workBinding, signal, ::active)
        val provider = MobileSafAuthorizedDocuments(context, tree, signal, ::active,
            { closer -> installCancellationCloser(signal, closer) },
            { closer -> clearCancellationCloser(signal, closer) }, { work -> enqueueResourceClose(work) }, managed)
        val root = provider.describeUri(DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree)))
        fun target(resource: AgentResource, includeManagedAncestors: Boolean = false): MobileAuthorizedDocuments.Target {
            if (resource.tree == null || !MobileSafDocuments.sameTree(tree, resource.tree) ||
                resource.shared != null || resource.upload != null || resource.safPath == null)
                throw AuthorizedDocumentFailure("cross_tree_or_non_saf_resource")
            MobileAuthorizedDocuments.validPath(resource.safPath, recoveryRead = action in setOf("inspect", "read_text"))
            var current = root
            var parent: AuthorizedDocumentProvider.Node? = null
            for (part in resource.safPath) {
                if (!current.directory) throw AuthorizedDocumentFailure("document_source_changed")
                val matches = provider.children(current).filter { it.name.equals(part, true) }
                if (matches.size != 1 || matches[0].name != part) throw AuthorizedDocumentFailure("document_source_changed")
                parent = current
                current = matches[0]
            }
            if (current.key != resource.uri.toString() || current.name != resource.name ||
                current.directory != resource.directory || parent?.key != resource.safParent?.toString())
                throw AuthorizedDocumentFailure("document_source_changed")
            provider.requireOutsideManaged(Uri.parse(current.key), includeAncestors = includeManagedAncestors)
            return MobileAuthorizedDocuments.Target(current, parent, resource.safPath)
        }
        fun string(name: String) = (arguments.opt(name) as? String)
            ?: throw AuthorizedDocumentFailure("arguments_invalid")
        fun integer(name: String, fallback: Int): Int = if (!arguments.has(name)) fallback else
            (arguments.opt(name) as? Int) ?: throw AuthorizedDocumentFailure("arguments_invalid")
        val manager = MobileAuthorizedDocuments(provider, "$session\u0000$run\u0000$tree")
        val current = target(source, includeManagedAncestors = action in setOf("rename", "move", "delete"))
        val result = when (action) {
            "inspect" -> manager.inspect(current)
            "read_text" -> manager.readText(current, integer("offset", 0), integer("max_chars", 16000),
                if (arguments.has("expected_revision")) string("expected_revision") else null)
            "create_text" -> manager.create(current, string("filename"), string("text"), false)
            "create_directory" -> manager.create(current, string("name"), null, true)
            "update_text", "append_text" -> manager.saveText(current, string("text"), string("expected_revision"), action == "append_text")
            "rename" -> manager.rename(current, string("name"), string("expected_revision"))
            "move" -> manager.move(current,
                target(agentResource(session, run, agentString(arguments, "destination_ref"))), string("expected_revision"))
            "delete" -> manager.delete(current, string("expected_revision"))
            else -> throw AuthorizedDocumentFailure("operation_unsupported")
        }
        result.node?.let { node ->
            val issued = agentEntry(AgentResource(session, run, Uri.parse(node.key), tree, node.name, node.mime,
                node.directory, node.size, safParent = result.parent?.let { Uri.parse(it.key) }, safPath = result.path), signal)
            result.data.put("resource_ref", issued.getString("resource_ref"))
        }
        val binding = java.security.MessageDigest.getInstance("SHA-256")
            .digest("$session\u0000$tree".toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it.toInt() and 255) }.take(32)
        result.data.put("operation", operation).put("authorized_root", root.name).put("root_binding", binding)
            .put("relative_path", (result.path ?: current.path).joinToString("/"))
    }

    private fun authorizedManagedRoots(binding: MobileWorkspaceStorage.DirectoryUiBinding, signal: CancellationSignal,
        active: () -> Unit): List<String> {
        // A loaded explicit no-choice is different from an unreadable existing binding.
        val workTree = binding.tree ?: return emptyList()
        try {
            active()
            MobileSafDocuments.requireTree(context, workTree)
            val root = DocumentsContract.buildDocumentUriUsingTree(workTree, DocumentsContract.getTreeDocumentId(workTree))
            fun child(parent: Uri, name: String): Uri? {
                active(); MobileSafDocuments.requireWithin(context, workTree, parent)
                val children = DocumentsContract.buildChildDocumentsUriUsingTree(workTree, DocumentsContract.getDocumentId(parent))
                val matches = ArrayList<Uri>()
                context.contentResolver.query(children, arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                    DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE), Bundle(), signal)?.use { cursor ->
                    MobileSafDocuments.requireCompleteQuery(cursor)
                    var inspected = 0
                    while (cursor.moveToNext()) {
                        active()
                        if (++inspected > AGENT_DIRECTORY_ENTRIES) throw AuthorizedDocumentFailure("workspace_protection_unavailable")
                        val actualName = cursor.getString(1) ?: throw AuthorizedDocumentFailure("workspace_protection_unavailable")
                        if (actualName.equals(name, true)) {
                            if (actualName != name || cursor.getString(2) != DocumentsContract.Document.MIME_TYPE_DIR)
                                throw AuthorizedDocumentFailure("workspace_protection_unavailable")
                            val found = DocumentsContract.buildDocumentUriUsingTree(workTree, cursor.getString(0))
                            MobileSafDocuments.requireWithin(context, workTree, found)
                            matches.add(found)
                        }
                    }
                } ?: throw AuthorizedDocumentFailure("workspace_protection_unavailable")
                if (matches.size > 1) throw AuthorizedDocumentFailure("workspace_protection_unavailable")
                return matches.singleOrNull()
            }
            val data = child(root, "beichendata") ?: throw AuthorizedDocumentFailure("workspace_protection_unavailable")
            val journal = child(data, "日志") ?: throw AuthorizedDocumentFailure("workspace_protection_unavailable")
            val roots = listOfNotNull(journal, child(data, "memes"), child(data, "framework"))
            active()
            return roots.map(Uri::toString)
        } catch (error: AuthorizedDocumentFailure) { throw error }
        catch (_: Exception) { throw AuthorizedDocumentFailure("workspace_protection_unavailable") }
    }

    private fun agentReadable(resource: AgentResource, signal: CancellationSignal) {
        if (resource.directory) throw AgentReadFailure("resource_not_file")
        if (resource.upload != null) {
            agentActive(resource.session, signal)
            privateBinding(resource.session, expected = resource.upload.binding)
            return
        }
        if (resource.shared != null) { sharedAllowed(resource, signal); return }
        if (resource.selectedFile != null) {
            val selected = resource.selectedFile
            agentActive(resource.session, signal)
            privateBinding(resource.session, selected.scope.generation)
            localFiles.open(selected.source, resource.session, selected.scope.generation, signal).use { }
            if (resource.tree != null) agentSafAllowed(resource.tree, resource.uri)
            return
        }
        if (resource.tree != null) agentSafAllowed(resource.tree, resource.uri)
        else agentMediaVisible(listOf(ContentUris.parseId(resource.uri)), signal)
    }

    private fun agentCreateText(session: String, run: String, arguments: JSONObject, signal: CancellationSignal): JSONObject {
        agentArguments(arguments, setOf("resource_ref", "filename", "text"))
        val directory = agentResource(session, run, agentString(arguments, "resource_ref"))
        if (directory.shared != null) return agentCreateSharedText(directory, arguments, signal)
        val tree = directory.tree ?: throw AgentReadFailure("resource_not_directory")
        if (!directory.directory) throw AgentReadFailure("resource_not_directory")
        val name = agentString(arguments, "filename")
        val text = arguments.opt("text") as? String ?: throw AgentReadFailure("arguments_invalid")
        val bytes = text.toByteArray(Charsets.UTF_8)
        if (name.isBlank() || name in setOf(".", "..") || name.length > 120 ||
            !name.endsWith(".txt", ignoreCase = true) ||
            name.any { it.code < 32 || it == '/' || it == '\\' } || bytes.size > AGENT_TEXT_BYTES)
            throw AgentReadFailure("arguments_invalid")
        fun writable() {
            agentActive(session, signal)
            agentSafAllowed(tree, directory.uri)
            if (context.contentResolver.persistedUriPermissions.none { it.uri == tree && it.isReadPermission && it.isWritePermission })
                throw AgentReadFailure("system_write_permission_denied")
            agentActive(session, signal)
        }
        writable()
        val oldIds = HashSet<String>()
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getDocumentId(directory.uri))
        context.contentResolver.query(children, arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID,
            DocumentsContract.Document.COLUMN_DISPLAY_NAME), Bundle(), signal)?.use { cursor ->
            while (cursor.moveToNext()) {
                agentCancellationValid(signal)
                if (oldIds.size >= AGENT_DIRECTORY_ENTRIES) throw AgentReadFailure("directory_budget_exhausted")
                if ((cursor.getString(1) ?: "").equals(name, ignoreCase = true)) throw AgentReadFailure("file_already_exists")
                oldIds.add(cursor.getString(0))
            }
        } ?: throw AgentReadFailure("provider_unavailable")
        writable()
        // Android's createDocument allocates a new object. Never open a caller URI for writing.
        try {
            val created = DocumentsContract.createDocument(context.contentResolver, directory.uri, "text/plain", name)
                ?: throw AgentReadFailure("file_creation_unknown", true)
            val id = DocumentsContract.getDocumentId(created)
            if (id in oldIds) throw AgentReadFailure("provider_returned_existing_document", true)
            val resource = agentDocument(session, run, tree, created, signal)
                .copy(safParent = directory.uri, safPath = directory.safPath?.plus(name))
            if (resource.name != name || resource.directory || resource.size != 0L)
                throw AgentReadFailure("new_document_not_empty_or_renamed", true)
            writable()
            val descriptor = context.contentResolver.openFileDescriptor(created, "w", signal)
                ?: throw AgentReadFailure("new_document_open_failed", true)
            val currentDescriptor = AtomicReference<ParcelFileDescriptor?>(descriptor)
            val closeScheduled = AtomicBoolean(false)
            val cancelClose: () -> Unit = {
                if (closeScheduled.compareAndSet(false, true)) enqueueResourceClose {
                    currentDescriptor.getAndSet(null)?.closeWithError("Yichen operation cancelled")
                }
            }
            try {
                installCancellationCloser(signal, cancelClose)
                ParcelFileDescriptor.AutoCloseOutputStream(descriptor).use { output ->
                    var position = 0
                    while (position < bytes.size) {
                        writable()
                        val count = minOf(4096, bytes.size - position)
                        output.write(bytes, position, count)
                        position += count
                    }
                    writable(); output.flush()
                }
            } finally {
                clearCancellationCloser(signal, cancelClose)
                currentDescriptor.set(null)
                runCatching { descriptor.close() }
            }
            writable()
            val entry = agentEntry(resource.copy(size = bytes.size.toLong()), signal)
            return JSONObject().put("operation", "external_create_text").put("created", true)
                .put("resource_ref", entry.getString("resource_ref")).put("display_name", name)
                .put("mime_type", "text/plain").put("size_bytes", bytes.size)
        } catch (error: Exception) {
            // Once createDocument was called, preserve an unknown/partial effect. Never delete or retry it.
            throw AgentReadFailure(if (error is AgentReadFailure) error.code else "file_creation_unknown", true)
        }
    }

    private fun agentImage(session: String, run: String, arguments: JSONObject, signal: CancellationSignal): JSONObject {
        agentArguments(arguments, setOf("resource_ref"))
        val token = agentString(arguments, "resource_ref")
        val resource = agentResource(session, run, token)
        if (!resource.mime.startsWith("image/")) throw AgentReadFailure("resource_not_image")
        agentReadable(resource, signal)
        val upload = resource.upload
        if (upload != null) {
            if (upload.conversation && upload.source.size !in 1..MobileUploadImageDecoder.MAX_SOURCE_BYTES)
                throw AgentReadFailure("private_image_budget_exceeded")
            return try {
                MobileUploadImageDecoder.read(upload.binding.root, upload.source,
                    checkpoint = { agentReadable(resource, signal) },
                    render = { bitmap -> agentImageOutput(resource, token, bitmap, signal).also {
                        if (upload.conversation) it.put("attachment_id", upload.attachmentId)
                    } })
            } catch (error: ErrnoException) {
                if (upload.conversation && error.errno == OsConstants.ENOENT)
                    throw AgentReadFailure("private_upload_source_missing")
                throw error
            }
        }
        if (resource.shared != null) return agentSharedImage(resource, token, signal)
        var bitmap: Bitmap? = null
        try {
            val thumbnail = try {
                context.contentResolver.loadThumbnail(resource.uri, android.util.Size(640, 640), signal)
            } catch (error: Exception) {
                if (error !is java.io.IOException && error !is UnsupportedOperationException) throw error
                // Some phone providers expose a readable image but no thumbnail implementation.
                agentReadable(resource, signal)
                ImageDecoder.decodeBitmap(ImageDecoder.createSource(context.contentResolver, resource.uri)) { decoder, info, _ ->
                    val width = info.size.width; val height = info.size.height
                    if (width <= 0 || height <= 0) throw AgentReadFailure("image_decode_failed")
                    val scale = minOf(1.0, 640.0 / maxOf(width, height))
                    decoder.setTargetSize(maxOf(1, (width * scale).toInt()), maxOf(1, (height * scale).toInt()))
                    decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                }
            }
            bitmap = thumbnail
            return agentImageOutput(resource, token, thumbnail, signal)
        } finally { bitmap?.recycle() }
    }

    private fun agentImageOutput(resource: AgentResource, token: String, original: Bitmap, signal: CancellationSignal): JSONObject {
        var scaled: Bitmap? = null
        try {
            val bitmap = if (original.width > 640 || original.height > 640) {
                val scale = 640.0 / maxOf(original.width, original.height)
                Bitmap.createScaledBitmap(original, maxOf(1, (original.width * scale).toInt()),
                    maxOf(1, (original.height * scale).toInt()), true).also { if (it !== original) scaled = it }
            } else original
            val stream = ByteArrayOutputStream()
            var bytes = byteArrayOf()
            for (quality in listOf(80, 55, 30)) {
                agentCancellationValid(signal); stream.reset()
                if (!bitmap.compress(Bitmap.CompressFormat.JPEG, quality, stream)) throw AgentReadFailure("image_encoding_failed")
                bytes = stream.toByteArray()
                if (bytes.size <= AGENT_IMAGE_BYTES) break
            }
            if (bytes.isEmpty() || bytes.size > AGENT_IMAGE_BYTES) throw AgentReadFailure("image_too_large")
            agentReadable(resource, signal)
            return JSONObject().put("resource_ref", token).put("display_name", resource.name)
                .put("mime_type", "image/jpeg").put("size_bytes", bytes.size).put("sha256", agentHash(bytes))
                .put("encoded_base64", Base64.encodeToString(bytes, Base64.NO_WRAP))
                .put("width", bitmap.width).put("height", bitmap.height).put("representation", "thumbnail")
        } finally { scaled?.recycle() }
    }

    private fun agentText(session: String, run: String, arguments: JSONObject, signal: CancellationSignal): JSONObject {
        agentArguments(arguments, setOf("resource_ref"))
        val token = agentString(arguments, "resource_ref")
        val resource = agentResource(session, run, token)
        if (resource.shared != null) return agentSharedText(resource, token, signal)
        if (resource.selectedFile == null && (resource.tree == null || !(resource.mime.startsWith("text/") || resource.mime in setOf("application/json", "application/xml"))))
            throw AgentReadFailure("resource_not_text")
        agentReadable(resource, signal)
        if (resource.size != null && resource.size > AGENT_TEXT_BYTES) throw AgentReadFailure("text_too_large")
        val currentStream = AtomicReference<InputStream?>()
        val closeScheduled = AtomicBoolean(false)
        val cancelClose: () -> Unit = {
            if (closeScheduled.compareAndSet(false, true)) enqueueResourceClose { currentStream.getAndSet(null)?.close() }
        }
        val bytes = try {
            context.contentResolver.openAssetFileDescriptor(resource.uri, "r", signal)?.use { asset ->
                asset.createInputStream().use { input ->
                    currentStream.set(input)
                    installCancellationCloser(signal, cancelClose)
                    agentActive(session, signal)
                    val output = ByteArrayOutputStream()
                    val chunk = ByteArray(4096)
                    while (output.size() <= AGENT_TEXT_BYTES) {
                        agentActive(session, signal)
                        val count = input.read(chunk, 0, minOf(chunk.size, AGENT_TEXT_BYTES + 1 - output.size()))
                        if (count < 0) break
                        if (count == 0) throw AgentReadFailure("provider_read_stalled")
                        output.write(chunk, 0, count)
                    }
                    if (output.size() > AGENT_TEXT_BYTES) throw AgentReadFailure("text_too_large")
                    output.toByteArray()
                }
            } ?: throw AgentReadFailure("resource_unavailable")
        } finally {
            clearCancellationCloser(signal, cancelClose)
            currentStream.set(null)
        }
        val text = Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
        agentReadable(resource, signal)
        return JSONObject().put("resource_ref", token).put("display_name", resource.name)
            .put("mime_type", resource.mime).put("size_bytes", bytes.size).put("sha256", agentHash(bytes)).put("text", text)
    }

    private fun agentHash(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { "%02x".format(it.toInt() and 0xff) }

    private fun sharedRoots(): List<MobileSharedFiles.Root> {
        if (!Environment.isExternalStorageManager()) return emptyList()
        val manager = context.getSystemService(Context.STORAGE_SERVICE) as? StorageManager ?: return emptyList()
        return manager.storageVolumes.mapNotNull { volume ->
            val directory = volume.directory ?: return@mapNotNull null
            if (volume.state !in setOf(Environment.MEDIA_MOUNTED, Environment.MEDIA_MOUNTED_READ_ONLY) ||
                !Environment.isExternalStorageManager(directory)) return@mapNotNull null
            MobileSharedFiles.Root(directory.absoluteFile, volume.state == Environment.MEDIA_MOUNTED)
        }.distinctBy { it.directory.path }
    }

    private fun sharedAccess(session: String, signal: CancellationSignal) =
        MobileSharedFiles(::sharedRoots) { agentActive(session, signal) }

    private fun sharedAllowed(resource: AgentResource, signal: CancellationSignal, write: Boolean = false) {
        val shared = resource.shared ?: throw AgentReadFailure("resource_binding_invalid")
        sharedAccess(resource.session, signal).requireWithin(shared.root, shared.file, write)
    }

    private fun sharedResource(session: String, run: String, root: MobileSharedFiles.Root, file: File,
        signal: CancellationSignal): AgentResource {
        val entry = sharedAccess(session, signal).entry(root, file)
        return AgentResource(session, run, Uri.EMPTY, null, agentName(entry.name), entry.mime, entry.directory,
            entry.size, shared = SharedResource(root, entry.file))
    }

    private fun agentSharedDirectory(directory: AgentResource, token: String, arguments: JSONObject,
        signal: CancellationSignal): JSONObject {
        if (!directory.directory) throw AgentReadFailure("resource_not_directory")
        val shared = directory.shared!!
        val limit = agentLimit(arguments)
        val offset = (agentPosition(directory.session, directory.run, "directory_browse", token, arguments) ?: 0).toInt()
        if (offset < 0 || offset + limit > AGENT_DIRECTORY_ENTRIES) throw AgentReadFailure("page_budget_exhausted")
        val page = sharedAccess(directory.session, signal).children(shared.root, shared.file, AGENT_DIRECTORY_ENTRIES)
        val rows = page.entries.drop(offset).take(limit).map {
            sharedResource(directory.session, directory.run, shared.root, it.file, signal)
        }
        val more = offset + rows.size < page.entries.size || page.truncated
        sharedAllowed(directory, signal)
        return JSONObject().put("entries", JSONArray().also { array -> rows.forEach { array.put(agentEntry(it, signal)) } })
            .put("next_cursor", if (more && offset + limit < AGENT_DIRECTORY_ENTRIES && offset + rows.size < page.entries.size)
                agentNext(directory.session, directory.run, "directory_browse", token, (offset + limit).toLong(), signal) else JSONObject.NULL)
            .put("truncated", more)
    }

    private fun <T> withSharedInput(resource: AgentResource, signal: CancellationSignal, use: (InputStream) -> T): T {
        val shared = resource.shared!!
        val current = AtomicReference<InputStream?>()
        val scheduled = AtomicBoolean(false)
        val cancelClose: () -> Unit = {
            if (scheduled.compareAndSet(false, true)) enqueueResourceClose { current.getAndSet(null)?.close() }
        }
        try {
            return sharedAccess(resource.session, signal).openInput(shared.root, shared.file).use { input ->
                current.set(input); installCancellationCloser(signal, cancelClose)
                sharedAllowed(resource, signal)
                use(input).also { sharedAllowed(resource, signal) }
            }
        } finally { clearCancellationCloser(signal, cancelClose); current.set(null) }
    }

    private fun sharedTextBytes(resource: AgentResource, signal: CancellationSignal): ByteArray =
        withSharedInput(resource, signal) { input ->
            val output = ByteArrayOutputStream()
            val chunk = ByteArray(4096)
            while (output.size() <= AGENT_TEXT_BYTES) {
                sharedAllowed(resource, signal)
                val count = input.read(chunk, 0, minOf(chunk.size, AGENT_TEXT_BYTES + 1 - output.size()))
                if (count < 0) break
                if (count == 0) throw AgentReadFailure("provider_read_stalled")
                output.write(chunk, 0, count)
            }
            if (output.size() > AGENT_TEXT_BYTES) throw AgentReadFailure("text_too_large")
            output.toByteArray()
        }

    private fun agentSharedText(resource: AgentResource, token: String, signal: CancellationSignal): JSONObject {
        if (resource.directory || !(resource.mime.startsWith("text/") || resource.mime in setOf("application/json", "application/xml")))
            throw AgentReadFailure("resource_not_text")
        val bytes = sharedTextBytes(resource, signal)
        val text = Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
        return JSONObject().put("resource_ref", token).put("display_name", resource.name).put("mime_type", resource.mime)
            .put("size_bytes", bytes.size).put("sha256", agentHash(bytes)).put("text", text)
    }

    private fun agentSharedImage(resource: AgentResource, token: String, signal: CancellationSignal): JSONObject {
        if (resource.directory) throw AgentReadFailure("resource_not_image")
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        withSharedInput(resource, signal) { BitmapFactory.decodeStream(it, null, options) }
        if (options.outWidth <= 0 || options.outHeight <= 0) throw AgentReadFailure("image_decode_failed")
        options.inJustDecodeBounds = false
        options.inSampleSize = 1
        while (maxOf(options.outWidth, options.outHeight) / options.inSampleSize > 1280)
            options.inSampleSize *= 2
        val bitmap = withSharedInput(resource, signal) { BitmapFactory.decodeStream(it, null, options) }
            ?: throw AgentReadFailure("image_decode_failed")
        try { return agentImageOutput(resource, token, bitmap, signal) }
        finally { bitmap.recycle() }
    }

    private fun agentCreateSharedText(directory: AgentResource, arguments: JSONObject, signal: CancellationSignal): JSONObject {
        if (!directory.directory) throw AgentReadFailure("resource_not_directory")
        val name = agentString(arguments, "filename")
        val text = arguments.opt("text") as? String ?: throw AgentReadFailure("arguments_invalid")
        val bytes = text.toByteArray(Charsets.UTF_8)
        if (name.isBlank() || name in setOf(".", "..") || name.length > 120 || !name.endsWith(".txt", true) ||
            name.any { it.code < 32 || it == '/' || it == '\\' } || bytes.size > AGENT_TEXT_BYTES)
            throw AgentReadFailure("arguments_invalid")
        sharedAllowed(directory, signal, write = true)
        val shared = directory.shared!!
        val current = AtomicReference<OutputStream?>()
        val scheduled = AtomicBoolean(false)
        val cancelClose: () -> Unit = {
            if (scheduled.compareAndSet(false, true)) enqueueResourceClose { current.getAndSet(null)?.close() }
        }
        try {
            val (file, stream) = sharedAccess(directory.session, signal).createNew(shared.root, shared.file, name)
            stream.use { output ->
                current.set(output); installCancellationCloser(signal, cancelClose)
                var position = 0
                while (position < bytes.size) {
                    sharedAllowed(directory, signal, write = true)
                    val count = minOf(4096, bytes.size - position)
                    output.write(bytes, position, count); position += count
                }
                sharedAllowed(directory, signal, write = true); output.flush()
            }
            val created = sharedResource(directory.session, directory.run, shared.root, file, signal)
            if (!sharedTextBytes(created, signal).contentEquals(bytes)) throw AgentReadFailure("created_file_verification_failed", true)
            val entry = agentEntry(created, signal)
            return JSONObject().put("operation", "external_create_text").put("created", true)
                .put("resource_ref", entry.getString("resource_ref")).put("display_name", name)
                .put("mime_type", "text/plain").put("size_bytes", bytes.size)
        } catch (_: java.nio.file.FileAlreadyExistsException) { throw AgentReadFailure("file_already_exists") }
        catch (error: Exception) {
            throw AgentReadFailure(when (error) {
                is AgentReadFailure -> error.code
                is MobileSharedFiles.Failure -> error.code
                else -> "file_creation_unknown"
            }, true)
        } finally { clearCancellationCloser(signal, cancelClose); current.set(null) }
    }

    private fun granted(permission: String) = context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    private fun agentGrantScope() = AgentGrantScope(granted(Manifest.permission.READ_MEDIA_IMAGES),
        granted(Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED), trees().toSet(),
        context.contentResolver.persistedUriPermissions.filter { it.isReadPermission && it.isWritePermission &&
            DocumentsContract.isTreeUri(it.uri) }.map { it.uri }.toSet(), Environment.isExternalStorageManager(), sharedRoots().toSet())

    private fun trees() = context.contentResolver.persistedUriPermissions
        .filter { it.isReadPermission && DocumentsContract.isTreeUri(it.uri) }.map { it.uri }
}

