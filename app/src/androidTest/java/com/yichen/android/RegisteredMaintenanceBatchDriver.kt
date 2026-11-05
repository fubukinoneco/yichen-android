package com.yichen.android

import android.app.Instrumentation
import android.app.UiAutomation
import android.app.NotificationManager
import android.Manifest
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.os.PowerManager
import android.os.SystemClock
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject

/** Test observation values are nullable and never an execution authority. */
internal object RegisteredFullSourceObservationContract {
    val lifecycleFields = listOf("original_main_foreground", "original_screen_interactive",
        "original_activity_page", "foreground_surface_package")
    val progressFields = listOf("run_status", "job_state", "completed_steps", "dispatch_state", "beichen_run_id",
        "physical_model_in_flight", "original_physical_request_count", "failure_code", "failure_outer_code")

    fun signature(value: JSONObject, fields: List<String>): String = fields.joinToString("|") {
        if (value.isNull(it)) "unknown" else value.opt(it)?.toString() ?: "unknown"
    }

    fun booleanFact(value: JSONObject, name: String): Boolean? = value.opt(name) as? Boolean

    fun mayRelease(value: JSONObject): Boolean = booleanFact(value, "quiescent") == true &&
        booleanFact(value, "cleanup_unknown") == false && booleanFact(value, "read_only_quiescence_proven") == true
}

