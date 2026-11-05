package com.yichen.android

import android.app.Instrumentation
import android.os.Bundle
import android.os.SystemClock
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import org.json.JSONObject
import java.util.UUID

/** Test APK only. One actual SAF PDF, one ordinary Main run, no injected write or grant. */
class RegisteredPdfKnowledgeDriver(
    private val instrumentation: Instrumentation,
    private val facade: RegisteredMaintenanceProbe,
    private val phase: (String) -> Unit,
) {
    private var native: PyObject? = null
    private var currentPhase = "pdf_knowledge_begin"
    private var diagnosticFailure: JSONObject? = null

    fun run(token: String, options: Bundle): JSONObject {
        val report = JSONObject().put("passed", false).put("profile", "pdf_knowledge")
            .put("knowledge_content_supplied_by_driver", false).put("permission_or_confirmation_injected", false)
            .put("test_knowledge_and_sources_retained", true).put("cleanup_delete_performed", false)
        try {
            ensure(options.getString("allowLive") == "true" && options.getString("allowKnowledgeWrite") == "true",
                "explicit_pdf_live_and_knowledge_write_consent_required")
            ensure(UUID.fromString(token).toString() == token, "pdf_token_invalid")
            val filename = options.getString("pdfFilename").orEmpty()
            val size = options.getString("pdfSizeBytes")?.toLongOrNull() ?: 0
            val sha = options.getString("pdfSha256").orEmpty()
            val maximum = options.getString("maxRequests")?.toIntOrNull() ?: 0
            val seconds = options.getString("liveSeconds", "300")?.toLongOrNull() ?: 0
            ensure(Regex("[A-Za-z0-9_.-]{1,100}\\.pdf").matches(filename) && size in 1..(4 * 1024 * 1024)
                && Regex("[a-f0-9]{64}").matches(sha) && maximum in 1..12 && seconds in 60..600,
                "pdf_exact_fixture_and_bounded_options_required")
            facade.ensureIdle()
            facade.ensureNoPendingAttachments()
            setPhase("pdf_original_execution_owner_prepare")
            facade.module("formal_memory", "snapshot", execution = true)
            initialize()
            val plan = diagnostic("begin", JSONObject().put("token", token).put("filename", filename)
                .put("size_bytes", size).put("sha256", sha)
                .put("channel_id", options.getString("expectedChannelId").orEmpty())
                .put("model_id", options.getString("expectedModelId").orEmpty())
                .put("catalog_sha256", options.getString("expectedCatalogSha256").orEmpty())
                .put("max_requests", maximum))
            report.put("original_selected_source_guard", plan)
            val session = facade.newSession(token)
            report.put("test_session_id", session)
            facade.diagnostic("register_session", JSONObject().put("session_id", session))
            setPhase("pdf_one_original_system_picker")
            facade.selectActualPdf(filename, token, SystemClock.elapsedRealtime() + 90_000L) { setPhase(it) }
            val picked = facade.readPickedPdfReceipt(filename, size, sha)
            report.put("picked_native_pdf", picked)
            val prompt = diagnostic("objective").getString("prompt")
            ensure(prompt.toByteArray(Charsets.UTF_8).size in 1..(16 * 1024), "pdf_objective_budget_invalid")
            setPhase("pdf_one_original_main_model_run")
            // The human alone answers any original confirmation UI. No test port supplies it.
            report.put("original_submit_readiness", facade.submitPickedPdfWhenReady(session, prompt, picked))
            val run = facade.awaitRun(session, 30)
            report.put("run_id", run)
            report.put("original_main_attachment_binding", diagnostic("bind_run", JSONObject()
                .put("session_id", session).put("run_id", run).put("picked", picked)))
            setPhase("pdf_original_provider_m01_main_ack")
            report.put("provider_m01_native_ack", facade.awaitDelivery(session, run, seconds))
            facade.ensureIdle()
            facade.ensureNoPendingAttachments()
            setPhase("pdf_one_page_one_knowledge_passive_receipts")
            report.put("actual_pdf_knowledge_receipts", diagnostic("verify")).put("passed", true)
        } catch (error: Throwable) {
            report.put("original_submit_readiness", facade.pdfSubmitWaitEvidence() ?: JSONObject.NULL)
            report.put("error_code", if (error is RegisteredMaintenanceProbe.Failure) error.code else "registered_pdf_native_failed")
                .put("error_type", error.javaClass.simpleName).put("failure_phase", currentPhase)
                .put("diagnostic_failure", diagnosticFailure ?: JSONObject.NULL)
            try { report.put("partial_original_observation", diagnostic("status")) } catch (_: Throwable) { }
        } finally {
            try {
                val stopped = facade.stopOwnedRuns()
                report.put("owned_run_stop", stopped)
                if (!stopped.optBoolean("quiescent")) report.put("passed", false)
                    .put("stop_unconfirmed", true).put("observer_guard_retained", true)
            } catch (_: Throwable) {
                report.put("passed", false).put("stop_unconfirmed", true).put("observer_guard_retained", true)
            }
        }
        return report
    }

    private fun load(python: Python, name: String): PyObject {
        ensure(name in setOf("registered_maintenance_authoring.py", "registered_storage_selection_probe.py",
            "registered_pdf_knowledge_probe.py"), "pdf_test_asset_not_allowed")
        val namespace = python.getModule("builtins").callAttr("dict")
        val source = instrumentation.context.assets.open(name).bufferedReader(Charsets.UTF_8).use { it.readText() }
        ensure(source.toByteArray(Charsets.UTF_8).size in 1..(512 * 1024), "pdf_test_source_budget_invalid")
        python.getModule("builtins").callAttr("exec", source, namespace)
        return namespace
    }

    private fun initialize() {
        val original = facade.javaClass.getDeclaredField("nativeProbe").apply { isAccessible = true }.get(facade) as? PyObject
            ?: throw RegisteredMaintenanceProbe.Failure("pdf_current_original_facade_not_initialized")
        val python = Python.getInstance()
        val journal = load(python, "registered_maintenance_authoring.py")
        journal.callAttr("get", "initialize").callAttr("__call__", original, facade)
        val descriptions = load(python, "registered_storage_selection_probe.py").callAttr("get", "local_document_descriptions")
        val namespace = load(python, "registered_pdf_knowledge_probe.py")
        namespace.callAttr("get", "initialize").callAttr("__call__", original, journal.callAttr("get", "probe_json"), descriptions)
        native = namespace.callAttr("get", "probe_json")
    }

    private fun diagnostic(operation: String, payload: JSONObject = JSONObject()): JSONObject {
        val result = JSONObject(native?.callAttr("__call__", operation, payload.toString())?.toString()
            ?: throw RegisteredMaintenanceProbe.Failure("pdf_test_probe_not_initialized"))
        if (!result.optBoolean("ok")) diagnosticFailure = JSONObject().put("operation", operation)
            .put("error_code", result.opt("error_code")).put("error_type", result.opt("error_type"))
        ensure(result.optBoolean("ok"), result.optString("error_code", "pdf_original_receipt_failed"))
        return result
    }

    private fun setPhase(value: String) { currentPhase = value; phase(value) }
    private fun ensure(value: Boolean, code: String) { if (!value) throw RegisteredMaintenanceProbe.Failure(code) }
}
