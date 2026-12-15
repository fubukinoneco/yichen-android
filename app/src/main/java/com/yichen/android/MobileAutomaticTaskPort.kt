package com.yichen.android

import android.content.Context
import android.os.Handler
import android.os.Looper
import androidx.annotation.Keep
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** Native transport only; claims, execution and completion belong to the original scheduler. */
@Keep
internal class MobileAutomaticTaskPort(
    context: Context,
    private val scope: () -> MobileAutomaticTaskAlarm.Scope?,
    private val executionScope: () -> MobileExecutionDemandProjection.Scope?,
    private val foreground: () -> Boolean,
    private val onAlarm: (MobileAutomaticTaskAlarm.Signal) -> Unit,
    private val onInvalidated: () -> Unit,
    private val onStateChanged: (String) -> Unit,
    private val onActivityChanged: (Int) -> Unit = {},
    private val onWorkbenchActivityChanged: (Int) -> Unit = {},
    private val onFormalActivityChanged: (Int) -> Unit = {},
    private val onWorkbenchCompletion: () -> Unit = {},
    private val onWorkspaceOutputReady: (String, String, Long) -> Unit = { _, _, _ -> },
    private val hasNativePreviewConsumer: () -> Boolean = { false },
    private val onNativePreviewReady: (String, String, String) -> Unit = { _, _, _ -> },
) : MobileTaskExecutionService.Host, MobileAutomaticTaskAlarm.Owner {
    private val context = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val alarm = MobileAutomaticTaskAlarm(this.context)
    private val demand = MobileExecutionDemandProjection()
    private val formalDemand = MobileExecutionDemandProjection()
    private val formalDiagnostics = FormalDiagnosticActivity()
    private val formalStateLock = Any()
    private var formalStateScope: String? = null
    private val formalStates = LinkedHashMap<String, JSONObject>()
    private fun stateScope(): String? = executionScope()?.let { execution ->
        scope()?.digest()?.let { "$it:$execution" }
    }
    private val scheduledDefinition = AtomicBoolean()
    private val pendingSignal = AtomicReference<MobileAutomaticTaskAlarm.Signal?>()
    private data class Admission(val scope: String, val done: CountDownLatch = CountDownLatch(1),
        val allowed: AtomicBoolean = AtomicBoolean(false), val cancelled: AtomicBoolean = AtomicBoolean(false))
    private val admission = AtomicReference<Admission?>()
    private val leaseReconcilePending = AtomicBoolean()
    private var visibilityCycle = 0L
    private var reportedLeaseFailure: Triple<String?, Long, String>? = null
    private var reportedBackgroundResidency: Pair<String?, Long>? = null

    private fun scheduleLeaseReconcile() {
        if (!leaseReconcilePending.compareAndSet(false, true)) return
        main.post {
            leaseReconcilePending.set(false)
            reconcileExecutionLease(foreground())
        }
    }

    private fun reconcileExecutionLease(allowStart: Boolean) {
        check(Looper.myLooper() == Looper.getMainLooper())
        if (originalActiveRunCount() > 0) {
            // A physical TTS/delivery tail is already accepted work, not a new
            // execution admission. Without residency it may run, but cannot start an FGS here.
            reportLeaseState(MobileTaskExecutionService.reconcileForActiveRuns(context, this, allowStart),
                existingWork = true)
        } else MobileTaskExecutionService.refreshCurrent(this)
    }

    private fun reportLeaseState(state: String, existingWork: Boolean = false) {
        check(Looper.myLooper() == Looper.getMainLooper())
        // A changing original snapshot is not an execution failure.
        if (state == "mobile.schedule.no_active_work") return
        if (state == "active") {
            reportedLeaseFailure = null
            reportedBackgroundResidency = null
        }
        val unprotected = state == "background_unprotected" ||
            (existingWork && state == "mobile.schedule.notification_permission_required")
        if (unprotected) {
            val observation = authenticatedScopeDigest() to visibilityCycle
            if (reportedBackgroundResidency == observation) return
            reportedBackgroundResidency = observation
        }
        if (!unprotected && state.startsWith("mobile.schedule.")) {
            val failure = Triple(authenticatedScopeDigest(), visibilityCycle, state)
            if (reportedLeaseFailure == failure) return
            reportedLeaseFailure = failure
        }
        MobileDiagnosticLog.record("foreground.state", "state=$state active=${originalActiveRunCount()} foreground=${foreground()}")
        onStateChanged(if (unprotected) "background_unprotected" else state)
    }

    fun bindCurrentScope(preserveRecoveryScope: String? = null) {
        check(Looper.myLooper() == Looper.getMainLooper())
        demand.bind(executionScope())
        formalDemand.bind(executionScope())
        formalDiagnostics.bind(executionScope()?.toString())
        val bindingChanged = synchronized(formalStateLock) {
            val current = stateScope()
            if (formalStateScope == current) false else {
                formalStates.clear()
                formalStateScope = current
                true
            }
        }
        if (bindingChanged) clearAlarmSignal()
        alarm.bind(this, bindingChanged)
        if (scope() == null) {
            scheduledDefinition.set(false)
            admission.getAndSet(null)?.let { it.cancelled.set(true); it.done.countDown() }
            clearAlarmSignal()
            MobileTaskExecutionService.stopCurrent(context, preserveRecoveryScope)
        } else {
            MobileTaskExecutionService.refreshCurrent(this)
        }
    }

    // Called only by the injected original scheduler adapter, never by model payloads.
    fun armAlarmJson(timestampJson: String): String {
        val value = JSONObject(timestampJson)
        require(value.length() == 1 && value.has("due_at_millis"))
        val millis = if (value.isNull("due_at_millis")) null else value.getLong("due_at_millis")
        scheduledDefinition.set(millis != null && millis > 0 && scope() != null)
        return alarm.arm(scope(), millis)
    }

    fun publishActivity(activeCount: Int, maintenancePending: Boolean, authSession: String, generation: Long): Boolean {
        val expected = MobileExecutionDemandProjection.Scope(authSession, generation)
        if (expected != executionScope() || !demand.publishBeichen(activeCount, expected, maintenancePending)) return false
        main.post {
            if (executionScope() != expected) return@post
            // Preserve a brief active/terminal edge even when both posts wait on the main queue.
            onActivityChanged(activeCount)
            scheduleLeaseReconcile()
        }
        return true
    }

    // An enqueue hint only. Original workspace admission and delivery authorization remain authoritative.
    fun publishWorkspaceOutputReady(sourceWorkspaceId: String, authSession: String, generation: Long): Boolean {
        if (sourceWorkspaceId.isBlank() || sourceWorkspaceId.length > 128 || sourceWorkspaceId.any { it.isISOControl() }) return false
        val expected = MobileExecutionDemandProjection.Scope(authSession, generation)
        if (expected != executionScope()) return false
        return main.post {
            if (expected != executionScope()) return@post
            runCatching { onWorkspaceOutputReady(sourceWorkspaceId, authSession, generation) }
                .onFailure { MobileDiagnosticLog.record("workspace.output_wake.unavailable", "error_type=${it.javaClass.simpleName}") }
        }
    }

    fun publishNativePreviewReady(runId: String, sessionId: String, invocationId: String,
        authSession: String, generation: Long): Boolean {
        val expected = MobileExecutionDemandProjection.Scope(authSession, generation)
        if (executionScope() != expected || !hasNativePreviewConsumer()) return false
        return main.post {
            if (executionScope() == expected && hasNativePreviewConsumer()) onNativePreviewReady(runId, sessionId, invocationId)
        }
    }

    fun publishFormalActivity(activeCount: Int, authSession: String, generation: Long): Boolean {
        val expected = MobileExecutionDemandProjection.Scope(authSession, generation)
        if (expected != executionScope() || !formalDemand.publishBeichen(activeCount, expected)) return false
        main.post {
            if (executionScope() == expected) onFormalActivityChanged(formalActiveJobCount())
        }
        return true
    }

    fun formalActiveJobCount(): Int = if (executionScope() == null) 0 else formalDemand.beichenCount()

    fun publishFormalStateJson(value: String, authSession: String, generation: Long): Boolean = runCatching {
        if (value.length > 16_384) return false
        val expected = MobileExecutionDemandProjection.Scope(authSession, generation)
        if (executionScope() != expected) return false
        val record = JSONObject(value)
        val authority = record.getJSONObject("scope")
        require(authority.getString("auth_session_id") == authSession)
        require(authority.getLong("auth_generation") > 0)
        for (key in listOf("person_id", "workspace_id", "source_scope_id")) require(authority.getString(key).isNotBlank())
        require(record.getLong("observed_at_unix_ms") > 0)
        val state = record.getJSONObject("run")
        val runId = state.getString("run_id")
        require(runId.matches(Regex("(?:manual|scheduled)_run_[0-9a-f]{32}")))
        require(state.getString("job_id").matches(Regex("xjob_[0-9a-f]{32}")))
        val revision = state.getLong("job_revision")
        val checkpoint = state.getLong("checkpoint_revision")
        require(revision > 0 && checkpoint > 0)
        require(state.getInt("completed_steps") in 0..state.getInt("total_steps"))
        val changed = synchronized(formalStateLock) {
            if (executionScope() != expected || stateScope() != formalStateScope) return false
            val previous = formalStates[runId]?.getJSONObject("run")
            if (previous != null && (previous.getLong("job_revision") > revision ||
                    previous.getLong("checkpoint_revision") > checkpoint)) return false
            val changed = previous == null || previous.toString() != state.toString()
            formalStates[runId] = JSONObject(record.toString())
            while (formalStates.size > 50) formalStates.remove(formalStates.keys.first())
            changed
        }
        if (changed) main.post {
            if (executionScope() == expected) onStateChanged("formal.state.changed:$runId:$revision")
        }
        true
    }.getOrDefault(false)

    fun isXingshiDetailDebugEnabled(): Boolean = MobileDiagnosticLog.isXingshiDetailDebugEnabled()

    fun recordFormalDiagnosticJson(value: String): Boolean = runCatching {
        if (value.length > 4096) return false
        val safe = FormalDiagnosticContract.sanitize(JSONObject(value)) ?: return false
        formalDiagnostics.observe(safe, executionScope()?.toString())
        MobileDiagnosticLog.recordFormal(safe)
    }.getOrDefault(false)

    fun formalPulse(runId: String): JSONObject {
        val observed = formalDiagnostics.get(runId, executionScope()?.toString())
        val state = synchronized(formalStateLock) {
            if (stateScope() != formalStateScope) null else formalStates[runId]?.let { JSONObject(it.toString()) }
        }
        return JSONObject().put("schema_version", 2).put("run_id", runId)
            .put("checked_at_unix_ms", System.currentTimeMillis()).put("process_responsive", true)
            .put("service_active", MobileTaskExecutionService.isActiveFor(this))
            .put("formal_active_count", formalActiveJobCount()).put("beichen_active_count", beichenActiveRunCount())
            .put("observed_phase", observed?.first ?: JSONObject.NULL)
            .put("observed_at_unix_ms", observed?.second ?: JSONObject.NULL)
            .put("state", state ?: JSONObject.NULL)
    }

    fun recordDiagnosticJson(value: String) {
        if (value.length > 4096) return
        runCatching {
            val record = JSONObject(value)
            if (record.optString("category") == "beichen_chat_timeout") {
                MobileDiagnosticLog.recordBeichenChatTimeout(record)
                return
            }
            if (record.optString("category") == "tool_flow") {
                MobileDiagnosticLog.recordToolFlow(record)
                return
            }
            if (record.optString("category") == "formal") {
                MobileDiagnosticLog.capture(record, MobileDiagnosticLog.XINGSHI_SCOPE)
                return
            }
            if (record.optString("category") == "cognition") {
                MobileDiagnosticLog.captureCognition(record)
                return
            }
            val event = when (record.optString("category")) {
                "documents" -> "documents.read"
                "beichen_native_stream" -> "beichen.native_stream"
                else -> "search.transport"
            }
            MobileDiagnosticLog.record(event, record.toString())
        }
    }

    // The original WB owner supplies its real future/physical-lease count and identity fence.
    fun publishWorkbenchActivity(activeCount: Int, authSession: String, generation: Long): Boolean {
        val expected = MobileExecutionDemandProjection.Scope(authSession, generation)
        if (expected != executionScope() || !demand.publishWorkbench(activeCount, expected)) return false
        main.post {
            if (executionScope() != expected) return@post
            scheduleLeaseReconcile()
            onWorkbenchActivityChanged(workbenchActiveRunCount())
        }
        return true
    }

    fun publishWorkbenchCompletion(authSession: String, generation: Long): Boolean {
        val expected = MobileExecutionDemandProjection.Scope(authSession, generation)
        if (expected != executionScope()) return false
        main.post {
            if (executionScope() == expected) onWorkbenchCompletion()
        }
        return true
    }

    fun executionAdmission(): Boolean {
        check(Looper.myLooper() != Looper.getMainLooper())
        val expected = scope()?.digest() ?: return false
        if (beichenActiveRunCount() <= 0) return false
        if (foreground()) return scope()?.digest() == expected
        val ticket = Admission(expected)
        if (!admission.compareAndSet(null, ticket)) return false
        try {
            main.post {
                if (ticket.cancelled.get() || scope()?.digest() != expected || beichenActiveRunCount() <= 0) {
                    ticket.done.countDown()
                } else {
                    val state = MobileTaskExecutionService.startForActiveRuns(context, this, allowStart = false)
                    if (state != "starting" && state != "active") {
                        MobileDiagnosticLog.record("foreground.admission", "allowed=false reason=$state active=${originalActiveRunCount()} maintenance=${hasPendingMaintenance()} foreground=${foreground()}")
                        // Expected automatic deferral belongs to its pending task, not the current chat.
                        if (state != "mobile.schedule.foreground_required") reportLeaseState(state)
                        ticket.done.countDown()
                    }
                }
            }
            return ticket.done.await(10, TimeUnit.SECONDS) && ticket.allowed.get()
                && scope()?.digest() == expected && beichenActiveRunCount() > 0
        } finally {
            ticket.cancelled.set(true)
            admission.compareAndSet(ticket, null)
        }
    }

    override fun authenticatedScope(): MobileAutomaticTaskAlarm.Scope? = scope()
    override fun handlesAlarmInForeground(): Boolean = foreground() && scope() != null
    override fun authenticatedScopeDigest(): String? = scope()?.digest()
    override fun originalActiveRunCount(): Int = if (scope() == null) 0 else demand.totalCount()
    override fun hasPendingMaintenance(): Boolean = scope() != null && demand.maintenancePending()
    fun beichenActiveRunCount(): Int = if (scope() == null) 0 else demand.beichenCount()
    fun workbenchActiveRunCount(): Int = if (scope() == null) 0 else demand.workbenchCount()
    fun hasScheduledDefinition(): Boolean = scope() != null && scheduledDefinition.get()
    override fun onAlarm(signal: MobileAutomaticTaskAlarm.Signal) {
        if (scope()?.digest() != signal.scopeDigest) return
        if (pendingSignal.compareAndSet(null, signal)) onAlarm.invoke(signal)
    }
    fun hasAlarmSignal(signal: MobileAutomaticTaskAlarm.Signal): Boolean = pendingSignal.get() == signal

    fun discardAlarmSignal(signal: MobileAutomaticTaskAlarm.Signal) {
        pendingSignal.get()?.takeIf { it == signal }?.let { pendingSignal.compareAndSet(it, null) }
    }

    fun clearAlarmSignal() { pendingSignal.set(null) }

    fun takeAlarmSignalJson(expectedNonce: String): String {
        val signal = pendingSignal.get()
        return if (signal != null && signal.nonce == expectedNonce && scope()?.digest() == signal.scopeDigest &&
            pendingSignal.compareAndSet(signal, null)) JSONObject()
            .put("ok", true).put("due_at_millis", signal.dueAtMillis).put("scope_digest", signal.scopeDigest).toString()
        else JSONObject().put("ok", false).toString()
    }
    override fun onPlatformInvalidated() = onInvalidated.invoke()
    override fun onForegroundReady() {
        val ticket = admission.get() ?: return
        if (!ticket.cancelled.get() && scope()?.digest() == ticket.scope && beichenActiveRunCount() > 0) ticket.allowed.set(true)
        ticket.done.countDown()
    }
    override fun onState(state: String) {
        reportLeaseState(state)
        if (state != "active") admission.get()?.done?.countDown()
    }

    fun onForeground() {
        check(Looper.myLooper() == Looper.getMainLooper())
        visibilityCycle++
        reconcileExecutionLease(allowStart = true)
    }

    fun onBackground() {
        check(Looper.myLooper() == Looper.getMainLooper())
        // The owner calls this before leaving its visible state. Later ordinary
        // publications may reuse residency, but cannot invent a background exemption.
        reconcileExecutionLease(allowStart = foreground())
    }
    fun exactAccessGranted(): Boolean = alarm.exactAccessGranted()
    fun finishRecovery(scopeDigest: String, acceptedSignal: MobileAutomaticTaskAlarm.Signal?) {
        check(Looper.myLooper() == Looper.getMainLooper())
        MobileTaskExecutionService.finishRecovery(scopeDigest, this, acceptedSignal)
    }
    fun requestExactAccess(activity: android.app.Activity) = alarm.requestExactAccess(activity)
}
