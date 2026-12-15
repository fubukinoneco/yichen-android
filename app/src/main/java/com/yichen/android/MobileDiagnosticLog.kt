package com.yichen.android

import android.app.ActivityManager
import android.content.Context
import android.os.Process
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.io.File
import java.nio.file.Files
import java.time.LocalDate
import java.time.Instant
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/** App-only diagnostics: no channel credentials, arguments or conversation bodies. */
internal object MobileDiagnosticLog {
    const val XINGSHI_SCOPE = "xingshi_cloud"
    private var directory: File? = null
    private var ownerDirectory: File? = null
    private var preferences: android.content.SharedPreferences? = null
    private var checkedDay: LocalDate? = null
    private const val MAX_BYTES = 4L * 1024 * 1024
    private const val DETAIL_BYTES = 3L * 1024 * 1024
    private const val INFO_BYTES = MAX_BYTES - 256L * 1024
    private const val RETENTION_DAYS = 7L
    private val dailyName = Regex("(?:formal-)?(\\d{4}-\\d{2}-\\d{2})\\.log")
    private val errorCodes = Regex("\\b(?:HUB|CORE|TASK|LLM|INPUT|OUTPUT|CAPABILITY)-[A-Z0-9-]{1,80}\\b|\\bmobile\\.[a-z0-9_.]{1,140}\\b")
    private val exceptionTypes = Regex("\\b(?:[A-Za-z][A-Za-z0-9_]*\\.)*[A-Za-z][A-Za-z0-9_]*(?:Exception|Error)\\b")
    @Volatile private var xingshiDetailDebug = false
    private var detailLimitDay: LocalDate? = null
    private var normalDropped = 0L
    private var normalWriteFailures = 0L
    private var formalAccepted = 0L
    private var formalPersisted = 0L
    private var formalRejected = 0L
    private var formalDropped = 0L
    private var formalWriteFailures = 0L
    private var formalLastSequence = 0L
    private var formalPythonFailures = 0L
    @Volatile var monitorUi = false

    fun isXingshiDetailDebugEnabled(): Boolean = xingshiDetailDebug

    fun setXingshiDetailDebugEnabled(enabled: Boolean) {
        preferences?.edit()?.putBoolean("xingshi_cloud_detail_debug", enabled)?.apply()
        xingshiDetailDebug = enabled
        record("diagnostic.preference", "scope=$XINGSHI_SCOPE detail_enabled=$enabled")
    }

    private fun ownedDirectory(): File? = directory?.takeIf { dir ->
        dir.isDirectory && !Files.isSymbolicLink(dir.toPath()) &&
            (ownerDirectory == null || dir.canonicalFile.parentFile == ownerDirectory!!.canonicalFile)
    }

    private fun ownedFile(dir: File, file: File): Boolean = file.parentFile?.absoluteFile == dir.absoluteFile &&
        !Files.isSymbolicLink(file.toPath()) && file.canonicalFile.parentFile == dir.canonicalFile

    @Synchronized internal fun pruneExpired(day: LocalDate = LocalDate.now(), force: Boolean = false) {
        try {
            if (!force && checkedDay == day) return
            val dir = ownedDirectory() ?: return
            dir.listFiles()?.forEach { file ->
                val match = dailyName.matchEntire(file.name) ?: return@forEach
                val date = runCatching { LocalDate.parse(match.groupValues[1]) }.getOrNull() ?: return@forEach
                if (date < day.minusDays(RETENTION_DAYS - 1) && file.isFile && ownedFile(dir, file)) file.delete()
            }
            checkedDay = day
        } catch (_: Exception) { /* Cleanup is limited to owned, dated diagnostic files. */ }
    }

    private fun append(event: String, detail: String, scope: String, level: String): Boolean {
        val dir = ownedDirectory() ?: return false
        val day = LocalDate.now()
        pruneExpired(day)
        val file = File(dir, "$day.log")
        if (!ownedFile(dir, file) || (file.exists() && !file.isFile)) return false
        val bytes = "${Instant.now()} level=$level scope=$scope $event $detail\n".toByteArray(Charsets.UTF_8)
        val limit = when (level) { "detail" -> DETAIL_BYTES; "error" -> MAX_BYTES; else -> INFO_BYTES }
        if (file.length() + bytes.size > limit) {
            if (level == "detail") {
                if (detailLimitDay != day) {
                    detailLimitDay = day
                    append("diagnostic.detail_truncated", "scope=$scope detail_limit_bytes=$DETAIL_BYTES", "system", "info")
                }
            } else normalDropped++
            return false
        }
        file.appendBytes(bytes)
        return true
    }

    private val formalTotals = FormalDiagnosticTotals()

    @Synchronized fun recordFormal(value: org.json.JSONObject): Boolean {
        val safe = FormalDiagnosticContract.sanitize(value)
        if (safe == null) { formalRejected++; return false }
        formalTotals.observe(safe)
        val detailed = isXingshiDetailDebugEnabled()
        val summary = FormalDiagnosticContract.isSummary(safe)
        if (!detailed && !summary && !FormalDiagnosticContract.isFailure(safe)) return true
        val persisted = if (summary) formalTotals.summary(FormalDiagnosticContract.basic(safe))
            else if (detailed) safe else FormalDiagnosticContract.basic(safe)
        formalAccepted++
        formalLastSequence = maxOf(formalLastSequence, safe.optLong("diagnostic_sequence"))
        formalPythonFailures = maxOf(formalPythonFailures, safe.optLong("diagnostic_delivery_failures"))
        try {
            val written = append("formal.diagnostic", persisted.toString(), XINGSHI_SCOPE,
                if (FormalDiagnosticContract.isFailure(safe)) "error" else if (summary) "info" else "detail")
            if (!written) { formalDropped++; return false }
            formalPersisted++
            return true
        } catch (_: Exception) { formalWriteFailures++; return false }
    }

