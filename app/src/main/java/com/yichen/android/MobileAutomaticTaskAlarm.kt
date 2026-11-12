package com.yichen.android

import android.app.Activity
import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean

/** One native wake projection of the original repository's earliest timestamp. */
internal class MobileAutomaticTaskAlarm(context: Context) {
    private val context = context.applicationContext
    private val preferences = this.context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private val manager = this.context.getSystemService(AlarmManager::class.java)

    internal data class Scope(val identityId: String, val workspaceId: String) {
        init { require(identityId.isNotBlank() && workspaceId.isNotBlank()) }
        fun digest(): String = MessageDigest.getInstance("SHA-256")
            .digest((identityId + "\u0000" + workspaceId).toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
    }
    internal data class Signal(val scopeDigest: String, val dueAtMillis: Long, val nonce: String)
    internal class ConnectionAttempt(val scopeDigest: String, val authSession: String, val generation: Long) {
        private val entered = AtomicBoolean()
        fun enterOnce(): Boolean = entered.compareAndSet(false, true)
        fun isCurrent(current: ConnectionAttempt?, scope: String?, session: String, revision: Long,
            disconnected: Boolean): Boolean = current === this && !disconnected &&
            scopeDigest == scope && authSession == session && generation == revision
    }
    internal interface Owner {
        fun authenticatedScope(): Scope?
        fun handlesAlarmInForeground(): Boolean = false
        fun onAlarm(signal: Signal)
        fun onPlatformInvalidated()
    }

    fun exactAccessGranted(): Boolean = manager.canScheduleExactAlarms()

    fun arm(scope: Scope?, dueAtMillis: Long?): String = synchronized(lock) {
        val installed = installedAlarm
        if (installed != null && installed.dueAtMillis == dueAtMillis && installed.dueAtMillis > System.currentTimeMillis() &&
            scope != null && owner?.authenticatedScope() == scope && installed.scopeDigest == scope.digest() &&
            preferences.getBoolean("armed", false) && !preferences.getBoolean("pending", false) &&
            !preferences.getBoolean("rearm", false) && projection() == installed && exactAccessGranted()) {
            return@synchronized "armed"
        }
        installedAlarm = null
        manager.cancel(pendingIntent())
        preferences.edit().clear().commit()
        if (dueAtMillis == null) return@synchronized "cancelled"
        if (scope == null || owner?.authenticatedScope() != scope) return@synchronized "blocked_identity"
        if (dueAtMillis <= 0) return@synchronized "blocked_timestamp"
        val nonce = UUID.randomUUID().toString()
        val digest = scope.digest()
        check(preferences.edit().putString("scope", digest).putString("nonce", nonce)
            .putLong("due", dueAtMillis).putBoolean("rearm", true).commit()) { "mobile.schedule.alarm_storage_failed" }
        if (!exactAccessGranted()) return@synchronized "blocked_exact_alarm_permission"
        val intent = fireIntent().putExtra("scope", digest).putExtra("nonce", nonce).putExtra("due", dueAtMillis)
        try {
            manager.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, maxOf(System.currentTimeMillis(), dueAtMillis),
                PendingIntent.getBroadcast(context, REQUEST, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            check(preferences.edit().putBoolean("armed", true).putBoolean("rearm", false).commit()) {
                "mobile.schedule.alarm_storage_failed"
            }
            installedAlarm = Signal(digest, dueAtMillis, nonce)
            "armed"
        } catch (_: SecurityException) {
            "blocked_exact_alarm_permission"
        }
    }

    /** Call only from an explicit, explained Activity button; never a model tool. */
    fun requestExactAccess(activity: Activity) {
        check(!activity.isFinishing && !activity.isDestroyed)
        activity.startActivity(Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM,
            Uri.parse("package:${context.packageName}")))
    }

    fun bind(value: Owner?, bindingChanged: Boolean = false) = synchronized(lock) {
        if (owner !== value || bindingChanged) installedAlarm = null
        owner = value
        val signal = pendingSignal()
        if (signal != null && value?.authenticatedScope()?.digest() == signal.scopeDigest) {
            preferences.edit().putBoolean("pending", false).putBoolean("rearm", false).commit()
            value.onAlarm(signal)
        } else if (preferences.getBoolean("rearm", false) &&
            projection()?.scopeDigest == value?.authenticatedScope()?.digest() && value?.authenticatedScope() != null) {
            preferences.edit().putBoolean("rearm", false).commit()
            value.onPlatformInvalidated()
        }
    }

