package com.yichen.android

import android.app.Instrumentation
import android.database.sqlite.SQLiteDatabase
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/** Test APK only. Public bindings use their own fixed, secret-free projection. */
class RegisteredMaintenanceProbe(
    private val instrumentation: Instrumentation,
    private val activity: () -> MainActivity,
) {
    class Failure(val code: String) : RuntimeException()
    private var nativeProbe: PyObject? = null
    private var publicBindingsNamespace: PyObject? = null
    private var moduleWaitEvidence: JSONObject? = null
    private var ownedStopEvidence: JSONObject? = null
    private var pdfSubmitWaitEvidence: JSONObject? = null

    fun moduleWaitEvidence(): JSONObject? = moduleWaitEvidence?.let { JSONObject(it.toString()) }
    fun pdfSubmitWaitEvidence(): JSONObject? = pdfSubmitWaitEvidence?.let { JSONObject(it.toString()) }

    fun initialize() {
        ensure(Python.isStarted(), "original_python_not_initialized")
        val namespace = testNamespace()
        namespace.callAttr("get", "set_ui_reader").callAttr("__call__", this)
        nativeProbe = namespace.callAttr("get", "probe_json")
    }

    private fun testNamespace(): PyObject {
        val python = Python.getInstance()
        val namespace = python.getModule("builtins").callAttr("dict")
        val source = instrumentation.context.assets.open("registered_maintenance_probe.py").bufferedReader(Charsets.UTF_8).use { it.readText() }
        ensure(source.toByteArray(Charsets.UTF_8).size in 1..(512 * 1024), "test_source_budget_invalid")
        python.getModule("builtins").callAttr("exec", source, namespace)
        return namespace
    }

    fun preparePublicModelBindings(): JSONObject {
        ensure(!Python.isStarted(), "public_model_bindings_requires_fresh_python")
        Python.start(AndroidPlatform(instrumentation.targetContext.applicationContext))
        publicBindingsNamespace = testNamespace()
        return publicBindingsCall("install_public_model_bindings_deny_json").also {
            ensure(it.optBoolean("guard_installed") && it.optBoolean("before_original_bridge_initialization") &&
                !it.optBoolean("real_provider_calls_allowed", true), "public_model_bindings_deny_not_installed")
        }
    }

    fun publicModelDenyReceipt(): JSONObject = publicBindingsCall("public_model_bindings_deny_receipt_json")

    private fun publicBindingsCall(name: String, vararg args: Any): JSONObject {
        ensure(name in setOf("install_public_model_bindings_deny_json", "public_model_bindings_deny_receipt_json",
            "public_model_bindings_begin_json", "public_model_bindings_project_json", "public_model_bindings_finish_json"),
            "public_model_bindings_operation_forbidden")
        val namespace = publicBindingsNamespace ?: throw Failure("public_model_bindings_not_initialized")
        val reply = JSONObject(namespace.callAttr("get", name).callAttr("__call__", *args).toString())
        ensure(reply.optBoolean("ok"), "public_model_bindings_unavailable")
        return reply
    }

    private fun publicNativeFence(expectedOwner: Any, expectedIdentity: List<Any?>? = null): List<Any?> = onMain {
        ensure(owner() === expectedOwner, "public_model_bindings_native_owner_changed")
        ensureIdle()
        ensure(field(expectedOwner, "closing") == false && field(expectedOwner, "executionDemand") == null &&
            (field(expectedOwner, "beichenChannelMutations") as? Set<*>)?.isEmpty() == true,
            "public_model_bindings_native_owner_not_idle")
        val identity = ownerCall("currentIdentity") as JSONObject
        ensure(identity.optBoolean("authenticated") && identity.optBoolean("formal_ready") &&
            !identity.optBoolean("backup_confirmation_required"), "public_model_bindings_native_identity_unavailable")
        val binding = listOf("formal_person_id", "device_id", "auth_session_id", "generation",
            "native_principal_id", "workspace_database_key").map { identity.opt(it) }
        ensure(expectedIdentity == null || binding == expectedIdentity, "public_model_bindings_native_auth_changed")
        binding
    }

    fun publicModelBindings(): JSONObject {
        val nativeOwner = onMain { owner() }
        val identity = publicNativeFence(nativeOwner)
        publicBindingsCall("public_model_bindings_begin_json")
        publicModelCatalog(nativeOwner, identity, "beichen_channels", "beichen")
        publicModelCatalog(nativeOwner, identity, "workbench_channels", "workbench")
        publicNativeFence(nativeOwner, identity)
        val result = publicBindingsCall("public_model_bindings_finish_json")
        publicNativeFence(nativeOwner, identity)
        return result
    }

    private fun publicModelCatalog(nativeOwner: Any, identity: List<Any?>, module: String, catalogOwner: String) {
        ensure((module == "beichen_channels" && catalogOwner == "beichen") ||
            (module == "workbench_channels" && catalogOwner == "workbench"), "public_model_bindings_catalog_forbidden")
        val failure = AtomicReference<String?>()
        val latch = CountDownLatch(1)
        val callback: (JSONObject?, String?) -> Unit = { value, error ->
            try {
                publicNativeFence(nativeOwner, identity)
                ensure(error == null && value != null && !value.has("_host_error"),
                    "public_model_bindings_original_catalog_unavailable")
                // JNI stays inside the owning process. Never retain the full DTO in a report.
                publicBindingsCall("public_model_bindings_project_json", catalogOwner, value!!.toString())
            } catch (_: Throwable) {
                failure.set("public_model_bindings_catalog_projection_unavailable")
            } finally { latch.countDown() }
        }
        onMain {
            publicNativeFence(nativeOwner, identity)
            ownerCall("requestModule", module, "catalog.snapshot", JSONObject(), callback)
        }
        ensure(latch.await(90, TimeUnit.SECONDS), "public_model_bindings_original_catalog_timeout")
        ensure(failure.get() == null, "public_model_bindings_catalog_projection_unavailable")
        publicNativeFence(nativeOwner, identity)
    }

    fun diagnostic(operation: String, payload: JSONObject = JSONObject()): JSONObject {
        val reply = JSONObject(nativeProbe?.callAttr("__call__", operation, payload.toString())?.toString()
            ?: throw Failure("test_probe_not_initialized"))
        ensure(reply.optBoolean("ok"), reply.optString("error_code", "original_probe_failed"))
        return reply
    }

    fun stopOwnedRuns(seconds: Long = 10): JSONObject {
        ownedStopEvidence?.takeIf { it.optBoolean("quiescent") }?.let { return JSONObject(it.toString()) }
        ensure(seconds in 1..15, "owned_stop_wait_invalid")
        val deadline = SystemClock.elapsedRealtime() + seconds * 1000L
        var last = JSONObject().put("ok", false).put("quiescent", false)
        while (SystemClock.elapsedRealtime() < deadline) {
            last = JSONObject(nativeProbe?.callAttr("__call__", "stop_owned", "{}")?.toString()
                ?: throw Failure("test_probe_not_initialized"))
            if (last.optBoolean("quiescent") || !last.optBoolean("ok") || last.optBoolean("cleanup_unknown")) {
                ownedStopEvidence = JSONObject(last.toString())
                return last
            }
            SystemClock.sleep(250)
        }
        return last.put("quiescent", false).put("stop_wait_expired", true)
            .put("observer_guard_retained", true).also { ownedStopEvidence = JSONObject(it.toString()) }
    }

    /** Original Main cancellation, fenced by both the exact Run and session. */
    fun requestMaintenanceOwnedCancel(session: String, run: String): String = onMain {
        ensure(session.length in 1..128 && Regex("run_[a-f0-9]{32}").matches(run), "owned_cancel_identifiers_invalid")
        val state = snapshot()
        val matches = field(state, "activeRunId") == run && field(owner(), "activeRunSessionId") == session
        val unavailable = field(state, "busy") != false || field(owner(), "closing") != false ||
            field(state, "identityBusy") != false
        val requested = matches && !unavailable
        if (requested) ownerCall("cancelActive")
        JSONObject().put("source", "original_Main_owner").put("requested", requested)
            .put("native_run_matches", matches).put("native_busy", unavailable).toString()
    }

    fun readMaintenanceShutdownReceipt(): String = onMain {
        val state = snapshot()
        val idle = field(state, "busy") == false && field(state, "activeRunId") == null &&
            field(state, "pendingInteraction") == null && field(state, "identityBusy") == false &&
            field(owner(), "closing") == false && field(owner(), "executionDemand") == null
        JSONObject().put("source", "original_Main_owner").put("idle", idle).toString()
    }

    fun readonly(includeFormalHistory: Boolean = true): JSONObject {
        val values = JSONObject()
            .put("beichen", module("channels", "catalog.snapshot"))
            .put("workbench", module("workbench_channels", "catalog.snapshot"))
            .put("persona", module("persona", "snapshot"))
            .put("active", module("persona", "proposals", JSONObject().put("collection", "active").put("limit", 10).put("offset", 0)))
            .put("history", module("persona", "proposals", JSONObject().put("collection", "history").put("limit", 10).put("offset", 0)))
            .put("sequence", module("sequence", "management.snapshot"))
            .put("formal", module("formal_memory", "snapshot"))
            .put("formal_history", if (includeFormalHistory) module("formal_memory", "list", JSONObject().put("limit", 25).put("offset", 0)) else JSONObject.NULL)
            .put("automatic", module("formal_memory", "automatic.status"))
        return diagnostic("readonly", values)
    }

    fun module(name: String, operation: String, payload: JSONObject = JSONObject(), execution: Boolean = false): JSONObject {
        val result = AtomicReference<JSONObject?>()
        val failure = AtomicReference<String?>()
        val latch = CountDownLatch(1)
        val callback: (JSONObject?, String?) -> Unit = { value, error -> result.set(value); failure.set(error); latch.countDown() }
        onMain { ownerCall(if (execution) "requestExecutionModule" else "requestModule", name, operation, payload, callback) }
        if (!latch.await(90, TimeUnit.SECONDS)) {
            moduleWaitEvidence = blockedThreadMetadata().put("module", name).put("operation", operation)
            throw Failure("original_module_reply_timeout")
        }
        // Original error messages may include user text: expose only a fixed code.
        ensure(failure.get() == null, "original_module_request_rejected")
        val reply = result.get() ?: throw Failure("original_module_reply_missing")
        ensure(!reply.has("_host_error"), "original_module_owner_rejected")
        return reply
    }

    private fun blockedThreadMetadata(): JSONObject = try {
        // Test-only code positions, never frame locals, source lines or user data.
        val python = Python.getInstance()
        val namespace = python.getModule("builtins").callAttr("dict")
        python.getModule("builtins").callAttr("exec", """
import sys, json, re
frames = []
for frame in list(sys._current_frames().values())[:32]:
    stack = []
    while frame is not None and len(stack) < 16:
        code = frame.f_code
        filename = code.co_filename.replace(chr(92), '/').rsplit('/', 1)[-1]
        name = code.co_name
        stack.append({'file': filename if re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', filename) else 'python',
                      'function': name if re.fullmatch(r'[A-Za-z0-9_<>]{1,100}', name) else 'python',
                      'line': frame.f_lineno})
        frame = frame.f_back
    frames.append(stack)
result = json.dumps({'source': 'test_only_python_code_positions', 'threads': frames,
                     'frame_locals_recorded': False, 'source_lines_recorded': False})
""".trimIndent(), namespace)
        JSONObject(namespace.callAttr("get", "result").toString())
    } catch (_: Throwable) {
        JSONObject().put("source", "test_only_python_code_positions").put("capture_failed", true)
    }

    fun identityReady(): Boolean = onMain {
        val identity = ownerCall("currentIdentity") as JSONObject
        ensure(!identity.optBoolean("backup_confirmation_required"), "backup_confirmation_required")
        identity.optBoolean("authenticated") && identity.optBoolean("formal_ready") && field(snapshot(), "identityBusy") == false
    }

    fun ensureIdle() = onMain {
        val state = snapshot()
        ensure(field(state, "busy") == false && field(state, "activeRunId") == null &&
            field(state, "pendingInteraction") == null && field(state, "identityBusy") == false, "original_owner_not_idle")
    }

    fun selectedSession(): String = onMain { field(field(snapshot(), "selectedConversation")!!, "sessionId") as String }

    fun newSession(token: String): String = onMain {
        ensureIdle()
        ownerCall("newConversation")
        val session = field(field(snapshot(), "selectedConversation")!!, "sessionId") as String
        ensure(ownerCall("renameConversation", session, "Maintenance ${token.take(8)}") == true, "test_conversation_rename_failed")
        session
    }

    fun selectSession(session: String) = onMain { ownerCall("selectConversation", session); Unit }

    fun submit(session: String, prompt: String) = onMain {
        ownedStopEvidence = null
        ensure(selectedSession() == session, "test_conversation_selection_changed")
        val root = activity().window.decorView
        val input = descendants(root).singleOrNull { it.isShown && it.tag == "chat:input" } as? EditText
            ?: throw Failure("original_chat_input_missing")
        val send = descendants(root).singleOrNull { it.isShown && it.tag == "chat:send" }
            ?: throw Failure("original_chat_send_missing")
        ensure(input.isEnabled && send.isEnabled, "original_chat_controls_not_ready")
        input.setText(prompt)
        ensure(send.performClick(), "original_chat_submit_not_clicked")
    }

    fun ensureNoPendingAttachments() = onMain {
        val port = field(owner(), "userAttachmentPort") as MobileUserAttachmentPort
        ensure(port.snapshot().isEmpty() && !port.hasPendingPicker(), "pdf_existing_attachment_selection_not_empty")
    }

    fun submitPickedPdfWhenReady(session: String, prompt: String, picked: JSONObject, seconds: Long = 30): JSONObject {
        ensure(android.os.Looper.myLooper() != android.os.Looper.getMainLooper(), "pdf_submit_wait_requires_worker")
        ensure(seconds in 1..30, "pdf_submit_wait_budget_invalid")
        val started = SystemClock.elapsedRealtime()
        val deadline = started + seconds * 1000L
        pdfSubmitWaitEvidence = null
        var observations = 0
        while (SystemClock.elapsedRealtime() < deadline) {
            val clicked = onMain {
                ensure(selectedSession() == session, "test_conversation_selection_changed")
                val current = readPickedPdfReceipt(picked.getString("filename"), picked.getLong("size_bytes"), picked.getString("sha256"))
                ensure(current.getString("token") == picked.getString("token"), "pdf_original_native_copy_changed")
                val state = snapshot()
                ensure(field(state, "activeRunId") == null && field(state, "pendingInteraction") == null,
                    "pdf_unexpected_run_before_submit")
                val nativeOwner = owner()
                val identity = ownerCall("currentIdentity") as JSONObject
                val controls = descendants(activity().window.decorView).filter { it.isShown }.toList()
                val input = controls.singleOrNull { it.tag == "chat:input" } as? EditText
                val send = controls.singleOrNull { it.tag == "chat:send" }
                val evidence = JSONObject().put("source", "original_Main_owner_and_visible_controls")
                    .put("observations", ++observations).put("elapsed_ms", SystemClock.elapsedRealtime() - started)
                    .put("owner_idle", field(state, "busy") == false && field(state, "identityBusy") == false)
                    .put("attachment_idle", field(nativeOwner, "userAttachmentBusy") == false)
                    .put("owner_open", field(nativeOwner, "closing") == false)
                    .put("execution_idle", field(nativeOwner, "executionDemand") == null)
                    .put("channel_idle", field(nativeOwner, "channelMutationPending") == false)
                    .put("identity_ready", identity.optBoolean("authenticated") && identity.optBoolean("formal_ready"))
                    .put("input_enabled", input?.isEnabled == true).put("send_enabled", send?.isEnabled == true)
                    .put("same_session_and_pdf", true).put("click_attempted", false)
                val ready = listOf("owner_idle", "attachment_idle", "owner_open", "execution_idle", "channel_idle",
                    "identity_ready", "input_enabled", "send_enabled").all { evidence.getBoolean(it) }
                evidence.put("ready", ready)
                pdfSubmitWaitEvidence = evidence
                if (!ready || SystemClock.elapsedRealtime() >= deadline) return@onMain false
                // Copy metadata precedes the owner's posted completion. Observe that completion;
                // check and click in one main callback, without changing any native readiness flag.
                evidence.put("click_attempted", true)
                submit(session, prompt)
                true
            }
            if (clicked) return pdfSubmitWaitEvidence()!!
            SystemClock.sleep(100)
        }
        pdfSubmitWaitEvidence?.put("timed_out", true)
        throw Failure("pdf_original_chat_submit_readiness_timeout")
    }

    fun readPickedPdfReceipt(filename: String, size: Long, sha256: String): JSONObject = onMain {
        val port = field(owner(), "userAttachmentPort") as MobileUserAttachmentPort
        val item = port.snapshot().singleOrNull() ?: throw Failure("pdf_exactly_one_native_copy_required")
        ensure(!port.hasPendingPicker() && item.filename == filename && item.size == size && item.sha256 == sha256 &&
            Regex("[a-f0-9]{32}").matches(item.token) && item.file.name == "${item.token}.pdf",
            "pdf_original_native_copy_metadata_mismatch")
        JSONObject().put("token", item.token).put("name", item.file.name).put("filename", item.filename)
            .put("size_bytes", item.size).put("sha256", item.sha256)
    }

    fun selectActualPdf(filename: String, token: String, deadline: Long, phase: (String) -> Unit) {
        ensureNoPendingAttachments()
        RegisteredAttachmentReadProbe(instrumentation, activity, { action -> onMain { action() } }, phase,
            { throw Failure(it) }, { throw Failure("pdf_picker_must_not_create_session") },
            { _, _, _ -> throw Failure("pdf_picker_must_not_submit") },
            { _, _, _ -> throw Failure("pdf_picker_must_not_run_storage_actions") },
            JSONObject().put("token", token.replace("-", "")))
            .selectActualDocuments(listOf(filename), deadline)
    }

    fun awaitRun(session: String, seconds: Long): String {
        val deadline = SystemClock.elapsedRealtime() + seconds * 1000
        while (SystemClock.elapsedRealtime() < deadline) {
            val ids = diagnostic("runs", JSONObject().put("session_id", session)).getJSONArray("run_ids")
            ensure(ids.length() <= 1, "more_than_one_test_run_admitted")
            if (ids.length() == 1) return ids.getString(0)
            SystemClock.sleep(250)
        }
        throw Failure("original_chat_run_not_admitted")
    }

    fun awaitDelivery(session: String, run: String, seconds: Long): JSONObject {
        val deadline = SystemClock.elapsedRealtime() + seconds * 1000
        var last = JSONObject()
        while (SystemClock.elapsedRealtime() < deadline) {
            last = diagnostic("run", JSONObject().put("session_id", session).put("run_id", run))
            if (last.optBoolean("final_acked") && last.optBoolean("ui_final_hashes_match") &&
                last.optBoolean("actual_provider_correlated") && last.getInt("ui_receipt_count") == last.getInt("final_count")) return last
            if (last.optString("status") in setOf("failed", "cancelled", "canceled", "interrupted"))
                throw Failure("original_run_terminal_without_delivered_final")
            SystemClock.sleep(500)
        }
        throw Failure("original_m01_provider_ui_ack_timeout")
    }

    /** Python sees only hashes of original HUB text and original ACK target IDs. */
    fun readMaintenanceUiReceipt(session: String, responseIdsJson: String): String = onMain {
        val identity = ownerCall("currentIdentity") as JSONObject
        ensure(identity.optBoolean("authenticated") && identity.optBoolean("formal_ready"), "ui_receipt_identity_unavailable")
        ensure(session.length in 1..128, "ui_receipt_session_invalid")
        val ids = JSONArray(responseIdsJson)
        ensure(ids.length() in 0..64, "ui_receipt_budget_invalid")
        val store = field(owner(), "conversationStore")!!
        synchronized(store) {
            val db = store.javaClass.getDeclaredMethod("getDb").apply { isAccessible = true }.invoke(store) as SQLiteDatabase
            val originalRoot = File(identity.getString("identity_directory")).canonicalFile
            ensure(db.isOpen && File(db.path).canonicalFile == File(originalRoot, "ui/conversations.sqlite3").canonicalFile,
                "ui_receipt_database_scope_changed")
            val projection = (store as ConversationStore).projection(session)
            val metadata = field(projection, "metadata")!!
            ensure(field(metadata, "sessionId") == session, "ui_receipt_session_missing")
            val messages = field(projection, "messages") as List<*>
            val hashes = JSONArray()
            messages.forEach { message ->
                if (field(message!!, "role").toString() == "HUB") hashes.put(textSha(field(message, "text") as String))
            }
            val receipts = JSONObject()
            for (index in 0 until ids.length()) {
                val id = ids.getString(index)
                ensure(Regex("[A-Za-z0-9_.:-]{1,160}").matches(id) && !receipts.has(id), "ui_receipt_response_invalid")
                db.rawQuery("SELECT session_id FROM ui_deliveries WHERE response_id=?", arrayOf(id)).use { cursor ->
                    receipts.put(id, if (cursor.moveToFirst()) cursor.getString(0) else JSONObject.NULL)
                }
            }
            JSONObject().put("source", "original_ConversationStore").put("session_id", session)
                .put("hidden", field(metadata, "hidden")).put("message_count", messages.size)
                .put("hub_text_sha256", hashes).put("receipts", receipts).toString()
        }
    }

    fun readMaintenanceOwnedSessionReceipt(session: String, token: String): String = onMain {
        ensure(java.util.UUID.fromString(token).toString() == token, "owned_session_token_invalid")
        val receipt = JSONObject(readMaintenanceUiReceipt(session, "[]"))
        val store = field(owner(), "conversationStore") as ConversationStore
        receipt.put("test_label_matches", store.projection(session).metadata.label == "Maintenance ${token.take(8)}").toString()
    }

    private fun owner(): Any = field(activity(), "owner") ?: throw Failure("original_native_owner_missing")
    private fun snapshot(): Any = ownerCall("snapshot") ?: throw Failure("original_native_snapshot_missing")
    private fun ownerCall(name: String, vararg args: Any): Any? {
        ensure(name in setOf("currentIdentity", "snapshot", "requestModule", "requestExecutionModule", "newConversation", "renameConversation", "selectConversation", "cancelActive"),
            "unapproved_native_owner_method")
        val owner = owner()
        val method = owner.javaClass.declaredMethods.singleOrNull { it.name == name && it.parameterCount == args.size }
            ?: throw Failure("original_native_owner_method_missing")
        method.isAccessible = true
        return method.invoke(owner, *args)
    }
    private fun field(value: Any, name: String): Any? = value.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(value)
    private fun descendants(view: View): Sequence<View> = sequence {
        yield(view)
        if (view is ViewGroup) for (index in 0 until view.childCount) yieldAll(descendants(view.getChildAt(index)))
    }
    private fun <T> onMain(block: () -> T): T {
        if (android.os.Looper.myLooper() == android.os.Looper.getMainLooper()) return block()
        val result = AtomicReference<T>()
        val failure = AtomicReference<Throwable?>()
        instrumentation.runOnMainSync { try { result.set(block()) } catch (error: Throwable) { failure.set(error) } }
        failure.get()?.let { throw it }
        return result.get()
    }
    private fun textSha(value: String): String = MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.UTF_8))
        .joinToString("") { "%02x".format(it) }
    private fun ensure(value: Boolean, code: String) { if (!value) throw Failure(code) }
}
