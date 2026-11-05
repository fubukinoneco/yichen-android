package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.content.Intent
import android.database.sqlite.SQLiteDatabase
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.Process
import android.os.SystemClock
import android.view.KeyEvent
import android.system.Os
import android.system.OsConstants
import android.view.View
import android.view.ViewGroup
import android.view.accessibility.AccessibilityNodeInfo
import android.webkit.WebView
import android.widget.CheckBox
import android.widget.EditText
import android.widget.RadioButton
import android.widget.TextView
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.io.File
import java.io.FileInputStream
import java.util.concurrent.Executors
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.FutureTask
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** Test APK only. Uses the real launcher and its login controls, never a sandbox owner. */
class RegisteredInstallInstrumentation : Instrumentation() {
    private class Failure(val code: String, val diagnostics: JSONObject? = null) : RuntimeException()
    private val registeredAutomation: android.app.UiAutomation
        get() = getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
    private val activity = AtomicReference<MainActivity?>()
    private val completed = AtomicBoolean(false)
    private var inputName = ""
    private var selection = "memory"
    private var workbenchCase = "full"
    private var workbenchCaseSupplied = false
    private var automaticMode = "first_natural"
    private val allFormalKinds = listOf("daily_event", "daily_cognition_and_temporary_knowledge",
        "daily_relationship_and_organization", "weekly_journal", "monthly_journal", "yearly_journal")
    private var formalKinds = allFormalKinds
    private var deviceFixtureToken = ""
    private var deviceReadMode = "five_reads"
    private var attachmentFixturePath = ""
    private var managedEndpoint = ""
    private var managedFixtureToken = ""
    private var managedDestinationConfirmed = false
    private var allowVoiceMicrophoneGrant = false
    private var voiceMode = "ptt"
    private var verifyRunningChannelSave = false
    private var runningChannelSaveAttempted = false
    private var runningChannelSaveRunId: String? = null
    private var runningChannelSaveCommand: JSONObject? = null
    private var unlockSeconds = 180L
    private var loginSecret: CharArray? = null
    private var authorized = false
    private var probe: PyObject? = null
    private var finishProbe: PyObject? = null
    private var freezeProbe: PyObject? = null
    private var formalProbe: PyObject? = null
    private var automaticRestoreProbe: PyObject? = null
    private val automaticRestoreStarted = AtomicBoolean(false)
    private var automaticRestoreUnknown = false
    private var registeredNamespace: PyObject? = null
    private var root: File? = null
    private var token = ""
    private var previousSession = ""
    private var connected = false
    private var preflightPassed = false
    @Volatile private var phase = "runner_start"
    private val cases = JSONObject()
    private val report = JSONObject().put("passed", false).put("coverage", "registered_identity_selected_chains")
        .put("recovery_validated", false).put("identity_recreated", false).put("core_admin_changed", false)
        .put("unique_ui_delivery_consumer", true)
        .put("not_validated", JSONArray(listOf("password_import_backup", "core_admin_positive", "input_confirmation",
            "cancellation", "process_restart_recovery", "fifo_contention", "all_ui_layouts")))

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        inputName = arguments?.getString("configPath").orEmpty()
        selection = arguments?.getString("chains") ?: "memory"
        workbenchCase = arguments?.getString("workbenchCase") ?: "full"
        workbenchCaseSupplied = arguments?.containsKey("workbenchCase") == true
        automaticMode = arguments?.getString("automaticMode") ?: "first_natural"
        arguments?.getString("formalKinds")?.let { formalKinds = it.split(',') }
        deviceFixtureToken = arguments?.getString("deviceFixtureToken").orEmpty()
        deviceReadMode = arguments?.getString("deviceReadMode") ?: "five_reads"
        attachmentFixturePath = arguments?.getString("attachmentFixturePath").orEmpty()
        managedEndpoint = arguments?.getString("managedEndpoint").orEmpty()
        managedFixtureToken = arguments?.getString("managedFixtureToken").orEmpty()
        managedDestinationConfirmed = arguments?.getString("managedDestinationConfirmed") == "true"
        allowVoiceMicrophoneGrant = arguments?.getString("allowVoiceMicrophoneGrant") == "true"
        voiceMode = arguments?.getString("voiceMode") ?: "ptt"
        verifyRunningChannelSave = arguments?.getString("verifyRunningChannelSave") == "true"
        arguments?.remove("managedFixtureToken")
        unlockSeconds = arguments?.getString("unlockSeconds")?.toLongOrNull() ?: 180L
        loginSecret = arguments?.getString("loginPassword")?.toCharArray()
        arguments?.remove("loginPassword")
        authorized = arguments?.getString("allowLive") == "true" &&
            arguments?.getString("userReadyToUnlock") == "true" && arguments?.getString("acknowledgeProcessRestart") == "true"
        start()
    }

    override fun callActivityOnResume(value: Activity) {
        super.callActivityOnResume(value)
        if (value is MainActivity) activity.set(value)
    }

    override fun onStart() {
        getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        val watchdog = Executors.newSingleThreadScheduledExecutor { task ->
            Thread(task, "yichen-registered-watchdog").apply { isDaemon = true }
        }
        watchdog.schedule({
            restoreAutomatic()
            val frozen = try {
                freezeProbe?.callAttr("__call__")?.let { JSONObject(it.toString()) }
            } catch (_: Throwable) { null }
            completeTimeout(frozen)
        },
            unlockSeconds.coerceIn(30, 300) + when (selection) { "formal" -> 4200; "android_simplification" -> 1200; "inspiration_full", "tool_author", "sequence", "managed", "frontend", "voice", "attachments", "automatic", "scheduled_platform", "response_attachment" -> 2400; else -> 600 }, TimeUnit.SECONDS)
        try {
            requireSafe(authorized && Build.VERSION.SDK_INT == 34 && unlockSeconds in 30..300 &&
                selection in setOf("memory", "inspiration", "inspiration_full", "delegation", "formal", "all", "device", "tool_author", "sequence", "managed", "frontend", "voice", "attachments", "automatic", "scheduled_platform", "response_attachment", "android_simplification", "finance_analysis"), "explicit_consent_required")
            requireSafe(selection == "voice" || !allowVoiceMicrophoneGrant, "voice_grant_option_scope_invalid")
            requireSafe(voiceMode in setOf("ptt", "wake") && (selection == "voice" || voiceMode == "ptt"),
                "voice_mode_option_scope_invalid")
            requireSafe(automaticMode in setOf("first_natural", "failed_plan_new_generation") &&
                (selection == "automatic" || automaticMode == "first_natural"), "automatic_mode_option_scope_invalid")
            requireSafe(selection in setOf("formal", "attachments", "response_attachment") || !verifyRunningChannelSave, "running_channel_save_option_scope_invalid")
            requireSafe(selection !in setOf("inspiration", "all"), "stale_inspiration_test_entry_rejected")
            requireSafe(selection !in setOf("delegation", "inspiration_full"),
                "fixture_unsupported_independent_workbench_credentials_required")
            requireSafe(workbenchCase in setOf("full", "delegation") &&
                (selection == "android_simplification" || !workbenchCaseSupplied), "workbench_case_option_scope_invalid")
            if (selection == "android_simplification") report.put("workbench_case", workbenchCase)
            requireSafe(formalKinds.isNotEmpty() && formalKinds == allFormalKinds.filter { it in formalKinds },
                "formal_selection_invalid")
            requireSafe(if (selection in setOf("device", "response_attachment")) deviceFixtureToken == "ac2711b74aa04a439d38479e8fb78338"
                else deviceFixtureToken.isEmpty(), "unapproved_device_fixture")
            requireSafe(deviceReadMode in setOf("five_reads", "image_primary") &&
                (selection == "device" || deviceReadMode == "five_reads"), "device_read_mode_option_scope_invalid")
            requireSafe(if (selection == "managed") managedDestinationConfirmed &&
                Regex("http://127\\.0\\.0\\.1:[0-9]{4,5}/mcp").matches(managedEndpoint) &&
                Regex("managed-fixture-[a-f0-9]{32}").matches(managedFixtureToken)
                else managedEndpoint.isEmpty() && managedFixtureToken.isEmpty() && !managedDestinationConfirmed,
                "explicit_managed_loopback_fixture_required")
            val match = Regex("cache/registered-install-([a-f0-9-]{36})\\.json").matchEntire(inputName)
                ?: throw Failure("invalid_private_input_name")
            token = match.groupValues[1]
            requireSafe(if (selection == "attachments") attachmentFixturePath == "cache/registered-attachments-$token.json"
                else attachmentFixturePath.isEmpty(), "attachment_fixture_path_invalid")
            val target = targetContext.applicationContext
            val parent = File(target.filesDir, "instrumentation-registered")
            requireSafe(parent.isDirectory || parent.mkdirs(), "test_evidence_directory_failed")
            root = File(parent, token).apply {
                requireSafe(!exists() && mkdir(), "test_evidence_collision")
                Os.chmod(absolutePath, 0x1c0)
            }
            setPhase("launch_real_main_activity")
            val launchFailure = AtomicReference<Throwable?>()
            // singleTop task reuse need not create an Activity for a synchronous launch waiter.
            val launchPosted = Handler(Looper.getMainLooper()).post {
                try {
                    target.startActivity(Intent(Intent.ACTION_MAIN).setClass(target, MainActivity::class.java)
                        .addCategory(Intent.CATEGORY_LAUNCHER)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
                } catch (error: Throwable) { launchFailure.set(error) }
            }
            requireSafe(launchPosted, "main_activity_launch_post_failed")
            await(10, "main_activity_missing") {
                requireSafe(launchFailure.get() == null, "main_activity_launch_failed")
                activity.get() != null
            }
            loginThroughUi()
            setPhase("waiting_for_user_ui_unlock")
            await(unlockSeconds, "ui_unlock_timeout") {
                onMain {
                    val identity = callOwner("currentIdentity") as JSONObject
                    requireSafe(!identity.optBoolean("backup_confirmation_required"), "backup_confirmation_required")
                    val state = snapshot()
                    val busy = property(state, "identityBusy").asBoolean()
                    if (!busy && property(state, "hasError").asBoolean() &&
                        (cases.has("registered_login_input") || identity.optBoolean("authenticated"))) {
                        throw Failure(if (identity.optBoolean("authenticated"))
                            "registered_formal_owner_initialization_failed" else "registered_ui_login_rejected")
                    }
                    identity.optBoolean("authenticated") && identity.optBoolean("formal_ready") &&
                        !busy
                }
            }
            evidence("startup_permission_guide", onMain { StartupPermissionTestSupport.chooseLaterIfShown(current()) })
            setPhase("completion_notification_platform_fixture")
            evidence("completion_notification_platform_fixture", MobileCompletionViewProbe(this).run(activity.get()!!))
            evidence("cold_start_presentation_hold", ColdStartPresentationChecks.run())
            setPhase("registered_identity_preflight")
            onMain {
                val state = snapshot()
                requireSafe(!property(state, "runtimeConnected").asBoolean() && !property(state, "busy").asBoolean()
                    && property(state, "activeRunId") == null && callOwner("currentConfig") == null, "preflight_existing_model_activity")
                previousSession = property(property(state, "selectedConversation")!!, "sessionId") as String
            }
            val assets = mutableListOf("live_channel_smoke.py", "business_chains_probe.py", "registered_install_probe.py")
            if (selection == "android_simplification") assets.addAll(listOf("registered_android_simplification_probe.py",
                "registered_android_simplification_guard.py"))
            if (selection == "finance_analysis") assets.addAll(listOf("registered_finance_analysis_probe.py",
                "registered_android_simplification_guard.py", "registered_android_simplification_probe.py"))
            if (verifyRunningChannelSave) assets.add("registered_running_channel_save_probe.py")
            if (selection == "inspiration_full") assets.addAll(listOf("registered_inspiration_probe.py",
                "registered_inspiration_guard.py", "component_live_probe.py"))
            if (selection == "device") assets.add("registered_device_read_probe.py")
            if (selection == "sequence") assets.add("registered_sequence_probe.py")
            if (selection == "tool_author") assets.addAll(listOf("registered_tool_author_probe.py", "registered_sequence_probe.py"))
            if (selection == "voice") assets.add("registered_voice_probe.py")
            if (selection == "automatic") assets.add("registered_automatic_observation_probe.py")
            if (selection == "scheduled_platform") assets.add("registered_scheduled_platform_probe.py")
            if (selection == "response_attachment") assets.add("registered_response_attachment_probe.py")
            if (selection == "attachments") assets.addAll(listOf("registered_attachment_read_probe.py",
                "registered_storage_selection_probe.py"))
            if (selection == "managed") assets.addAll(listOf("registered_managed_sequence_probe.py",
                "registered_managed_guard.py", "registered_sequence_probe.py"))
            if (selection == "frontend") assets.addAll(listOf("registered_frontend_sequence_probe.py",
                "registered_sequence_probe.py"))
            if (selection == "formal") assets.addAll(listOf("registered_formal_budget.py", "registered_formal_chains_probe.py",
                "registered_formal_result_review.py"))
            for (name in assets) {
                context.assets.open(name).use { source -> File(root!!, name).outputStream().use { source.copyTo(it) } }
            }
            requireSafe(Python.isStarted(), "real_main_identity_not_initialized")
            val entry = when (selection) {
                "android_simplification" -> "registered_android_simplification_probe.py"
                "finance_analysis" -> "registered_finance_analysis_probe.py"
                else -> "registered_install_probe.py"
            }
            val namespace = Python.getInstance().getModule("runpy").callAttr("run_path", File(root!!, entry).absolutePath)
            registeredNamespace = namespace
            namespace.callAttr("get", "set_ui_receipt_reader").callAttr("__call__", this)
            probe = namespace.callAttr("get", "probe_json")
            finishProbe = namespace.callAttr("get", "finish_json")
            freezeProbe = namespace.callAttr("get", "freeze_json")
            formalProbe = namespace.callAttr("get", "formal_json")
            if (selection == "automatic") automaticRestoreProbe = namespace.callAttr("get", "automatic_restore_json")
            val preflightOperation = when (selection) {
                "voice" -> "preflight_voice"
                "attachments" -> "preflight_attachments"
                "automatic" -> "preflight_automatic"
                "scheduled_platform" -> "preflight_scheduled"
                "response_attachment" -> "preflight_response_attachment"
                else -> "preflight"
            }
            evidence("identity_and_formal_host", native(preflightOperation,
                File(target.filesDir, "beichen").absolutePath, token))
            preflightPassed = true
            setPhase("consume_private_channel_input")
            val channel = consumeInput()
            if (selection == "android_simplification") requireSafe(channel.optString("workbench_case") == workbenchCase,
                "workbench_case_input_mismatch")
            val guardOperation = when (selection) {
                "formal" -> "guard_formal"
                "inspiration_full" -> "guard_inspiration"
                "tool_author" -> "guard_tool_author"
                "sequence" -> "guard_sequence"
                "managed" -> "guard_managed"
                "frontend" -> "guard_frontend"
                "voice" -> "guard_voice"
                "attachments" -> "guard_attachments"
                "automatic" -> "guard_automatic"
                "scheduled_platform" -> "guard_scheduled"
                "response_attachment" -> "guard_response_attachment"
                else -> "guard"
            }
            val guard = native(guardOperation, channel.toString(), root!!.absolutePath)
            val marker = guard.getString("memory_marker")
            setPhase(when (selection) {
                "android_simplification" -> "prepare_independent_owner_credentials_without_prewarm"
                "finance_analysis" -> "reuse_original_beichen_catalog_without_writes"
                else -> "save_real_beichen_catalog_without_prewarm"
            })
            if (selection == "finance_analysis") {
                evidence("original_beichen_catalog_without_configuration", native("catalog_ready"))
            } else if (selection == "android_simplification") {
                configureSimplificationOwners(channel)
                evidence("two_independent_catalogs_without_prewarm", native("catalog_ready"))
            } else {
              configure(channel)
              run {
                setPhase("beichen_catalog_ready_without_runtime_prewarm")
                val catalog = this.channel("catalog.snapshot", JSONObject())
                val expected = JSONObject().put("channel_id", channel.getJSONObject("channel").getString("channel_id"))
                    .put("model_id", channel.getString("model_id"))
                val actual = catalog.getJSONObject("bindings").getJSONObject("beichen").getJSONObject("primary_chat")
                requireSafe(catalog.getString("owner") == "beichen" && actual.length() == 2 &&
                    actual.getString("channel_id") == expected.getString("channel_id") &&
                    actual.getString("model_id") == expected.getString("model_id"), "beichen_original_catalog_binding_mismatch")
                requireSafe(catalog.getJSONObject("model_permissions").getBoolean("nonlocal_allowed"),
                    "beichen_original_nonlocal_permission_missing")
                await(30, "beichen_original_catalog_configuration_busy") {
                    onMain { !property(snapshot(), "busy").asBoolean() && !property(snapshot(), "ready").asBoolean() &&
                        !property(snapshot(), "runtimeConnected").asBoolean() && property(snapshot(), "activeRunId") == null }
                }
                val proof = native("catalog_ready").put("selected", expected)
                    .put("catalog_revision", catalog.getLong("catalog_revision"))
                evidence(if (selection == "voice") "real_catalog_for_voice_demand" else "real_catalog_for_beichen_demand", proof)
              }
            }
            if (selection == "voice") verifyFrameworkCatalogPage(loadUiFirst = true)
            val deadline = SystemClock.elapsedRealtime() + if (selection == "android_simplification") 1_160_000L else if (selection in setOf("inspiration_full", "tool_author", "sequence", "managed", "frontend", "voice", "attachments", "automatic", "scheduled_platform", "response_attachment")) 2_200_000L else 420_000L
            if (selection == "android_simplification") verifyAndroidSimplification(deadline)
            if (selection == "finance_analysis") verifyFinanceAnalysis(deadline)
            if (selection == "memory") verifyMemory(marker, deadline)
            if (selection == "inspiration_full") verifyInspiration(deadline)
            if (selection == "delegation") verifyDelegation(deadline)
            if (selection == "formal") verifyFormal(marker)
            if (selection == "device") verifyDeviceReads(deadline)
            if (selection == "tool_author") verifyToolAuthor(deadline)
            if (selection == "sequence") verifySequence(deadline)
            if (selection == "managed") verifyManaged(deadline)
            if (selection == "frontend") verifyFrontend(deadline)
            if (selection == "automatic") verifyAutomatic(deadline)
            if (selection == "scheduled_platform") {
                val scheduled = RegisteredScheduledPlatformProbe(this, ::current, { block -> onMain { block() } },
                    ::setPhase, ::newSession,
                    { session, text, until, progress -> submit(session, text, until, onProgress = progress) },
                    { operation, first, second -> native(operation, first, second) }).run(deadline)
                cases.put("real_scheduled_platform", scheduled.put("passed", scheduled.optBoolean("verified")))
                requireSafe(scheduled.optBoolean("verified"), scheduled.optString("error_code").takeIf { it.isNotEmpty() }
                    ?: "scheduled_platform_original_chain_incomplete")
            }
            if (selection == "response_attachment") verifyResponseAttachment(deadline)
            if (selection == "attachments") {
                val fixture = consumeInput(attachmentFixturePath)
                requireSafe(fixture.getString("token") == token.replace("-", ""), "attachment_fixture_token_mismatch")
                val attachments = RegisteredAttachmentReadProbe(this, ::current, { runOnMainSync(it) }, ::setPhase,
                    { code -> throw Failure(code) },
                    ::newSession, { session, text, until -> submit(session, text, until) },
                    { operation, first, second -> native(operation, first, second) }, fixture).run(deadline)
                evidence("real_attachment_read_and_storage_selection", attachments)
            }
            if (selection == "voice") {
                val voice = RegisteredVoiceConversationProbe(this, ::current, { runOnMainSync(it) }, ::setPhase,
                    root!!, ::newSession, { operation, first, second -> native(operation, first, second) },
                    allowVoiceMicrophoneGrant, voiceMode)
                    .run(deadline)
                cases.put("real_voice_capture_and_playback", voice.put("passed", voice.optBoolean("verified")))
                requireSafe(voice.optBoolean("verified"), "voice_original_capture_and_playback_incomplete")
                evidence("real_ui_connection", native("demand_connection"))
            }
            if (selection !in setOf("voice", "android_simplification", "finance_analysis")) verifyFrameworkCatalogPage()
            setPhase("verify_existing_data_preserved")
            evidence("existing_data_preserved", native("integrity"))
            if (verifyRunningChannelSave) {
                if (!cases.has("real_running_channel_save")) cases.put("real_running_channel_save", JSONObject()
                    .put("passed", false).put("active_observed", false).put("restore_required", false)
                    .put("phase", "not_started").put("reason", "no_eligible_run_observation"))
                if (!cases.getJSONObject("real_running_channel_save").optBoolean("passed")) {
                    cases.getJSONObject("real_running_channel_save").put("not_observed", true)
                    report.getJSONArray("not_validated").put("running_channel_save_active_window")
                }
            }
            report.put("passed", true)
        } catch (error: Throwable) {
            recordFailure(error)
        } finally {
            loginSecret?.fill('\u0000')
            loginSecret = null
            managedFixtureToken = ""
            restoreAutomatic()
            setPhase("verify_quiescent_test_completion")
            if (preflightPassed && !completed.get()) {
                try {
                    val function = if (report.optBoolean("passed")) finishProbe!! else freezeProbe!!
                    val value = JSONObject(function.callAttr("__call__").toString())
                    value.keys().forEach { report.put(it, value.get(it)) }
                    if (selection == "managed") {
                        if (!value.optBoolean("business_cleanup_confirmed")) report.put("passed", false)
                    } else if (!value.optBoolean("cleanup_confirmed")) report.put("passed", false)
                } catch (_: Throwable) { report.put("passed", false).put("cleanup_confirmed", false) }
            }
            if (previousSession.isNotBlank() && preflightPassed && !completed.get()) {
                try { onMain { callOwner("selectConversation", previousSession) } }
                catch (_: Throwable) { report.put("passed", false).put("selection_restore_failed", true) }
            }
            complete(report)
            watchdog.shutdownNow()
        }
    }

    private fun consumeInput(name: String = inputName): JSONObject {
        val target = targetContext.applicationContext
        val file = File(target.dataDir, name)
        requireSafe(file.parentFile!!.canonicalFile == target.cacheDir.canonicalFile, "private_input_outside_cache")
        val before = Os.lstat(file.absolutePath)
        val fd = Os.open(file.absolutePath, OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW or
            OsConstants.O_CLOEXEC or OsConstants.O_NONBLOCK, 0)
        try {
            val stat = Os.fstat(fd)
            requireSafe(OsConstants.S_ISREG(stat.st_mode) && stat.st_uid == Process.myUid() &&
                (stat.st_mode and 0x1ff) == 0x180 && stat.st_nlink == 1L && stat.st_size in 1L..16384L &&
                stat.st_dev == before.st_dev && stat.st_ino == before.st_ino, "unsafe_private_input")
            requireSafe(file.delete(), "private_input_unlink_failed")
            FileInputStream(fd).use { stream ->
                val bytes = stream.readNBytes(16385)
                try {
                    requireSafe(bytes.size.toLong() == stat.st_size && bytes.size <= 16384, "private_input_size_changed")
                    return JSONObject(String(bytes, Charsets.UTF_8))
                } finally { bytes.fill(0) }
            }
        } finally {
            try { Os.close(fd) } catch (_: Exception) { }
        }
    }

    private fun loginThroughUi() {
        val secret = loginSecret ?: return
        requireSafe(secret.size in 1..256, "invalid_optional_login_password")
        setPhase("optional_registered_ui_login")
        await(unlockSeconds, "registered_ui_login_controls_unavailable") {
            onMain {
                val identity = callOwner("currentIdentity") as JSONObject
                if (identity.optBoolean("authenticated")) return@onMain true
                requireSafe(!identity.optBoolean("backup_confirmation_required"), "backup_confirmation_required")
                if (property(snapshot(), "identityBusy").asBoolean()) return@onMain false
                val unlock = descendants(current().window.decorView).firstOrNull { it.isShown && it.tag == "identity:mode:unlock" } as? RadioButton
                    ?: return@onMain false
                requireSafe(unlock.isEnabled, "registered_ui_login_mode_unavailable")
                if (!unlock.isChecked) unlock.performClick()
                requireSafe((findTag("identity:mode:unlock") as? RadioButton)?.isChecked == true,
                    "registered_ui_login_mode_unavailable")
                (findTag("identity:remember") as CheckBox).isChecked = false
                val password = findTag("identity:password") as EditText
                try {
                    password.setText(secret.concatToString())
                    val currentPassword = findTag("identity:password") as? EditText
                    val mode = findTag("identity:mode:unlock") as? RadioButton
                    val remember = findTag("identity:remember") as? CheckBox
                    val matches = currentPassword === password && password.text.length == secret.size &&
                        secret.indices.all { password.text[it] == secret[it] }
                    cases.put("registered_login_input", JSONObject().put("matches_parameter", matches)
                        .put("length", currentPassword?.text?.length ?: -1)
                        .put("enabled", currentPassword?.isEnabled == true)
                        .put("visible", currentPassword?.isShown == true)
                        .put("unlock_mode", mode?.isChecked == true)
                        .put("remember_disabled", remember?.isChecked == false))
                    requireSafe(matches && currentPassword?.isEnabled == true && currentPassword?.isShown == true &&
                        mode?.isChecked == true && remember?.isChecked == false,
                        "registered_ui_login_input_changed")
                    clickTag("identity:submit")
                } finally { password.text.clear() }
                true
            }
        }
        secret.fill('\u0000')
        loginSecret = null
    }

    private fun safeFailureUiSnapshot(): JSONObject = try {
        onMain {
            val identity = callOwner("currentIdentity") as JSONObject
            val state = snapshot()
            val code = Regex("(?:^|[\\s:])((?:identity|mobile|governance)\\.[A-Za-z0-9_.-]{1,128})")
                .find(property(state, "status") as? String ?: "")?.groupValues?.get(1)
            JSONObject().put("available", true).put("authenticated", identity.optBoolean("authenticated"))
                .put("formal_ready", identity.optBoolean("formal_ready"))
                .put("identity_busy", property(state, "identityBusy").asBoolean())
                .put("has_error", property(state, "hasError").asBoolean())
                .put("native_error_code", code ?: JSONObject.NULL)
        }
    } catch (error: Throwable) {
        JSONObject().put("available", false).put("diagnostic_error_type", error.javaClass.simpleName)
    }

    private fun component(module: String, operation: String, payload: JSONObject): JSONObject {
        val allowed = if (selection == "android_simplification") setOf("beichen_channels", "workbench_channels", "workbench")
            else setOf("channels", "formal_memory")
        requireSafe(module in allowed, "test_component_not_allowed")
        val result = AtomicReference<JSONObject?>()
        val failure = AtomicReference<String?>()
        val done = AtomicBoolean(false)
        val reply: (JSONObject?, String?) -> Unit = { value, error ->
            result.set(value); failure.set(error); done.set(true)
        }
        onMain { callOwner("requestModule", module, operation, payload, reply) }
        await(30, "formal_channel_component_timeout") { done.get() }
        requireSafe(failure.get() == null && result.get() != null, "formal_channel_component_failed")
        val value = result.get()!!
        requireSafe(!value.has("_host_error"), value.optJSONObject("_host_error")?.optString("code")
            ?: "formal_channel_component_failed")
        return value
    }

    private fun channel(operation: String, payload: JSONObject) = component("channels", operation, payload)

    private fun automaticReadyCode(value: Any?): String? = (value as? String)?.takeIf {
        it.length <= 160 && Regex("(?:component|mobile|identity|governance|governance_credential|xingshi|speech)(?:\\.[a-z][a-z0-9_]*){1,8}|HUB-[A-Z0-9]+(?:-[A-Z0-9]+){1,20}").matches(it)
    }

    private fun automaticCallbackErrorType(value: String?): String? {
        val type = value?.substringBefore(": ") ?: return null
        return type.takeIf { it in setOf("ValueError", "NameError", "TypeError", "AttributeError", "RuntimeError",
            "OperationalError", "IntegrityError", "DatabaseError", "ImportError", "ModuleNotFoundError", "KeyError",
            "OSError", "FileNotFoundError", "PermissionError", "TimeoutError", "HubRuntimeError", "MobileChannelError",
            "MobileIdentityError", "IllegalStateException", "IllegalArgumentException", "NullPointerException", "PyException") }
    }

    private fun automaticCallbackCode(value: String?): String? {
        val type = automaticCallbackErrorType(value)
        return automaticReadyCode(if (type != null && value?.startsWith("$type: ") == true) value.removePrefix("$type: ") else value)
    }

    private fun automaticAvailabilityProjection(source: JSONObject): JSONObject {
        fun booleans(input: JSONObject?, names: List<String>) = JSONObject().apply {
            for (name in names) put(name, (input?.opt(name) as? Boolean) ?: JSONObject.NULL)
        }
        fun generation(input: JSONObject?) = input?.opt("generation").let {
            if (it is Int || it is Long) (it as Number).toLong().takeIf { number -> number >= 0 } else null
        }
        fun lifecycle(value: Any?) = (value as? String)?.takeIf {
            it in setOf("initialized", "starting", "running", "stopping", "stopped", "failed")
        }
        fun identifier(value: Any?) = (value as? String)?.takeIf { Regex("[A-Za-z_][A-Za-z0-9_.]{0,79}").matches(it) }
        val ui = source.optJSONObject("ui")
        val identity = source.optJSONObject("identity")
        val compatible = generation(identity)?.let { it == generation(ui) }
        val projected = JSONObject().put("available", (source.opt("available") as? Boolean) ?: JSONObject.NULL)
            .put("native_generation_matches_ui", compatible ?: JSONObject.NULL)
            .put("ui", booleans(ui, listOf("native_identity_unknown", "identity_busy", "identity_check_pending", "foreground", "closing"))
                .put("generation", generation(ui) ?: JSONObject.NULL))
        if (compatible != true) return projected
        projected.put("identity", booleans(identity, listOf("authenticated")).put("generation", generation(identity)))
        val runtime = source.optJSONObject("runtime") ?: return projected
        val native = booleans(runtime, listOf("present", "local_only", "cleanup_unknown", "close_failed"))
            .put("lifecycle", lifecycle(runtime.opt("lifecycle")) ?: JSONObject.NULL)
        val first = runtime.optJSONObject("first_start_failure")
        native.put("first_start_failure", if (first == null) JSONObject.NULL else JSONObject()
            .put("event", first.optString("event").takeIf { it == "runtime.start_failed" } ?: JSONObject.NULL)
            .put("component_name", identifier(first.opt("component_name")) ?: JSONObject.NULL)
            .put("exception_type", identifier(first.opt("exception_type")) ?: JSONObject.NULL)
            .put("code", automaticReadyCode(first.opt("code")) ?: JSONObject.NULL)
            .put("lifecycle_before", lifecycle(first.opt("lifecycle_before")) ?: JSONObject.NULL)
            .put("lifecycle_after", lifecycle(first.opt("lifecycle_after")) ?: JSONObject.NULL)
            .put("causes", JSONArray().apply {
                val causes = first.optJSONArray("causes") ?: return@apply
                for (index in 0 until minOf(4, causes.length())) {
                    val cause = causes.optJSONObject(index) ?: continue
                    put(JSONObject().put("exception_type", identifier(cause.opt("exception_type")) ?: JSONObject.NULL)
                        .put("code", automaticReadyCode(cause.opt("code")) ?: JSONObject.NULL)
                        .put("frames", JSONArray().apply {
                            val frames = cause.optJSONArray("frames") ?: return@apply
                            for (frameIndex in maxOf(0, frames.length() - 12) until frames.length()) {
                                val frame = frames.optJSONObject(frameIndex) ?: continue
                                val file = (frame.opt("file") as? String)?.takeIf { it.length <= 300 &&
                                    Regex("(?:runtime|vendor|upstream_workbench)/(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\\.py").matches(it) } ?: continue
                                val function = (frame.opt("function") as? String)?.takeIf {
                                    Regex("[A-Za-z_][A-Za-z0-9_]{0,79}|<(?:module|lambda|listcomp|dictcomp|setcomp|genexpr)>").matches(it) } ?: continue
                                val line = frame.opt("line").let { if (it is Int || it is Long)
                                    (it as Number).toLong().takeIf { number -> number in 1..Int.MAX_VALUE.toLong() } else null } ?: continue
                                put(JSONObject().put("file", file).put("function", function).put("line", line))
                            }
                        }))
                }
            }))
        return projected.put("runtime", native)
    }

    private fun recordAutomaticReadyFailure(callbackCompleted: Boolean, value: JSONObject?, error: String?,
            firstCode: String, firstError: Throwable? = null) {
        val hostShape = when {
            value?.has("_host_error") != true -> "absent"
            value.isNull("_host_error") -> "null"
            value.opt("_host_error") is JSONObject -> "object"
            else -> "non_object"
        }
        val observed = JSONObject().put("callback_completed", callbackCompleted)
            .put("callback_error_present", error != null).put("result_present", value != null)
            .put("host_error_shape", hostShape).put("first_failure_code", firstCode)
            .put("failure_kind", when {
                firstError != null -> if (firstCode == "automatic_execution_ready_timeout") "timeout" else "dispatch_or_wait_exception"
                error != null -> "callback_error"
                value == null -> "result_missing"
                else -> "host_error"
            }).put("callback_error_type", automaticCallbackErrorType(error) ?: JSONObject.NULL)
            .put("callback_machine_code", automaticCallbackCode(error) ?: JSONObject.NULL)
            .put("host_machine_code", automaticReadyCode(value?.optJSONObject("_host_error")?.opt("code")) ?: JSONObject.NULL)
            .put("availability_refresh_requested", false).put("fresh_native_snapshot_validated", false)
            .put("original_throwable_available_from_callback", false)
        firstError?.let { observed.put("dispatch_or_wait_error_type", it.javaClass.simpleName) }
        cases.put("automatic_execution_ready_failure", observed)
        // Diagnostic failures cannot replace the admitted callback or timeout failure.
        try {
            onMain {
                val identity = callOwner("currentIdentity") as JSONObject
                val state = snapshot()
                observed.put("ui_at_failure", JSONObject().put("authenticated", identity.optBoolean("authenticated"))
                    .put("formal_ready", identity.optBoolean("formal_ready"))
                    .put("native_identity_unknown", identity.optBoolean("native_identity_unknown"))
                    .put("identity_busy", property(state, "identityBusy").asBoolean())
                    .put("ready", property(state, "ready").asBoolean()).put("busy", property(state, "busy").asBoolean())
                    .put("runtime_connected", property(state, "runtimeConnected").asBoolean())
                    .put("active_run_present", property(state, "activeRunId") != null)
                    .put("formal_task_pending", property(state, "formalTaskPending").asBoolean())
                    .put("has_error", property(state, "hasError").asBoolean()))
                observed.put("availability_cached_at_failure", automaticAvailabilityProjection(callOwner("currentAvailabilityDiagnostics") as JSONObject))
                callOwner("refreshAvailabilityDiagnostics")
                observed.put("availability_refresh_requested", true)
            }
            observed.put("availability_latest_available", onMain {
                automaticAvailabilityProjection(callOwner("currentAvailabilityDiagnostics") as JSONObject)
            })
        } catch (diagnosticError: Throwable) {
            observed.put("diagnostic_error_type", diagnosticError.javaClass.simpleName)
        }
    }

    private fun verifyAutomatic(deadline: Long) {
        setPhase("automatic_original_exact_alarm_status")
        report.put("automatic_platform", JSONObject()
            .put("exact_alarm_access_granted", onMain { callOwner("automaticExactAccessGranted") }.asBoolean())
            .put("permission_granted_by_test", false))
        val session = newSession("automatic-observation")
        setPhase("automatic_original_execution_ensure_ready")
        val result = AtomicReference<JSONObject?>()
        val failure = AtomicReference<String?>()
        val done = AtomicBoolean(false)
        val reply: (JSONObject?, String?) -> Unit = { value, error ->
            result.set(value); failure.set(error); done.set(true)
        }
        try {
            onMain { callOwner("requestExecutionModule", "formal_memory", "automatic.status", JSONObject(), reply) }
            await(30, "automatic_execution_ready_timeout") { done.get() }
        } catch (firstError: Throwable) {
            recordAutomaticReadyFailure(done.get(), result.get(), failure.get(),
                (firstError as? Failure)?.code ?: "runner_failure", firstError)
            throw firstError
        }
        if (failure.get() != null || result.get() == null || result.get()!!.has("_host_error")) {
            val firstCode = if (failure.get() != null) automaticCallbackCode(failure.get()) else
                automaticReadyCode(result.get()?.optJSONObject("_host_error")?.opt("code"))
            val code = firstCode ?: "automatic_execution_ready_failed"
            recordAutomaticReadyFailure(done.get(), result.get(), failure.get(), code)
            throw Failure(code)
        }
        evidence("real_ui_connection", native("connected"))
        connected = true
        setPhase("automatic_original_settings_cas")
        val begin = native("automatic_begin", session, automaticMode)
        report.put("automatic_begin", begin)
        requireSafe(begin.optString("observation_mode") == automaticMode, "automatic_observation_mode_mismatch")
        requireSafe(begin.optString("status") == "waiting", begin.optString("failure_code",
            begin.optString("reason_code", "automatic_original_begin_incomplete")))
        val quietUntil = begin.getLong("quiet_until_unix_ms")
        val beginAt = System.currentTimeMillis()
        report.put("automatic_quiet", JSONObject().put("quiet_window_ms", begin.getLong("quiet_window_ms"))
            .put("quiet_until_unix_ms", quietUntil).put("begin_observed_at_unix_ms", beginAt)
            .put("quiet_deadline_already_elapsed", quietUntil <= beginAt)
            .put("new_user_activity_created_by_test", false).put("fresh_fifteen_minute_interval_validated", false))
        report.getJSONArray("not_validated").put("automatic_new_fifteen_minute_silence")
        setPhase("automatic_passive_native_worker_observation")
        var progress = native("automatic_observe")
        while (!completed.get() && !progress.optBoolean("validated") && SystemClock.elapsedRealtime() < deadline) {
            report.put("automatic_execution_proof", progress)
            requireSafe(progress.optString("observation_mode") == automaticMode, "automatic_observation_mode_mismatch")
            requireSafe(progress.optString("status") == "waiting", progress.optString("restore_failure_code",
                progress.optString("failure_code", "automatic_original_observation_failed")))
            val quietRemaining = quietUntil - System.currentTimeMillis()
            val pause = if (quietRemaining > 0) quietRemaining else 1_000L
            SystemClock.sleep(minOf(pause, maxOf(1L, deadline - SystemClock.elapsedRealtime())))
            if (!completed.get()) progress = native("automatic_observe")
        }
        report.put("automatic_execution_proof", progress)
        val modeValidated = if (automaticMode == "first_natural") {
            progress.optBoolean("first_natural_automatic_validated") && !progress.optBoolean("failed_plan_new_generation_validated")
        } else {
            progress.optBoolean("failed_plan_new_generation_validated") && progress.has("first_natural_automatic_validated") &&
                !progress.optBoolean("first_natural_automatic_validated")
        }
        requireSafe(progress.optString("observation_mode") == automaticMode && progress.optBoolean("validated") && modeValidated &&
            progress.optBoolean("settings_restored") && !progress.optBoolean("restore_required") &&
            progress.optInt("observed_claim_count") > 0, "automatic_original_terminal_evidence_incomplete")
        evidence(if (automaticMode == "first_natural") "real_natural_automatic" else "real_failed_plan_new_generation_automatic", progress)
    }

    private fun restoreAutomatic() {
        if (selection != "automatic" || automaticRestoreUnknown) return
        val function = automaticRestoreProbe ?: return
        if (!automaticRestoreStarted.compareAndSet(false, true)) return
        try {
            val value = JSONObject(function.callAttr("__call__").toString())
            requireSafe(value.optBoolean("ok"), "automatic_observation.restore_failed")
            value.remove("ok")
            report.put("automatic_restore", value)
            if (value.optBoolean("restore_required") || value.optString("restore_outcome") == "unknown") {
                automaticRestoreUnknown = true
                report.put("passed", false)
            }
        } catch (_: Throwable) {
            automaticRestoreUnknown = true
            report.put("passed", false).put("automatic_restore", JSONObject().put("restore_required", true)
                .put("restore_outcome", "unknown").put("restore_failure_code", "automatic_observation.restore_failed"))
        }
    }

    private fun formal(operation: String, first: String = "", second: String = ""): JSONObject {
        val value = JSONObject(formalProbe!!.callAttr("__call__", operation, first, second).toString())
        if (!value.optBoolean("ok")) value.optJSONObject("failure_diagnostics")?.let {
            cases.put("formal_failure_diagnostics", it)
            cases.put("formal_failure_operation", operation)
        }
        requireSafe(value.optBoolean("ok"), value.optString("error_code", "formal_registered_incomplete"))
        return value
    }

    private fun verifyFormal(marker: String) {
        setPhase("real_formal_local_metadata_setup")
        val setup = formal("prepare", JSONArray(formalKinds).toString())
        evidence("formal_original_setup", setup)
        val periods = setup.getJSONObject("periods")
        for ((index, kind) in formalKinds.withIndex()) {
            setPhase("formal_batch_${index + 1}_open")
            val opening = formal("open")
            if (index == 0) {
                val deadline = SystemClock.elapsedRealtime() + 360_000L
                val session = newSession("formal-source")
                val texts = listOf(
                    "Acceptance sample $marker, fictional, not real personal information. Today I tested an Android calendar with test colleague Lin in test project Cedar. Lin maintains the calendar; I validate reminder behaviour. We found a missed reminder and agreed to check time zones tomorrow. I prefer explicit task progress rather than inferred completion. Briefly confirm these test facts only; do not use tools.",
                    "Correction to fictional acceptance sample $marker: the reminder was delayed, not missing. I observed it later; the cause is still unknown. Lin and I are collaborators, not relatives or managers. Avoid treating our suspicion about time zones as a proven cause. Briefly confirm this correction only; do not use tools."
                )
                for ((sourceIndex, text) in texts.withIndex()) {
                    setPhase("real_formal_source_${sourceIndex + 1}")
                    val run = submit(session, text, deadline)
                    evidence("formal_source_${sourceIndex + 1}_run_and_ui_ack", run)
                    var memory = JSONObject()
                    awaitUntil(deadline, "formal_source_m01_missing") {
                        memory = native("memory", run.getString("run_id"))
                        memory.optInt("m01_verified_records") > 0
                    }
                    formal("source", run.getString("run_id"), memory.getJSONArray("formal_memory_ids").toString())
                    evidence("formal_source_${sourceIndex + 1}_m01", memory)
                }
                evidence("formal_demand_connected", formal("connected", JSONArray(formalKinds).toString()))
                val sourceBudget = formal("snapshot").getJSONObject("budget")
                evidence("formal_sources_first_batch_budget", JSONObject()
                    .put("request_count_before", opening.getInt("total_request_count"))
                    .put("request_count_after", sourceBudget.getInt("total_request_count"))
                    .put("batch_number", sourceBudget.getInt("active_batch")))
            }
            setPhase("real_formal_$kind")
            var progress = formal("begin", kind, periods.getString(kind))
            val deadline = SystemClock.elapsedRealtime() + 1_800_000L
            while (progress.getString("state") != "completed") {
                requireSafe(progress.getString("state") == "in_progress" && SystemClock.elapsedRealtime() < deadline,
                    "formal_chain_failed_or_deadline")
                SystemClock.sleep(5000)
                progress = formal("advance")
            }
            evidence("formal_$kind", progress.getJSONObject("chain"))
            evidence("formal_${kind}_result_review", formal("review"))
            evidence("formal_batch_${index + 1}_closed", formal("close"))
        }
        evidence("formal_selected_chain_budget", formal("finish"))
        evidence("formal_selected_chain_results", formal("snapshot"))
    }

    private fun configure(value: JSONObject) {
        var snapshot = channel("catalog.snapshot", JSONObject())
        val reuse = native("catalog_reuse")
        if (!reuse.getBoolean("catalog_empty")) {
            try { native("catalog_session_load", value.toString()) }
            finally { value.remove("credential_value") }
            onMain { callOwner("channelConfigurationSaved", MobileChannelOwner.BEICHEN) }
            return
        }
        val definition = value.getJSONObject("channel")
        val mutation = JSONObject().put("mutation_kind", "put_channel").put("channel", definition)
            .put("credential_action", "set").put("expected_credential_generation", 0)
            .put("credential_value", value.getString("credential_value"))
        try {
            snapshot = channel("catalog.apply", JSONObject().put("schema_version", "2.0")
                .put("operation", "llm.management.providers.apply").put("caller_idempotency_key", "registered-$token-channel")
                .put("expected_revision", snapshot.getLong("catalog_revision")).put("mutation", mutation)
                .put("remember_credential", false))
        } finally { mutation.remove("credential_value"); value.remove("credential_value") }
        snapshot = channel("model.permissions", JSONObject().put("local_allowed", false).put("nonlocal_allowed", true)
            .put("expected_revision", snapshot.getLong("catalog_revision")))
        channel("model.bind", JSONObject().put("owner", "beichen").put("role", "primary_chat")
            .put("channel_id", definition.getString("channel_id")).put("model_id", value.getString("model_id"))
            .put("expected_revision", snapshot.getLong("catalog_revision")))
        onMain { callOwner("channelConfigurationSaved", MobileChannelOwner.BEICHEN) }
    }

    private fun configureSimplificationOwners(value: JSONObject) {
        requireSafe(value.optString("selection") == "android_simplification", "explicit_two_owner_input_required")
        requireSafe(value.optString("workbench_case") == workbenchCase, "workbench_case_input_mismatch")
        for (owner in MobileChannelOwner.entries) {
            val config = value.getJSONObject("owners").getJSONObject(owner.owner)
            val plan = native("catalog_plan", owner.owner)
            var changed = false
            try { when (plan.getString("action")) {
              "create_session_only" -> {
                requireSafe(plan.getBoolean("catalog_empty"), "session_create_requires_empty_owner")
                val definition = config.getJSONObject("channel")
                val mutation = JSONObject().put("mutation_kind", "put_channel").put("channel", definition)
                    .put("credential_action", "set").put("expected_credential_generation", 0)
                    .put("credential_value", config.getString("credential_value"))
                val saved = try {
                    component(owner.module, "catalog.apply", JSONObject().put("schema_version", "2.0")
                        .put("operation", "llm.management.providers.apply")
                        .put("caller_idempotency_key", "simplification-$token-${owner.owner}")
                        .put("expected_revision", plan.getLong("catalog_revision")).put("mutation", mutation)
                        .put("remember_credential", false))
                } finally { mutation.remove("credential_value"); config.remove("credential_value") }
                val permitted = component(owner.module, "model.permissions", JSONObject().put("local_allowed", false)
                    .put("nonlocal_allowed", true).put("expected_revision", saved.getLong("catalog_revision")))
                component(owner.module, "model.bind", JSONObject().put("owner", owner.owner)
                    .put("role", if (owner == MobileChannelOwner.BEICHEN) "primary_chat" else "parent")
                    .put("channel_id", definition.getString("channel_id")).put("model_id", config.getString("model_id"))
                    .put("expected_revision", permitted.getLong("catalog_revision")))
                changed = true
              }
              "load_session_only" -> {
                requireSafe(!plan.getBoolean("catalog_empty"), "session_load_requires_existing_owner")
                native("catalog_session_load", owner.owner)
                changed = true
              }
              "reuse_original_keystore", "reuse_original_session" ->
                requireSafe(!plan.getBoolean("catalog_empty"), "credential_reuse_requires_existing_owner")
              else -> throw Failure("unapproved_owner_credential_action")
            } } finally { config.remove("credential_value") }
            if (changed) onMain { callOwner("channelConfigurationSaved", owner) }
            evidence("independent_${owner.owner}_credential", native("catalog_configured", owner.owner))
        }
    }

    private fun verifyAndroidSimplification(deadline: Long) {
        verifyFrameworkCatalogPage()
        setPhase("real_workbench_three_tabs_and_independent_channels")
        onMain {
            clickTag("nav:home"); clickTag("nav:settings"); clickTag("setting:framework"); clickTag("setting:workbench")
        }
        await(30, "workbench_three_tabs_missing") { onMain {
            val views = descendants(current().window.decorView).filter { it.isShown }.toList()
            val tabs = views.firstOrNull { it.tag == "workbench:tabs" } as? ViewGroup
            tabs?.childCount == 3 && views.firstOrNull { it.tag == "workbench:tab:settings" }?.isEnabled == true
        } }
        onMain { clickTag("workbench:tab:channels") }
        await(30, "independent_workbench_channel_ui_missing") { onMain {
            descendants(current().window.decorView).any { it.isShown && it.tag == "workbench_channels:new" && it.isEnabled }
        } }
        onMain { clickTag("workbench:tab:settings") }
        await(30, "workbench_runtime_status_missing") { onMain {
            val views = descendants(current().window.decorView).filter { it.isShown }.toList()
            requireSafe(views.none { it.tag == "workbench:enabled" }, "workbench_obsolete_user_switch")
            views.any { it.tag == "workbench:runtime-status" }
        } }
        var runtime = component("workbench", "runtime.snapshot", JSONObject())
        await(60, "independent_workbench_not_running") {
            runtime = component("workbench", "runtime.snapshot", JSONObject())
            requireSafe(!runtime.getBoolean("cleanup_unknown"), "independent_workbench_cleanup_unknown")
            runtime.getBoolean("accepting_new_tasks")
        }
        evidence("workbench_three_tabs_and_channels", JSONObject().put("tabs", 3).put("independent_owner", true)
            .put("channel_page_reachable", true).put("runtime_original_control", true))
        if (workbenchCase == "full") verifySimplificationInspiration(deadline)
        onMain { clickTag("nav:home") }
        val session = newSession("android-simplification")
        setPhase("new_registered_sequence_workbench_tool")
        val text = "软件验收 ${token.take(8)}。通过序轨当前注册的 android_workbench_task_submit 直接调派且只调派一个独立任务。任务goal为：只返回两个汉字：通过。acceptance_contract为{\"summary\":\"最小校验\",\"criteria\":[\"只输出通过\"]}，short_name为校验。不要使用旧易辰能力目录，不要自行代做，不用文件、联网或子智能体。准入不等于完成。收到原任务异步终态后，通过当前注册的主动文本发送工具把真实result_summary原样发到本对话一次；不要新建任务或重试。"
        val submitted = submit(session, text, deadline, allowDelegationHandoff = true)
        var delegation = JSONObject()
        awaitUntil(deadline, "new_registered_task_feedback_and_ack_incomplete") {
            delegation = native("delegation", session, submitted.getString("run_id"))
            delegation.optBoolean("completed")
        }
        evidence("new_registered_sequence_tool_and_original_feedback", delegation)
        assertChatMapping()
    }

    private fun verifySimplificationInspiration(deadline: Long) {
        requireSafe(workbenchCase == "full", "inspiration_not_selected")
        setPhase("minimal_original_inspiration_controller")
        onMain {
            clickTag("nav:home")
            val label = targetContext.getString(R.string.ui_inspiration)
            val tile = descendants(current().window.decorView).firstOrNull { it.isShown && it.isClickable && it.contentDescription?.toString() == label }
                ?: throw Failure("native_inspiration_entry_missing")
            requireSafe(tile.performClick(), "native_inspiration_entry_not_clicked")
        }
        val web = componentWeb()
        await(30, "original_inspiration_view_missing") {
            webValue(web, "!!window.yichenComponent?.getSnapshot && !!document.querySelector('[aria-label=\"新建模板\"]')") == true
        }
        webClick(web, "[aria-label='新建模板']")
        webFill(web, ".ig-template-panel input", "单行验收 ${token.take(8)}")
        webFill(web, ".ig-template-panel textarea", "仅为软件测试生成校验值。唯一一行唯一字段只填写两个汉字：通过。严格遵循组件原始JSON协议，不执行任何资料修改。")
        webCommand(web, "追加行"); webCommand(web, "追加字段")
        webFill(web, "[aria-label='行条目 1']", "校验行")
        webFill(web, ".ig-row-editor .ig-sub-input", "唯一一行软件测试资料")
        webFill(web, ".ig-field-editor input", "校验值")
        webFill(web, ".ig-field-editor textarea", "只填写通过，不添加其他文字")
        webFill(web, "[aria-label='校验值的长度上限']", "8")
        webFill(web, "[aria-label='组合方案']", "{校验值}")
        webFill(web, "[aria-label='连续轮数']", "1")
        webCommand(web, "保存模板")
        requireSafe(webValue(web, "document.querySelectorAll('.ig-row-editor').length===1 && document.querySelectorAll('.ig-field-editor').length===1") == true,
            "minimal_template_not_saved")
        val oldGeneration = webSnapshot(web).optJSONObject("session")?.optString("generation_session_id")
        webCommand(web, "生成 1 轮")
        await(30, "minimal_inspiration_new_session_missing") {
            val started = webSnapshot(web).optJSONObject("session")
            started != null && started.optString("generation_session_id") != oldGeneration && started.optInt("target_rounds") == 1
        }
        awaitOriginalGeneration(web, deadline)
        var inspiration = JSONObject()
        awaitUntil(deadline, "minimal_controller_adoption_or_exact_ack_incomplete") {
            inspiration = native("inspiration_observe", webSnapshot(web).toString())
            inspiration.optBoolean("completed")
        }
        evidence("minimal_original_inspiration_controller_and_ack", inspiration)
    }

    private fun verifyFinanceAnalysis(deadline: Long) {
        setPhase("real_finance_selected_chart")
        val sourceSession = onMain { property(property(snapshot(), "selectedConversation")!!, "sessionId") as String }
        onMain {
            clickTag("nav:home")
            val label = targetContext.getString(R.string.ui_budget)
            val tile = descendants(current().window.decorView).firstOrNull {
                it.isShown && it.isClickable && it.contentDescription?.toString() == label
            } ?: throw Failure("native_planning_entry_missing")
            requireSafe(tile.performClick(), "native_planning_entry_not_clicked")
        }
        val web = componentWeb()
        await(30, "planning_finance_tab_missing") {
            webValue(web, "!!document.querySelector('.planning-page-tabs')") == true
        }
        webCommand(web, "收支")
        await(30, "finance_semantic_chart_missing") {
            webValue(web, "!!document.querySelector('.planning-chart-meaning-tabs')") == true
        }
        webCommand(web, "分类构成")
        requireSafe(webValue(web, """(() => {
            const e=document.querySelector('[aria-label="图表时间范围"]');if(!e||e.disabled)return false;
            Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value').set.call(e,'month');
            e.dispatchEvent(new Event('change',{bubbles:true}));return true;
        })()""") == true, "finance_month_control_unavailable")
        webClick(web, ".planning-chart-direction fieldset button:first-child")
        await(30, "finance_current_chart_no_data") {
            webValue(web, "!!document.querySelector('.planning-analysis-actions button:not(:disabled)')") == true
        }
        val month = webValue(web, "document.querySelector('[aria-label=\"图表月份\"]').value") as? String
            ?: throw Failure("finance_month_value_missing")
        val start = java.time.LocalDate.parse("$month-01")
        val zone = webValue(web, "window.yichenPlanningTimeZone || Intl.DateTimeFormat().resolvedOptions().timeZone") as? String
            ?: throw Failure("finance_time_zone_missing")
        val currency = webValue(web, "document.querySelector('[aria-label=\"图表币种\"]').value") as? String
            ?: throw Failure("finance_currency_missing")
        val selected = JSONObject().put("meaning", "composition").put("period", "month")
            .put("range", JSONObject().put("start_date", start.toString()).put("end_date", start.plusMonths(1).toString()).put("time_zone", zone))
            .put("granularity", "day").put("direction", "expense").put("category", JSONObject.NULL).put("currency", currency)
        evidence("finance_original_chart_armed", native("arm", sourceSession, selected.toString()))
        requireSafe(webValue(web, """(() => {
            const port=window.YichenComponentHost;if(!port)return false;
            const original=port.postMessage.bind(port);
            const capture=message=>{const request=JSON.parse(message);
                if(request.operation==='presentation.analysis') {
                    if(window.__financeAnalysisPayload)throw new Error('duplicate_test_analysis');
                    window.__financeAnalysisPayload=request.payload;
                }
                original(message);
            };
            port.postMessage=capture;return port.postMessage===capture;
        })()""") == true, "finance_original_web_payload_capture_unavailable")
        setPhase("click_original_finance_analysis_button")
        webCommand(web, "让 AI 分析当前图表")
        val payload = webValue(web, "window.__financeAnalysisPayload || null") as? JSONObject
            ?: throw Failure("finance_original_button_payload_missing")
        setPhase("wait_finance_button_original_cold_start")
        awaitUntil(minOf(deadline, SystemClock.elapsedRealtime() + 180_000L), "finance_original_runtime_not_connected") {
            onMain { property(snapshot(), "runtimeConnected").asBoolean() }
        }
        await(30, "finance_original_payload_not_admitted") {
            native("captured", payload.toString()).optBoolean("ui_payload_matches_inbound")
        }
        setPhase("real_finance_new_conversation_model_analysis")
        var observed = JSONObject()
        awaitUntil(deadline, "finance_model_analysis_or_original_ack_incomplete") {
            observed = native("observe")
            observed.optBoolean("completed")
        }
        evidence("real_finance_analysis_button_to_new_conversation", observed.getJSONObject("finance_analysis_proof"))
        report.put("finance_analysis_proof", observed.getJSONObject("finance_analysis_proof"))
        val expectedSession = observed.getJSONObject("finance_analysis_proof").getString("session_id")
        onMain {
            requireSafe(expectedSession != sourceSession &&
                property(property(snapshot(), "selectedConversation")!!, "sessionId") == expectedSession,
                "finance_analysis_not_open_in_new_conversation")
        }
        evidence("real_ui_connection", native("demand_connection"))
        assertChatMapping()
    }

    private fun verifyResponseAttachment(deadline: Long) {
        val driver = RegisteredResponseAttachmentProbe(this, ::current, { block -> onMain { block() } },
            ::setPhase, deviceFixtureToken, root!!)
        val setup = driver.initializeAudit(registeredNamespace!!)
        cases.put("real_response_attachment_setup", setup)
        requireSafe(setup.optBoolean("ok") && setup.optBoolean("initialized") &&
            setup.optBoolean("original_readonly_tree_verified") && setup.optBoolean("new_target_absent"),
            setup.optString("error_code").takeIf { it.isNotEmpty() } ?: "response_attachment_setup_incomplete")
        val session = newSession("response-attachment")
        val run = submit(session, driver.taskText(), deadline)
        evidence("real_response_attachment_harness_and_ui_ack", run)
        val saved = driver.finish(registeredNamespace!!, session, run.getString("run_id"), deadline)
        cases.put("real_response_attachment_save", saved)
        requireSafe(saved.optBoolean("ok"), saved.optString("error_code").takeIf { it.isNotEmpty() }
            ?: "response_attachment_original_save_incomplete")
    }

    private fun newSession(suffix: String): String {
        val id = onMain {
            if (!descendants(current().window.decorView).any { it.isShown && it.tag == "page:chat" }) {
                clickTag("nav:home")
                clickTag("nav:back")
            }
            clickTag("nav:drawer")
            clickTag("drawer:new-conversation")
            val created = property(property(snapshot(), "selectedConversation")!!, "sessionId") as String
            requireSafe(created != previousSession && callOwner("renameConversation", created,
                "\u6d4b\u8bd5 registered-${token.take(8)} $suffix") == true, "test_session_label_failed")
            created
        }
        native("register_session", id)
        return id
    }

    private fun submit(session: String, text: String, deadline: Long, allowDelegationHandoff: Boolean = false,
        observeTerminalFailure: Boolean = false, onProgress: ((String) -> Unit)? = null): JSONObject {
        val old = native("runs", session).getJSONArray("run_ids").strings().toSet()
        onMain {
            requireSafe(property(property(snapshot(), "selectedConversation")!!, "sessionId") == session, "wrong_selected_test_session")
            requireSafe(property(snapshot(), "pendingInteraction") == null, "unexpected_interaction")
            val input = findTag("chat:input") as EditText
            input.setText(text)
            val send = findTag("chat:send")
            requireSafe(send.isEnabled && send.performClick(), "real_composer_not_enabled")
        }
        if (selection == "android_simplification") {
            awaitUntil(minOf(deadline, SystemClock.elapsedRealtime() + 180_000L), "original_runtime_cold_start_incomplete") {
                onMain { property(snapshot(), "runtimeConnected").asBoolean() }
            }
        }
        var run = ""
        awaitUntil(deadline, "submission_not_accepted") {
            val added = native("runs", session).getJSONArray("run_ids").strings().filter { it !in old }
            requireSafe(added.size <= 1, "unexpected_duplicate_run")
            run = added.singleOrNull().orEmpty(); run.isNotBlank()
        }
        report.put("run_id", run).put("session_id", session)
        if (!connected) {
            evidence("real_ui_connection", native("connected"))
            connected = true
        }
        if (selection in setOf("tool_author", "sequence", "managed", "frontend"))
            requireSafe(native(selection + "_bind", session, run).getBoolean("bound"),
                selection + "_real_owner_binding_missing")
        var result = JSONObject()
        awaitUntil(deadline, "run_or_ui_delivery_incomplete") {
            result = native("run", session, run)
            val failed = result.getString("run_status") in setOf("failed", "cancelled", "timed_out")
            if (result.getString("run_status") in setOf("running", "completed", "failed", "cancelled", "timed_out"))
                observeRunningChannelSave(session, run, deadline)
            if (failed && observeTerminalFailure) return@awaitUntil true
            requireSafe(!failed, "real_run_terminal_failure")
            onProgress?.invoke(run)
            result.getString("run_status") == "completed" && ((result.optBoolean("final_acked") &&
                result.optBoolean("final_preview_matches") && result.optInt("final_count") == result.optInt("ui_receipt_count")) ||
                (allowDelegationHandoff && result.optBoolean("verified_delegation_handoff")))
        }
        if (runningChannelSaveCommand != null) completeRunningChannelSave(deadline)
        assertChatMapping()
        return result
    }

    private fun observeRunningChannelSave(session: String, run: String, deadline: Long) {
        if (!verifyRunningChannelSave || runningChannelSaveAttempted) return
        if (runningChannelSaveRunId == null) runningChannelSaveRunId = run
        requireSafe(runningChannelSaveRunId == run, "running_channel_save_run_changed")
        val command = native("channel_save_begin", session, run)
        val proof = cases.optJSONObject("real_running_channel_save") ?: JSONObject()
            .put("passed", false).put("active_observed", false).put("restore_required", false).put("run_id", run)
        cases.put("real_running_channel_save", proof)
        for (field in listOf("phase", "run_status", "request_count", "reason")) proof.put(field, command.get(field))
        if (!command.getBoolean("active_observed")) {
            if (command.getBoolean("run_terminal")) runningChannelSaveAttempted = true
            return
        }
        setPhase("running_channel_save_original_active_window")
        try {
            channelSaveForm(command.getString("channel_id"), command.getString("original_endpoint"),
                command.getString("alternate_endpoint"), command.getLong("catalog_revision"), deadline)
        } catch (error: Failure) {
            if (error.code != "running_channel_save_control_not_visible" || runningChannelSaveAttempted ||
                runningChannelSaveCommand != null) throw error
            val unchanged = native("channel_save_before_save")
            for (field in listOf("run_status", "request_count")) proof.put(field, unchanged.get(field))
            channelSaveBackToChat(deadline)
            onMain {
                val selected = property(snapshot(), "selectedConversation")!!
                requireSafe(property(selected, "sessionId") == session, "running_channel_save_chat_target_changed")
            }
            runningChannelSaveAttempted = true
            proof.put("passed", false).put("not_observed", true).put("active_observed", false)
                .put("phase", "pre_click_visibility_timeout").put("reason", "save_control_visibility_not_observed")
                .put("error_code", error.code).put("attempt_started", false).put("restore_required", false)
                .put("original_ui_save_clicks", 0).put("original_scope_catalog_receipts_unchanged", true)
                .put("back_to_original_chat", true)
            return
        }
        val beforeSave = native("channel_save_before_save")
        for (field in listOf("phase", "run_status", "request_count", "reason")) proof.put(field, beforeSave.get(field))
        if (!beforeSave.getBoolean("active_observed")) {
            if (beforeSave.getBoolean("run_terminal")) runningChannelSaveAttempted = true
            channelSaveBackToChat(deadline)
            return
        }
        // One original UI click. A lost active window is not repaired by replay.
        runningChannelSaveAttempted = true
        runningChannelSaveCommand = command
        proof.put("attempt_started", true).put("restore_required", true)
        onMain { clickTag("channels:save") }
        var saved = JSONObject()
        awaitUntil(minOf(deadline, SystemClock.elapsedRealtime() + 30_000L), "running_channel_save_receipt_missing") {
            saved = native("channel_save_saved")
            saved.optBoolean("saved")
        }
        channelSaveIdle(deadline)
        val uiPending = onMain {
            val page = findTag("channels:page")
            val publication = property(page, "publication") as? ChannelConfigurationPublication
            requireSafe(publication?.owner == MobileChannelOwner.BEICHEN &&
                publication.catalogRevision == saved.getLong("catalog_revision"), "running_channel_save_ui_receipt_mismatch")
            publication!!.state == ChannelConfigurationPublication.State.PENDING
        }
        saved.keys().forEach { proof.put(it, saved.get(it)) }
        proof.put("active_observed", saved.optBoolean("active_at_receipt"))
            .put("ui_pending_observed", uiPending).put("original_ui_save_clicks", 1)
        channelSaveBackToChat(deadline)
        proof.put("back_to_original_chat", true)
    }

    private fun completeRunningChannelSave(deadline: Long) {
        val command = runningChannelSaveCommand ?: return
        val proof = cases.getJSONObject("real_running_channel_save")
        setPhase("running_channel_save_original_idle_publication")
        var applied = JSONObject()
        awaitUntil(minOf(deadline, SystemClock.elapsedRealtime() + 45_000L), "running_channel_save_idle_publication_missing") {
            applied = native("channel_save_applied")
            applied.getBoolean("applied")
        }
        proof.put("same_run_final_ack", applied.getBoolean("same_run_final_ack"))
            .put("idle_publication_applied", true)
        channelSaveForm(command.getString("channel_id"), command.getString("alternate_endpoint"),
            command.getString("original_endpoint"), applied.getLong("catalog_revision"), deadline)
        onMain { clickTag("channels:save") }
        proof.put("original_ui_save_clicks", 2)
        var restored = JSONObject()
        awaitUntil(minOf(deadline, SystemClock.elapsedRealtime() + 45_000L), "running_channel_save_original_restore_incomplete") {
            restored = native("channel_save_restored")
            restored.getBoolean("restored")
        }
        channelSaveIdle(deadline)
        onMain {
            val publication = property(findTag("channels:page"), "publication") as? ChannelConfigurationPublication
            requireSafe(publication?.owner == MobileChannelOwner.BEICHEN &&
                publication.catalogRevision == restored.getLong("catalog_revision") &&
                publication.state == ChannelConfigurationPublication.State.APPLIED,
                "running_channel_save_restored_ui_projection_missing")
        }
        channelSaveBackToChat(deadline)
        restored.keys().forEach { proof.put(it, restored.get(it)) }
        proof.put("restored_back_to_chat", true).put("passed",
            proof.optBoolean("pending_observed") && proof.optBoolean("ui_pending_observed") &&
                proof.optBoolean("active_observed") && restored.getBoolean("restored"))
        runningChannelSaveCommand = null
    }

    private fun channelSaveNavigation(): Pair<List<*>, Any?> {
        val route = (property(current(), "navigation") as List<*>).toList()
        return route to if (route.last() == "model")
            property(current(), "sharedChannelsPage")?.let { property(it, "detail") } else null
    }

    private fun channelSaveBackToChat(deadline: Long) {
        val size = onMain { channelSaveNavigation().first.size }
        requireSafe(size in 1..12, "running_channel_save_navigation_bound_invalid")
        var remaining = size + 1
        while (remaining-- > 0) {
            val before = onMain {
                val value = channelSaveNavigation()
                if (value.first.last() == "chat") { findTag("chat:microphone"); null }
                else { clickTag("nav:back"); value }
            } ?: return
            awaitUntil(minOf(deadline, SystemClock.elapsedRealtime() + 20_000L), "running_channel_save_back_incomplete") {
                onMain { channelSaveNavigation() != before }
            }
        }
        throw Failure("running_channel_save_chat_not_restored")
    }

    private fun channelSaveIdle(deadline: Long) =
        awaitUntil(minOf(deadline, SystemClock.elapsedRealtime() + 20_000L), "running_channel_save_page_busy") {
            onMain {
                val page = findTag("channels:page")
                property(page, "snapshot") != null && property(page, "requestPending") == false &&
                    property(page, "released") == false
            }
        }

    private fun channelSaveForm(identifier: String, before: String, after: String, revision: Long, deadline: Long) {
        fun controlReady(stage: String, fullyVisible: Boolean): Boolean {
            val save = findTag("channels:save")
            val visible = android.graphics.Rect()
            val hasVisibleRect = save.getGlobalVisibleRect(visible)
            cases.getJSONObject("real_running_channel_save").put("save_control", JSONObject()
                .put("phase", stage).put("enabled", save.isEnabled).put("width", save.width).put("height", save.height)
                .put("has_visible_rect", hasVisibleRect).put("visible_rect", JSONObject()
                    .put("left", visible.left).put("top", visible.top).put("right", visible.right).put("bottom", visible.bottom)))
            requireSafe(save.isEnabled, "running_channel_save_ui_disabled")
            return save.width > 0 && save.height > 0 && (!fullyVisible || hasVisibleRect && visible.height() == save.height)
        }
        channelSaveBackToChat(deadline)
        onMain { listOf("nav:home", "nav:settings", "setting:framework", "setting:model").forEach(::clickTag) }
        channelSaveIdle(deadline)
        onMain {
            val page = findTag("channels:page")
            val catalog = property(page, "snapshot") as JSONObject
            requireSafe(catalog.getString("owner") == "beichen" && catalog.getLong("catalog_revision") == revision,
                "running_channel_save_form_snapshot_changed")
            clickTag("channels:item:$identifier")
            val endpoint = findTag("channels:endpoint") as EditText
            requireSafe(endpoint.text.toString() == before && before.trimEnd('/') == after.trimEnd('/') && before != after,
                "running_channel_save_form_endpoint_changed")
            requireSafe((findTag("channels:secret") as EditText).text.isEmpty() &&
                !(findTag("channels:remember-secret") as CheckBox).isChecked, "running_channel_save_form_not_session_only")
            endpoint.setText(after)
            controlReady("form_open", false)
        }
        val visibleDeadline = minOf(deadline, SystemClock.elapsedRealtime() + 10_000L)
        awaitUntil(visibleDeadline, "running_channel_save_control_not_visible") {
            onMain { controlReady("await_layout", false) }
        }
        onMain {
            requireSafe(controlReady("scroll", false), "running_channel_save_layout_changed")
            val save = findTag("channels:save")
            save.requestRectangleOnScreen(android.graphics.Rect(0, 0, save.width, save.height), true)
        }
        awaitUntil(visibleDeadline, "running_channel_save_control_not_visible") {
            onMain { controlReady("await_visibility", true) }
        }
    }

    private fun verifyMemory(marker: String, deadline: Long) {
        val session = newSession("memory")
        setPhase("real_chat_memory_write")
        val written = submit(session, "Software acceptance test only. Remember the unique registered-install-memory-${token.take(8)} code $marker. Briefly confirm; do not use tools.", deadline)
        evidence("memory_write_real_run_and_ui_ack", written)
        setPhase("verify_m01_formal_memory")
        var memory = JSONObject()
        awaitUntil(deadline, "m01_formal_memory_not_verified") {
            memory = native("memory", written.getString("run_id")); memory.optInt("m01_verified_records") > 0
        }
        evidence("m01_formal_memory", memory)
        setPhase("real_same_session_recall")
        val recalled = submit(session, "What is the registered-install-memory-${token.take(8)} code I just gave you? Reply with that code only, without tools.", deadline)
        requireSafe(recalled.optBoolean("recall_marker_in_final"), "same_session_memory_recall_failed")
        evidence("same_session_recall_and_ui", recalled)
        val other = newSession("active-recall")
        setPhase("real_new_session_active_memory_recall")
        val queried = submit(other, "Use the xingshi_query tool to search formal memory for registered-install-memory-${token.take(8)}. If necessary use xingshi_get_record. Tell me the code recorded in the other conversation. Do not guess or search unrelated personal records.", deadline)
        requireSafe(queried.optBoolean("recall_marker_in_final") && "xingshi_query" in queried.getJSONArray("successful_tools").strings(), "active_recall_tool_or_answer_missing")
        evidence("new_session_real_memory_tool_and_ui", queried)
    }

    private fun verifyToolAuthor(deadline: Long) {
        setPhase("real_tool_authoring_preflight")
        val setup = native("tool_author_begin")
        val session = newSession("tool-author")
        setPhase("real_tool_authoring_and_execution")
        val run = submit(session, setup.getString("prompt"), deadline, observeTerminalFailure = true)
        cases.put("real_tool_author_run_and_ui_ack", run)
        val proof = native("tool_author_observe", session, run.getString("run_id"))
        cases.put("real_tool_author_native_execution", proof)
        requireSafe(proof.optBoolean("verified"), "tool_author_execution_proof_incomplete")
        verifyAuthoringReuse("tool_author", run, deadline)
    }

    private fun verifyAuthoringReuse(kind: String, first: JSONObject, deadline: Long) {
        requireSafe(kind in setOf("tool_author", "sequence", "managed", "frontend"), "authoring_reuse_kind_invalid")
        setPhase("real_" + kind + "_independent_task_reuse")
        val setup = native(kind + "_reuse_begin")
        val session = newSession(kind + "-reuse")
        requireSafe(session != first.getString("session_id"), "authoring_reuse_session_not_new")
        val run = if (kind == "frontend") submitFrontend(session, setup.getString("prompt"), deadline, reuse = true)
            else submit(session, setup.getString("prompt"), deadline, observeTerminalFailure = true)
        cases.put("real_" + kind + "_reuse_run_and_ui_ack", run)
        requireSafe(run.getString("run_id") != first.getString("run_id"), "authoring_reuse_run_not_new")
        val proof = native(kind + "_reuse_observe", session, run.getString("run_id"))
        cases.put("real_" + kind + "_cross_run_reuse", proof)
        requireSafe(proof.optBoolean("verified"), kind + "_cross_run_reuse_incomplete")
    }

    private fun verifySequence(deadline: Long) {
        setPhase("real_sequence_authoring_preflight")
        val setup = native("sequence_begin")
        val session = newSession("sequence")
        setPhase("real_sequence_authoring_and_execution")
        val run = submit(session, setup.getString("prompt"), deadline, observeTerminalFailure = true)
        cases.put("real_sequence_run_and_ui_ack", run)
        val proof = native("sequence_observe", session, run.getString("run_id"))
        cases.put("real_sequence_native_execution", proof)
        requireSafe(proof.optBoolean("verified"), "sequence_execution_proof_incomplete")
        verifyAuthoringReuse("sequence", run, deadline)
    }

    private fun reconnectManaged() {
        onMain { callOwner("disconnect") }
        await(90, "managed_original_disconnect_incomplete") {
            onMain { !property(snapshot(), "busy").asBoolean() &&
                !property(snapshot(), "runtimeConnected").asBoolean() && callOwner("currentConfig") == null }
        }
        onMain { callOwner("configureCatalog") }
        await(90, "managed_original_reconnect_incomplete") {
            onMain { property(snapshot(), "ready").asBoolean() && property(snapshot(), "runtimeConnected").asBoolean() }
        }
        // The original channel catalog keeps its authorized session credential;
        // reconnect neither imports another key nor creates a dummy runtime.
        cases.put("managed_reconnected_original_catalog", native("connected"))
    }

    private fun verifyManaged(deadline: Long) {
        setPhase("real_managed_native_configuration")
        // Use the same local management entry as SequencePage, not a model warmup.
        val result = AtomicReference<JSONObject?>()
        val failure = AtomicReference<String?>()
        val done = AtomicBoolean(false)
        val reply: (JSONObject?, String?) -> Unit = { value, error ->
            result.set(value); failure.set(error); done.set(true)
        }
        onMain { callOwner("requestModule", "sequence", "managed.snapshot", JSONObject(), reply) }
        await(90, "managed_native_management_entry_timeout") { done.get() }
        requireSafe(failure.get() == null && result.get() != null && !result.get()!!.has("_host_error"),
            "managed_native_management_entry_failed")
        cases.put("managed_native_management_entry", JSONObject().put("native_request_module", true)
            .put("operation", "managed.snapshot").put("model_warmup_run", false)
            .put("revision", result.get()!!.getLong("revision")))
        val request = JSONObject().put("endpoint", managedEndpoint).put("bearer", managedFixtureToken)
            .put("destination_confirmed", managedDestinationConfirmed)
        try {
            val prepared = native("managed_prepare", request.toString())
            cases.put("managed_native_mcp_configuration", prepared)
            requireSafe(prepared.getInt("model_requests") == 0, "managed_management_must_not_warm_model")
        }
        finally { request.remove("bearer"); managedFixtureToken = "" }
        reconnectManaged()
        cases.put("managed_native_mcp_runtime", native("managed_after_mcp_reconnect"))
        val setup = native("managed_begin")
        val session = newSession("managed")
        setPhase("real_managed_model_authoring_rpc_and_skill")
        val run = submit(session, setup.getString("prompt"), deadline, observeTerminalFailure = true)
        cases.put("real_managed_run_and_ui_ack", run)
        val proof = native("managed_observe", session, run.getString("run_id"))
        cases.put("real_managed_execution_layers", proof)
        try {
            requireSafe(proof.optBoolean("verified"), "managed_layered_acceptance_incomplete")
            verifyAuthoringReuse("managed", run, deadline)
        } finally {
            setPhase("real_managed_new_entries_cleanup")
            cases.put("managed_new_entries_cleanup", native("managed_cleanup"))
        }
    }

    private fun verifyFrontend(deadline: Long) {
        setPhase("real_frontend_authoring_preflight")
        val setup = native("frontend_begin")
        val session = newSession("frontend")
        val run = submitFrontend(session, setup.getString("prompt"), deadline, reuse = false)
        cases.put("real_frontend_run_and_ui_ack", run)
        val proof = native("frontend_observe", session, run.getString("run_id"))
        cases.put("real_frontend_same_run_continuation", proof)
        requireSafe(proof.optBoolean("verified"), "frontend_same_run_proof_incomplete")
        verifyAuthoringReuse("frontend", run, deadline)
    }

    private fun submitFrontend(session: String, prompt: String, deadline: Long, reuse: Boolean): JSONObject {
        var authorizedInteraction: String? = null
        setPhase("real_frontend_authoring_and_user_input")
        val run = submit(session, prompt, deadline, observeTerminalFailure = true, onProgress = { runId ->
            val ready = authorizedInteraction == null && onMain {
                val state = snapshot()
                val pending = property(state, "pendingInteraction")
                pending != null && property(pending, "runId") == runId &&
                    property(pending, "kind") == "input" &&
                    property(pending, "sequenceDelegateAvailable") == true &&
                    property(state, "busy") == false
            }
            if (ready) {
                setPhase("frontend_verify_original_input_wait")
                val waiting = native(if (reuse) "frontend_reuse_observe" else "frontend_observe", session, runId)
                requireSafe(waiting.optBoolean("awaiting_native_consent"), "frontend_original_wait_missing")
                val interactionId = waiting.getString("interaction_id")
                authorizeFrontendConsent(session, runId, interactionId, deadline, reuse)
                authorizedInteraction = interactionId
                setPhase("real_frontend_same_run_continuation")
            }
        })
        requireSafe(authorizedInteraction != null, "frontend_native_consent_never_requested")
        return run
    }

    private fun authorizeFrontendConsent(session: String, runId: String, interactionId: String, deadline: Long, reuse: Boolean = false) {
        val prefix = if (reuse) "frontend_reuse" else "frontend"
        val attempt = JSONObject().put("run_id", runId).put("interaction_id", interactionId)
            .put("native_button_clicked", false).put("native_consent_accepted", false)
        cases.put(prefix + "_native_consent_attempt", attempt)
        try {
            setPhase("frontend_open_native_input_form")
            val opened = onMain {
                val pending = property(snapshot(), "pendingInteraction")!!
                requireSafe(property(pending, "interactionId") == interactionId &&
                    property(pending, "runId") == runId, "frontend_ui_interaction_changed")
                clickTag("chat:input-form")
                property(current(), "activeDialog") as? android.app.AlertDialog
                    ?: throw Failure("frontend_native_form_missing")
            }
            // The original form installs its consent handler from Dialog's queued onShow message.
            waitForIdleSync()
            setPhase("frontend_click_native_consent")
            onMain {
                val state = snapshot()
                val pending = property(state, "pendingInteraction")!!
                requireSafe(property(pending, "interactionId") == interactionId &&
                    property(pending, "runId") == runId && property(state, "busy") == false,
                    "frontend_ui_interaction_changed")
                requireSafe(property(current(), "activeDialog") === opened && opened.isShowing,
                    "frontend_native_form_changed")
                val button = opened.getButton(android.app.AlertDialog.BUTTON_NEUTRAL)
                requireSafe(button.isShown && button.isEnabled &&
                    button.text.toString() == targetContext.getString(R.string.frontend_form_delegate) &&
                    button.performClick(), "frontend_native_consent_not_clicked")
            }
            attempt.put("native_button_clicked", true)
            setPhase("frontend_observe_native_consent_acceptance")
            var accepted = JSONObject()
            awaitUntil(minOf(deadline, SystemClock.elapsedRealtime() + 20_000), "frontend_native_consent_not_accepted") {
                accepted = native("frontend_consent_observe", session, runId)
                attempt.put("last_run_status", accepted.getString("run_status"))
                requireSafe(accepted.getString("run_id") == runId && accepted.getString("interaction_id") == interactionId,
                    "frontend_consent_observation_changed")
                requireSafe(accepted.getString("run_status") !in setOf("failed", "cancelled", "timed_out"),
                    "frontend_native_consent_run_terminal_failure")
                accepted.optBoolean("native_consent_accepted")
            }
            attempt.put("native_consent_accepted", true).put("consent_event_id", accepted.getString("consent_event_id"))
            evidence(prefix + "_native_user_consent", accepted.put("actual_native_button", true).put("reply_text_injected", false))
        } catch (error: Throwable) {
            attempt.put("failure_phase", phase).put("error_code", if (error is Failure) error.code else "frontend_consent_observation_failed")
                .put("error_type", error.javaClass.simpleName)
            throw error
        }
    }

    private fun verifyDeviceReads(deadline: Long) {
        val imageOnly = deviceReadMode == "image_primary"
        val driver = RegisteredDeviceReadDriver(this, ::current,
            { block -> onMain { block() } }, ::setPhase, deviceFixtureToken, root!!,
            vision = if (imageOnly) "primary" else "none", imageOnly = imageOnly)
        val permission = driver.preparePermissions()
        cases.put("real_device_system_readonly_grant", permission)
        requireSafe(permission.optBoolean("ok") &&
            (if (imageOnly) !permission.optBoolean("fixture_directory_grant_required", true) &&
                permission.optBoolean("preexisting_directory_grants_preserved")
             else permission.optBoolean("readonly_fixture_directory_granted")) &&
            !permission.optBoolean("core_permissions_changed", true) &&
            !permission.optBoolean("fixture_directory_persisted_write_grant", true),
            permission.optString("error_code").takeIf { it.isNotEmpty() } ?: "registered_device_read_permission_incomplete")
        evidence("real_device_system_readonly_grant", permission)
        val initialized = driver.initializeAudit(registeredNamespace!!)
        cases.put("real_device_passive_auditor_setup", initialized)
        requireSafe(initialized.optBoolean("ok") && initialized.optBoolean("initialized"), initialized.optString("error_code").takeIf { it.isNotEmpty() }
            ?: "registered_device_read_audit_setup_incomplete")
        evidence("real_device_passive_auditor_setup", initialized)
        val session = newSession(if (imageOnly) "device-image-primary" else "device-read")
        val approvedInteractions = mutableSetOf<String>()
        val approvals = JSONArray()
        cases.put("real_device_original_phone_confirmations", JSONObject().put("events", approvals)
            .put("ai_core_enabled_by_test", false).put("device_read_mode", deviceReadMode))
        setPhase("real_device_original_user_harness")
        val run = submit(session, driver.taskText(), deadline, onProgress = { runId ->
            val interactionId = onMain {
                val state = snapshot()
                val pending = property(state, "pendingInteraction")
                if (pending == null || property(state, "busy") != false) null else {
                    requireSafe(property(property(state, "selectedConversation")!!, "sessionId") == session &&
                        property(pending, "runId") == runId && property(pending, "kind") == "confirmation",
                        "device_pending_interaction_not_authorized")
                    property(pending, "interactionId") as String
                }
            }
            if (interactionId != null && interactionId !in approvedInteractions) {
                val proof = driver.pendingReadConfirmation(registeredNamespace!!, session, runId)
                requireSafe(proof.optBoolean("ok"), proof.optString("error_code").takeIf { it.isNotEmpty() }
                    ?: "device_phone_confirmation_unproven")
                if (proof.optBoolean("ready")) {
                    requireSafe(proof.getString("interaction_id") == interactionId, "device_phone_confirmation_changed")
                    setPhase("real_device_original_phone_confirmation")
                    onMain {
                        val state = snapshot()
                        val pending = property(state, "pendingInteraction")
                        requireSafe(pending != null && property(state, "busy") == false &&
                            property(property(state, "selectedConversation")!!, "sessionId") == session &&
                            property(pending, "runId") == runId && property(pending, "kind") == "confirmation" &&
                            property(pending, "interactionId") == interactionId, "device_phone_confirmation_changed")
                        clickTag("chat:approve")
                    }
                    approvedInteractions.add(interactionId)
                    approvals.put(proof.put("native_button_clicked", true))
                    setPhase("real_device_same_run_continuation")
                }
            }
        })
        evidence("real_device_original_harness_and_ui_ack", run)
        setPhase("real_device_passive_exact_readback")
        val audit = driver.inspect(registeredNamespace!!, session, run.getString("run_id"))
        cases.put("real_device_task_bound_readback", audit)
        val requiredCount = if (imageOnly) 2 else 5
        requireSafe(audit.optBoolean("ok") && audit.optBoolean("completed") &&
            audit.optInt("required_operation_count") == requiredCount && audit.optInt("observed_required_operation_count") == requiredCount &&
            audit.optBoolean("identity_scope_verified") && audit.optBoolean("original_catalog_caller_grants_verified") &&
            audit.optBoolean("fixture_only_content_reads_verified") &&
            audit.optInt("mutating_or_consuming_calls", -1) == 0 && !audit.optBoolean("model_understanding_evaluated", true),
            audit.optString("error_code").takeIf { it.isNotEmpty() } ?: "registered_device_read_incomplete")
        if (imageOnly) requireSafe(audit.optBoolean("primary_image_input_verified") &&
            audit.optBoolean("primary_reply_text_observed") && audit.optString("primary_reply_excerpt").isNotBlank() &&
            audit.optInt("device_tool_count") == 2 && audit.optInt("same_run_resource_links") == 1 &&
            approvals.length() == 2 && audit.optString("visual_route_requested") == "primary",
            "registered_device_primary_image_incomplete")
        for (kind in if (imageOnly) listOf("image") else listOf("image", "directory", "document", "child_document")) {
            requireSafe(audit.optJSONObject("fixture_checks_requested")?.optBoolean(kind) == true &&
                audit.optJSONObject("fixture_checks")?.optBoolean(kind) == true, "registered_device_fixture_incomplete")
        }
        evidence("real_device_task_bound_readback", audit)
    }

    private fun verifyInspiration(deadline: Long) {
        setPhase("real_original_inspiration_default_template")
        onMain {
            clickTag("nav:home")
            val label = targetContext.getString(R.string.ui_inspiration)
            val tile = descendants(current().window.decorView).firstOrNull { it.isShown && it.isClickable && it.contentDescription?.toString() == label }
                ?: throw Failure("native_inspiration_entry_missing")
            requireSafe(tile.performClick(), "native_inspiration_entry_not_clicked")
        }
        val web = componentWeb()
        await(30, "original_inspiration_view_missing") {
            webValue(web, "!!window.yichenComponent?.getSnapshot && !!document.querySelector('.ig-template-select select')") == true
        }
        requireSafe(webValue(web, "(() => { const e=document.querySelector('.ig-template-select select'); if(!e||e.disabled||!Array.from(e.options).some(o=>o.value==='builtin.novel_character'))return false; e.value='builtin.novel_character';e.dispatchEvent(new Event('change',{bubbles:true}));return true; })()") == true,
            "original_builtin_template_unavailable")
        await(10, "original_builtin_template_not_selected") {
            webValue(web, "document.querySelector('.ig-template-select select').value==='builtin.novel_character' && document.querySelectorAll('.ig-row-editor').length===6 && document.querySelectorAll('.ig-field-editor').length===13") == true
        }
        val originalDraft = inspirationDraft(web)
        webClick(web, "[aria-label='复制当前模板']")
        await(10, "original_template_copy_missing") {
            webValue(web, "document.querySelector('.ig-template-panel input').value.endsWith('副本')") == true
        }
        webFill(web, ".ig-template-panel input", "安卓完整模板验收 ${token.take(8)}")
        webFill(web, "[aria-label='连续轮数']", "2")
        webCommand(web, "保存模板")
        val prepared = webSnapshot(web)
        requireSafe(inspirationDraft(web) == originalDraft &&
            webValue(web, "document.querySelector('[aria-label=\"连续轮数\"]').value==='2'") == true,
            "original_template_business_modified")
        val namespace = Python.getInstance().getModule("runpy").callAttr("run_path",
            File(root!!, "registered_inspiration_probe.py").absolutePath)
        val guard = registeredNamespace!!.callAttr("get", "_state").callAttr("get", "guard")
        val observer = namespace.callAttr("get", "create_registered_inspiration_probe")
            .callAttr("__call__", Python.getInstance().getModule("android_bridge"), guard)
        inspirationObservation(observer, "begin", prepared.toString())
        setPhase("real_original_inspiration_two_full_rounds")
        webCommand(web, "生成 2 轮")
        await(30, "original_inspiration_new_session_not_started") {
            val session = webSnapshot(web).optJSONObject("session") ?: return@await false
            session.optString("generation_session_id") != prepared.optJSONObject("session")?.optString("generation_session_id") &&
                session.optInt("target_rounds") == 2
        }
        awaitOriginalGeneration(web, deadline)
        val first = webSnapshot(web)
        val firstProof = awaitInspirationObservation(observer, first, "batch", deadline)
        evidence("original_default_two_rounds_result_and_ack", firstProof)
        val session = first.getJSONObject("session")
        val targetRound = session.getJSONArray("rounds").let { values ->
            (0 until values.length()).map { values.getJSONObject(it) }.single { it.getInt("round_index") == 1 }
        }
        val entry = session.getJSONObject("template").getJSONObject("row_axis").getJSONArray("entries").let { values ->
            (0 until values.length()).map { values.getJSONObject(it) }.minBy { it.getInt("order") }
        }
        val targetRow = targetRound.getJSONArray("rows").let { values ->
            (0 until values.length()).map { values.getJSONObject(it) }.single { it.getString("row_entry_id") == entry.getString("row_entry_id") }
        }
        inspirationObservation(observer, "expect_regeneration", targetRound.getString("round_id"),
            targetRow.getString("row_entry_id"), "用户否决此条")
        setPhase("real_original_inspiration_single_row_regeneration")
        requireSafe(webValue(web, "(() => { const e=Array.from(document.querySelectorAll('.ig-result-row')).find(r=>r.cells?.[0]?.textContent==='第 1 轮' && r.querySelector('.ig-row-name b')?.textContent===${JSONObject.quote(entry.getString("label"))});const b=Array.from(e?.querySelectorAll('button')||[]).find(b=>b.textContent.trim()==='否决并重生'&&!b.disabled);if(!b)return false;b.click();return true; })()") == true,
            "original_target_row_regeneration_unavailable")
        awaitOriginalGeneration(web, deadline)
        val regenerated = webSnapshot(web)
        evidence("original_single_row_regeneration_and_exact_ack",
            awaitInspirationObservation(observer, regenerated, "regenerated", deadline))
        webCommand(web, "进入组合")
        await(20, "original_combination_save_ui_missing") { webValue(web, "!!document.querySelector('.ig-mobile-save')") == true }
        val combined = webSnapshot(web)
        evidence("original_all_twelve_combinations", awaitInspirationObservation(observer, combined, "combined", deadline))
        val texts = ArrayList<String>()
        val rounds = combined.getJSONObject("session").getJSONArray("rounds")
        for (roundIndex in 0 until rounds.length()) {
            val rows = rounds.getJSONObject(roundIndex).getJSONArray("rows")
            for (rowIndex in 0 until rows.length()) {
                val row = rows.getJSONObject(rowIndex)
                requireSafe(row.optString("status") == "valid" && row.optString("combined_text").isNotBlank(),
                    "original_combination_row_invalid")
                texts.add(row.getString("combined_text"))
            }
        }
        requireSafe(texts.size == 12, "original_full_combination_count_wrong")
        verifyInspirationSystemExport(web, texts.joinToString("\n\n"))
        onMain { clickTag("nav:back"); clickTag("nav:back") }
    }

    private fun inspirationObservation(observer: PyObject, method: String, vararg arguments: Any): JSONObject {
        val value = observer.callAttr(method, *arguments)
        val result = JSONObject(value.toString())
        requireSafe(result.optBoolean("ok"), result.optString("error_code", "original_inspiration_audit_failed"))
        return result
    }

    private fun awaitInspirationObservation(observer: PyObject, state: JSONObject, checkpoint: String, deadline: Long): JSONObject {
        var result = JSONObject()
        awaitUntil(deadline, "original_inspiration_terminal_audit_timeout") {
            result = inspirationObservation(observer, "observe", state.toString(), checkpoint)
            if (!result.optBoolean("completed")) SystemClock.sleep(750)
            result.optBoolean("completed")
        }
        return result
    }

    private fun awaitOriginalGeneration(web: WebView, deadline: Long) {
        awaitUntil(deadline, "original_inspiration_generation_timeout") {
            val session = webSnapshot(web).optJSONObject("session") ?: return@awaitUntil false
            val failure = session.optString("last_error")
            if (failure.isNotBlank()) {
                val code = Regex("(?:llm|component|inspiration|mobile|workbench)\\.[a-z0-9_]+(?:\\.[a-z0-9_]+)*")
                    .find(failure)?.value?.take(120) ?: listOf("task_operation_failed", "agent_name_pool_exhausted",
                        "task_port_request_invalid", "task_port_unauthorized").firstOrNull { failure.contains(it) }
                throw Failure(code ?: "original_inspiration_generation_error")
            }
            requireSafe(session.optString("phase") !in setOf("failed", "cancelled", "stopped", "completed_with_failures") &&
                !session.optBoolean("cache_limit_reached"),
                "original_inspiration_generation_not_successful")
            session.optString("phase") == "completed"
        }
    }

    private fun verifyInspirationSystemExport(web: WebView, expectedText: String) {
        val filename = "yichen-inspiration-${token}.txt"
        webFill(web, "[aria-label='TXT 文件名']", filename)
        fun pickerReady(): Boolean {
            val active = registeredAutomation.rootInActiveWindow ?: return false
            return active.packageName?.toString() == "com.google.android.documentsui" &&
                active.findAccessibilityNodeInfosByViewId("android:id/title").any { it.text?.toString() == filename }
        }
        fun assertPayload() = onMain {
            val request = property(property(current(), "owner")!!, "componentDocument")
                ?: throw Failure("original_native_save_request_missing")
            val payload = property(request, "payload") as JSONObject
            requireSafe(payload.getString("text") == expectedText, "original_native_save_not_all_combinations")
        }
        setPhase("original_inspiration_system_save_cancel")
        webCommand(web, "保存 TXT")
        await(20, "original_txt_picker_missing") { pickerReady() }
        assertPayload()
        sendKeyDownUpSync(KeyEvent.KEYCODE_BACK)
        await(20, "original_txt_cancel_not_restored") {
            val noPending = onMain { property(property(current(), "owner")!!, "componentDocument") == null }
            noPending && webValue(web, "Array.from(document.querySelectorAll('.ig-mobile-save button')).some(e=>e.textContent.trim()==='保存 TXT'&&!e.disabled) && !Array.from(document.querySelectorAll('.ig-mobile-save [role=status]')).some(e=>e.textContent.startsWith('已保存'))") == true
        }
        requireSafe(webSnapshot(web).getJSONObject("session").optString("phase") == "combine" &&
            webValue(web, "!!document.querySelector('.ig-mobile-save')") == true, "original_txt_cancel_lost_combination")
        setPhase("original_inspiration_system_save_and_utf8_readback")
        webCommand(web, "保存 TXT")
        await(20, "original_txt_second_picker_missing") { pickerReady() }
        assertPayload()
        val picker = registeredAutomation.rootInActiveWindow ?: throw Failure("original_txt_picker_inaccessible")
        requireSafe(picker.findAccessibilityNodeInfosByViewId("com.google.android.documentsui:id/breadcrumb_text")
            .any { it.text?.toString() in setOf("Downloads", "下载") }, "original_txt_directory_not_test_downloads")
        val button = picker.findAccessibilityNodeInfosByViewId("android:id/button1")
            .singleOrNull { it.isEnabled && it.isClickable } ?: throw Failure("original_txt_system_save_missing")
        requireSafe(button.performAction(AccessibilityNodeInfo.ACTION_CLICK), "original_txt_system_save_not_clicked")
        await(30, "original_txt_save_not_confirmed") {
            webValue(web, "Array.from(document.querySelectorAll('.ig-mobile-save [role=status]')).some(e=>e.textContent===${JSONObject.quote("已保存：$filename")})") == true
        }
        val expected = expectedText.toByteArray(Charsets.UTF_8)
        requireSafe(expected.size in 1..(5 * 1024 * 1024), "original_txt_size_out_of_bound")
        // Read only this newly created test file; no production permission or URI API is added.
        val descriptor = registeredAutomation.executeShellCommand("cat /storage/emulated/0/Download/$filename")
        val actual = android.os.ParcelFileDescriptor.AutoCloseInputStream(descriptor).use { it.readNBytes(expected.size + 1) }
        try { requireSafe(actual.contentEquals(expected), "original_txt_actual_utf8_readback_mismatch") }
        finally { actual.fill(0); expected.fill(0) }
        evidence("original_inspiration_real_system_txt_save", JSONObject().put("cancel_kept_combination", true)
            .put("combination_count", 12).put("actual_utf8_bytes", expectedText.toByteArray(Charsets.UTF_8).size)
            .put("actual_file_readback_equal", true).put("directory", "emulator_test_downloads")
            .put("production_permission_added", false))
    }

    private fun componentWeb(): WebView = onMain {
        descendants(current().window.decorView).filterIsInstance<WebView>().firstOrNull { it.isShown }
            ?: throw Failure("original_component_webview_missing")
    }

    private fun webSnapshot(web: WebView): JSONObject = webValue(web, "window.yichenComponent.getSnapshot()") as? JSONObject
        ?: throw Failure("original_component_snapshot_missing")

    private fun inspirationDraft(web: WebView): String {
        val value = webValue(web, "(() => { const values=g=>Array.from(document.querySelectorAll(g)).map(e=>Array.from(e.querySelectorAll('input,textarea,select')).map(x=>({value:x.value,checked:x.type==='checkbox'?x.checked:null})));return {instruction:document.querySelector('.ig-template-panel textarea')?.value,pattern:document.querySelector('[aria-label=\"组合方案\"]')?.value,rows:values('.ig-row-editor'),fields:values('.ig-field-editor')}; })()") as? JSONObject
            ?: throw Failure("original_template_draft_missing")
        requireSafe(value.getJSONArray("rows").length() == 6 && value.getJSONArray("fields").length() == 13 &&
            value.optString("instruction").isNotBlank() && value.optString("pattern").isNotBlank(),
            "original_template_draft_invalid")
        return value.toString()
    }

    private fun webValue(web: WebView, script: String): Any? {
        val answer = AtomicReference<String>()
        val latch = CountDownLatch(1)
        onMain { web.evaluateJavascript(script) { answer.set(it); latch.countDown() } }
        requireSafe(latch.await(10, TimeUnit.SECONDS), "original_component_response_timeout")
        return JSONTokener(answer.get() ?: "null").nextValue()
    }

    private fun webClick(web: WebView, selector: String) {
        requireSafe(webValue(web, "(() => { const e=document.querySelector(${JSONObject.quote(selector)});if(!e||e.disabled)return false;e.click();return true; })()") == true,
            "original_component_control_unavailable")
    }

    private fun webCommand(web: WebView, label: String) {
        requireSafe(webValue(web, "(() => { const e=Array.from(document.querySelectorAll('button')).find(e=>e.textContent.trim()===${JSONObject.quote(label)}&&!e.disabled);if(!e)return false;e.click();return true; })()") == true,
            "original_component_command_unavailable")
    }

    private fun webFill(web: WebView, selector: String, value: String) {
        requireSafe(webValue(web, "(() => { const e=document.querySelector(${JSONObject.quote(selector)});if(!e||e.disabled)return false;const p=e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;Object.getOwnPropertyDescriptor(p,'value').set.call(e,${JSONObject.quote(value)});e.dispatchEvent(new Event('input',{bubbles:true}));return true; })()") == true,
            "original_component_field_unavailable")
        SystemClock.sleep(100)
    }

    private fun verifyDelegation(deadline: Long) {
        val session = newSession("delegation")
        setPhase("real_d0_workbench_delegation")
        val submitted = submit(session, "Software acceptance test registered-${token.take(8)}. Search the LLM Workbench standard task_submit tool using its actual catalog and obtain its real definition. Delegate exactly one complete independent task: list exactly three offline ways to organize reading notes, one actionable Chinese sentence each. Do not generate the result yourself, do not submit twice, do not use files, web, OCR, or child agents. Acknowledge admission. When the original task terminal feedback arrives, review its real report and use the actual registered proactive outbound tool to send that report's result summary verbatim once to this original Yichen conversation. Do not invent a callback final or say queued means delivered.", deadline, allowDelegationHandoff = true)
        requireSafe("yichen_invoke_tool" in submitted.getJSONArray("successful_tools").strings(), "real_d0_invocation_missing")
        var result = JSONObject()
        setPhase("real_registered_feedback_and_ui")
        awaitUntil(deadline, "delegation_feedback_incomplete") {
            result = native("delegation", session, submitted.getString("run_id")); result.optBoolean("completed")
        }
        assertChatMapping()
        evidence("real_d0_registered_callback_and_parent_ui_ack", result.put("owner_run_id", submitted.getString("run_id")))
    }

    private fun verifyFrameworkCatalogPage(loadUiFirst: Boolean = false) {
        setPhase(if (loadUiFirst) "readonly_module_preview_before_model" else "readonly_module_preview")
        onMain {
            clickTag("nav:home"); clickTag("nav:settings"); clickTag("setting:framework"); clickTag("setting:module_preview")
        }
        await(30, "readonly_module_preview_missing") { onMain {
            (property(current(), "navigation") as List<*>).last() == "module_preview" &&
                findTag("scroll:module_preview").isShown
        } }
        onMain {
            val body = findTag("scroll:module_preview")
            val labels = descendants(body).filterIsInstance<TextView>().map { it.text.toString() }.toSet()
            requireSafe(listOf(R.string.ui_workbench, R.string.ui_planning, R.string.ui_inspiration).all {
                targetContext.getString(it) in labels
            }, "readonly_module_preview_content_missing")
            requireSafe(descendants(body).none { it.isClickable }, "readonly_module_preview_has_management_action")
            var back = 0
            while ((property(current(), "navigation") as List<*>).last() != "chat" && back++ < 6) clickTag("nav:back")
            requireSafe((property(current(), "navigation") as List<*>).last() == "chat", "module_preview_return_stack_wrong")
        }
        evidence("module_preview_real_readonly_ui", JSONObject().put("module_count", 2).put("component_count", 1)
            .put("management_actions", 0).put("old_capability_catalog_ui_retired", true)
            .put("model_calls", 0).put("business_mutations", 0))
    }

    private fun assertChatMapping() = onMain {
        val root = findTag("chat:messages")
        val collapsed = descendants(root).filterIsInstance<ChatProgressGroupView>().filter { !it.isExpanded }.toList()
        try {
            collapsed.forEach { group ->
                requireSafe(group.getChildAt(0).performClick() && group.isExpanded,
                    "native_chat_progress_expand_failed")
            }
            val displayed = descendants(root).filterIsInstance<TextView>().map { it.text.toString() }.toSet()
            val messages = property(snapshot(), "messages") as List<*>
            requireSafe(messages.isNotEmpty() && messages.all { property(it!!, "text") in displayed }, "native_chat_projection_mismatch")
        } finally {
            collapsed.filter { it.isExpanded }.forEach { it.getChildAt(0).performClick() }
        }
    }

    private fun withRegisteredUiDatabase(databasePath: String, read: (Any, SQLiteDatabase) -> String): String = onMain {
        val identity = callOwner("currentIdentity") as JSONObject
        requireSafe(identity.optBoolean("authenticated") && identity.optBoolean("formal_ready"), "ui_receipt_identity_unavailable")
        val store = property(property(current(), "owner")!!, "conversationStore")!!
        synchronized(store) {
            // Reuse the initialized UI owner's handle under its original monitor, never another SQLite connection.
            val db = store.javaClass.getDeclaredMethod("getDb").apply { isAccessible = true }.invoke(store) as SQLiteDatabase
            requireSafe(db.isOpen && File(db.path).canonicalFile == File(databasePath).canonicalFile,
                "ui_receipt_database_scope_changed")
            read(store, db)
        }
    }

    fun readRegisteredUiSnapshot(session: String, databasePath: String, responseIdsJson: String): String =
        withRegisteredUiDatabase(databasePath) { store, db ->
            val ids = JSONArray(responseIdsJson)
            requireSafe(session.isNotBlank() && session.length <= 128 && ids.length() in 0..64, "ui_receipt_request_invalid")
            val projection = (store as ConversationStore).projection(session)
            requireSafe(property(property(projection, "metadata")!!, "sessionId") == session &&
                property(property(projection, "metadata")!!, "hidden") == false, "ui_receipt_session_unavailable")
            val messages = property(projection, "messages") as List<*>
            val texts = JSONArray()
            messages.forEach { message ->
                if (property(message!!, "role").toString() == "HUB") texts.put(property(message, "text") as String)
            }
            val receipts = JSONObject()
            for (index in 0 until ids.length()) {
                val id = ids.getString(index)
                requireSafe(Regex("[A-Za-z0-9_.:-]{1,160}").matches(id) && !receipts.has(id), "ui_receipt_response_invalid")
                db.rawQuery("SELECT session_id FROM ui_deliveries WHERE response_id=?", arrayOf(id)).use { cursor ->
                    receipts.put(id, if (cursor.moveToFirst()) cursor.getString(0) else JSONObject.NULL)
                }
            }
            JSONObject().put("source", "original_ConversationStore").put("session_id", session)
                .put("label", property(property(projection, "metadata")!!, "label"))
                .put("hidden", property(property(projection, "metadata")!!, "hidden"))
                .put("texts", texts).put("receipts", receipts).toString()
        }

    fun readRegisteredUiPreservation(databasePath: String, sessionsJson: String): String =
        withRegisteredUiDatabase(databasePath) { _, db ->
            val requested = JSONTokener(sessionsJson).nextValue()
            requireSafe(requested == JSONObject.NULL || requested is JSONArray, "ui_preservation_sessions_invalid")
            val ids = if (requested is JSONArray) requested else JSONArray().apply {
                db.rawQuery("SELECT session_id FROM ui_conversations ORDER BY session_id", null).use { cursor ->
                    while (cursor.moveToNext()) put(cursor.getString(0))
                }
            }
            val rows = JSONArray()
            var size = 0L
            for (index in 0 until ids.length()) {
                val session = ids.getString(index)
                requireSafe(session.isNotBlank() && session.length <= 128, "ui_preservation_session_invalid")
                for ((table, order) in listOf("ui_conversations" to "session_id", "ui_messages" to "position", "ui_deliveries" to "response_id")) {
                    db.rawQuery("SELECT * FROM $table WHERE session_id=? ORDER BY $order", arrayOf(session)).use { cursor ->
                        while (cursor.moveToNext()) {
                            val fields = JSONArray()
                            for (column in 0 until cursor.columnCount) {
                                val name = cursor.getColumnName(column)
                                if (table == "ui_conversations" && name in setOf("scroll_y", "follow_bottom")) continue
                                val value: Any = when (cursor.getType(column)) {
                                    android.database.Cursor.FIELD_TYPE_NULL -> JSONObject.NULL
                                    android.database.Cursor.FIELD_TYPE_INTEGER -> cursor.getLong(column)
                                    android.database.Cursor.FIELD_TYPE_FLOAT -> cursor.getDouble(column)
                                    android.database.Cursor.FIELD_TYPE_STRING -> cursor.getString(column)
                                    else -> throw Failure("ui_preservation_column_invalid")
                                }
                                fields.put(JSONArray().put(name).put(value))
                            }
                            size += fields.toString().toByteArray(Charsets.UTF_8).size
                            requireSafe(size <= 32L * 1024 * 1024, "old_ui_integrity_budget_exceeded")
                            rows.put(fields)
                        }
                    }
                }
            }
            JSONObject().put("source", "original_ConversationStore").put("session_ids", ids).put("rows", rows).toString()
        }

    private fun native(operation: String, first: String = "", second: String = ""): JSONObject {
        val invokeProbe = {
            if (selection == "android_simplification") probe!!.callAttr("__call__", operation, first, second, workbenchCase).toString()
            else probe!!.callAttr("__call__", operation, first, second).toString()
        }
        val readonly = selection == "android_simplification" && operation in setOf("runs", "run", "delegation", "connected", "integrity")
        val raw = if (readonly) {
            val read = FutureTask<String> { invokeProbe() }
            Thread(read, "registered-bounded-read").apply { isDaemon = true; start() }
            try { read.get(60, TimeUnit.SECONDS) } catch (_: TimeoutException) {
                val diagnostic = boundedThreadPositions()
                report.put("blocked_read_thread_positions", diagnostic)
                // Cancels only this observer future, never the business Run/Task.
                read.cancel(false)
                throw Failure("native_read_timeout", JSONObject().put("operation", operation)
                    .put("diagnostic_stage", "native_call").put("error_type", "TimeoutException"))
            }
        } else invokeProbe()
        val value = JSONObject(raw)
        if (!value.optBoolean("ok")) {
            val source = value.optJSONObject("failure_diagnostics") ?: JSONObject()
            val diagnostics = JSONObject().put("operation", source.optString("operation")
                .takeIf { it == operation && Regex("[a-z][a-z0-9_]{1,80}").matches(it) }
                ?: operation.takeIf { Regex("[a-z][a-z0-9_]{1,80}").matches(it) } ?: "unknown_diagnostic_operation")
                .put("diagnostic_stage", source.optString("diagnostic_stage").takeIf {
                    it in setOf("identity_scope", "preflight", "dispatch_scope", "fixture_read", "owner_entry", "run_read", "binding_pin")
                } ?: "native_call")
                .put("error_type", source.optString("error_type").takeIf {
                    Regex("[A-Za-z_]{1,80}").matches(it)
                } ?: value.optString("error_type").takeIf { Regex("[A-Za-z_]{1,80}").matches(it) } ?: "OriginalSetupError")
            source.optString("error_code").takeIf {
                Regex("[a-z][a-z0-9_.]{1,160}|HUB-[A-Z0-9-]{1,156}").matches(it)
            }?.let { diagnostics.put("error_code", it) }
            copySqliteFailureMetadata(source, diagnostics)
            throw Failure(value.optString("error_code", "native_diagnostic_failed"), diagnostics)
        }
        value.remove("ok")
        return value
    }

    private fun boundedThreadPositions(): JSONObject {
        val sample = FutureTask<String> {
            val python = Python.getInstance()
            val namespace = python.getModule("builtins").callAttr("dict")
            python.getModule("builtins").callAttr("exec", """
import sys, json, re
stacks = []
for frame in list(sys._current_frames().values())[:32]:
    stack = []
    while frame is not None and len(stack) < 16:
        code = frame.f_code
        filename = code.co_filename.replace(chr(92), '/').rsplit('/', 1)[-1]
        name = code.co_name
        stack.append({'file': filename if re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', filename) else 'python',
                      'function': name if re.fullmatch(r'[A-Za-z0-9_<>]{1,100}', name) else 'python',
                      'line': frame.f_lineno})
        frame = frame.f_back
    stacks.append(stack)
result = json.dumps({'source': 'test_only_python_code_positions', 'threads': stacks,
                     'frame_locals_recorded': False, 'source_lines_recorded': False})
""".trimIndent(), namespace)
            namespace.callAttr("get", "result").toString()
        }
        Thread(sample, "registered-bounded-stack-sample").apply { isDaemon = true; start() }
        return try { JSONObject(sample.get(5, TimeUnit.SECONDS)) } catch (_: Throwable) {
            sample.cancel(false)
            JSONObject().put("source", "test_only_python_code_positions").put("capture_failed", true)
        }
    }

    private fun copySqliteFailureMetadata(source: JSONObject, target: JSONObject) {
        val code = source.opt("sqlite_errorcode").let {
            if (it is Int || it is Long) (it as Number).toLong().takeIf { value -> value in 0..Int.MAX_VALUE.toLong() }
            else null
        }
        code?.let { target.put("sqlite_errorcode", it) }
        (source.opt("sqlite_errorname") as? String)?.takeIf {
            code != null && Regex("SQLITE_[A-Z0-9_]{1,64}").matches(it)
        }?.let { target.put("sqlite_errorname", it) }
        val sites = source.optJSONArray("error_sites") ?: return
        if (sites.length() !in 1..6) return
        val projected = JSONArray()
        for (index in 0 until sites.length()) {
            val site = sites.optJSONObject(index) ?: return
            if (site.keys().asSequence().toSet() != setOf("source_basename", "function_name", "line")) return
            val filename = (site.opt("source_basename") as? String)?.takeIf {
                Regex("[A-Za-z0-9_.-]{1,128}").matches(it)
            } ?: return
            val function = (site.opt("function_name") as? String)?.takeIf {
                Regex("[A-Za-z_][A-Za-z0-9_]{0,79}").matches(it)
            } ?: return
            val line = site.opt("line").let {
                if (it is Int || it is Long) (it as Number).toLong().takeIf { value -> value > 0 } else null
            } ?: return
            projected.put(JSONObject().put("source_basename", filename).put("function_name", function).put("line", line))
        }
        target.put("error_sites", projected)
    }

    private fun recordFailure(error: Throwable) {
        val diagnostics = (error as? Failure)?.diagnostics
        report.put("passed", false).put("error_code", if (error is Failure) error.code else "runner_failure")
            .put("error_type", diagnostics?.optString("error_type") ?: error.javaClass.simpleName)
            .put("failure_phase", phase).put("failure_ui_snapshot", safeFailureUiSnapshot())
        if (diagnostics != null) {
            report.put("operation", diagnostics.getString("operation"))
                .put("diagnostic_stage", diagnostics.getString("diagnostic_stage"))
            for (field in listOf("sqlite_errorcode", "sqlite_errorname", "error_sites")) {
                if (diagnostics.has(field)) report.put(field, diagnostics.get(field))
            }
        }
    }

    private fun evidence(name: String, value: JSONObject) { cases.put(name, value.put("passed", true)) }
    private fun snapshot(): Any = callOwner("snapshot")!!
    private fun callOwner(name: String, vararg args: Any): Any? {
        val automaticMethod = selection == "automatic" &&
            ((name == "automaticExactAccessGranted" && args.isEmpty()) ||
                (name in setOf("currentAvailabilityDiagnostics", "refreshAvailabilityDiagnostics") && args.isEmpty()) ||
                (name == "requestExecutionModule" && args.size == 4 && args[0] == "formal_memory" &&
                    args[1] == "automatic.status" && args[2] is JSONObject && (args[2] as JSONObject).length() == 0))
        requireSafe(name in setOf("currentIdentity", "snapshot", "currentConfig", "configureCatalog", "channelConfigurationSaved", "requestModule", "newConversation",
            "renameConversation", "selectConversation", "disconnect") || automaticMethod, "unapproved_owner_method")
        val owner = property(current(), "owner")!!
        val method = owner.javaClass.declaredMethods.singleOrNull { it.name == name && it.parameterCount == args.size }
            ?: throw Failure("native_owner_method_missing")
        method.isAccessible = true
        return method.invoke(owner, *args)
    }

    private fun property(value: Any, name: String): Any? = value.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(value)
    private fun Any?.asBoolean(): Boolean = this == true
    private fun JSONArray.strings(): List<String> = (0 until length()).map { getString(it) }
    private fun current(): MainActivity = activity.get() ?: throw Failure("main_activity_missing")
    private fun descendants(view: View): Sequence<View> = sequence {
        yield(view)
        if (view is ViewGroup) for (index in 0 until view.childCount) yieldAll(descendants(view.getChildAt(index)))
    }
    private fun findTag(tag: String): View = descendants(current().window.decorView).firstOrNull { it.isShown && it.tag == tag }
        ?: throw Failure("native_ui_control_missing")
    private fun clickTag(tag: String) {
        if (tag == "nav:home") {
            repeat(8) {
                val views = descendants(current().window.decorView).filter { it.isShown }.toList()
                if (views.any { it.tag == "page:home" }) return
                val home = views.firstOrNull { it.tag == "nav:home" }
                val control = home ?: views.firstOrNull { it.tag == "nav:back" }
                    ?: throw Failure("native_home_navigation_missing")
                requireSafe(control.isEnabled && control.performClick(), "native_home_navigation_not_enabled")
            }
            throw Failure("native_home_navigation_depth_exceeded")
        }
        val view = findTag(tag)
        requireSafe(view.isEnabled && view.performClick(), "native_ui_command_not_enabled")
    }
    private fun <T> onMain(block: () -> T): T {
        val result = AtomicReference<T>()
        val error = AtomicReference<Throwable?>()
        runOnMainSync { try { result.set(block()) } catch (failure: Throwable) { error.set(failure) } }
        error.get()?.let { throw it }
        return result.get()
    }
    private fun await(seconds: Long, code: String, condition: () -> Boolean) =
        awaitUntil(SystemClock.elapsedRealtime() + seconds * 1000, code, condition)
    private fun awaitUntil(deadline: Long, code: String, condition: () -> Boolean) {
        while (!completed.get() && SystemClock.elapsedRealtime() < deadline) {
            if (condition()) return
            SystemClock.sleep(250)
        }
        throw Failure(code)
    }
    private fun requireSafe(value: Boolean, code: String) { if (!value) throw Failure(code) }
    private fun setPhase(value: String) {
        phase = value
        if (!completed.get()) sendStatus(0, Bundle().apply { putString("phase", value) })
    }
    @Synchronized private fun completeTimeout(frozen: JSONObject?) {
        if (completed.get()) return
        if (frozen != null) {
            // Only the existing freeze DTO's diagnostics, never transport content or success claims.
            for (field in listOf("request_count", "max_requests", "model_transport_diagnostics", "blocked_attempts",
                "transport_fail_closed", "restart_required", "formal_failure_diagnostics", "managed_failure_diagnostics")) {
                if (frozen.has(field)) report.put(field, frozen.get(field))
            }
        }
        complete(report.put("passed", false).put("error_code", "runner_timeout").put("cleanup_confirmed", false))
    }
    @Synchronized private fun complete(value: JSONObject) {
        if (!completed.compareAndSet(false, true)) return
        value.put("runner_phase", value.optString("failure_phase", phase)).put("selected_chains", selection).put("android_api", Build.VERSION.SDK_INT)
        if (selection == "device") value.put("device_read_mode", deviceReadMode)
        value.put("cases", cases).put("test_data_retained", true).put("all_implemented_features_validated", false)
        if (!value.has("cleanup_confirmed")) value.put("cleanup_confirmed", false)
        val cleanupAccepted = if (selection == "managed") {
            value.optBoolean("business_cleanup_confirmed") &&
                !value.optBoolean("cleanup_confirmed", true) && !value.optBoolean("full_cleanup_confirmed", true) &&
                value.optString("cleanup_scope") == "new_managed_entries_only_published_graph_retained" &&
                value.optString("retained_protocol_id").isNotBlank()
        } else value.optBoolean("cleanup_confirmed")
        if (!cleanupAccepted) value.put("passed", false)
        try { root?.let { File(it, "report.json").writeText(value.toString(), Charsets.UTF_8) } }
        catch (_: Exception) { value.put("passed", false).put("report_write_failed", true) }
        finish(if (value.optBoolean("passed")) Activity.RESULT_OK else Activity.RESULT_CANCELED,
            Bundle().apply { putString("report_json", value.toString()) })
    }
}
