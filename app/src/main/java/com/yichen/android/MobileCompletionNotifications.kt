package com.yichen.android

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.service.notification.StatusBarNotification
import java.security.MessageDigest
import java.util.UUID

internal enum class MobileCompletionStatus { COMPLETED, FAILED, CANCELLED, TIMED_OUT }

/** Only the authenticated business/presentation owner may assemble this fact. */
internal data class MobileCompletionFact(
    val authenticationScope: String,
    val conversationSessionId: String,
    // Stable original run/task reference, not an individual response or message ID.
    val completionRef: String,
    val status: MobileCompletionStatus,
    val newlyDurablyAccepted: Boolean,
)

/** An original pending interaction, not a completed or implicitly approved task. */
internal data class MobileConfirmationFact(
    val authenticationScope: String,
    val conversationSessionId: String,
    val runId: String,
    val interactionId: String,
    val expiresAtUnixMillis: Long? = null,
)

internal enum class MobileCompletionPostResult {
    POSTED, DUPLICATE, NOT_COMPLETED, NOT_NEW, INVALID_FACT, EXPIRED, STALE_SCOPE, TARGET_UNAVAILABLE,
    PERMISSION_REQUIRED, APP_BLOCKED, CHANNEL_BLOCKED, MANIFEST_MISSING, SYSTEM_UNAVAILABLE,
}

internal enum class MobileCompletionPermissionResult {
    GRANTED, REQUIRED, APP_BLOCKED, CHANNEL_BLOCKED, MANIFEST_MISSING, UNAVAILABLE,
    CANCELLED, DENIED, STALE_SCOPE, REQUEST_IN_FLIGHT,
}

internal enum class MobileCompletionLaunchResult { IGNORED, OPENED, STALE_SCOPE, TARGET_UNAVAILABLE, REJECTED }

internal object MobileCompletionNotificationContract {
    fun visibleId(value: String, maximum: Int) = value.isNotBlank() && value.length <= maximum &&
        value == value.trim() && value.none { it.code < 32 || it.code in 127..159 }

    fun valid(fact: MobileCompletionFact) = visibleId(fact.authenticationScope, 256) &&
        visibleId(fact.conversationSessionId, 128) && visibleId(fact.completionRef, 256)

    fun valid(fact: MobileConfirmationFact) = visibleId(fact.authenticationScope, 256) &&
        visibleId(fact.conversationSessionId, 128) && visibleId(fact.runId, 256) &&
        visibleId(fact.interactionId, 256) && (fact.expiresAtUnixMillis == null || fact.expiresAtUnixMillis > 0)

    fun expired(expiresAtUnixMillis: Long?, nowUnixMillis: Long = System.currentTimeMillis()) =
        expiresAtUnixMillis != null && expiresAtUnixMillis <= nowUnixMillis

    fun digest(vararg values: String): String = MessageDigest.getInstance("SHA-256")
        .digest(values.joinToString("\u0000").toByteArray(Charsets.UTF_8))
        .joinToString("") { "%02x".format(it.toInt() and 255) }

    fun scopeFingerprint(scope: String) = digest("completion-scope-v1", scope)
    fun eventKey(fact: MobileCompletionFact) = digest("completion-event-v1", fact.authenticationScope, fact.completionRef)
    fun eventKey(fact: MobileConfirmationFact) = digest("confirmation-event-v1", fact.authenticationScope, fact.runId, fact.interactionId)
    fun nonce(value: String?) = value != null && Regex("^[0-9a-f]{32}$").matches(value)
}

