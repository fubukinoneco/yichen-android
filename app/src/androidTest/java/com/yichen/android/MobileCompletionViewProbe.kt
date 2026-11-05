package com.yichen.android

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.app.Instrumentation
import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.drawable.Icon
import android.net.Uri
import android.os.Looper
import android.os.SystemClock
import android.service.notification.StatusBarNotification
import android.view.ViewGroup
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Test APK only: real notification services, explicitly synthetic facts and navigation targets. */
internal class MobileCompletionViewProbe(private val instrumentation: Instrumentation) {
    private class Failure(val code: String) : RuntimeException()

    private fun ensure(value: Boolean, code: String) { if (!value) throw Failure(code) }

    private fun <T> main(action: () -> T): T {
        val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
        instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
        failure.get()?.let { throw it }
        return result.get()
    }

    private fun waitUntil(code: String, ready: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + 4_000L
        while (!ready()) {
            ensure(SystemClock.elapsedRealtime() < deadline, code)
            SystemClock.sleep(50)
        }
    }

    private fun channelNotices(manager: NotificationManager, app: Context) = manager.activeNotifications.filter {
        it.packageName == app.packageName && it.notification.channelId == MobileCompletionNotifications.CHANNEL_ID
    }

    private fun originalIntent(app: Context, activity: Activity, posted: StatusBarNotification): Intent {
        val nonce = requireNotNull(posted.notification.extras.getString("yichen.completion.nonce"))
        val tag = requireNotNull(posted.tag)
        val key = tag.removePrefix("yichen-completion:")
        return Intent(app, activity.javaClass).apply {
            action = app.packageName + ".completion.OPEN"
            flags = Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
            data = Uri.Builder().scheme("yichen-completion").authority(app.packageName).appendPath(key).appendPath(nonce).build()
            putExtra("yichen.completion.tag", tag); putExtra("yichen.completion.tap_nonce", nonce)
        }
    }

