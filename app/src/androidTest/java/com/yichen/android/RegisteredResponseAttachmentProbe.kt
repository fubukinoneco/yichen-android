package com.yichen.android

import android.app.Instrumentation
import android.net.Uri
import android.os.Looper
import android.os.SystemClock
import android.provider.DocumentsContract
import android.view.KeyEvent
import android.view.View
import android.view.ViewGroup
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.TextView
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import org.json.JSONObject
import java.io.File
import java.util.ArrayDeque
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** P4 test APK only: one original user Run, native Save As, exact synthetic URI readback. */
internal class RegisteredResponseAttachmentProbe(
    private val instrumentation: Instrumentation,
    private val current: () -> MainActivity,
    private val onMain: (() -> Unit) -> Unit,
    private val phase: (String) -> Unit,
    private val fixtureToken: String,
    private val testRoot: File,
) {
    private class Failure(val code: String) : RuntimeException()
    private data class Document(val uri: Uri, val name: String)
    private val token = UUID.randomUUID().toString().replace("-", "")
    private val filename = "yichen-response-$token.txt"
    private val expectedText = "YICHEN_RESPONSE_ATTACHMENT_$token\n\u6613\u8fb0\u8f93\u51fa\u9644\u4ef6\u6d4b\u8bd5\n"
    private val bytes = expectedText.toByteArray(Charsets.UTF_8)
    private val directoryName get() = "YichenAcceptance-$fixtureToken"
    private val resolver get() = instrumentation.targetContext.contentResolver
    private val automation get() = instrumentation.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
    private var audit: PyObject? = null
    private var namespace: PyObject? = null
    private var tree: Uri? = null
    private var attempted = false
    private var finished = false
    private var observedPicker: ResponseAttachmentPicker.Pending? = null
    private var cancelBackCount = 0

    fun initializeAudit(registeredNamespace: PyObject): JSONObject = checked {
        requireSafe(!attempted, "setup_already_attempted")
        attempted = true
        requireSafe(Looper.myLooper() != Looper.getMainLooper(), "setup_must_not_block_ui")
        requireSafe(fixtureToken == RegisteredDeviceReadDriver.FIXTURE_TOKEN, "fixture_token_invalid")
        tree = originalTree()
        requireSafe(documents().isEmpty(), "new_external_target_exists")
        val parent = File(instrumentation.targetContext.filesDir, "instrumentation-registered").canonicalFile
        requireSafe(testRoot.canonicalFile.parentFile == parent && Regex("[a-f0-9-]{36}").matches(testRoot.name), "asset_root_invalid")
        val file = File(testRoot, "registered_response_attachment_probe.py")
        requireSafe(file.isFile && file.length() in 1L..65536L && file.canonicalFile.parentFile == testRoot.canonicalFile, "asset_missing")
        val python = Python.getInstance()
        val module = python.getModule("runpy").callAttr("run_path", file.absolutePath)
        val factory = module.callAttr("get", "create_registered_response_attachment_probe_checked") ?: throw Failure("factory_missing")
        val state = registeredNamespace.callAttr("get", "_state") ?: throw Failure("registered_state_missing")
        val value = factory.callAttr("__call__", python.getModule("android_bridge"), state,
            JSONObject().put("filename", filename).put("text", expectedText).toString())
        if (!value.callAttr("get", "ok").toBoolean()) throw Failure(safeCode(value.callAttr("get", "error_code").toString()))
        audit = value.callAttr("get", "probe") ?: throw Failure("probe_missing")
        namespace = registeredNamespace
        JSONObject().put("ok", true).put("initialized", true).put("original_readonly_tree_verified", true)
            .put("new_target_absent", true).put("runtime_binding_deferred", true).put("error_code", "")
    }

    fun taskText(): String {
        requireSafe(audit != null, "setup_required")
        return "For this explicit local Android test, create one new UTF-8 TXT ordinary document named $filename. " +
            "Use the normal discover/describe tools for package beichen.behavior.android.documents, " +
            "android_documents_create_text with path $filename and exact text ${JSONObject.quote(expectedText)}, " +
            "then android_documents_deliver_file with that path, filename $filename and media_type file. " +
            "Return the actual response attachment, not just a path. Do not overwrite existing documents, " +
            "make other files, use Workbench or invent a file response."
    }

    fun finish(registeredNamespace: PyObject, session: String, run: String, deadline: Long): JSONObject = checked {
        requireSafe(!finished && audit != null && namespace === registeredNamespace, "finish_scope_invalid")
        finished = true
        requireSafe(Looper.myLooper() != Looper.getMainLooper(), "finish_must_not_block_ui")
        requireSafe(tree == originalTree(), "original_tree_changed")
        val raw = audit!!.callAttr("inspect", session, run).toString()
        requireSafe(raw.length <= 16384, "audit_budget_exceeded")
        val proof = JSONObject(raw)
        requireSafe(proof.optBoolean("ok"), safeCode(proof.optString("error_code")))
        requireSafe(proof.keys().asSequence().toSet() == setOf("ok", "completed", "run_id", "filename", "size_bytes",
            "create_verified", "delivery_verified", "progress_attachment_delivered", "attachments", "error_code") &&
            proof.getString("run_id") == run && proof.getString("filename") == filename && proof.getInt("size_bytes") == bytes.size &&
            listOf("completed", "create_verified", "delivery_verified", "progress_attachment_delivered").all { proof.opt(it) == true },
            "audit_shape_invalid")
        val rows = proof.getJSONArray("attachments")
        requireSafe(rows.length() in 1..64, "audit_shape_invalid")
        val pairs = (0 until rows.length()).map { index ->
            val row = rows.getJSONObject(index)
            requireSafe(row.keys().asSequence().toSet() == setOf("response_id", "attachment_id") &&
                Regex("resp_[0-9a-f]{32}").matches(row.getString("response_id")) &&
                Regex("att_[0-9a-f]{32}").matches(row.getString("attachment_id")), "audit_shape_invalid")
            row.getString("response_id") to row.getString("attachment_id")
        }.toSet()
        main {
            val store = property(owner(), "conversationStore") as ConversationStore
            requireSafe(store.projection(session).messages.any { message ->
                val attachment = message.attachment
                message.sourceRunId == run && attachment != null && (attachment.responseId to attachment.attachmentId) in pairs &&
                    attachment.filename == filename && attachment.exportableHint && attachment.sizeBytes == bytes.size.toLong()
            }, "native_attachment_not_stored")
        }
        requireSafe(documents().isEmpty(), "new_external_target_exists")
        val before = main { exportSequence() }
        phase("real_response_attachment_cancel_picker")
        val cancelled = openPicker(session, pairs, deadline)
        cancelPicker(cancelled, deadline)
        requireSafe(main { exportSequence() == before && exporting() == null && fence().accepts(cancelled.ticket) },
            "cancel_export_or_scope_changed")
        requireSafe(documents().isEmpty(), "cancel_created_output")
        phase("real_response_attachment_save_picker")
        val saved = openPicker(session, pairs, deadline)
        navigateFixture(deadline)
        val active = documentRoot() ?: throw Failure("save_picker_missing")
        requireSafe(fixturePath(active), "save_target_directory_unproven")
        val save = nodes(active).singleOrNull { it.viewIdResourceName == "android:id/button1" && it.isEnabled && it.isClickable }
            ?: throw Failure("save_button_missing")
        clickSystem(save)
        await(deadline, "export_callback_missing") {
            main { pending() == null && exportSequence() == before + 1 && exporting() == null } && mainReturned()
        }
        requireSafe(main { fence().accepts(saved.ticket) }, "save_scope_changed")
        requireSafe(tree == originalTree(), "original_tree_changed")
        val document = documents().singleOrNull() ?: throw Failure("unique_saved_document_missing")
        phase("real_response_attachment_exact_uri_readback")
        val actual = resolver.openInputStream(document.uri)?.use { input ->
            val buffer = ByteArray(bytes.size + 1)
            var size = 0
            while (size < buffer.size) {
                val count = input.read(buffer, size, buffer.size - size)
                if (count < 0) break
                requireSafe(count > 0, "saved_document_read_stalled")
                size += count
            }
            buffer.copyOf(size)
        }
            ?: throw Failure("saved_document_unreadable")
        requireSafe(actual.contentEquals(bytes), "saved_document_content_mismatch")
        requireSafe(main { fence().accepts(saved.ticket) }, "readback_scope_changed")
        JSONObject().put("ok", true).put("completed", true).put("run_id", run)
            .put("create_verified", true).put("delivery_verified", true).put("progress_attachment_delivered", true)
            .put("native_attachment_stored", true).put("cancel_callback_verified", true)
            .put("cancelled_export_sequence_unchanged", true).put("cancelled_output_absent", true)
            .put("cancel_back_count", cancelBackCount)
            .put("original_export_attempt_count", 1).put("export_idle_after_save", true)
            .put("saved_new_document_exact_content", true).put("saved_display_name", document.name)
            .put("provider_renamed", document.name != filename).put("main_result_uri_observed", false)
            .put("readback_source", "exact_new_document_from_original_tree_grant").put("size_bytes", bytes.size)
            .put("response_id", saved.attachment.responseId).put("attachment_id", saved.attachment.attachmentId)
            .put("test_data_retained", true).put("error_code", "")
    }

    private fun openPicker(session: String, pairs: Set<Pair<String, String>>, deadline: Long): ResponseAttachmentPicker.Pending {
        val selected = main {
            val state = property(owner(), "selectedProjection") as ConversationProjection
            requireSafe(state.metadata.sessionId == session && pending() == null && exporting() == null, "native_chat_scope_changed")
            val button = descendants(current().window.decorView).firstOrNull { view ->
                view.isShown && view.tag == "response:attachment-save" && (view.parent as? View)?.let { parent ->
                    descendants(parent).filterIsInstance<TextView>().any { it.text.toString().contains(filename) }
                } == true
            } ?: throw Failure("native_save_button_missing")
            requireSafe(button.isEnabled && button.performClick(), "native_save_button_disabled")
            pending() ?: throw Failure("original_picker_pending_missing")
        }
        requireSafe((selected.attachment.responseId to selected.attachment.attachmentId) in pairs &&
            selected.attachment.filename == filename, "original_picker_attachment_changed")
        observedPicker = selected
        await(deadline, "original_create_document_picker_missing") {
            documentRoot()?.let { root -> nodes(root).any { it.viewIdResourceName == "android:id/title" && it.text?.toString() == filename } } == true
        }
        return selected
    }

    private fun cancelPicker(selected: ResponseAttachmentPicker.Pending, deadline: Long) {
        val bounded = minOf(deadline, SystemClock.elapsedRealtime() + 20_000L)
        // Back may navigate a remembered DocumentsUI directory before cancelling.
        while (cancelBackCount < 6 && SystemClock.elapsedRealtime() < bounded) {
            val state = pickerState("cancel_before_back", selected)
            if (!state.getBoolean("pending")) break
            requireSafe(state.getBoolean("same_pending") && state.getBoolean("scope_current"), "cancel_scope_changed")
            if (!state.getBoolean("documents_ui")) break
            requireSafe(state.getBoolean("filename_present"), "cancel_picker_changed")
            instrumentation.sendKeyDownUpSync(KeyEvent.KEYCODE_BACK)
            cancelBackCount++
            val remaining = bounded - SystemClock.elapsedRealtime()
            if (remaining <= 0) break
            automation.waitForIdle(200L, minOf(remaining, 3_000L))
        }
        await(bounded, "cancel_callback_missing") {
            pickerState("cancel_wait_callback", selected)
            main { pending() == null } && mainReturned()
        }
    }

    private fun pickerState(stage: String, selected: ResponseAttachmentPicker.Pending): JSONObject {
        val root = automation.rootInActiveWindow
        val document = root?.takeIf { it.packageName?.toString() in DOCUMENT_PACKAGES }
        val controls = document?.let(::nodes) ?: emptyList()
        val titles = controls.filter { it.isVisibleToUser && it.viewIdResourceName == "android:id/title" && it.text?.toString() == filename }
        val state = main {
            val actual = pending()
            JSONObject().put("pending", actual != null)
                .put("same_pending", actual != null && actual.requestCode == selected.requestCode &&
                    actual.attachment == selected.attachment && actual.ticket == selected.ticket)
                .put("scope_current", fence().accepts(selected.ticket)).put("export_sequence", exportSequence())
                .put("exporting", exporting() != null)
        }
        return state.put("phase", stage).put("active_package", root?.packageName?.toString()?.take(128).orEmpty())
            .put("documents_ui", document != null).put("filename_present", titles.isNotEmpty())
            .put("filename_focused", titles.any { it.isFocused }).put("breadcrumb_count", controls.count {
                it.isVisibleToUser && it.viewIdResourceName == document?.packageName.toString() + ":id/breadcrumb_text"
            }).put("cancel_back_count", cancelBackCount)
    }

    private fun originalTree(): Uri {
        val matches = resolver.persistedUriPermissions.filter { grant ->
            val uri = grant.uri
            uri.scheme == "content" && DocumentsContract.isTreeUri(uri) && when (uri.authority) {
                "com.android.externalstorage.documents" -> DocumentsContract.getTreeDocumentId(uri) == "primary:Download/$directoryName"
                "com.android.providers.downloads.documents" -> DocumentsContract.getTreeDocumentId(uri) == "raw:/storage/emulated/0/Download/$directoryName"
                else -> false
            }
        }
        val original = matches.singleOrNull() ?: throw Failure("original_fixture_read_grant_missing")
        requireSafe(original.isReadPermission && !original.isWritePermission, "original_fixture_grant_not_readonly")
        return original.uri
    }

    private fun documents(): List<Document> {
        val selected = tree ?: throw Failure("original_fixture_read_grant_missing")
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(selected, DocumentsContract.getTreeDocumentId(selected))
        val pattern = Regex(Regex.escape(filename.removeSuffix(".txt")) + "(?: \\([1-9][0-9]{0,2}\\))?\\.txt")
        val found = mutableListOf<Document>()
        resolver.query(children, arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID,
            DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE), null, null, null)?.use { cursor ->
            var count = 0
            while (cursor.moveToNext()) {
                requireSafe(++count <= 512, "fixture_metadata_budget_exceeded")
                val name = cursor.getString(1)
                if (pattern.matches(name)) {
                    requireSafe(cursor.getString(2) != DocumentsContract.Document.MIME_TYPE_DIR, "new_target_not_file")
                    found.add(Document(DocumentsContract.buildDocumentUriUsingTree(selected, cursor.getString(0)), name))
                }
            }
        } ?: throw Failure("fixture_metadata_unavailable")
        return found
    }

    private fun owner(): Any = property(current(), "owner")!!
    private fun pending() = property(property(owner(), "responseAttachmentPicker")!!, "pending") as ResponseAttachmentPicker.Pending?
    private fun exportSequence() = property(owner(), "responseAttachmentExportSequence") as Long
    private fun exporting() = property(owner(), "responseAttachmentExporting")
    private fun fence() = property(owner(), "requestScopeFence") as MobileBridgeScopeFence
    private fun mainReturned() = automation.rootInActiveWindow?.packageName?.toString() == instrumentation.targetContext.packageName
    private fun property(value: Any, name: String): Any? = value.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(value)
    private fun <T> main(block: () -> T): T {
        val result = AtomicReference<T>()
        onMain { result.set(block()) }
        return result.get()
    }
    private fun requireSafe(value: Boolean, code: String) { if (!value) throw Failure(code) }
    private fun safeCode(code: String) = code.takeIf { Regex("registered_response_attachment\\.[a-z_]{1,100}").matches(it) }
        ?: "original_probe_failed"
    private fun checked(block: () -> JSONObject): JSONObject = try { block() } catch (error: Throwable) {
        val code = if (error is Failure) error.code else "native_driver_unavailable"
        val result = JSONObject().put("ok", false).put("error_code", if (code.startsWith("registered_response_attachment.")) code else "registered_response_attachment.$code")
            .put("error_type", error.javaClass.simpleName).put("test_data_retained", true)
        observedPicker?.let { selected ->
            val finalState = runCatching { pickerState(code, selected) }.getOrElse {
                JSONObject().put("phase", code).put("state_unavailable", true)
            }
            result.put("picker_state", finalState)
        }
        result
    }
    private fun descendants(root: View): Sequence<View> = sequence {
        yield(root)
        if (root is ViewGroup) for (index in 0 until root.childCount) yieldAll(descendants(root.getChildAt(index)))
    }
    private fun await(deadline: Long, code: String, condition: () -> Boolean) {
        val bounded = minOf(deadline, SystemClock.elapsedRealtime() + 20_000L)
        while (SystemClock.elapsedRealtime() < bounded) {
            if (condition()) return
            SystemClock.sleep(250)
        }
        throw Failure(code)
    }
    companion object {
        private val DOCUMENT_PACKAGES = setOf("com.google.android.documentsui", "com.android.documentsui")
        private val DOWNLOADS = setOf("Downloads", "Download", "\u4e0b\u8f7d")
        private val ROOTS = setOf("Show roots", "Show navigation drawer", "\u663e\u793a\u6839\u76ee\u5f55", "\u663e\u793a\u5bfc\u822a\u62bd\u5c49")
    }
    private fun documentRoot() = automation.rootInActiveWindow?.takeIf { it.packageName?.toString() in DOCUMENT_PACKAGES }
    private fun nodes(root: AccessibilityNodeInfo): List<AccessibilityNodeInfo> {
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        val found = mutableListOf<AccessibilityNodeInfo>()
        queue.add(root)
        while (queue.isNotEmpty()) {
            requireSafe(found.size < 512, "system_ui_budget_exceeded")
            val node = queue.removeFirst()
            found.add(node)
            for (index in 0 until node.childCount) node.getChild(index)?.let(queue::addLast)
        }
        return found
    }
    private fun breadcrumbs(root: AccessibilityNodeInfo) = nodes(root).filter {
        it.isVisibleToUser && it.viewIdResourceName == root.packageName.toString() + ":id/breadcrumb_text"
    }.mapNotNull { it.text?.toString() }
    private fun fixturePath(root: AccessibilityNodeInfo): Boolean {
        val crumbs = breadcrumbs(root)
        return crumbs.size >= 2 && crumbs.last() == directoryName && crumbs[crumbs.lastIndex - 1] in DOWNLOADS
    }
    private fun named(root: AccessibilityNodeInfo, names: Set<String>): AccessibilityNodeInfo? {
        val targets = nodes(root).filter { it.isVisibleToUser && it.text?.toString() in names }.mapNotNull { node ->
            var candidate: AccessibilityNodeInfo? = node
            repeat(5) {
                val value = candidate ?: return@mapNotNull null
                if (value.isClickable && value.isEnabled && value.isVisibleToUser) return@mapNotNull value
                candidate = value.parent
            }
            null
        }.distinct()
        requireSafe(targets.size <= 1, "system_named_control_ambiguous")
        return targets.singleOrNull()
    }
    private fun clickSystem(node: AccessibilityNodeInfo) {
        requireSafe(node.packageName?.toString() in DOCUMENT_PACKAGES && node.isVisibleToUser && node.isEnabled &&
            node.isClickable && node.performAction(AccessibilityNodeInfo.ACTION_CLICK), "system_control_not_clicked")
    }
    private fun navigateFixture(deadline: Long) {
        var root = documentRoot() ?: throw Failure("save_picker_missing")
        if (fixturePath(root)) return
        if (breadcrumbs(root).lastOrNull() !in DOWNLOADS) {
            var downloads = named(root, DOWNLOADS)
            if (downloads == null) {
                val menu = nodes(root).singleOrNull { it.isEnabled && it.isClickable && it.contentDescription?.toString() in ROOTS }
                    ?: throw Failure("system_roots_control_missing")
                clickSystem(menu)
                await(deadline, "system_downloads_root_missing") { documentRoot()?.let { named(it, DOWNLOADS) != null } == true }
                downloads = named(documentRoot()!!, DOWNLOADS)
            }
            clickSystem(downloads ?: throw Failure("system_downloads_root_missing"))
            await(deadline, "system_downloads_path_unproven") { documentRoot()?.let { breadcrumbs(it).lastOrNull() in DOWNLOADS } == true }
        }
        root = documentRoot() ?: throw Failure("save_picker_missing")
        requireSafe(breadcrumbs(root).lastOrNull() in DOWNLOADS, "fixture_parent_unproven")
        clickSystem(named(root, setOf(directoryName)) ?: throw Failure("fixture_directory_row_missing"))
        await(deadline, "fixture_directory_path_unproven") { documentRoot()?.let(::fixturePath) == true }
    }
}
