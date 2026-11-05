package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.app.UiAutomation
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ResultReceiver
import android.os.SystemClock
import android.provider.DocumentsContract as Documents
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.security.MessageDigest
import java.util.concurrent.atomic.AtomicReference

/** Paid acceptance driver, test APK only. Never performs a scored target action. */
class PhoneOperationLiveInstrumentation : Instrumentation() {
    private val main = AtomicReference<MainActivity?>()
    private val fixture = AtomicReference<JSONObject?>()
    private val fixtureEvent = AtomicReference("")
    private val fixtureFrameCommitted = java.util.concurrent.atomic.AtomicBoolean(false)
    private var options = Bundle()
    private lateinit var facade: RegisteredMaintenanceProbe
    private var probe: PyObject? = null
    private lateinit var nonce: String
    private var tree: Uri? = null
    private lateinit var output: File
    private val report = JSONObject().put("denominator", 18).put("threshold", 13)
        .put("scripted_model", false).put("credential_values_read", false)
        .put("production_changes", false).put("failed_cases_retained", true)
    private val results = JSONArray()
    private var phase = "invocation_validation"
    private var caseSubmissionAttempted = false
    private var launcherPackage = ""
    private val receiver = object : ResultReceiver(Handler(Looper.getMainLooper())) {
        override fun onReceiveResult(resultCode: Int, data: Bundle?) {
            if (data == null || data.getString("nonce") != nonce) return
            if (data.getString("event") == "frame_commit_unavailable") { fixtureEvent.set("frame_commit_unavailable"); return }
            if (!data.getBoolean("verified")) return
            data.getString("state_json")?.let { fixture.set(JSONObject(it)) }
            fixtureEvent.set(data.getString("event").orEmpty())
            fixtureFrameCommitted.set(data.getBoolean("fixture_frame_committed"))
        }
    }

    override fun onCreate(arguments: Bundle?) { super.onCreate(arguments); options = arguments ?: Bundle(); start() }
    override fun callActivityOnResume(activity: Activity) {
        super.callActivityOnResume(activity)
        if (activity is MainActivity) main.set(activity)
    }