    fun capture(value: org.json.JSONObject, scope: String = "system") {
        val keys = setOf("run_id", "invocation_id", "tool_call_id", "capability_id", "llm_name", "tool_name", "status", "phase",
            "error_code", "error_module", "timeout_subtype", "queue_milliseconds", "total_milliseconds",
            "llm_attempt", "llm_error_retryable", "revision", "last_error_code",
            "job_id", "task_kind", "period_key", "run_status", "job_state", "current_step_id",
            "job_revision", "checkpoint_revision", "completed_steps", "total_steps", "failure_code",
            "recovery_required", "recovery_action", "dispatch_state", "beichen_run_id", "receipt_id",
            "organized_through_unix_ms", "startup_abandoned", "cold_start_abandoned", "abandonment_reason",
            "unknown_effects", "retry_at_unix_ms", "last_failure_code",
            "failure_detail_source", "failure_beichen_status", "failure_outer_code",
            "failure_model_error_code", "failure_model_error_module", "failure_model_timeout_subtype",
            "failure_model_llm_error_retryable", "beichen_status", "lease_expires_at_unix_ms",
            "boundary_begin_state", "boundary_required", "process_cleanup_pending",
            "boundary_complete_state", "boundary_cleanup_state", "terminal_exit_state", "process_cleanup_state",
            "last_checked_at_unix_ms", "read_confirmed", "snapshot_confirmed", "completion_snapshot_confirmed")
        var remaining = 256
        fun visit(item: Any?, depth: Int, inheritedScope: String) {
            if (depth > 8 || remaining-- <= 0) return
            if (item is org.json.JSONObject) {
                val currentScope = if (item.optString("job_id").startsWith("xjob_") ||
                    item.optString("formal_run_id").isNotEmpty() || item.optString("category") == "formal") XINGSHI_SCOPE else inheritedScope
                val detailed = currentScope != XINGSHI_SCOPE || isXingshiDetailDebugEnabled()
                val failure = keys.any { key -> (key == "error_code" || key == "failure_code" || key == "last_error_code") &&
                    item.has(key) && !item.isNull(key) && item.optString(key).isNotEmpty() }
                val fields = org.json.JSONObject()
                for (key in keys) if (item.has(key) && !item.isNull(key)) {
                    if (!detailed && key !in FormalDiagnosticContract.basicFields) continue
                    val field = item.opt(key)
                    if (field is Number || field is Boolean || (field is String && field.length <= 160 && !field.contains('\n')))
                        fields.put(key, field)
                }
                if (fields.length() > 0 && (detailed || failure)) record("pipeline", fields.toString(), currentScope,
                    if (failure) "error" else if (currentScope == XINGSHI_SCOPE) "detail" else "info")
                item.keys().forEach { key ->
                    if (key !in setOf("arguments", "input", "output", "messages", "content", "text", "credential", "api_key"))
                        visit(item.opt(key), depth + 1, currentScope)
                }
            } else if (item is org.json.JSONArray) for (index in 0 until item.length().coerceAtMost(64)) visit(item.opt(index), depth + 1, inheritedScope)
        }
        visit(value, 0, scope)
    }

    fun recordBeichenChatTimeout(value: org.json.JSONObject) {
        val safe = BeichenChatTimeoutDiagnosticContract.sanitize(value) ?: return
        record("beichen.chat.model_timeout", safe.toString(), "beichen", "error")
    }

    @Synchronized fun recordToolFlow(value: org.json.JSONObject): Boolean = try {
        val safe = ToolFlowDiagnosticContract.sanitize(value)
        if (safe == null) false else append("tool.flow", safe.toString(), "system", "info")
    } catch (_: Exception) { normalWriteFailures++; false }

    /** Dedicated Server lane: never accepts a request, result DTO or exception. */
    fun recordServerMember(operation: String, ok: Boolean, errorCode: String?) {
        try {
            val safe = ServerMemberDiagnosticContract.project(operation, ok, errorCode) ?: return
            record("server.member.operation", safe.toString(), "server_member", if (ok) "info" else "error")
        } catch (_: Exception) { /* Observations must not change the native call outcome. */ }
    }

    private val workspaceIdentifier = Regex("[A-Za-z0-9_-]{1,256}")
    private val workspaceCode = Regex("(?:(?:workspace|remote|identity|mobile|xingshi)\\.[A-Za-z0-9_.-]{1,128}|transfer\\.request_not_found|conversation\\.(?:target_offline|files_target_unsupported|file_not_found|session_closed|session_revision_conflict|mutation_conflict|not_found|forbidden|invalid_request))")
    private val workspaceRunStatuses = setOf("queued", "running", "waiting_for_input", "waiting_for_confirmation",
        "completed", "failed", "cancelled", "timed_out")
    private val workspaceDeliveryStatuses = setOf("pending", "leased", "delivered", "dead_letter", "publication_uncertain")
    private const val WORKSPACE_COUNT_LIMIT = 1_000_000_000L
    private val workspaceActions = setOf("connect", "pdi.directory", "pdi.history", "pdi.publish", "pdi.receipt",
        "pdi.profile", "pdi.profile_publish", "pdi.pull", "pdi.ack", "pdi.ai_publish", "pdi.ai_receipt",
        "pdi.start_accepting", "pdi.stop_accepting", "pdi.participants", "pdi.groups", "pdi.group_members",
        "pdi.group_create", "pdi.group_dissolve", "pdi.group_receipt", "pdi.event_source", "pdi.relay_scopes",
        "pdi.roster", "pdi.scope_status", "pdi.session_list", "pdi.session_create", "pdi.session_rename", "pdi.session_close",
        "pdi.presentation_capabilities_v1", "pdi.presentation_history_v1", "pdi.content_capabilities",
        "pdi.content_history_v1", "pdi.content_event_source_v1", "pdi.content_publish_v1", "pdi.content_ai_publish_v1",
        "pdi.content_receipt_v1", "pdi.file_capabilities_v1", "pdi.file_prepare_v1", "pdi.file_publish_v1",
        "pdi.file_receipt_v1", "pdi.file_metadata_v1",
        "workspace.connection.keepalive", "pdi.live_poll", "pdi.conversation_media.transfer")

    fun recordWorkspaceFailure(value: org.json.JSONObject) {
        val phase = value.opt("phase")
        if (phase !in setOf("transport.failed", "client.failed")) return
        val transport = phase == "transport.failed"
        val safe = org.json.JSONObject().put("scope", if (transport) "workspace_transport" else "workspace_client")
        for (key in if (transport) setOf("error_code", "remote_error_code") else setOf("error_code")) {
            val code = value.opt(key)
            if (code is String && workspaceCode.matches(code)) safe.put(key, code)
        }
        if (transport) {
            val action = value.opt("action")
            if (action is String && action in workspaceActions) safe.put("action", action)
            for (key in setOf("request_id", "trace_id", "span_id", "source_device_id", "source_workspace_id")) {
                val field = value.opt(key)
                if (field is String && workspaceIdentifier.matches(field)) safe.put(key, field)
            }
            safe.put("correlation_available", listOf("request_id", "trace_id", "span_id").all { safe.has(it) })
            if (value.opt("outcome_unknown") is Boolean) safe.put("outcome_unknown", value.opt("outcome_unknown"))
        }
        record(if (transport) "workspace.transport.failed" else "workspace.client.failed", safe.toString(), "workspace", "error")
    }

