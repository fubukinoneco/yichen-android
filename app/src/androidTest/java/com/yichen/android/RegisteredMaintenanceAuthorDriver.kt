package com.yichen.android

import android.app.Instrumentation
import android.database.sqlite.SQLiteDatabase
import android.os.Bundle
import android.os.Looper
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Test APK only. Objectives enter the ordinary composer; this class never grants or writes a candidate. */
class RegisteredMaintenanceAuthorDriver(
    private val instrumentation: Instrumentation,
    private val facade: RegisteredMaintenanceProbe,
    private val phase: (String) -> Unit,
) {
    private var authorProbe: PyObject? = null
    private var currentPhase = "registered_author_begin"
    private var diagnosticFailure: JSONObject? = null

    fun readMaintenanceOwnedSessionReceipt(session: String, token: String): String =
        facade.readMaintenanceOwnedSessionReceipt(session, token)

    fun inspectRetainedMaterial(token: String, run: String): JSONObject {
        return try {
            facade.ensureIdle()
            initialize()
            diagnostic("inspect_retained_material", JSONObject().put("original_token", token).put("run_id", run))
        } catch (error: Throwable) {
            JSONObject().put("passed", false)
                .put("error_code", if (error is RegisteredMaintenanceProbe.Failure) error.code else "retained_material_native_failed")
                .put("diagnostic_failure", diagnosticFailure ?: JSONObject.NULL)
        }
    }

    fun run(profile: String, token: String, arguments: Bundle): JSONObject {
        val report = JSONObject().put("passed", false).put("profile", profile)
            .put("candidate_code_supplied_by_driver", false).put("core_or_device_permission_injected", false)
            .put("test_records_and_source_retained", true)
        try {
            ensure(profile in setOf("author_tool", "author_ability", "standalone_skill", "standalone_mcp", "full_materials", "phone_alarm"),
                "author_profile_unavailable")
            ensure(arguments.getString("allowLive") == "true", "explicit_author_live_consent_required")
            ensure(UUID.fromString(token).toString() == token, "author_token_invalid")
            if (profile == "phone_alarm") {
                ensure(arguments.getString("allowPhoneAlarm") == "true" && arguments.getString("allowAuthoring") != "true",
                    "explicit_phone_alarm_consent_required")
            } else {
                ensure(arguments.getString("allowAuthoring") == "true" && arguments.getString("allowPhoneAlarm") != "true",
                    "explicit_model_authoring_consent_required")
            }
            ensure((profile == "standalone_mcp") == (arguments.getString("allowMcpFixture") == "true"),
                "explicit_mcp_fixture_consent_required")
            ensure(profile == "standalone_mcp" || !arguments.containsKey("mcpEndpoint"), "unrequested_mcp_endpoint")
            ensure(profile == "phone_alarm" || (!arguments.containsKey("alarmHour") && !arguments.containsKey("alarmMinute")),
                "unrequested_alarm_time")
            val maximum = arguments.getString("maxRequests")?.toIntOrNull() ?: 0
            val seconds = arguments.getString("liveSeconds", "300")?.toLongOrNull() ?: 0
            ensure(maximum in 1..64 && seconds in 60..600, "author_bounded_options_invalid")
            facade.ensureIdle()
            setPhase("original_author_execution_owner_prepare")
            facade.module("formal_memory", "snapshot", execution = true)
            initialize()
            val payload = JSONObject().put("profile", profile).put("token", token)
                .put("channel_id", arguments.getString("expectedChannelId").orEmpty())
                .put("model_id", arguments.getString("expectedModelId").orEmpty())
                .put("catalog_sha256", arguments.getString("expectedCatalogSha256").orEmpty()).put("max_requests", maximum)
            if (profile == "standalone_mcp") payload.put("mcp_endpoint", arguments.getString("mcpEndpoint").orEmpty())
            if (profile == "phone_alarm") {
                payload.put("alarm_hour", arguments.getString("alarmHour")?.toIntOrNull() ?: -1)
                    .put("alarm_minute", arguments.getString("alarmMinute")?.toIntOrNull() ?: -1)
            }
            val originalToken = arguments.getString("resumeOriginalToken")
            if (originalToken != null) {
                payload.put("resume_original_token", originalToken)
                    .put("resume_run_ids", JSONArray(arguments.getString("resumeRunIds").orEmpty().split(',')))
                if (arguments.containsKey("resumeFailedRunId")) payload.put("resume_failed_run_id", arguments.getString("resumeFailedRunId"))
            }
            report.put("original_selected_source_guard", diagnostic(if (originalToken == null) "begin" else "resume", payload))
            val stages = JSONArray()
            report.put("stages", stages)
            for (index in 0 until 6) {
                val plan = diagnostic("plan")
                if (plan.getBoolean("done")) break
                val stage = plan.getString("stage")
                val prompt = plan.getString("prompt")
                ensure(prompt.toByteArray(Charsets.UTF_8).size in 1..(64 * 1024), "author_objective_budget_invalid")
                facade.ensureIdle()
                val session = facade.newSession(originalToken ?: token)
                facade.diagnostic("register_session", JSONObject().put("session_id", session))
                setPhase("original_model_$stage")
                // The human may accept/decline the original confirmation UI. No test port supplies an answer.
                facade.submit(session, prompt)
                val run = facade.awaitRun(session, 30)
                val stageReport = JSONObject().put("stage", stage).put("test_session_id", session).put("run_id", run)
                stages.put(stageReport)
                stageReport.put("original_test_run_binding", diagnostic("bind_run", JSONObject().put("stage", stage).put("run_id", run)))
                stageReport.put("provider_m01_native_ui_ack", facade.awaitDelivery(session, run, seconds))
                facade.ensureIdle()
                setPhase("original_receipt_$stage")
                stageReport.put("actual_author_receipts", diagnostic("verify", JSONObject().put("stage", stage).put("run_id", run)))
            }
            report.put("author_result", diagnostic("finish")).put("passed", true)
        } catch (error: Throwable) {
            report.put("error_code", if (error is RegisteredMaintenanceProbe.Failure) error.code else "registered_author_native_failed")
                .put("error_type", error.javaClass.simpleName).put("failure_phase", currentPhase)
            report.put("diagnostic_failure", diagnosticFailure ?: JSONObject.NULL)
            try { report.put("partial_original_observation", diagnostic("status")) } catch (_: Throwable) { }
        }
        return report
    }

    private fun initialize() {
        val python = Python.getInstance()
        val original = field(facade, "nativeProbe") as? PyObject
            ?: throw RegisteredMaintenanceProbe.Failure("current_original_facade_not_initialized")
        val namespace = python.getModule("builtins").callAttr("dict")
        val source = instrumentation.context.assets.open("registered_maintenance_authoring.py").bufferedReader(Charsets.UTF_8).use { it.readText() }
        ensure(source.toByteArray(Charsets.UTF_8).size in 1..(512 * 1024), "author_test_source_budget_invalid")
        python.getModule("builtins").callAttr("exec", source, namespace)
        namespace.callAttr("get", "initialize").callAttr("__call__", original, this)
        authorProbe = namespace.callAttr("get", "probe_json")
    }

    private fun diagnostic(operation: String, payload: JSONObject = JSONObject()): JSONObject {
        val result = JSONObject(authorProbe?.callAttr("__call__", operation, payload.toString())?.toString()
            ?: throw RegisteredMaintenanceProbe.Failure("author_test_probe_not_initialized"))
        if (!result.optBoolean("ok")) diagnosticFailure = JSONObject().put("operation", operation)
            .put("error_code", result.opt("error_code")).put("error_type", result.opt("error_type"))
            .put("failure_code_positions", result.opt("failure_code_positions") ?: JSONObject.NULL)
            .put("original_tool_journal", result.opt("original_tool_journal") ?: JSONObject.NULL)
        ensure(result.optBoolean("ok"), result.optString("error_code", "original_author_probe_failed"))
        return result
    }

    /** Original native attachment and UI delivery target, never attachment contents or display text. */
    fun readMaintenanceAttachmentReceipt(session: String, response: String, attachmentId: String): String = onMain {
        ensure(session.length in 1..128 && Regex("[A-Za-z0-9_.:-]{1,160}").matches(response)
            && Regex("[A-Za-z0-9_.:-]{1,160}").matches(attachmentId), "material_ui_receipt_identifiers_invalid")
        val identity = JSONObject(facade.readMaintenanceUiReceipt(session, JSONArray().put(response).toString()))
        ensure(identity.getJSONObject("receipts").optString(response) == session, "material_original_ui_ack_missing")
        val ownerMethod = facade.javaClass.getDeclaredMethod("owner").apply { isAccessible = true }
        val owner = ownerMethod.invoke(facade) ?: throw RegisteredMaintenanceProbe.Failure("original_native_owner_missing")
        val nativeIdentity = owner.javaClass.getDeclaredMethod("currentIdentity").apply { isAccessible = true }.invoke(owner) as JSONObject
        val store = field(owner, "conversationStore") ?: throw RegisteredMaintenanceProbe.Failure("original_conversation_store_missing")
        synchronized(store) {
            val db = store.javaClass.getDeclaredMethod("getDb").apply { isAccessible = true }.invoke(store) as SQLiteDatabase
            val originalRoot = File(nativeIdentity.getString("identity_directory")).canonicalFile
            ensure(nativeIdentity.optBoolean("authenticated") && db.isOpen && File(db.path).canonicalFile ==
                File(originalRoot, "ui/conversations.sqlite3").canonicalFile, "material_ui_identity_scope_changed")
            val projection = (store as ConversationStore).projection(session)
            val metadata = field(projection, "metadata")!!
            ensure(field(metadata, "sessionId") == session && field(metadata, "hidden") == false, "material_test_session_not_active")
            val messages = field(projection, "messages") as List<*>
            ensure(messages.size <= 256, "material_ui_message_budget_exceeded")
            val matches = messages.mapNotNull { message -> field(message!!, "attachment") }.filter {
                field(it, "responseId") == response && field(it, "attachmentId") == attachmentId
            }
            ensure(matches.size == 1, "material_original_ui_attachment_not_unique")
            var target: String? = null
            db.rawQuery("SELECT session_id FROM ui_deliveries WHERE response_id=?", arrayOf(response)).use { cursor ->
                if (cursor.moveToFirst()) target = cursor.getString(0)
            }
            ensure(target == session, "material_original_ui_target_changed")
            JSONObject().put("source", "original_ConversationStore").put("session_id", session)
                .put("original_delivery_session", target).put("attachment_id", attachmentId).put("response_id", response)
                .put("original_attachment_count", matches.size).put("size_bytes", field(matches.single(), "sizeBytes")).toString()
        }
    }

    private fun setPhase(value: String) { currentPhase = value; phase(value) }
    private fun field(value: Any, name: String): Any? = value.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(value)
    private fun <T> onMain(block: () -> T): T {
        if (Looper.myLooper() == Looper.getMainLooper()) return block()
        val result = AtomicReference<T>()
        val failure = AtomicReference<Throwable?>()
        instrumentation.runOnMainSync { try { result.set(block()) } catch (error: Throwable) { failure.set(error) } }
        failure.get()?.let { throw it }
        return result.get()
    }
    private fun ensure(value: Boolean, code: String) { if (!value) throw RegisteredMaintenanceProbe.Failure(code) }
}
