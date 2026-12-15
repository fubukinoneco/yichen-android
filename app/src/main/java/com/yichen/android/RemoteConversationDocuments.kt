package com.yichen.android

import android.app.Activity
import android.content.Intent
import android.graphics.ImageDecoder
import android.net.Uri
import android.provider.OpenableColumns
import com.yichen.android.workspace.WorkspaceException
import com.yichen.android.workspace.WorkspaceFiles
import com.yichen.android.workspace.WorkspacePreparedMedia
import com.yichen.android.workspace.RemoteMediaPayloadCache
import com.yichen.android.workspace.workspaceHash
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.UUID

internal typealias RemoteConversationFilePicker = (() -> String?, (WorkspaceFiles) -> Unit) -> Unit
internal typealias RemoteConversationImagePicker = (() -> String?, (List<WorkspacePreparedMedia>) -> Unit) -> Unit

/** Only outstanding system-picker results grant URI access; this never enters local AI ingestion. */
internal class RemoteConversationDocuments(private val activity: Activity, private val root: () -> File?,
    private val allocateCode: () -> Int,
    private val execute: (Boolean, () -> Unit, () -> Unit) -> Unit,
    private val payloadCache: ((JSONObject) -> JSONObject)? = null) {
    private sealed interface Selection {
        data class Files(val value: WorkspaceFiles) : Selection
        data class Images(val value: List<WorkspacePreparedMedia>) : Selection
    }
    private data class Pick(val code: Int, val scope: String, val current: () -> String?, val images: Boolean,
        val complete: (Selection) -> Unit)
    private data class Save(val code: Int, val scope: String, val current: () -> String?, val size: Long,
        val complete: (Result<Unit>) -> Unit, var file: File? = null)
    @Volatile private var pick: Pick? = null
    @Volatile private var save: Save? = null
    fun pick(current: () -> String?, complete: (WorkspaceFiles) -> Unit) =
        openPicker(current, false) { complete((it as Selection.Files).value) }

    fun pickImages(current: () -> String?, complete: (List<WorkspacePreparedMedia>) -> Unit) =
        openPicker(current, true) { complete((it as Selection.Images).value) }

    private fun openPicker(current: () -> String?, images: Boolean, complete: (Selection) -> Unit) {
        val scope = current() ?: return
        if (pick != null || save != null) return
        val request = Pick(allocateCode(), scope, current, images, complete)
        pick = request
        try { activity.startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType(if (images) "image/*" else "*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true), request.code) }
        catch (_: Exception) { pick = null; notice("\u65e0\u6cd5\u6253\u5f00\u7cfb\u7edf\u6587\u4ef6\u9009\u62e9\u5668") }
    }
    fun save(name: String, mime: String, size: Long, current: () -> String?, loader: ((Result<File>) -> Unit) -> Unit,
        complete: (Result<Unit>) -> Unit) {
        val scope = current() ?: return complete(Result.failure(WorkspaceException("workspace.scope_changed")))
        if (pick != null || save != null) return complete(Result.failure(WorkspaceException("mobile.remote_file.busy")))
        val request = Save(allocateCode(), scope, current, size, complete)
        save = request
        try { loader { loaded -> activity.runOnUiThread received@ {
            if (save !== request) return@received
            if (request.current() != request.scope || activity.isFinishing || activity.isDestroyed) {
                finishSave(request, Result.failure(WorkspaceException("workspace.scope_changed"))); return@received
            }
            val prepared = loaded.mapCatching { file ->
                require(file.isFile && file.length() == request.size && request.size in 0..WorkspaceFiles.MAX_BYTES)
                file
            }
            val file = prepared.getOrNull()
            if (file == null) {
                finishSave(request, Result.failure(prepared.exceptionOrNull() ?: WorkspaceException("workspace.request_failed"))); return@received
            }
            request.file = file
            try { activity.startActivityForResult(ResponseAttachmentDocuments.create(name, mime), request.code) }
            catch (failure: Exception) { finishSave(request, Result.failure(failure)) }
        } } }
        catch (failure: Exception) { finishSave(request, Result.failure(failure)) }
    }
    fun result(code: Int, resultCode: Int, data: Intent?): Boolean {
        pick?.takeIf { it.code == code }?.let { request ->
            if (resultCode != Activity.RESULT_OK || request.current() != request.scope || data == null) {
                pick = null
                return true
            }
            val uris = data.clipData?.let { clips -> (0 until clips.itemCount).map { clips.getItemAt(it).uri } } ?: listOfNotNull(data.data)
            if (uris.size !in 1..4 || uris.distinct().size != uris.size || uris.any { it.scheme != "content" }) {
                pick = null
                notice("\u6bcf\u6761\u6d88\u606f\u6700\u591a\u9009\u62e9 4 \u4e2a\u6587\u4ef6"); return true
            }
            execute(false, {
                val result = runCatching { copy(uris, request.scope, request.images) {
                    pick === request && request.current() == request.scope
                } }
                activity.runOnUiThread {
                    val active = pick === request
                    if (active) pick = null
                    if (active && request.current() == request.scope) result.onSuccess(request.complete).onFailure {
                        notice(when {
                            it is SecurityException -> "\u6ca1\u6709\u8bfb\u53d6\u6240\u9009\u6587\u4ef6\u7684\u6743\u9650"
                            it.message?.contains("file_limit") == true -> "\u5355\u4e2a\u6587\u4ef6\u4e0d\u80fd\u8d85\u8fc7 32 MiB"
                            request.images -> "\u65e0\u6cd5\u8bfb\u53d6\u6240\u9009\u56fe\u7247\uff0c\u8bf7\u4f7f\u7528\u652f\u6301\u5927\u5c0f\u7684 PNG\u3001JPEG\u3001GIF \u6216 WebP"
                            else -> "\u65e0\u6cd5\u8bfb\u53d6\u6240\u9009\u6587\u4ef6"
                        })
                    } else result.onSuccess { files -> execute(false, { discard(files) }, {}) }
                }
            }, {
                if (pick === request) pick = null
                notice("\u6682\u65f6\u65e0\u6cd5\u8bfb\u53d6\u6587\u4ef6")
            })
            return true
        }
        save?.takeIf { it.code == code }?.let { request ->
            val file = request.file ?: return true
            request.file = null
            if (resultCode != Activity.RESULT_OK || data?.data == null) {
                finishSave(request, Result.failure(WorkspaceException("mobile.remote_file.cancelled"))); return true
            }
            val destination = data.data!!
            if (request.current() != request.scope || destination.scheme != "content") {
                finishSave(request, Result.failure(WorkspaceException("workspace.scope_changed"))); return true
            }
            execute(true, {
                val sink = ResponseAttachmentSink(activity, destination, WorkspaceFiles.MAX_BYTES) {
                    save === request && request.current() == request.scope
                }
                val result = runCatching {
                    require(file.isFile && file.length() == request.size && request.size in 0..WorkspaceFiles.MAX_BYTES)
                    sink.begin(request.size)
                    file.inputStream().use { source ->
                        val buffer = ByteArray(64 * 1024)
                        while (true) {
                            val count = source.read(buffer)
                            if (count < 0) break
                            check(count > 0)
                            sink.writeChunk(if (count == buffer.size) buffer else buffer.copyOf(count))
                        }
                    }
                    sink.finish(); Unit
                }.recoverCatching { failure ->
                    sink.abort()
                    if (sink.mayHavePartialContent() || sink.completed()) throw WorkspaceException("mobile.remote_file.partial", true)
                    if (failure is SecurityException) throw WorkspaceException("workspace.permission_denied")
                    throw failure
                }
                activity.runOnUiThread { finishSave(request, result) }
            }, { finishSave(request, Result.failure(WorkspaceException("mobile.remote_file.busy"))) })
            return true
        }
        return false
    }
    private fun discard(selection: Selection) {
        val leases = when (selection) {
            is Selection.Files -> selection.value.attachments.map { "draft:${it.getJSONObject("file_ref").getString("file_id")}" }
            is Selection.Images -> selection.value.map { "prepared:${it.mediaId}" }
        }
        leases.forEach { runCatching { RemoteMediaPayloadCache.command(payloadCache, "release", "lease" to it) } }
    }
    private data class PickedImage(val width: Int, val height: Int, val mime: String, val animated: Boolean)
    private fun inspectImage(file: File): PickedImage {
        var inspected: PickedImage? = null
        ImageDecoder.decodeDrawable(ImageDecoder.createSource(file)) { decoder, info, _ ->
            val width = info.size.width
            val height = info.size.height
            val mime = info.mimeType
            require(mime in setOf("image/png", "image/jpeg", "image/gif", "image/webp") &&
                width in 1..16_384 && height in 1..16_384 && width.toLong() * height <= 64L * 1024 * 1024)
            inspected = PickedImage(width, height, mime, info.isAnimated)
            decoder.setTargetSize(1, 1)
        }
        return checkNotNull(inspected)
    }
    private fun copy(uris: List<Uri>, scope: String, images: Boolean, current: () -> Boolean): Selection {
        val folder = (root() ?: error("workspace.identity_unavailable")).canonicalFile
        require(current() && folder.toPath().startsWith(activity.filesDir.canonicalFile.toPath()))
        check(folder.isDirectory || folder.mkdirs())
        val staging = File(folder.parentFile, "uploads").canonicalFile
        check(staging.parentFile == folder.parentFile && (staging.isDirectory || staging.mkdirs()))
        val attachments = JSONArray()
        val preparedImages = mutableListOf<WorkspacePreparedMedia>()
        val leases = mutableListOf<String>()
        val cacheScope = "picker:${workspaceHash(scope)}"
        try {
        for (uri in uris) {
            check(current()) { "workspace.scope_changed" }
            var name = "document"
            activity.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { cursor ->
                if (cursor.moveToFirst()) {
                    cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME).takeIf { it >= 0 }?.let { name = cursor.getString(it).orEmpty() }
                    cursor.getColumnIndex(OpenableColumns.SIZE).takeIf { it >= 0 && !cursor.isNull(it) }?.let {
                        require(cursor.getLong(it) in 0..WorkspaceFiles.MAX_BYTES) { "mobile.attachments.file_limit" }
                    }
                }
            }
            name = name.filter { !Character.isISOControl(it) && it != '/' && it != '\\' }.ifBlank { "document" }
                .let { it.substring(0, it.offsetByCodePoints(0, minOf(255, it.codePointCount(0, it.length)))) }
            val mime = activity.contentResolver.getType(uri)?.takeIf { it.length <= 127 && '/' in it && it.all { char -> char.code in 33..126 } }
                ?: "application/octet-stream"
            val id = UUID.randomUUID().toString().replace("-", "")
            val temporary = File(staging, "$id.bin")
            val writing = "writing:$id"
            RemoteMediaPayloadCache.command(payloadCache, "reserve", "path" to "uploads/$id.bin", "lease" to writing, "scope" to cacheScope)
            var created = false
            try {
                check(temporary.createNewFile())
                created = true
                val measured = activity.contentResolver.openInputStream(uri)?.use { source -> FileOutputStream(temporary).use { sink ->
                    BoundedAttachmentCopy.copy(source, sink, WorkspaceFiles.MAX_BYTES, current).also { sink.fd.sync() }
                } } ?: error("mobile.attachments.read_unavailable")
                check(current()) { "workspace.scope_changed" }
                val image = if (images) inspectImage(temporary) else null
                check(current()) { "workspace.scope_changed" }
                val target = File(folder, "${if (images) "image" else "file"}-${measured.sha256}.bin")
                val lease = if (images) "prepared:$id" else "draft:$id"
                RemoteMediaPayloadCache.command(payloadCache, "reserve", "path" to "deliveries/${target.name}", "sha256" to measured.sha256,
                    "size_bytes" to measured.bytes, "lease" to lease, "scope" to cacheScope)
                leases.add(lease)
                if (payloadCache == null) Files.move(temporary.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
                else RemoteMediaPayloadCache.command(payloadCache, "publish", "path" to "deliveries/${target.name}", "lease" to lease,
                    "source_path" to "uploads/$id.bin", "source_lease" to writing, "sha256" to measured.sha256, "size_bytes" to measured.bytes)
                RemoteMediaPayloadCache.command(payloadCache, "commit", "path" to "deliveries/${target.name}", "lease" to lease)
                if (image == null) {
                    attachments.put(JSONObject().put("display_name", name).put("file_ref", JSONObject().put("version", 1)
                        .put("file_id", id).put("sha256", measured.sha256).put("byte_length", measured.bytes).put("mime_type", mime)))
                } else {
                    val reference = JSONObject().put("version", 1).put("media_id", id).put("sha256", measured.sha256)
                        .put("byte_length", measured.bytes).put("mime_type", image.mime).put("width", image.width)
                        .put("height", image.height).put("animated", image.animated)
                    preparedImages.add(WorkspacePreparedMedia.from(JSONObject().put("version", 1).put("attachment",
                        JSONObject().put("media_ref", reference).put("display_name", name).put("metadata", JSONObject()))))
                }
            } finally {
                if (created) temporary.delete()
                RemoteMediaPayloadCache.command(payloadCache, "release", "lease" to writing)
            }
        }
        check(current()) { "workspace.scope_changed" }
        return if (images) Selection.Images(preparedImages.toList()) else Selection.Files(WorkspaceFiles.from(attachments))
        } catch (failure: Exception) {
            leases.forEach { lease -> runCatching { RemoteMediaPayloadCache.command(payloadCache, "release", "lease" to lease) } }
            throw failure
        }
    }
    private fun finishSave(request: Save, result: Result<Unit>) {
        if (save !== request) return
        save = null
        request.file = null
        request.complete(result)
    }
    private fun notice(message: String) { activity.runOnUiThread { android.widget.Toast.makeText(activity, message, android.widget.Toast.LENGTH_LONG).show() } }
    fun close() { pick = null; save?.let { finishSave(it, Result.failure(WorkspaceException("workspace.scope_changed"))) } }
}
