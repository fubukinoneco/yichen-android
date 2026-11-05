package com.yichen.android

import android.Manifest
import android.app.Instrumentation
import android.app.NotificationManager
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.PowerManager
import android.os.SystemClock
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import org.json.JSONObject

/** One selected real source, using the original diagnostic host and native driver. */
class RegisteredSelectedFormalDriver(
    private val instrumentation: Instrumentation,
    private val facade: RegisteredMaintenanceProbe,
    private val retainEvidence: (JSONObject) -> Unit = {},
    private val phase: (String) -> Unit,
) {
    private var native: PyObject? = null

    fun run(token: String, options: Bundle): JSONObject {
        ensure(options.getString("allowLive") == "true" && options.getString("allowSelectedFormal") == "true",
            "explicit_selected_formal_receipt_consent_required")
        val maximum = options.getString("maxRequests", "8")?.toIntOrNull() ?: 0
        val seconds = options.getString("liveSeconds", "300")?.toLongOrNull() ?: 0
        ensure(maximum in 1..10 && seconds in 60..600, "selected_formal_total_request_and_wait_bounds_required")
        ensure(Regex("run_[a-f0-9]{32}").matches(options.getString("sourceRunId").orEmpty()),
            "selected_real_source_run_required")
        facade.ensureIdle()
        val initial = nativeExecutionState()
        ensure(initial.getBoolean("original_main_foreground"), "selected_original_main_foreground_required")
        val context = instrumentation.targetContext
        val notifications = context.getSystemService(NotificationManager::class.java)
        val channel = notifications.getNotificationChannel("yichen_active_automation")
        val permission = context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        val enabled = notifications.areNotificationsEnabled()
        evidence(JSONObject().put("pre_admission_notification_permission", permission)
            .put("pre_admission_global_notifications", enabled).put("pre_admission_channel_exists", channel != null)
            .put("pre_admission_channel_importance", channel?.importance ?: JSONObject.NULL)
            .put("notification_settings_changed", false))
        ensure(permission && enabled && channel?.importance != NotificationManager.IMPORTANCE_NONE,
            "selected_original_notification_authorization_required")
        facade.module("formal_memory", "snapshot", execution = true)
        initialize()
        phase("selected_ordinary_m01_readonly_preflight")
        val plan = diagnostic("begin", JSONObject().put("token", token)
            .put("channel_id", options.getString("expectedChannelId").orEmpty())
            .put("model_id", options.getString("expectedModelId").orEmpty())
            .put("catalog_sha256", options.getString("expectedCatalogSha256").orEmpty())
            .put("max_requests", maximum).put("source_run_id", options.getString("sourceRunId").orEmpty())
            .put("source_memory_id", options.getString("sourceMemoryId") ?: JSONObject.NULL)
            .put("accept_selected_receipt", true))
        evidence(plan)
        phase("selected_original_host_enqueue_and_native_arm_once")
        val accepted = diagnostic("enqueue")
        evidence(accepted)
        val run = accepted.getString("run_id")
        val deadline = SystemClock.elapsedRealtime() + seconds * 1000
        var physicalNative: JSONObject? = null
        var last = JSONObject()
        phase("selected_original_daily_event_status_only")
        while (SystemClock.elapsedRealtime() < deadline) {
            val state = nativeExecutionState()
            ensure(initial.optString("original_scope_digest").matches(Regex("[0-9a-f]{64}")) &&
                initial.getString("original_scope_digest") == state.optString("original_scope_digest"),
                "selected_original_native_scope_changed")
            last = diagnostic("progress", JSONObject().put("reply",
                facade.module("formal_memory", "status", JSONObject().put("run_id", run))))
            if (physicalNative == null && last.optBoolean("physical_model_in_flight") &&
                state.getBoolean("original_service_active_same_scope") && state.getBoolean("original_cpu_wake_lock_held")) {
                physicalNative = state
                evidence(JSONObject().put("original_physical_model_native_state", state))
            }
            if (last.getBoolean("complete")) {
                val result = last.put("selected_source_plan", plan).put("original_admission", accepted)
                    .put("original_physical_model_native_state", physicalNative ?: JSONObject.NULL)
                    .put("original_fgs_and_wakelock_observed", physicalNative != null)
                    .put("terminal_native_state", state).put("new_home_or_sleep_test_performed", false)
                    .put("automatic_retry_performed_by_test", false).put("test_called_advance_or_recover", false)
                evidence(result)
                ensure(result.optBoolean("passed"), "selected_original_terminal_proof_incomplete")
                return result
            }
            ensure(!last.optBoolean("recovery_required") && last.optString("job_state") !in setOf("failed", "cancelled")
                && last.optString("failure_code").let { it.isEmpty() || it == "null" },
                "selected_original_job_failed_or_pending_recovery_no_replay")
            SystemClock.sleep(500)
        }
        evidence(JSONObject().put("selected_source_plan", plan).put("original_admission", accepted)
            .put("last_original_run_state", last).put("automatic_retry_performed_by_test", false))
        throw RegisteredMaintenanceProbe.Failure("selected_original_effect_pending_at_bounded_deadline")
    }

    private fun initialize() {
        val original = facade.javaClass.getDeclaredField("nativeProbe").apply { isAccessible = true }.get(facade) as? PyObject
            ?: throw RegisteredMaintenanceProbe.Failure("current_registered_probe_not_initialized")
        val python = Python.getInstance()
        val namespace = python.getModule("builtins").callAttr("dict")
        fun source(name: String): String = instrumentation.context.assets.open(name).bufferedReader(Charsets.UTF_8).use { it.readText() }
            .also { ensure(it.toByteArray(Charsets.UTF_8).size in 1..(512 * 1024), "selected_asset_source_budget_invalid") }
        python.getModule("builtins").callAttr("exec", source("registered_selected_formal_probe.py"), namespace)
        namespace.callAttr("get", "initialize").callAttr("__call__", original, source("registered_maintenance_batches.py"))
        native = namespace.callAttr("get", "probe_json")
    }

    /** Original native state only; never starts or renews a service or a lease. */
    private fun nativeExecutionState(): JSONObject {
        var result: JSONObject? = null
        var failure: Throwable? = null
        instrumentation.runOnMainSync {
            try {
                val activity = (field(facade, "activity") as Function0<*>).invoke()
                    ?: throw RegisteredMaintenanceProbe.Failure("selected_original_main_activity_missing")
                val owner = field(activity, "owner") ?: throw RegisteredMaintenanceProbe.Failure("selected_original_native_owner_missing")
                val port = field(owner, "automaticTaskPort") ?: throw RegisteredMaintenanceProbe.Failure("selected_original_native_port_missing")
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
                    .put("original_screen_interactive", requireNotNull(contextPower()).isInteractive)
                    .put("source", "original_Main_HubOwner_MobileTaskExecutionService_PowerManager")
            } catch (error: Throwable) { failure = error }
        }
        failure?.let { throw it }
        return result ?: throw RegisteredMaintenanceProbe.Failure("selected_original_native_state_missing")
    }

    private fun contextPower(): PowerManager? = instrumentation.targetContext.getSystemService(PowerManager::class.java)
    private fun field(value: Any, name: String): Any? = value.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(value)
    private fun call(value: Any, name: String): Any? = value.javaClass.getDeclaredMethod(name).apply { isAccessible = true }.invoke(value)
    private fun evidence(value: JSONObject) {
        val snapshot = JSONObject(value.toString())
        retainEvidence(snapshot)
        instrumentation.sendStatus(0, Bundle().apply { putString("selected_daily_event_evidence_json", snapshot.toString()) })
    }
    private fun diagnostic(operation: String, payload: JSONObject = JSONObject()): JSONObject {
        val result = JSONObject(native?.callAttr("__call__", operation, payload.toString())?.toString()
            ?: throw RegisteredMaintenanceProbe.Failure("selected_formal_not_initialized"))
        ensure(result.optBoolean("ok"), result.optString("error_code", "selected_formal_failed"))
        return result
    }
    private fun ensure(value: Boolean, code: String) { if (!value) throw RegisteredMaintenanceProbe.Failure(code) }
}