/** Event-only presentation. Root calls on its UI owner; no business acknowledgements or work. */
internal class MobileCompletionNotifications(
    context: Context,
    private val entryActivity: Class<out Activity>,
    private val currentAuthenticatedScope: () -> String?,
    private val targetIsVisible: (expectedScope: String, sessionId: String) -> Boolean,
    private val openVisibleConversation: (expectedScope: String, sessionId: String) -> Boolean,
    private val foreground: () -> Boolean,
) {
    companion object {
        const val PERMISSION_REQUEST = 1831
        const val CHANNEL_ID = "yichen_task_completion_v1"
        private const val NOTIFICATION_ID = 1831
        private const val TAG_PREFIX = "yichen-completion:"
        private const val MAX_RECENT_EVENTS = 1024
        private const val META_SCOPE = "yichen.completion.scope_digest"
        private const val META_SESSION = "yichen.completion.session"
        private const val META_NONCE = "yichen.completion.nonce"
        private const val META_EXPIRY = "yichen.completion.expires_at"
        private const val EXTRA_TAG = "yichen.completion.tag"
        private const val EXTRA_NONCE = "yichen.completion.tap_nonce"
    }

    private val app = context.applicationContext
    private val manager = app.getSystemService(NotificationManager::class.java)
    private val action = app.packageName + ".completion.OPEN"
    private var boundScope: String? = null
    private var identityBound = false
    private val recent = LinkedHashMap<String, String>()
    private var permissionDialog: AlertDialog? = null
    private var permissionScope: String? = null
    private var permissionReply: ((MobileCompletionPermissionResult) -> Unit)? = null
    private var systemPermissionPending = false

    private fun scope(): String? = try {
        currentAuthenticatedScope()?.takeIf { MobileCompletionNotificationContract.visibleId(it, 256) }
    } catch (_: Exception) { null }

    private fun foregroundAvailable() = try { foreground() } catch (_: Exception) { false }

    private fun owned(): List<StatusBarNotification> = manager?.activeNotifications?.filter {
        it.packageName == app.packageName && it.id == NOTIFICATION_ID &&
            it.tag?.startsWith(TAG_PREFIX) == true && it.notification.channelId == CHANNEL_ID
    }.orEmpty()

    private fun cancel(value: StatusBarNotification) {
        try { value.notification.contentIntent?.cancel() } catch (_: Exception) { }
        try { manager?.cancel(value.tag, value.id) } catch (_: Exception) { }
    }

    /** Call only after an authoritative identity snapshot, not a transient loading state. */
    @Synchronized fun synchronizeIdentity() {
        val current = scope()
        if (!identityBound || current != boundScope) {
            recent.clear(); boundScope = current; identityBound = true
            dismissPermissionPrompt()
        }
        val fingerprint = current?.let { MobileCompletionNotificationContract.scopeFingerprint(it) }
        try {
            owned().filter { fingerprint == null || it.notification.extras.getString(META_SCOPE) != fingerprint }.forEach(::cancel)
        } catch (_: Exception) { /* No business state changes when the system service is unavailable. */ }
    }

    @Synchronized fun clearOwnedNotifications() {
        dismissPermissionPrompt(); recent.clear()
        try { owned().forEach(::cancel) } catch (_: Exception) { }
    }

    @Synchronized fun cancelConversation(sessionId: String) {
        val fingerprint = scope()?.let { MobileCompletionNotificationContract.scopeFingerprint(it) } ?: return
        try {
            owned().filter { it.notification.extras.getString(META_SCOPE) == fingerprint &&
                it.notification.extras.getString(META_SESSION) == sessionId }.forEach(::cancel)
        } catch (_: Exception) { }
    }

    @Synchronized fun cancelConfirmation(authenticationScope: String, conversationSessionId: String, runId: String, interactionId: String) {
        val fact = MobileConfirmationFact(authenticationScope, conversationSessionId, runId, interactionId)
        if (!MobileCompletionNotificationContract.valid(fact) || scope() != authenticationScope) return
        val fingerprint = MobileCompletionNotificationContract.scopeFingerprint(authenticationScope)
        val tag = TAG_PREFIX + MobileCompletionNotificationContract.eventKey(fact)
        try {
            owned().filter { it.tag == tag && it.notification.extras.getString(META_SCOPE) == fingerprint &&
                it.notification.extras.getString(META_SESSION) == conversationSessionId }.forEach {
                if (scope() == authenticationScope) cancel(it)
            }
        } catch (_: Exception) { }
    }

    private fun ensureChannel() {
        val service = checkNotNull(manager)
        if (service.getNotificationChannel(CHANNEL_ID) != null) return
        service.createNotificationChannel(NotificationChannel(CHANNEL_ID,
            app.getString(R.string.ui_completion_channel), NotificationManager.IMPORTANCE_LOW).apply {
            description = app.getString(R.string.ui_completion_channel_description)
            setSound(null, null); enableVibration(false); enableLights(false)
            lockscreenVisibility = Notification.VISIBILITY_PRIVATE
        })
    }

    @Synchronized fun permissionState(): MobileCompletionPermissionResult = try {
        val declared = app.packageManager.getPackageInfo(app.packageName, PackageManager.GET_PERMISSIONS)
            .requestedPermissions?.contains(Manifest.permission.POST_NOTIFICATIONS) == true
        when {
            !declared -> MobileCompletionPermissionResult.MANIFEST_MISSING
            app.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED -> MobileCompletionPermissionResult.REQUIRED
            manager == null -> MobileCompletionPermissionResult.UNAVAILABLE
            !manager.areNotificationsEnabled() -> MobileCompletionPermissionResult.APP_BLOCKED
            manager.getNotificationChannel(CHANNEL_ID)?.importance == NotificationManager.IMPORTANCE_NONE -> MobileCompletionPermissionResult.CHANNEL_BLOCKED
            else -> MobileCompletionPermissionResult.GRANTED
        }
    } catch (_: Exception) { MobileCompletionPermissionResult.UNAVAILABLE }

    /** Explicit user action only. No constructor, completion or identity hook requests permission. */
    @Synchronized fun requestPermission(activity: Activity, reply: (MobileCompletionPermissionResult) -> Unit) {
        val current = scope()
        if (current == null || !foregroundAvailable() || activity.isFinishing || activity.isDestroyed) {
            reply(MobileCompletionPermissionResult.UNAVAILABLE); return
        }
        if (systemPermissionPending) { reply(MobileCompletionPermissionResult.REQUEST_IN_FLIGHT); return }
        val state = permissionState()
        if (state != MobileCompletionPermissionResult.REQUIRED) { reply(state); return }
        dismissPermissionPrompt()
        permissionScope = current; permissionReply = reply
        val dialog = AlertDialog.Builder(activity).setTitle(R.string.ui_completion_permission_title)
            .setMessage(R.string.ui_completion_permission_message)
            .setNegativeButton(android.R.string.cancel) { _, _ -> finishPermission(MobileCompletionPermissionResult.CANCELLED) }
            .setPositiveButton(R.string.ui_completion_permission_allow) { _, _ ->
                if (scope() != current || !foregroundAvailable() || activity.isFinishing || activity.isDestroyed) {
                    finishPermission(MobileCompletionPermissionResult.STALE_SCOPE)
                } else try {
                    systemPermissionPending = true
                    activity.requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), PERMISSION_REQUEST)
                } catch (_: Exception) {
                    systemPermissionPending = false
                    finishPermission(MobileCompletionPermissionResult.UNAVAILABLE)
                }
            }.create()
        dialog.setOnCancelListener { finishPermission(MobileCompletionPermissionResult.CANCELLED) }
        dialog.setOnDismissListener { if (permissionDialog === dialog) permissionDialog = null }
        permissionDialog = dialog
        try { dialog.show() } catch (_: Exception) { finishPermission(MobileCompletionPermissionResult.UNAVAILABLE) }
    }

    @Synchronized fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray): Boolean {
        if (requestCode != PERMISSION_REQUEST) return false
        systemPermissionPending = false
        if (permissionReply == null) return true
        val result = when {
            permissionScope != scope() -> MobileCompletionPermissionResult.STALE_SCOPE
            permissions.isEmpty() || grantResults.isEmpty() -> MobileCompletionPermissionResult.CANCELLED
            permissions.size != 1 || permissions[0] != Manifest.permission.POST_NOTIFICATIONS || grantResults.size != 1 -> MobileCompletionPermissionResult.UNAVAILABLE
            grantResults[0] != PackageManager.PERMISSION_GRANTED -> MobileCompletionPermissionResult.DENIED
            else -> permissionState()
        }
        finishPermission(result)
        return true
    }

    private fun finishPermission(result: MobileCompletionPermissionResult) {
        val reply = permissionReply
        permissionReply = null; permissionScope = null
        val dialog = permissionDialog; permissionDialog = null
        try { dialog?.dismiss() } catch (_: Exception) { }
        try { reply?.invoke(result) } catch (_: Exception) { }
    }

    /** Cancels our rationale/callback; Android owns any system dialog already opened. */
    @Synchronized fun dismissPermissionPrompt() { finishPermission(MobileCompletionPermissionResult.CANCELLED) }

    @Synchronized fun postCompleted(fact: MobileCompletionFact): MobileCompletionPostResult {
        if (!MobileCompletionNotificationContract.valid(fact)) return MobileCompletionPostResult.INVALID_FACT
        if (fact.status != MobileCompletionStatus.COMPLETED) return MobileCompletionPostResult.NOT_COMPLETED
        if (!fact.newlyDurablyAccepted) return MobileCompletionPostResult.NOT_NEW
        // Global replay prevention comes from the owner's original durable first-acceptance fact.
        return post(fact.authenticationScope, fact.conversationSessionId,
            MobileCompletionNotificationContract.eventKey(fact), R.string.ui_completion_title, R.drawable.ic_ui_check)
    }

    @Synchronized fun postConfirmation(fact: MobileConfirmationFact): MobileCompletionPostResult {
        if (!MobileCompletionNotificationContract.valid(fact)) return MobileCompletionPostResult.INVALID_FACT
        return post(fact.authenticationScope, fact.conversationSessionId,
            MobileCompletionNotificationContract.eventKey(fact), R.string.ui_confirmation_title, R.drawable.ic_ui_info,
            fact.expiresAtUnixMillis, rememberFailedAttempt = false)
    }

    private fun post(authenticationScope: String, conversationSessionId: String, key: String, title: Int, icon: Int,
        expiresAtUnixMillis: Long? = null, rememberFailedAttempt: Boolean = true): MobileCompletionPostResult {
        if (MobileCompletionNotificationContract.expired(expiresAtUnixMillis)) return MobileCompletionPostResult.EXPIRED
        if (scope() != authenticationScope) return MobileCompletionPostResult.STALE_SCOPE
        synchronizeIdentity()
        if (scope() != authenticationScope) return MobileCompletionPostResult.STALE_SCOPE
        val visible = try { targetIsVisible(authenticationScope, conversationSessionId) } catch (_: Exception) { false }
        if (!visible) return MobileCompletionPostResult.TARGET_UNAVAILABLE
        if (scope() != authenticationScope) return MobileCompletionPostResult.STALE_SCOPE
        if (MobileCompletionNotificationContract.expired(expiresAtUnixMillis)) return MobileCompletionPostResult.EXPIRED
        val sessionHash = MobileCompletionNotificationContract.digest(conversationSessionId)
        recent[key]?.let { return if (it == sessionHash) MobileCompletionPostResult.DUPLICATE else MobileCompletionPostResult.INVALID_FACT }
        fun remember() {
            recent[key] = sessionHash
            while (recent.size > MAX_RECENT_EVENTS) recent.remove(recent.keys.first())
        }
        // A still-pending confirmation may retry after permission/system recovery; completions retain their original policy.
        if (rememberFailedAttempt) remember()
        when (permissionState()) {
            MobileCompletionPermissionResult.REQUIRED -> return MobileCompletionPostResult.PERMISSION_REQUIRED
            MobileCompletionPermissionResult.APP_BLOCKED -> return MobileCompletionPostResult.APP_BLOCKED
            MobileCompletionPermissionResult.CHANNEL_BLOCKED -> return MobileCompletionPostResult.CHANNEL_BLOCKED
            MobileCompletionPermissionResult.MANIFEST_MISSING -> return MobileCompletionPostResult.MANIFEST_MISSING
            MobileCompletionPermissionResult.GRANTED -> Unit
            else -> return MobileCompletionPostResult.SYSTEM_UNAVAILABLE
        }
        return try {
            ensureChannel()
            val tag = TAG_PREFIX + key
            val previous = owned().firstOrNull { it.tag == tag }
            if (previous != null) {
                if (previous.notification.extras.getString(META_SESSION) != conversationSessionId) return MobileCompletionPostResult.INVALID_FACT
                remember()
                return MobileCompletionPostResult.DUPLICATE
            }
            val nonce = UUID.randomUUID().toString().replace("-", "")
            val intent = Intent(app, entryActivity).apply {
                action = this@MobileCompletionNotifications.action
                flags = Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
                data = Uri.Builder().scheme("yichen-completion").authority(app.packageName).appendPath(key).appendPath(nonce).build()
                putExtra(EXTRA_TAG, tag); putExtra(EXTRA_NONCE, nonce)
            }
            val pending = PendingIntent.getActivity(app, NOTIFICATION_ID, intent,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_CANCEL_CURRENT)
            val metadata = Bundle().apply {
                putString(META_SCOPE, MobileCompletionNotificationContract.scopeFingerprint(authenticationScope))
                putString(META_SESSION, conversationSessionId); putString(META_NONCE, nonce)
                if (expiresAtUnixMillis != null) putLong(META_EXPIRY, expiresAtUnixMillis)
            }
            val publicVersion = Notification.Builder(app, CHANNEL_ID).setSmallIcon(icon)
                .setContentTitle(app.getString(title)).setVisibility(Notification.VISIBILITY_PUBLIC).build()
            val notification = Notification.Builder(app, CHANNEL_ID).setSmallIcon(icon)
                .setContentTitle(app.getString(title)).setVisibility(Notification.VISIBILITY_PRIVATE)
                .setPublicVersion(publicVersion).setLocalOnly(true).setOnlyAlertOnce(true).setOngoing(false)
                // Keep the system-owned nonce until authenticated launch verification completes.
                .setAutoCancel(false).setContentIntent(pending).addExtras(metadata).apply {
                    if (expiresAtUnixMillis != null) setTimeoutAfter((expiresAtUnixMillis - System.currentTimeMillis()).coerceAtLeast(1L))
                }.build()
            if (scope() != authenticationScope) { pending.cancel(); return MobileCompletionPostResult.STALE_SCOPE }
            if (MobileCompletionNotificationContract.expired(expiresAtUnixMillis)) { pending.cancel(); return MobileCompletionPostResult.EXPIRED }
            val service = checkNotNull(manager)
            service.notify(tag, NOTIFICATION_ID, notification)
            if (scope() != authenticationScope) { service.cancel(tag, NOTIFICATION_ID); pending.cancel(); return MobileCompletionPostResult.STALE_SCOPE }
            if (MobileCompletionNotificationContract.expired(expiresAtUnixMillis)) { service.cancel(tag, NOTIFICATION_ID); pending.cancel(); return MobileCompletionPostResult.EXPIRED }
            remember()
            MobileCompletionPostResult.POSTED
        } catch (_: SecurityException) { MobileCompletionPostResult.PERMISSION_REQUIRED }
        catch (_: Exception) { MobileCompletionPostResult.SYSTEM_UNAVAILABLE }
    }

    /** Root invokes only after verified authentication, for both cold and singleTop entry. */
    @Synchronized fun handleLaunch(intent: Intent?): MobileCompletionLaunchResult {
        if (intent == null || intent.action != action || intent.component != ComponentName(app, entryActivity))
            return MobileCompletionLaunchResult.IGNORED
        val tag = intent.getStringExtra(EXTRA_TAG)?.takeIf { it.startsWith(TAG_PREFIX) && it.length == TAG_PREFIX.length + 64 }
            ?: return MobileCompletionLaunchResult.REJECTED
        val nonce = intent.getStringExtra(EXTRA_NONCE)
        if (!MobileCompletionNotificationContract.nonce(nonce)) return MobileCompletionLaunchResult.REJECTED
        return try {
            val posted = owned().firstOrNull { it.tag == tag && it.notification.extras.getString(META_NONCE) == nonce }
                ?: return MobileCompletionLaunchResult.REJECTED
            val current = scope()
            if (current == null || posted.notification.extras.getString(META_SCOPE) != MobileCompletionNotificationContract.scopeFingerprint(current)) {
                cancel(posted); return MobileCompletionLaunchResult.STALE_SCOPE
            }
            val expiry = posted.notification.extras.getLong(META_EXPIRY, 0L).takeIf { it > 0 }
            if (MobileCompletionNotificationContract.expired(expiry)) {
                cancel(posted); return MobileCompletionLaunchResult.REJECTED
            }
            val session = posted.notification.extras.getString(META_SESSION).orEmpty()
            if (!MobileCompletionNotificationContract.visibleId(session, 128)) {
                cancel(posted); return MobileCompletionLaunchResult.TARGET_UNAVAILABLE
            }
            val visible = try { targetIsVisible(current, session) } catch (_: Exception) { false }
            if (!visible) {
                cancel(posted); return MobileCompletionLaunchResult.TARGET_UNAVAILABLE
            }
            if (scope() != current) { cancel(posted); return MobileCompletionLaunchResult.STALE_SCOPE }
            val opened = try { openVisibleConversation(current, session) } finally { cancel(posted) }
            if (opened) MobileCompletionLaunchResult.OPENED else MobileCompletionLaunchResult.REJECTED
        } catch (_: Exception) { MobileCompletionLaunchResult.REJECTED }
    }
}
