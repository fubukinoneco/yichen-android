package com.yichen.android

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.IBinder
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

/** Residency for a verified alarm handoff or actual original work, never idle plans. */
class MobileTaskExecutionService : Service() {
    internal interface Host {
        fun authenticatedScopeDigest(): String?
        fun originalActiveRunCount(): Int
        fun hasPendingMaintenance(): Boolean = false
        fun onForegroundReady()
        fun onState(state: String)
    }
    private data class Request(val host: Host?, val scope: String, val expires: Long,
        val handoff: MobileTaskWakeLease?, val signal: MobileAutomaticTaskAlarm.Signal? = null,
        val recoveryExpires: Long = 0L)
    private var request: Request? = null
    private var promoted = false
    private var cpu: MobileTaskWakeLease? = null
    private var executionExpired = false
    private val main = Handler(Looper.getMainLooper())
    private var latestStartId = 0
    private var idleStopPending = false
    private val idleStop = Runnable {
        idleStopPending = false
        val value = request
        val host = value?.host
        if (value != null && value.signal == null && (!notificationsGranted(this) || host == null ||
                host.authenticatedScopeDigest() != value.scope || host.originalActiveRunCount() <= 0 &&
                (executionExpired || !host.hasPendingMaintenance()))) retire()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        latestStartId = startId
        // Fulfil the platform start contract even if the queued work was cancelled
        // before this callback. Validation must not leave an unpromoted FGS start.
        try {
            if (!promoted) {
                val manager = getSystemService(NotificationManager::class.java)
                manager.createNotificationChannel(NotificationChannel(CHANNEL, getString(R.string.background_task_channel), NotificationManager.IMPORTANCE_LOW)
                    .apply { setSound(null, null); enableVibration(false); setShowBadge(false) })
                startForeground(ID, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
                promoted = true
                MobileDiagnosticLog.record("foreground.promoted", "startId=$startId")
            }
        } catch (error: Exception) {
            MobileDiagnosticLog.record("foreground.promotion_failed", error.javaClass.simpleName)
            intent?.getStringExtra("native_request")?.let { pending.remove(it) }
                ?.let { failRequest(this, it, "mobile.schedule.foreground_service_denied") }
            retire()
            return START_NOT_STICKY
        }
        val key = intent?.getStringExtra("native_request")
        val value = if (key == null) null else pending.remove(key)
        if (request != null) {
            value?.handoff?.let { runCatching { it.close() } }
            refresh(); return START_NOT_STICKY
        }
        val host = value?.host
        val signal = value?.signal
        if (value == null || value.expires <= SystemClock.elapsedRealtime() || !notificationsGranted(this)
            || (signal != null && !MobileAutomaticTaskAlarm.recoveryCurrent(this, signal))
            || (signal == null && (host == null || host.authenticatedScopeDigest() != value.scope
                || host.originalActiveRunCount() <= 0))) {
            if (value != null) failRequest(this, value, "mobile.schedule.foreground_start_expired")
            MobileDiagnosticLog.record("foreground.rejected", "missing=${value == null} startId=$startId")
            retire(); return START_NOT_STICKY
        }
        request = value.copy(handoff = null)
        try {
            getSystemService(NotificationManager::class.java).notify(ID, notification())
            val duration = if (signal == null) MobileTaskWakeLease.EXECUTION_MS
                else value.recoveryExpires - SystemClock.elapsedRealtime()
            check(duration > 0)
            cpu = newCpuLease(duration, signal != null)
            value.handoff?.close()
            current = this
            if (signal != null) {
                if (!MobileAutomaticTaskAlarm.resumeRecovery(this, signal)) failRecovery("mobile.schedule.alarm_admission_changed")
            } else {
                host?.onState("active")
                host?.onForegroundReady()
            }
        } catch (error: Exception) {
            MobileDiagnosticLog.record("foreground.admission_failed", error.javaClass.simpleName)
            retire()
            failRequest(this, value, "mobile.schedule.foreground_service_denied")
        }
        return START_NOT_STICKY
    }

    private fun notification(): Notification {
        val recovering = request?.signal != null
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle(getString(if (recovering) R.string.automatic_power_preparing else R.string.background_service_title))
            .apply {
                if (recovering) setContentText(getString(R.string.automatic_power_preparing_detail))
                else if (executionExpired) setContentText(getString(R.string.automatic_power_expired))
            }
            .setVisibility(Notification.VISIBILITY_PRIVATE).setOnlyAlertOnce(true).setOngoing(true)
            .setCategory(Notification.CATEGORY_SERVICE).build()
    }

    private fun newCpuLease(duration: Long, recovering: Boolean): MobileTaskWakeLease =
        MobileTaskWakeLease.native(this, main, if (recovering) "scheduled-recovery" else "scheduled-execution") {
            if (recovering) failRecovery("mobile.schedule.recovery_timeout")
            else {
                executionExpired = true
                request?.host?.onState("mobile.schedule.wake_lock_expired")
                if (promoted) getSystemService(NotificationManager::class.java).notify(ID, notification())
                refresh()
            }
        }.also { it.acquireOnce(duration) }

    private fun adopt(host: Host): Boolean {
        val value = request ?: return false
        if (!promoted || value.signal == null || value.host != null && value.host !== host ||
            value.scope != host.authenticatedScopeDigest()
            || host.originalActiveRunCount() <= 0 || value.recoveryExpires <= SystemClock.elapsedRealtime()) return false
        val executing = try { newCpuLease(MobileTaskWakeLease.EXECUTION_MS, false) }
            catch (_: Exception) { failRecovery("mobile.schedule.wake_lock_unavailable"); return false }
        // Acquire the executing lease before releasing the finite bootstrap lease.
        runCatching { cpu?.close() }
        cpu = executing
        request = value.copy(host = host, signal = null, recoveryExpires = 0L)
        executionExpired = false
        host.onState("active")
        getSystemService(NotificationManager::class.java).notify(ID, notification())
        return true
    }

    private fun finishRecoveryHandoff(host: Host, acceptedSignal: MobileAutomaticTaskAlarm.Signal?) {
        val value = request ?: return
        if (acceptedSignal != null && acceptedSignal != value.signal) return
        if (adopt(host)) { refresh(); return }
        if (request !== value) return
        if (acceptedSignal != null && promoted && value.scope == host.authenticatedScopeDigest() &&
            value.recoveryExpires > SystemClock.elapsedRealtime() && host.hasPendingMaintenance()) {
            // Original scheduler accepted the wake, but has not published active work yet.
            // Bind its host to the existing finite recovery lease; do not acquire or renew one.
            request = value.copy(host = host)
            refresh()
        } else retire()
    }

    private fun failRecovery(code: String) {
        val signal = request?.signal ?: return
        retire()
        MobileAutomaticTaskAlarm.recoveryFailed(this, signal, code)
    }

    internal fun refresh() {
        check(Looper.myLooper() == Looper.getMainLooper())
        val value = request ?: return
        if (!notificationsGranted(this)) {
            if (value.signal != null) failRecovery("mobile.schedule.notification_permission_required") else retire()
            return
        }
        if (value.signal != null) {
            if (value.recoveryExpires <= SystemClock.elapsedRealtime()) {
                failRecovery("mobile.schedule.recovery_timeout")
            } else value.host?.let { host ->
                if (host.authenticatedScopeDigest() != value.scope ||
                    host.originalActiveRunCount() <= 0 && !host.hasPendingMaintenance()) retire()
            }
            return
        }
        val host = value.host
        if (host == null || host.authenticatedScopeDigest() != value.scope) {
            retire()
        } else if (host.originalActiveRunCount() <= 0 && (executionExpired || !host.hasPendingMaintenance())) {
            // A terminal handoff can publish zero then actual reconciliation work
            // in one main-queue turn. Maintenance may retain this lease, never renew it.
            if (!idleStopPending) { idleStopPending = true; main.post(idleStop) }
        } else {
            main.removeCallbacks(idleStop)
            idleStopPending = false
        }
    }

    private fun retire() {
        val value = request
        main.removeCallbacks(idleStop)
        idleStopPending = false
        request = null
        runCatching { cpu?.close() }
        cpu = null
        promoted = false
        if (current === this) current = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf(latestStartId)
        MobileDiagnosticLog.record("foreground.retired", "startId=$latestStartId")
        value?.host?.takeIf { it.authenticatedScopeDigest() == value.scope }?.onState("stopped")
    }

    override fun onDestroy() {
        main.removeCallbacks(idleStop)
        idleStopPending = false
        if (current === this) current = null
        val value = request
        request = null
        runCatching { cpu?.close() }
        cpu = null
        promoted = false
        value?.host?.takeIf { it.authenticatedScopeDigest() == value.scope }?.onState("stopped")
        value?.signal?.let { MobileAutomaticTaskAlarm.recoveryFailed(this, it, "mobile.schedule.recovery_service_stopped") }
        // Killing this host is not permission to resume, cancel, or rerun a job.
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL = "yichen_active_automation"
        private const val ID = 4105
        private val pending = ConcurrentHashMap<String, Request>()
        private val handler = Handler(Looper.getMainLooper())
        @Volatile private var current: MobileTaskExecutionService? = null

        internal fun startForActiveRuns(context: Context, host: Host, allowStart: Boolean = true): String =
            updateForActiveRuns(context, host, allowStart, requireResidency = true)

        /** Existing accepted work can outlive residency; this does not admit new work. */
        internal fun reconcileForActiveRuns(context: Context, host: Host, allowStart: Boolean): String =
            updateForActiveRuns(context, host, allowStart, requireResidency = false)

        private fun updateForActiveRuns(context: Context, host: Host, allowStart: Boolean,
            requireResidency: Boolean): String {
            check(Looper.myLooper() == Looper.getMainLooper())
            val scope = host.authenticatedScopeDigest() ?: return "mobile.schedule.identity_unavailable"
            if (!scope.matches(Regex("[0-9a-f]{64}")) || host.originalActiveRunCount() <= 0) return "mobile.schedule.no_active_work"
            if (!notificationsGranted(context)) {
                current?.refresh()
                return "mobile.schedule.notification_permission_required"
            }
            current?.let { service ->
                if (service.request?.signal != null) service.adopt(host)
                service.refresh()
                val value = service.request
                if (service.promoted && value != null && value.signal == null && value.host === host && value.scope == scope
                    && host.authenticatedScopeDigest() == scope && host.originalActiveRunCount() > 0) {
                    if (service.executionExpired) return "mobile.schedule.wake_lock_expired"
                    host.onForegroundReady()
                    return "active"
                }
                if (current === service) return "mobile.schedule.foreground_service_scope_conflict"
            }
            pending.values.firstOrNull { it.host === host && it.scope == scope
                && it.expires > SystemClock.elapsedRealtime() }?.let { return "starting" }
            if (!allowStart) return if (requireResidency) "mobile.schedule.foreground_required"
                else "background_unprotected"
            return enqueueStart(context, host, scope, null)
        }

        /** Called only after the receiver validated the actual private FIRE projection. */
        internal fun startForAlarm(context: Context, signal: MobileAutomaticTaskAlarm.Signal): String {
            check(Looper.myLooper() == Looper.getMainLooper())
            if (!MobileAutomaticTaskAlarm.recoveryCurrent(context, signal)) return "mobile.schedule.alarm_admission_changed"
            if (!notificationsGranted(context)) {
                current?.refresh()
                return "mobile.schedule.notification_permission_required"
            }
            current?.let { service ->
                service.refresh()
                if (current === service) {
                    if (!service.promoted || service.request?.scope != signal.scopeDigest)
                        return "mobile.schedule.foreground_service_scope_conflict"
                    if (!MobileAutomaticTaskAlarm.resumeRecovery(context, signal)) return "mobile.schedule.alarm_admission_changed"
                    return "active"
                }
            }
            return enqueueStart(context, null, signal.scopeDigest, signal)
        }

        private fun enqueueStart(context: Context, host: Host?, scope: String,
            signal: MobileAutomaticTaskAlarm.Signal?): String {
            if (pending.isNotEmpty()) return "mobile.schedule.foreground_service_scope_conflict"
            val key = UUID.randomUUID().toString()
            val handoff = try {
                MobileTaskWakeLease.native(context, handler, "scheduled-handoff") {
                    pending.remove(key)?.let { failRequest(context, it, "mobile.schedule.foreground_start_timeout") }
                }.also { it.acquireOnce(MobileTaskWakeLease.HANDOFF_MS) }
            } catch (_: Exception) { return "mobile.schedule.wake_lock_unavailable" }
            val now = SystemClock.elapsedRealtime()
            val value = Request(host, scope, now + MobileTaskWakeLease.HANDOFF_MS, handoff, signal,
                if (signal == null) 0L else now + MobileTaskWakeLease.RECOVERY_MS)
            if (signal == null && (host == null || host.authenticatedScopeDigest() != scope || host.originalActiveRunCount() <= 0)) {
                runCatching { handoff.close() }
                return "mobile.schedule.no_active_work"
            }
            pending[key] = value
            MobileDiagnosticLog.record("foreground.requested", "active=${host?.originalActiveRunCount()} alarm=${signal != null}")
            return try {
                // Start within the real alarm/user-visible exemption, before Python restoration.
                context.startForegroundService(Intent(context, MobileTaskExecutionService::class.java).putExtra("native_request", key))
                "starting"
            } catch (error: Exception) {
                pending.remove(key)
                runCatching { handoff.close() }
                MobileDiagnosticLog.record("foreground.request_failed", "stage=start exception=${error.javaClass.simpleName} alarm=${signal != null}")
                "mobile.schedule.foreground_service_denied"
            }
        }

        private fun failRequest(context: Context, value: Request, code: String) {
            runCatching { value.handoff?.close() }
            value.host?.takeIf { it.authenticatedScopeDigest() == value.scope }?.onState(code)
            value.signal?.let { MobileAutomaticTaskAlarm.recoveryFailed(context, it, code) }
        }

        private fun notificationsGranted(context: Context): Boolean {
            val manager = context.getSystemService(NotificationManager::class.java)
            return context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED &&
                manager.areNotificationsEnabled() && manager.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
        }

        internal fun isRecovering(scope: String?): Boolean {
            val service = current ?: return false
            val value = service.request ?: return false
            return scope != null && service.promoted && value.signal != null && value.scope == scope &&
                value.recoveryExpires > SystemClock.elapsedRealtime()
        }

        internal fun recoverySignal(scope: String?): MobileAutomaticTaskAlarm.Signal? =
            current?.request?.signal?.takeIf { isRecovering(scope) && it.scopeDigest == scope }

        internal fun failCurrentRecovery(signal: MobileAutomaticTaskAlarm.Signal, code: String) {
            current?.takeIf { it.request?.signal == signal }?.failRecovery(code)
        }

        internal fun refreshCurrent(host: Host? = null) {
            val service = current ?: return
            if (host != null && service.request?.signal != null) service.adopt(host)
            service.refresh()
        }

        internal fun isActiveFor(host: Host): Boolean {
            val service = current ?: return false
            val value = service.request ?: return false
            return service.promoted && !service.executionExpired && value.signal == null &&
                value.host === host && value.scope == host.authenticatedScopeDigest() &&
                host.originalActiveRunCount() > 0
        }

        internal fun finishRecovery(scope: String, host: Host, acceptedSignal: MobileAutomaticTaskAlarm.Signal?) {
            val service = current ?: return
            if (service.request?.signal == null || service.request?.scope != scope) return
            service.finishRecoveryHandoff(host, acceptedSignal)
        }

        internal fun stopCurrent(context: Context, exceptRecoveryScope: String? = null) {
            pending.keys.toList().forEach { key -> pending.remove(key)?.let {
                failRequest(context, it, "mobile.schedule.foreground_start_cancelled")
            } }
            if (!isRecovering(exceptRecoveryScope)) current?.retire()
        }
    }
}
