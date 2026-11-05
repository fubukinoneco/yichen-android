package com.yichen.android

import android.app.AlertDialog
import android.content.Context
import android.content.DialogInterface
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.os.Handler
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.view.Gravity
import android.widget.*
import org.json.JSONObject
import java.time.LocalDate
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoField
import java.time.temporal.IsoFields
import java.util.UUID

internal data class FormalFailureDiagnosticProjection(
    val outerCode: String? = null, val modelCode: String? = null, val module: String? = null,
    val timeoutSubtype: String? = null, val retryable: Boolean? = null,
)

internal data class FormalRunProjection(
    val runId: String, val jobId: String, val kind: String, val period: String,
    val runStatus: String, val jobState: String, val stepId: String?, val revision: Long,
    val completed: Int, val total: Int, val dispatch: String, val failure: String?,
    val recoveryRequired: Boolean, val receiptId: String?,
    val checkpointRevision: Long = 0, val recoveryAction: String? = null,
    val automatic: Boolean = false,
    val organizedThrough: Long? = null,
    val canEndFailed: Boolean = false,
    val failureDiagnostic: FormalFailureDiagnosticProjection? = null,
    val unknownEffects: Boolean = false,
    val boundaryCompleteState: String? = null,
    val boundaryCleanupState: String? = null,
    val terminalExitState: String? = null,
    val processCleanupState: String? = null,
    val boundaryRequired: Boolean = false,
    val processCleanupPending: Boolean = false,
    val postprocessingState: String? = null,
    val canEndPostprocessing: Boolean = false,
) {
    val terminal get() = jobState in setOf("succeeded", "failed", "cancelled")
    val closurePending get() = unknownEffects || processCleanupPending ||
        (terminal && runStatus in setOf("pending", "running")) ||
        (jobState == "succeeded" && boundaryRequired &&
            (boundaryCompleteState != "boundary_recorded" || boundaryCleanupState != "released")) ||
        (jobState == "succeeded" && boundaryCompleteState != null && boundaryCompleteState != "boundary_recorded") ||
        (jobState == "succeeded" && boundaryCleanupState != null && boundaryCleanupState != "released") ||
        (jobState in setOf("failed", "cancelled") && terminalExitState != null &&
            terminalExitState !in setOf("boundary_recorded", "no_process_context")) ||
        (jobState in setOf("failed", "cancelled") && processCleanupState != null &&
            processCleanupState !in setOf("released", "not_applicable"))
    val settled get() = terminal && runStatus in setOf("completed", "completed_noop", "blocked", "failed", "cancelled") &&
        !recoveryRequired && !closurePending && dispatch !in setOf("dispatching", "uncertain")
    val canAdvance get() = !automatic && !terminal && !recoveryRequired && failure == null &&
        jobState in setOf("queued", "running") && dispatch !in setOf("dispatching", "uncertain")
    val completedSuccessfully get() = jobState == "succeeded" &&
        runStatus in setOf("completed", "completed_noop") && receiptId != null
    val coreCompleted get() = runStatus in setOf("completed", "completed_noop") && receiptId != null
    val cognitionSaved get() = kind == "daily_cognition_and_temporary_knowledge" && coreCompleted
}

internal data class FormalChainProjection(
    val kind: String, val period: String, val eligible: Boolean, val reason: String?,
    val lastCompletedAt: Long?, val organizedThrough: Long?,
)

internal data class FormalSnapshotProjection(
    val manual: JSONObject, val chains: List<FormalChainProjection>, val run: FormalRunProjection?,
    val memoryIngestBlocked: Boolean, val checkedAt: Long,
)

internal data class FormalPulseProjection(
    val runId: String, val checkedAt: Long, val serviceActive: Boolean,
    val formalActiveCount: Int, val beichenActiveCount: Int,
    val observedPhase: String?, val observedAt: Long?,
    val state: FormalRunProjection? = null, val stateCheckedAt: Long? = null,
)

internal class FormalObservationAdmission {
    private val active = java.util.concurrent.atomic.AtomicReference<Any?>()
    fun enter(): Any? {
        val ticket = Any()
        return if (active.compareAndSet(null, ticket)) ticket else null
    }
    fun settle(ticket: Any) { active.compareAndSet(ticket, null) }
}

internal data class FormalHistoryProjection(
    val sourceScope: String, val entries: List<FormalRunProjection>, val offset: Int, val total: Long,
) {
    fun canDisplay(currentScope: String?, visible: Boolean, blocked: Boolean) =
        currentScope == sourceScope && visible && !blocked
}

/** Thin JSON contracts only. No stored job, source, progress or authority facts. */
internal object FormalMemoryUiContract {
    val kinds = listOf("daily_event", "daily_cognition_and_temporary_knowledge",
        "daily_relationship_and_organization", "weekly_journal", "monthly_journal", "yearly_journal")
    const val DELAY_MS = 1_000L
    const val WINDOW_MS = 120_000L
    const val MAX_ADVANCES = 120
    const val RESPONSE_TIMEOUT_MS = 45_000L
    const val STATUS_DELAY_MS = 15_000L
    const val PULSE_TIMEOUT_MS = 2_000L
    const val OBSERVATION_TIMEOUT_MS = 5_000L
    const val STATE_MAX_AGE_MS = 45_000L
    private val initializationReasons = setOf("xingshi.formal.runtime_not_configured",
        "xingshi.formal.runtime_not_running", "xingshi.formal.model_runtime_not_running")