    private fun pendingSignal(): Signal? {
        if (!preferences.getBoolean("pending", false)) return null
        return projection()?.takeIf { it.dueAtMillis <= System.currentTimeMillis() }
    }

    private fun projection(): Signal? {
        val scope = preferences.getString("scope", null) ?: return null
        val nonce = preferences.getString("nonce", null) ?: return null
        val due = preferences.getLong("due", 0)
        return Signal(scope, due, nonce).takeIf(::validProjection)
    }

    fun recoveryScope(): String? = synchronized(lock) {
        projection()?.scopeDigest?.takeIf {
            preferences.getBoolean("pending", false) || preferences.getBoolean("rearm", false)
        }
    }

    fun needsRearm(): Boolean = synchronized(lock) { projection() != null && preferences.getBoolean("rearm", false) }

    fun deferUntilLogin(expectedScope: String) = synchronized(lock) {
        if (projection()?.scopeDigest == expectedScope) {
            installedAlarm = null
            preferences.edit().putBoolean("pending", false).putBoolean("rearm", true).commit()
        }
    }

    private fun receive(intent: Intent) = synchronized(lock) {
        if (intent.action != FIRE || !preferences.getBoolean("armed", false)) return@synchronized
        val signal = Signal(intent.getStringExtra("scope") ?: "", intent.getLongExtra("due", 0),
            intent.getStringExtra("nonce") ?: "")
        if (!accepts(signal, projection(), System.currentTimeMillis(), preferences.getBoolean("armed", false))) return@synchronized
        installedAlarm = null
        preferences.edit().putBoolean("armed", false).putBoolean("pending", true).commit()
        val current = owner
        if (current?.authenticatedScope()?.digest() == signal.scopeDigest && current.handlesAlarmInForeground()) {
            preferences.edit().putBoolean("pending", false).putBoolean("rearm", false).commit()
            current.onAlarm(signal)
        } else {
            val state = MobileTaskExecutionService.startForAlarm(context, signal)
            if (state != "starting" && state != "active") recoveryFailed(context, signal, state)
        }
    }

    private fun recoveryCurrent(signal: Signal): Boolean = projection() == signal &&
        preferences.getBoolean("pending", false) && signal.dueAtMillis <= System.currentTimeMillis()

    private fun resumeRecovery(signal: Signal): Boolean = synchronized(lock) {
        if (!recoveryCurrent(signal)) return@synchronized false
        val current = owner
        if (current?.authenticatedScope()?.digest() == signal.scopeDigest) {
            preferences.edit().putBoolean("pending", false).putBoolean("rearm", false).commit()
            current.onAlarm(signal)
        } else {
            val resume = coldAdmission ?: return@synchronized false
            resume(context, signal, true)
        }
        true
    }

    fun takeRecoveryFailure(scopeDigest: String): String? = synchronized(lock) {
        if (projection()?.scopeDigest != scopeDigest) return@synchronized null
        val code = preferences.getString("recovery_error", null)
        preferences.edit().remove("recovery_error").commit()
        code?.takeIf { it.matches(Regex("mobile\\.schedule\\.[a-z_]+")) }
    }

    private fun platformInvalidated(boot: Boolean) = synchronized(lock) {
        installedAlarm = null
        val signal = projection() ?: return@synchronized
        val update = preferences.edit().putBoolean("rearm", true)
        if (boot) update.putBoolean("armed", false).putBoolean("pending", false)
        update.commit()
        if (boot) {
            // The original resume vault rejects a different BOOT_COUNT. Do not
            // initialize or connect a model owner before the password login.
            MobileAutomaticTaskRecoveryNotifications(context).show(MobileAutomaticTaskRecoveryNotifications.Reason.LOGIN)
            return@synchronized
        }
        val current = owner
        if (current?.authenticatedScope()?.digest() == signal.scopeDigest) {
            preferences.edit().putBoolean("rearm", false).commit()
            current.onPlatformInvalidated()
        }
        else coldAdmission?.invoke(context, signal, false)
    }

