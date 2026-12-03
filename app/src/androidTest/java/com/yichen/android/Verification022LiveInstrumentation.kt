package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.app.UiAutomation
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.os.Process
import android.os.SystemClock
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Test APK only. No auth input, history inspector, configuration write, or model substitution. */
class Verification022LiveInstrumentation : Instrumentation() {
    private val main = AtomicReference<MainActivity?>()
    private lateinit var options: Bundle
    private var pythonProbe: PyObject? = null
    private var phase = "input"
    private val started = SystemClock.elapsedRealtime()
    private val report = JSONObject().put("schema", "verification-022-live-v1")
        .put("passed", false).put("production_changed", false).put("report_includes_raw_context_or_answers", false)
        .put("credential_values_read_by_probe", false).put("statistics_claimed", false)
    private val cases = JSONArray()

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        options = arguments ?: Bundle()
        start()
    }

    override fun callActivityOnResume(activity: Activity) {
        super.callActivityOnResume(activity)
        if (activity is MainActivity) main.set(activity)
    }

    override fun callActivityOnPause(activity: Activity) {
        if (activity is MainActivity) main.compareAndSet(activity, null)
        super.callActivityOnPause(activity)
    }

    override fun onStart() {
        var facade: RegisteredMaintenanceProbe? = null
        var beginAttempted = false
        try {
            val keys = setOf("permit", "readOnlyCloneConfirmed", "userReadyToUnlock", "acknowledgeProcessRestart",
                "evidenceToken", "expectedTargetApkSha256", "unlockSeconds", "caseSeconds", "delegatedFixtureLogin", "resumeLongOnly", "gradeStoredOnly")
            need(options.keySet().all { it in keys } && options.getString("permit") == PERMIT &&
                listOf("readOnlyCloneConfirmed", "userReadyToUnlock", "acknowledgeProcessRestart")
                    .all { options.getString(it) == "true" }, "explicit_original_context_and_clone_consent_required")
            val token = options.getString("evidenceToken").orEmpty()
            val expectedApk = options.getString("expectedTargetApkSha256").orEmpty()
            val unlockSeconds = options.getString("unlockSeconds", "180")?.toLongOrNull() ?: 0L
            val caseSeconds = options.getString("caseSeconds", "180")?.toLongOrNull() ?: 0L
            need(runCatching { UUID.fromString(token).toString() == token }.getOrDefault(false) &&
                expectedApk.matches(Regex("[a-f0-9]{64}")) && unlockSeconds in 30L..300L &&
                caseSeconds in 60L..300L, "invalid_bounds_or_install_pin")
            report.put("evidence_token", token).put("cases", cases)
            stage("verify_installed_target")
            verifyTarget(expectedApk)
            stage("install_cold_admission_guard")
            need(!Python.isStarted(), "fresh_target_python_required")
            Python.start(AndroidPlatform(targetContext.applicationContext))
            val python = Python.getInstance()
            val builtins = python.getModule("builtins")
            val namespace = builtins.callAttr("dict")
            val source = context.assets.open("verification_022_live.py").bufferedReader(Charsets.UTF_8).use { it.readText() }
            need(source.toByteArray(Charsets.UTF_8).size in 1..(32 * 1024), "test_asset_budget_exceeded")
            builtins.callAttr("exec", source, namespace)
            pythonProbe = namespace.callAttr("get", "probe_json")
            val longOnly = options.getString("resumeLongOnly") == "verified-short-already-sent"
            val admission = JSONObject().put("permit", PERMIT)
            if (longOnly) admission.put("long_only", true)
            report.put("cold_guard", diagnostic("install", admission))

            stage("waiting_for_manual_native_password_unlock")
            targetContext.startActivity(Intent(Intent.ACTION_MAIN).setClass(targetContext, MainActivity::class.java)
                .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
            val probe = RegisteredMaintenanceProbe(this, ::currentMain)
            facade = probe
            var filled = false
            waitFor(unlockSeconds * 1000L, "original_password_unlock_not_ready") {
                if (!filled && main.get() != null) onMain {
                    val host = main.get() ?: return@onMain
                    val root = host.window.decorView
                    val mode = root.findViewWithTag<android.widget.RadioButton>("identity:mode:unlock") ?: return@onMain
                    if (!mode.isShown || !mode.isEnabled) return@onMain
                    if (!mode.isChecked) { mode.performClick(); return@onMain }
                    val account = host.javaClass.getDeclaredField("selectedIdentityAccount")
                        .apply { isAccessible = true }.get(host)
                    if (account != "labelled-upgrade-retention") return@onMain
                    val input = root.findViewWithTag<android.widget.EditText>("identity:password") ?: return@onMain
                    if (!input.isShown || !input.isEnabled || input.text.isNotEmpty()) return@onMain
                    val marker = File(targetContext.filesDir, "instrumentation-upgrade-retention/10f71e865c2649558aaf061e32c1c633/report-seed.json")
                    need(marker.isFile && JSONObject(marker.readText()).optBoolean("passed"), "fixture_seed_required")
                    val prefix = "PASSWORD = \""
                    val line = context.assets.open("upgrade_retention_probe.py").bufferedReader().useLines { lines ->
                        lines.single { it.startsWith(prefix) && it.endsWith('"') }
                    }
                    val chars = line.substring(prefix.length, line.length - 1).toCharArray()
                    try { input.setText(java.nio.CharBuffer.wrap(chars)); filled = true }
                    finally { chars.fill('\u0000') }
                    if (options.getString("delegatedFixtureLogin") == "original-native-button") {
                        val remember = root.findViewWithTag<android.widget.CheckBox>("identity:remember")
                        val submit = root.findViewWithTag<android.view.View>("identity:submit")
                        need(remember != null && !remember.isChecked && submit?.isShown == true && submit.isEnabled &&
                            submit.performClick(), "original_fixture_login_not_clicked")
                        stage("delegated_original_login_clicked")
                    } else stage("labelled_fixture_password_filled_manual_click_required")
                }
                main.get() != null && probe.identityReady()
            }
            probe.initialize()
            val original = probe.javaClass.getDeclaredField("nativeProbe").apply { isAccessible = true }.get(probe) as PyObject
            namespace.callAttr("get", "initialize").callAttr("__call__", original)
            report.put("identity", diagnostic("identity")).put("manual_unlock_ready_ms", elapsed())
            probe.ensureIdle()
            probe.ensureNoPendingAttachments()

            if (options.getString("gradeStoredOnly") == "owned-pair-no-submit") {
                stage("grade_two_owned_stored_answers_without_dispatch")
                val graded = JSONArray()
                for ((name, session, previous) in listOf(
                    Triple("short", "android-local-34", "a0db4545-06cd-4bd3-a957-907a47178e94"),
                    Triple("long", "android-local-35", "5f037240-296f-4358-bd79-d89ba4ae7b0a"))) {
                    val label = UUID.nameUUIDFromBytes("$previous:$name".toByteArray(Charsets.UTF_8)).toString()
                    need(JSONObject(probe.readMaintenanceOwnedSessionReceipt(session, label)).getBoolean("test_label_matches"),
                        "prior_synthetic_label_required")
                    val prompt = namespace.callAttr("get", "prompt").callAttr("__call__", name).toString()
                    onMain {
                        val host = currentMain()
                        val owner = host.javaClass.getDeclaredField("owner").apply { isAccessible = true }.get(host)
                        val store = owner.javaClass.getDeclaredField("conversationStore").apply { isAccessible = true }.get(owner) as ConversationStore
                        val messages = store.projection(session).messages
                        need(messages.single { it.role == MessageRole.USER }.text == prompt, "prior_exact_synthetic_input_required")
                        val answers = messages.filter { it.role == MessageRole.HUB }
                        val answer = answers.joinToString("\n") { it.text }
                        val expected = if (name == "short") listOf("TOTAL=16") else listOf("EARLY=EMBER-41", "MIDDLE=COBALT-27", "LATE=JADE-63")
                        val lines = answer.lines().map { it.trim() }.filter { it.isNotEmpty() }
                        graded.put(JSONObject().put("case", name).put("assistant_messages", answers.size)
                            .put("each_expected_line", JSONArray(expected.map { it in lines }))
                            .put("exact_order_no_extras", lines == expected)
                            .put("paragraph_count", answer.trim().split(Regex("\\n\\s*\\n")).count { it.isNotBlank() }))
                    }
                }
                report.put("stored_rubrics", graded).put("passed", true)
                return
            }

            stage("prepare_original_execution_owner")
            val prepareStarted = SystemClock.elapsedRealtime()
            probe.module("beichen_channels", "catalog.snapshot", execution = true)
            report.put("execution_prepare_ms", SystemClock.elapsedRealtime() - prepareStarted)
            probe.ensureIdle()
            beginAttempted = true
            report.put("live_admission", diagnostic("begin"))

            fun storedAnswer(session: String, caseToken: String, expected: String): JSONObject {
                val receipt = JSONObject(probe.readMaintenanceOwnedSessionReceipt(session, caseToken))
                need(receipt.getBoolean("test_label_matches") && !receipt.getBoolean("hidden"), "original_case_label_changed")
                val hashes = receipt.getJSONArray("hub_text_sha256")
                val digest = MessageDigest.getInstance("SHA-256").digest(expected.toByteArray(Charsets.UTF_8))
                    .joinToString("") { "%02x".format(it) }
                return JSONObject().put("assistant_messages", hashes.length()).put("message_count", receipt.getInt("message_count"))
                    .put("exact_answer_visible_in_original_store", (0 until hashes.length()).any { hashes.getString(it) == digest })
            }
            if (longOnly) {
                val previous = UUID.nameUUIDFromBytes("a0db4545-06cd-4bd3-a957-907a47178e94:short".toByteArray(Charsets.UTF_8)).toString()
                report.put("prior_short_stored_answer", storedAnswer("android-local-34", previous, "TOTAL=16"))
            }
            for (name in if (longOnly) listOf("long") else listOf("short", "long")) {
                stage("prepare_" + name)
                val row = JSONObject().put("case", name).put("submit_attempted", false)
                cases.put(row)
                probe.ensureIdle()
                probe.ensureNoPendingAttachments()
                val caseToken = UUID.nameUUIDFromBytes("$token:$name".toByteArray(Charsets.UTF_8)).toString()
                val session = probe.newSession(caseToken)
                val prompt = diagnostic("arm", JSONObject().put("case", name).put("session", session)
                    .put("token", caseToken).put("seconds", caseSeconds)).getString("prompt")
                row.put("session_id", session).put("synthetic_prompt_utf8_bytes", prompt.toByteArray(Charsets.UTF_8).size)
                stage("native_submit_" + name)
                waitFor(12_000L, "original_chat_not_foreground") {
                    var focused = false
                    val window = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).rootInActiveWindow
                    if (window?.packageName?.toString() == targetContext.packageName &&
                        window.findAccessibilityNodeInfosByText(targetContext.getString(R.string.ui_device_guide_title))
                            .any { it.viewIdResourceName == "android:id/alertTitle" || it.text?.toString() == targetContext.getString(R.string.ui_device_guide_title) }) {
                        val close = window.findAccessibilityNodeInfosByText(targetContext.getString(R.string.ui_device_guide_close))
                            .singleOrNull { it.isEnabled && it.isClickable && it.text?.toString() == targetContext.getString(R.string.ui_device_guide_close) }
                        if (close?.performAction(android.view.accessibility.AccessibilityNodeInfo.ACTION_CLICK) == true) {
                            report.put("device_guide_close_without_grant", true)
                        }
                    }
                    onMain { val activity = currentMain()
                        if (!activity.hasWindowFocus()) {
                            val guide = StartupPermissionTestSupport.chooseLaterIfShown(activity)
                            if (guide.optBoolean("startup_guide_observed")) report.put("startup_guide", guide)
                        }
                        focused = activity.hasWindowFocus()
                    }
                    focused
                }
                val submitted = SystemClock.elapsedRealtime()
                var typed = false
                waitFor(20_000L, "original_composer_never_ready_after_input") {
                    var clicked = false
                    onMain {
                        val activity = currentMain()
                        val root = activity.window.decorView
                        need(activity.hasWindowFocus() && probe.selectedSession() == session, "original_chat_not_foreground")
                        probe.ensureIdle()
                        probe.ensureNoPendingAttachments()
                        val input = root.findViewWithTag<android.widget.EditText>("chat:input") ?: return@onMain
                        if (!input.isShown || !input.isEnabled) return@onMain
                        if (!typed) {
                            need(input.text.isEmpty(), "fresh_session_has_draft")
                            input.setText(prompt)
                            typed = true
                        }
                        val button = root.findViewWithTag<android.view.View>("chat:send") ?: return@onMain
                        if (!button.isShown || !button.isEnabled || button.contentDescription?.toString() !=
                            activity.getString(R.string.send_message)) return@onMain
                        need(input.text.toString() == prompt, "synthetic_draft_changed")
                        row.put("submit_attempted", true)
                        clicked = button.performClick()
                        need(clicked, "original_chat_submit_not_clicked")
                    }
                    clicked
                }
                row.put("native_click_ms", SystemClock.elapsedRealtime() - submitted)
                stage("observe_original_run_" + name)
                val deadline = submitted + caseSeconds * 1000L
                var settled = false
                while (SystemClock.elapsedRealtime() < deadline) {
                    val value = try { diagnostic("poll") } catch (error: Throwable) {
                        val expected = if (name == "short") "TOTAL=16" else "EARLY=EMBER-41\nMIDDLE=COBALT-27\nLATE=JADE-63"
                        waitFor(12_000L, "native_final_absent") {
                            val stored = storedAnswer(session, caseToken, expected)
                            row.put("independent_native_store", stored)
                            stored.getInt("assistant_messages") > 0
                        }
                        row.put("click_to_stored_answer_sample_ms", SystemClock.elapsedRealtime() - submitted)
                        throw error
                    }
                    row.put("observation", value)
                    if (value.optBoolean("run_admitted") && !row.has("click_to_admission_sample_ms")) {
                        row.put("click_to_admission_sample_ms", SystemClock.elapsedRealtime() - submitted)
                    }
                    if (value.optBoolean("settled")) {
                        row.put("click_to_terminal_and_ack_sample_ms", SystemClock.elapsedRealtime() - submitted)
                        settled = true
                        need(value.optBoolean("technical_pass"), "original_terminal_provider_ui_contract_not_proven")
                        break
                    }
                    SystemClock.sleep(400L)
                }
                need(settled, "original_run_observation_timeout")
                waitFor(5_000L, "native_owner_not_idle_after_case") {
                    runCatching { probe.ensureIdle() }.isSuccess
                }
            }
            report.put("passed", true)
        } catch (error: Throwable) {
            report.put("passed", false).put("failure_phase", phase).put("error_code",
                if (error is RegisteredMaintenanceProbe.Failure) error.code else "verification_022.native_observation_unconfirmed")
        } finally {
            stage("seal_and_quiesce_test_admissions")
            if (pythonProbe != null) try {
                diagnostic("seal")
                if (beginAttempted && facade != null) {
                    val stopped = facade.stopOwnedRuns()
                    report.put("owned_run_stop", stopped)
                    val summary = diagnostic("summary")
                    report.put("physical", summary)
                    need(stopped.optBoolean("quiescent"), "owned_cleanup_not_confirmed")
                    report.put("observer_cleanup", facade.diagnostic("close"))
                    if (report.optBoolean("passed")) {
                        val allowed = if (options.getString("resumeLongOnly") == "verified-short-already-sent") 1..1 else 2..6
                        need(summary.optInt("physical_request_count") in allowed &&
                            summary.getJSONObject("guard_rejections").length() == 0 &&
                            summary.optBoolean("cold_http_guards_intact"), "physical_budget_or_guard_observation_unconfirmed")
                    }
                } else {
                    report.put("physical", diagnostic("summary"))
                }
            } catch (error: Throwable) {
                report.put("passed", false).put("hold_required", true)
                    .put("cleanup_or_final_gate_code", (error as? RegisteredMaintenanceProbe.Failure)?.code
                        ?: "verification_022.cleanup_unconfirmed")
            }
            report.put("total_elapsed_ms", elapsed()).put("repeat_automatically", false)
            finish(if (report.optBoolean("passed")) Activity.RESULT_OK else Activity.RESULT_CANCELED,
                Bundle().apply { putString("report_json", report.toString()) })
        }
    }

    private fun verifyTarget(expectedApk: String) {
        need(targetContext.packageName == "com.yichen.android" && targetContext.applicationInfo.uid == ORIGINAL_UID &&
            Process.myUid() == ORIGINAL_UID && Build.HARDWARE in setOf("ranchu", "goldfish") &&
            Build.SUPPORTED_ABIS.contains("x86_64") && Build.VERSION.SDK_INT >= 34, "approved_emulator_target_required")
        val automation = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        val avd = ParcelFileDescriptor.AutoCloseInputStream(automation.executeShellCommand("getprop ro.boot.qemu.avd_name"))
            .bufferedReader().use { it.readLine()?.trim() }
        need(avd == ORIGINAL_AVD, "original_avd_name_mismatch")
        val info = targetContext.packageManager.getPackageInfo(targetContext.packageName, PackageManager.GET_SIGNING_CERTIFICATES)
        val signers = info.signingInfo?.apkContentsSigners
        need(info.longVersionCode == 85L && info.versionName == "0.2.2" && signers?.size == 1 &&
            sha(signers.single().toByteArray()) == ORIGINAL_SIGNER, "original_signed_code_85_required")
        val digest = MessageDigest.getInstance("SHA-256")
        File(targetContext.packageCodePath).inputStream().use { source ->
            val buffer = ByteArray(128 * 1024)
            while (true) {
                val size = source.read(buffer)
                if (size < 0) break
                digest.update(buffer, 0, size)
            }
        }
        need(hex(digest.digest()) == expectedApk, "installed_bytes_do_not_match_pin")
        report.put("target", JSONObject().put("version_code", 85).put("uid", ORIGINAL_UID)
            .put("target_apk_sha256", expectedApk).put("signer_verified", true)
            .put("read_only_clone_attested_by_operator", true).put("guest_can_verify_host_readonly_flag", false))
    }

    private fun currentMain(): MainActivity = main.get() ?: throw RegisteredMaintenanceProbe.Failure("original_main_not_resumed")

    private fun diagnostic(operation: String, payload: JSONObject = JSONObject()): JSONObject {
        val result = JSONObject(checkNotNull(pythonProbe).callAttr("__call__", operation, payload.toString()).toString())
        need(result.optBoolean("ok"), result.optString("error_code", "probe_operation_unconfirmed").removePrefix("verification_022."))
        return result
    }

    private fun onMain(action: () -> Unit) {
        val error = AtomicReference<Throwable?>()
        runOnMainSync { try { action() } catch (failure: Throwable) { error.set(failure) } }
        error.get()?.let { throw it }
    }

    private fun stage(name: String) {
        phase = name
        sendStatus(1, Bundle().apply { putString("stage", name); putLong("elapsed_ms", elapsed()) })
    }

    private fun waitFor(timeoutMs: Long, code: String, suitable: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        while (SystemClock.elapsedRealtime() < deadline) {
            if (suitable()) return
            SystemClock.sleep(200L)
        }
        need(false, code)
    }

    private fun need(condition: Boolean, code: String) {
        if (!condition) throw RegisteredMaintenanceProbe.Failure("verification_022.$code")
    }

    private fun elapsed(): Long = SystemClock.elapsedRealtime() - started
    private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it.toInt() and 255) }
    private fun sha(bytes: ByteArray) = hex(MessageDigest.getInstance("SHA-256").digest(bytes))

    companion object {
        private const val PERMIT = "022-original-context-to-approved-volcengine"
        private const val ORIGINAL_UID = 10192
        private const val ORIGINAL_AVD = "Yichen_Upgrade_0169_0170_20261028"
        private const val ORIGINAL_SIGNER = "defca7d4cc29e14112840bbfdfcb9ed75801904d973e1dab6e65f0636caa4f72"
    }
}
