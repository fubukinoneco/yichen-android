package com.yichen.android

import android.app.Activity
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.view.View
import android.widget.LinearLayout
import android.widget.Toast
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.net.URI
import java.security.MessageDigest

internal data class ReplyProofTarget(val session: String, val run: String, val response: String, val hash: String) {
    companion object {
        fun from(session: String, message: ChatMessage): ReplyProofTarget? {
            if (message.role != MessageRole.HUB || message.isError || message.previewTruncated) return null
            val response = message.finalResponseId ?: return null
            val run = message.sourceRunId ?: return null
            val hash = MessageDigest.getInstance("SHA-256").digest(message.text.toByteArray(Charsets.UTF_8))
                .joinToString("") { "%02x".format(it) }
            return ReplyProofTarget(session, run, response, hash)
        }
    }
}

/** Authority comes from a delivered text item, not markdown, an attachment name or a role. */
internal class LocalReplyHost(
    private val activity: Activity,
    private val scope: (String) -> String?,
    private val visible: () -> Boolean,
    private val canVerify: (String) -> Boolean,
    private val verify: (ReplyProofTarget, String, (JSONObject?) -> Unit) -> Unit,
    private val followUp: (String) -> Unit,
    private val allocate: () -> Int,
    private val export: (() -> Unit, () -> Unit) -> Unit,
) {
    private class Binding(val body: LocalReplyBody, val key: ReplyProofTarget, val scope: String,
        val profile: UiDisplayProfile) {
        var verified = false
        var finished = false
        var opening = false
        var authorizedMedia = emptySet<String>()
        var placement = emptyMap<String, ChatMediaItem>()
    }

    private data class Save(val code: Int, val bitmap: Bitmap, val session: String, val scope: String)

    private val bindings = mutableListOf<Binding>()
    private var reading: Binding? = null
    private var list: LinearLayout? = null
    private var pending: Save? = null
    @Volatile private var closed = false

    fun attach(body: LocalReplyBody, session: String, message: ChatMessage, profile: UiDisplayProfile) {
        val token = scope(session) ?: return
        fun current() = !closed && visible() && body.localActionsAvailable && scope(session) == token
        body.onFollowUp = { if (current()) followUp(it) }
        body.onSaveChart = { bitmap ->
            if (current() && pending == null) {
                val request = Save(allocate(), bitmap, session, token)
                pending = request
                try {
                    activity.startActivityForResult(ResponseAttachmentDocuments.create(
                        activity.getString(R.string.local_reply_chart_name), "image/png"), request.code)
                } catch (error: Exception) {
                    pending = null
                    throw error
                }
            } else bitmap.recycle()
        }
        if (!body.needsProjection) return
        val target = ReplyProofTarget.from(session, message) ?: return
        bindings.add(Binding(body, target, token, profile))
    }

    fun sync(parent: LinearLayout, changed: Boolean) {
        list = parent
        if (changed) {
            bindings.removeAll { it.body.parent?.parent !== parent }
            updatePlacement()
        }
        verifyNext()
    }

    private fun current(row: Binding) = !closed && row in bindings && row.body.parent?.parent === list &&
        row.scope == scope(row.key.session) && visible()

    private fun verifyNext() {
        if (reading != null || closed || !visible()) return
        val row = bindings.lastOrNull { !it.finished && current(it) && canVerify(it.key.response) } ?: return
        reading = row
        verify(row.key, "") { proof ->
            if (reading !== row) return@verify
            reading = null
            if (current(row)) {
                row.finished = true
                if (proof?.optBoolean("confirmed") == true) {
                    row.verified = true
                    val media = proof.optJSONArray("attachment_ids")
                    row.authorizedMedia = (0 until (media?.length() ?: 0)).map { media!!.getString(it) }.toSet()
                    val sources = proof.optJSONArray("sources")
                    val links = (0 until (sources?.length() ?: 0)).map { sources!!.getJSONObject(it) }
                        .associate { it.getString("source_ref") to it.getString("url") }
                    row.body.onOpenApp = { block -> open(row, block, null) }
                    if (links.isNotEmpty()) {
                        row.body.onCitation = { digest -> open(row, null, "web-source:" + digest) }
                        row.body.citations = links
                    }
                    if (row.authorizedMedia.isNotEmpty()) updatePlacement()
                }
            }
            list?.post { verifyNext() }
        }
    }

    private fun open(row: Binding, program: String?, source: String?) {
        fun live() = current(row) && row.body.localActionsAvailable && canVerify(row.key.response)
        if (row.opening || !row.verified || !live()) return
        row.opening = true
        verify(row.key, source.orEmpty()) { result ->
            row.opening = false
            if (!live()) return@verify
            if (result?.optBoolean("confirmed") != true) return@verify notice(R.string.local_reply_proof_unavailable)
            if (program != null) {
                ReplyApplicationDialog.show(activity, program, row.profile, ::live)
            } else {
                val url = result.optString("url")
                if (source == null || row.body.citations[source] != url) return@verify notice(R.string.local_reply_proof_unavailable)
                try {
                    val parsed = URI(url)
                    require(parsed.scheme in setOf("http", "https") && !parsed.host.isNullOrBlank() && parsed.userInfo == null)
                    activity.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE))
                } catch (_: Exception) { notice(R.string.local_reply_link_failed) }
            }
        }
    }

    private fun updatePlacement() {
        val parent = list ?: return
        val groups = (0 until parent.childCount).mapNotNull { parent.getChildAt(it) as? ChatMediaMessageGroupView }
            .filter { it.role == MessageRole.HUB }
        if (groups.isEmpty() && bindings.none { it.placement.isNotEmpty() }) return
        val used = mutableSetOf<String>()
        for (row in bindings) {
            if (!row.verified || row.authorizedMedia.isEmpty()) continue
            val next = buildMap {
                for (ref in row.body.mediaIds()) {
                    if (ref !in row.authorizedMedia) continue
                    val id = row.key.response + ":" + ref
                    val item = groups.mapNotNull { it.findItem(id) }.singleOrNull() ?: continue
                    if (used.add(id)) put(ref, item)
                }
            }
            if (row.placement == next) continue
            row.placement = next
            row.body.inlineMedia = { ref ->
                row.placement[ref]?.let { item ->
                    ChatMediaContentView(activity, row.profile, listOf(item),
                        { scope(row.key.session).takeIf { it == row.scope } }, { current(row) })
                }
            }
            row.body.refreshMedia()
        }
        for (group in groups) group.placeInline(used)
    }

    fun visibilityChanged() {
        val showing = visible()
        if (!showing) ReplyApplicationDialog.close(activity)
        for (row in bindings) {
            if (!showing) row.body.dismissTransientUi()
            for (index in 0 until row.body.childCount) (row.body.getChildAt(index) as? ChatMediaContentView)?.syncVisibility()
        }
        if (showing) verifyNext()
    }

    fun result(code: Int, result: Int, intent: Intent?): Boolean {
        val request = pending?.takeIf { it.code == code } ?: return false
        pending = null
        val uri = intent?.data
        fun valid() = !closed && scope(request.session) == request.scope
        if (result != Activity.RESULT_OK || uri == null || uri.scheme != "content" || !valid()) {
            request.bitmap.recycle()
            return true
        }
        export({
            val sink = ResponseAttachmentSink(activity, uri, current = ::valid)
            try {
                val buffer = ByteArrayOutputStream()
                check(request.bitmap.compress(Bitmap.CompressFormat.PNG, 100, buffer))
                val bytes = buffer.toByteArray()
                sink.begin(bytes.size.toLong())
                for (position in bytes.indices step NewDocumentAttachmentStream.MAX_CHUNK) {
                    sink.writeChunk(bytes.copyOfRange(position, minOf(position + NewDocumentAttachmentStream.MAX_CHUNK, bytes.size)))
                }
                sink.finish()
                activity.runOnUiThread { if (valid()) notice(R.string.ui_response_attachment_saved) }
            } finally {
                if (!sink.completed()) sink.abort()
                request.bitmap.recycle()
            }
        }, {
            if (!request.bitmap.isRecycled) request.bitmap.recycle()
            if (valid()) notice(R.string.local_reply_export_failed)
        })
        return true
    }

    private fun notice(id: Int) = Toast.makeText(activity, id, Toast.LENGTH_SHORT).show()

    fun close() {
        closed = true
        pending?.bitmap?.recycle()
        pending = null
        list = null
        bindings.clear()
        reading = null
        ReplyApplicationDialog.close(activity)
    }
}
