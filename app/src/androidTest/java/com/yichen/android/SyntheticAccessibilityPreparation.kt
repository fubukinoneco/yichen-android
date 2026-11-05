package com.yichen.android

import android.Manifest
import android.app.Instrumentation
import android.app.UiAutomation
import android.content.ComponentName
import android.os.Build
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.provider.Settings
import org.json.JSONObject

/** Test-only rebind of a persistent user grant, never an initial accessibility grant. */
internal object SyntheticAccessibilityPreparation {
    class Prepared internal constructor(
        private val instrumentation: Instrumentation,
        private val services: String,
        private val originalEnabled: String,
        private val evidence: JSONObject,
    ) : AutoCloseable {
        private var closed = false
        override fun close() {
            if (closed) return
            closed = true
            evidence.put("baseline_restore_attempted", true)
            val resolver = instrumentation.targetContext.contentResolver
            check(Settings.Secure.getString(resolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES) == services) {
                "phone_preparation.external_service_entries_changed"
            }
            val enabled = Settings.Secure.getString(resolver, Settings.Secure.ACCESSIBILITY_ENABLED)
            check(enabled in setOf("0", "1")) { "phone_preparation.global_state_unknown" }
            write(instrumentation, evidence) {
                check(Settings.Secure.putString(resolver, Settings.Secure.ACCESSIBILITY_ENABLED, originalEnabled)) {
                    "phone_preparation.restore_original_enabled_failed"
                }
            }
            check(Settings.Secure.getString(resolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES) == services &&
                Settings.Secure.getString(resolver, Settings.Secure.ACCESSIBILITY_ENABLED) == originalEnabled) {
                "phone_preparation.original_baseline_readback_failed"
            }
            evidence.put("original_baseline_restored", true).put("baseline_restored_enabled", originalEnabled)
                .put("connection_after_instrumentation_exit_claimed", false)
        }
    }

    private fun write(instrumentation: Instrumentation, evidence: JSONObject, action: () -> Unit) {
        val automation = instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        evidence.put("shell_identity_dropped", false)
        try {
            automation.adoptShellPermissionIdentity(Manifest.permission.WRITE_SECURE_SETTINGS)
            action()
        } finally {
            automation.dropShellPermissionIdentity()
            evidence.put("shell_identity_dropped", true)
        }
    }

    fun rebind(instrumentation: Instrumentation, report: JSONObject, syntheticInstall: Boolean): Prepared {
        check(syntheticInstall && Build.VERSION.SDK_INT in 34..35 && Build.SUPPORTED_ABIS.contains("x86_64") &&
            Build.HARDWARE in setOf("ranchu", "goldfish") &&
            (Build.PRODUCT.startsWith("sdk_") || Build.FINGERPRINT.startsWith("generic"))) {
            "phone_preparation.synthetic_emulator_required"
        }
        val automation = instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        val avd = ParcelFileDescriptor.AutoCloseInputStream(
            automation.executeShellCommand("getprop ro.boot.qemu.avd_name")).bufferedReader().use { it.readText().trim() }
        check(avd == "Yichen_Upgrade_0169_0170_20261028") { "phone_preparation.approved_avd_required" }
        val context = instrumentation.targetContext
        check(context.packageName == "com.yichen.android") { "phone_preparation.target_package_invalid" }
        val resolver = context.contentResolver
        val target = ComponentName(context, YichenAccessibilityService::class.java)
        val services = Settings.Secure.getString(resolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES)
        val enabled = Settings.Secure.getString(resolver, Settings.Secure.ACCESSIBILITY_ENABLED)
        val entries = services?.split(':').orEmpty()
        check(enabled in setOf("0", "1") && entries.count { ComponentName.unflattenFromString(it) == target } == 1) {
            "phone_preparation.persistent_user_grant_required"
        }
        val baselineServices = checkNotNull(services)
        val baselineEnabled = checkNotNull(enabled)
        val withoutTarget = entries.filterNot { ComponentName.unflattenFromString(it) == target }.joinToString(":")
        val evidence = JSONObject().put("test_only", true).put("mode", "rebind_already_prepared_service")
            .put("target_component", target.flattenToString()).put("target_was_prepared", true)
            .put("persistent_user_grant_present", true).put("initial_grant_added", false)
            .put("original_services", baselineServices).put("original_enabled", baselineEnabled)
            .put("prepared_services", baselineServices).put("prepared_enabled", "1")
            .put("other_service_entries_preserved", false).put("prepared_settings_restored", false)
            .put("shell_identity_dropped", false).put("real_service_connected", false)
            .put("original_baseline_restored", false)
        report.put("accessibility_preparation", evidence)
        val prepared = Prepared(instrumentation, baselineServices, baselineEnabled, evidence)
        try {
            try {
                write(instrumentation, evidence) {
                    check(Settings.Secure.putString(resolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES, withoutTarget)) {
                        "phone_preparation.remove_failed"
                    }
                }
                check(Settings.Secure.getString(resolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES) == withoutTarget) {
                    "phone_preparation.remove_readback_failed"
                }
                evidence.put("target_removed_readback", true).put("other_service_entries_preserved", true)
                SystemClock.sleep(500)
                instrumentation.waitForIdleSync()
                val disconnectedDeadline = SystemClock.elapsedRealtime() + 4000
                while (PhoneControlDeviceProbe.serviceConnected() && SystemClock.elapsedRealtime() < disconnectedDeadline) SystemClock.sleep(50)
                check(!PhoneControlDeviceProbe.serviceConnected()) { "phone_preparation.native_disconnect_not_observed" }
                evidence.put("native_disconnected_before_rebind", true)
            } finally {
                val current = Settings.Secure.getString(resolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES)
                check(current == withoutTarget || current == baselineServices) { "phone_preparation.external_service_entries_changed" }
                write(instrumentation, evidence) {
                    check(Settings.Secure.putString(resolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES, baselineServices)) {
                        "phone_preparation.restore_services_failed"
                    }
                    check(Settings.Secure.putString(resolver, Settings.Secure.ACCESSIBILITY_ENABLED, "1")) {
                        "phone_preparation.prepare_enabled_failed"
                    }
                }
                check(Settings.Secure.getString(resolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES) == baselineServices &&
                    Settings.Secure.getString(resolver, Settings.Secure.ACCESSIBILITY_ENABLED) == "1") {
                    "phone_preparation.restore_readback_failed"
                }
                evidence.put("restored_prepared_services", baselineServices).put("restored_prepared_enabled", "1")
                    .put("prepared_settings_restored", true)
            }
            val deadline = SystemClock.elapsedRealtime() + 15000
            while (!PhoneControlDeviceProbe.serviceConnected() && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(100)
            check(PhoneControlDeviceProbe.serviceConnected()) { "phone_preparation.native_rebind_not_observed" }
            check(Settings.Secure.getString(resolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES) == baselineServices &&
                Settings.Secure.getString(resolver, Settings.Secure.ACCESSIBILITY_ENABLED) == "1") {
                "phone_preparation.final_prepared_state_changed"
            }
            evidence.put("real_service_connected", true).put("connected_receipt", "unmodified_native_onServiceConnected_state")
                .put("final_prepared_state_verified", true).put("outer_fixture_must_restore_original_baseline", true).put("passed", true)
            return prepared
        } catch (error: Throwable) {
            try { prepared.close() } catch (restore: Throwable) {
                evidence.put("baseline_restore_unknown", true)
                error.addSuppressed(restore)
            }
            throw error
        }
    }
}