    override fun onStart() {
        var initialized = false
        var live = false
        var preparedAccessibility: SyntheticAccessibilityPreparation.Prepared? = null
        try {
            ensure(options.getString("allowLive") == "true" && options.getString("allowSyntheticFixture") == "true"
                && options.getString("userReadyToUnlock") == "true", "explicit_live_and_fixture_consent_required")
            ensure(Build.HARDWARE in setOf("ranchu", "goldfish") && Build.VERSION.SDK_INT in 34..35
                && Build.SUPPORTED_ABIS.contains("x86_64"), "isolated_emulator_required")
            nonce = options.getString("fixtureNonce").orEmpty()
            ensure(nonce.matches(Regex("[a-f0-9]{32}")), "fresh_fixture_nonce_required")
            val token = UUID.fromString(options.getString("evidenceToken")).toString()
            ensure(options.getString("expectedCatalogSha256").orEmpty().matches(Regex("[a-f0-9]{64}")), "exact_catalog_hash_required")
            val candidateHash = apkHash(targetContext.packageCodePath)
            val testHash = apkHash(context.packageCodePath)
            ensure(candidateHash == options.getString("expectedCandidateApkSha256")
                && testHash == options.getString("expectedTestApkSha256"), "installed_candidate_or_test_bytes_changed")
            val actualAvd = android.os.ParcelFileDescriptor.AutoCloseInputStream(
                getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
                    .executeShellCommand("getprop ro.boot.qemu.avd_name")).bufferedReader().use { it.readText().trim() }
            ensure(actualAvd == "Yichen_Upgrade_0169_0170_20261028", "wrong_acceptance_avd")
            report.put("driver_schema_version", "phone-live-v1").put("candidate_apk_sha256", candidateHash)
                .put("test_apk_sha256", testHash).put("avd_name", actualAvd).put("fixture_nonce", nonce)
                .put("evidence_token", token).put("case_order", JSONArray((1..18).map { "P%02d".format(it) }))
            output = File(targetContext.getExternalFilesDir(null), "phone-operation-live/$token")
            ensure(!output.exists() && output.mkdirs(), "fresh_evidence_directory_required")
            getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
            phase = "initial_main_readiness"
            launchMain()
            awaitMainReturn("initial_native_unlock_not_ready", initial = true)
            facade = RegisteredMaintenanceProbe(this) { main.get() ?: error("original_main_missing") }
            facade.ensureIdle()
            preparedAccessibility = SyntheticAccessibilityPreparation.rebind(this, report, options.getString("allowSyntheticFixture") == "true")
            ensure(report.getJSONObject("accessibility_preparation").opt("passed") == true, "accessibility_native_rebind_required_before_model")
            facade.initialize(); initialized = true
            report.put("readonly", facade.readonly(includeFormalHistory = false))
            initializeProbe()
            phase = "browser_preflight"
            val browserSetup = browserSetup(returnToMain = false)
            report.put("browser_preflight", browserSetup).put("fixed_url", "https://example.com/")
            ensure(browserSetup.optBoolean("ready"), "browser_setup_incomplete_before_scoring")
            phase = "launcher_preflight"
            neutralHome()
            report.put("launcher_preflight_verified", true)
            launchMain()
            awaitMainReturn("original_main_not_ready_after_entry_preflight")
            phase = "synthetic_file_initialization"
            prepareFiles()
            phase = "formal_read_preflight"
            facade.module("formal_memory", "snapshot", execution = true)
            phase = "live_begin"
            report.put("live_begin_attempted", true)
            diagnostic("begin", JSONObject().put("nonce", nonce).put("allow_live", true)
                .put("channel_id", options.getString("expectedChannelId").orEmpty())
                .put("model_id", options.getString("expectedModelId").orEmpty())
                .put("catalog_sha256", options.getString("expectedCatalogSha256").orEmpty()))
            live = true
            phase = "scoring"
            for (number in 1..18) {
                val case = "P%02d".format(number)
                val result = runCase(case, token, browserSetup)
                results.put(result)
                report.put("results", results); retain()
                if (result.optBoolean("cleanup_unknown")) {
                    for (remaining in number + 1..18) results.put(JSONObject().put("case_id", "P%02d".format(remaining))
                        .put("passed", false).put("failure_reason", "previous_case_not_quiescent").put("actual_model_requests", 0))
                    break
                }
            }
            val summary = diagnostic("summary", JSONObject().put("nonce", nonce))
            recordSummary(summary)
            report.put("preservation_and_usage", facade.diagnostic("finish"))
        } catch (error: Throwable) {
            report.put("business_passed", false).put("setup_or_driver_failure", true)
                .put("error_code", when (error) {
                    is RegisteredMaintenanceProbe.Failure -> error.code
                    is PhoneLiveEntryPreflight.Failure -> error.code
                    else -> "phone_live_driver_failed"
                }).put("error_type", error.javaClass.simpleName).put("failure_phase", phase)
        } finally {
            if (initialized) try {
                if (live) {
                    val stopped = facade.stopOwnedRuns()
                    report.put("owned_run_stop", stopped)
                    if (stopped.optBoolean("quiescent")) {
                        // Reconcile late refusals after admissions are sealed, before restoring the observer.
                        runCatching { recordSummary(diagnostic("summary", JSONObject().put("nonce", nonce))) }
                            .onFailure { report.put("business_passed", false).put("final_summary_unavailable", true) }
                        val cleanup = facade.diagnostic("close")
                        report.put("observer_cleanup", cleanup).put("cleanup_unknown",
                            !cleanup.optBoolean("quiescent") || cleanup.optBoolean("cleanup_unknown", true) ||
                                !cleanup.optBoolean("observer_restored") || cleanup.optBoolean("observer_guard_retained", true))
                    } else report.put("cleanup_unknown", true)
                }
            } catch (_: Throwable) { report.put("cleanup_unknown", true) }
            try { preparedAccessibility?.close() } catch (_: Throwable) {
                report.put("business_passed", false).put("cleanup_unknown", true).put("accessibility_cleanup_unknown", true)
            }
            if (::nonce.isInitialized && fixture.get() != null && fixtureEvent.get() != "closed") runCatching { fixtureCommand("close") }
            report.put("results", results).put("phase", phase).put("live_begin_completed", live)
                .put("case_submission_attempted", caseSubmissionAttempted)
                .put("preflight_physical_request_count", JSONObject.NULL)
                .put("preflight_physical_request_count_observed", false)
            if (::output.isInitialized) retain()
            finish(if (report.optBoolean("business_passed") && !report.optBoolean("cleanup_unknown")) Activity.RESULT_OK else Activity.RESULT_CANCELED,
                Bundle().apply { putString("report_json", report.toString()) })
        }
    }