    fun id(value: String): String = value.also { require(it.matches(Regex("[A-Za-z0-9_.:/-]{1,160}"))) }
    fun optional(value: JSONObject, key: String): String? = if (value.isNull(key)) null else value.getString(key)
    private fun integer(value: JSONObject, key: String): Long {
        val raw = value.get(key)
        require(raw is Int || raw is Long)
        return (raw as Number).toLong()
    }
    private fun boolean(value: JSONObject, key: String): Boolean {
        val raw = value.get(key); require(raw is Boolean); return raw
    }
    private fun optionalTime(value: JSONObject, key: String): Long? =
        if (value.isNull(key)) null else integer(value, key).also { require(it >= 0) }
    private fun optionalCode(value: JSONObject, key: String): String? =
        if (!value.has(key) || value.isNull(key)) null else value.get(key).let {
            require(it is String && it.matches(Regex("[A-Za-z0-9_.:-]{1,80}"))); it
        }
    fun initializesOnRequest(manual: JSONObject?) = manual?.let {
        !it.getBoolean("ready") && optional(it, "reason_code") in initializationReasons
    } == true
    fun executionRequestAllowed(manual: JSONObject?) =
        manual?.getBoolean("ready") == true || initializesOnRequest(manual)
    fun readControlsBlocked(state: FormalRunProjection?, pendingEnqueue: Boolean,
        needsReconcile: Boolean, organizingBlocked: Boolean) = organizingBlocked || pendingEnqueue ||
        needsReconcile || state?.let { !it.settled } == true
    fun isRead(operation: String) = operation in setOf("snapshot", "status", "list")
    fun reconcileAfterFailure(operation: String, previous: Boolean) = previous || !isRead(operation)
    fun canCancel(state: FormalRunProjection) = !state.completedSuccessfully && !state.unknownEffects &&
        (if (state.cognitionSaved) state.canEndPostprocessing else !state.terminal || state.canEndFailed) &&
        state.dispatch !in setOf("dispatching", "uncertain")
    fun postprocessingSummaryResource(state: FormalRunProjection): Int? {
        if (!state.cognitionSaved || state.postprocessingState == "not_applicable") return null
        return when {
            state.postprocessingState == "ended" -> R.string.ui_formal_postprocessing_ended
            state.postprocessingState == "completed" -> R.string.ui_formal_postprocessing_completed
            state.postprocessingState == "ending" -> R.string.ui_formal_postprocessing_ending
            state.postprocessingState == "failed" || state.recoveryRequired || state.failure != null ||
                (state.terminal && !state.completedSuccessfully) -> R.string.ui_formal_postprocessing_recovery
            state.completedSuccessfully -> R.string.ui_formal_cognition_saved
            else -> R.string.ui_formal_postprocessing_pending
        }
    }
    fun historyProjection(source: String, value: JSONObject, offset: Int): FormalHistoryProjection {
        val records = value.getJSONArray("records"); require(records.length() <= 25)
        val entries = (0 until records.length()).map { run(records.getJSONObject(it)) }
        val total = integer(value, "total"); require(total >= offset + entries.size)
        return FormalHistoryProjection(source, entries, offset, total)
    }
    private fun failureDiagnostic(value: JSONObject): FormalFailureDiagnosticProjection? {
        val outer = optionalCode(value, "failure_outer_code")
        val model = optionalCode(value, "failure_model_error_code")
        val module = optionalCode(value, "failure_model_error_module")
        val timeout = optionalCode(value, "failure_model_timeout_subtype")
        require(outer == null || outer.matches(Regex("HUB-[A-Z0-9-]{1,64}")))
        require(model == null || model in setOf("MANAGER-001", "MANAGER-002", "MANAGER-003", "MSG-001", "MSG-002",
            "QUEUE-002", "QUEUE-003", "REMOTE-001", "REMOTE-002", "REMOTE-003", "REMOTE-004", "REMOTE-005", "REMOTE-006", "TASK-CANCELLED"))
        require(module == null || module in setOf("MANAGER", "MSG", "QUEUE", "REMOTE", "TASK"))
        require(module == null || model == null || model.substringBefore('-') == module)
        require(timeout == null || timeout in setOf("connect", "read", "write", "pool", "unknown", "total_budget"))
        val retryable = if (!value.has("failure_model_llm_error_retryable") || value.isNull("failure_model_llm_error_retryable")) null
            else boolean(value, "failure_model_llm_error_retryable")
        return if (listOf(outer, model, module, timeout, retryable).all { it == null }) null
            else FormalFailureDiagnosticProjection(outer, model, module, timeout, retryable)
    }
    fun period(kind: String, value: String): String {
        require(kind in kinds)
        if (kind == "weekly_journal") {
            val match = Regex("([0-9]{4})-W([0-9]{2})").matchEntire(value) ?: error("period")
            val year = match.groupValues[1].toInt(); val week = match.groupValues[2].toInt()
            require(year in 1..9999 && week in 1..53)
            val day = LocalDate.of(year, 1, 4).with(IsoFields.WEEK_OF_WEEK_BASED_YEAR, week.toLong())
                .with(ChronoField.DAY_OF_WEEK, 1)
            require(day.get(IsoFields.WEEK_BASED_YEAR) == year && day.get(IsoFields.WEEK_OF_WEEK_BASED_YEAR) == week)
        } else if (kind == "monthly_journal") {
            require(value.matches(Regex("[0-9]{4}-[0-9]{2}")))
            require(java.time.YearMonth.parse(value).year in 1..9999)
        } else if (kind == "yearly_journal") {
            require(value.matches(Regex("[0-9]{4}")) && value.toInt() in 1..9999)
        } else {
            require(value.matches(Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}")))
            require(LocalDate.parse(value).year in 1..9999)
        }
        return value
    }
    fun enqueue(kind: String, period: String, invocation: String): JSONObject {
        require(invocation.isNotBlank() && invocation.toByteArray(Charsets.UTF_8).size <= 256)
        return JSONObject().put("task_kind", kind).put("period_key", period(kind, period)).put("invocation_id", invocation)
    }
    fun enqueueCurrent(kind: String, invocation: String): JSONObject {
        require(kind in kinds && invocation.isNotBlank() && invocation.toByteArray(Charsets.UTF_8).size <= 256)
        return JSONObject().put("task_kind", kind).put("invocation_id", invocation)
    }
    fun restoreEnqueue(value: JSONObject): JSONObject {
        val fields = value.keys().asSequence().toSet()
        val current = setOf("task_kind", "invocation_id")
        require(fields == current || fields == current + "period_key")
        return if (value.has("period_key")) enqueue(value.getString("task_kind"), value.getString("period_key"), value.getString("invocation_id"))
            else enqueueCurrent(value.getString("task_kind"), value.getString("invocation_id"))
    }
    fun enqueueOperation(value: JSONObject) = if (value.has("period_key")) "enqueue" else "enqueue.current"
    fun currentEntryRejected(code: String?) = code in setOf("xingshi.formal.manual_interval_too_short",
        "xingshi.formal.manual_period_completed", "xingshi.formal.period_not_complete", "xingshi.formal.period_not_started",
        "xingshi.formal.first_memory_missing", "xingshi.formal.period_before_first_memory")
    fun snapshot(runId: String?) = JSONObject().apply { if (runId != null) put("run_id", id(runId)) }
    fun status(runId: String) = JSONObject().put("run_id", id(runId))
    fun pulseProjection(value: JSONObject, expectedRunId: String): FormalPulseProjection {
        require(value.keys().asSequence().toSet() == setOf("schema_version", "run_id", "checked_at_unix_ms",
            "process_responsive", "service_active", "formal_active_count", "beichen_active_count",
            "observed_phase", "observed_at_unix_ms", "state"))
        require(integer(value, "schema_version") == 2L && boolean(value, "process_responsive"))
        val rawRunId = value.get("run_id"); require(rawRunId is String)
        val runId = id(rawRunId); require(runId == expectedRunId)
        val checkedAt = integer(value, "checked_at_unix_ms"); require(checkedAt >= 0)
        val formal = integer(value, "formal_active_count"); require(formal in 0..Int.MAX_VALUE.toLong())
        val beichen = integer(value, "beichen_active_count"); require(beichen in 0..Int.MAX_VALUE.toLong())
        val phase = optionalCode(value, "observed_phase")
        val observedAt = optionalTime(value, "observed_at_unix_ms")
        require((phase == null) == (observedAt == null))
        val authority = if (value.isNull("state")) null else value.getJSONObject("state")
        val state = authority?.let { record ->
            require(record.keys().asSequence().toSet() == setOf("scope", "run", "observed_at_unix_ms"))
            val scope = record.getJSONObject("scope")
            for (key in listOf("person_id", "workspace_id", "source_scope_id", "auth_session_id")) id(scope.getString(key))
            require(integer(scope, "auth_generation") > 0)
            run(record.getJSONObject("run")).also { require(it.runId == expectedRunId) }
        }
        val stateCheckedAt = authority?.let { integer(it, "observed_at_unix_ms").also { at -> require(at in 0..checkedAt) } }
        return FormalPulseProjection(runId, checkedAt, boolean(value, "service_active"),
            formal.toInt(), beichen.toInt(), phase, observedAt, state, stateCheckedAt)
    }
    fun advance(runId: String) = JSONObject().put("run_id", id(runId))
    fun cancel(run: FormalRunProjection) = JSONObject().put("run_id", id(run.runId))
        .put("expected_job_revision", run.revision)
        .put("job_id", id(run.jobId)).put("intent", if (run.canEndFailed && !run.canEndPostprocessing) "end_failed" else "cancel")
    fun recover(run: FormalRunProjection): JSONObject {
        require(run.recoveryRequired && run.recoveryAction in setOf("retry_model", "resume_local") && run.checkpointRevision > 0)
        return status(run.runId).put("expected_job_revision", run.revision)
            .put("expected_checkpoint_revision", run.checkpointRevision)
    }
    fun history(offset: Int = 0): JSONObject {
        require(offset in 0..1_000_000)
        return JSONObject().put("limit", 25).put("offset", offset)
    }
    fun manual(value: JSONObject): JSONObject {
        val manual = value.getJSONObject("manual")
        boolean(manual, "ready"); boolean(manual, "automatic_organizing")
        boolean(manual, "coordinator_initialized")
        optional(manual, "reason_code")
        for (key in listOf("supported_manual_kinds", "deferred_manual_kinds")) {
            val entries = manual.getJSONArray(key); require(entries.length() <= 7)
            for (index in 0 until entries.length()) require(entries.get(index) is String)
        }
        val health = value.getJSONObject("health")
        health.getString("status"); health.getString("formal_business_status")
        require(integer(health, "m01_watermark") >= 0)
        require(integer(manual, "checked_at_unix_ms") >= 0)
        chains(manual)
        return manual
    }
    fun snapshotProjection(value: JSONObject, expectedRunId: String?): FormalSnapshotProjection {
        val current = manual(value)
        val entries = chains(current)
        val projected = current.optJSONObject("run")?.let(::run)
        if (expectedRunId != null) require(projected != null && projected.runId == expectedRunId)
        if (projected?.completedSuccessfully == true) {
            val through = projected.organizedThrough
            val recorded = entries.singleOrNull { it.kind == projected.kind }?.organizedThrough
            require(through != null && recorded != null && recorded >= through)
        }
        return FormalSnapshotProjection(current, entries, projected, memoryIngestBlocked(value),
            integer(current, "checked_at_unix_ms"))
    }
    fun memoryIngestBlocked(value: JSONObject): Boolean {
        val health = value.getJSONObject("health")
        if (!health.has("memory_ingest_block") || health.isNull("memory_ingest_block")) return false
        val block = health.getJSONObject("memory_ingest_block")
        if (integer(block, "diagnostic_schema_version") != 1L ||
            block.getString("code") != "mobile.memory.logical_material_exceeds_budget") return false
        require(boolean(block, "last_attempt_only"))
        require(block.getString("stage") in setOf("m01_ingest", "m01_append"))
        require(block.getString("budget") in setOf("projection_aggregate", "logical_field", "physical_chunks"))
        require(integer(block, "actual_bytes") >= 0 && integer(block, "limit_bytes") > 0)
        return true
    }
    fun chains(manual: JSONObject): List<FormalChainProjection> {
        val values = manual.getJSONArray("chains")
        require(values.length() == kinds.size)
        val entries = (0 until values.length()).map { index ->
            val value = values.getJSONObject(index)
            val kind = value.getString("task_kind")
            val period = period(kind, value.getString("period_key"))
            val eligible = boolean(value, "eligible")
            require(value.has("reason_code"))
            val reason = optional(value, "reason_code")
            require(reason == null || reason in setOf("xingshi.formal.manual_interval_too_short",
                "xingshi.formal.manual_period_completed", "xingshi.formal.period_not_complete", "xingshi.formal.period_not_started",
                "xingshi.formal.first_memory_missing", "xingshi.formal.period_before_first_memory"))
            require(eligible == (reason == null))
            require(value.has("last_completed_at_unix_ms") && value.has("organized_through_unix_ms"))
            FormalChainProjection(kind, period, eligible, reason,
                optionalTime(value, "last_completed_at_unix_ms"), optionalTime(value, "organized_through_unix_ms"))
        }
        require(entries.map { it.kind }.toSet() == kinds.toSet())
        return kinds.map { kind -> entries.single { it.kind == kind } }
    }
    fun progressPercent(run: FormalRunProjection): Int =
        if (run.completedSuccessfully) 100 else (run.completed * 100 / run.total).coerceAtMost(99)
    fun run(value: JSONObject): FormalRunProjection {
        val completed = integer(value, "completed_steps"); val total = integer(value, "total_steps")
        val revision = integer(value, "job_revision")
        require(total in 1..64 && completed in 0..total && revision > 0)
        val runState = value.getString("run_status")
        val jobState = value.getString("job_state")
        val dispatch = value.getString("dispatch_state")
        require(runState in setOf("pending", "running", "completed", "completed_noop", "blocked", "failed", "cancelled"))
        require(jobState in setOf("created", "queued", "running", "paused", "cancel_requested", "cancelled", "succeeded", "failed", "interrupted"))
        require(dispatch in setOf("not_submitted", "dispatching", "submitted", "terminal_acked",
            "terminal_confirmed", "local_failed", "uncertain"))
        val automatic = boolean(value, "automatic_organizing")
        if (value.has("trigger_kind")) require(value.getString("trigger_kind") == if (automatic) "scheduled" else "manual")
        val receipt = optional(value, "receipt_id")?.let(::id)
        val coreCompleted = runState in setOf("completed", "completed_noop") && receipt != null
        if (value.has("core_completed")) require(boolean(value, "core_completed") == coreCompleted)
        val postprocessing = optionalCode(value, "postprocessing_state")
        require(postprocessing == null || postprocessing in setOf("not_applicable", "not_started", "pending",
            "failed", "ending", "completed", "ended"))
        val checkpoint = if (value.has("checkpoint_revision")) integer(value, "checkpoint_revision") else 0L
        val action = if (value.has("recovery_action")) optional(value, "recovery_action") else null
        require(checkpoint >= 0 && (action == null || action in setOf("retry_model", "resume_local")))
        if (action != null) require(checkpoint > 0 && boolean(value, "recovery_required"))
        if (jobState == "succeeded") require(runState in setOf("completed", "completed_noop") && receipt != null && completed == total)
        val through = if (value.has("organized_through_unix_ms")) optionalTime(value, "organized_through_unix_ms") else null
        if (jobState != "succeeded") require(through == null)
        val kind = value.getString("task_kind")
        val period = period(kind, value.getString("period_key"))
        if (postprocessing in setOf("ended", "completed")) require(coreCompleted && jobState == "succeeded")
        val canEndPostprocessing = if (value.has("can_end_postprocessing")) boolean(value, "can_end_postprocessing") else false
        if (canEndPostprocessing) require(coreCompleted && kind == "daily_cognition_and_temporary_knowledge" &&
            jobState in setOf("queued", "running", "failed") && dispatch in setOf("terminal_acked", "terminal_confirmed"))
        val failure = optionalCode(value, "failure_code")
        val canEndFailed = if (value.has("can_end_failed")) boolean(value, "can_end_failed") else false
        if (canEndFailed) require(jobState == "failed" && runState in setOf("pending", "running") &&
            failure != null && dispatch in setOf("terminal_acked", "terminal_confirmed"))
        return FormalRunProjection(id(value.getString("run_id")), id(value.getString("job_id")),
            kind, period, runState, jobState,
            optional(value, "current_step_id"), revision, completed.toInt(), total.toInt(), dispatch,
            failure, boolean(value, "recovery_required"), receipt, checkpoint, action, automatic, through,
            canEndFailed, failureDiagnostic(value),
            if (value.has("unknown_effects")) boolean(value, "unknown_effects") else false,
            optionalCode(value, "boundary_complete_state"), optionalCode(value, "boundary_cleanup_state"),
            optionalCode(value, "terminal_exit_state"), optionalCode(value, "process_cleanup_state"),
            if (value.has("boundary_required")) boolean(value, "boundary_required") else false,
            if (value.has("process_cleanup_pending")) boolean(value, "process_cleanup_pending") else false,
            postprocessing, canEndPostprocessing)
    }
}

/** Legacy compile contract for older instrumentation; never used by this page. */
internal class FormalMemoryDriverBudget {
    var active = false; private set
    var advances = 0; private set
    private var scope: String? = null
    private var runId: String? = null
    private var started = 0L
    fun begin(scope: String, run: FormalRunProjection, now: Long) {
        require(run.canAdvance)
        this.scope = scope; runId = run.runId; started = now; advances = 0; active = true
    }
    fun next(currentScope: String?, visible: Boolean, run: FormalRunProjection, now: Long): Boolean {
        if (!active) return false
        if (!visible || scope != currentScope || runId != run.runId || !run.canAdvance ||
            now < started || now - started >= FormalMemoryUiContract.WINDOW_MS || advances >= FormalMemoryUiContract.MAX_ADVANCES) {
            stop(); return false
        }
        advances++; return true
    }
    fun stop() { active = false }
}

/** Read-only task projection. The owner, not this page, advances accepted work. */
internal class FormalMemoryPage(
    context: Context,
    private val profile: UiDisplayProfile,
    private val invoke: (String, JSONObject, (JSONObject?, String?) -> Unit) -> Unit,
    private val currentScope: () -> String?,
    private val onAutomaticSettings: () -> Unit,
    private val organizingBlocked: () -> Boolean = { false },
    private val checkedNow: () -> Long = { Instant.now().toEpochMilli() },
) : LinearLayout(context) {
    private val handler = Handler(Looper.getMainLooper())
    private var scope: String? = null
    private var foreground = false
    private var released = false
    private var loaded = false
    private var manualConfirmed = false
    private var runConfirmed = false
    private var pending = false
    private var generation = 0L
    private var manual: JSONObject? = null
    private var chains = emptyList<FormalChainProjection>()
    private var run: FormalRunProjection? = null
    private var runId: String? = null
    private var pendingEnqueue: JSONObject? = null
    private var needsReconcile = false
    private var notice: String? = null
    private var memoryIngestBlocked = false
    private var completedProjectionRunId: String? = null
    private var settledProjectionRunId: String? = null
    private var lastCheckedAt: Long? = null
    private var pulse: FormalPulseProjection? = null
    private var pulsePending = false
    private var pulseUnconfirmed = false
    private var pulseGeneration = 0L
    private var pulseTimeout: Runnable? = null
    private var immediatePulse = false
    private var snapshotRequired = true
    private var immediateRecheck = false
    private var discoverCurrent = false
    private var statusScheduled = false
    private var hintRunId: String? = null
    private var hintRevision: Long? = null
    private var hintGeneration = 0L
    private var pendingOperation: String? = null
    private var timeout: Runnable? = null
    private var controlDialog: AlertDialog? = null
    private var afterDialogAction: (() -> Unit)? = null
    private var deferredHistory: FormalHistoryProjection? = null
    private var historyDialogOpen = false
    private var failedReadOperation: String? = null
    private var failedHistoryOffset = 0
    private val next = Runnable {
        statusScheduled = false
        if (canUsePulse()) readPulse()
        else {
            if (organizingBlocked() && run?.settled == true) discoverCurrent = true
            if (snapshotRequired || discoverCurrent || runId == null) read() else readStatus()
        }
    }
    private val labels = listOf(R.string.ui_formal_event, R.string.ui_formal_cognition, R.string.ui_formal_social,
        R.string.ui_formal_weekly, R.string.ui_formal_monthly, R.string.ui_formal_yearly)
    private val summary = text(R.string.ui_formal_disconnected)
    private val noticeView = text("").apply { tag = "formal:notice" }
    private val taskState = text("", strong = true).apply { tag = "formal:current-task" }
    private val taskPhase = text("").apply { tag = "formal:phase" }
    private val taskChecked = text("", baseline = 14).apply { tag = "formal:last-checked" }
    private val taskActivity = text("", baseline = 14).apply { tag = "formal:activity" }
    private val refresh = command(R.string.ui_formal_refresh, null, "refresh") {
        if (failedReadOperation == "list" && !readControlsBlocked()) showHistory(failedHistoryOffset)
        else if (snapshotRequired || discoverCurrent || runId == null) read() else readStatus()
    }.apply {
        contentDescription = text; tooltipText = contentDescription
        layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
    }
    private val history = command(R.string.ui_formal_history, R.drawable.ic_ui_calendar, "history") { showHistory() }
    private val reconcile = command(R.string.ui_formal_reconcile, R.drawable.ic_ui_check, "reconcile") { reconcileEnqueue() }
    private val cancel = command(R.string.ui_formal_cancel, R.drawable.ic_ui_x, "cancel", UiSemantics.CommandRole.DANGER) { cancelRun() }
    private val recover = command(R.string.ui_formal_recover, R.drawable.ic_ui_arrow_up, "recover", UiSemantics.CommandRole.PRIMARY) { recoverRun() }
    private val automatic = command(R.string.ui_formal_automatic_settings, R.drawable.ic_ui_calendar, "automatic") {
        if (visibleScope() && !pending && !readControlsBlocked()) { stopProjection(); onAutomaticSettings() }
    }
    private data class ChainViews(val kind: String, val through: TextView, val reason: TextView, val button: Button)
    private val chainViews = FormalMemoryUiContract.kinds.map { kind ->
        ChainViews(kind, text("", baseline = 14).apply { tag = "formal:through:$kind" },
            text("", baseline = 14).apply { tag = "formal:reason:$kind" },
            command(R.string.ui_formal_start, R.drawable.ic_ui_sparkles, "start:$kind") { enqueue(kind) })
    }

    init {
        orientation = VERTICAL; tag = "formal:page"
        addView(SettingsActionRow(context, profile).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(text(R.string.ui_formal_title, true), LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
            addView(refresh)
        })
        addView(summary); addView(noticeView)
        divider(); addView(text(R.string.ui_formal_current_progress, true).apply { tag = "formal:progress-title" })
        addView(taskState); addView(taskPhase); addView(taskChecked); addView(taskActivity)
        addView(SettingsActionRow(context, profile).apply {
            addView(reconcile); addView(recover); addView(cancel)
        })
        divider(); addView(text(R.string.ui_formal_task, true))
        addView(text(R.string.ui_formal_api_cost_notice, baseline = 13).apply { setTextColor(UiSemantics.Tone.ATTENTION.ink) })
        chainViews.forEachIndexed { index, controls ->
            if (index > 0) divider()
            addView(SettingsActionRow(context, profile).apply {
                addView(LinearLayout(context).apply {
                    orientation = VERTICAL
                    addView(text(labels[index], true)); addView(controls.through); addView(controls.reason)
                }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
                addView(controls.button)
            })
        }
        addView(history)
        divider(); addView(automatic); addView(text(R.string.ui_formal_automatic_cost))
        divider(); addView(text(R.string.ui_formal_about, true))
        for (description in listOf(R.string.ui_formal_event_description, R.string.ui_formal_cognition_description,
            R.string.ui_formal_social_description, R.string.ui_formal_weekly_description,
            R.string.ui_formal_monthly_description, R.string.ui_formal_yearly_description)) {
            addView(text(description))
        }
        render()
    }

    fun project(value: String?) {
        if (released) return
        if (scope != value) {
            diagnostic("scope_changed")
            stopProjection(); generation++; handler.removeCallbacksAndMessages(null)
            controlDialog?.dismiss(); controlDialog = null
            afterDialogAction = null
            scope = value; loaded = false; pending = false; pendingOperation = null; manual = null; chains = emptyList()
            run = null; runId = null; pendingEnqueue = null; needsReconcile = false; notice = null
            memoryIngestBlocked = false
            manualConfirmed = false; runConfirmed = false; deferredHistory = null; historyDialogOpen = false
            failedReadOperation = null; failedHistoryOffset = 0
            completedProjectionRunId = null; settledProjectionRunId = null; lastCheckedAt = null
            clearPulse()
            snapshotRequired = true; immediateRecheck = false; discoverCurrent = false
            hintRunId = null; hintRevision = null; hintGeneration = 0
        }
        dismissBlockedHistory()
        render(); readIfNeeded()
    }

    fun setForeground(value: Boolean) {
        if (released || foreground == value) return
        foreground = value
        if (!value) {
            diagnostic("foreground_hidden")
            stopProjection(); loaded = false; afterDialogAction = null
            controlDialog?.dismiss(); controlDialog = null; historyDialogOpen = false
        } else {
            if (canUsePulse()) { loaded = true; immediatePulse = true }
            else { snapshotRequired = true; immediateRecheck = true }
            showDeferredHistory(); readIfNeeded()
        }
        render()
    }

    fun onFormalStateChanged(sourceScope: String?, changedRunId: String? = null, revision: Long? = null) {
        if (released || sourceScope == null || sourceScope != scope || sourceScope != currentScope()) return
        if (changedRunId != null && !changedRunId.matches(Regex("[A-Za-z0-9_.:/-]{1,160}"))) return
        if (revision != null && revision <= 0) return
        val current = run
        if (changedRunId != null && revision != null && current?.runId == changedRunId &&
            current.revision >= revision && runConfirmed && !snapshotRequired) return
        hintRunId = changedRunId; hintRevision = revision; hintGeneration++
        if (changedRunId != null && changedRunId != runId || runId == null ||
            changedRunId == null && current?.settled == true && settledProjectionRunId == current.runId) discoverCurrent = true
        if (canUsePulse() && changedRunId == runId) immediatePulse = true
        else { snapshotRequired = true; immediateRecheck = true }
        diagnostic("state_change_hint")
        render(); readIfNeeded()
    }

    fun checkpoint(): JSONObject? = scope?.let { source ->
        if (runId == null && pendingEnqueue == null) null else JSONObject().put("scope", source).apply {
            runId?.let { put("run_id", it) }
            pendingEnqueue?.let { put("enqueue", JSONObject(it.toString())) }
        }
    }

    fun restore(value: JSONObject?) {
        if (released || value == null || value.optString("scope") != scope || scope != currentScope()) return
        try {
            runId = FormalMemoryUiContract.optional(value, "run_id")?.let(FormalMemoryUiContract::id)
            pendingEnqueue = value.optJSONObject("enqueue")?.let {
                FormalMemoryUiContract.restoreEnqueue(it)
            }
            stopProjection(); clearPulse(); loaded = false; runConfirmed = false; needsReconcile = true
            snapshotRequired = true; render(); readIfNeeded()
        } catch (_: Exception) {
            diagnostic("checkpoint_rejected", error = "mobile.formal.ui.invalid_checkpoint")
            notice = context.getString(R.string.ui_formal_invalid_response); render()
        }
    }

    private fun visibleScope() = !released && foreground && isAttachedToWindow && isShown && hasWindowFocus() &&
        scope != null && scope == currentScope()
    private fun readIfNeeded() {
        if (!pending && visibleScope()) {
            if (!loaded || immediateRecheck || immediatePulse) {
                immediateRecheck = false
                immediatePulse = false
                if (canUsePulse()) { loaded = true; readPulse() }
                else if (snapshotRequired || discoverCurrent || runId == null) read() else readStatus()
            } else scheduleStatus()
        }
    }
    private fun read() {
        if (!visibleScope() || pending) return
        loaded = true; immediateRecheck = false
        val expected = if (discoverCurrent) null else runId
        val hintTicket = hintGeneration
        request("snapshot", FormalMemoryUiContract.snapshot(expected)) { value ->
            val projected = FormalMemoryUiContract.snapshotProjection(value, expected)
            val nextRun = projected.run
            if (nextRun != null && run?.runId == nextRun.runId) require(nextRun.revision >= run!!.revision)
            manual = projected.manual; manualConfirmed = true; chains = projected.chains
            memoryIngestBlocked = projected.memoryIngestBlocked
            if (nextRun != null) acceptRun(nextRun)
            else if (runId == null) runConfirmed = true
            needsReconcile = pendingEnqueue != null
            loaded = true
            if (hintGeneration == hintTicket) { snapshotRequired = false; discoverCurrent = false }
            else { snapshotRequired = true; immediateRecheck = true }
            if (nextRun != null || run == null) lastCheckedAt = projected.checkedAt
            notice = null
            val state = run
            if (nextRun?.settled == true) settledProjectionRunId = nextRun.runId
            if (nextRun?.completedSuccessfully == true && nextRun.settled) {
                require(state != null)
                completedProjectionRunId = state.runId
            }
        }
    }

    private fun readStatus() {
        val id = runId ?: return
        if (!visibleScope() || pending) return
        request("status", FormalMemoryUiContract.status(id)) { value ->
            applyRun(value); needsReconcile = pendingEnqueue != null; notice = null
            loaded = true
            lastCheckedAt = checkedNow()
            if (run?.settled == true && settledProjectionRunId != id) {
                snapshotRequired = true; immediateRecheck = true
            }
        }
    }
    private fun canUsePulse() = manualConfirmed && runConfirmed && runId != null && run?.runId == runId &&
        pendingEnqueue == null && !needsReconcile && !snapshotRequired && !discoverCurrent &&
        (run?.settled != true || settledProjectionRunId == runId)
    private fun readPulse() {
        observe("pulse", FormalMemoryUiContract.PULSE_TIMEOUT_MS) { value ->
            val id = runId ?: error("run")
            val observed = FormalMemoryUiContract.pulseProjection(value, id)
            pulse = observed; pulseUnconfirmed = false
            val state = observed.state
            if (state != null && observed.stateCheckedAt != null &&
                observed.checkedAt - observed.stateCheckedAt <= FormalMemoryUiContract.STATE_MAX_AGE_MS) {
                val previous = run ?: error("run")
                require(state.jobId == previous.jobId && state.revision >= previous.revision &&
                    state.checkpointRevision >= previous.checkpointRevision)
                acceptRun(state)
                if (state.settled && settledProjectionRunId != id) { snapshotRequired = true; immediateRecheck = true }
                false
            } else true
        }
    }
    private fun readObservedStatus() {
        observe("status", FormalMemoryUiContract.OBSERVATION_TIMEOUT_MS) { value ->
            applyRun(value); loaded = true; lastCheckedAt = checkedNow()
            pulseUnconfirmed = false
            if (run?.settled == true && settledProjectionRunId != runId) { snapshotRequired = true; immediateRecheck = true }
            false
        }
    }
    private fun observe(operation: String, delay: Long, done: (JSONObject) -> Boolean) {
        val source = scope ?: return
        val id = runId ?: return
        if (!visibleScope() || pending || pulsePending || !canUsePulse()) return
        handler.removeCallbacks(next); statusScheduled = false; immediatePulse = false
        pulsePending = true; val ticket = ++pulseGeneration
        val deadline = Runnable {
            if (!released && pulseGeneration == ticket && scope == source && currentScope() == source && runId == id) {
                pulseGeneration++; pulsePending = false; pulseTimeout = null; pulseUnconfirmed = true
                render(); if (operation == "pulse") readObservedStatus() else scheduleStatus()
            }
        }
        pulseTimeout = deadline; handler.postDelayed(deadline, delay); render()
        try {
            invoke(operation, FormalMemoryUiContract.status(id)) { value, failure -> post {
                if (released || pulseGeneration != ticket || scope != source || currentScope() != source || runId != id) return@post
                handler.removeCallbacks(deadline); pulseTimeout = null; pulsePending = false; pulseGeneration++
                var fallback = operation == "pulse"
                try {
                    require(failure == null && value != null)
                    fallback = done(value)
                } catch (_: Exception) { pulseUnconfirmed = true }
                render()
                if (fallback) readObservedStatus() else { readIfNeeded(); scheduleStatus() }
            } }
        } catch (_: Exception) {
            handler.removeCallbacks(deadline); pulseTimeout = null; pulseGeneration++; pulsePending = false
            pulseUnconfirmed = true; render()
            if (operation == "pulse") readObservedStatus() else scheduleStatus()
        }
    }
    private fun stopPulse() {
        pulseGeneration++; pulseTimeout?.let { handler.removeCallbacks(it) }; pulseTimeout = null
        pulsePending = false; immediatePulse = false
    }
    private fun clearPulse() { stopPulse(); pulse = null; pulseUnconfirmed = false }
    private fun scheduleStatus() {
        if (!visibleScope() || !needsObservation()) { stopProjection(); return }
        if (!pending && !pulsePending && !statusScheduled) {
            statusScheduled = true
            handler.postDelayed(next, FormalMemoryUiContract.STATUS_DELAY_MS)
        }
    }
    private fun needsObservation() = snapshotRequired || discoverCurrent || pendingEnqueue != null || needsReconcile ||
        !manualConfirmed || !runConfirmed || organizingBlocked() || run?.let {
            !it.settled || settledProjectionRunId != it.runId
        } == true
    private fun stopProjection() { handler.removeCallbacks(next); statusScheduled = false; stopPulse() }

    private fun ready(): Boolean = manual?.optBoolean("ready", false) == true
    private fun executionRequestAllowed() = manualConfirmed && FormalMemoryUiContract.executionRequestAllowed(manual)
    private fun supported(kind: String): Boolean = manual?.optJSONArray("supported_manual_kinds")?.let { values ->
        (0 until values.length()).any { values.getString(it) == kind }
    } == true
    private fun hasActiveJob() = FormalMemoryUiContract.readControlsBlocked(run, pendingEnqueue != null, false, false)
    private fun readControlsBlocked() = FormalMemoryUiContract.readControlsBlocked(run, pendingEnqueue != null,
        needsReconcile || !manualConfirmed || runId != null && !runConfirmed ||
            run?.let { it.settled && settledProjectionRunId != it.runId } == true, organizingBlocked())
    private fun enqueue(kind: String) {
        val chain = chains.singleOrNull { it.kind == kind } ?: return
        if (!visibleScope() || pending || !executionRequestAllowed() || !supported(kind) || !chain.eligible || readControlsBlocked()) return
        try {
            pendingEnqueue = FormalMemoryUiContract.enqueueCurrent(kind, UUID.randomUUID().toString())
            run = null; runId = null; runConfirmed = false; deferredHistory = null
            completedProjectionRunId = null; settledProjectionRunId = null; lastCheckedAt = null
            clearPulse()
            diagnostic("enqueue_requested", operation = "enqueue.current")
            submitEnqueue()
        } catch (_: Exception) { notice = context.getString(R.string.ui_formal_invalid_response); render() }
    }
    private fun reconcileEnqueue() {
        if (!visibleScope() || pending || pendingEnqueue == null) return
        // Reconcile the exact current or legacy request; never mint a new invocation.
        diagnostic("enqueue_reconcile_requested", operation = FormalMemoryUiContract.enqueueOperation(pendingEnqueue!!))
        submitEnqueue()
    }
    private fun submitEnqueue() {
        val payload = pendingEnqueue ?: return
        request(FormalMemoryUiContract.enqueueOperation(payload), JSONObject(payload.toString())) { value ->
            applyRun(value); pendingEnqueue = null; needsReconcile = false; notice = null
            if (run?.settled == true) { snapshotRequired = true; immediateRecheck = true }
        }
    }
    private fun applyRun(value: JSONObject) {
        val projected = FormalMemoryUiContract.run(value)
        if (runId != null) require(projected.runId == runId)
        if (run?.runId == projected.runId) require(projected.revision >= run!!.revision)
        acceptRun(projected)
    }
    private fun acceptRun(projected: FormalRunProjection) {
        if (runId != projected.runId) clearPulse()
        if (run != projected) { completedProjectionRunId = null; settledProjectionRunId = null }
        run = projected; runId = projected.runId; runConfirmed = true
    }
    private fun afterControlDialog(dialog: DialogInterface, source: String?, action: () -> Unit) {
        dialog.dismiss(); controlDialog = null; historyDialogOpen = false
        if (released || !foreground || source == null || scope != source || currentScope() != source) return
        // Dialog buttons run before the parent window regains focus.
        afterDialogAction = { if (visibleScope() && scope == source && !pending) action() }
        post { runAfterDialog() }
    }
    private fun runAfterDialog() {
        if (!visibleScope()) return
        val action = afterDialogAction ?: return
        afterDialogAction = null
        action()
    }
    private fun showHistory(offset: Int = 0) {
        if (!visibleScope() || pending || readControlsBlocked()) return
        val source = scope ?: return
        failedHistoryOffset = offset; deferredHistory = null
        stopProjection()
        request("list", FormalMemoryUiContract.history(offset)) { value ->
            deferredHistory = FormalMemoryUiContract.historyProjection(source, value, offset)
            showDeferredHistory()
        }
    }
    private fun dismissBlockedHistory() {
        if (!readControlsBlocked()) return
        deferredHistory = null
        if (historyDialogOpen) { controlDialog?.dismiss(); controlDialog = null; historyDialogOpen = false }
    }
    private fun showDeferredHistory() {
        val result = deferredHistory ?: return
        if (scope != result.sourceScope || currentScope() != result.sourceScope) { deferredHistory = null; return }
        if (readControlsBlocked()) { dismissBlockedHistory(); return }
        if (!result.canDisplay(currentScope(), visibleScope(), pending)) return
        deferredHistory = null
        val entries = result.entries; val source = result.sourceScope
        val offset = result.offset; val total = result.total
        controlDialog?.dismiss()
        val dialog = AlertDialog.Builder(context).setTitle(R.string.ui_formal_history)
        if (entries.isEmpty()) dialog.setMessage(R.string.ui_formal_history_empty)
        else dialog.setAdapter(object : ArrayAdapter<String>(context, android.R.layout.simple_list_item_1, entries.map { state ->
                val index = FormalMemoryUiContract.kinds.indexOf(state.kind)
                val label = if (index >= 0) context.getString(labels[index]) else state.kind
                "$label · ${state.period}\n${runSummary(state)}"
            }) {
                override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
                    super.getView(position, convertView, parent).also { SettingsLayout.choiceItem(it, profile) }
            }) { selectedDialog, index ->
                afterControlDialog(selectedDialog, source) {
                    if (readControlsBlocked()) return@afterControlDialog
                    runId = entries[index].runId; run = entries[index]; runConfirmed = true; needsReconcile = false
                    notice = null; read(); render()
                }
            }
        dialog.setNegativeButton(android.R.string.cancel, null)
        if (offset > 0) dialog.setNeutralButton(R.string.ui_formal_previous) { selectedDialog, _ ->
            afterControlDialog(selectedDialog, source) { showHistory((offset - 25).coerceAtLeast(0)) }
        }
        if (offset + entries.size < total) dialog.setPositiveButton(R.string.ui_formal_next) { selectedDialog, _ ->
            afterControlDialog(selectedDialog, source) { showHistory(offset + 25) }
        }
        controlDialog = dialog.show().also { SettingsLayout.dialog(it, profile) }
        historyDialogOpen = true
    }
    private fun recoverRun() {
        val state = run ?: return; val source = scope
        if (!visibleScope() || pending || !executionRequestAllowed() || !runConfirmed || needsReconcile ||
            state.unknownEffects || state.recoveryAction == null) return
        stopProjection(); controlDialog?.dismiss()
        controlDialog = AlertDialog.Builder(context).setTitle(
            if (state.cognitionSaved) R.string.ui_formal_postprocessing_recover else R.string.ui_formal_recover)
            .setMessage(when {
                state.recoveryAction == "retry_model" -> R.string.ui_formal_retry_warning
                state.cognitionSaved -> R.string.ui_formal_postprocessing_resume_warning
                else -> R.string.ui_formal_resume_warning
            })
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(android.R.string.ok) { selectedDialog, _ ->
                afterControlDialog(selectedDialog, source) {
                    if (run != state || !executionRequestAllowed() || !runConfirmed || needsReconcile) return@afterControlDialog
                    request("recover", FormalMemoryUiContract.recover(state)) { value ->
                        applyRun(value); needsReconcile = false; notice = context.getString(R.string.ui_formal_recovered)
                        if (run?.settled == true) { snapshotRequired = true; immediateRecheck = true }
                    }
                }
            }.show().also { SettingsLayout.dialog(it, profile) }
    }
    private fun cancelRun() {
        val state = run ?: return
        if (!visibleScope() || pending || !runConfirmed || needsReconcile || !FormalMemoryUiContract.canCancel(state)) return
        stopProjection()
        if (state.canEndFailed || state.cognitionSaved) {
            val source = scope
            val title = if (state.cognitionSaved) R.string.ui_formal_postprocessing_end else R.string.ui_formal_end_failed
            controlDialog?.dismiss()
            controlDialog = AlertDialog.Builder(context).setTitle(title)
                .setMessage(if (state.cognitionSaved) R.string.ui_formal_postprocessing_end_warning else R.string.ui_formal_end_failed_warning)
                .setNegativeButton(android.R.string.cancel, null)
                .setPositiveButton(title) { selectedDialog, _ ->
                    afterControlDialog(selectedDialog, source) {
                        if (run == state && runConfirmed && !needsReconcile && FormalMemoryUiContract.canCancel(state)) cancelConfirmed(state)
                    }
                }.show().also { SettingsLayout.dialog(it, profile) }
        } else cancelConfirmed(state)
    }
    private fun cancelConfirmed(state: FormalRunProjection) {
        request("cancel", FormalMemoryUiContract.cancel(state)) { value ->
            applyRun(value); needsReconcile = false
            if (run?.settled == true) { snapshotRequired = true; immediateRecheck = true }
        }
    }

    private fun request(operation: String, payload: JSONObject, done: (JSONObject) -> Unit) {
        val source = scope ?: return
        if (!visibleScope() || pending) return
        pending = true; pendingOperation = operation; notice = null; val ticket = ++generation; stopProjection(); render()
        if (FormalMemoryUiContract.isRead(operation)) diagnostic("read_requested", operation)
        val deadline = Runnable {
            if (generation == ticket && scope == source && currentScope() == source && !released) {
                diagnostic("response_timeout", operation, "mobile.formal.ui.response_timeout")
                generation++; pending = false; pendingOperation = null; timeout = null
                requestFailed(operation, "mobile.formal.ui.response_timeout", unconfirmed = true); render(); scheduleStatus()
            }
        }
        timeout = deadline; handler.postDelayed(deadline, FormalMemoryUiContract.RESPONSE_TIMEOUT_MS)
        try {
            invoke(operation, payload) { value, failure -> post {
                if (released || generation != ticket || scope != source || currentScope() != source) return@post
                handler.removeCallbacks(deadline); timeout = null; pending = false; pendingOperation = null
                val error = failure ?: value?.optJSONObject("_host_error")?.optString("code")
                if (value == null || error != null) {
                    diagnostic("response_failed", operation, error)
                    requestFailed(operation, error)
                    if (operation == "enqueue.current" && FormalMemoryUiContract.currentEntryRejected(error)) {
                        // These checks reject BEFORE the original task is created.
                        // Unknown outcomes must still retain exact-id reconciliation.
                        pendingEnqueue = null; needsReconcile = false; loaded = false; manualConfirmed = false
                        post { readIfNeeded() }
                    }
                } else {
                    try {
                        done(value); failedReadOperation = null
                        if (FormalMemoryUiContract.isRead(operation)) diagnostic("read_verified", operation)
                        if (!snapshotRequired && hintRunId != null && hintRevision != null && run?.runId == hintRunId &&
                            run!!.revision >= hintRevision!!) immediateRecheck = false
                    }
                    catch (_: Exception) {
                        diagnostic("response_rejected", operation, "mobile.formal.ui.invalid_response")
                        requestFailed(operation, "mobile.formal.ui.invalid_response")
                    }
                }
                render(); readIfNeeded(); scheduleStatus()
            } }
        } catch (_: Exception) {
            diagnostic("invocation_failed", operation, "mobile.formal.ui.invocation_unconfirmed")
            handler.removeCallbacks(deadline); timeout = null; generation++; pending = false; pendingOperation = null
            requestFailed(operation, "mobile.formal.ui.invocation_unconfirmed", unconfirmed = true); render(); scheduleStatus()
        }
    }
    private fun requestFailed(operation: String, code: String?, unconfirmed: Boolean = false) {
        needsReconcile = FormalMemoryUiContract.reconcileAfterFailure(operation, needsReconcile)
        if (FormalMemoryUiContract.isRead(operation)) {
            failedReadOperation = operation
            if (operation == "snapshot") { manualConfirmed = false; snapshotRequired = true }
            if (operation != "list") runConfirmed = false
            val label = context.getString(when (operation) {
                "list" -> R.string.ui_formal_history
                "status" -> R.string.ui_formal_task_status
                else -> R.string.ui_formal_snapshot_label
            })
            val timedOut = code == "mobile.formal.ui.response_timeout"
            notice = context.getString(if (timedOut) R.string.ui_formal_read_timeout else R.string.ui_formal_read_failed, label)
            if (!unconfirmed && code != null) notice += "\n" + errorText(code)
        } else {
            runConfirmed = false
            notice = if (unconfirmed) context.getString(R.string.ui_formal_response_unknown) else errorText(code)
        }
        if (code in setOf("component.scope_changed", "component.identity_unavailable",
                "xingshi.formal.auth_scope_changed", "mobile.formal_host.scope_changed")) {
            project(null)
            notice = context.getString(R.string.ui_formal_auth_changed)
        }
    }

    private fun diagnostic(reason: String, operation: String? = null, error: String? = null) {
        if (!MobileDiagnosticLog.isXingshiDetailDebugEnabled()) return
        val detail = JSONObject().put("reason", reason).put("projection_only", true)
            .put("foreground", foreground).put("pending", pending)
            .put("read_confirmed", runConfirmed).put("snapshot_confirmed", manualConfirmed)
            .put("completion_snapshot_confirmed", run?.runId != null && completedProjectionRunId == run?.runId)
        lastCheckedAt?.let { detail.put("last_checked_at_unix_ms", it) }
        operation?.let { detail.put("operation", it) }
        error?.takeIf { it.matches(Regex("[A-Za-z0-9_.:-]{1,160}")) }?.let { detail.put("error_code", it) }
        pendingEnqueue?.optString("invocation_id")?.takeIf { it.matches(Regex("[A-Za-z0-9_.:/-]{1,160}")) }
            ?.let { detail.put("invocation_id", it) }
        run?.let { state ->
            detail.put("run_id", state.runId).put("job_id", state.jobId).put("task_kind", state.kind)
                .put("run_status", state.runStatus).put("job_state", state.jobState)
                .put("completed_steps", state.completed).put("total_steps", state.total)
                .put("dispatch_state", state.dispatch).put("recovery_required", state.recoveryRequired)
                .put("job_revision", state.revision).put("checkpoint_revision", state.checkpointRevision)
                .put("unknown_effects", state.unknownEffects)
                .put("boundary_required", state.boundaryRequired).put("process_cleanup_pending", state.processCleanupPending)
                .put("core_completed", state.coreCompleted)
            state.postprocessingState?.let { detail.put("postprocessing_state", it) }
            state.stepId?.takeIf { it.matches(Regex("[A-Za-z0-9_.:/-]{1,160}")) }?.let { detail.put("current_step_id", it) }
            state.boundaryCompleteState?.let { detail.put("boundary_complete_state", it) }
            state.boundaryCleanupState?.let { detail.put("boundary_cleanup_state", it) }
            state.terminalExitState?.let { detail.put("terminal_exit_state", it) }
            state.processCleanupState?.let { detail.put("process_cleanup_state", it) }
        }
        MobileDiagnosticLog.record("formal.ui", detail.toString())
    }

    private fun errorText(code: String?): String {
        val resource = when (code) {
            "xingshi.formal.runtime_not_configured" -> R.string.ui_formal_runtime_not_configured
            "xingshi.formal.runtime_not_running" -> R.string.ui_formal_runtime_not_running
            "xingshi.formal.model_runtime_not_running" -> R.string.ui_formal_model_runtime_not_running
            "xingshi.formal.model_route_unavailable" -> R.string.ui_formal_no_model
            "xingshi.formal.catalog_incomplete" -> R.string.ui_formal_no_catalog
            "xingshi.formal.auth_scope_changed" -> R.string.ui_formal_auth_changed
            "xingshi.formal.manual_job_busy", "xingshi.formal.manual_period_owned" -> R.string.ui_formal_busy
            "xingshi.formal.manual_submission_uncertain", "xingshi.formal.manual_recovery_required" -> R.string.ui_formal_recovery
            "xingshi.formal.manual_current_recovery_required" -> R.string.ui_formal_recovery
            "xingshi.formal.manual_current_binding_invalid", "xingshi.formal.invocation_reuse_conflict" -> R.string.ui_formal_state_changed
            "xingshi.formal.manual_recovery_lease_active" -> R.string.ui_formal_lease_active
            "xingshi.formal.manual_recovery_unavailable" -> R.string.ui_formal_recovery_unavailable
            "xingshi.formal.manual_checkpoint_changed" -> R.string.ui_formal_state_changed
            "xingshi.formal.manual_interval_too_short" -> R.string.ui_formal_interval_short
            "xingshi.formal.manual_period_completed" -> R.string.ui_formal_period_completed
            "xingshi.formal.period_not_complete" -> R.string.ui_formal_period_not_complete
            "xingshi.formal.period_not_started" -> R.string.ui_formal_period_not_started
            "xingshi.formal.first_memory_missing" -> R.string.ui_formal_first_memory_missing
            "xingshi.formal.period_before_first_memory" -> R.string.ui_formal_period_before_first_memory
            "mobile.formal.ui.invalid_response" -> R.string.ui_formal_invalid_response
            "component.scope_changed", "component.identity_unavailable", "mobile.formal_host.scope_changed" -> R.string.ui_formal_auth_changed
            "xingshi.formal.read_deferred_organizing", "mobile.channels.runtime_busy" -> R.string.ui_formal_busy
            "mobile.memory.logical_material_exceeds_budget" -> R.string.ui_formal_memory_ingest_blocked
            "xingshi.formal.manual_reflection_evidence_not_ready", "xingshi.formal.manual_reflection_application_not_ready",
            "xingshi.formal.reflection_context_unavailable", "mobile.reflection.evidence_unavailable" -> R.string.ui_formal_reflection_blocked
            else -> R.string.ui_formal_error
        }
        return context.getString(resource)
    }

    private fun failureText(state: FormalRunProjection): String? {
        if (state.jobState == "cancelled" && state.settled) return null
        if (state.failure == null && !state.recoveryRequired) return null
        val detail = state.failureDiagnostic
        return listOfNotNull(
            if (state.cognitionSaved) context.getString(R.string.ui_formal_postprocessing_recovery) else state.failure?.let(::errorText),
            detail?.outerCode?.let { context.getString(R.string.ui_formal_failure_outer, it) },
            detail?.modelCode?.let { context.getString(R.string.ui_formal_failure_model, it) },
            detail?.module?.let { context.getString(R.string.ui_formal_failure_module, it) },
            detail?.timeoutSubtype?.let { context.getString(R.string.ui_formal_failure_timeout, it) },
            detail?.retryable?.let { context.getString(if (it) R.string.ui_formal_failure_retryable else R.string.ui_formal_failure_not_retryable) },
            if (state.recoveryRequired && !state.cognitionSaved) context.getString(R.string.ui_formal_recovery) else null).joinToString("\n")
    }

    private fun formatTime(value: Long) = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm")
        .withZone(ZoneId.systemDefault()).format(Instant.ofEpochMilli(value))
    private fun formatChecked(value: Long) = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")
        .withZone(ZoneId.systemDefault()).format(Instant.ofEpochMilli(value))
    private fun runSummary(state: FormalRunProjection): String = context.getString(
        FormalMemoryUiContract.postprocessingSummaryResource(state) ?: when {
            state.unknownEffects -> R.string.ui_formal_effects_unconfirmed
            state.closurePending -> R.string.ui_formal_waiting_closure
            state.completedSuccessfully -> R.string.ui_formal_completed
            state.jobState == "cancelled" -> R.string.ui_formal_cancelled
            state.recoveryRequired -> R.string.ui_formal_recovery
            state.terminal || state.failure != null -> R.string.ui_formal_failed
            else -> R.string.ui_formal_running
        })

    private fun stageText(state: FormalRunProjection): String {
        val phase = when (state.stepId) {
            "01-preflight" -> R.string.ui_formal_phase_preflight
            "02-source-manifest" -> R.string.ui_formal_phase_source
            "03-daily-event", "03-daily-cognition-and-temporary-knowledge", "03-daily-relationship-and-organization",
            "03-weekly-journal-write", "03-monthly-journal-write", "03-yearly-journal-write" ->
                if (state.dispatch == "submitted") R.string.ui_formal_phase_model else R.string.ui_formal_phase_model_waiting
            "04-commit" -> R.string.ui_formal_phase_commit
            "05-finalize" -> R.string.ui_formal_phase_finalize
            else -> R.string.ui_formal_phase_pending
        }
        return context.getString(R.string.ui_formal_stage_progress, context.getString(phase), state.completed, state.total)
    }
    private fun pulseText(): String {
        if (runId == null) return ""
        val observed = pulse
        val lines = mutableListOf<String>()
        if (pulseUnconfirmed) lines.add(context.getString(R.string.ui_formal_pulse_unconfirmed))
        if (observed != null) {
            lines.add(context.getString(R.string.ui_formal_pulse_last_checked, formatChecked(observed.checkedAt)))
            lines.add(context.getString(R.string.ui_formal_pulse_responsive,
                context.getString(if (observed.serviceActive) R.string.ui_formal_pulse_service_active else R.string.ui_formal_pulse_service_idle),
                observed.formalActiveCount, observed.beichenActiveCount))
            if (observed.observedPhase != null && observed.observedAt != null) {
                val phase = when {
                    observed.observedPhase.startsWith("wire.") -> R.string.ui_formal_pulse_wire
                    observed.observedPhase.startsWith("tools.") || observed.observedPhase == "tool.result" -> R.string.ui_formal_pulse_tools
                    observed.observedPhase.startsWith("model.") -> R.string.ui_formal_pulse_model
                    observed.observedPhase.startsWith("model_poll.") -> R.string.ui_formal_pulse_model_check
                    observed.observedPhase.startsWith("source_proof.") -> R.string.ui_formal_pulse_source
                    observed.observedPhase.startsWith("observe.") -> R.string.ui_formal_pulse_observe
                    else -> R.string.ui_formal_pulse_activity
                }
                lines.add(context.getString(R.string.ui_formal_pulse_last_activity, context.getString(phase), formatChecked(observed.observedAt)))
            }
        } else if (!pulseUnconfirmed && !pulsePending) lines.add(context.getString(R.string.ui_formal_pulse_never_checked))
        if (pulsePending) lines.add(context.getString(R.string.ui_formal_pulse_checking))
        return lines.joinToString("\n")
    }

    private fun render() {
        if (released) return
        val summaryLabel = when {
            scope == null -> context.getString(R.string.ui_formal_disconnected)
            pending && pendingOperation == "snapshot" -> context.getString(R.string.ui_formal_loading)
            manualConfirmed && ready() -> context.getString(R.string.ui_formal_ready)
            manualConfirmed && manual != null -> errorText(FormalMemoryUiContract.optional(manual!!, "reason_code"))
            else -> context.getString(R.string.ui_formal_unconfirmed)
        }
        UiSemantics.status(summary, profile, summaryLabel, when {
            pending -> UiSemantics.Tone.INFO
            needsReconcile || memoryIngestBlocked -> UiSemantics.Tone.ATTENTION
            else -> UiSemantics.Tone.NEUTRAL
        })
        val state = run
        val visibleNotice = notice ?: state?.let(::failureText) ?: if (memoryIngestBlocked)
            context.getString(R.string.ui_formal_memory_ingest_blocked) else null
        noticeView.text = visibleNotice ?: ""
        noticeView.setTextColor(if (state?.unknownEffects == true || memoryIngestBlocked)
            UiSemantics.Tone.ATTENTION.ink else UiSemantics.Tone.ERROR.ink)
        noticeView.visibility = if (visibleNotice == null) GONE else VISIBLE
        val completed = state?.completedSuccessfully == true
        val projectedCompletion = completed && state?.settled == true && completedProjectionRunId == state.runId
        val postprocessingSummary = state?.let(FormalMemoryUiContract::postprocessingSummaryResource)
        taskState.visibility = VISIBLE
        taskState.text = state?.let {
            val index = FormalMemoryUiContract.kinds.indexOf(it.kind)
            val label = if (index >= 0) context.getString(labels[index]) else context.getString(R.string.ui_formal_task)
            context.getString(R.string.ui_formal_task_period, label, it.period)
        } ?: context.getString(when {
            pendingEnqueue != null -> R.string.ui_formal_submission_pending
            organizingBlocked() -> R.string.ui_formal_task_discovery_pending
            scope == null || !manualConfirmed -> R.string.ui_formal_unconfirmed
            else -> R.string.ui_formal_no_current_task
        })
        taskPhase.text = state?.let {
            when {
                !runConfirmed || needsReconcile -> context.getString(R.string.ui_formal_unconfirmed)
                postprocessingSummary != null -> listOfNotNull(context.getString(postprocessingSummary), when {
                    projectedCompletion && it.organizedThrough != null ->
                        context.getString(R.string.ui_formal_completed_cutoff, formatTime(it.organizedThrough))
                    it.unknownEffects -> context.getString(R.string.ui_formal_effects_unconfirmed)
                    it.terminal && it.closurePending -> context.getString(R.string.ui_formal_waiting_closure)
                    it.completedSuccessfully -> context.getString(R.string.ui_formal_waiting_cutoff)
                    else -> null
                }).joinToString("\n")
                it.unknownEffects -> context.getString(R.string.ui_formal_effects_unconfirmed)
                it.closurePending -> context.getString(R.string.ui_formal_waiting_closure)
                projectedCompletion && it.organizedThrough != null ->
                    context.getString(R.string.ui_formal_completed_cutoff, formatTime(it.organizedThrough))
                it.completedSuccessfully -> context.getString(R.string.ui_formal_waiting_cutoff)
                it.settled && settledProjectionRunId != it.runId -> context.getString(R.string.ui_formal_waiting_eligibility)
                it.terminal || it.failure != null || it.recoveryRequired -> runSummary(it)
                else -> stageText(it)
            }
        } ?: ""
        taskPhase.visibility = if (taskPhase.text.isEmpty()) GONE else VISIBLE
        taskChecked.text = lastCheckedAt?.let {
            context.getString(R.string.ui_formal_last_checked, formatChecked(it)) +
                if (pending && FormalMemoryUiContract.isRead(pendingOperation.orEmpty()))
                    "\n" + context.getString(R.string.ui_formal_checking) else ""
        } ?: context.getString(R.string.ui_formal_never_checked)
        taskActivity.text = pulseText(); taskActivity.visibility = if (taskActivity.text.isEmpty()) GONE else VISIBLE
        val canRead = visibleScope() && !pending
        refresh.visibility = if (!loaded || needsReconcile || notice != null || memoryIngestBlocked || needsObservation()) VISIBLE else GONE
        refresh.isEnabled = canRead
        history.isEnabled = canRead && !readControlsBlocked()
        val idle = canRead && executionRequestAllowed() && !readControlsBlocked()
        automatic.isEnabled = canRead && !readControlsBlocked()
        chainViews.forEach { controls ->
            val chain = chains.singleOrNull { it.kind == controls.kind }
            controls.through.text = chain?.organizedThrough?.let {
                context.getString(R.string.ui_formal_organized_through, formatTime(it))
            } ?: context.getString(if (chain == null) R.string.ui_formal_unconfirmed else R.string.ui_formal_never)
            controls.reason.text = when {
                chain == null -> context.getString(R.string.ui_formal_unconfirmed)
                !chain.eligible && chain.reason == "xingshi.formal.manual_period_completed" -> context.getString(when (chain.kind) {
                    "weekly_journal" -> R.string.ui_formal_weekly_completed
                    "monthly_journal" -> R.string.ui_formal_monthly_completed
                    else -> R.string.ui_formal_yearly_completed
                })
                !chain.eligible && chain.reason == "xingshi.formal.manual_interval_too_short" && chain.lastCompletedAt != null ->
                    context.getString(R.string.ui_formal_interval_last_completed, formatTime(chain.lastCompletedAt))
                !chain.eligible -> errorText(chain.reason)
                organizingBlocked() || hasActiveJob() -> context.getString(R.string.ui_formal_busy)
                needsReconcile -> context.getString(R.string.ui_formal_unconfirmed)
                !manualConfirmed -> context.getString(R.string.ui_formal_unconfirmed)
                !ready() -> errorText(FormalMemoryUiContract.optional(manual!!, "reason_code"))
                else -> ""
            }
            controls.reason.visibility = if (controls.reason.text.isEmpty()) GONE else VISIBLE
            controls.button.isEnabled = idle && chain?.eligible == true && supported(controls.kind)
            controls.button.setText(if (state?.kind == controls.kind && !state.settled) R.string.ui_formal_running else R.string.ui_formal_start)
            controls.button.alpha = if (controls.button.isEnabled) 1f else .45f
        }
        reconcile.visibility = if (pendingEnqueue == null) GONE else VISIBLE; reconcile.isEnabled = canRead
        recover.visibility = if (state?.recoveryAction != null) VISIBLE else GONE
        recover.setText(if (state?.cognitionSaved == true) R.string.ui_formal_postprocessing_recover else R.string.ui_formal_recover)
        recover.isEnabled = canRead && executionRequestAllowed() && runConfirmed && !needsReconcile && state?.unknownEffects == false
        cancel.visibility = if (state != null && (!state.terminal || state.canEndFailed || state.canEndPostprocessing)) VISIBLE else GONE
        cancel.setText(when {
            state?.cognitionSaved == true -> R.string.ui_formal_postprocessing_end
            state?.canEndFailed == true -> R.string.ui_formal_end_failed
            else -> R.string.ui_formal_cancel
        })
        cancel.isEnabled = canRead && runConfirmed && !needsReconcile && state != null && FormalMemoryUiContract.canCancel(state)
        listOf(refresh, automatic, reconcile, recover, history, cancel).forEach { it.alpha = if (it.isEnabled) 1f else 0.45f }
    }
    private fun text(resource: Int, strong: Boolean = false, baseline: Int = 16) = text(context.getString(resource), strong, baseline)
    private fun text(value: String, strong: Boolean = false, baseline: Int = 16) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile, baseline); setTextColor(Palette.ink)
        if (strong) setTypeface(typeface, Typeface.BOLD)
        setPadding(0, dp(profile.spacing(if (strong) 8 else 4)), 0, dp(profile.spacing(4)))
        layoutParams = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
    }
    private fun command(title: Int, icon: Int?, name: String,
        role: UiSemantics.CommandRole = UiSemantics.CommandRole.SECONDARY, action: () -> Unit) = Button(context).apply {
        setText(title); tag = "formal:$name"; textSize = profile.font(14); isAllCaps = false
        minimumHeight = dp(profile.touchTarget); setTextColor(Palette.accent)
        val shape = GradientDrawable().apply { setColor(Palette.accentSoft); cornerRadius = dp(profile.corner).toFloat() }
        background = RippleDrawable(ColorStateList.valueOf(Palette.divider), shape, null)
        elevation = 0f; stateListAnimator = null
        SettingsLayout.command(this, profile, icon, role)
        setOnClickListener { action() }
        layoutParams = LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(profile.spacing(8)) }
    }
    private fun icon(title: Int, resource: Int, name: String, action: () -> Unit) = ImageButton(context).apply {
        tag = "formal:$name"; contentDescription = context.getString(title); tooltipText = contentDescription
        setImageResource(resource); imageTintList = ColorStateList.valueOf(Palette.accent)
        SettingsLayout.icon(this, profile)
        background = RippleDrawable(ColorStateList.valueOf(Palette.divider), null, null)
        setOnClickListener { action() }
        layoutParams = LayoutParams(dp(profile.touchTarget), dp(profile.touchTarget))
    }
    private fun divider() {
        addView(View(context).apply { setBackgroundColor(Palette.divider) }, LayoutParams(LayoutParams.MATCH_PARENT, dp(1)).apply {
            topMargin = dp(profile.spacing(12)); bottomMargin = dp(profile.spacing(8))
        })
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    override fun onAttachedToWindow() { super.onAttachedToWindow(); readIfNeeded(); render() }
    override fun onWindowFocusChanged(hasWindowFocus: Boolean) {
        super.onWindowFocusChanged(hasWindowFocus)
        if (!hasWindowFocus) { diagnostic("window_focus_lost"); stopProjection() } else { runAfterDialog(); showDeferredHistory(); readIfNeeded() }
        render()
    }
    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (visibility != VISIBLE) { diagnostic("view_hidden"); stopProjection(); loaded = false }
    }
    fun release() {
        if (released) return
        diagnostic("page_released")
        stopProjection(); released = true; generation++; handler.removeCallbacksAndMessages(null); timeout = null
        pending = false; pendingOperation = null; manual = null; chains = emptyList(); run = null; removeAllViews()
        controlDialog?.dismiss(); controlDialog = null
        afterDialogAction = null; deferredHistory = null; historyDialogOpen = false
    }
    override fun onDetachedFromWindow() { release(); super.onDetachedFromWindow() }
}
