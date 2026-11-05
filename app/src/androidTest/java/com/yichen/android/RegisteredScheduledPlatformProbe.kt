package com.yichen.android

import android.Manifest
import android.accessibilityservice.AccessibilityService
import android.app.AlarmManager
import android.app.Instrumentation
import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.PackageManager
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicBoolean

/** Test APK only. Observe a natural original alarm; never fire or tick it. */
internal class RegisteredScheduledPlatformProbe(
    private val instrumentation: Instrumentation,
    private val current: () -> MainActivity,
    private val onMain: ((() -> Unit) -> Unit),
    private val phase: (String) -> Unit,
    private val newSession: (String) -> String,
    private val submit: (String, String, Long, ((String) -> Unit)?) -> JSONObject,
    private val native: (String, String, String) -> JSONObject,
) {
    private class Failure(val code: String) : RuntimeException()
    private val automation get() = instrumentation.getUiAutomation(
        android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
    private val context get() = instrumentation.targetContext.applicationContext
    private val manager get() = context.getSystemService(NotificationManager::class.java)
    private fun check(value: Boolean, code: String) { if (!value) throw Failure("scheduled_platform.$code") }
    private fun call(operation: String, first: String = "", second: String = "") = native(operation, first, second)
    private fun <T> main(block: () -> T): T {
        var value: T? = null
        onMain { value = block() }
        @Suppress("UNCHECKED_CAST") return value as T
    }
    private fun property(value: Any, name: String): Any? {
        var type: Class<*>? = value.javaClass
        while (type != null) {
            try { return type.getDeclaredField(name).apply { isAccessible = true }.get(value) }
            catch (_: NoSuchFieldException) { type = type.superclass }
        }
        throw Failure("scheduled_platform.original_field_missing")
    }
    private fun owner() = property(current(), "owner")!!
    private fun port() = property(owner(), "automaticTaskPort")!!
    private fun foreground() = main { property(owner(), "foreground") == true }
    private fun activeCount() = main { port().javaClass.getMethod("originalActiveRunCount").invoke(port()) as Int }
    private fun static(name: String): Any? = MobileTaskExecutionService::class.java.getDeclaredField(name)
        .apply { isAccessible = true }.get(null)
    private fun notificationScope() = main {
        owner().javaClass.getDeclaredMethod("notificationScope").apply { isAccessible = true }.invoke(owner()) as String
    }
    private fun tag(name: String): View? {
        fun visit(view: View): View? {
            if (view.tag == name) return view
            if (view is ViewGroup) for (index in 0 until view.childCount) visit(view.getChildAt(index))?.let { return it }
            return null
        }
        return visit(current().window.decorView)
    }
    private fun await(deadline: Long, code: String, predicate: () -> Boolean) {
        while (SystemClock.elapsedRealtime() < deadline) {
            if (predicate()) return
            SystemClock.sleep(250)
        }
        throw Failure("scheduled_platform.$code")
    }

    fun run(deadline: Long): JSONObject {
        val report = JSONObject().put("verified", false).put("platform_proven_by_python", false)
        val leases = linkedSetOf<Any>()
        val services = linkedSetOf<Any>()
        val alarmObserved = AtomicBoolean(false)
        var preferences: SharedPreferences? = null
        var listener: SharedPreferences.OnSharedPreferenceChangeListener? = null
        var begun = false
        var fgsObserved = false
        try {
            phase("scheduled_platform_original_permission_read")
            check(context.getSystemService(AlarmManager::class.java).canScheduleExactAlarms(), "exact_alarm_permission_required")
            check(context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED &&
                manager.areNotificationsEnabled() && manager.getNotificationChannel("yichen_active_automation")?.importance != NotificationManager.IMPORTANCE_NONE &&
                manager.getNotificationChannel("yichen_task_completion_v1")?.importance != NotificationManager.IMPORTANCE_NONE,
                "notification_permission_required")
            report.put("exact_alarm_access_granted", true).put("notifications_granted", true)
            val session = newSession("scheduled-platform")
            val plan = call("scheduled_begin", session)
            begun = true
            report.put("batch_id", plan.getString("batch_id")).put("session_id", session)
            val approvals = linkedSetOf<String>()
            phase("scheduled_platform_original_creator_run")
            val creator = submit(session, plan.getString("task_text"), deadline) { runId ->
                val pending = main {
                    val value = property(owner(), "pendingInteraction")
                    if (value == null || property(owner(), "busy") != false) null else {
                        check(property(value, "runId") == runId && property(value, "kind") == "confirmation",
                            "creator_interaction_not_authorized")
                        property(value, "interactionId") as String
                    }
                }
                if (pending != null && pending !in approvals) {
                    val proof = call("scheduled_creator_confirmation", runId)
                    if (proof.optBoolean("ready")) {
                        check(proof.getString("interaction_id") == pending, "creator_confirmation_changed")
                        main {
                            val value = property(owner(), "pendingInteraction")
                            check(value != null && property(value, "interactionId") == pending &&
                                property(value, "runId") == runId && property(owner(), "busy") == false,
                                "creator_confirmation_changed")
                            val button = tag("chat:approve")
                            check(button != null && button.isEnabled && button.performClick(), "original_approve_button_missing")
                        }
                        approvals.add(pending)
                    }
                }
            }
            report.put("creator_ui_ack", creator).put("original_confirmation_count", approvals.size)
            val bound = call("scheduled_bind", creator.getString("run_id"))
            report.put("creator_run_id", bound.getString("creator_run_id")).put("schedule_id", bound.getString("schedule_id"))
                .put("due_at_millis", bound.getLong("due_at_millis")).put("restore_required", true)
            val due = bound.getLong("due_at_millis")
            val scope = main { port().javaClass.getMethod("authenticatedScopeDigest").invoke(port()) as String }
            val prefs = context.getSharedPreferences("yichen_original_schedule_alarm", Context.MODE_PRIVATE)
            preferences = prefs
            await(minOf(deadline, SystemClock.elapsedRealtime() + 15_000), "original_alarm_not_armed") {
                prefs.getBoolean("armed", false) && prefs.getLong("due", 0) == due && prefs.getString("scope", null) == scope
            }
            val nonce = prefs.getString("nonce", null)
            check(nonce != null && due > System.currentTimeMillis(), "original_alarm_projection_invalid")
            // AOSP commit notifies synchronously on the receiver's main thread.
            listener = SharedPreferences.OnSharedPreferenceChangeListener { value, _ ->
                if (Looper.myLooper() == Looper.getMainLooper() && value.getString("scope", null) == scope &&
                    value.getString("nonce", null) == nonce && value.getLong("due", 0) == due &&
                    !value.getBoolean("armed", false) && value.getBoolean("pending", false) && System.currentTimeMillis() >= due)
                    alarmObserved.set(true)
            }
            prefs.registerOnSharedPreferenceChangeListener(listener)
            report.put("original_alarm_projection_verified", true)
            phase("scheduled_platform_home_natural_expiry")
            // A fixed argv action, not a shell. EOF alone is not Home success.
            ParcelFileDescriptor.AutoCloseInputStream(automation.executeShellCommand("input keyevent 3")).use { input ->
                val bytes = ByteArray(1024)
                while (input.read(bytes) >= 0) { }
            }
            await(minOf(deadline, SystemClock.elapsedRealtime() + 10_000), "home_background_not_observed") { !foreground() }
            report.put("home_background_observed", true)
            fun sampleService(): Boolean = main {
                val service = static("current") ?: return@main false
                val request = property(service, "request") ?: return@main false
                check(property(request, "scope") == scope, "foreground_scope_changed")
                val cpu = property(service, "cpu")
                if (cpu != null) leases.add(cpu)
                val active = property(service, "promoted") == true && cpu != null && property(cpu, "started") == true &&
                    property(cpu, "closed") == false && (property(cpu, "held") as Function0<*>).invoke() == true &&
                    manager.activeNotifications.any { it.id == 4105 && it.notification.channelId == "yichen_active_automation" }
                if (active) services.add(service)
                active
            }
            var source = JSONObject()
            await(deadline, "natural_business_chain_incomplete") {
                fgsObserved = sampleService() || fgsObserved
                source = call("scheduled_observe")
                source.optBoolean("completed")
            }
            check(source.optBoolean("original_final_verified") && source.optBoolean("original_outbound_acked") &&
                Regex("resp_[0-9a-f]{32}").matches(source.optString("original_final_response_id")), "original_final_receipt_missing")
            report.put("source", source).put("run_id", source.getString("run_id"))
                .put("natural_alarm_observed", alarmObserved.get()).put("original_fgs_observed", fgsObserved)
                .put("observed_service_count", services.size)
            check(alarmObserved.get() && fgsObserved && services.size == 1, "natural_alarm_foreground_evidence_missing")
            phase("scheduled_platform_original_completion_notification")
            val completionScope = notificationScope()
            val runId = source.getString("run_id")
            val notificationTag = "yichen-completion:" + MobileCompletionNotificationContract.digest("completion-event-v1", completionScope, runId)
            var notice: android.service.notification.StatusBarNotification? = null
            await(minOf(deadline, SystemClock.elapsedRealtime() + 30_000), "actual_completion_notification_missing") {
                notice = manager.activeNotifications.singleOrNull { it.tag == notificationTag &&
                    it.notification.channelId == "yichen_task_completion_v1" &&
                    it.notification.extras.getString("yichen.completion.session") == session }
                notice != null
            }
            check(!foreground(), "completion_not_background")
            report.put("actual_completed_notification_observed", true)
            check(automation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_NOTIFICATIONS), "notification_shade_failed")
            automation.waitForIdle(200, 3_000)
            val title = notice!!.notification.extras.getCharSequence(Notification.EXTRA_TITLE).toString()
            var clicked = false
            await(minOf(deadline, SystemClock.elapsedRealtime() + 10_000), "notification_ui_target_ambiguous") {
                val root = automation.rootInActiveWindow ?: return@await false
                val matches = mutableListOf<AccessibilityNodeInfo>()
                fun visit(node: AccessibilityNodeInfo, depth: Int) {
                    if (depth > 32) return
                    if (node.packageName?.toString() == "com.android.systemui" && node.isVisibleToUser && node.text?.toString() == title) matches.add(node)
                    for (index in 0 until node.childCount) node.getChild(index)?.let { visit(it, depth + 1) }
                }
                visit(root, 0)
                if (matches.size != 1) return@await false
                var target: AccessibilityNodeInfo? = matches.single()
                repeat(8) { if (target?.isClickable != true) target = target?.parent }
                val button = target ?: return@await false
                check(button.isClickable && button.isVisibleToUser, "notification_ui_not_actionable")
                clicked = button.performAction(AccessibilityNodeInfo.ACTION_CLICK)
                check(clicked, "notification_click_failed")
                true
            }
            await(minOf(deadline, SystemClock.elapsedRealtime() + 10_000), "notification_wrong_conversation") {
                main { property(owner(), "foreground") == true &&
                    property(property(owner(), "selectedProjection")!!, "metadata")?.let { property(it, "sessionId") } == session } &&
                    manager.activeNotifications.none { it.tag == notificationTag }
            }
            report.put("actual_notification_clicked", clicked).put("original_target_opened", true)
            phase("scheduled_platform_physical_idle")
            await(minOf(deadline, SystemClock.elapsedRealtime() + 30_000), "foreground_or_cpu_not_released") {
                activeCount() == 0 && main { static("current") == null && (static("pending") as Map<*, *>).isEmpty() &&
                    leases.isNotEmpty() && leases.all { property(it, "closed") == true && (property(it, "held") as Function0<*>).invoke() == false } } &&
                    manager.activeNotifications.none { it.id == 4105 && it.notification.channelId == "yichen_active_automation" }
            }
            report.put("physical_stop", JSONObject().put("original_active_count", 0).put("service_absent", true)
                .put("pending_start_absent", true).put("fgs_notification_absent", true)
                .put("observed_cpu_lease_count", leases.size).put("observed_cpu_leases_released", true))
            report.put("verified", true)
        } catch (error: Throwable) {
            val code = runCatching { property(error, "code") as? String }.getOrNull()
                ?.takeIf { Regex("[a-z][a-z0-9_.]{1,160}|HUB-[A-Z0-9-]{1,156}").matches(it) }
            report.put("error_code", code ?: "scheduled_platform.original_chain_failed")
                .put("error_type", error.javaClass.simpleName)
        } finally {
            report.put("natural_alarm_observed", alarmObserved.get()).put("original_fgs_observed", fgsObserved)
                .put("observed_service_count", services.size)
            if (listener != null) preferences?.unregisterOnSharedPreferenceChangeListener(listener)
            if (begun) try {
                val cleanup = call("scheduled_delete")
                report.put("cleanup", cleanup).put("restore_required", cleanup.optBoolean("restore_required"))
                if (!cleanup.optBoolean("deleted")) report.put("verified", false)
            } catch (error: Throwable) {
                val code = runCatching { property(error, "code") as? String }.getOrNull()
                    ?.takeIf { Regex("[a-z][a-z0-9_.]{1,160}|HUB-[A-Z0-9-]{1,156}").matches(it) }
                val type = error.javaClass.simpleName.takeIf { Regex("[A-Za-z_]{1,80}").matches(it) }
                report.put("cleanup_error_code", code ?: "scheduled_platform.original_cleanup_failed")
                    .put("cleanup_error_type", type ?: "OriginalCleanupError")
                    .put("restore_required", true).put("verified", false)
            }
            if (!foreground()) runCatching {
                context.startActivity(Intent(Intent.ACTION_MAIN).setClass(context, MainActivity::class.java)
                    .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
            }
        }
        return report
    }
}