    /** Native-only observations of existing outbox operations; never visit output or request bodies. */
    fun captureWorkspace(operation: String, value: org.json.JSONObject) {
        if (operation == "activation_prepare_v3") {
            try { captureWorkspaceActivation(value) } catch (_: Exception) { }
            return
        }
        if (operation !in setOf("claim_outbound", "settle_outbound") || value.has("_host_error") || value.opt("ok") == false) return
        try {
            if (operation == "claim_outbound") {
                value.optJSONObject("owner_health")?.let(::captureWorkspaceOwnerHealth)
                val deliveries = value.optJSONArray("deliveries")
                for (index in 0 until (deliveries?.length() ?: 0).coerceAtMost(16)) {
                    if (deliveries == null) break
                    val delivery = deliveries.optJSONObject(index) ?: continue
                    val safe = org.json.JSONObject()
                    val identifiers = setOf("response_id", "publication_id", "event_id", "conversation_id")
                    for (key in identifiers) {
                        val field = delivery.opt(key)
                        if (field is String && workspaceIdentifier.matches(field)) safe.put(key, field)
                    }
                    val hash = delivery.opt("output_sha256")
                    if (safe.length() != identifiers.size || hash !is String || !hash.matches(Regex("[A-Fa-f0-9]{64}"))) continue
                    safe.put("output_sha256", hash)
                    record("workspace.outbound.prepared", safe.toString(), "workspace")
                }
                val blocked = value.optJSONArray("blocked") ?: return
                for (index in 0 until blocked.length().coerceAtMost(16)) {
                    val item = blocked.optJSONObject(index) ?: continue
                    val response = item.opt("response_id")
                    val code = item.opt("code")
                    if (response !is String || !workspaceIdentifier.matches(response) || code !is String ||
                        !code.matches(Regex("workspace\\.[A-Za-z0-9_.-]{1,128}"))) continue
                    record("workspace.outbound.blocked", org.json.JSONObject().put("response_id", response)
                        .put("code", code).put("status", "blocked").toString(), "workspace", "error")
                }
            } else {
                val response = value.opt("response_id")
                val settled = value.opt("settled")
                val accepted = value.opt("accepted")
                if (response !is String || !workspaceIdentifier.matches(response) || settled !is Boolean || accepted !is Boolean) return
                val safe = org.json.JSONObject().put("response_id", response).put("settled", settled).put("accepted", accepted)
                val status = value.opt("status")
                if (status is String && status in workspaceDeliveryStatuses) safe.put("status", status)
                for (key in setOf("publication_id", "run_id")) {
                    val field = value.opt(key)
                    if (field is String && workspaceIdentifier.matches(field)) safe.put(key, field)
                }
                val hash = value.opt("output_sha256")
                if (hash is String && hash.matches(Regex("[A-Fa-f0-9]{64}"))) safe.put("output_sha256", hash)
                val code = value.opt("error_code")
                if (code is String && (workspaceCode.matches(code) || errorCodes.matches(code))) safe.put("error_code", code)
                else if (value.has("error_code") && value.isNull("error_code")) safe.put("error_code", org.json.JSONObject.NULL)
                record("workspace.outbound.settled", safe.toString(), "workspace")
            }
        } catch (_: Exception) { /* Malformed observations do not affect the native result. */ }
    }

    private val workspaceInventoryReasons = setOf(
        "accepted_ack_pending", "accepted_run_binding_invalid", "accepted_run_missing",
        "agent_feedback_pending", "agent_feedback_unverifiable", "agent_producer_pending",
        "capability_producer_unverifiable", "interaction_pending", "inventory_cancelled",
        "inventory_capacity_exceeded", "inventory_changed", "inventory_deadline_exceeded",
        "inventory_fence_busy", "inventory_owner_unverifiable", "inventory_payload_corrupt",
        "inventory_resource_exhausted", "inventory_schema_unverifiable", "inventory_source_unverifiable",
        "inventory_sql_unverifiable", "inventory_sqlite_initialization_unverifiable", "inventory_storage_missing", "inventory_storage_unverifiable",
        "inventory_temp_storage_unverifiable", "inventory_unverifiable", "late_producer_unverifiable",
        "inventory_temp_context_unverifiable", "inventory_temp_cache_path_unverifiable",
        "inventory_temp_uid_unverifiable", "inventory_temp_cache_stat_unverifiable",
        "inventory_temp_cache_kind_unverifiable", "inventory_temp_cache_owner_unverifiable",
        "inventory_temp_spill_create_unverifiable", "inventory_temp_spill_stat_unverifiable",
        "inventory_temp_spill_kind_unverifiable", "inventory_temp_spill_owner_unverifiable",
        "inventory_temp_spill_mode_unverifiable", "inventory_temp_spill_canonical_unverifiable",
        "inventory_temp_environment_unverifiable", "inventory_temp_spill_identity_unverifiable",
        "inventory_temp_spill_setgid_unverifiable",
        "legacy_peer_binding_changed", "logical_child_work_pending", "logical_thread_outbox_pending",
        "logical_thread_pending", "orphan_core_admission", "orphan_response", "outbound_intent_pending",
        "outbox_dead_letter", "outbox_delivery_unverifiable", "outbox_history_missing", "outbox_leased",
        "outbox_pending", "outbox_publication_uncertain", "physical_producer_pending", "related_run_missing",
        "response_claim_pending", "run_lease_active", "run_not_terminal", "run_quarantined",
        "scheduled_producer_pending", "terminal_response_pending", "tool_execution_pending",
        "tool_execution_requires_review", "unaccepted_admission", "workbench_abandoned_requires_review",
        "workbench_binding_unverifiable", "workbench_feedback_pending", "workbench_feedback_unverifiable",
        "workbench_inventory_unverifiable", "workbench_settlement_unverifiable")
    private val workspaceInventoryCounts = setOf(
        "admissions", "unaccepted_admissions", "ack_debt", "response_claims", "related_runs", "responses",
        "tool_executions", "agent_tasks", "workbench_bindings", "workbench_abandoned", "scanned_rows",
        "decoded_work_bytes", "compressed_work_bytes", "cache_peak_entries", "cache_peak_bytes",
        "active_candidates", "proof_retained_bytes", "scan_elapsed_milliseconds", "history_milliseconds",
        "closure_consume_milliseconds", "scan_attempts", "closure_executions", "payload_check_calls",
        "original_codec_decode_calls", "bounded_zlib_preflight_calls", "original_zlib_decode_calls",
        "history_payload_check_calls", "history_zlib_preflight_calls", "history_original_zlib_decode_calls",
        "seed_udf_calls", "handoff_udf_calls", "workbench_owner_decode_calls", "record_point_reads",
        "event_point_reads", "root_index_reads", "root_canonical_encode_calls")

