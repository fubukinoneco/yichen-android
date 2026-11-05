package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.app.UiAutomation
import android.content.ComponentName
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Looper
import android.os.SystemClock
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/** Test APK only. May rebind an already-prepared synthetic service, never grant production consent. */
class PhoneFeedbackInstrumentation : Instrumentation() {
    private var arguments = Bundle()
    private val completed = AtomicBoolean(false)
    private val report = JSONObject().put("passed", false).put("test_only", true)
        .put("scope", "synthetic_emulator_real_native_phone_gestures")
        .put("model_calls", 0).put("registered_identity", false).put("original_authorizer_verified", false)
    @Volatile private var activity: Activity? = null
    @Volatile private var phase = "created"
    private var output: File? = null

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        this.arguments = arguments ?: Bundle()
        start()
    }

    override fun onStart() {
        val watchdog = Executors.newSingleThreadScheduledExecutor { action ->
            Thread(action, "phone-feedback-watchdog").apply { isDaemon = true }
        }
        watchdog.schedule({ complete(false, "phone_feedback.timeout") }, 180, TimeUnit.SECONDS)
        var passed = false
        var failure: String? = null
        var preparedAccessibility: SyntheticAccessibilityPreparation.Prepared? = null
        try {
            val webOnly = arguments.getString("stage") == "web_read"
            val uiOnly = arguments.getString("stage") == "ui_control"
            val uiDiagnostic = arguments.getString("stage") == "ui_diagnostic"
            check((arguments.keySet() == setOf("synthetic_install") ||
                (webOnly || uiOnly || uiDiagnostic) && arguments.keySet() == setOf("synthetic_install", "stage")) &&
                arguments.getString("synthetic_install") == "true") {
                "phone_feedback.requires_explicit_synthetic_install"
            }
            check(Build.VERSION.SDK_INT in 34..35 && Build.SUPPORTED_ABIS.contains("x86_64") &&
                Build.HARDWARE in setOf("ranchu", "goldfish") &&
                (Build.PRODUCT.startsWith("sdk_") || Build.FINGERPRINT.startsWith("generic"))) {
                "phone_feedback.requires_supported_synthetic_emulator"
            }
            check(Looper.myLooper() != Looper.getMainLooper())
            output = File(checkNotNull(targetContext.getExternalFilesDir(null)),
                "phone-feedback/${UUID.randomUUID()}.json").apply { check(parentFile!!.mkdirs() || parentFile!!.isDirectory) }
            report.put("api", Build.VERSION.SDK_INT).put("hardware", Build.HARDWARE)
                .put("evidence_path", output!!.absolutePath)
                .put("requested_stage", if (webOnly) "web_read" else if (uiDiagnostic) "ui_diagnostic" else if (uiOnly) "ui_control" else "all")
            phase = "launch_real_activity_in_synthetic_install"
            if (!webOnly) getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
            activity = startActivitySync(Intent.makeMainActivity(ComponentName(targetContext, MainActivity::class.java))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            waitForIdleSync()
            if (webOnly) {
                report.put("scope", "synthetic_emulator_packaged_public_https_reader_only")
                    .put("phone_gestures_executed", false).put("accessibility_preparation_requested", false)
                phase = "actual_packaged_public_https_reader_only"
                verifyWebRead()
                passed = true
                return
            }
            phase = "test_only_rebind_prepared_accessibility_service"
            preparedAccessibility = SyntheticAccessibilityPreparation.rebind(this, report, arguments.getString("synthetic_install") == "true")
            check(report.getJSONObject("accessibility_preparation").opt("passed") == true)
            if (uiOnly || uiDiagnostic) {
                phase = if (uiDiagnostic) "real_native_observe_cache_diagnostic" else "real_native_structured_cross_package_fixture"
                PhoneStructuredControlDeviceProbe.verify(checkNotNull(activity), this, report, diagnosticOnly = uiDiagnostic)
                if (uiDiagnostic) {
                    check(report.getJSONObject("phone_structured_control_system").optBoolean("diagnostic_completed"))
                    report.put("diagnostic_only", true).put("diagnostic_completed", true).put("publication_eligible", false)
                    return
                }
                check(report.getJSONObject("phone_structured_control_system").optBoolean("passed"))
                passed = true
                return
            }
            phase = "real_native_screenshot_tap_swipes_navigation"
            PhoneControlDeviceProbe.verifyNativeFixture(checkNotNull(activity), this, report, verifyQuickWindow = false)
            val phone = report.getJSONObject("phone_control_system")
            for (key in listOf("service_granted", "service_connected", "screenshot_nonblank", "screenshot_fixture_red_target",
                    "fixture_window_animations_disabled", "fixture_target_theme_neutral",
                    "actual_single_tap", "actual_four_direction_swipes", "actual_back_closed_only_test_dialog",
                    "screenshot_target_maps_inside_layout", "actual_single_tap_from_screenshot",
                    "actual_screenshot_tap_coordinate_delta_within_3px",
                    "actual_home_observed", "actual_recents_system_action_accepted", "actual_recents_left_fixture",
                    "same_fixture_restored_after_home", "same_fixture_restored_after_recents", "physical_operation_idle_after_fixture")) {
                check(phone.opt(key) == true) { "phone_feedback.positive_evidence_missing:$key" }
            }
            check(phone.getJSONArray("actual_swipe_traces").length() >= 4)
            check(phone.getInt("fixture_click_count") == 1)
            phase = "real_native_focused_short_text_input"
            PhoneControlDeviceProbe.verifyFocusedTextInputFixture(checkNotNull(activity), this, report)
            val input = report.getJSONObject("phone_text_input_system")
            for (key in listOf("actual_short_text_inserted_at_cursor", "existing_prefix_and_suffix_preserved",
                    "password_refused_without_edit", "explicit_sensitive_label_refused_without_edit",
                    "newline_refused", "actual_no_implicit_submission")) {
                check(input.opt(key) == true) { "phone_feedback.input_evidence_missing:$key" }
            }
            phase = "real_native_search_settings_views_with_synthetic_store"
            SearchSettingsViewProbe.verify(checkNotNull(activity), this, report, checkNotNull(output).parentFile!!)
            check(report.getJSONObject("search_settings_view").opt("passed") == true)
            phase = "actual_packaged_public_https_reader"
            verifyWebRead()
            passed = true
        } catch (error: Throwable) {
            failure = error.stackTraceToString()
            report.put("error_code", if (arguments.getString("stage") == "ui_diagnostic")
                "phone_ui_diagnostic_failed" else "phone_feedback_failed")
        } finally {
            watchdog.shutdownNow()
            try { preparedAccessibility?.close() } catch (error: Throwable) {
                passed = false
                failure = (failure.orEmpty() + "\n" + error.stackTraceToString()).trim()
                report.put("accessibility_cleanup_unknown", true)
            }
            runOnMainSync { activity?.let { if (!it.isFinishing && !it.isDestroyed) it.finish() }; activity = null }
            complete(passed, failure)
        }
    }

    private fun verifyWebRead() {
        WebReadDeviceProbe.verify(report)
        val webpage = report.getJSONObject("web_read_device")
        for (key in listOf("passed", "success", "actual_python_reader", "real_network_attempted", "tls_verified",
                "body_verified", "contents_untrusted", "example_domain_found")) {
            check(webpage.opt(key) == true) { "phone_feedback.web_read_evidence_missing:$key" }
        }
        check(webpage.getInt("characters") in 1..2000)
    }

    private fun complete(passed: Boolean, failure: String?) {
        if (!completed.compareAndSet(false, true)) return
        report.put("passed", passed).put("phase", phase)
        if (failure != null) report.put("failure", failure)
        runCatching { output?.writeText(report.toString(2)) }
        finish(if (passed || report.optBoolean("diagnostic_completed") && failure == null &&
                !report.optBoolean("accessibility_cleanup_unknown")) Activity.RESULT_OK else Activity.RESULT_CANCELED, Bundle().apply {
            putString("phone_feedback_result", report.toString())
        })
    }
}
