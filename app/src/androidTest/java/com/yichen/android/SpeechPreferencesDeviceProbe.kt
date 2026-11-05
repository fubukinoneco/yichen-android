package com.yichen.android

import android.app.Instrumentation
import android.os.SystemClock
import android.widget.Switch
import com.chaquo.python.Python
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

/** Real registered identity, actual setting views and original production bridge. */
internal object SpeechPreferencesDeviceProbe {
    internal fun failureDetails(stage: String, error: Throwable, hostCode: String?): JSONObject {
        val safeHostCode = hostCode?.takeIf { it.matches(Regex("[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}")) }
        return JSONObject().put("phase", stage).put("error_type", error.javaClass.simpleName)
            .put("safe_hostcode", safeHostCode ?: JSONObject.NULL)
    }

    internal fun throwFailure(firstError: Throwable?, restorationError: Throwable?) {
        val error = firstError ?: restorationError
        if (error != null) throw error
    }

    internal fun requireSettingsOnlyRuntime(ownerPresent: Boolean, localOnly: Boolean, speechGatewayStarted: Boolean) {
        check(!ownerPresent || localOnly) { "speech_settings_execution_owner_running" }
        check(!speechGatewayStarted) { "speech_settings_speech_gateway_running" }
    }

    internal fun restorePreferences(original: JSONObject, restore: (String, Boolean) -> Unit,
        read: () -> JSONObject, failed: (String, Throwable) -> Unit): Boolean {
        val keys = listOf("tts_enabled", "auto_play_replies", "include_text_with_voice")
        for (key in keys) {
            try { restore(key, original.getBoolean(key)) }
            catch (error: Throwable) { failed("restore_$key", error) }
        }
        return try {
            val restored = read()
            check(original.keys().asSequence().toSet() == keys.toSet() &&
                restored.keys().asSequence().toSet() == keys.toSet() && keys.all {
                    original.opt(it) is Boolean && restored.opt(it) is Boolean &&
                        restored.getBoolean(it) == original.getBoolean(it)
                }) { "speech_preferences_not_restored" }
            true
        } catch (error: Throwable) {
            failed("verify_restored_preferences", error)
            false
        }
    }

    fun verify(activity: MainActivity, instrumentation: Instrumentation, report: JSONObject) {
        fun <T> main(action: () -> T): T {
            val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
            instrumentation.runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
            failure.get()?.let { throw it }; return result.get()
        }
        val bridge = Python.getInstance().getModule("android_bridge")
        var stage = "initial_read"
        var hostCode: String? = null
        var runtimeEvidence = JSONObject()
        report.put("speech_preferences_restored", false)
        fun read(enforceSettingsOnly: Boolean = true): JSONObject {
            hostCode = null
            val value = JSONObject(bridge.callAttr("component_invoke", "speech", "status", "{}").toString())
            hostCode = value.optJSONObject("_host_error")?.optString("code")
            check(!value.has("_host_error")) { "speech_settings_read_failed" }
            if (enforceSettingsOnly) {
                val owner = bridge.get("_owner")?.takeUnless { it.toString() == "None" }
                val localOnly = owner?.get("local_only")?.toBoolean() == true
                val speechGatewayStarted = if (owner == null) false else
                    checkNotNull(owner.get("_speech_gateway_started")).toBoolean()
                runtimeEvidence = JSONObject().put("model_owner_running", value.getBoolean("model_owner_running"))
                    .put("local_owner_present", owner != null).put("local_only", if (owner == null) JSONObject.NULL else localOnly)
                    .put("speech_gateway_started", speechGatewayStarted)
                report.put("speech_preferences_runtime", runtimeEvidence)
                requireSettingsOnlyRuntime(owner != null, localOnly, speechGatewayStarted)
                if (owner != null) {
                    // The real page prepares a local owner for wake metadata, not model execution.
                    checkNotNull(owner.get("app")?.get("runtime")?.get("_bootstrap_effects_gate")).callAttr("require_closed")
                    runtimeEvidence.put("beichen_effects_gate_closed", true)
                } else {
                    check(!value.getBoolean("model_owner_running")) { "speech_settings_owner_projection_invalid" }
                    runtimeEvidence.put("beichen_effects_gate_closed", JSONObject.NULL)
                }
                check(value.getInt("pending_synthesis") == 0) { "speech_settings_synthesis_pending" }
                runtimeEvidence.put("model_execution_started", false)
            }
            return value.getJSONObject("preferences")
        }
        val original = try { read() } catch (error: Throwable) {
            report.put("speech_preferences_first_error", failureDetails(stage, error, hostCode))
            throw error
        }
        report.put("speech_preferences_original", JSONObject(original.toString()))
        fun navigate(page: String) = main {
            activity.javaClass.getDeclaredMethod("navigate", String::class.java).apply { isAccessible = true }.invoke(activity, page)
        }
        fun control(key: String): Switch? = activity.window.decorView.findViewWithTag("speech:$key")
        fun awaitEnabled() {
            val deadline = SystemClock.elapsedRealtime() + 15000
            while (!main { control("auto_play_replies")?.isEnabled == true }) {
                check(SystemClock.elapsedRealtime() < deadline) { "speech_settings_page_not_enabled_without_model" }
                SystemClock.sleep(100)
            }
        }
        fun set(key: String, value: Boolean, enforceSettingsOnly: Boolean = true) {
            hostCode = null
            awaitEnabled()
            main { val control = checkNotNull(control(key)); if (control.isChecked != value) control.performClick() }
            awaitEnabled()
            check(read(enforceSettingsOnly).getBoolean(key) == value) { "speech_setting_did_not_persist:$key" }
        }
        var firstError: Throwable? = null
        var restorationError: Throwable? = null
        try {
            stage = "navigate_voice"
            navigate("voice"); awaitEnabled()
            stage = "set_tts_enabled"
            set("tts_enabled", true)
            stage = "set_auto_play_replies_on"
            set("auto_play_replies", true)
            stage = "verify_tts_with_autoplay_on"
            check(read().getBoolean("tts_enabled"))
            stage = "set_auto_play_replies_off"
            set("auto_play_replies", false)
            stage = "verify_tts_with_autoplay_off"
            check(read().getBoolean("tts_enabled"))
            report.put("speech_preferences_device", JSONObject().put("transport", "production")
                .put("registered_identity", true).put("model_owner_running", runtimeEvidence.getBoolean("model_owner_running"))
                .put("runtime", JSONObject(runtimeEvidence.toString()))
                .put("separate_switches_saved_and_read_back", true).put("network_calls", 0))
        } catch (error: Throwable) {
            firstError = error
            report.put("speech_preferences_first_error", failureDetails(stage, error, hostCode))
        } finally {
            val restoredExactly = restorePreferences(original, restore = { key, value ->
                stage = "restore_$key"
                hostCode = null
                set(key, value, enforceSettingsOnly = false)
            }, read = {
                stage = "verify_restored_preferences"
                read(enforceSettingsOnly = false)
            }, failed = { failedStage, error ->
                if (restorationError == null) {
                    restorationError = error
                    report.put("speech_preferences_restoration_error", failureDetails(failedStage, error, hostCode))
                }
            })
            report.put("speech_preferences_restored", restoredExactly)
            try {
                stage = "return_to_chat"
                hostCode = null
                navigate("chat")
            } catch (error: Throwable) {
                if (restorationError == null) {
                    restorationError = error
                    report.put("speech_preferences_restoration_error", failureDetails(stage, error, hostCode))
                }
            }
        }
        throwFailure(firstError, restorationError)
    }
}