    /** Observes the existing failed scan; it never authorizes activation or runs another scan. */
    private fun captureWorkspaceActivation(value: org.json.JSONObject) {
        if (value.opt("ok") != false || value.opt("error") != "workspace.activation_blocked") return
        val report = value.optJSONObject("activation_inventory") ?: return
        val fields = setOf("local_clear", "blocked", "activation_ready", "host_gate_required", "reasons", "counts")
        if (report.keys().asSequence().toSet() != fields || report.opt("local_clear") != false ||
            report.opt("blocked") != true || report.opt("activation_ready") != false || report.opt("host_gate_required") != true) return
        val reasons = report.optJSONArray("reasons") ?: return
        if (reasons.length() !in 1..workspaceInventoryReasons.size) return
        val codes = (0 until reasons.length()).map { reasons.opt(it) as? String ?: return }
        if (codes.distinct().size != codes.size || codes.any { it !in workspaceInventoryReasons }) return
        val counts = report.optJSONObject("counts") ?: return
        val names = counts.keys().asSequence().toSet()
        if (names.any { it !in workspaceInventoryCounts }) return
        val observed = org.json.JSONObject()
        for (name in names.sorted()) observed.put(name, workspaceCount(counts.opt(name)) ?: return)
        val safe = org.json.JSONObject().put("error_code", "workspace.activation_blocked")
            .put("local_clear", false).put("blocked", true).put("activation_ready", false).put("host_gate_required", true)
            .put("reasons", org.json.JSONArray(codes.sorted())).put("counts", observed)
        record("workspace.activation.blocked", safe.toString(), "workspace", "error")
    }

    /** Historical cold-start status only; it does not recheck storage or grant readiness. */
    fun capturePrivateSqliteStartup(value: org.json.JSONObject) {
        try {
            val report = value.optJSONObject("private_sqlite_startup") ?: return
            if (report.keys().asSequence().toSet() != setOf("android_runtime", "prepared_once", "failure_code")) return
            val android = report.opt("android_runtime") as? Boolean ?: return
            val prepared = report.opt("prepared_once") as? Boolean ?: return
            val failure = report.opt("failure_code")
            val code: String? = when (failure) {
                org.json.JSONObject.NULL -> null
                is String -> failure
                else -> return
            }
            if (code != null && (code !in workspaceInventoryReasons ||
                !code.startsWith("inventory_temp_") && code != "inventory_sqlite_initialization_unverifiable")) return
            val safe = org.json.JSONObject().put("android_runtime", android).put("prepared_once", prepared)
                .put("failure_code", code ?: org.json.JSONObject.NULL)
            record("workspace.sqlite.startup", safe.toString(), "workspace", if (code == null) "info" else "error")
        } catch (_: Exception) { }
    }

    private fun workspaceCount(value: Any?): Long? =
        if (value is Int || value is Long) (value as Number).toLong().takeIf { it in 0..WORKSPACE_COUNT_LIMIT } else null

    private fun workspaceCounts(value: org.json.JSONObject?, names: Set<String>): org.json.JSONObject? {
        if (value == null) return null
        val safe = org.json.JSONObject()
        for (name in names) safe.put(name, workspaceCount(value.opt(name)) ?: return null)
        return safe
    }

    private fun captureWorkspaceOwnerHealth(value: org.json.JSONObject) {
        val available = value.opt("available") as? Boolean ?: return
        if (!available) {
            if (value.opt("error_code") == "workspace.owner_diagnostics_unavailable")
                record("workspace.owner.summary", org.json.JSONObject().put("available", false)
                    .put("error_code", "workspace.owner_diagnostics_unavailable").toString(), "workspace", "error")
            return
        }
        val state = value.opt("owner_state") as? String ?: return
        if (state !in setOf("running", "closed")) return
        val observed = value.opt("observed_at_unix_ms")
        if ((observed !is Int && observed !is Long) || (observed as Number).toLong() !in 1..253_402_300_799_999L) return
        val runs = workspaceCounts(value.optJSONObject("run_counts"), workspaceRunStatuses) ?: return
        val outbox = workspaceCounts(value.optJSONObject("outbox_counts"), workspaceDeliveryStatuses) ?: return
        val activityAvailable = value.opt("execution_activity_available") as? Boolean ?: return
        val safe = org.json.JSONObject().put("available", true).put("owner_state", state)
            .put("observed_at_unix_ms", observed).put("run_counts", runs).put("outbox_counts", outbox)
            .put("execution_activity_available", activityAvailable)
        if (activityAvailable) safe.put("execution_activity_count", workspaceCount(value.opt("execution_activity_count")) ?: return)
        // Complete observed counts are evidence; this logger never infers healthy or idle.
        record("workspace.owner.summary", safe.toString(), "workspace")
    }

    fun captureCognition(value: org.json.JSONObject) {
        val operation = value.optString("operation")
        if (operation !in setOf("read_result_observed", "read_business", "mutate_business")) return
        val failed = operation != "read_result_observed"
        val detailed = isXingshiDetailDebugEnabled()
        if (!failed && !detailed) return
        val safe = org.json.JSONObject().put("operation", operation)
        for (key in setOf("run_id", "invocation_id")) {
            val field = value.optString(key)
            if (field.matches(Regex(if (key == "run_id") "run_[0-9a-f]{32}" else "inv_[0-9a-f]{32}"))) safe.put(key, field)
        }
        for (key in setOf("dependency_code", "exception_type", "recovery_action")) {
            val field = value.optString(key)
            if (field.matches(Regex("[A-Za-z][A-Za-z0-9_.-]{1,160}"))) safe.put(key, field)
        }
        if (detailed) {
            val dataset = value.optString("dataset")
            if (dataset in setOf("formal_memory", "event_records", "cognition_records", "temporary_knowledge",
                    "weekly_journals", "monthly_journals", "yearly_journals", "relationship_records",
                    "experience_records", "knowledge_records", "knowledge_categories", "relationship_categories")) safe.put("dataset", dataset)
            val action = value.optString("action")
            if (action in setOf("create", "update", "delete", "retire")) safe.put("action", action)
            for (key in setOf("record_count", "byte_offset", "chunk_bytes", "total_bytes", "output_bytes", "modified_at", "expected_modified_at")) {
                val field = value.opt(key)
                if ((field is Long || field is Int) && (field as Number).toLong() >= 0) safe.put(key, field)
            }
            for (key in setOf("has_next", "truncated")) if (value.opt(key) is Boolean) safe.put(key, value.opt(key))
            val frames = value.optJSONArray("frames")?.let { items -> org.json.JSONArray().apply {
                for (index in 0 until items.length().coerceAtMost(6)) {
                    val frame = items.optString(index)
                    if (frame.matches(Regex("[A-Za-z0-9_.-]{1,100}:[A-Za-z0-9_.<>-]{1,100}:[0-9]{1,8}"))) put(frame)
                }
            } }
            if (frames != null && frames.length() > 0) safe.put("frames", frames)
        }
        record(if (failed) "cognition.failed" else "cognition.read_result", safe.toString(), XINGSHI_SCOPE,
            if (failed) "error" else "detail")
    }