/** Additional test-only batches; uses the same original Main owner facade. */
class RegisteredMaintenanceBatchDriver(
    private val instrumentation: Instrumentation,
    private val facade: RegisteredMaintenanceProbe,
    private val retainEvidence: (JSONObject) -> Unit = {},
    private val phase: (String) -> Unit,
) {
    private var native: PyObject? = null

    private fun initialize() {
        val original = facade.javaClass.getDeclaredField("nativeProbe").apply { isAccessible = true }.get(facade) as? PyObject
            ?: throw RegisteredMaintenanceProbe.Failure("current_registered_probe_not_initialized")
        val python = Python.getInstance()
        val namespace = python.getModule("builtins").callAttr("dict")
        val source = instrumentation.context.assets.open("registered_maintenance_batches.py").bufferedReader(Charsets.UTF_8).use { it.readText() }
        ensure(source.toByteArray(Charsets.UTF_8).size in 1..(512 * 1024), "additional_batch_source_budget_invalid")
        python.getModule("builtins").callAttr("exec", source, namespace)
        namespace.callAttr("get", "initialize").callAttr("__call__", original)
        native = namespace.callAttr("get", "probe_json")
    }

    fun run(batch: String, token: String, options: Bundle): JSONObject {
        if (batch == "pdf_knowledge") return RegisteredPdfKnowledgeDriver(instrumentation, facade, phase).run(token, options)
        initialize()
        return when (batch) {
            "channel_title" -> channelTitle(token, options)
            "daily_event" -> dailyEvent(token, options)
            else -> throw RegisteredMaintenanceProbe.Failure("additional_batch_not_available")
        }
    }

    private fun expected(options: Bundle): JSONObject = JSONObject()
        .put("channel_id", options.getString("expectedChannelId").orEmpty())
        .put("model_id", options.getString("expectedModelId").orEmpty())
        .put("catalog_sha256", options.getString("expectedCatalogSha256").orEmpty())

    private fun channelTitle(token: String, options: Bundle): JSONObject {
        ensure(options.getString("allowChannelMutation") == "true", "explicit_reversible_channel_save_consent_required")
        facade.ensureIdle()
        phase("original_channel_display_and_noop_model_save")
        val plan = diagnostic("channel_begin", expected(options).put("token", token))
        while (true) {
            val next = diagnostic("channel_next")
            if (next.getBoolean("done")) break
            phase(next.getString("stage"))
            // Exactly one original CAS command. A missing/unknown result is not replayed or overwritten.
            val reply = facade.module("channels", "catalog.apply", next.getJSONObject("command"))
            diagnostic("channel_ack", JSONObject().put("reply", reply))
        }
        val result = diagnostic("channel_finish").put("plan", plan)
        facade.ensureIdle()
        // Refresh the original readonly baseline for its legitimate new revision.
        result.put("current_readonly", facade.readonly())
        return result
    }

    private fun dailyEvent(token: String, options: Bundle): JSONObject {
        ensure(options.getString("allowLive") == "true" && options.getString("acceptCurrentCutoff") == "true",
            "explicit_paid_current_cutoff_formal_consent_required")
        facade.ensureIdle()
        val seconds = options.getString("liveSeconds", "300")?.toLongOrNull() ?: 0
        ensure(seconds in 60..600, "daily_bounded_wait_required")
        val foreground = nativeExecutionState()
        ensure(foreground.getBoolean("original_main_foreground"), "daily_original_main_foreground_required")
        val context = instrumentation.targetContext
        val notifications = context.getSystemService(NotificationManager::class.java)
        val channel = notifications.getNotificationChannel("yichen_active_automation")
        val permission = context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        val global = notifications.areNotificationsEnabled()
        evidence(JSONObject().put("pre_admission_notification_permission", permission)
            .put("pre_admission_global_notifications", global).put("pre_admission_channel_exists", channel != null)
            .put("pre_admission_channel_importance", channel?.importance ?: JSONObject.NULL)
            .put("notification_settings_changed", false))
        // The original service creates an absent channel on first start; never enable a blocked one here.
        ensure(permission && global && channel?.importance != NotificationManager.IMPORTANCE_NONE,
            "daily_original_notification_authorization_required")
        facade.module("formal_memory", "snapshot", execution = true)
        if (options.getString("allowFullSourceReproduction") == "true") {
            return fullSourceDailyEvent(token, options, foreground)
        }
        phase("current_daily_event_explicit_acceptance")
        val plan = diagnostic("daily_begin", expected(options).put("token", token).put("accept_current_cutoff", true)
            .put("max_requests", options.getString("maxRequests", "6")?.toIntOrNull() ?: 0))
        if (plan.optBoolean("blocked")) {
            evidence(plan)
            throw RegisteredMaintenanceProbe.Failure(plan.getString("reason_code"))
        }
        val before = System.currentTimeMillis()
        val admitted = facade.module("formal_memory", "enqueue.current", plan.getJSONObject("enqueue"), execution = true)
        val accepted = diagnostic("daily_register", JSONObject().put("reply", admitted)
            .put("before_unix_ms", before).put("after_unix_ms", System.currentTimeMillis()))
        evidence(JSONObject().put("accepted_current", accepted).put("original_enqueue_count", 1))
        val run = accepted.getString("run_id")
        val deadline = SystemClock.elapsedRealtime() + seconds * 1000
        phase("original_daily_event_waiting_for_physical_model")
        var last = diagnostic("daily_progress", JSONObject().put("reply", admitted))
        var background: JSONObject? = null
        var screenOff: JSONObject? = null
        var sleepRequested = false
        try {
        while (SystemClock.elapsedRealtime() < deadline) {
            val original = nativeExecutionState()
            if (last.getBoolean("complete")) {
                val result = last.put("accepted_current", accepted).put("background_entry", background ?: JSONObject.NULL)
                    .put("terminal_native_state", original).put("background_completion_proven", background != null)
                    .put("screen_off_entry", screenOff ?: JSONObject.NULL)
                    .put("lock_screen_verified", screenOff != null && !original.getBoolean("original_screen_interactive"))
                    .put("secure_keyguard_tested", false).put("oem_process_kill_or_long_doze_tested", false)
                    .put("automatic_retry_performed", false)
                    .put("test_called_advance_or_recover", false)
                evidence(result)
                ensure(background != null, "daily_background_unverified_model_finished_before_home")
                ensure(!original.getBoolean("original_main_foreground") && sameScope(foreground, original),
                    "daily_background_unverified_main_or_scope_changed")
                ensure(screenOff != null && !original.getBoolean("original_screen_interactive"),
                    "daily_screen_off_unverified_at_original_terminal")
                return result
            }
            ensure(!last.optBoolean("recovery_required") && last.optString("job_state") !in setOf("failed", "cancelled"),
                "daily_original_job_pending_recovery_no_replay")
            ensure(sameScope(foreground, original), "daily_original_native_scope_changed")
            if (background == null && last.optString("dispatch_state") == "submitted" && last.optBoolean("physical_model_in_flight")) {
                ensure(original.getBoolean("original_main_foreground"), "daily_original_main_not_foreground_at_submission")
                if (original.getBoolean("original_service_active_same_scope") && original.getBoolean("original_cpu_wake_lock_held")) {
                    phase("original_daily_event_home_during_physical_model")
                    val submitted = last
                    instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
                        .executeShellCommand("input keyevent HOME").let { descriptor ->
                            ParcelFileDescriptor.AutoCloseInputStream(descriptor).use { stream ->
                                ensure(stream.read() == -1, "daily_home_shell_output_unexpected")
                            }
                        }
                    while (SystemClock.elapsedRealtime() < deadline && nativeExecutionState().getBoolean("original_main_foreground")) {
                        SystemClock.sleep(100)
                    }
                    val hidden = nativeExecutionState()
                    last = readDailyStatus(run)
                    val entry = JSONObject().put("foreground_submitted", submitted).put("native_background", hidden)
                        .put("background_run", last).put("accepted_current", accepted)
                    evidence(entry)
                    ensure(!hidden.getBoolean("original_main_foreground") && sameScope(foreground, hidden)
                        && hidden.getBoolean("original_service_active_same_scope") && hidden.getBoolean("original_cpu_wake_lock_held")
                        && !last.getBoolean("complete") && last.optBoolean("physical_model_in_flight")
                        && last.optString("dispatch_state") == "submitted", "daily_background_unverified_physical_model_or_service_not_observed")
                    background = entry
                    ensure(hidden.getBoolean("original_screen_interactive"), "daily_screen_off_unverified_not_originally_interactive")
                    phase("original_daily_event_sleep_during_physical_model")
                    ensure(screenInteractive(), "daily_screen_off_unverified_screen_changed_before_sleep")
                    // Set before the shell call so any partial execution is also
                    // paired with WAKEUP. No toggle, lock setup or unlock action.
                    sleepRequested = true
                    instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
                        .executeShellCommand("input keyevent KEYCODE_SLEEP").let { descriptor ->
                            ParcelFileDescriptor.AutoCloseInputStream(descriptor).use { stream ->
                                ensure(stream.read() == -1, "daily_sleep_shell_output_unexpected")
                            }
                        }
                    while (SystemClock.elapsedRealtime() < deadline && nativeExecutionState().getBoolean("original_screen_interactive")) {
                        SystemClock.sleep(100)
                    }
                    val asleep = nativeExecutionState()
                    last = readDailyStatus(run)
                    val asleepEntry = JSONObject().put("native_screen_off", asleep).put("screen_off_run", last)
                        .put("accepted_current", accepted)
                    evidence(asleepEntry)
                    ensure(!asleep.getBoolean("original_screen_interactive") && !asleep.getBoolean("original_main_foreground")
                        && sameScope(foreground, asleep) && asleep.getBoolean("original_service_active_same_scope")
                        && asleep.getBoolean("original_cpu_wake_lock_held") && !last.getBoolean("complete")
                        && last.optBoolean("physical_model_in_flight") && last.optString("dispatch_state") == "submitted",
                        "daily_screen_off_unverified_physical_model_or_service_not_observed")
                    screenOff = asleepEntry
                    phase("original_daily_event_screen_off_status_only")
                    continue
                }
            } else if (background != null) {
                ensure(!original.getBoolean("original_main_foreground"), "daily_background_original_main_became_foreground")
                ensure(screenOff != null && !original.getBoolean("original_screen_interactive"),
                    "daily_screen_off_original_screen_became_interactive")
            }
            SystemClock.sleep(500)
            last = readDailyStatus(run)
        }
        evidence(last.put("accepted_current", accepted).put("background_entry", background ?: JSONObject.NULL)
            .put("screen_off_entry", screenOff ?: JSONObject.NULL).put("lock_screen_verified", false)
            .put("background_completion_proven", false).put("automatic_retry_performed", false))
        throw RegisteredMaintenanceProbe.Failure("daily_original_effect_pending_no_automatic_recovery")
        } catch (error: Throwable) {
            evidence(JSONObject().put("accepted_current", accepted).put("last_original_run_state", last)
                .put("background_entry", background ?: JSONObject.NULL).put("screen_off_entry", screenOff ?: JSONObject.NULL)
                .put("automatic_retry_performed", false))
            throw error
        } finally {
            if (sleepRequested) {
                instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
                    .executeShellCommand("input keyevent KEYCODE_WAKEUP").let { descriptor ->
                        ParcelFileDescriptor.AutoCloseInputStream(descriptor).use { stream ->
                            ensure(stream.read() == -1, "daily_wakeup_shell_output_unexpected")
                        }
                    }
                val restoreDeadline = SystemClock.elapsedRealtime() + 5000
                while (SystemClock.elapsedRealtime() < restoreDeadline && !screenInteractive()) SystemClock.sleep(100)
                val restored = screenInteractive()
                evidence(JSONObject().put("test_requested_screen_sleep", true).put("screen_restored_interactive", restored)
                    .put("keyguard_unlock_performed", false).put("screen_or_security_settings_changed", false))
                ensure(restored, "daily_original_screen_wakeup_not_confirmed")
            }
        }
    }

    private fun fullSourceDailyEvent(token: String, options: Bundle, foreground: JSONObject): JSONObject {
        ensure(options.getString("allowUnboundedModelRequests") == "true" &&
            options.getString("observeUntilTerminal") == "true" && !options.containsKey("maxRequests"),
            "explicit_full_source_unbounded_terminal_observation_consent_required")
        val context = instrumentation.targetContext
        val installed = context.packageManager.getPackageInfo(context.packageName, 0)
        ensure(installed.versionName == "0.1.53" && installed.longVersionCode == 54L,
            "full_source_original_0_1_53_code54_required")
        val appVersion = JSONObject().put("package_name", context.packageName)
            .put("version_name", installed.versionName).put("version_code", installed.longVersionCode)
            .put("main_apk_installed_by_this_test", false)
        phase("full_source_original_current_cutoff_plan")
        val plan = diagnostic("daily_begin", expected(options).put("token", token).put("accept_current_cutoff", true)
            .put("allow_full_source_reproduction", true).put("allow_unbounded_model_requests", true)
            .put("observe_until_terminal", true).put("max_requests", JSONObject.NULL))
        evidence(JSONObject().put("full_source_plan", plan).put("installed_original_app", appVersion))
        val enqueuedAt = SystemClock.elapsedRealtime()
        val admitted = diagnostic("daily_full_enqueue")
        val accepted = admitted.getJSONObject("accepted_full_source").put("installed_original_app", appVersion)
        val run = accepted.getString("run_id")
        evidence(JSONObject().put("accepted_full_source", accepted))
        phase("full_source_original_enqueued_and_armed")
        val observations = JSONArray()
        var omittedObservations = 0
        var previousLifecycle: String? = null
        var previousProgress: String? = null
        var firstPhysical = false
        var backgroundPhysicalObserved = false
        var screenOffPhysicalObserved = false
        var last = JSONObject(admitted.getJSONObject("reply").toString())
        var observationIssues = 0
        var previousIssue: String? = null
        fun issue(error: Throwable) {
            observationIssues++
            val code = (error as? RegisteredMaintenanceProbe.Failure)?.code
                ?.takeIf { it.matches(Regex("[A-Za-z][A-Za-z0-9_.-]{1,160}")) }
                ?: "full_source_observation_collector_unavailable"
            val signature = code + ":" + error.javaClass.simpleName
            if (signature != previousIssue) {
                runCatching { instrumentation.sendStatus(0, Bundle().apply {
                    putString("full_source_observation_issue_json", JSONObject().put("run_id", run)
                        .put("error_code", code).put("error_type", error.javaClass.simpleName)
                        .put("classification", "test_observation_issue_not_original_task_failure")
                        .put("original_execution_interrupted_by_test", false)
                        .put("observer_sealed_by_test", false).put("finish_deferred_until_original_quiescence", true).toString())
                }) }
                previousIssue = signature
            }
        }
        fun observeEvidence(value: JSONObject) { try { evidence(value) } catch (error: Throwable) { issue(error) } }
        fun observePhase(value: String) { try { phase(value) } catch (error: Throwable) { issue(error) } }
            // No test deadline, replay, renewal, advance or recovery. The original
            // driver and production boundaries decide when this one task ends.
            while (true) {
                try {
                    last = readDailyStatus(run)
                } catch (error: Throwable) {
                    issue(error)
                    val quiet = try { facade.diagnostic("observe_quiescence") } catch (pending: Throwable) {
                        issue(pending)
                        JSONObject()
                    }
                    if (RegisteredFullSourceObservationContract.mayRelease(quiet)) {
                        return JSONObject().put("passed", false).put("original_terminal", true)
                            .put("error_code", "full_source_observation_degraded_after_original_quiescence")
                            .put("failure_classification", if (!quiet.isNull("test_guard_failure"))
                                "test_observer_guard_failure_not_provider_failure" else "test_observation_failure")
                            .put("original_task_failed_claimed", false).put("original_terminal_observation", quiet)
                            .put("last_verified_original_run_state", last).put("accepted_full_source", accepted)
                            .put("observation_issue_count", observationIssues).put("lifecycle_observations", observations)
                            .put("test_deadline_stop_performed", false).put("test_called_advance_or_recover", false)
                    }
                    SystemClock.sleep(5000)
                    continue
                }
                val original = nativeLifecycleState()
                if (original.optString("native_execution_observation") == "unknown" ||
                    original.optString("page_observation") == "unknown") {
                    issue(RegisteredMaintenanceProbe.Failure("full_source_lifecycle_observation_unavailable"))
                }
                val nativeScope = original.optString("original_scope_digest")
                if (nativeScope.matches(Regex("[0-9a-f]{64}")) && !sameScope(foreground, original)) {
                    issue(RegisteredMaintenanceProbe.Failure("daily_original_native_scope_changed"))
                    original.put("native_scope_comparison", "mismatch_execution_guards_remain_active")
                } else original.put("native_scope_comparison", if (sameScope(foreground, original)) "matches" else "unknown")
                val lifecycle = RegisteredFullSourceObservationContract.signature(original,
                    RegisteredFullSourceObservationContract.lifecycleFields)
                if (lifecycle != previousLifecycle) {
                    val entry = JSONObject().put("observed_at_unix_ms", System.currentTimeMillis())
                        .put("elapsed_since_enqueue_ms", SystemClock.elapsedRealtime() - enqueuedAt)
                        .put("original_native_state", original).put("original_run_state", last)
                        .put("test_navigation_or_screen_action_performed", false)
                    if (observations.length() < 32) observations.put(entry) else omittedObservations++
                    observeEvidence(JSONObject().put("full_source_lifecycle_observation", entry))
                    observePhase("full_source_original_lifecycle_observed")
                    previousLifecycle = lifecycle
                }
                if (last.optBoolean("physical_model_in_flight")) {
                    backgroundPhysicalObserved = backgroundPhysicalObserved ||
                        RegisteredFullSourceObservationContract.booleanFact(original, "original_main_foreground") == false
                    screenOffPhysicalObserved = screenOffPhysicalObserved ||
                        RegisteredFullSourceObservationContract.booleanFact(original, "original_screen_interactive") == false
                    if (!firstPhysical) {
                        firstPhysical = true
                        observePhase("full_source_original_physical_model_in_flight")
                    }
                }
                val progress = RegisteredFullSourceObservationContract.signature(last,
                    RegisteredFullSourceObservationContract.progressFields)
                if (progress != previousProgress) {
                    try { instrumentation.sendStatus(0, Bundle().apply {
                        putString("daily_event_progress_json", JSONObject(last.toString())
                            .put("elapsed_since_enqueue_ms", SystemClock.elapsedRealtime() - enqueuedAt).toString())
                    }) } catch (error: Throwable) { issue(error) }
                    previousProgress = progress
                }
                if (last.optBoolean("original_terminal")) {
                    val result = JSONObject(last.toString()).put("passed", last.optBoolean("complete") && last.isNull("test_guard_failure"))
                        .put("accepted_full_source", accepted).put("lifecycle_observations", observations)
                        .put("omitted_lifecycle_observation_count", omittedObservations).put("terminal_native_state", original)
                        .put("background_physical_model_observed", backgroundPhysicalObserved)
                        .put("screen_off_physical_model_observed", screenOffPhysicalObserved)
                        .put("original_cancelled_terminal", last.optString("job_state") == "cancelled")
                        .put("test_navigation_or_screen_action_performed", false).put("automatic_retry_performed", false)
                        .put("test_called_advance_or_recover", false).put("test_deadline_stop_performed", false)
                        .put("production_limits_changed", false).put("semantic_completion_proven", false)
                        .put("observation_issue_count", observationIssues).put("optional_lifecycle_fields_may_be_unknown", true)
                    if (!result.getBoolean("passed")) result.put("error_code", "full_source_original_terminal_unsuccessful")
                    observeEvidence(result)
                    observePhase("full_source_original_terminal_observed")
                    return result
                }
                SystemClock.sleep(2000)
            }
    }

    private fun readDailyStatus(run: String): JSONObject = diagnostic("daily_progress", JSONObject().put("reply",
        facade.module("formal_memory", "status", JSONObject().put("run_id", run))))

    private fun sameScope(before: JSONObject, after: JSONObject): Boolean =
        before.optString("original_scope_digest").matches(Regex("[0-9a-f]{64}")) &&
            before.optString("original_scope_digest") == after.optString("original_scope_digest")

    private fun evidence(value: JSONObject) {
        val snapshot = JSONObject(value.toString())
        retainEvidence(snapshot)
        instrumentation.sendStatus(0, Bundle().apply { putString("daily_event_evidence_json", snapshot.toString()) })
    }

    /** Reads original native facts only. No service admission, lease renewal or lifecycle call. */
    private fun nativeExecutionState(): JSONObject {
        var result: JSONObject? = null
        var failure: Throwable? = null
        instrumentation.runOnMainSync {
            try {
            val activity = (field(facade, "activity") as Function0<*>).invoke()
                ?: throw RegisteredMaintenanceProbe.Failure("daily_original_main_activity_missing")
            val owner = field(activity, "owner") ?: throw RegisteredMaintenanceProbe.Failure("daily_original_native_owner_missing")
            val port = field(owner, "automaticTaskPort") ?: throw RegisteredMaintenanceProbe.Failure("daily_original_native_port_missing")
            val digest = call(port, "authenticatedScopeDigest") as? String
            val active = call(port, "originalActiveRunCount") as Int
            val service = MobileTaskExecutionService::class.java.getDeclaredField("current").apply { isAccessible = true }.get(null)
            val request = service?.let { field(it, "request") }
            val cpu = service?.let { field(it, "cpu") }
            val held = cpu != null && field(cpu, "started") == true && field(cpu, "closed") == false &&
                (field(cpu, "held") as Function0<*>).invoke() == true
            val same = service != null && request != null && field(service, "promoted") == true &&
                field(service, "executionExpired") == false && field(request, "signal") == null &&
                field(request, "host") === port && digest != null && field(request, "scope") == digest && active > 0
            result = JSONObject().put("original_main_foreground", field(owner, "foreground") == true)
                .put("original_scope_digest", digest ?: JSONObject.NULL).put("original_active_run_count", active)
                .put("original_service_active_same_scope", same).put("original_cpu_wake_lock_held", held)
                .put("original_screen_interactive", screenInteractive())
                .put("source", "original_Main_HubOwner_MobileTaskExecutionService_PowerManager")
            } catch (error: Throwable) { failure = error }
        }
        failure?.let { throw it }
        return result ?: throw RegisteredMaintenanceProbe.Failure("daily_original_native_state_missing")
    }

    private fun nativeLifecycleState(): JSONObject {
        val result = try { nativeExecutionState().put("native_execution_observation", "original_readonly") }
            catch (error: Throwable) { JSONObject().put("native_execution_observation", "unknown")
                .put("native_execution_error_type", error.javaClass.simpleName) }
        var page: String? = null
        var pageFailure: String? = null
        try { instrumentation.runOnMainSync {
            try {
            val activity = (field(facade, "activity") as Function0<*>).invoke()
                ?: throw RegisteredMaintenanceProbe.Failure("daily_original_main_activity_missing")
            page = (field(activity, "navigation") as? Collection<*>)?.lastOrNull() as? String
            } catch (error: Throwable) { pageFailure = error.javaClass.simpleName }
        } } catch (error: Throwable) { pageFailure = error.javaClass.simpleName }
        result.put("original_activity_page", page?.takeIf { it.matches(Regex("[A-Za-z0-9_-]{1,80}")) } ?: JSONObject.NULL)
            .put("page_observation", if (page != null && pageFailure == null) "original_readonly" else "unknown")
            .put("page_observation_error_type", pageFailure ?: JSONObject.NULL)
        val surface = runCatching {
            val root = instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).rootInActiveWindow
            try { root?.packageName?.toString() } finally { root?.recycle() }
        }.getOrNull()
        result.put("foreground_surface_package", surface?.takeIf { it.matches(Regex("[A-Za-z0-9_.]{1,160}")) } ?: JSONObject.NULL)
            .put("foreground_surface_source", "Android_accessibility_package_only")
            .put("other_app_text_or_content_read", false)
        return result
    }

    private fun field(value: Any, name: String): Any? = value.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(value)
    private fun call(value: Any, name: String): Any? = value.javaClass.getDeclaredMethod(name).apply { isAccessible = true }.invoke(value)
    private fun screenInteractive(): Boolean = requireNotNull(instrumentation.targetContext.getSystemService(PowerManager::class.java)).isInteractive

    private fun diagnostic(operation: String, payload: JSONObject = JSONObject()): JSONObject {
        val result = JSONObject(native?.callAttr("__call__", operation, payload.toString())?.toString()
            ?: throw RegisteredMaintenanceProbe.Failure("additional_batch_not_initialized"))
        ensure(result.optBoolean("ok"), result.optString("error_code", "additional_batch_failed"))
        return result
    }
    private fun ensure(value: Boolean, code: String) { if (!value) throw RegisteredMaintenanceProbe.Failure(code) }
}