    private fun fireIntent() = Intent(context, MobileAutomaticTaskAlarmReceiver::class.java).setAction(FIRE)
    private fun pendingIntent() = PendingIntent.getBroadcast(context, REQUEST, fireIntent(),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    companion object {
        private const val PREFS = "yichen_original_schedule_alarm"
        private const val REQUEST = 4101
        internal const val FIRE = "com.yichen.android.ORIGINAL_SCHEDULE_ALARM"
        private val lock = Any()
        // Process-local proof of installation; preferences alone do not prove the OS still holds it.
        private var installedAlarm: Signal? = null
        @Volatile private var owner: Owner? = null
        @Volatile private var coldAdmission: ((Context, Signal, Boolean) -> Unit)? = null
        @Volatile private var recoveryFailure: ((Context, Signal, String) -> Unit)? = null

        internal fun validProjection(value: Signal) = value.scopeDigest.matches(Regex("[0-9a-f]{64}")) &&
            value.dueAtMillis > 0 && runCatching { UUID.fromString(value.nonce).toString() == value.nonce }.getOrDefault(false)

        internal fun accepts(signal: Signal, stored: Signal?, now: Long, armed: Boolean) =
            armed && validProjection(signal) && signal == stored && signal.dueAtMillis <= now

        /** The Application may bind ONLY its existing authenticated cold owner. */
        internal fun installColdAdmission(callback: ((Context, Signal, Boolean) -> Unit)?) { coldAdmission = callback }
        internal fun installRecoveryFailure(callback: ((Context, Signal, String) -> Unit)?) { recoveryFailure = callback }

        internal fun recoveryCurrent(context: Context, signal: Signal): Boolean = synchronized(lock) {
            MobileAutomaticTaskAlarm(context).recoveryCurrent(signal)
        }

        internal fun rearmCurrent(context: Context, signal: Signal): Boolean = synchronized(lock) {
            val alarm = MobileAutomaticTaskAlarm(context)
            alarm.projection() == signal && alarm.preferences.getBoolean("rearm", false)
        }

        internal fun recoveryFailureCurrent(context: Context, signal: Signal): Boolean = synchronized(lock) {
            val alarm = MobileAutomaticTaskAlarm(context)
            alarm.projection() == signal && !alarm.preferences.getBoolean("pending", false)
        }

        internal fun resumeRecovery(context: Context, signal: Signal): Boolean =
            MobileAutomaticTaskAlarm(context).resumeRecovery(signal)

        internal fun recoveryFailed(context: Context, signal: Signal, code: String) {
            if (!code.matches(Regex("mobile\\.schedule\\.[a-z_]+"))) return
            val accepted = synchronized(lock) {
                val alarm = MobileAutomaticTaskAlarm(context)
                if (alarm.projection() != signal) false else {
                    // Do not turn a failed physical handoff into an automatic retry.
                    // A later explicit connection or independent platform event may rearm definitions.
                    installedAlarm = null
                    alarm.preferences.edit().putBoolean("pending", false).putBoolean("rearm", false)
                        .putString("recovery_error", code).commit()
                    true
                }
            }
            if (accepted) {
                recoveryFailure?.invoke(context, signal, code)
                MobileAutomaticTaskRecoveryNotifications(context).show(MobileAutomaticTaskRecoveryNotifications.Reason.FAILED)
            }
        }

        internal fun onBroadcast(context: Context, intent: Intent) {
            val alarm = MobileAutomaticTaskAlarm(context)
            if (intent.action == FIRE) alarm.receive(intent)
            else if (intent.action in setOf(AlarmManager.ACTION_SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED,
                    Intent.ACTION_TIME_CHANGED, Intent.ACTION_TIMEZONE_CHANGED, Intent.ACTION_BOOT_COMPLETED)) {
                alarm.platformInvalidated(intent.action == Intent.ACTION_BOOT_COMPLETED)
            }
        }
    }
}

class MobileAutomaticTaskAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) { MobileAutomaticTaskAlarm.onBroadcast(context, intent) }
}