    @Synchronized fun record(event: String, detail: String = "", scope: String = if (event.startsWith("formal.")) XINGSHI_SCOPE else "system",
                             level: String = if (event.contains("failed") || event.contains("failure") || event.contains("error") ||
                                 event == "uncaught" || event == "ui.stall" || detail.contains("ok=false")) "error" else if (scope == XINGSHI_SCOPE) "detail" else "info") {
        if (scope == XINGSHI_SCOPE && level == "detail" && !isXingshiDetailDebugEnabled()) return
        try {
            val metadata = if (event in setOf("bridge.failure", "ui.callback.failure")) exceptionMetadata(detail) else detail
            val safe = metadata.take(8192)
                .replace(Regex("(?i)(bearer\\s+)[^\\s]+"), "$1[redacted]")
                .replace(Regex("(?i)((?:api[_-]?key|password|authorization|access_token)\\s*[:=]\\s*)[^,\\s]+"), "$1[redacted]")
            if (!append(event, safe, scope, level)) normalWriteFailures += if (ownedDirectory() == null) 1 else 0
        } catch (_: Exception) { normalWriteFailures++ }
    }

    fun install(context: Context) {
        ownerDirectory = context.filesDir
        directory = File(context.filesDir, "diagnostic-logs").apply { mkdirs() }
        preferences = context.getSharedPreferences("diagnostic_scopes", Context.MODE_PRIVATE)
        xingshiDetailDebug = preferences!!.getBoolean("xingshi_cloud_detail_debug", false)
        pruneExpired(force = true)
        record("process.start", "pid=${Process.myPid()} version=${context.packageManager.getPackageInfo(context.packageName, 0).versionName}")
        val previous = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, error ->
            record("uncaught", "thread=${thread.name} exception=${error.javaClass.name}\n" +
                error.stackTrace.take(48).joinToString("\n"))
            previous?.uncaughtException(thread, error)
        }
        Thread({
            val main = Handler(Looper.getMainLooper())
            while (true) {
                Thread.sleep(2000)
                pruneExpired()
                if (!monitorUi) continue
                val done = CountDownLatch(1)
                val started = SystemClock.elapsedRealtime()
                main.post { done.countDown() }
                if (!done.await(3, TimeUnit.SECONDS)) {
                    record("ui.stall", "pending_ms=${SystemClock.elapsedRealtime() - started} " +
                        Looper.getMainLooper().thread.stackTrace.joinToString("\n"))
                    done.await()
                }
            }
        }, "yichen-ui-watchdog").apply { isDaemon = true; start() }
        Thread({
            try {
                val manager = context.getSystemService(ActivityManager::class.java)
                manager.getHistoricalProcessExitReasons(context.packageName, 0, 8).forEach { exit ->
                    record("process.exit", "time=${exit.timestamp} pid=${exit.pid} reason=${exit.reason} status=${exit.status} pss=${exit.pss} rss=${exit.rss}")
                    // Exit metadata is normal information; full ANR stacks are not copied into diagnostics.
                }
                val process = ProcessBuilder("logcat", "--pid=${Process.myPid()}", "-v", "threadtime", "-T", "1")
                    .redirectErrorStream(true).start()
                var linesRead = 0L
                process.inputStream.bufferedReader().useLines { lines -> lines.forEach { line ->
                    linesRead++
                    systemMetadata(line)?.let { record("system", it, level = "error") }
                } }
                record("capture.ended", "exit=${process.waitFor()} lines=$linesRead")
            } catch (error: Exception) { record("capture.unavailable", error.javaClass.simpleName) }
        }, "yichen-diagnostics").apply { isDaemon = true; start() }
    }

    internal fun systemMetadata(line: String): String? {
        val match = Regex("\\s([WEF])\\s+([A-Za-z0-9_./-]{1,80})\\s*:\\s*(.*)").find(line) ?: return null
        val body = match.groupValues[3]
        val codes = errorCodes.findAll(body).take(8).joinToString(",") { it.value }
        val types = exceptionTypes.findAll(body).take(4).joinToString(",") { it.value }
        return "priority=${match.groupValues[1]} tag=${match.groupValues[2]} codes=$codes exceptions=$types"
    }

    internal fun exceptionMetadata(trace: String): String {
        val codes = errorCodes.findAll(trace).take(8).joinToString(",") { it.value }
        val types = exceptionTypes.findAll(trace).take(4).joinToString(",") { it.value }
        val frames = Regex("(?m)^\\s*(?:at\\s+)?([A-Za-z0-9_.$]+\\([A-Za-z0-9_.-]+:[0-9]{1,8}\\))")
            .findAll(trace).take(32).joinToString("\n") { it.groupValues[1] }
        val ids = Regex("\\b(?:run|inv|call)_[0-9a-f]{32}\\b").findAll(trace).take(8).joinToString(",") { it.value }
        return "codes=$codes exceptions=$types ids=$ids\n$frames"
    }

    fun export(context: Context, uri: android.net.Uri) {
        record("export")
        writeArchive(requireNotNull(context.contentResolver.openOutputStream(uri, "wt")))
    }

    private data class ArchiveLog(val name: String, val input: java.io.InputStream, val length: Long)

    internal fun writeArchive(output: java.io.OutputStream) {
        val logs = mutableListOf<ArchiveLog>()
        var archiveCreated = false
        try {
            val health = synchronized(this) {
                pruneExpired(force = true)
                val dailyBytes = ownedDirectory()?.let { dir -> File(dir, "${LocalDate.now()}.log").takeIf {
                    ownedFile(dir, it) && it.isFile
                }?.length() } ?: 0L
                val health = org.json.JSONObject().put("schema_version", 1)
                    .put("exported_at_unix_ms", System.currentTimeMillis())
                    .put("formal_channel", "direct_native_file")
                    .put("formal_accepted", formalAccepted).put("formal_persisted", formalPersisted)
                    .put("formal_rejected", formalRejected).put("formal_dropped", formalDropped)
                    .put("formal_write_failures", formalWriteFailures)
                    .put("formal_last_sequence", formalLastSequence)
                    .put("formal_python_delivery_failures", formalPythonFailures)
                    .put("formal_sink_observed", formalAccepted > 0)
                    .put("counters_scope", "current_process").put("formal_daily_limit_bytes", MAX_BYTES)
                    .put("daily_limit_bytes", MAX_BYTES).put("detail_limit_bytes", DETAIL_BYTES)
                    .put("retention_days", RETENTION_DAYS).put("normal_dropped", normalDropped)
                    .put("normal_write_failures", normalWriteFailures)
                    .put("detail_truncated_today", detailLimitDay == LocalDate.now())
                    .put("daily_bytes", dailyBytes).put("detail_budget_exhausted", dailyBytes >= DETAIL_BYTES)
                    .put("info_budget_exhausted", dailyBytes >= INFO_BYTES).put("daily_budget_exhausted", dailyBytes >= MAX_BYTES)
                    .put("debug_scopes", org.json.JSONObject().put(XINGSHI_SCOPE, isXingshiDetailDebugEnabled()))
                    .put("export_temporary_copy", false)
                ownedDirectory()?.let { dir -> dir.listFiles()?.filter {
                    dailyName.matches(it.name) && it.isFile && ownedFile(dir, it)
                }?.sortedBy { it.name }?.forEach { file ->
                    logs.add(ArchiveLog(file.name, file.inputStream(), file.length()))
                } }
                health.toString().toByteArray(Charsets.UTF_8)
            }
            // External SAF writes must never hold the production diagnostic lock.
            ZipOutputStream(output).use { zip ->
                archiveCreated = true
                zip.putNextEntry(ZipEntry("diagnostic-health.json"))
                zip.write(health)
                zip.closeEntry()
                val buffer = ByteArray(8192)
                logs.forEach { file ->
                    zip.putNextEntry(ZipEntry(file.name))
                    var remaining = file.length
                    while (remaining > 0) {
                        val count = file.input.read(buffer, 0, minOf(remaining, buffer.size.toLong()).toInt())
                        if (count < 0) throw java.io.IOException("diagnostic.export.log_truncated")
                        zip.write(buffer, 0, count)
                        remaining -= count
                    }
                    zip.closeEntry()
                }
            }
        } finally {
            logs.forEach { runCatching { it.input.close() } }
            if (!archiveCreated) output.close()
        }
    }
}