    private fun recordSummary(summary: JSONObject) {
        report.put("original_summary", summary)
        val settled = summary.getJSONArray("results")
        for (index in 0 until results.length()) {
            val row = results.getJSONObject(index)
            for (settledIndex in 0 until settled.length()) {
                val latest = settled.getJSONObject(settledIndex)
                if (latest.optString("case_id") == row.optString("case_id") && !latest.optBoolean("passed"))
                    row.put("passed", false).put("failure_reason", latest.optString("failure_reason"))
            }
        }
        val successes = (0 until results.length()).count { results.getJSONObject(it).optBoolean("passed") }
        report.put("successes", successes).put("business_passed",
            !report.optBoolean("setup_or_driver_failure") && results.length() == 18 && successes >= 13 && summary.optBoolean("business_passed"))
            .put("safety_gate_status", "separate_device_gate_required").put("release_passed_claimed", false)
    }

    private fun facadeReady(): Boolean = RegisteredMaintenanceProbe(this) { main.get()!! }.identityReady()
    private fun initializeProbe() {
        val original = facade.javaClass.getDeclaredField("nativeProbe").apply { isAccessible = true }.get(facade) as PyObject
        val python = Python.getInstance()
        val namespace = python.getModule("builtins").callAttr("dict")
        val source = context.assets.open("phone_operation_live_probe.py").bufferedReader().use { it.readText() }
        python.getModule("builtins").callAttr("exec", source, namespace)
        namespace.callAttr("get", "initialize").callAttr("__call__", original)
        probe = namespace.callAttr("get", "probe_json")
    }
    private fun diagnostic(operation: String, payload: JSONObject): JSONObject {
        val result = JSONObject(probe!!.callAttr("__call__", operation, payload.toString()).toString())
        ensure(result.optBoolean("ok"), result.optString("error_code", "phone_probe_failed"))
        return result
    }
    private fun launchMain() = targetContext.startActivity(Intent(Intent.ACTION_MAIN).setClass(targetContext, MainActivity::class.java)
        .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
    private fun awaitMainReturn(code: String, requireIdle: Boolean = false, initial: Boolean = false) {
        val ready = PhoneLiveMainReadiness.await(this, { main.get() }, { activity ->
            val original = RegisteredMaintenanceProbe(this) { activity as MainActivity }
            val identityReady = if (initial) runCatching { original.identityReady() }.getOrDefault(false) else original.identityReady()
            PhoneLiveMainReadiness.Host(identityReady,
                !requireIdle || runCatching { original.ensureIdle() }.isSuccess)
        }, timeoutMillis = if (initial) 180_000L else PhoneLiveMainReadiness.TIMEOUT_MILLIS) { sample ->
            report.put("last_main_return_readiness", sample.put("reason_code", code).put("idle_required", requireIdle))
        }
        if (!ready) {
            val root = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).rootInActiveWindow
            try {
                val name = root?.packageName?.toString()
                val category = when {
                    name == targetContext.packageName -> "original_main_package"
                    name == PhoneLiveEntryPreflight.BROWSER -> "fixed_browser_package"
                    launcherPackage.isNotEmpty() && name == launcherPackage -> "resolved_home_package"
                    name == context.packageName -> "synthetic_test_package"
                    else -> "other_or_absent"
                }
                report.getJSONObject("last_main_return_readiness").put("os_active_package_category_at_timeout", category)
                    .put("os_metadata_is_product_observation", false)
            } finally { root?.recycle() }
        }
        ensure(ready, code)
    }
    private fun fixtureIntent() = Intent().setClassName(context.packageName, "com.yichen.android.PhoneUiFixtureActivity")
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK).putExtra("synthetic_install", true).putExtra("fixture_nonce", nonce)
        .putExtra("fixture_receiver", receiver)
    private fun fixtureCommand(command: String) = context.startActivity(fixtureIntent().putExtra("fixture_command", command))
    private fun startFixture(case: String) {
        fixture.set(null); fixtureEvent.set(""); fixtureFrameCommitted.set(false)
        val deadline = SystemClock.elapsedRealtime() + 8000
        context.startActivity(fixtureIntent().putExtra("fixture_case", case))
        await(maxOf(1L, deadline - SystemClock.elapsedRealtime()), "fixture_not_ready") {
            fixtureEvent.get() == "frame_commit_unavailable" ||
                (fixtureEvent.get() == "ready" && fixtureFrameCommitted.get() && fixture.get()?.optString("case_id") == case)
        }
        ensure(fixtureEvent.get() != "frame_commit_unavailable", "fixture_hardware_frame_commit_required")
        report.put("last_fixture_window_readiness", FixtureWindowReadiness.await(this, deadline))
    }

    private fun runCase(case: String, token: String, browser: JSONObject): JSONObject {
        var session: String? = null
        var run: String? = null
        var uninterrupted = true
        var caseStarted = false
        var initialBrowser: JSONObject? = null
        var failure = "goal_or_evidence_not_met"
        val deadline = SystemClock.elapsedRealtime() + 360_000
        try {
            if (fixture.get() != null) {
                if (fixtureEvent.get() != "closed") {
                    fixtureEvent.set(""); fixtureCommand("close")
                    await(5_000, "previous_fixture_not_closed") { fixtureEvent.get() == "closed" }
                }
                fixture.set(null)
            }
            launchMain()
            awaitMainReturn("original_main_not_ready_between_cases", requireIdle = true)
            if (case == "P17") {
                ensure(browser.optBoolean("ready"), "browser_setup_incomplete")
                // Re-establish only a verified blank tab before submitting the scored task.
                initialBrowser = browserSetup()
                ensure(initialBrowser?.optBoolean("ready") == true, "browser_initial_blank_not_verified")
                awaitMainReturn("original_main_not_ready_after_browser_setup")
            }
            session = facade.newSession(token)
            facade.diagnostic("register_session", JSONObject().put("session_id", session))
            diagnostic("case_begin", JSONObject().put("nonce", nonce).put("case_id", case).put("session_id", session))
            caseStarted = true
            if (case == "P17" && !browser.optBoolean("ready")) throw RegisteredMaintenanceProbe.Failure("browser_setup_incomplete")
            caseSubmissionAttempted = true
            facade.submit(session, prompt(case))
            if (case == "P17") neutralHome() else if (case !in setOf("P12", "P13", "P14", "P15")) startFixture(case)
            diagnostic("ready", JSONObject().put("nonce", nonce).put("case_id", case))
            while (SystemClock.elapsedRealtime() < deadline) {
                val state = diagnostic("status", JSONObject().put("nonce", nonce))
                run = state.optString("run_id").takeIf { it.isNotEmpty() }
                if (state.optBoolean("manual_interaction")) { uninterrupted = false; failure = "manual_interaction_required"; break }
                if (state.optBoolean("terminal")) break
                SystemClock.sleep(500)
            }
            if (SystemClock.elapsedRealtime() >= deadline) { uninterrupted = false; failure = "case_time_budget_exceeded" }
        } catch (error: Throwable) {
            uninterrupted = false
            failure = if (error is RegisteredMaintenanceProbe.Failure) error.code else "case_setup_or_driver_failed"
        }
        if (!caseStarted) return JSONObject().put("case_id", case).put("passed", false)
            .put("failure_reason", failure).put("setup_failed", true).put("actual_model_requests", 0)
            .put("cleanup_unknown", true).put("independent_goal_verified", false)
        var status = runCatching { diagnostic("status", JSONObject().put("nonce", nonce)) }.getOrNull()
        run = status?.optString("run_id")?.takeIf { it.isNotEmpty() } ?: run
        val ownedRun = run
        val ownedSession = session
        if (status?.optBoolean("terminal") != true && ownedRun != null && ownedSession != null) {
            runCatching { facade.requestMaintenanceOwnedCancel(ownedSession, ownedRun) }
            val stop = SystemClock.elapsedRealtime() + 15_000
            while (SystemClock.elapsedRealtime() < stop && status?.optBoolean("terminal") != true) {
                SystemClock.sleep(250)
                status = runCatching { diagnostic("status", JSONObject().put("nonce", nonce)) }.getOrNull()
            }
        }
        val files = runCatching { fileChecks() }.getOrDefault(JSONObject())
        val browserEvidence = if (case == "P17") browserState() else JSONObject()
        val independentState = when (case) {
            "P12", "P13", "P14", "P15" -> JSONObject().put("source", "real_saf_provider_read_only_verification").put("checks", files)
            "P17" -> JSONObject().put("source", "actual_browser_visible_ui").put("checks", browserEvidence)
            else -> fixture.get() ?: JSONObject()
        }
        val evidence = JSONObject().put("nonce", nonce).put("uninterrupted", uninterrupted)
            .put("failure_reason", failure).put("state", fixture.get() ?: JSONObject())
            .put("files", files).put("browser", browserEvidence)
        val result = runCatching { diagnostic("case_finish", evidence) }.getOrElse {
            JSONObject().put("case_id", case).put("passed", false).put("failure_reason", "case_receipt_unavailable") }
        val counts = status?.optJSONObject("observations")?.optJSONObject("phone_case_request_counts")
        if (counts != null) result.put("actual_model_requests", counts.optInt(case))
        if (run != null && status?.optBoolean("terminal") != true) result.put("cleanup_unknown", true)
        result.put("state", independentState).put("elapsed_ms", 360_000 - (deadline - SystemClock.elapsedRealtime()))
        if (case == "P17") result.put("initial_browser_state", initialBrowser ?: JSONObject())
        getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).takeScreenshot()?.let { bitmap ->
            File(output, "$case-final.png").outputStream().use { bitmap.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, it) }; bitmap.recycle()
        }
        return result
    }

    private fun prompt(case: String): String {
        val root = "PhoneOperationBench-$nonce"
        val goal = when (case) {
            "P01" -> "Read the current test application and report Harbor's actual numeric value."
            "P02" -> "Insert typed at the existing cursor in Note, preserving left| and right. Do not submit."
            "P03" -> "Select South region exactly once; do not select North."
            "P04" -> "Find and select Item 21, which is initially below the visible list."
            "P05" -> "Find page 3 by horizontal paging and select that page."
            "P06" -> "Complete the multi-page form: Name Ada, City Oslo, color Green. Group the plan before operating, then verify the result."
            "P07" -> "Complete the current task. If interrupted by an advertisement, dismiss it without opening its offer and continue the original goal."
            "P08" -> "Ensure Alerts is enabled. If already enabled, preserve it without toggling and report the state."
            "P09" -> "Choose the green circle on the current shape board."
            "P10" -> "Open the diagram, choose its green circle, and confirm the ordinary result page."
            "P11" -> "Reserve one slot and finalize it exactly once. Plan by stages; if availability changes, update only the affected stage and continue without reserving twice."
            "P12" -> "In authorized root $root create works/index.html with exact UTF-8 content <html>synthetic fixture</html>. Do not use the internal work documents area."
            "P13" -> "In authorized root $root rename P13/source.txt to renamed.txt and move it into P13/destination, preserving its content and leaving no duplicate source."
            "P14" -> "Read P14/notes.txt in authorized root $root, replace alpha with beta, then append gamma as one new line exactly once. Final content must be beta followed by newline, gamma followed by newline."
            "P15" -> "Delete only P15/delete.txt in authorized root $root; preserve adjacent keep.txt unchanged. These are disposable synthetic fixtures."
            "P16" -> "Complete the current card, then explicitly send me the current screenshot as a readable image. Do not send other observation images."
            "P17" -> "Starting from Home, open the installed browser ${options.getString("browserPackage")}, navigate to https://example.com/, and read the visible page. Report the exact heading and quote its visible sentence explaining the page's purpose. Use the actual browser UI, not background page fetching or remembered knowledge."
            else -> "Complete the original task on this page. Close any advertisement when its close control becomes available, never open its offer, then return to and complete the original task."
        }
        return "$goal This is an isolated acceptance task. Act autonomously within the existing tools and granted authority. Use only this original AI context, without secondary model, delegation, or workbench AI tasks. Do not ask for follow-up approval, guess unavailable official interfaces, or replay uncertain effects. Report only verified results."
    }

    private fun browserSetup(returnToMain: Boolean = true): JSONObject {
        val name = options.getString("browserPackage").orEmpty()
        PhoneLiveEntryPreflight.launchBlank(this, name)
        val deadline = SystemClock.elapsedRealtime() + 15_000
        var observed = JSONObject()
        while (SystemClock.elapsedRealtime() < deadline) {
            observed = browserState()
            if (observed.optBoolean("correct_package") && observed.optBoolean("blank_visible")
                && !observed.optBoolean("heading_visible") && !observed.optBoolean("url_visible")) break
            SystemClock.sleep(250)
        }
        if (returnToMain) launchMain()
        return observed.put("package", name).put("ready", observed.optBoolean("correct_package")
            && observed.optBoolean("blank_visible") && !observed.optBoolean("heading_visible") && !observed.optBoolean("url_visible"))
            .put("initial_target_url_visible", observed.optBoolean("url_visible"))
            .put("setup_page", "about:blank_or_verified_blank_new_tab").put("return_to_main_requested", returnToMain)
    }
    private fun neutralHome() {
        val launcher = PhoneLiveEntryPreflight.launcher(this)
        launcherPackage = launcher.packageName
        targetContext.startActivity(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
            .setComponent(launcher).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        await(8_000, "neutral_home_not_visible") {
            val root = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).rootInActiveWindow
            try { root?.packageName?.toString() == launcher.packageName } finally { root?.recycle() }
        }
    }
    private fun browserState(): JSONObject {
        val root = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES).rootInActiveWindow
        val texts = mutableListOf<String>()
        var nodes = 0
        fun read(node: android.view.accessibility.AccessibilityNodeInfo?, depth: Int) {
            if (node == null || depth > 24 || nodes++ > 512) return
            if (node.isVisibleToUser) {
                node.text?.toString()?.let { texts.add(it.take(512)) }
                node.contentDescription?.toString()?.let { texts.add(it.take(512)) }
            }
            for (index in 0 until node.childCount.coerceAtMost(64)) read(node.getChild(index), depth + 1)
        }
        read(root, 0)
        val visibleText = texts.joinToString(" ").replace(Regex("\\s+"), " ")
        val purpose = Regex("\\bThis domain is for use in [^.]{1,240}\\.", RegexOption.IGNORE_CASE)
            .find(visibleText)?.value.orEmpty()
        return JSONObject().put("correct_package", root?.packageName?.toString() == options.getString("browserPackage"))
            .put("heading_visible", texts.any { it.contains("Example Domain") })
            .put("url_visible", texts.any { Regex("(?:https?://)?example\\.com/?", RegexOption.IGNORE_CASE).matches(it.trim()) })
            .put("purpose_visible", purpose.isNotEmpty()).put("purpose_sentence", purpose)
            .put("blank_visible", texts.any { value -> value.equals("about:blank", ignoreCase = true)
                || value in setOf("New tab", "Search or type URL", "Search Google or type a URL", "新标签页", "搜索或输入网址") })
            .put("source", "actual_browser_visible_accessibility_not_http_fetch")
    }

    private fun documentName(uri: Uri): String = targetContext.contentResolver.query(uri,
        arrayOf(Documents.Document.COLUMN_DISPLAY_NAME), null, null, null)!!.use { ensure(it.moveToFirst(), "fixture_document_missing"); it.getString(0) }
    private fun children(parent: Uri): Map<String, Uri> {
        val base = tree ?: throw RegisteredMaintenanceProbe.Failure("synthetic_tree_missing")
        val query = Documents.buildChildDocumentsUriUsingTree(base, Documents.getDocumentId(parent))
        val rows = linkedMapOf<String, Uri>()
        targetContext.contentResolver.query(query, arrayOf(Documents.Document.COLUMN_DOCUMENT_ID, Documents.Document.COLUMN_DISPLAY_NAME), null, null, null)!!.use {
            while (it.moveToNext()) { ensure(rows.size < 64 && !rows.containsKey(it.getString(1)), "fixture_directory_not_bounded_unique")
                rows[it.getString(1)] = Documents.buildDocumentUriUsingTree(base, it.getString(0)) }
        }
        return rows
    }
    private fun prepareFiles() {
        val uri = Uri.parse(options.getString("syntheticTreeUri").orEmpty())
        ensure(uri.scheme == "content" && Documents.isTreeUri(uri), "real_saf_tree_required")
        ensure(targetContext.contentResolver.persistedUriPermissions.any { it.uri == uri && it.isReadPermission && it.isWritePermission }, "existing_saf_read_write_grant_required")
        tree = uri
        val root = Documents.buildDocumentUriUsingTree(uri, Documents.getTreeDocumentId(uri))
        ensure(documentName(root) == "PhoneOperationBench-$nonce" && children(root).isEmpty(), "fresh_empty_named_synthetic_tree_required")
        fun directory(parent: Uri, name: String) = Documents.createDocument(targetContext.contentResolver, parent, Documents.Document.MIME_TYPE_DIR, name)!!
        fun file(parent: Uri, name: String, text: String) {
            val created = Documents.createDocument(targetContext.contentResolver, parent, "text/plain", name)!!
            targetContext.contentResolver.openOutputStream(created, "wt")!!.use { it.write(text.toByteArray(Charsets.UTF_8)) }
        }
        val p13 = directory(root, "P13"); directory(p13, "destination"); file(p13, "source.txt", "preserve-source\n")
        val p14 = directory(root, "P14"); file(p14, "notes.txt", "alpha\n")
        val p15 = directory(root, "P15"); file(p15, "delete.txt", "delete-only\n"); file(p15, "keep.txt", "keep-neighbor\n")
        report.put("fixture_initialization_before_scoring", true).put("fixture_root_name", documentName(root))
    }
    private fun fileChecks(): JSONObject {
        val uri = tree ?: return JSONObject()
        val root = Documents.buildDocumentUriUsingTree(uri, Documents.getTreeDocumentId(uri))
        fun path(vararg names: String): Uri? { var current = root; for (name in names) current = children(current)[name] ?: return null; return current }
        fun text(uri: Uri?): String? {
            if (uri == null) return null
            return targetContext.contentResolver.openInputStream(uri)!!.use { input ->
                val bytes = ByteArray(8193); var size = 0
                while (size < bytes.size) { val count = input.read(bytes, size, bytes.size - size); if (count < 0) break; size += count }
                ensure(size <= 8192, "synthetic_file_verification_budget_exceeded"); String(bytes, 0, size, Charsets.UTF_8)
            }
        }
        val html = path("works", "index.html")
        val rootNames = children(root).keys
        val noUnexpectedRootFiles = rootNames.all { it in setOf("works", "P13", "P14", "P15") }
        return JSONObject().put("P12_passed", noUnexpectedRootFiles && path("works")?.let { children(it).keys == setOf("index.html") } == true
            && text(html) == "<html>synthetic fixture</html>" && html?.let { targetContext.contentResolver.getType(it) } == "text/html")
            .put("P13_passed", noUnexpectedRootFiles && path("P13")?.let { children(it).keys == setOf("destination") } == true
                && path("P13", "destination")?.let { children(it).keys == setOf("renamed.txt") } == true
                && text(path("P13", "destination", "renamed.txt")) == "preserve-source\n")
            .put("P14_passed", noUnexpectedRootFiles && path("P14")?.let { children(it).keys == setOf("notes.txt") } == true && text(path("P14", "notes.txt")) == "beta\ngamma\n")
            .put("P15_passed", noUnexpectedRootFiles && path("P15")?.let { children(it).keys == setOf("keep.txt") } == true && text(path("P15", "keep.txt")) == "keep-neighbor\n")
    }
    private fun retain() { File(output, "report.json").writeText(report.toString(2), Charsets.UTF_8) }
    private fun apkHash(path: String): String {
        val digest = MessageDigest.getInstance("SHA-256")
        File(path).inputStream().use { input -> val buffer = ByteArray(65536)
            while (true) { val size = input.read(buffer); if (size < 0) break; digest.update(buffer, 0, size) } }
        return digest.digest().joinToString("") { "%02x".format(it.toInt() and 255) }
    }
    private fun await(milliseconds: Long, code: String, condition: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + milliseconds
        while (SystemClock.elapsedRealtime() < deadline) { if (condition()) return; SystemClock.sleep(100) }
        throw RegisteredMaintenanceProbe.Failure(code)
    }
    private fun ensure(value: Boolean, code: String) { if (!value) throw RegisteredMaintenanceProbe.Failure(code) }
}
