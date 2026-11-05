package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.app.UiAutomation
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Test APK only. The human unlocks the real registered identity in MainActivity. */
class MaintenanceRegisteredInstrumentation : Instrumentation() {
    private val activity = AtomicReference<MainActivity?>()
    private var arguments = Bundle()
    private var phase = "registered_runner_start"
    private var probe: RegisteredMaintenanceProbe? = null
    private val report = JSONObject().put("passed", false).put("coverage", "registered_current_owner_selected_batch")
        .put("identity_recreated", false).put("credential_input", false).put("core_permissions_changed", false)
        .put("model_request_rewrite", false).put("test_records_and_audit_retained", true)

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        this.arguments = arguments ?: Bundle()
        start()
    }

    override fun callActivityOnResume(value: Activity) {
        super.callActivityOnResume(value)
        if (value is MainActivity) activity.set(value)
    }

    override fun onStart() {
        if (arguments.getString("batch") == "public_model_bindings") {
            runPublicModelBindings()
            return
        }
        // Keep identical flags for every access. The default getter reconnects
        // UiAutomation with flags=0 and suppresses real Android accessibility.
        getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        val batch = arguments.getString("batch", "readonly") ?: "readonly"
        val token = arguments.getString("evidenceToken").orEmpty()
        val unlockSeconds = arguments.getString("unlockSeconds", "180")?.toLongOrNull() ?: 0
        val liveSeconds = arguments.getString("liveSeconds", "300")?.toLongOrNull() ?: 0
        val authorBatches = setOf("author_tool", "author_ability", "standalone_skill", "standalone_mcp", "full_materials")
        val newBatch = batch in authorBatches || batch == "phone_alarm"
        val fullSourceOptions = setOf("allowFullSourceReproduction", "allowUnboundedModelRequests", "observeUntilTerminal")
        val fullSourceReproduction = arguments.keySet().any { it in fullSourceOptions }
        var previousSession: String? = null
        var preparedAccessibility: SyntheticAccessibilityPreparation.Prepared? = null
        try {
            requireSafe(Build.VERSION.SDK_INT >= 26 && (batch in setOf("readonly", "live_chat", "channel_title", "daily_event", "pdf_knowledge", "selected_daily_event") || newBatch), "batch_not_available")
            requireSafe(arguments.getString("userReadyToUnlock") == "true" && arguments.getString("acknowledgeProcessRestart") == "true",
                "explicit_registered_native_unlock_consent_required")
            requireSafe(arguments.keySet().all { it in setOf("batch", "evidenceToken", "unlockSeconds", "liveSeconds",
                "userReadyToUnlock", "acknowledgeProcessRestart", "allowLive", "expectedChannelId", "expectedModelId",
                "expectedCatalogSha256", "maxRequests", "allowChannelMutation", "acceptCurrentCutoff", "allowAuthoring",
                "allowPhoneAlarm", "allowMcpFixture", "mcpEndpoint", "alarmHour", "alarmMinute",
                "allowFullSourceReproduction", "allowUnboundedModelRequests", "observeUntilTerminal",
                "inspectMaterialRunId", "materialOriginalToken", "resumeOriginalToken", "resumeRunIds", "resumeFailedRunId",
                "allowKnowledgeWrite", "pdfFilename", "pdfSizeBytes", "pdfSha256", "allowSelectedFormal", "sourceRunId", "sourceMemoryId",
                "rebindPreparedAccessibility") }, "unknown_runner_argument_rejected")
            requireSafe(!arguments.containsKey("rebindPreparedAccessibility") ||
                batch == "readonly" && arguments.getString("rebindPreparedAccessibility") == "true",
                "prepared_accessibility_rebind_readonly_opt_in_required")
            requireSafe(unlockSeconds in 30..300 && liveSeconds in 60..600 && UUID.fromString(token).toString() == token,
                "bounded_runner_options_invalid")
            requireSafe(!fullSourceReproduction || (batch == "daily_event" &&
                fullSourceOptions.all { arguments.getString(it) == "true" } &&
                arguments.getString("allowLive") == "true" && arguments.getString("acceptCurrentCutoff") == "true" &&
                !arguments.containsKey("maxRequests")), "explicit_full_source_unbounded_terminal_observation_consent_required")
            if (arguments.keySet().any { it in setOf("resumeOriginalToken", "resumeRunIds", "resumeFailedRunId") }) {
                val counts = if (batch == "author_tool") 1..3 else if (batch == "standalone_skill") 2..2 else 0..0
                val original = arguments.getString("resumeOriginalToken").orEmpty()
                val runs = arguments.getString("resumeRunIds").orEmpty().split(',')
                requireSafe(batch in setOf("author_tool", "standalone_skill") && UUID.fromString(original).toString() == original && original != token &&
                    runs.size in counts && runs.toSet().size == runs.size && runs.all { Regex("run_[a-f0-9]{32}").matches(it) } &&
                    if (batch == "standalone_skill") Regex("run_[a-f0-9]{32}").matches(arguments.getString("resumeFailedRunId").orEmpty())
                    else !arguments.containsKey("resumeFailedRunId"), "explicit_author_continuation_identifiers_required")
            }
            if (arguments.containsKey("inspectMaterialRunId") || arguments.containsKey("materialOriginalToken")) {
                requireSafe(batch == "readonly" && Regex("run_[a-f0-9]{32}").matches(arguments.getString("inspectMaterialRunId").orEmpty())
                    && UUID.fromString(arguments.getString("materialOriginalToken")).toString() == arguments.getString("materialOriginalToken"),
                    "retained_material_readonly_identifiers_required")
            }
            requireSafe(arguments.keySet().none { it in setOf("loginPassword", "configPath", "desktopSource", "credentialValue", "sessionSecretInput") },
                "credential_or_desktop_input_forbidden")
            if (batch in setOf("live_chat", "daily_event", "pdf_knowledge", "selected_daily_event") || newBatch) requireSafe(arguments.getString("allowLive") == "true", "explicit_live_call_consent_required")
            if (batch != "readonly") requireSafe(
                Regex("[A-Za-z0-9_.:-]{1,160}").matches(arguments.getString("expectedChannelId").orEmpty()) &&
                    Regex("[A-Za-z0-9_.:-]{1,160}").matches(arguments.getString("expectedModelId").orEmpty()) &&
                    Regex("[a-f0-9]{64}").matches(arguments.getString("expectedCatalogSha256").orEmpty()) &&
                    (fullSourceReproduction || (arguments.getString("maxRequests")?.toIntOrNull() ?: 0) in 1..64),
                "exact_registered_source_and_request_cap_required")
            requireSafe(batch in authorBatches || !arguments.containsKey("allowAuthoring"), "unrequested_authoring_option")
            requireSafe(batch == "selected_daily_event" || arguments.keySet().none { it in setOf("allowSelectedFormal", "sourceRunId", "sourceMemoryId") },
                "unrequested_selected_formal_options")
            if (batch == "selected_daily_event") requireSafe(arguments.getString("allowSelectedFormal") == "true" &&
                Regex("run_[a-f0-9]{32}").matches(arguments.getString("sourceRunId").orEmpty()) &&
                (!arguments.containsKey("sourceMemoryId") || arguments.getString("sourceMemoryId").orEmpty().length in 1..160) &&
                (arguments.getString("maxRequests")?.toIntOrNull() ?: 0) in 1..10 &&
                arguments.keySet().none { it in setOf("allowChannelMutation", "acceptCurrentCutoff") },
                "explicit_single_source_receipt_consent_and_total_cap_required")
            requireSafe(batch == "pdf_knowledge" || arguments.keySet().none { it in setOf("allowKnowledgeWrite", "pdfFilename", "pdfSizeBytes", "pdfSha256") },
                "unrequested_pdf_knowledge_options")
            if (batch == "pdf_knowledge") requireSafe(arguments.getString("allowKnowledgeWrite") == "true" &&
                Regex("[A-Za-z0-9_.-]{1,100}\\.pdf").matches(arguments.getString("pdfFilename").orEmpty()) &&
                (arguments.getString("pdfSizeBytes")?.toLongOrNull() ?: 0) in 1..(4 * 1024 * 1024) &&
                Regex("[a-f0-9]{64}").matches(arguments.getString("pdfSha256").orEmpty()) &&
                (arguments.getString("maxRequests")?.toIntOrNull() ?: 0) in 1..12 &&
                arguments.keySet().none { it in setOf("allowChannelMutation", "acceptCurrentCutoff") },
                "explicit_one_pdf_one_knowledge_consent_and_fixture_required")
            requireSafe(batch == "phone_alarm" || arguments.keySet().none { it in setOf("allowPhoneAlarm", "alarmHour", "alarmMinute") },
                "unrequested_phone_alarm_options")
            requireSafe(batch == "standalone_mcp" || arguments.keySet().none { it in setOf("allowMcpFixture", "mcpEndpoint") },
                "unrequested_mcp_options")
            if (newBatch) requireSafe(arguments.keySet().none { it in setOf("allowChannelMutation", "acceptCurrentCutoff") },
                "unrequested_original_batch_options")
            if (batch in authorBatches) requireSafe(arguments.getString("allowAuthoring") == "true", "explicit_model_authoring_consent_required")
            if (batch == "phone_alarm") requireSafe(arguments.getString("allowPhoneAlarm") == "true" &&
                (arguments.getString("alarmHour")?.toIntOrNull() ?: -1) in 0..23 &&
                (arguments.getString("alarmMinute")?.toIntOrNull() ?: -1) in 0..59, "explicit_phone_alarm_time_consent_required")
            if (batch == "standalone_mcp") {
                val endpoint = Regex("http://127\\.0\\.0\\.1:([0-9]{4,5})/maintenance/${Regex.escape(token)}/mcp")
                    .matchEntire(arguments.getString("mcpEndpoint").orEmpty())
                requireSafe(arguments.getString("allowMcpFixture") == "true" &&
                    (endpoint?.groupValues?.get(1)?.toIntOrNull() ?: 0) in 1024..65535, "explicit_exact_loopback_mcp_fixture_required")
            }
            if (batch == "readonly") requireSafe(arguments.keySet().none { it in setOf("allowLive", "allowChannelMutation", "acceptCurrentCutoff") },
                "readonly_effect_options_forbidden")
            if (batch == "channel_title") requireSafe(arguments.getString("allowChannelMutation") == "true" &&
                arguments.getString("allowLive") != "true", "explicit_reversible_channel_save_consent_required")
            if (batch == "daily_event") requireSafe(arguments.getString("acceptCurrentCutoff") == "true",
                "explicit_current_cutoff_consent_required")
            setPhase("launch_original_main_for_human_unlock")
            targetContext.startActivity(Intent(Intent.ACTION_MAIN).setClass(targetContext, MainActivity::class.java)
                .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
            await(15, "original_main_activity_missing") { activity.get() != null }
            probe = RegisteredMaintenanceProbe(this) { activity.get() ?: throw RegisteredMaintenanceProbe.Failure("original_main_activity_missing") }
            setPhase("waiting_for_original_human_unlock")
            await(unlockSeconds, "original_human_unlock_timeout") { probe!!.identityReady() }
            probe!!.ensureIdle()
            if (arguments.getString("rebindPreparedAccessibility") == "true") {
                preparedAccessibility = SyntheticAccessibilityPreparation.rebind(this, report, true)
                requireSafe(report.getJSONObject("accessibility_preparation").opt("passed") == true, "prepared_accessibility_native_rebind_required")
            }
            previousSession = probe!!.selectedSession()
            probe!!.initialize()
            setPhase("current_registered_readonly_catalogs")
            report.put("readonly", probe!!.readonly(includeFormalHistory = batch == "readonly" && !arguments.containsKey("inspectMaterialRunId")))
            if (arguments.containsKey("inspectMaterialRunId") || arguments.containsKey("materialOriginalToken")) {
                setPhase("readonly_retained_material_receipts")
                val retained = RegisteredMaintenanceAuthorDriver(this, probe!!) { setPhase(it) }
                    .inspectRetainedMaterial(arguments.getString("materialOriginalToken")!!, arguments.getString("inspectMaterialRunId")!!)
                report.put("retained_materials", retained)
                requireSafe(retained.optBoolean("passed"), retained.optString("error_code", "retained_material_verification_failed"))
            }
            if (batch == "live_chat") {
                setPhase("original_execution_owner_prepare")
                probe!!.module("formal_memory", "snapshot", execution = true)
                val expected = JSONObject().put("channel_id", arguments.getString("expectedChannelId").orEmpty())
                    .put("model_id", arguments.getString("expectedModelId").orEmpty())
                    .put("catalog_sha256", arguments.getString("expectedCatalogSha256").orEmpty())
                    .put("max_requests", arguments.getString("maxRequests", "3")?.toIntOrNull() ?: 0)
                report.put("live_dispatch_guard", probe!!.diagnostic("begin_live", expected))
                val session = probe!!.newSession(token)
                probe!!.diagnostic("register_session", JSONObject().put("session_id", session))
                setPhase("one_original_registered_chat")
                probe!!.submit(session, "Maintenance acceptance ${token.take(8)}. Reply with exactly one short Chinese sentence confirming receipt. Do not use tools, web, files, delegation, or background work.")
                val run = probe!!.awaitRun(session, 30)
                report.put("run_id", run).put("test_session_id", session)
                setPhase("original_provider_m01_and_native_ui_ack")
                report.put("live_chat", probe!!.awaitDelivery(session, run, liveSeconds))
                probe!!.ensureIdle()
            }
            if (batch in setOf("channel_title", "daily_event", "pdf_knowledge")) {
                val partial = org.json.JSONArray()
                if (batch == "daily_event") report.put("daily_event_partial_evidence", partial)
                val result = RegisteredMaintenanceBatchDriver(this, probe!!, retainEvidence = {
                    if (fullSourceReproduction) {
                        if (partial.length() < 48) partial.put(it)
                        else report.put("omitted_daily_partial_evidence_count", report.optInt("omitted_daily_partial_evidence_count") + 1)
                    } else {
                        requireSafe(partial.length() < 16, "daily_partial_evidence_budget_exceeded")
                        partial.put(it)
                    }
                }) { setPhase(it) }.run(batch, token, arguments)
                report.put(batch, result)
                if (fullSourceReproduction) requireSafe(result.optBoolean("passed"),
                    result.optString("error_code", "full_source_original_terminal_unsuccessful"))
                if (batch == "pdf_knowledge") requireSafe(result.optBoolean("passed"),
                    result.optString("error_code", "registered_pdf_batch_failed"))
            }
            if (newBatch) {
                val result = RegisteredMaintenanceAuthorDriver(this, probe!!) { setPhase(it) }.run(batch, token, arguments)
                report.put(batch, result)
                requireSafe(result.optBoolean("passed"), result.optString("error_code", "registered_author_batch_failed"))
            }
            if (batch == "selected_daily_event") {
                val partial = org.json.JSONArray()
                report.put("selected_daily_event_partial_evidence", partial)
                val result = RegisteredSelectedFormalDriver(this, probe!!, retainEvidence = {
                    requireSafe(partial.length() < 8, "selected_partial_evidence_budget_exceeded")
                    partial.put(it)
                }) { setPhase(it) }.run(token, arguments)
                report.put(batch, result)
                requireSafe(result.optBoolean("passed"), result.optString("error_code", "registered_selected_formal_failed"))
            }
            report.put("preservation_and_usage", probe!!.diagnostic("finish"))
            report.put("passed", true)
        } catch (error: Throwable) {
            report.put("passed", false).put("error_code", when (error) {
                is RegisteredMaintenanceProbe.Failure -> error.code
                else -> "registered_native_runner_failed"
            }).put("error_type", error.javaClass.simpleName).put("failure_phase", phase)
            if (fullSourceReproduction && !report.has("daily_event")) report
                .put("failure_classification", "test_native_observation_failure_not_original_task_failure")
                .put("original_task_failed_claimed", false)
            try { report.put("preservation_and_usage", probe?.diagnostic("finish")) } catch (_: Throwable) { }
        } finally {
            try {
                if (probe != null) {
                    if (fullSourceReproduction) {
                        // Never call the standard seal/cancel path for this mode.
                        // Even an unexpected collector exception holds the process
                        // until original work is proven terminal and quiescent.
                        report.put("test_observer_cleanup", awaitFullSourcePassiveClosure())
                            .put("owned_run_stop_called", false)
                    } else {
                        val stopped = probe!!.stopOwnedRuns()
                        report.put("owned_run_stop", stopped)
                        if (stopped.optBoolean("quiescent")) report.put("test_observer_cleanup", probe!!.diagnostic("close"))
                        else report.put("passed", false).put("observer_cleanup_unknown", true)
                            .put("test_observer_cleanup", JSONObject().put("observer_restored", false).put("observer_guard_retained", true))
                    }
                }
            } catch (_: Throwable) {
                report.put("passed", false).put("observer_cleanup_unknown", true).put("observer_guard_retained", true)
                if (fullSourceReproduction && probe != null) {
                    report.put("test_observer_cleanup", awaitFullSourcePassiveClosure()).put("owned_run_stop_called", false)
                }
            }
            try {
                if (previousSession != null) { probe?.ensureIdle(); probe?.selectSession(previousSession) }
            } catch (_: Throwable) { report.put("previous_selection_restore_pending", true) }
            try { preparedAccessibility?.close() } catch (_: Throwable) {
                report.put("passed", false).put("accessibility_cleanup_unknown", true)
            }
            report.put("batch", batch).put("evidence_token", token).put("android_api", Build.VERSION.SDK_INT)
                .put("module_wait_evidence", probe?.moduleWaitEvidence() ?: JSONObject.NULL)
                .put("phase", phase).put("all_features_validated", false)
            finish(if (report.optBoolean("passed")) Activity.RESULT_OK else Activity.RESULT_CANCELED,
                Bundle().apply { putString("report_json", report.toString()) })
        }
    }

    private fun runPublicModelBindings() {
        val token = arguments.getString("evidenceToken").orEmpty()
        var validToken = false
        report.put("coverage", "public_current_owner_selected_model_bindings").put("outcome", "HOLD")
        try {
            requireSafe(Build.VERSION.SDK_INT >= 26, "public_model_bindings_android_api_unavailable")
            requireSafe(arguments.keySet().all { it in setOf("batch", "evidenceToken", "unlockSeconds",
                "userReadyToUnlock", "acknowledgeProcessRestart") }, "public_model_bindings_fixed_arguments_required")
            requireSafe(arguments.getString("userReadyToUnlock") == "true" &&
                arguments.getString("acknowledgeProcessRestart") == "true", "explicit_registered_native_unlock_consent_required")
            validToken = runCatching { UUID.fromString(token).toString() == token }.getOrDefault(false)
            val unlockSeconds = arguments.getString("unlockSeconds", "180")?.toLongOrNull() ?: 0
            requireSafe(validToken && unlockSeconds in 30..300, "public_model_bindings_bounded_options_invalid")
            probe = RegisteredMaintenanceProbe(this) {
                activity.get() ?: throw RegisteredMaintenanceProbe.Failure("original_main_activity_missing")
            }
            setPhase("public_model_bindings_deny_before_original_main")
            probe!!.preparePublicModelBindings()
            setPhase("public_model_bindings_original_main_human_unlock")
            targetContext.startActivity(Intent(Intent.ACTION_MAIN).setClass(targetContext, MainActivity::class.java)
                .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
            await(15, "original_main_activity_missing") { activity.get() != null }
            await(unlockSeconds, "original_human_unlock_timeout") { probe!!.identityReady() }
            setPhase("public_model_bindings_two_fixed_catalogs")
            val bindings = probe!!.publicModelBindings()
            report.put("public_model_bindings", bindings)
            val available = bindings.optBoolean("exact_binding_fields_available") && !bindings.optBoolean("hold_required", true)
            report.put("passed", available).put("outcome", if (available) "METADATA_AVAILABLE" else "HOLD")
            setPhase("public_model_bindings_complete")
        } catch (error: Throwable) {
            report.remove("public_model_bindings")
            report.put("passed", false).put("outcome", "HOLD")
                .put("error_code", (error as? RegisteredMaintenanceProbe.Failure)?.code ?: "public_model_bindings_unavailable")
                .put("failure_phase", phase)
        } finally {
            // This branch never initialized the maintenance observer or acquired Run ownership.
            val denied = try { probe?.publicModelDenyReceipt() } catch (_: Throwable) { null }
            report.put("model_deny", denied ?: JSONObject().put("ok", false).put("guard_installed", false)
                .put("guard_retained", false).put("blocked_call_count", 0).put("real_provider_calls_allowed", false)
                .put("before_original_bridge_initialization", false))
            if (denied == null || !denied.optBoolean("guard_retained") || denied.optInt("blocked_call_count", -1) != 0) {
                report.remove("public_model_bindings")
                report.put("passed", false).put("outcome", "HOLD")
            }
            report.put("batch", "public_model_bindings").put("evidence_token", if (validToken) token else JSONObject.NULL)
                .put("android_api", Build.VERSION.SDK_INT).put("phase", phase).put("all_features_validated", false)
            finish(if (report.optBoolean("passed")) Activity.RESULT_OK else Activity.RESULT_CANCELED,
                Bundle().apply { putString("report_json", report.toString()) })
        }
    }

    private fun awaitFullSourcePassiveClosure(): JSONObject {
        var previous: String? = null
        while (true) {
            val observed = try { probe!!.diagnostic("observe_quiescence") } catch (error: Throwable) {
                JSONObject().put("quiescent", false).put("cleanup_unknown", true)
                    .put("read_only_quiescence_proven", false).put("error_type", error.javaClass.simpleName)
                    .put("error_code", (error as? RegisteredMaintenanceProbe.Failure)?.code
                        ?.takeIf { it.matches(Regex("[A-Za-z][A-Za-z0-9_.-]{1,160}")) }
                        ?: "full_source_quiescence_observation_unavailable")
            }
            if (RegisteredFullSourceObservationContract.mayRelease(observed)) {
                try {
                    val closed = probe!!.diagnostic("close_observed_quiescent")
                    if (closed.optBoolean("observer_restored")) {
                        report.put("full_source_finish_deferred_until_original_quiescence", false)
                            .put("full_source_finish_quiescence_verified", true)
                            .put("full_source_finish_classification", "original_quiescence_confirmed_no_test_cancel")
                        return closed
                    }
                } catch (error: Throwable) {
                    observed.put("passive_close_error_type", error.javaClass.simpleName)
                }
            }
            report.put("full_source_finish_deferred_until_original_quiescence", true)
                .put("full_source_last_passive_shutdown_observation", observed)
            val current = RegisteredFullSourceObservationContract.signature(observed,
                listOf("quiescent", "cleanup_unknown", "error_code", "passive_close_error_type")) +
                RegisteredFullSourceObservationContract.signature(observed.optJSONObject("formal_cleanup") ?: JSONObject(),
                    listOf("job_state", "formal_run_status"))
            if (current != previous) {
                runCatching { sendStatus(0, Bundle().apply {
                    putString("phase", "full_source_original_quiescence_required")
                    putString("full_source_observation_issue_json", JSONObject().put("classification", "test_observation_hold_not_original_task_failure")
                        .put("original_observation", observed).put("observer_sealed_by_test", false)
                        .put("stop_or_cancel_performed", false).put("finish_deferred_until_original_quiescence", true).toString())
                }) }
                previous = current
            }
            SystemClock.sleep(5000)
        }
    }

    private fun await(seconds: Long, code: String, ready: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + seconds * 1000
        while (SystemClock.elapsedRealtime() < deadline) {
            if (ready()) return
            SystemClock.sleep(250)
        }
        throw RegisteredMaintenanceProbe.Failure(code)
    }
    private fun setPhase(value: String) { phase = value; sendStatus(0, Bundle().apply { putString("phase", value) }) }
    private fun requireSafe(value: Boolean, code: String) { if (!value) throw RegisteredMaintenanceProbe.Failure(code) }
}