/** Ordinary primary-chat failures never use the formal debug projection. */
internal object BeichenChatTimeoutDiagnosticContract {
    private const val TIMEOUT = "HUB-LLM-INVOCATION-TIMEOUT"
    private val identifiers = mapOf("run_id" to Regex("run_[0-9a-f]{32}"),
        "invocation_id" to Regex("inv_[0-9a-f]{32}"), "request_id" to Regex("[0-9a-f]{32}"))
    private val observations = setOf("invocation_timeout", "worker_returned_after_timeout")
    private val stages = setOf("before_worker", "before_fifo", "fifo_waiting", "fifo_acquired",
        "transport_entered", "transport_returned")

    fun sanitize(value: org.json.JSONObject): org.json.JSONObject? {
        if (value.opt("category") != "beichen_chat_timeout" || value.opt("schema_version") != 1 ||
            value.opt("error_code") != TIMEOUT) return null
        val observation = value.opt("observation")
        val stage = value.opt("stage")
        val returned = value.opt("worker_returned")
        if (observation !in observations || stage !in stages || returned !is Boolean ||
            (observation == "worker_returned_after_timeout" && !returned)) return null
        fun whole(key: String): Long? = when (val number = value.opt(key)) {
            is Int -> number.toLong()
            is Long -> number
            else -> null
        }
        val elapsed = whole("elapsed_ms") ?: return null
        val age = whole("stage_age_ms") ?: return null
        val calls = whole("transport_calls") ?: return null
        if (elapsed < 0L || age !in 0L..elapsed || calls !in 0L..1_000_000L) return null
        val safe = org.json.JSONObject().put("schema_version", 1).put("error_code", TIMEOUT)
            .put("observation", observation).put("stage", stage).put("worker_returned", returned)
            .put("elapsed_ms", elapsed).put("stage_age_ms", age).put("transport_calls", calls)
        for ((key, pattern) in identifiers) {
            val id = value.opt(key)
            if (id !is String || !pattern.matches(id)) return null
            safe.put(key, id)
        }
        return safe
    }
}

/** Independent exact-value projection; tool arguments and private references never pass through. */
internal object ToolFlowDiagnosticContract {
    private val tools = setOf("beichen.describe_capability", "beichen.sequence.describe_protocol",
        "beichen.skill.list", "beichen.skill.describe", "beichen.skill.invoke", "beichen.skill.read_guide",
        "beichen.protocol_registry.describe", "beichen.sequence.run_protocol", "beichen.protocol_registry.invoke",
        "beichen.sequence.read_guide", "beichen.data_chart.design_stage", "beichen.data_chart.render",
        "beichen.data_chart.send", "beichen.multimedia.inspect", "beichen.multimedia.prepare",
        "beichen.multimedia.read_materials", "beichen.multimedia.search_materials", "beichen.android.phone_operation")
    private val targets = tools + setOf("beichen.data_chart.design", "beichen.multimedia.read", "beichen.android.phone_control_guide")
    private val actions = setOf("navigate", "inspect", "select", "submit", "exit", "form", "render",
        "catalog", "read_apps", "save_app", "update", "close")
    private val statuses = setOf("succeeded", "failed", "denied", "confirmation_required", "cancelled", "skipped", "uncertain", "timed_out")
    private val errors = setOf("CONFIG-INVALID", "REGISTRY-INVALID", "REGISTRY-NOT-RUNNING", "CATALOG-STALE",
        "CATALOG-MISMATCH", "CONTROL-MODE-UNSUPPORTED", "UNKNOWN", "ARGUMENTS-INVALID", "POLICY-DENIED",
        "CONFIRMATION-REQUIRED", "HANDLER-FAILED", "RESULT-INVALID", "RESULT-TOO-LARGE", "EXECUTION-TIMEOUT",
        "EXECUTION-CANCELLED", "SAFE-BOUNDARY-DEFERRED", "EXECUTION-SKIPPED", "EXECUTION-UNCERTAIN",
        "EXECUTOR-NOT-RUNNING", "IDEMPOTENCY-CONFLICT", "EXECUTION-IN-PROGRESS", "EXECUTOR-DEGRADED")
        .map { "HUB-CAPABILITY-$it" }.toSet() + setOf(
        "mobile.data_chart.dependency_definition_required", "mobile.multimedia.dependency_definition_required",
        "mobile.multimedia.navigation_input_invalid", "mobile.multimedia.platform_extraction_unavailable",
        "mobile.sequence.disclosure.definition_required", "mobile.sequence.disclosure.exact_pin_required",
        "mobile.sequence.disclosure.definition_changed", "mobile.sequence.disclosure.receipt_unavailable",
        "mobile.sequence.disclosure.definition_too_large", "mobile.device_read.phone_progress_stalled", "other")
    private val ids = mapOf("run_id" to Regex("run_[0-9a-f]{32}"), "invocation_id" to Regex("inv_[0-9a-f]{32}"),
        "tool_call_id" to Regex("call_[0-9a-f]{32}"), "execution_id" to Regex("exec_[0-9a-f]{32}"))