    /** Call from the registered instrumentation worker, not from its onMain wrapper. */
    fun run(activity: Activity): JSONObject {
        val report = JSONObject().put("passed", false).put("coverage", "TEST_ONLY_completion_platform_fixture")
            .put("real_business_completion_validated", false).put("real_authenticated_identity_validated", false)
            .put("real_identity_navigation_validated", false).put("os_click_dispatch_validated", false)
            .put("system_permission_mutated", false).put("system_appop_mutated", false)
            .put("system_tests_skipped", true).put("positive_system_notification_cases_skipped", true)
            .put("positive_system_skip_reason", "not_reached").put("positive_system_cases_passed", false)
            .put("not_validated", JSONArray(listOf("os_click_dispatch", "registered_business_completion",
                "real_identity_navigation", "native_permission_prompt_decision", "lockscreen_pixels", "oem_background_delivery")))
        val app = activity.applicationContext
        val fixtureTags = linkedSetOf<String>()
        var service: NotificationManager? = null
        var helper: MobileCompletionNotifications? = null
        var panel: TextView? = null
        var parent: ViewGroup? = null
        var originalGrant: Int? = null
        try {
            ensure(Looper.myLooper() !== Looper.getMainLooper(), "instrumentation_worker_required")
            report.put("pure_contract_checks", pureChecks())
            originalGrant = app.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
            report.put("permission_initially_granted", originalGrant == PackageManager.PERMISSION_GRANTED)
            val manager = app.getSystemService(NotificationManager::class.java)
                ?: throw Failure("notification_service_missing")
            service = manager
            val existing = channelNotices(manager, app)
            report.put("preexisting_completion_notification_count", existing.size)
            if (existing.isNotEmpty()) {
                return report.put("passed", true).put("system_tests_skipped", true)
                    .put("system_skip_reason", "preexisting_completion_notifications_preserved")
                    .put("positive_system_skip_reason", "preexisting_completion_notifications_preserved")
            }
            val channelBefore = manager.getNotificationChannel(MobileCompletionNotifications.CHANNEL_ID)
            val marker = UUID.randomUUID().toString()
            val scopeA = "TEST_ONLY_COMPLETION_SCOPE_A_$marker"
            val scopeB = "TEST_ONLY_COMPLETION_SCOPE_B_$marker"
            val sessionA = "TEST_ONLY_EXISTING_A_$marker"
            val alternateA = "TEST_ONLY_EXISTING_ALTERNATE_$marker"
            val sessionB = "TEST_ONLY_EXISTING_B_$marker"
            val hiddenA = "TEST_ONLY_HIDDEN_A_$marker"
            val missing = "TEST_ONLY_MISSING_$marker"
            val targets = mapOf(scopeA to mutableMapOf(sessionA to true, alternateA to true, hiddenA to false),
                scopeB to mutableMapOf(sessionB to true))
            var scope: String? = scopeA
            var foreground = true
            var selected = alternateA
            val opened = mutableListOf<Pair<String, String>>()
            val controller = main {
                MobileCompletionNotifications(app, activity.javaClass, { scope }, { expected, session ->
                    expected == scope && targets[expected]?.get(session) == true
                }, { expected, session ->
                    if (expected != scope || targets[expected]?.get(session) != true) false else {
                        selected = session; opened.add(expected to session)
                        panel?.text = "TEST ONLY: existing target\n$session"
                        true
                    }
                }, { foreground })
            }
            helper = controller
            report.put("system_tests_skipped", false)
            fun exclusive() {
                ensure(channelNotices(manager, app).all { it.id == 1831 && it.tag in fixtureTags },
                    "nonfixture_completion_notification_appeared")
            }
            fun fact(ref: String, session: String = sessionA, value: String = scopeA,
                status: MobileCompletionStatus = MobileCompletionStatus.COMPLETED, fresh: Boolean = true) =
                MobileCompletionFact(value, session, "TEST_ONLY_COMPLETION_${ref}_$marker", status, fresh)
            fun tag(value: MobileCompletionFact) = "yichen-completion:" + MobileCompletionNotificationContract.eventKey(value)
            fun post(value: MobileCompletionFact) = main {
                exclusive(); fixtureTags.add(tag(value)); controller.postCompleted(value)
            }
            fun active(value: MobileCompletionFact) = channelNotices(manager, app).firstOrNull { it.tag == tag(value) }
            fun posted(value: MobileCompletionFact): StatusBarNotification {
                waitUntil("fixture_notification_not_posted") { active(value) != null }
                return requireNotNull(active(value))
            }
            fun cancelled(value: MobileCompletionFact) { waitUntil("fixture_notification_not_cancelled") { active(value) == null } }

            for (status in listOf(MobileCompletionStatus.FAILED, MobileCompletionStatus.CANCELLED, MobileCompletionStatus.TIMED_OUT)) {
                ensure(post(fact("terminal_$status", status = status)) == MobileCompletionPostResult.NOT_COMPLETED,
                    "noncompleted_fact_accepted")
            }
            ensure(post(fact("not_new", fresh = false)) == MobileCompletionPostResult.NOT_NEW, "replayed_acceptance_accepted")
            ensure(post(fact("invalid").copy(conversationSessionId = " ")) == MobileCompletionPostResult.INVALID_FACT,
                "invalid_completion_fact_accepted")
            ensure(post(fact("missing", session = missing)) == MobileCompletionPostResult.TARGET_UNAVAILABLE,
                "missing_target_posted")
            ensure(post(fact("hidden", session = hiddenA)) == MobileCompletionPostResult.TARGET_UNAVAILABLE,
                "hidden_target_posted")
            ensure(channelNotices(manager, app).isEmpty(), "rejected_facts_created_notification")
            report.put("fixture_unproven_noncompleted_replay_missing_hidden_rejected", true)

            val permission = main { controller.permissionState() }
            report.put("system_permission_state", permission.name)
            if (permission != MobileCompletionPermissionResult.GRANTED) {
                val expected = when (permission) {
                    MobileCompletionPermissionResult.REQUIRED -> MobileCompletionPostResult.PERMISSION_REQUIRED
                    MobileCompletionPermissionResult.APP_BLOCKED -> MobileCompletionPostResult.APP_BLOCKED
                    MobileCompletionPermissionResult.CHANNEL_BLOCKED -> MobileCompletionPostResult.CHANNEL_BLOCKED
                    MobileCompletionPermissionResult.MANIFEST_MISSING -> MobileCompletionPostResult.MANIFEST_MISSING
                    else -> MobileCompletionPostResult.SYSTEM_UNAVAILABLE
                }
                ensure(post(fact("blocked")) == expected, "blocked_permission_post_contract")
                ensure(channelNotices(manager, app).isEmpty(), "blocked_permission_created_notification")
                report.put("system_permission_blocked_no_post", true)
                    .put("permission_denied_no_post_verified", permission == MobileCompletionPermissionResult.REQUIRED)
                if (permission == MobileCompletionPermissionResult.REQUIRED) {
                    var cancelledPermission: MobileCompletionPermissionResult? = null
                    main {
                        ensure(activity.hasWindowFocus() && !activity.isFinishing && !activity.isDestroyed, "permission_rationale_activity_unavailable")
                        controller.requestPermission(activity) { cancelledPermission = it }
                        val field = MobileCompletionNotifications::class.java.getDeclaredField("permissionDialog").apply { isAccessible = true }
                        val dialog = field.get(controller) as? AlertDialog ?: throw Failure("permission_rationale_missing")
                        ensure(dialog.isShowing, "permission_rationale_not_showing")
                        ensure(dialog.getButton(AlertDialog.BUTTON_NEGATIVE).performClick(), "permission_rationale_cancel_click")
                    }
                    waitUntil("permission_rationale_cancel_result") { main { cancelledPermission == MobileCompletionPermissionResult.CANCELLED } }
                    report.put("permission_rationale_actual_view_cancelled", true)
                }
                return report.put("passed", true).put("system_tests_skipped", false)
                    .put("positive_system_notification_cases_skipped", true).put("positive_system_skip_reason", permission.name)
            }

            report.put("positive_system_notification_cases_skipped", false).put("positive_system_skip_reason", JSONObject.NULL)
            main {
                parent = activity.window.decorView as ViewGroup
                panel = TextView(activity).apply {
                    this.tag = "completion-notification-fixture:existing-target"
                    text = "TEST ONLY: existing target\n$selected"
                    setTextColor(Color.BLACK); setBackgroundColor(Color.WHITE); textSize = 16f
                    setPadding(20, 72, 20, 24); maxLines = 3
                }
                parent!!.addView(panel, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            }
            val first = fact("first")
            ensure(post(first) == MobileCompletionPostResult.POSTED, "completed_first_acceptance_not_posted")
            val initial = posted(first)
            val notification = initial.notification
            val publicVersion = notification.publicVersion ?: throw Failure("private_public_version_missing")
            ensure(notification.visibility == Notification.VISIBILITY_PRIVATE, "private_notification_visibility")
            ensure((notification.flags and (Notification.FLAG_ONGOING_EVENT or Notification.FLAG_FOREGROUND_SERVICE)) == 0, "permanent_service_notification")
            ensure((notification.flags and Notification.FLAG_ONLY_ALERT_ONCE) != 0 && (notification.flags and Notification.FLAG_LOCAL_ONLY) != 0,
                "notification_alert_local_flags")
            ensure(notification.extras.getCharSequence(Notification.EXTRA_TITLE)?.toString() == app.getString(R.string.ui_completion_title), "nongeneric_notification_title")
            ensure(notification.extras.getCharSequence(Notification.EXTRA_TEXT).isNullOrEmpty(), "notification_body_exposed")
            ensure(publicVersion.extras.getCharSequence(Notification.EXTRA_TITLE)?.toString() == app.getString(R.string.ui_completion_title), "nongeneric_public_title")
            ensure(publicVersion.extras.getCharSequence(Notification.EXTRA_TEXT).isNullOrEmpty() && !publicVersion.extras.containsKey("yichen.completion.session"),
                "public_version_metadata_exposed")
            ensure(notification.smallIcon?.type == Icon.TYPE_RESOURCE && notification.smallIcon?.resId == R.drawable.ic_ui_check, "notification_small_icon_missing")
            ensure(notification.extras.getString("yichen.completion.scope_digest") == MobileCompletionNotificationContract.scopeFingerprint(scopeA), "notification_scope_metadata")
            ensure(notification.extras.getString("yichen.completion.session") == sessionA, "notification_original_target_metadata")
            ensure(notification.extras.getString("yichen.completion.scope_digest") != scopeA && !notification.extras.containsKey("auth_session_id"), "raw_scope_exposed")
            val intent = originalIntent(app, activity, initial)
            val pending = notification.contentIntent ?: throw Failure("notification_pending_intent_missing")
            ensure(pending.isActivity && pending.isImmutable && pending.creatorPackage == app.packageName, "notification_pending_intent_authority")
            val registered = PendingIntent.getActivity(app, 1831, intent, PendingIntent.FLAG_NO_CREATE or PendingIntent.FLAG_IMMUTABLE)
            ensure(registered == pending, "explicit_pending_intent_registry_mismatch")
            val channelAfter = manager.getNotificationChannel(MobileCompletionNotifications.CHANNEL_ID)
                ?: throw Failure("notification_channel_missing")
            if (channelBefore == null) {
                ensure(channelAfter.importance == NotificationManager.IMPORTANCE_LOW && channelAfter.sound == null &&
                    !channelAfter.shouldVibrate() && !channelAfter.shouldShowLights(), "new_channel_not_default_silent")
            } else ensure(channelAfter == channelBefore, "existing_channel_user_settings_changed")
            report.put("real_os_notification_metadata_private_generic", true).put("real_pending_intent_explicit_immutable_registry_verified", true)
                .put("notification_channel_user_settings_preserved", true)

            ensure(post(first) == MobileCompletionPostResult.DUPLICATE, "notification_replay_not_deduplicated")
            ensure(post(first.copy(conversationSessionId = alternateA)) == MobileCompletionPostResult.INVALID_FACT, "completion_target_change_accepted")
            ensure(channelNotices(manager, app).count { it.tag in fixtureTags } == 1, "replay_created_extra_notification")
            ensure(active(first)?.notification?.extras?.getString("yichen.completion.nonce") == notification.extras.getString("yichen.completion.nonce"),
                "replay_changed_original_pending_authority")
            report.put("fixture_replay_no_duplicate", true)

            val forged = Intent(intent).putExtra("yichen.completion.tap_nonce", "0".repeat(32))
            main { ensure(controller.handleLaunch(forged) == MobileCompletionLaunchResult.REJECTED, "forged_tap_accepted") }
            ensure(active(first) != null && opened.isEmpty(), "forged_tap_changed_valid_notification")
            main { targets.getValue(scopeA)[sessionA] = false }
            main { ensure(controller.handleLaunch(intent) == MobileCompletionLaunchResult.TARGET_UNAVAILABLE, "hidden_original_target_opened") }
            cancelled(first)
            ensure(opened.isEmpty(), "hidden_target_navigation_callback_called")
            main { targets.getValue(scopeA)[sessionA] = true }
            report.put("fixture_hidden_original_notification_navigation_rejected", true)

            val missingTap = fact("missing_tap")
            ensure(post(missingTap) == MobileCompletionPostResult.POSTED, "missing_tap_fixture_not_posted")
            val missingIntent = originalIntent(app, activity, posted(missingTap))
            main {
                targets.getValue(scopeA).remove(sessionA)
                ensure(controller.handleLaunch(missingIntent) == MobileCompletionLaunchResult.TARGET_UNAVAILABLE, "missing_original_target_opened")
                targets.getValue(scopeA)[sessionA] = true
            }
            cancelled(missingTap)
            ensure(opened.isEmpty(), "missing_target_navigation_callback_called")
            report.put("fixture_missing_original_notification_navigation_rejected", true)

            val navigation = fact("navigate")
            ensure(post(navigation) == MobileCompletionPostResult.POSTED, "navigation_fixture_not_posted")
            val original = originalIntent(app, activity, posted(navigation))
            main {
                selected = alternateA
                val before = targets.getValue(scopeA).keys.toSet()
                ensure(controller.handleLaunch(original) == MobileCompletionLaunchResult.OPENED, "original_fixture_target_not_opened")
                ensure(selected == sessionA && opened == listOf(scopeA to sessionA), "navigation_used_current_or_wrong_target")
                ensure(panel?.text?.toString() == "TEST ONLY: existing target\n$sessionA", "fixture_target_view_not_updated")
                ensure(targets.getValue(scopeA).keys == before, "navigation_created_or_restored_target")
            }
            cancelled(navigation)
            ensure(PendingIntent.getActivity(app, 1831, original, PendingIntent.FLAG_NO_CREATE or PendingIntent.FLAG_IMMUTABLE) == null,
                "consumed_fixture_pending_intent_not_cancelled")
            report.put("original_system_metadata_to_existing_fixture_view", true).put("fixture_navigation_created_restored_target", false)

            val oldScopeNotice = fact("scope_a_live")
            ensure(post(oldScopeNotice) == MobileCompletionPostResult.POSTED, "scope_a_fixture_not_posted")
            posted(oldScopeNotice)
            main { exclusive(); scope = scopeB; controller.synchronizeIdentity() }
            cancelled(oldScopeNotice)
            val current = fact("scope_b_live", session = sessionB, value = scopeB)
            ensure(post(current) == MobileCompletionPostResult.POSTED, "scope_b_fixture_not_posted")
            val liveB = posted(current)
            val currentNonce = liveB.notification.extras.getString("yichen.completion.nonce")
            ensure(post(fact("late_scope_a")) == MobileCompletionPostResult.STALE_SCOPE, "stale_scope_fact_accepted")
            ensure(active(current)?.notification?.extras?.getString("yichen.completion.nonce") == currentNonce, "stale_scope_removed_valid_notification")
            main { scope = null } // Transient loading is not an authoritative logout; deliberately no synchronizeIdentity.
            ensure(post(fact("late_scope_b_loading", session = sessionB, value = scopeB)) == MobileCompletionPostResult.STALE_SCOPE,
                "transient_loading_fact_accepted")
            ensure(active(current)?.notification?.extras?.getString("yichen.completion.nonce") == currentNonce, "loading_removed_valid_notification")
            main { exclusive(); scope = scopeB; controller.synchronizeIdentity() }
            ensure(active(current) != null, "same_scope_restore_removed_valid_notification")
            report.put("fixture_scope_switch_cancelled_old_notification", true).put("fixture_stale_scope_preserved_current_notification", true)
                .put("fixture_transient_loading_without_sync_preserved_current_notification", true)

            main { exclusive(); scope = null; controller.synchronizeIdentity() }
            cancelled(current)
            ensure(channelNotices(manager, app).none { it.tag in fixtureTags }, "fixture_logout_left_notification")
            main {
                foreground = false
                var result: MobileCompletionPermissionResult? = null
                controller.requestPermission(activity) { result = it }
                ensure(result == MobileCompletionPermissionResult.UNAVAILABLE, "inactive_permission_entry_opened_ui")
            }
            report.put("fixture_authoritative_logout_cancelled_notifications", true).put("inactive_permission_entry_no_ui", true)
                .put("positive_system_cases_passed", true).put("passed", true)
        } catch (error: Throwable) {
            report.put("passed", false).put("error_code", if (error is Failure) error.code else "completion_probe_failure")
                .put("error_type", error.javaClass.simpleName)
        } finally {
            try {
                if (helper != null || panel != null) main {
                    helper?.dismissPermissionPrompt()
                    panel?.let { parent?.removeView(it) }
                }
                val manager = service
                if (manager != null && fixtureTags.isNotEmpty()) {
                    channelNotices(manager, app).filter { it.id == 1831 && it.tag in fixtureTags }.forEach {
                        try { it.notification.contentIntent?.cancel() } catch (_: Throwable) { }
                        manager.cancel(it.tag, it.id)
                    }
                    waitUntil("fixture_cleanup_not_complete") {
                        channelNotices(manager, app).none { it.id == 1831 && it.tag in fixtureTags }
                    }
                }
                report.put("fixture_only_cleanup_confirmed", true)
            } catch (_: Throwable) { report.put("passed", false).put("fixture_only_cleanup_confirmed", false) }
            if (originalGrant != null) {
                val unchanged = try { app.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == originalGrant } catch (_: Throwable) { false }
                report.put("system_permission_unchanged", unchanged)
                if (!unchanged) report.put("passed", false).put("error_code", "permission_changed_during_readonly_probe")
            }
        }
        return report
    }

    // Same 31 pure checks supplied to the host contract gate, included here without Gradle changes.
    private fun pureChecks(): Int {
        var checks = 0
        fun verify(value: Boolean) { check(value); checks += 1 }
        val fact = MobileCompletionFact("authenticated-scope", "original-session", "original-run",
            MobileCompletionStatus.COMPLETED, true)
        verify(MobileCompletionNotificationContract.valid(fact))
        verify(!MobileCompletionNotificationContract.valid(fact.copy(authenticationScope = "")))
        verify(!MobileCompletionNotificationContract.valid(fact.copy(authenticationScope = "locked\n")))
        verify(!MobileCompletionNotificationContract.valid(fact.copy(conversationSessionId = " original-session")))
        verify(!MobileCompletionNotificationContract.valid(fact.copy(conversationSessionId = "")))
        verify(!MobileCompletionNotificationContract.valid(fact.copy(completionRef = "bad\u0000run")))
        verify(!MobileCompletionNotificationContract.valid(fact.copy(completionRef = "original-run ")))
        verify(MobileCompletionNotificationContract.valid(fact.copy(authenticationScope = "s".repeat(256))))
        verify(!MobileCompletionNotificationContract.valid(fact.copy(authenticationScope = "s".repeat(257))))
        verify(MobileCompletionNotificationContract.valid(fact.copy(conversationSessionId = "s".repeat(128))))
        verify(!MobileCompletionNotificationContract.valid(fact.copy(conversationSessionId = "s".repeat(129))))
        verify(MobileCompletionNotificationContract.valid(fact.copy(completionRef = "r".repeat(256))))
        verify(!MobileCompletionNotificationContract.valid(fact.copy(completionRef = "r".repeat(257))))
        val key = MobileCompletionNotificationContract.eventKey(fact)
        verify(Regex("^[0-9a-f]{64}$").matches(key))
        verify(key == MobileCompletionNotificationContract.eventKey(fact))
        verify(key != MobileCompletionNotificationContract.eventKey(fact.copy(authenticationScope = "another-scope")))
        verify(key != MobileCompletionNotificationContract.eventKey(fact.copy(completionRef = "another-run")))
        verify(key == MobileCompletionNotificationContract.eventKey(fact.copy(conversationSessionId = "conflicting-session")))
        verify(key == MobileCompletionNotificationContract.eventKey(fact.copy(newlyDurablyAccepted = false)))
        val fingerprint = MobileCompletionNotificationContract.scopeFingerprint(fact.authenticationScope)
        verify(Regex("^[0-9a-f]{64}$").matches(fingerprint))
        verify(fingerprint != key)
        verify(fingerprint != MobileCompletionNotificationContract.scopeFingerprint("another-scope"))
        verify(!fingerprint.contains(fact.authenticationScope))
        verify(MobileCompletionNotificationContract.nonce("0123456789abcdef0123456789abcdef"))
        verify(!MobileCompletionNotificationContract.nonce(null))
        verify(!MobileCompletionNotificationContract.nonce(""))
        verify(!MobileCompletionNotificationContract.nonce("a".repeat(31)))
        verify(!MobileCompletionNotificationContract.nonce("a".repeat(33)))
        verify(!MobileCompletionNotificationContract.nonce("A".repeat(32)))
        verify(!MobileCompletionNotificationContract.nonce("g".repeat(32)))
        verify(MobileCompletionStatus.entries.toSet() == setOf(MobileCompletionStatus.COMPLETED,
            MobileCompletionStatus.FAILED, MobileCompletionStatus.CANCELLED, MobileCompletionStatus.TIMED_OUT))
        return checks
    }
}