    fun sanitize(value: org.json.JSONObject): org.json.JSONObject? {
        if (value.opt("schema_version") != 1 || value.opt("category") != "tool_flow" ||
            value.opt("phase") != "tool_result") return null
        val tool = value.opt("tool_ref") as? String ?: return null
        val status = value.opt("status") as? String ?: return null
        if (tool !in tools && tool != "redacted" || status !in statuses) return null
        val safe = org.json.JSONObject().put("schema_version", 1).put("phase", "tool_result")
            .put("tool_ref", tool).put("status", status)
        for ((name, pattern) in ids) {
            val field = value.opt(name) as? String ?: return null
            if (!pattern.matches(field)) return null
            safe.put(name, field)
        }
        for ((name, allowed) in mapOf("requested_target_ref" to (targets + "redacted"),
            "requested_target_kind" to setOf("tool", "mcp", "skill", "ability_protocol", "guide"),
            "requested_action" to actions, "error_code" to errors,
            "resolution_reason" to setOf("not_in_model_catalog", "not_disclosed_this_invocation"),
            "protocol_node_id" to setOf("disclose", "navigate", "output", "guidance", "redacted"))) {
            val field = value.opt(name) as? String
            if (field != null && field in allowed) safe.put(name, field)
        }
        for ((name, pattern) in mapOf("parent_operation_id" to Regex("exec_[0-9a-f]{32}"),
            "protocol_invocation_id" to Regex("inv_[0-9a-f]{32}"))) {
            val field = value.opt(name) as? String
            if (field != null && pattern.matches(field)) safe.put(name, field)
        }
        return safe
    }
}

/** Exact literals only: shape-valid remote strings are not diagnostic authority. */
internal object ServerMemberDiagnosticContract {
    private val operations = listOf("join_prepare", "join_submit", "connect_password", "connect_refresh",
        "restore", "registration_status", "invoke", "keepalive", "close").associateWith { it }
    private val errors = listOf(
        "server_member.operation_failed", "server_member.native_call_exception", "server_member.request_invalid",
        "server_member.local_admission_required", "identity.host_unavailable",
        "identity.authenticated_scope_unavailable", "identity.authenticated_scope_mismatch",
        "server.client_request_invalid", "server.client_response_invalid", "server.client_unavailable",
        "server.client_owner_stale", "server.client_remote_rejected", "server.client_pending_limit",
        "server.client_metadata_invalid", "server.client_metadata_unavailable", "server.invitation_invalid",
        "server.registration_policy_unavailable", "server.registration_policy_required",
        "server.registration_policy_changed", "server.join_password_rejected",
        "server.account.credentials_rejected", "server.account.name_unavailable",
        "server.registration_application_invalid", "server.registration_effect_uncertain", "server.registration_rejected",
        "server.join_password_required", "server.message_effect_uncertain", "server.account_login_required",
        "server.membership_required", "server.account_credential_store_unavailable", "server.account_credential_binding_invalid",
        "server.account_credential_invalid", "remote.client_configuration_failed", "remote.connection_failed",
        "remote.authentication_rejected", "remote.authentication_binding_invalid", "remote.authentication_result_invalid",
        "remote.authentication_expired", "remote.session_expired", "remote.challenge_rejected", "remote.challenge_proof_rejected",
        "remote.member_card_invalid", "remote.member_card_missing", "remote.member_card_binding_invalid",
        "remote.account_grant_invalid", "remote.account_grant_expired", "remote.account_grant_binding_invalid",
        "remote.request_invalid", "remote.request_send_failed", "remote.response_receive_failed",
        "remote.response_invalid", "remote.response_binding_invalid", "remote.idempotency_response_invalid",
        "remote.capability_forbidden", "remote.capability_response_invalid", "remote.capability_response_binding_invalid",
        "remote.tls_rejected", "remote.control_pool_busy", "server.policy_generation_changed", "server.appearance_recovery_unavailable",
        "server.maintenance_health_unavailable", "desktop.clock_unavailable", "desktop.random_unavailable",
        "transfer.effect_uncertain", "transfer.integrity", "transfer.source_unavailable",
        "pixel_room.appearance_selection_changed", "pixel_room.appearance_invalid"
    ).associateWith { it }

    fun project(operation: String, ok: Boolean, errorCode: String?): org.json.JSONObject? {
        val fixedOperation = operations[operation] ?: return null
        // Read polling uses INVOKE; successful calls do not add a per-IPC log stream.
        if (ok && fixedOperation == "invoke") return null
        val safe = org.json.JSONObject().put("operation", fixedOperation).put("ok", ok)
        if (!ok) safe.put("error_code", errorCode?.let { errors[it] } ?: "server_member.operation_failed")
        return safe
    }
}

/** Independent native allowlist: Python diagnostic failures cannot become a body export. */
internal object FormalDiagnosticContract {
    private val code = Regex("[A-Za-z0-9_.:/-]{1,100}")
    private val identifiers = mapOf("run_id" to Regex("run_[0-9a-f]{32}"),
        "invocation_id" to Regex("inv_[0-9a-f]{32}"), "request_id" to Regex("[0-9a-f]{32}"),
        "formal_run_id" to Regex("(?:manual_run_|scheduled_run_)[0-9a-f]{32}"), "job_id" to Regex("xjob_[0-9a-f]{32}"),
        "tool_call_id" to Regex("call_[0-9a-f]{32}"))
    private val codes = setOf("step_id", "failure_code", "reject_point", "outcome", "read_kind",
        "observation_kind", "wire_protocol", "finish_reason", "exception_type", "timeout_subtype",
        "error_code", "error_module", "result_branch", "validation_error_type", "validation_field", "task_kind")
    private val counts = setOf("duration_ms", "model_invocation_count", "tool_call_count", "pending_tool_result_count",
        "estimated_request_tokens", "assembly_request_tokens", "provider_input_tokens", "provider_input_bytes",
        "input_budget_tokens", "input_limit_tokens", "remaining_input_tokens", "reserved_output_tokens", "fixed_tokens",
        "transcript_tokens", "prior_message_count", "continuation_message_count", "tool_schema_count", "presented_unit_count",
        "processed_unit_count", "active_group_count", "pending_group_count", "retired_group_count", "required_unit_count",
        "material_page_count", "record_group_count", "last_ledger_write_unix_ms", "run_count", "job_revision",
        "checkpoint_revision", "text_bytes", "reasoning_bytes", "output_tool_call_count", "wire_call_index", "queue_wait_ms",
        "response_chunk_count", "response_bytes", "request_message_count", "system_message_count", "user_message_count",
        "assistant_message_count", "tool_message_count", "request_text_bytes", "request_reasoning_bytes", "request_tool_call_count",
        "request_argument_bytes", "request_argument_key_count", "request_argument_scalar_count", "request_argument_array_count",
        "request_argument_object_count", "usage_input_tokens", "usage_output_tokens", "usage_total_tokens", "usage_reasoning_tokens",
        "diagnostic_sequence", "diagnostic_delivery_failures", "observed_at_unix_ms", "tool_argument_bytes",
        "tool_argument_key_count", "tool_argument_scalar_count", "tool_argument_array_count", "tool_argument_object_count", "http_status_code",
        "result_bytes", "catalog_generation", "runtime_generation", "validation_error_count", "completed_steps", "total_steps")
    private val flags = setOf("checkpoint_present", "ledger_cleared", "provider_input_compacted", "output_schema_valid",
        "output_actionable", "output_truncated", "streaming", "first_byte_observed", "stream_terminal_seen", "usage_present",
        "response_empty", "response_error_present", "argument_shape_truncated", "input_bytes_estimated", "response_bytes_estimated")
    private val fingerprints = setOf("input_fingerprint", "output_fingerprint", "tool_arguments_fingerprint")
    private val tools = setOf("xsy_ledger_write", "xsy_ledger_query", "xsy_ledger_clear", "xingshi_formal_context",
        "xingshi_formal_source", "xingshi_formal_cognition", "xingshi_formal_stage", "xingshi_formal_review", "xingshi_formal_finish", "xingshi_formal_reflection",
        "xingshi_query", "xingshi_get_record", "xingshi_get_cognition", "xingshi_audit_cognition", "beichen_describe_capability",
        "xingshi_query_business", "xingshi_get_business", "xingshi_mutate_business")
    val basicFields = identifiers.keys + setOf("step_id", "failure_code", "error_code", "error_module", "last_error_code",
        "exception_type", "timeout_subtype", "outcome", "tool_name", "capability_id", "http_status_code", "reject_point",
        "diagnostic_sequence", "diagnostic_delivery_failures", "observed_at_unix_ms", "beichen_run_id",
        "failure_model_error_code", "failure_model_error_module", "failure_model_timeout_subtype", "failure_outer_code",
        "task_kind", "completed_steps", "total_steps")
    fun isSummary(value: org.json.JSONObject): Boolean = value.optString("phase") in
        setOf("step.completed", "step.failed", "step.settlement_failed", "task.completed")
    fun isFailure(value: org.json.JSONObject): Boolean = value.optString("phase") in setOf("budget.reject", "model.failed",
        "runner.failed", "status.failed", "wire.failed", "wire.worker.failed", "tool.rejected", "prepare.failed", "step.failed", "step.settlement_failed") ||
        (value.optString("phase") == "tool.result" && (value.optString("outcome") in setOf("failed", "denied", "timed_out",
            "cancelled", "uncertain", "rejected") || value.has("failure_code")))
    fun basic(value: org.json.JSONObject): org.json.JSONObject = org.json.JSONObject().apply {
        for (key in basicFields + setOf("event", "phase", "schema_version")) if (value.has(key)) put(key, value.opt(key))
    }
    fun sanitize(value: org.json.JSONObject): org.json.JSONObject? {
        if (value.toString().length > 4096 || value.opt("schema_version") != 1 || value.opt("event") != "formal.diagnostic") return null
        val phase = value.opt("phase") as? String ?: return null
        if (!code.matches(phase)) return null
        val safe = org.json.JSONObject().put("event", "formal.diagnostic").put("schema_version", 1).put("phase", phase)
        value.keys().forEach { key ->
            val item = value.opt(key)
            val allowed = when {
                key in identifiers -> item is String && identifiers.getValue(key).matches(item)
                key in codes -> item is String && code.matches(item)
                key in counts -> (item is Long || item is Int) && (item as Number).toLong() >= 0
                key in flags -> item is Boolean
                key in fingerprints -> item is String && Regex("[0-9a-f]{64}").matches(item)
                key == "tool_name" -> item is String && item in tools
                key == "capability_id" -> item is String && item.matches(Regex("beichen\\.xingshi\\.[a-z][a-z0-9_]*(?:\\.[a-z][a-z0-9_]*)*"))
                else -> false
            }
            if (allowed) safe.put(key, item)
        }
        return safe
    }
}

/** Retain only observed counters, so verbose-log saturation cannot erase the terminal summary. */
internal class FormalDiagnosticTotals {
    private val records = LinkedHashMap<String, MutableMap<String, Long>>()
    fun observe(value: org.json.JSONObject) {
        val run = value.optString("formal_run_id")
        if (!run.matches(Regex("(?:manual_run_|scheduled_run_)[0-9a-f]{32}"))) return
        val counters = records.getOrPut(run) { linkedMapOf() }
        for (key in listOf("model_invocation_count", "tool_call_count")) {
            if (value.has(key)) counters[key] = maxOf(counters[key] ?: 0, value.optLong(key))
        }
        if (records.size > 64) records.remove(records.keys.first())
    }
    fun summary(value: org.json.JSONObject): org.json.JSONObject {
        records[value.optString("formal_run_id")]?.forEach { (key, count) -> value.put("observed_$key", count) }
        return value
    }
}

/** Cached observations are activity only, never business status or authority. */
internal class FormalDiagnosticActivity {
    private var scope: String? = null
    private val records = LinkedHashMap<String, Pair<String, Long>>()
    @Synchronized fun bind(value: String?) {
        if (scope != value) { records.clear(); scope = value }
    }
    @Synchronized fun observe(value: org.json.JSONObject, expectedScope: String?) {
        if (expectedScope == null || expectedScope != scope) return
        val run = value.optString("formal_run_id")
        val phase = value.optString("phase")
        val at = value.optLong("observed_at_unix_ms")
        if (!run.matches(Regex("(?:manual_run_|scheduled_run_)[0-9a-f]{32}")) || at <= 0 ||
            phase.startsWith("status.") || phase.startsWith("diagnostics.")) return
        if (at < (records[run]?.second ?: 0)) return
        records[run] = phase to at
        if (records.size > 64) records.remove(records.keys.first())
    }
    @Synchronized fun get(run: String, expectedScope: String?): Pair<String, Long>? =
        if (expectedScope != null && scope == expectedScope) records[run] else null
}
