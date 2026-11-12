package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.content.Intent
import android.content.ContextWrapper
import android.graphics.Bitmap
import android.os.Bundle
import android.os.SystemClock
import android.os.Process
import android.system.Os
import android.system.OsConstants
import android.view.View
import android.view.ViewGroup
import android.view.KeyEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.webkit.WebView
import android.widget.RadioButton
import android.widget.EditText
import android.widget.TextView
import com.chaquo.python.Python
import org.json.JSONObject
import org.json.JSONTokener
import java.io.File
import java.io.FileInputStream
import java.lang.ref.WeakReference
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** Test APK only. Synthetic roots never replace the registered identity or business owner. */
class ComponentMigrationInstrumentation : Instrumentation() {
    private class Failure(val code: String) : RuntimeException()
    private val activity = AtomicReference<MainActivity?>()
    private var phase = "ui"
    private var resumeBatchId = ""
    private var identityStandardBatchId = ""
    private var identityStandardInputSha256 = ""
    private var configPath = ""
    private var liveApproved = false
    private var measureResources = false
    private var loginPassword = ""
    private var release020Argument: String? = null
    private val strictHumanPhases = setOf("starreadonly", "pet_saf", "inspirationpresentation", "conversationpreservation")
    private var starReadOnlyArgumentsValid = true
    private var memoryReadGateArgumentsValid = true
    private var avatarArgumentsValid = true
    private var preserveTargetProcess = false
    private var expectedProcessId = ""
    private var socialPassword: CharArray? = null
    private var liveProbe: com.chaquo.python.PyObject? = null
    private lateinit var output: File
    private val report = JSONObject().put("passed", false).put("identity_recreated", false)
        .put("paid_calls", 0).put("scope", "real_registered_install_component_migration")

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        phase = arguments?.getString("phase") ?: "ui"
        release020Argument = arguments?.takeIf { it.containsKey("release_020") }?.getString("release_020", "")
        memoryReadGateArgumentsValid = phase != "memory_read_gate" || arguments?.keySet()?.all { it == "phase" } != false
        avatarArgumentsValid = phase != "avatarpresentation" || arguments?.keySet()?.all { it == "phase" } != false
        resumeBatchId = arguments?.getString("resumeBatchId").orEmpty()
        identityStandardBatchId = arguments?.getString("identityStandardBatchId").orEmpty()
        identityStandardInputSha256 = arguments?.getString("identityStandardInputSha256").orEmpty()
        configPath = arguments?.getString("configPath").orEmpty()
        liveApproved = arguments?.getString("allowLive") == "true"
        measureResources = arguments?.getString("measureResources") == "true"
        starReadOnlyArgumentsValid = phase !in strictHumanPhases || listOf("loginPassword", "allowLive", "configPath",
            "measureResources", "resumeBatchId", "identityStandardBatchId", "identityStandardInputSha256",
            "preserveTargetProcess", "expectedProcessId").none { arguments?.containsKey(it) == true }
        loginPassword = if (phase in strictHumanPhases) "" else arguments?.getString("loginPassword").orEmpty()
        preserveTargetProcess = arguments?.getString("preserveTargetProcess") == "true"
        expectedProcessId = arguments?.getString("expectedProcessId").orEmpty()
        if (phase in setOf("socialzip", "social")) socialPassword = loginPassword.toCharArray()
        arguments?.remove("loginPassword")
        start()
    }

    override fun callActivityOnResume(value: Activity) {
        super.callActivityOnResume(value)
        if (value is MainActivity) activity.set(value)
    }

    override fun onStart() {
        try {
            if (release020Argument != null) {
                checkSafe(release020Argument == "true" && phase == "planningchanges" && !liveApproved &&
                    configPath.isEmpty() && !measureResources, "release_020.invalid_arguments")
                val installed = targetContext.packageManager.getPackageInfo(targetContext.packageName, 0)
                checkSafe(installed.versionName == "0.2.0" && installed.longVersionCode == 83L, "release_020.wrong_target")
                report.put("release_020", true)
            }
            checkSafe(!preserveTargetProcess || phase == "phonecontrol", "phone_control_process_preservation_scope_invalid")
            if (preserveTargetProcess) checkSafe(expectedProcessId.toIntOrNull() == Process.myPid(),
                "phone_control_target_process_changed")
            getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
            val validatedPhase = if (phase in setOf("speechviews", "speechnative", "speechsettingsreal", "speechinput", "phonecontrol", "sequencebatch", "coreuifinal", "sequenceisolation", "sequenceexecution", "nativecloseout", "localzip", "socialzip", "social", "managedui", "lifecycleviews", "inspirationpresentation", "avatarpresentation", "conversationpreservation")) "notebookdraft" else phase
            checkSafe(validatedPhase in setOf("ui", "resume", "resumesecure", "resumecoldlocked", "reboot", "inspect", "layout", "live", "documents", "drawerfix", "projection", "logout", "locked", "permissions", "activity", "compact", "ordered", "userflows", "management", "documentfiles", "documentharness", "identitystandard", "workbenchdocs", "workbenchreadonly", "formalrecovery", "memorybrowser", "memorybrowserview", "starreadonly", "pet_saf", "memory_read_gate", "outboundview", "coreports", "promptpreview", "planningchanges", "presentationviews", "runtimepolicy", "coresettings", "notebookdraft", "retainedpreflight", "socialdirectory"), "invalid_phase")
            if (phase == "memory_read_gate") checkSafe(memoryReadGateArgumentsValid, "memory_read_gate.invalid_arguments")
            if (phase in strictHumanPhases) checkSafe(starReadOnlyArgumentsValid && loginPassword.isEmpty() && !liveApproved &&
                configPath.isEmpty() && !measureResources && resumeBatchId.isEmpty() &&
                identityStandardBatchId.isEmpty() && identityStandardInputSha256.isEmpty(),
                if (phase == "starreadonly") "star_readonly.invalid_arguments" else "pet_saf.invalid_arguments")
            if (phase == "workbenchreadonly") checkSafe(!liveApproved && configPath.isEmpty() && !measureResources,
                "workbench_readonly.invalid_arguments")
            if (phase == "identitystandard") checkSafe(loginPassword.isEmpty() && !liveApproved &&
                configPath.isEmpty() && !measureResources &&
                identityStandardBatchId.matches(Regex("[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")) &&
                identityStandardInputSha256.matches(Regex("[a-f0-9]{64}")), "identity_standard.invalid_arguments")
            output = File(targetContext.filesDir, "component-validation/${UUID.randomUUID()}")
            checkSafe(output.mkdirs(), "evidence_directory_failed")
            report.put("phase", phase).put("evidence_directory", output.absolutePath)
            if (phase == "avatarpresentation") {
                checkSafe(avatarArgumentsValid, "avatar_presentation.invalid_arguments")
                report.put("scope", "actual_native_avatar_fixture_no_registered_identity_or_model")
                    .put("avatar_presentation", AvatarPresentationDeviceProbe.verifyApplicationOnly(this, output))
                report.put("passed", true)
                return
            }
            if (phase == "memory_read_gate") {
                report.put("scope", "original_sdk_view_scripted_callback_contract")
                report.put("memory_read_gate", MemoryOrganizingReadGateProbe.verify(targetContext, this))
                report.put("passed", true)
                return
            }
            val launched = if (preserveTargetProcess) existingPhoneActivity() else
                startActivitySync(Intent(Intent.ACTION_MAIN).setClass(targetContext, MainActivity::class.java)
                    .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            if (phase in ComponentResumeDeviceProbe.phases) {
                if (launched is MainActivity) activity.compareAndSet(null, launched)
                checkSafe(loginPassword.isEmpty() && !liveApproved, "resume.credentials_or_live_not_allowed")
                report.put("secure_resume", ComponentResumeDeviceProbe.run(phase, resumeBatchId, this, output,
                    ::status, ::await) {
                    activity.get() != null && onMain { identity().optBoolean("authenticated") && identity().optBoolean("formal_ready") }
                })
                report.put("passed", true)
                return
            }
            await(30, "identity_initialization_timeout") {
                activity.get() != null && onMain { identity().optString("state") !in setOf("", "initializing") }
            }
            if (phase == "identitystandard") {
                verifyIdentityStandard()
                report.put("passed", true)
                return
            }
            if (phase == "reboot" || phase == "locked") {
                onMain {
                    checkSafe(!identity().optBoolean("authenticated"), "reboot_did_not_relock")
                    checkSafe((tag("identity:mode:unlock") as RadioButton).isChecked, "registered_default_not_login")
                }
                screenshot("reboot-login")
                report.put(if (phase == "reboot") "reboot_requires_password" else "logout_restart_requires_password", true)
                if (phase == "locked") checkSafe(!onMain { identity() }.optJSONObject("remembered_login")!!.optBoolean("enabled"), "logout_grant_still_available")
            } else {
                if (validatedPhase in setOf("userflows", "management", "documentfiles", "documentharness", "workbenchdocs", "workbenchreadonly", "formalrecovery", "memorybrowser", "memorybrowserview", "outboundview", "coreports", "promptpreview", "planningchanges", "presentationviews", "runtimepolicy", "coresettings", "notebookdraft", "retainedpreflight", "socialdirectory") && loginPassword.isNotEmpty() && !onMain { identity().optBoolean("authenticated") }) {
                    onMain {
                        checkSafe((tag("identity:mode:unlock") as RadioButton).isChecked, "registered_default_not_login")
                        (tag("identity:password") as EditText).setText(loginPassword)
                        click("identity:submit")
                    }
                    loginPassword = ""
                }
                status("waiting_for_ui_login")
                await(240, "ui_login_timeout") { onMain { identity().optBoolean("authenticated") && identity().optBoolean("formal_ready") } }
                val state = onMain { identity() }
                report.put("auth_method", state.optString("auth_method"))
                if (phase !in strictHumanPhases) report.put("remembered_login", state.optJSONObject("remembered_login"))
                if (phase == "resume") checkSafe(state.optString("auth_method") == "protected_resume", "process_restart_did_not_resume")
                if (phase !in strictHumanPhases) report.put("startup_permission_guide", onMain { StartupPermissionTestSupport.chooseLaterIfShown(current()) })
                if (phase in strictHumanPhases) await(180, "manual_main_window_focus_required") {
                    onMain { current().window.decorView.hasWindowFocus() }
                }
                if (phase == "ui") verifyComponents()
                if (phase == "layout") verifyLayout()
                if (phase == "live") verifyLiveInspiration()
                if (phase == "documents") verifyDocumentExport()
                if (phase == "drawerfix") verifyDrawerFixes()
                if (phase == "projection") verifyPlanningProjections()
                if (phase == "inspect") inspectReadOnly()
                if (phase == "workbenchreadonly") verifyWorkbenchReadOnly()
                if (phase == "logout") verifyLogout()
                if (phase == "permissions") verifyDevicePermissions()
                if (phase == "activity") verifyActivityPresentation()
                if (phase == "compact") { verifyActivityPresentation(); verifyPlanningProjections() }
                if (phase == "ordered") { verifyOrderedPolling(); inspectReadOnly() }
                if (phase == "management") verifyManagementDisconnected()
                if (phase == "documentfiles") { verifyDocumentFiles(); verifyManagementDisconnected() }
                if (phase == "documentharness") { verifyDocumentHarness(); verifyManagementDisconnected() }
                if (phase == "workbenchdocs") { verifyWorkbenchDocuments(); inspectReadOnly() }
                if (phase == "promptpreview") { verifyPersonaPrompt(); inspectReadOnly() }
                if (phase == "planningchanges") {
                    val governanceBefore = if (release020Argument == "true") {
                        val bridge = Python.getInstance().getModule("android_bridge")
                        JSONObject(bridge.callAttr("governance_status").toString())
                    } else null
                    if (governanceBefore != null) verifyReleasePlanningSidebarNavigation()
                    verifyPlanningChanges()
                    inspectReadOnly(governanceBefore)
                }
                if (phase == "presentationviews") { verifyPlanningChanges(); verifyPersonaPrompt(); inspectReadOnly() }
                if (phase == "inspirationpresentation") verifyInspirationPresentation()
                if (phase == "conversationpreservation") report.put("conversation_preservation",
                    ConversationPreservationDeviceProbe.verify(current(), this, output))
                if (phase == "runtimepolicy") {
                    status("runtime_policy_actual_views_synthetic_transport")
                    RuntimePolicyViewProbe.verify(current(), this, report, ::screenshot)
                    inspectReadOnly()
                }
                if (phase == "lifecycleviews") {
                    status("ui_lifecycle_actual_views_synthetic_transport")
                    NotebookDraftViewProbe.verifyCheckpoint(current(), this, report)
                    PersonaPromptViewProbe.verifyCheckpoint(current(), this, report)
                    RuntimePolicyViewProbe.verifyCheckpoint(current(), this, report)
                    MemoryBrowserViewProbe.verify(current(), this, report) { }
                    UiPolishBViewProbe.verify(current(), this, report)
                    UiPolishBViewProbe.verifyPlanning(::current, this, report, ::screenshot)
                    inspectReadOnly()
                }
                if (phase == "coresettings") {
                    status("core_settings_actual_views_synthetic_transport")
                    RuntimePolicyViewProbe.verify(current(), this, report, ::screenshot)
                    NotebookReadViewProbe.verify(current(), this, report, ::screenshot)
                    NotebookDraftViewProbe.verify(current(), this, report, ::screenshot)
                    inspectReadOnly()
                }
                if (phase == "speechviews") {
                    SpeechSettingsViewProbe.verify(current(), this, report)
                    MicrophonePresentationProbe.verify(current(), this, report)
                    inspectReadOnly()
                }
                if (phase == "speechnative") {
                    SpeechSettingsViewProbe.verify(current(), this, report)
                    SpeechPreferencesDeviceProbe.verify(current(), this, report)
                    SpeechNativeProbe.verify(current(), report)
                    inspectReadOnly()
                }
                if (phase == "speechsettingsreal") {
                    SpeechPreferencesDeviceProbe.verify(current(), this, report)
                    inspectReadOnly()
                }
                if (phase == "speechinput") {
                    report.put("speech_input_projection", onMain {
                        SpeechInputProjectionProbe.run(targetContext, File(output, "speech-input").apply { mkdirs() })
                    })
                    inspectReadOnly()
                }
                if (phase == "phonecontrol") {
                    PhoneControlDeviceProbe.verify(current(), this, report)
                    val controls = report.getJSONObject("phone_control_system")
                    checkSafe(controls.optBoolean("service_granted") && controls.optBoolean("service_connected") &&
                        controls.optBoolean("screenshot_nonblank") && controls.optBoolean("actual_single_tap") &&
                        controls.optBoolean("actual_back_closed_only_test_dialog"), "phone_control_native_positive_incomplete")
                    inspectReadOnly()
                }
                if (phase == "sequencebatch") {
                    SpeechSettingsViewProbe.verify(current(), this, report)
                    SpeechPreferencesDeviceProbe.verify(current(), this, report)
                    report.put("speech_input_projection", onMain {
                        SpeechInputProjectionProbe.run(targetContext, File(output, "speech-input").apply { mkdirs() })
                    })
                    PhoneControlDeviceProbe.verify(current(), this, report)
                    inspectReadOnly()
                }
                if (phase == "notebookdraft") {
                    status("notebook_draft_actual_views_synthetic_transport")
                    NotebookDraftViewProbe.verify(current(), this, report, ::screenshot)
                    inspectReadOnly()
                }
                if (phase == "coreuifinal") {
                    report.put("device_permission_guide", onMain { DevicePermissionStartupGuideProbe.run(current()) })
                    report.put("speech_input_projection", onMain {
                        SpeechInputProjectionProbe.run(targetContext, File(output, "speech-input").apply { mkdirs() })
                    })
                    verifyPet()
                }
                if (phase == "sequenceisolation") {
                    val isolated = SequenceIsolationDeviceProbe.verify(targetContext)
                    report.put("sequence_isolation_feasibility", isolated)
                    checkSafe(isolated.optBoolean("python_started") && isolated.optBoolean("python_math_verified"),
                        "sequence_isolated_python_unavailable")
                    inspectReadOnly()
                }
                if (phase == "sequenceexecution") {
                    report.put("sequence_isolated_execution", SequenceExecutionDeviceProbe.verifyPythonBoundary(context, output))
                    inspectReadOnly()
                }
                if (phase == "nativecloseout") verifyNativeCloseout()
                if (phase == "localzip") { verifyLocalZip(); inspectReadOnly() }
                if (phase in setOf("socialzip", "social")) verifySocialZip()
                if (phase == "managedui") {
                    status("sequence_managed_native_form_views")
                    val value = SequenceManagedConnectionsDeviceProbe.run(this, current(), ::screenshot)
                    report.put("sequence_managed_ui_device", value)
                    checkSafe(value.optBoolean("passed"), "sequence_managed_ui_device_failed")
                }
                if (phase == "retainedpreflight" || phase == "coreuifinal") {
                    status("registered_retained_workbench_readonly_preflight")
                    for (name in listOf("live_channel_smoke.py", "business_chains_probe.py", "registered_install_probe.py")) {
                        context.assets.open(name).use { source -> File(output, name).outputStream().use { source.copyTo(it) } }
                    }
                    val namespace = Python.getInstance().getModule("runpy").callAttr("run_path",
                        File(output, "registered_install_probe.py").absolutePath)
                    val value = JSONObject(namespace.callAttr("get", "probe_json").callAttr("__call__", "preflight",
                        File(targetContext.filesDir, "beichen").absolutePath, output.name).toString())
                    report.put("registered_retained_readonly_preflight", value)
                    checkSafe(value.optBoolean("ok"), value.optString("error_code", "registered_preflight_failed"))
                    if (phase == "coreuifinal") {
                        report.put("sequence_isolation_feasibility", SequenceIsolationDeviceProbe.verify(targetContext))
                    }
                    inspectReadOnly()
                }
                if (phase == "formalrecovery") verifyFormalRecoveryDialogs()
                if (phase == "memorybrowser") verifyMemoryBrowser()
                if (phase == "memorybrowserview") verifyMemoryBrowser(readProductionBatch = false)
                if (phase == "starreadonly") verifyStarReadOnly()
                if (phase == "pet_saf") verifyPetSaf()
                if (phase == "socialdirectory") verifySocialDirectory()
                if (phase == "outboundview") report.put("mobile_outbound_view",
                    onMain { MobileOutboundViewProbe.run(targetContext, File(output, "outbound-view")) })
                if (phase == "coreports") {
                    report.put("mobile_outbound_view", onMain { MobileOutboundViewProbe.run(targetContext, File(output, "outbound-view")) })
                    verifyMemoryMaintenance()
                    verifyWorkbenchDocuments()
                    inspectReadOnly()
                }
                if (phase == "userflows") {
                    verifyUserConversationProjection(); verifyPet(); inspectReadOnly()
                    onMain {
                        val selector = tag("chat:work-mode") as TextView
                        checkSafe(selector.isShown && selector.height >= (48 * targetContext.resources.displayMetrics.density).toInt(),
                            "work_mode_selector_missing_or_touch_target_small")
                    }
                    screenshot("user-conversation-mobile")
                }
            }
            report.put("passed", true)
        } catch (error: Throwable) {
            report.put("error_code", when (error) {
                is Failure -> error.code
                is ComponentResumeDeviceProbe.Failure -> error.code
                else -> "instrumentation_failure"
            })
                .put("error_type", error.javaClass.simpleName)
            if (error is android.system.ErrnoException) report.put("system_errno", error.errno)
            report.put("failure_frames", org.json.JSONArray(error.stackTrace.filter {
                it.className.startsWith("com.yichen.android.")
            }.take(8).map { JSONObject().put("file", it.fileName).put("line", it.lineNumber).put("function", it.methodName) }))
            if (phase == "starreadonly") report.put("star_readonly_failure_metadata", starReadOnlyFailureMetadata())
            if (phase == "pet_saf") report.put("pet_saf_failure_metadata", petSafFailureMetadata())
            if (::output.isInitialized && phase != "memory_read_gate" && phase !in strictHumanPhases && phase !in ComponentResumeDeviceProbe.phases) runCatching { screenshot("failure") }
        } finally {
            loginPassword = ""
            socialPassword?.fill('\u0000')
            socialPassword = null
            liveProbe?.let { probe ->
                try {
                    val result = JSONObject(probe.callAttr("get", "finish_guard_json").callAttr("__call__").toString())
                    report.put("live", result).put("paid_calls", result.optInt("request_count", 0))
                    if (!result.optBoolean("ok") || !result.optBoolean("cleanup_confirmed") ||
                        !result.optBoolean("all_tasks_completed") || result.optInt("blocked_attempts") != 0 ||
                        result.optInt("request_count") !in 1..8 ||
                        result.optInt("execution_count") != result.optInt("terminal_ack_count")) {
                        report.put("passed", false).put("live_quiescence_failed", true)
                    }
                }
                catch (_: Throwable) { report.put("passed", false).put("live_guard_report_failed", true) }
            }
            if (preserveTargetProcess) {
                val connected = runCatching { onMain { YichenAccessibilityService.connected() } }.getOrDefault(false)
                report.optJSONObject("phone_control_process_preservation")?.put("service_connected_before_finish", connected)
                    ?.put("process_id_before_finish", Process.myPid())
                if (!connected || expectedProcessId.toIntOrNull() != Process.myPid()) {
                    report.put("passed", false)
                    if (!report.has("error_code")) report.put("error_code", "phone_control_process_preservation_lost")
                }
            }
            if (::output.isInitialized) File(output, "report.json").writeText(report.toString(), Charsets.UTF_8)
            finish(if (report.optBoolean("passed")) Activity.RESULT_OK else Activity.RESULT_CANCELED,
                Bundle().apply { putString("report_json", report.toString()) })
        }
    }

    private fun existingPhoneActivity(): MainActivity = onMain {
        // Read the existing singleton; never call get(), which could construct an owner.
        val ownerClass = Class.forName("com.yichen.android.HubOwner")
        val owner = ownerClass.getDeclaredField("instance").apply { isAccessible = true }.get(null)
            ?: throw Failure("phone_control_existing_owner_missing")
        val retained = ownerClass.getDeclaredField("componentActivity").apply { isAccessible = true }.get(owner) as WeakReference<*>
        val current = retained.get() as? MainActivity ?: throw Failure("phone_control_existing_activity_missing")
        checkSafe(!current.isFinishing && !current.isDestroyed && current.window.decorView.isShown &&
            current.javaClass.getDeclaredField("activityForeground").apply { isAccessible = true }.getBoolean(current),
            "phone_control_existing_activity_not_foreground")
        val connected = YichenAccessibilityService.connected()
        report.put("phone_control_process_preservation", JSONObject().put("requested", true)
            .put("process_id_at_entry", Process.myPid()).put("service_connected_at_entry", connected)
            .put("existing_activity_reused", true))
        checkSafe(connected, "phone_control_existing_service_not_connected")
        activity.set(current)
        current
    }

    private fun verifyNativeCloseout() {
        val outcomes = JSONObject()
        var failed = false
        fun runCase(name: String, action: () -> Unit) {
            status("native_closeout_$name")
            try {
                action()
                outcomes.put(name, JSONObject().put("passed", true))
            } catch (error: Throwable) {
                failed = true
                outcomes.put(name, JSONObject().put("passed", false)
                    .put("error_type", error.javaClass.simpleName)
                    .put("frames", org.json.JSONArray(error.stackTrace.filter {
                        it.className.startsWith("com.yichen.android.")
                    }.take(4).map { JSONObject().put("file", it.fileName).put("line", it.lineNumber) })))
            }
        }
        runCase("speech_views") { SpeechSettingsViewProbe.verify(current(), this, report) }
        runCase("speech_preferences") { SpeechPreferencesDeviceProbe.verify(current(), this, report) }
        runCase("speech_input_projection") {
            report.put("speech_input_projection", onMain {
                SpeechInputProjectionProbe.run(targetContext, File(output, "speech-input").apply { mkdirs() })
            })
        }
        runCase("speech_native") { SpeechNativeProbe.verify(current(), report) }
        runCase("local_zip") { verifyLocalZip() }
        runCase("private_image") {
            val value = PrivateUploadImageDeviceProbe.run(this, current(),
                File(output, "private-image").canonicalFile)
            report.put("private_upload_image_device", value)
            checkSafe(value.optBoolean("passed") && value.optBoolean("root_cleaned") &&
                !value.optBoolean("cleanup_unknown"), "private_upload_image_device_failed")
        }
        report.put("native_closeout_cases", outcomes)
        inspectReadOnly()
        checkSafe(!failed, "native_closeout_cases_failed")
    }

    private fun verifyLocalZip() {
        val asset = File(output, "local_zip_device_probe.py")
        context.assets.open(asset.name).use { source -> asset.outputStream().use { source.copyTo(it) } }
        val python = Python.getInstance()
        val namespace = python.getModule("runpy").callAttr("run_path", asset.absolutePath)
        val library = python.getModule("android_bridge").get("_identity")!!.get("library_path")!!.toString()
        val value = JSONObject(namespace.callAttr("get", "run_json").callAttr("__call__",
            File(output, "local-zip").canonicalPath, library).toString())
        report.put("local_zip_device", value)
        checkSafe(value.optBoolean("passed") && value.optBoolean("root_cleaned"), "local_zip_device_failed")
    }

    private fun verifySocialZip() {
        status("sequence_frontend_native_form_views")
        val form = SequenceFrontendFormDeviceProbe.run(this, current(), ::screenshot)
        report.put("sequence_frontend_form_device", form)
        checkSafe(form.optBoolean("passed"), "sequence_frontend_form_device_failed")
        status("social_registered_original_commands")
        val secret = socialPassword ?: throw Failure("social_password_missing")
        val value = try {
            SocialGovernanceDeviceProbe.run(this, current(), String(secret),
                UUID.randomUUID().toString().replace("-", ""), ::screenshot)
        } finally {
            secret.fill('\u0000')
            socialPassword = null
        }
        report.put("social_governance_device", value)
        if (phase == "socialzip") {
            status("local_zip_canonical_directory")
            verifyLocalZip()
        }
        inspectReadOnly()
        checkSafe(value.optBoolean("passed"), "social_governance_device_failed")
    }

    private fun verifyFormalRecoveryDialogs() {
        status("formal_recovery_dialog_lifecycle")
        val calls = mutableListOf<Pair<String, JSONObject>>()
        var source: String? = "isolated-ui-recovery"
        var selected = "manual_run_dialog_second"
        var recovered = false
        lateinit var page: FormalMemoryPage
        lateinit var container: android.widget.FrameLayout
        var pageCreated = false
        var containerCreated = false
        fun state(id: String) = JSONObject().put("run_id", id).put("job_id", "manual_job_$id")
            .put("task_kind", "daily_event").put("period_key", "2026-08-27")
            .put("run_status", "running").put("job_state", if (recovered) "queued" else "failed")
            .put("current_step_id", if (recovered) JSONObject.NULL else "03-daily-event")
            .put("job_revision", if (recovered) 6L else 5L).put("checkpoint_revision", if (recovered) 4L else 3L)
            .put("completed_steps", 2).put("total_steps", 5)
            .put("dispatch_state", if (recovered) "not_submitted" else "terminal_acked")
            .put("failure_code", if (recovered) JSONObject.NULL else "HUB-AGENT-MODEL-FAILED")
            .put("recovery_required", !recovered).put("recovery_action", if (recovered) JSONObject.NULL else "retry_model")
            .put("receipt_id", JSONObject.NULL).put("automatic_organizing", false)
        try {
            onMain {
                container = android.widget.FrameLayout(current()).apply { setBackgroundColor(android.graphics.Color.WHITE) }
                containerCreated = true
                page = FormalMemoryPage(current(), UiDisplayProfile.resolve(100), { operation, payload, done ->
                    calls.add(operation to JSONObject(payload.toString()))
                    val value = when (operation) {
                        "snapshot" -> JSONObject().put("manual", JSONObject().put("ready", true)
                            .put("reason_code", JSONObject.NULL).put("coordinator_initialized", true)
                            .put("automatic_organizing", false)
                            .put("supported_manual_kinds", org.json.JSONArray(FormalMemoryUiContract.kinds))
                            .put("deferred_manual_kinds", org.json.JSONArray(listOf("monthly_backup")))
                            .put("checked_at_unix_ms", System.currentTimeMillis())
                            .put("chains", org.json.JSONArray(FormalMemoryUiContract.kinds.map { kind ->
                                JSONObject().put("task_kind", kind).put("period_key", when (kind) {
                                    "weekly_journal" -> "2026-W34"
                                    "monthly_journal" -> "2026-07"
                                    "yearly_journal" -> "2026"
                                    else -> "2026-08-27"
                                }).put("eligible", true).put("reason_code", JSONObject.NULL)
                                    .put("last_completed_at_unix_ms", JSONObject.NULL).put("organized_through_unix_ms", JSONObject.NULL)
                            }))
                            .apply { if (payload.has("run_id")) put("run", state(payload.getString("run_id"))) })
                            .put("health", JSONObject().put("status", "ready").put("formal_business_status", "ready").put("m01_watermark", 0))
                        "list" -> {
                            val id = if (payload.getInt("offset") == 0) "manual_run_dialog_first" else selected
                            JSONObject().put("records", org.json.JSONArray().put(state(id))).put("total", 26)
                                .put("offset", payload.getInt("offset")).put("limit", 25)
                        }
                        "recover" -> {
                            checkSafe(payload.getLong("expected_job_revision") == 5L &&
                                payload.getLong("expected_checkpoint_revision") == 3L, "recovery_revision_binding_changed")
                            recovered = true; state(payload.getString("run_id"))
                        }
                        "status" -> state(payload.getString("run_id"))
                        else -> throw Failure("recovery_dialog_unexpected_operation")
                    }
                    done(value, null)
                }, { source }, onAutomaticSettings = { throw Failure("recovery_fixture_must_not_open_settings") })
                pageCreated = true
                container.addView(android.widget.ScrollView(current()).apply { addView(page) })
                (current().findViewById<View>(android.R.id.content) as ViewGroup).addView(container,
                    ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
                page.project(source); page.setForeground(true)
            }
            await(10, "recovery_dialog_initial_read_failed") { onMain { !property(page, "pending").let { it == true } && property(page, "loaded") == true } }
            onMain { page.findViewWithTag<View>("formal:history").performClick() }
            await(10, "recovery_history_dialog_missing") { onMain {
                val dialog = property(page, "controlDialog") as? android.app.AlertDialog
                dialog?.isShowing == true && dialog.window?.decorView?.hasWindowFocus() == true &&
                    !current().window.decorView.hasWindowFocus()
            } }
            waitForIdleSync(); SystemClock.sleep(200)
            screenshot("formal-recovery-history")
            onMain { (property(page, "controlDialog") as android.app.AlertDialog).getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick() }
            await(10, "recovery_history_pagination_focus_failed") { onMain { calls.count { it.first == "list" } == 2 &&
                (property(page, "controlDialog") as? android.app.AlertDialog)?.window?.decorView?.hasWindowFocus() == true } }
            onMain {
                val list = (property(page, "controlDialog") as android.app.AlertDialog).listView
                list.performItemClick(list.getChildAt(0), 0, list.adapter.getItemId(0))
            }
            await(10, "recovery_history_selection_focus_failed") { onMain { property(page, "runId") == selected &&
                page.findViewWithTag<View>("formal:recover").isEnabled } }
            onMain { page.findViewWithTag<View>("formal:recover").performClick() }
            await(10, "recovery_confirmation_missing") { onMain {
                val dialog = property(page, "controlDialog") as? android.app.AlertDialog
                dialog?.isShowing == true && dialog.window?.decorView?.hasWindowFocus() == true &&
                    !current().window.decorView.hasWindowFocus()
            } }
            waitForIdleSync(); SystemClock.sleep(200)
            screenshot("formal-recovery-confirmation")
            onMain { (property(page, "controlDialog") as android.app.AlertDialog).getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick() }
            await(10, "recovery_confirmation_focus_failed") { onMain { calls.count { it.first == "recover" } == 1 && property(page, "pending") == false } }
            onMain {
                checkSafe(calls.none { it.first in setOf("advance", "enqueue", "enqueue.current", "cancel") }, "recovery_auto_started_work")
                recovered = false
                page.findViewWithTag<View>("formal:refresh").performClick()
            }
            await(10, "recovery_background_case_not_ready") { onMain { page.findViewWithTag<View>("formal:recover").isEnabled } }
            onMain {
                page.findViewWithTag<View>("formal:recover").performClick()
                val dialog = property(page, "controlDialog") as android.app.AlertDialog
                page.setForeground(false)
                dialog.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
            }
            waitForIdleSync()
            onMain {
                checkSafe(calls.count { it.first == "recover" } == 1 && property(page, "afterDialogAction") == null,
                    "background_dialog_replayed_recovery")
                page.setForeground(true)
            }
            await(10, "recovery_scope_case_not_ready") { onMain { page.findViewWithTag<View>("formal:recover").isEnabled } }
            onMain {
                page.findViewWithTag<View>("formal:recover").performClick()
                val dialog = property(page, "controlDialog") as android.app.AlertDialog
                source = "another-ui-scope"; page.project(source)
                dialog.getButton(android.content.DialogInterface.BUTTON_POSITIVE).performClick()
            }
            waitForIdleSync()
            onMain { checkSafe(calls.count { it.first == "recover" } == 1, "old_scope_dialog_replayed_recovery") }
            report.put("formal_recovery_dialog_focus", true).put("history_paging_selection", true)
                .put("recovery_no_auto_advance", true).put("recovery_background_scope_fence", true)
                .put("limitation", "actual_Android_View_with_scripted_UI_transport_only_not_formal_business_or_model_validation")
        } finally {
            onMain {
                if (pageCreated) page.release()
                if (containerCreated) (container.parent as? ViewGroup)?.removeView(container)
            }
        }
    }

    private fun verifyDocumentFiles() {
        status("isolated_android_document_files")
        val asset = File(output, "document_files_probe.py")
        context.assets.open(asset.name).use { source -> asset.outputStream().use { source.copyTo(it) } }
        val namespace = Python.getInstance().getModule("runpy").callAttr("run_path", asset.absolutePath)
        val bridge = Python.getInstance().getModule("android_bridge")
        val library = bridge.get("_identity")!!.get("library_path")!!.toString()
        val result = JSONObject(namespace.callAttr("get", "run_json").callAttr("__call__",
            File(output, "ordinary-documents").absolutePath, library).toString())
        checkSafe(result.optBoolean("passed") && result.optInt("paid_calls") == 0, "ordinary_documents_contract_failed")
        report.put("ordinary_documents", result)
        verifyDocumentHarness()
    }

    private fun verifyWorkbenchDocuments() {
        status("isolated_android_workbench_documents")
        val files = targetContext.filesDir.canonicalFile
        val canonicalOutput = output.canonicalFile
        val expectedOutput = File(File(files, "component-validation"), output.name)
        checkSafe(canonicalOutput == expectedOutput, "workbench_documents_canonical_scope_invalid")
        report.put("workbench_documents_system_alias_resolved", canonicalOutput != output.absoluteFile)
        val library = Python.getInstance().getModule("android_bridge").get("_identity")!!.get("library_path")!!.toString()
        val probe = File(output, "workbench_documents_device_probe.py")
        context.assets.open(probe.name).use { source -> probe.outputStream().use { source.copyTo(it) } }
        val namespace = Python.getInstance().getModule("runpy").callAttr("run_path", probe.absolutePath)
        val result = JSONObject(namespace.callAttr("get", "run_json").callAttr("__call__",
            File(canonicalOutput, "workbench-documents").absolutePath, library).toString())
        report.put("workbench_documents", result)
        checkSafe(result.optBoolean("passed") && result.optInt("paid_calls") == 0, "workbench_documents_failed")
    }

    private fun verifyPersonaPrompt() {
        status("persona_prompt_actual_views_synthetic_read_only_transport")
        PersonaPromptViewProbe.verify(current(), this, report) { screenshot(it) }
    }

    private fun verifyPlanningChanges() {
        status("planning_actual_views_synthetic_scoped_transport")
        PlanningRefreshViewProbe.verify(::current, this, report, ::screenshot)
    }

    private fun verifyMemoryMaintenance() {
        status("memory_maintenance_registered_read_only")
        onMain { click("nav:home"); click("nav:settings"); click("setting:beichen"); click("setting:memory"); click("setting:memory_browser") }
        await(30, "maintenance_browser_not_ready") { onMain { tag("memory-browser:search").isEnabled } }
        onMain {
            val row = descendants(tag("memory-browser:page")).firstOrNull {
                (it.tag as? String)?.startsWith("memory-browser:record:") == true
            }
            checkSafe(row != null && row.performClick(), "maintenance_registered_source_missing")
        }
        await(30, "maintenance_detail_not_ready") { onMain { tag("memory-browser:maintain").isEnabled } }
        onMain { click("memory-browser:maintain") }
        await(30, "maintenance_target_not_ready") { onMain {
            descendants(current().window.decorView).any { it.tag == "memory-maintenance:type" && it.isEnabled }
        } }
        screenshot("memory-maintenance-registered")
        report.put("memory_maintenance_registered_target_read_only", true)
        onMain { repeat(6) { click("nav:back") } }
        MemoryMaintenanceViewProbe.verify(current(), this, report) { screenshot(it) }
    }

    private fun verifyIdentityStandard() {
        status("identity_standard_native_synthetic")
        val python = Python.getInstance()
        val bridge = python.getModule("android_bridge")
        val library = File(bridge.get("_identity")!!.get("library_path")!!.toString()).canonicalFile
        val installedLibrary = File(targetContext.applicationInfo.nativeLibraryDir, "libyichen_identity_bridge.so").canonicalFile
        checkSafe(library == installedLibrary && library.isFile && library.canRead(), "identity_standard.native_library_mismatch")
        val component = File(targetContext.filesDir, "component-validation").canonicalFile
        val staged = File(component, "identity-standard-input-$identityStandardBatchId")
        checkSafe(!java.nio.file.Files.isSymbolicLink(staged.toPath()) && staged.isDirectory &&
            staged.canonicalFile.parentFile == component && staged.canonicalFile.name == staged.name,
            "identity_standard.input_root_invalid")
        for (name in listOf("identity_standard_device_probe.py", "document_harness_probe.py")) {
            val asset = File(output, name)
            context.assets.open(name).use { source -> asset.outputStream().use { source.copyTo(it) } }
        }
        val namespace = python.getModule("runpy").callAttr("run_path", File(output, "identity_standard_device_probe.py").absolutePath)
        val proof = JSONObject(namespace.callAttr("get", "run_json").callAttr("__call__",
            File(output, "identity-standard").canonicalPath, library.absolutePath,
            staged.canonicalPath, identityStandardInputSha256).toString())
        proof.put("native_library_from_registered_adapter", true)
            .put("apk_process", true).put("supported_abis", org.json.JSONArray(android.os.Build.SUPPORTED_ABIS.toList()))
        report.put("scope", "android_native_identity_standard_interop_synthetic")
            .put("evidence_directory", output.canonicalPath)
            .put("identity_standard", proof)
        checkSafe(proof.optBoolean("passed") && proof.optInt("paid_calls", -1) == 0 &&
            proof.optBoolean("original_registered_unchanged") && proof.optBoolean("handles_closed") &&
            proof.optBoolean("memory_secrets_cleared") && proof.optBoolean("cleanup_confirmed") &&
            proof.optString("secret_store") == "test-only-memory" && !proof.optBoolean("keystore_verified") &&
            !proof.optBoolean("saf_ui_verified"), "identity_standard.native_probe_failed")
    }

    private fun verifyDocumentHarness() {
        val bridge = Python.getInstance().getModule("android_bridge")
        val library = bridge.get("_identity")!!.get("library_path")!!.toString()
        val harness = File(output, "document_harness_probe.py")
        context.assets.open(harness.name).use { source -> harness.outputStream().use { source.copyTo(it) } }
        val harnessNamespace = Python.getInstance().getModule("runpy").callAttr("run_path", harness.absolutePath)
        val combined = JSONObject(harnessNamespace.callAttr("get", "run_json").callAttr("__call__",
            File(output, "document-harness").absolutePath, library).toString())
        report.put("ordinary_documents_harness", combined)
        checkSafe(combined.optBoolean("passed") && combined.optInt("paid_calls") == 0, "ordinary_documents_harness_failed")
    }

    private fun verifyManagementDisconnected() {
        status("management_disconnected_contracts")
        checkSafe(onMain { property(ownerCall("snapshot")!!, "runtimeConnected") == false }, "management_requires_disconnected_runtime")
        onMain {
            val selector = tag("chat:work-mode") as TextView
            checkSafe(selector.compoundDrawablesRelative[2] != null, "work_mode_chevron_missing")
            checkSafe(selector.height >= (48 * targetContext.resources.displayMetrics.density).toInt(), "work_mode_touch_target_small")
            click("nav:home"); click("nav:settings"); click("setting:framework"); click("setting:workbench")
        }
        waitForIdleSync()
        onMain {
            checkSafe(tag("workbench:page").isShown, "workbench_page_missing")
            checkSafe(!(tag("workbench:refresh").isEnabled), "disconnected_workbench_reads_enabled")
            for (name in listOf("tasks", "execution", "retention"))
                checkSafe(!tag("workbench:tab:$name").isEnabled, "disconnected_workbench_control_enabled")
        }
        screenshot("workbench-mobile")
        onMain { repeat(2) { click("nav:back") }; click("setting:beichen"); click("setting:tools") }
        waitForIdleSync()
        onMain {
            checkSafe(tag("sequence:page").isShown && !tag("sequence:refresh").isEnabled, "disconnected_sequence_not_fenced")
        }
        screenshot("sequence-mobile")
        onMain { click("nav:back"); click("setting:memory") }
        waitForIdleSync()
        onMain {
            checkSafe(tag("formal:page").isShown, "formal_page_missing")
            checkSafe(!tag("formal:refresh").isEnabled && FormalMemoryUiContract.kinds.all {
                !tag("formal:start:$it").isEnabled
            }, "disconnected_formal_not_fenced")
            checkSafe(descendants(tag("formal:page")).none { it is EditText || it is android.widget.Spinner },
                "formal_date_or_kind_editor_present")
            checkSafe(FormalMemoryUiContract.kinds.all { tag("formal:through:$it") is TextView }, "formal_six_kinds_missing")
        }
        screenshot("formal-memory-mobile")
        onMain { repeat(4) { click("nav:back") } }
        waitForIdleSync()
        screenshot("user-conversation-mobile")
        inspectReadOnly()
        report.put("workbench_three_sections_present", true).put("disconnected_management_fail_closed", true)
            .put("formal_auto_advances", 0).put("work_mode_flat_chevron", true)
            .put("formal_six_period_kinds", true).put("formal_read_only_cutoff_projection", true)
            .put("limitation", "disconnected_registered_install_ui_only_not_connected_task_or_model_validation")
    }

    private fun verifyInspirationPresentation() {
        status("inspiration_native_header_readonly_no_model")
        onMain { click("nav:home"); clickDescription(R.string.ui_inspiration) }
        val web = currentWeb()
        await(30, "inspiration_presentation_port_not_ready") {
            js(web, "!!window.yichenComponent?.getPresentation && window.yichenComponent.getPresentation().stages.length===3 && !!document.querySelector('.ig-tabs[hidden]')") == true
        }
        checkSafe(js(web, "!window.yichenComponent.isBusy()") == true, "inspiration_presentation_requires_idle")
        val originalStage = js(web, "window.yichenComponent.getPresentation().selectedStage") as String
        val originalSnapshot = js(web, "JSON.stringify(window.yichenComponent.getSnapshot())") as String
        fun selected(stage: String) = js(web, "window.yichenComponent.getPresentation().selectedStage===${JSONObject.quote(stage)}") == true
        fun draftValues() = js(web, "JSON.stringify(Array.from(document.querySelectorAll('.ig-settings-fieldset input,.ig-settings-fieldset textarea,.ig-settings-fieldset select')).map(e=>[e.tagName,e.type,e.value,e.checked]))") as String
        fun select(stage: String) {
            onMain { click("inspiration:stage:$stage") }
            await(10, "inspiration_native_stage_not_applied_$stage") { selected(stage) }
            await(10, "inspiration_native_stage_not_projected_$stage") { onMain { tag("inspiration:stage:$stage").isSelected } }
        }
        try {
            onMain {
                val back = tag("nav:back"); val navigation = tag("inspiration:navigation")
                val backPosition = IntArray(2); val navPosition = IntArray(2)
                back.getLocationOnScreen(backPosition); navigation.getLocationOnScreen(navPosition)
                checkSafe(kotlin.math.abs((backPosition[1] + back.height / 2) - (navPosition[1] + navigation.height / 2)) <= 2,
                    "inspiration_back_navigation_not_same_row")
                checkSafe(descendants(current().window.decorView).none { it.isShown && it.tag == "inspiration:title" },
                    "inspiration_duplicate_native_title")
                checkSafe(listOf("setup", "results", "combine").all { tag("inspiration:stage:$it").height >=
                    (48 * current().resources.displayMetrics.density).toInt() }, "inspiration_native_touch_target_too_small")
            }
            if (originalStage != "combine") {
                select("setup")
                val originalDraft = draftValues()
                select("results")
                screenshot("inspiration-native-results")
                select("setup")
                checkSafe(draftValues() == originalDraft, "inspiration_stage_navigation_changed_draft")
                select(originalStage)
            }
            screenshot("inspiration-native-header")
            checkSafe(js(web, "JSON.stringify(window.yichenComponent.getSnapshot())") == originalSnapshot,
                "inspiration_presentation_changed_business_snapshot")
            checkSafe(js(web, "document.documentElement.scrollWidth<=innerWidth+1") == true,
                "inspiration_native_web_horizontal_overflow")
            onMain { click("nav:back") }
            checkSafe(onMain { !web.isShown }, "inspiration_back_did_not_hide_view")
            onMain { clickDescription(R.string.ui_inspiration) }
            checkSafe(currentWeb() === web, "inspiration_return_created_second_webview")
            await(10, "inspiration_return_stage_not_restored") { selected(originalStage) }
            checkSafe(js(web, "JSON.stringify(window.yichenComponent.getSnapshot())") == originalSnapshot,
                "inspiration_back_return_changed_business_snapshot")
            screenshot("inspiration-native-return")
            report.put("inspiration_presentation", JSONObject().put("passed", true)
                .put("actual_native_header_and_webview", true).put("back_navigation_same_row", true)
                .put("duplicate_title_absent", true).put("same_webview_after_back_return", true)
                .put("original_stage_retained", true).put("business_snapshot_unchanged", true)
                .put("setup_results_roundtrip", originalStage != "combine")
                .put("combine_reentry_skipped_to_preserve_original_timestamp", originalStage == "combine")
                .put("model_calls", 0).put("template_writes", 0))
        } finally {
            if (originalStage != "combine" && !selected(originalStage)) {
                js(web, "window.yichenComponent.setStage(${JSONObject.quote(originalStage)})")
            }
        }
    }

    private fun verifyComponents() {
        status("planning_original_frontend")
        onMain { click("nav:home"); clickDescription(R.string.ui_calendar) }
        val planning = currentWeb()
        await(30, "planning_page_not_ready") { js(planning, "!!document.querySelector('.planning-page-tabs')") == true }
        val buttons = js(planning, "Array.from(document.querySelectorAll('.planning-page-tabs button')).map(e=>e.textContent.trim())").toString()
        checkSafe(listOf("日历", "任务", "计划", "收支", "归档", "设置").all { buttons.contains(it) }, "original_planning_views_missing")
        checkSafe(js(planning, "!!document.querySelector('.component-failure')") == false, "planning_native_binding_failed")
        screenshot("planning-phone")
        report.put("planning_original_six_views", true)
        val marker = "Android acceptance " + output.name.take(8)
        checkSafe(js(planning, "(() => { const e=document.querySelector('.planning-create-actions button'); e.click(); return true; })()") == true, "planning_create_missing")
        await(10, "planning_editor_missing") { js(planning, "!!document.querySelector('.planning-editor input')") == true }
        val fill = "(() => { const e=document.querySelector('.planning-editor input'); " +
            "Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(e,${JSONObject.quote(marker)}); " +
            "e.dispatchEvent(new Event('input',{bubbles:true})); return true; })()"
        js(planning, fill)
        checkSafe(js(planning, "(() => { const e=Array.from(document.querySelectorAll('.planning-editor button')).find(e=>e.textContent.trim()==='保存'); if(!e||e.disabled)return false; e.click(); return true; })()") == true, "planning_save_disabled")
        await(20, "planning_save_not_visible") { js(planning, "document.body.innerText.includes(${JSONObject.quote(marker)}) && !document.querySelector('.planning-error')") == true }
        report.put("planning_task_ui_create", true)
        onMain { click("nav:back"); click("nav:back"); click("nav:drawer") }
        val sidebar = currentWeb()
        await(20, "sidebar_same_task_missing") { js(sidebar, "document.body.innerText.includes(${JSONObject.quote(marker)})") == true }
        screenshot("planning-sidebar")
        report.put("sidebar_same_backend_task", true)
        onMain { click("drawer:scrim"); click("nav:home"); clickDescription(R.string.ui_inspiration) }
        val inspiration = currentWeb()
        await(30, "inspiration_original_view_missing") { js(inspiration, "!!document.querySelector('.ig-settings-fieldset')") == true }
        val snapshot = js(inspiration, "window.yichenComponent.getSnapshot()") as? JSONObject ?: throw Failure("inspiration_snapshot_missing")
        File(output, "inspiration-initial-shape.json").writeText(snapshot.toString(), Charsets.UTF_8)
        checkSafe(js(inspiration, "document.querySelectorAll('.ig-row-editor').length >= 6") == true, "default_rows_reduced")
        checkSafe(js(inspiration, "document.querySelectorAll('.ig-field-editor').length >= 13") == true, "default_fields_reduced")
        checkSafe(js(inspiration, "Array.from(document.querySelectorAll('[role=tab]')).length===3") == true, "original_three_stages_missing")
        report.put("inspiration_original_template_and_three_stages", true)
        screenshot("inspiration-phone")
        for (percent in listOf(50, 75, 100, 125, 150)) {
            js(inspiration, "window.yichenComponent.setDisplayPercent($percent); true")
            val metrics = js(inspiration, "({width:innerWidth,scroll:document.documentElement.scrollWidth,body:getComputedStyle(document.querySelector('#component')).fontSize})") as JSONObject
            checkSafe(metrics.getInt("scroll") <= metrics.getInt("width") + 2, "inspiration_horizontal_overflow_$percent")
            report.put("display_$percent", metrics)
        }
        js(inspiration, "window.yichenComponent.setDisplayPercent(100); true")
        onMain { click("nav:back"); clickDescription(R.string.ui_inspiration) }
        checkSafe(currentWeb() === inspiration, "page_switch_created_second_instance")
        report.put("inspiration_single_controller_across_pages", true)
        status("planning_original_business_contracts")
        val probeFile = File(output, "planning_acceptance_probe.py")
        context.assets.open(probeFile.name).use { source -> probeFile.outputStream().use { source.copyTo(it) } }
        val python = Python.getInstance()
        val scope = python.getModule("runpy").callAttr("run_path", probeFile.absolutePath)
        val result = JSONObject(scope.callAttr("get", "run_json").callAttr("__call__", python.getModule("android_bridge"),
            output.name.replace("-", ""), java.time.LocalDate.now().toString(), java.util.TimeZone.getDefault().id).toString())
        report.put("planning_business", result)
        checkSafe(result.optBoolean("passed"), "planning_device_business_contract_failed")
        inspectReadOnly()
    }

    private fun verifyActivityPresentation() {
        status("original_status_presentation_contract")
        verifyOrderedPolling()
        val nativeScores = try { Python.getInstance().getModule("builtins").callAttr("eval",
            "__import__('json').dumps([__import__('mobile_semantic').RustSemanticScorer(__import__('android_bridge')._require_identity().library_path).score_batch(['abc'], ['abc','ab','def']), " +
                "__import__('mobile_semantic').RustSemanticScorer(__import__('android_bridge')._require_identity().library_path).score_batch(['星识云图'], ['星识云图','手机']), " +
                "__import__('mobile_semantic').RustSemanticScorer(__import__('android_bridge')._require_identity().library_path).score_batch(['https://EXAMPLE.org/a?q=1'], ['https://example.org/a?q=1&x=2']), " +
                "__import__('mobile_semantic').RustSemanticScorer(__import__('android_bridge')._require_identity().library_path).score_batch(['_:/%+'], ['_:/%+','ab _:/%+'])])",
            Python.getInstance().getModule("builtins").callAttr("dict")).toString()
        } catch (error: com.chaquo.python.PyException) {
            // This fixed, pure scoring fixture never receives user content or secrets.
            report.put("native_score_fixture_error", error.message.orEmpty().take(2048))
            throw Failure("android_native_score_fixture_failed")
        }
        checkSafe(org.json.JSONArray(nativeScores).toString() == "[[1000000,333333,0],[1000000,0],[1000000],[0,1000000]]",
            "android_original_native_score_mismatch")
        report.put("android_pure_native_score_cases", org.json.JSONArray(nativeScores))
        val fixtures = listOf(
            JSONObject().put("kind", "status").put("phase", "thinking").put("status", "progress").put("text", "正在思考"),
            JSONObject().put("kind", "status").put("phase", "tool_call").put("status", "progress")
                .put("tool_name", "beichen_list_capabilities").put("tool_call_id", "test-only-call")
                .put("text", "正在调用工具：beichen_list_capabilities"),
            JSONObject().put("kind", "status").put("phase", "tool_result").put("status", "success")
                .put("tool_name", "beichen_list_capabilities").put("tool_call_id", "test-only-call")
                .put("text", "工具已完成：beichen_list_capabilities"),
        )
        val context = object : ContextWrapper(targetContext) {
            override fun getFilesDir(): File = File(output, "isolated-progress").apply { mkdirs() }
        }
        val messages = fixtures.map { ChatMessage(MessageRole.SYSTEM, it.getString("text"), progress = ChatProgress.from(it)) }
        val store = ConversationStore(context)
        val session = store.selected().sessionId
        val events = messages.mapIndexed { index, message -> "fixture-$index" to message }
        store.acceptActivityPage("fixture-run", session, 3, events)
        store.acceptActivityPage("fixture-run", session, 3, events)
        checkSafe(store.projection(session).messages == messages, "progress_replay_duplicated")
        checkSafe(store.searchVisible("正在思考").count == 0L, "progress_polluted_conversation_search")
        val other = store.create("独立投影测试")
        checkSafe(runCatching { store.acceptActivityPage("fixture-run", other.sessionId, 3, emptyList()) }.isFailure,
            "progress_run_target_changed")
        store.close()
        val reopened = ConversationStore(context)
        checkSafe(reopened.projection(session).messages == messages && reopened.activityCursors()["fixture-run"] == 3L,
            "progress_sqlite_reopen_failed")
        var rejected = false
        try { reopened.acceptActivityPage("fixture-run", session, 2, events) } catch (_: IllegalArgumentException) { rejected = true }
        checkSafe(rejected && reopened.projection(session).messages == messages, "progress_cursor_regression_accepted")
        reopened.close()
        val oldRoot = File(output, "old-ui-schema").apply { mkdirs() }
        val oldUi = File(oldRoot, "ui").apply { mkdirs() }
        android.database.sqlite.SQLiteDatabase.openOrCreateDatabase(File(oldUi, "conversations.sqlite3"), null).use { db ->
            db.execSQL("CREATE TABLE ui_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
            db.execSQL("CREATE TABLE ui_conversations(session_id TEXT PRIMARY KEY,sequence TEXT NOT NULL,label TEXT NOT NULL," +
                "hidden INTEGER NOT NULL DEFAULT 0,draft TEXT NOT NULL DEFAULT '',scroll_y INTEGER NOT NULL DEFAULT 0," +
                "follow_bottom INTEGER NOT NULL DEFAULT 1,message_offset INTEGER NOT NULL DEFAULT 0,created_at INTEGER NOT NULL)")
            db.execSQL("CREATE TABLE ui_messages(session_id TEXT NOT NULL REFERENCES ui_conversations(session_id)," +
                "position INTEGER NOT NULL,role TEXT NOT NULL,text TEXT NOT NULL,is_error INTEGER NOT NULL,truncated INTEGER NOT NULL,PRIMARY KEY(session_id,position))")
            db.execSQL("CREATE TABLE ui_deliveries(response_id TEXT PRIMARY KEY,session_id TEXT NOT NULL REFERENCES ui_conversations(session_id))")
            db.execSQL("INSERT INTO ui_meta VALUES ('next_sequence','1'),('selected_session','android-local-main'),('display_percent','100')")
            db.execSQL("INSERT INTO ui_conversations(session_id,sequence,label,created_at) VALUES ('android-local-main','0','保留会话',1)")
            db.execSQL("INSERT INTO ui_messages VALUES ('android-local-main',1,'HUB','保留正文',0,0)")
            db.version = 1
        }
        val oldContext = object : ContextWrapper(targetContext) { override fun getFilesDir(): File = oldRoot }
        val migrated = ConversationStore(oldContext)
        val preserved = migrated.projection("android-local-main")
        checkSafe(preserved.metadata.label == "保留会话" && preserved.messages.single().text == "保留正文" &&
            preserved.messages.single().progress == null, "old_preview_schema_not_preserved")
        migrated.acceptActivityPage("new-projection", "android-local-main", 3, events)
        checkSafe(migrated.projection("android-local-main").messages.size == 4, "migrated_progress_write_failed")
        migrated.close()
        val invalid = JSONObject(fixtures[1].toString()).apply { remove("tool_call_id") }
        checkSafe(runCatching { ChatProgress.from(invalid) }.isFailure, "tool_without_identity_accepted")
        checkSafe(ActivityPresentation.phaseLabel("calling_model") == R.string.status_thinking &&
            ActivityPresentation.phaseLabel("executing_tool") == R.string.status_executing_tool &&
            ActivityPresentation.phaseLabel("persisting") == R.string.status_persisting, "run_phase_flattened")
        checkSafe(ActivityPresentation.pollDelay(4, true, false) == 2000L &&
            ActivityPresentation.pollDelay(4, false, false) == 4000L &&
            ActivityPresentation.pollDelay(4, true, true) == 750L, "active_poll_budget_wrong")
        onMain {
            val current = activity.get() ?: throw Failure("activity_missing")
            val add = current.javaClass.getDeclaredMethod("addMessage", ChatMessage::class.java).apply { isAccessible = true }
            messages.forEach { add.invoke(current, it) }
            val container = current.javaClass.getDeclaredField("messages").apply { isAccessible = true }.get(current) as ViewGroup
            val group = container.getChildAt(container.childCount - 1) as ChatProgressGroupView
            checkSafe(group.recordCount == 3 && !group.isExpanded, "consecutive_progress_not_grouped")
            add.invoke(current, ChatMessage(MessageRole.HUB, "测试展示：工具结果之后的实际回复。"))
            add.invoke(current, messages.first())
            add.invoke(current, ChatMessage(MessageRole.USER, "测试展示：新的用户输入。"))
            add.invoke(current, messages.last())
            val groups = descendants(container).filterIsInstance<ChatProgressGroupView>().toList()
            checkSafe(groups.map { it.recordCount } == listOf(3, 1, 1), "input_output_did_not_separate_progress_groups")
            val removal = ChatProgressGroupView(current, UiDisplayProfile.resolve(100), android.graphics.Color.GRAY, android.graphics.Color.RED)
            messages.forEach(removal::append)
            checkSafe(removal.removeOldest() == 0 && removal.recordCount == 2, "collapsed_partial_trim_removed_group")
            removal.getChildAt(0).performClick()
            removal.removeOldest()
            checkSafe(removal.recordCount == 1 && removal.isExpanded, "expanded_partial_trim_wrong")
            (current.javaClass.getDeclaredField("emptyConversation").apply { isAccessible = true }.get(current) as View).visibility = View.GONE
            (tag("chat:scroll") as android.widget.ScrollView).post { (tag("chat:scroll") as android.widget.ScrollView).fullScroll(View.FOCUS_DOWN) }
        }
        screenshot("activity-collapsed")
        onMain {
            val row = tag("chat:progress:group") as ViewGroup
            checkSafe(row.getChildAt(1).visibility == View.GONE, "progress_detail_not_folded")
            row.getChildAt(0).performClick()
            checkSafe(row.getChildAt(1).visibility == View.VISIBLE, "progress_detail_not_expandable")
        }
        screenshot("activity-expanded")
        report.put("progress_fixture_projection_only", true).put("progress_durable_deduplication", true)
            .put("progress_native_fold_expand", true).put("original_phase_labels", true).put("adaptive_active_poll_intervals", true)
            .put("old_ui_schema_upgrade_preserves_text", true).put("progress_not_keyword_body", true).put("progress_run_session_fixed", true)
            .put("consecutive_progress_single_group", true).put("input_output_group_boundaries", true)
            .put("partial_group_trim_preserves_remaining", true)
        if (measureResources) sampleIdleResources()
    }

    private fun verifyOrderedPolling() = onMain {
        val isolated = object : ContextWrapper(targetContext) {
            override fun getFilesDir(): File = File(output, "ordered-poll-owner").apply { mkdirs() }
        }
        val type = Class.forName("com.yichen.android.HubOwner")
        val owner = type.getDeclaredConstructor(android.content.Context::class.java).apply { isAccessible = true }.newInstance(isolated)
        val store = type.getDeclaredField("conversationStore").apply { isAccessible = true }.get(owner) as ConversationStore
        val session = store.selected().sessionId
        val apply = type.getDeclaredMethod("applyPoll", JSONObject::class.java).apply { isAccessible = true }
        fun tool(position: Int) = JSONObject().put("position", position).put("event_id", "tool-$position")
            .put("item", JSONObject().put("kind", "status").put("phase", "tool_call").put("status", "progress")
                .put("tool_name", "fixture.tool.$position").put("tool_call_id", "fixture-call-$position").put("text", "工具 $position"))
        fun marker(position: Int, id: String) = JSONObject().put("position", position).put("response_id", id)
        fun delivery(id: String, text: String, kind: String = "progress") = JSONObject()
            .put("response_id", id).put("consumer_id", "fixture-consumer").put("lease_id", "fixture-lease-$id")
            .put("response", JSONObject().put("response_id", id).put("run_id", "fixture-stream-run").put("kind", kind)
                .put("created_at", if (kind == "final") "2000-01-01T00:00:00Z" else "2099-01-01T00:00:00Z")
                .put("reply_target", JSONObject().put("address", JSONObject().put("session_id", session)))
                .put("items", org.json.JSONArray().put(JSONObject().put("kind", "text").put("text", text))))
        fun poll(cursor: Int, more: Boolean, entries: org.json.JSONArray, replies: org.json.JSONArray) = JSONObject()
            .put("deliveries", replies).put("runs", org.json.JSONArray()).put("activity", org.json.JSONArray().put(
                JSONObject().put("run_id", "fixture-stream-run").put("session_id", session).put("cursor", cursor)
                    .put("more", more).put("items", entries)))
        store.append(session, listOf(ChatMessage(MessageRole.SYSTEM, "未配置渠道的本地错误", true),
            ChatMessage(MessageRole.USER, "配置后继续输入")))
        apply.invoke(owner, poll(6, true, org.json.JSONArray().put(tool(1)).put(tool(2)).put(marker(3, "reply-a"))
            .put(tool(4)).put(marker(5, "reply-final")).put(tool(6)),
            org.json.JSONArray().put(delivery("reply-a", "工具之间的插话")).put(delivery("reply-final", "正式回复", "final"))))
        val first = listOf("未配置渠道的本地错误", "配置后继续输入", "工具 1", "工具 2", "工具之间的插话", "工具 4", "正式回复", "工具 6")
        checkSafe(store.projection(session).messages.map { it.text } == first, "same_poll_tool_reply_order_wrong")
        checkSafe(store.activityCursors()["fixture-stream-run"] == 6L, "ordered_cursor_not_durable")
        val backlog = type.getDeclaredField("activityBacklogRuns").apply { isAccessible = true }.get(owner) as Set<*>
        checkSafe("fixture-stream-run" in backlog, "final_ack_backlog_not_retained")
        store.append(session, listOf(ChatMessage(MessageRole.USER, "轮询之间的用户插话")))
        apply.invoke(owner, poll(7, false, org.json.JSONArray().put(tool(7)), org.json.JSONArray()))
        checkSafe("fixture-stream-run" !in backlog, "drained_run_backlog_not_released")
        // An ACK retry has no new source event and must not append another body.
        apply.invoke(owner, poll(7, false, org.json.JSONArray().put(JSONObject().put("response_id", "reply-final").put("anchor_missing", true)),
            org.json.JSONArray().put(delivery("reply-final", "正式回复", "final"))))
        val expected = first + listOf("轮询之间的用户插话", "工具 7")
        checkSafe(store.projection(session).messages.map { it.text } == expected, "delivery_retry_or_input_order_wrong")
        val database = ConversationStore::class.java.getDeclaredMethod("getDb").apply { isAccessible = true }.invoke(store)
            as android.database.sqlite.SQLiteDatabase
        fun changedRows() = database.rawQuery("SELECT total_changes()", null).use { it.moveToFirst(); it.getLong(0) }
        val beforeEmptyPoll = changedRows()
        apply.invoke(owner, poll(7, false, org.json.JSONArray(), org.json.JSONArray()))
        checkSafe(changedRows() == beforeEmptyPoll, "unchanged_poll_rewrote_ui_metadata")
        store.close()
        val reopened = ConversationStore(object : ContextWrapper(isolated) {
            override fun getFilesDir(): File = File(isolated.filesDir, "ui-locked")
        })
        checkSafe(reopened.projection(session).messages.map { it.text } == expected, "local_error_or_clock_skew_reordered_on_reopen")
        checkSafe(!reopened.acceptDelivery("reply-final", session, listOf(ChatMessage(MessageRole.HUB, "不应重复的正式回复")), emptyList()),
            "persistent_response_dedupe_failed")
        reopened.close()
        report.put("ordered_real_native_apply_poll", true).put("mixed_tool_reply_tool_preserved", true)
            .put("cross_poll_input_preserved", true).put("local_error_clock_skew_reopen_order", true)
            .put("final_ack_trace_backlog_retained", true).put("ordered_projection_isolated_no_domain_writes", true)
            .put("unchanged_activity_poll_no_sql_writes", true)
    }

    private fun verifyUserConversationProjection() = onMain {
        status("user_conversation_native_projection")
        val isolated = object : ContextWrapper(targetContext) {
            override fun getFilesDir(): File = File(output, "user-conversation-projection").apply { mkdirs() }
        }
        val store = ConversationStore(isolated)
        val original = store.selected()
        val trip = store.create("周末安排")
        val work = store.create("工作记录")
        store.append(trip.sessionId, listOf(ChatMessage(MessageRole.USER, "周六去看展")))
        store.append(work.sessionId, listOf(ChatMessage(MessageRole.USER, "整理本周报告")))
        store.saveViewport(trip.sessionId, "明天下午", 12, false)
        store.select(trip.sessionId)
        checkSafe(store.projection(trip.sessionId).draft == "明天下午" &&
            store.projection(trip.sessionId).messages.single().text == "周六去看展", "user_switch_lost_draft_or_body")
        store.rename(trip.sessionId, "新的显示名")
        checkSafe(store.find(trip.sessionId)!!.sequence == trip.sequence && store.find(trip.sessionId)!!.label == "新的显示名",
            "user_rename_changed_backend_target")
        store.hide(trip.sessionId, "新对话")
        store.setWorkModeOverride(work.sessionId, "2")
        checkSafe(store.workModeOverride(work.sessionId) == "2" && store.workModeOverride(trip.sessionId) == null,
            "work_mode_override_leaked_across_conversations")
        checkSafe(store.acceptDelivery("late-hidden-reply", trip.sessionId, listOf(ChatMessage(MessageRole.HUB, "迟到的答复"))),
            "hidden_conversation_rejected_original_reply")
        checkSafe(store.visible().none { it.sessionId == trip.sessionId } &&
            store.projection(trip.sessionId).messages.last().text == "迟到的答复", "hidden_late_reply_reexposed_conversation")
        store.hide(work.sessionId, "新对话")
        val replacement = store.hide(original.sessionId, "新对话")
        checkSafe(store.visibleCount() == 1L && replacement.sessionId !in setOf(original.sessionId, trip.sessionId, work.sessionId) &&
            store.projection(replacement.sessionId).messages.isEmpty(), "all_hidden_failed_to_create_empty_chat")
        store.append(replacement.sessionId, (0..224).map { ChatMessage(MessageRole.USER, "记录 $it") })
        val projection = store.projection(replacement.sessionId)
        checkSafe(projection.messages.size == 200 && projection.messageOffset == 25L && projection.messages.first().text == "记录 25" &&
            projection.messages.last().text == "记录 224", "preview_limit_or_position_wrong")
        store.close()
        val reopened = ConversationStore(isolated)
        checkSafe(reopened.workModeOverride(work.sessionId) == "2" && reopened.projection(work.sessionId).workModeOverride == "2",
            "work_mode_override_not_persisted")
        reopened.setWorkModeOverride(work.sessionId, null)
        checkSafe(reopened.workModeOverride(work.sessionId) == null, "work_mode_default_did_not_clear_override")
        checkSafe(reopened.selected().sessionId == replacement.sessionId && reopened.find(trip.sessionId)!!.hidden &&
            !reopened.acceptDelivery("late-hidden-reply", trip.sessionId, listOf(ChatMessage(MessageRole.HUB, "不得重复"))),
            "user_reopen_lost_hidden_or_delivery_dedupe")
        val next = reopened.create("继续对话")
        checkSafe(java.math.BigInteger(next.sequence) > java.math.BigInteger(replacement.sequence), "conversation_number_reused")
        reopened.close()
        report.put("user_native_projection", JSONObject().put("switch_draft", true).put("rename_display_only", true)
            .put("hidden_late_response_original_target", true).put("all_hidden_empty_chat", true)
            .put("preview_200_absolute_offset", true).put("reopen_dedupe", true).put("monotonic_id", true)
            .put("user_database_modified", false).put("domain_memory_deleted", false))
    }

    private fun verifyPet() {
        status("original_xiaochen_mobile_lifecycle")
        report.put("original_pet", MobilePetProjectionProbe.run(current(), ::screenshot))
    }

    private fun sampleIdleResources() {
        status("idle_process_resource_sample")
        fun idleState(): JSONObject = onMain {
            val owner = current().javaClass.getDeclaredField("owner").apply { isAccessible = true }.get(current())
            fun flag(name: String) = owner.javaClass.getDeclaredField(name).apply { isAccessible = true }.getBoolean(owner)
            val needsPoll = owner.javaClass.getDeclaredMethod("needsPoll").apply { isAccessible = true }.invoke(owner) as Boolean
            JSONObject().put("poll_required", needsPoll).put("owner_ready", flag("ready"))
                .put("execution_poll", flag("executionNeedsPoll")).put("component_busy", flag("componentBusy"))
        }
        fun memory(): JSONObject {
            val info = android.os.Debug.MemoryInfo()
            android.os.Debug.getMemoryInfo(info)
            val runtime = Runtime.getRuntime()
            return JSONObject().put("pss_kib", info.totalPss).put("private_dirty_kib", info.totalPrivateDirty)
                .put("native_heap_bytes", android.os.Debug.getNativeHeapAllocatedSize())
                .put("java_heap_used_bytes", runtime.totalMemory() - runtime.freeMemory())
        }
        val state = idleState()
        checkSafe(!state.getBoolean("poll_required") && !state.getBoolean("execution_poll") &&
            !state.getBoolean("component_busy"), "resource_sample_not_idle")
        val before = memory()
        val elapsed = android.os.SystemClock.elapsedRealtime()
        val cpu = android.os.Process.getElapsedCpuTime()
        Thread.sleep(20000)
        val cpuDelta = android.os.Process.getElapsedCpuTime() - cpu
        val duration = android.os.SystemClock.elapsedRealtime() - elapsed
        val afterState = idleState()
        checkSafe(!afterState.getBoolean("poll_required") && !afterState.getBoolean("execution_poll") &&
            !afterState.getBoolean("component_busy"), "resource_sample_changed_to_active")
        report.put("idle_resource_sample", JSONObject().put("duration_ms", duration).put("cpu_ms", cpuDelta)
            .put("single_core_cpu_percent", cpuDelta * 100.0 / duration).put("before", before).put("after", memory())
            .put("start_state", state).put("end_state", afterState).put("pid", android.os.Process.myPid())
            .put("scope", "emulator_single_instrumented_process_after_login_and_native_score_no_model_or_cognition_task")
            .put("excludes", "webview_child_processes_peak_workload_real_phone_power_and_battery"))
    }

    private fun inspectReadOnly(governanceBefore: JSONObject? = null) {
        val bridge = Python.getInstance().getModule("android_bridge")
        val governance = JSONObject(bridge.callAttr("governance_status").toString())
        if (governanceBefore == null) {
            checkSafe(!governance.optBoolean("beichen_core_enabled"), "unexpected_core_admin_enabled")
            report.put("core_admin_unchanged_false", true)
        } else {
            // A retained install may already have the core enabled. Verify preservation, not a reset.
            val fields = listOf("person_id", "governance_revision", "beichen_core_enabled", "tool_auto_approve")
            checkSafe(fields.all { !governanceBefore.isNull(it) && !governance.isNull(it) &&
                governanceBefore.get(it) == governance.get(it) }, "release_020.governance_changed")
            report.put("planning_release_governance_unchanged", true)
        }
        report.put("formal_ready", JSONObject(bridge.callAttr("identity_status").toString()).optBoolean("formal_ready"))
    }

    private fun verifyWorkbenchReadOnly() {
        status("workbench_original_readonly_list_once")
        checkSafe(onMain { identity().optString("auth_method") == "password" },
            "workbench_readonly.normal_password_required")
        val code = context.assets.open("workbench_readonly_probe.py").bufferedReader().use { it.readText() }
        val python = Python.getInstance()
        val namespace = python.getModule("builtins").callAttr("dict")
        python.getModule("builtins").callAttr("exec", code, namespace)
        val result = JSONObject(namespace.callAttr("get", "run").callAttr("__call__").toString())
        report.put("workbench_readonly_diagnostic", result)
        checkSafe(result.optBoolean("ok"), "workbench_readonly.read_failed")
    }

    private fun petSafFailureMetadata(): JSONObject = try {
        onMain {
            val controller = property(current(), "petController") ?: throw Failure("pet_saf.original_controller_missing")
            val request = property(controller, "pending")
            val notice = property(controller, "notice") as? Int
            val prepared = request?.let { property(it, "prepared") as? PetLibrary.Prepared }
            JSONObject().put("source", "original_controller_safe_state")
                .put("pending", request != null).put("received", request?.let { property(it, "received") } ?: JSONObject.NULL)
                .put("cancelled", request?.let { (property(it, "cancelled") as AtomicBoolean).get() } ?: JSONObject.NULL)
                .put("prepared", prepared != null).put("decoded", prepared?.decoded ?: JSONObject.NULL)
                .put("notice_resource", notice?.let { targetContext.resources.getResourceEntryName(it) } ?: JSONObject.NULL)
                .put("controlled_fixture_listed", (property(controller, "choices") as List<*>).contains("fixture-complete-v2-saf-r02"))
                .put("prior_controlled_fixture_listed", (property(controller, "choices") as List<*>).contains("fixture-complete-v2"))
                .put("settings_route_present", (property(current(), "navigation") as List<*>).lastOrNull() == "avatar")
                .put("content_saved", false)
        }
    } catch (_: Throwable) { JSONObject().put("capture_failed", true) }

    private fun verifyPetSaf() {
        status("pet_saf_original_main_complete_v2_only")
        val authMethod = onMain {
            val state = identity()
            checkSafe(state.optBoolean("authenticated") && state.optBoolean("formal_ready") &&
                state.optString("auth_method") in setOf("password", "protected_resume"),
                "pet_saf.original_main_authentication_required")
            state.optString("auth_method")
        }
        val fixtureId = "fixture-complete-v2-saf-r02"
        val fixtureFile = "yichen-maintenance-complete-v2-saf-r02.zip"
        val manifestHash = "5c3863a8c86a9013c3bc209e8854196019fcf5668c277ee22457014754e1fc21"
        val atlasHash = "229776c95771cd7e06ffb6207081bc83dfe75744dcbd239fd0cf741811c892df"
        onMain { click("nav:home"); click("nav:settings"); click("setting:framework"); click("setting:avatar") }
        val controller = onMain { property(current(), "petController") as? MobilePetController }
            ?: throw Failure("pet_saf.original_controller_missing")
        fun choices() = (property(controller, "choices") as List<*>).map { it as String }
        fun pending() = property(controller, "pending") ?: throw Failure("pet_saf.original_ticket_missing")
        fun library(request: Any) = (property(request, "library") as MobilePetLibrary).library
        fun originalBefore(request: Any) = property(request, "before") as PetLibrary.Snapshot
        fun exactFixture(entry: PetLibrary.Entry) = entry.id == fixtureId && entry.manifestBytes == 187L &&
            entry.manifestSha256 == manifestHash && entry.atlasBytes == 2225636L && entry.atlasSha256 == atlasHash
        val originalChoice = onMain {
            checkSafe(property(controller, "pending") == null && tag("pet:import").isEnabled,
                "pet_saf.original_library_unavailable")
            val values = choices()
            checkSafe(fixtureId !in values, "pet_saf.fixture_id_already_present")
            values.getOrNull((tag("pet:selection") as android.widget.Spinner).selectedItemPosition)
                ?: throw Failure("pet_saf.original_selection_unknown")
        }
        fun selectFixtureFile() {
            status("pet_saf_waiting_for_original_downloads_filename")
            var fileNode: AccessibilityNodeInfo? = null
            await(180, "pet_saf.original_documents_ui_fixture_not_visible") {
                testAutomation.rootInActiveWindow?.let { root ->
                    if (root.packageName?.toString()?.endsWith(".documentsui") != true) return@let false
                    val matches = accessNodes(root).filter {
                        it.isVisibleToUser && it.text?.toString() == fixtureFile
                    }.toList()
                    if (matches.size != 1) return@let false
                    fileNode = matches.single(); true
                } == true
            }
            var node = fileNode ?: throw Failure("pet_saf.original_file_row_missing")
            while (!node.isClickable) {
                val parent = node.parent ?: throw Failure("pet_saf.original_file_row_not_clickable")
                checkSafe(parent.packageName?.toString()?.endsWith(".documentsui") == true,
                    "pet_saf.original_file_row_owner_changed")
                node = parent
            }
            checkSafe(node.performAction(AccessibilityNodeInfo.ACTION_CLICK), "pet_saf.original_file_selection_failed")
            waitForIdleSync()
        }
        val firstRequest = onMain { click("pet:import"); pending() }
        val before = onMain { originalBefore(firstRequest) }
        checkSafe(before.selected == originalChoice && before.entries.none { it.id == fixtureId },
            "pet_saf.original_catalog_changed_before_selection")
        val originalLibrary = onMain { library(firstRequest) }
        var selectionChanged = false
        var selectionRestored = true
        var finalVerified = false
        try {
            selectFixtureFile()
            await(90, "pet_saf.original_import_not_committed") { onMain {
                property(controller, "pending") == null && property(firstRequest, "received") == true &&
                    property(controller, "notice") == R.string.ui_pet_library_added && tag("pet:selection").isEnabled
            } }
            val added = originalLibrary.snapshot()
            checkSafe(added.revision == before.revision + 1 && added.selected == before.selected &&
                added.enabled == before.enabled && added.entries.filter { it.id != fixtureId } == before.entries &&
                added.entries.singleOrNull { it.id == fixtureId }?.let(::exactFixture) == true,
                "pet_saf.original_import_metadata_mismatch")
            onMain {
                val index = choices().indexOf(fixtureId)
                checkSafe(index > 0, "pet_saf.original_fixture_choice_missing")
                selectionChanged = true; selectionRestored = false
                (tag("pet:selection") as android.widget.Spinner).setSelection(index)
            }
            await(15, "pet_saf.original_selection_not_committed") {
                originalLibrary.snapshot().selected == fixtureId
            }
            val selected = originalLibrary.snapshot()
            checkSafe(selected.revision == added.revision + 1 && selected.enabled == before.enabled && selected.entries == added.entries,
                "pet_saf.original_selection_changed_other_metadata")
            val replacementRequest = onMain { click("pet:import"); pending() }
            checkSafe(onMain { originalBefore(replacementRequest) } == selected,
                "pet_saf.original_replacement_base_changed")
            selectFixtureFile()
            await(90, "pet_saf.original_replacement_confirmation_missing") { onMain {
                property(controller, "pending") === replacementRequest && property(replacementRequest, "received") == true &&
                    (property(controller, "dialog") as? android.app.AlertDialog)?.isShowing == true
            } }
            checkSafe(originalLibrary.snapshot() == selected, "pet_saf.replacement_published_before_confirmation")
            onMain {
                val prepared = property(replacementRequest, "prepared") as? PetLibrary.Prepared
                    ?: throw Failure("pet_saf.original_replacement_candidate_missing")
                checkSafe(prepared.decoded && prepared.material.manifest.id == fixtureId &&
                    prepared.material.manifestSha256 == manifestHash && prepared.material.atlasSha256 == atlasHash,
                    "pet_saf.original_replacement_candidate_not_controlled_v2")
                val dialog = property(controller, "dialog") as android.app.AlertDialog
                val positive = dialog.getButton(android.content.DialogInterface.BUTTON_POSITIVE)
                checkSafe(positive.text.toString() == targetContext.getString(R.string.ui_pet_library_replace) &&
                    positive.isEnabled && positive.performClick(), "pet_saf.original_confirmation_not_clicked")
            }
            await(30, "pet_saf.original_replacement_not_committed") { onMain {
                property(controller, "pending") == null && property(controller, "notice") == R.string.ui_pet_library_replaced
            } }
            val replaced = originalLibrary.snapshot()
            checkSafe(replaced.revision == selected.revision + 1 && replaced.enabled == before.enabled &&
                replaced.selected == fixtureId && replaced.entries.filter { it.id != fixtureId } == before.entries &&
                replaced.entries.singleOrNull { it.id == fixtureId }?.let {
                    exactFixture(it) && it.materialId != added.entries.single { old -> old.id == fixtureId }.materialId
                } == true, "pet_saf.original_replacement_metadata_mismatch")
            finalVerified = true
        } finally {
            if (selectionChanged) {
                val state = originalLibrary.snapshot()
                val restorable = onMain { (property(current(), "navigation") as List<*>).lastOrNull() == "avatar" &&
                    property(controller, "pending") == null &&
                    tag("pet:selection").isEnabled && originalChoice in choices() } &&
                    state.enabled == before.enabled && state.selected == fixtureId &&
                    state.entries.filter { it.id != fixtureId } == before.entries &&
                    state.entries.singleOrNull { it.id == fixtureId }?.let(::exactFixture) == true
                if (restorable) {
                    onMain { (tag("pet:selection") as android.widget.Spinner).setSelection(choices().indexOf(originalChoice)) }
                    await(15, "pet_saf.original_selection_restore_not_committed") {
                        originalLibrary.snapshot().selected == originalChoice
                    }
                    val restored = originalLibrary.snapshot()
                    checkSafe(restored.revision == state.revision + 1 && restored.enabled == state.enabled &&
                        restored.entries == state.entries, "pet_saf.selection_restore_changed_other_metadata")
                    selectionRestored = true
                } else {
                    selectionRestored = state.selected == originalChoice && state.enabled == before.enabled &&
                        state.entries.filter { it.id != fixtureId } == before.entries &&
                        state.entries.singleOrNull { it.id == fixtureId }?.let(::exactFixture) == true
                    report.put("pet_saf_selection_restore_skipped", !selectionRestored)
                }
            }
            report.put("pet_saf_selection_restored", selectionRestored)
        }
        checkSafe(finalVerified, "pet_saf.incomplete")
        checkSafe(selectionRestored, "pet_saf.selection_restore_skipped_concurrent_change")
        report.put("pet_saf", JSONObject().put("original_main_navigation", true)
            .put("original_main_authenticated", true).put("auth_method", authMethod)
            .put("actual_documents_ui_selection_count", 2).put("complete_v2_fixture_metadata_verified", true)
            .put("original_import_committed", true).put("original_selection_committed", true)
            .put("original_replacement_confirmation", true).put("replacement_committed_only_after_confirmation", true)
            .put("original_user_entries_unchanged", true).put("enabled_setting_unchanged", true)
            .put("original_selection_restored", true).put("fixture_retained", true)
            .put("user_packages_deleted", false).put("screenshots_saved", false).put("paid_calls", 0))
        onMain { repeat(4) { click("nav:back") }; click("nav:home") }
    }

    private fun verifyStarReadOnly() {
        status("star_readonly_original_main_navigation")
        val authMethod = onMain {
            val state = identity()
            checkSafe(state.optBoolean("authenticated") && state.optBoolean("formal_ready") &&
                state.optString("auth_method") in setOf("password", "protected_resume"),
                "star_readonly.original_main_authentication_required")
            state.optString("auth_method")
        }
        val bridge = Python.getInstance().getModule("android_bridge")
        fun diagnostics() = JSONObject(bridge.callAttr("status", true).toString())
        fun localOnly(value: JSONObject): Boolean {
            val runtime = value.getJSONObject("runtime")
            return !runtime.getBoolean("present") || (runtime.opt("local_only") == true &&
                !runtime.getBoolean("cleanup_unknown") && !runtime.getBoolean("close_failed"))
        }
        val before = diagnostics()
        val governanceBefore = JSONObject(bridge.callAttr("governance_status").toString())
        checkSafe(localOnly(before) && onMain {
            property(ownerCall("snapshot")!!, "runtimeConnected") == false
        }, "star_readonly.execution_runtime_present")
        fun requireTitle(pageKey: String, title: Int) {
            val page = tag("page:$pageKey") as ViewGroup
            val header = page.getChildAt(0)
            checkSafe(descendants(header).any { it is TextView && it.text.toString() == targetContext.getString(title) },
                "star_readonly.original_title_missing")
        }
        fun requireNotice(key: String, resource: Int) {
            checkSafe((tag(key) as TextView).text.toString() == targetContext.getString(resource),
                "star_readonly.exact_notice_missing")
        }
        fun awaitBrowser(): MemoryBrowserPage {
            await(45, "star_readonly.original_query_unreadable") { onMain {
                val page = tag("memory-browser:page") as MemoryBrowserPage
                if (property(page, "pending") != false || property(page, "loaded") != true ||
                    !tag("memory-browser:search").isEnabled) return@onMain false
                descendants(property(page, "body") as View).any {
                    (it.tag as? String)?.startsWith("memory-browser:record:") == true ||
                        (it is TextView && it.text.toString() == targetContext.getString(R.string.ui_memory_empty))
                }
            } }
            return onMain { tag("memory-browser:page") as MemoryBrowserPage }
        }
        onMain { click("nav:home"); click("nav:settings"); click("setting:beichen"); click("setting:memory") }
        await(45, "star_readonly.original_manual_binding_unreadable") { onMain {
            val page = tag("formal:page") as FormalMemoryPage
            property(page, "pending") == false && property(page, "loaded") == true &&
                (property(page, "manual") as? JSONObject)?.let {
                    it.opt("ready") is Boolean && it.opt("coordinator_initialized") is Boolean &&
                        (if (it.getBoolean("ready")) it.isNull("reason_code") else it.optString("reason_code") in setOf(
                            "xingshi.formal.runtime_not_configured", "xingshi.formal.runtime_not_running",
                            "xingshi.formal.model_runtime_not_running")) &&
                        !it.optBoolean("automatic_organizing") &&
                        it.getJSONArray("supported_manual_kinds").let { kinds ->
                            (0 until kinds.length()).map { index -> kinds.getString(index) }.toSet() ==
                                FormalMemoryUiContract.kinds.toSet() && kinds.length() == 6
                        }
                } == true
        } }
        val manualExecutionReady = onMain { (property(tag("formal:page"), "manual") as JSONObject).getBoolean("ready") }
        val manualBefore = onMain {
            requireNotice("memory:subjective-notice", R.string.ui_memory_subjective_notice)
            val page = tag("formal:page") as FormalMemoryPage
            checkSafe(descendants(page).none { it is EditText }, "star_readonly.manual_time_input_present")
            checkSafe(FormalMemoryUiContract.kinds.size == 6 && FormalMemoryUiContract.kinds.all {
                page.findViewWithTag<View>("formal:start:$it")?.isShown == true
            }, "star_readonly.six_manual_entries_missing")
            checkSafe(descendants(page).count { (it.tag as? String)?.startsWith("formal:start:") == true } == 6,
                "star_readonly.unexpected_manual_entry")
            listOf(property(page, "runId"), property(page, "pendingEnqueue"), property(page, "needsReconcile"))
        }
        onMain { click("setting:memory_browser") }
        awaitBrowser()
        onMain {
            requireTitle("memory_browser", R.string.ui_memory_library)
            val page = tag("memory-browser:page") as MemoryBrowserPage
            checkSafe(page.findViewWithTag<View>("memory-browser:dataset") == null &&
                property(page, "dataset") == "formal_memory", "star_readonly.library_not_m01_only")
            click("nav:back")
        }
        var projectedRows = 0
        for ((dataset, title) in listOf(
            "event_records" to R.string.ui_memory_events,
            "cognition_records" to R.string.ui_memory_cognition_read_only,
            "temporary_knowledge" to R.string.ui_memory_knowledge_read_only,
            "weekly_journals" to R.string.ui_memory_weekly_read_only,
            "monthly_journals" to R.string.ui_memory_monthly_read_only,
            "yearly_journals" to R.string.ui_memory_yearly_read_only,
        )) {
            onMain { click("setting:memory_browser:$dataset") }
            val page = awaitBrowser()
            onMain {
                requireTitle("memory_browser", title)
                checkSafe(property(page, "fixedDataset") == dataset && property(page, "dataset") == dataset &&
                    property(page, "maintenanceAllowed") == false, "star_readonly.fixed_dataset_not_bound")
                checkSafe(listOf("memory-browser:dataset", "memory-browser:maintain", "memory-browser:history").all {
                    page.findViewWithTag<View>(it) == null
                }, "star_readonly.subjective_mutation_or_selector_present")
                checkSafe(descendants(page).filterIsInstance<EditText>().all { it.tag == "memory-browser:query" },
                    "star_readonly.subjective_editor_present")
                projectedRows += descendants(property(page, "body") as View).count {
                    (it.tag as? String)?.startsWith("memory-browser:record:") == true
                }
                click("nav:back")
            }
        }
        onMain {
            click("setting:cognition_backup")
            requireTitle("cognition_backup", R.string.ui_cognition_backup_title)
            val source = (tag("page:cognition_backup") as ViewGroup).findViewWithTag<TextView>("cognition:source")
            checkSafe((tag("cognition:status") as TextView).text.toString() == targetContext.getString(R.string.ui_cognition_backup_notice) &&
                source != null && source.visibility == View.GONE &&
                source.text.toString() == targetContext.getString(R.string.ui_identity_file_none),
                "star_readonly.migration_not_pristine")
            checkSafe(tag("cognition:export").isEnabled && tag("cognition:import").isEnabled &&
                descendants(tag("page:cognition_backup")).none { it.tag == "cognition:preview" && it.isShown },
                "star_readonly.migration_original_controls_missing")
            click("nav:back"); click("nav:back")
            click("setting:social_directory")
            requireNotice("social:directory-notice", R.string.ui_social_natural_language_notice)
        }
        awaitBrowser()
        onMain {
            click("nav:back"); click("setting:social_governance")
            requireNotice("social:governance-notice", R.string.ui_social_natural_language_notice)
            click("nav:back"); click("setting:memory")
        }
        onMain {
            val page = tag("formal:page") as FormalMemoryPage
            checkSafe(manualBefore == listOf(property(page, "runId"), property(page, "pendingEnqueue"), property(page, "needsReconcile")),
                "star_readonly.manual_execution_state_changed")
        }
        val after = diagnostics()
        val governanceAfter = JSONObject(bridge.callAttr("governance_status").toString())
        for (key in listOf("person_id", "governance_revision", "beichen_core_enabled", "tool_auto_approve")) {
            checkSafe(governanceBefore.has(key) && governanceAfter.has(key) && governanceBefore.get(key) == governanceAfter.get(key),
                "star_readonly.governance_changed")
        }
        checkSafe(localOnly(after) && before.getJSONObject("identity").get("generation") ==
            after.getJSONObject("identity").get("generation") && onMain {
                property(ownerCall("snapshot")!!, "runtimeConnected") == false
            }, "star_readonly.execution_or_identity_changed")
        report.put("star_readonly", JSONObject().put("original_main_navigation", true)
            .put("original_main_authenticated", true).put("auth_method", authMethod)
            .put("manual_snapshot_readable", true).put("manual_execution_ready", manualExecutionReady)
            .put("manual_entry_count", 6).put("manual_time_input_count", 0).put("manual_execution_state_unchanged", true)
            .put("fixed_dataset_page_count", 6).put("projected_row_count", projectedRows)
            .put("exact_memory_notice", true).put("exact_social_notice_count", 2)
            .put("migration_ui_only", true).put("governance_unchanged", true).put("local_only_runtime", true)
            .put("content_saved", false).put("screenshots_saved", false).put("paid_calls", 0))
        onMain { repeat(4) { click("nav:back") }; click("nav:home") }
    }

    private fun verifyMemoryBrowser(readProductionBatch: Boolean = true) {
        status("memory_browser_registered_read_only")
        checkSafe(onMain { property(ownerCall("snapshot")!!, "runtimeConnected") == false }, "memory_browser_requires_disconnected_runtime")
        if (readProductionBatch) {
            val code = context.assets.open("memory_browser_device_probe.py").bufferedReader().use { it.readText() }
            val python = Python.getInstance()
            val namespace = python.getModule("builtins").callAttr("dict")
            python.getModule("builtins").callAttr("exec", code, namespace)
            val result = JSONObject(namespace.callAttr("get", "run").callAttr("__call__").toString())
            report.put("memory_browser_registered_read_only", result)
        }
        onMain { click("nav:home"); click("nav:settings"); click("setting:beichen"); click("setting:memory"); click("setting:memory_browser") }
        await(30, "memory_browser_real_page_not_ready") {
            onMain { tag("memory-browser:page").isShown && tag("memory-browser:search").isEnabled }
        }
        waitForIdleSync()
        onMain {
            val root = tag("memory-browser:page") as ViewGroup
            fun hasRecord(view: View): Boolean = (view.tag as? String)?.startsWith("memory-browser:record:") == true ||
                (view is ViewGroup && (0 until view.childCount).any { hasRecord(view.getChildAt(it)) })
            val hasRows = hasRecord(root)
            checkSafe(hasRows || descendants(root).filterIsInstance<TextView>().any {
                it.text == targetContext.getString(R.string.ui_memory_empty)
            }, "memory_browser_registered_projection_missing")
            report.put("memory_browser_registered_page_projects_real_rows", hasRows)
        }
        report.put("memory_browser_registered_page_checked", true)
        screenshot("memory-browser-registered")
        onMain { repeat(5) { click("nav:back") } }
        MemoryBrowserViewProbe.verify(current(), this, report) { screenshot(it) }
        inspectReadOnly()
    }

    private fun verifySocialDirectory() {
        status("social_directory_registered_readonly_projection")
        checkSafe(onMain { property(ownerCall("snapshot")!!, "runtimeConnected") == false }, "social_directory_requires_disconnected_runtime")
        val bridge = Python.getInstance().getModule("android_bridge")
        val before = JSONObject(bridge.callAttr("governance_status").toString())
        onMain { click("nav:home"); click("nav:settings"); click("setting:beichen"); click("setting:social_directory") }
        await(30, "social_directory_original_page_not_ready") {
            onMain { tag("memory-browser:page").isShown && tag("memory-browser:search").isEnabled }
        }
        onMain {
            val selector = tag("memory-browser:dataset") as android.widget.Spinner
            checkSafe(selector.count == 2, "social_directory_datasets_not_restricted")
            val page = tag("memory-browser:page") as ViewGroup
            checkSafe(page.findViewWithTag<View>("memory-browser:maintain") == null, "social_directory_mutation_visible")
            fun firstRecord(view: View): View? {
                if ((view.tag as? String)?.startsWith("memory-browser:record:") == true) return view
                if (view is ViewGroup) for (index in 0 until view.childCount) firstRecord(view.getChildAt(index))?.let { return it }
                return null
            }
            val person = firstRecord(page)
            checkSafe(person != null && person.performClick(), "social_directory_registered_person_missing")
        }
        await(30, "social_directory_original_person_detail_not_ready") {
            onMain {
                fun hasPersonDetail(view: View): Boolean {
                    if (view is TextView && view.text.contains("\"person_id\"") && view.text.contains("\"permission_group_id\"")) return true
                    return view is ViewGroup && (0 until view.childCount).any { hasPersonDetail(view.getChildAt(it)) }
                }
                tag("memory-browser:back-list").isEnabled && !tag("memory-browser:dataset").isEnabled &&
                    hasPersonDetail(tag("memory-browser:page"))
            }
        }
        onMain { click("memory-browser:back-list") }
        await(30, "social_directory_person_list_not_restored") { onMain { tag("memory-browser:search").isEnabled } }
        screenshot("social-directory-registered")
        onMain { (tag("memory-browser:dataset") as android.widget.Spinner).setSelection(1) }
        waitForIdleSync()
        await(30, "social_directory_original_organization_query_not_ready") {
            onMain {
                fun hasQueryResult(view: View): Boolean {
                    if ((view.tag as? String)?.startsWith("memory-browser:record:") == true) return true
                    if (view is TextView && view.text == targetContext.getString(R.string.ui_memory_empty)) return true
                    return view is ViewGroup && (0 until view.childCount).any { hasQueryResult(view.getChildAt(it)) }
                }
                tag("memory-browser:search").isEnabled && hasQueryResult(tag("memory-browser:page"))
            }
        }
        val after = JSONObject(bridge.callAttr("governance_status").toString())
        for (key in listOf("person_id", "governance_revision", "beichen_core_enabled", "tool_auto_approve")) {
            checkSafe(before.has(key) && after.has(key) && before.get(key) == after.get(key), "social_directory_governance_changed")
        }
        report.put("social_directory_registered_readonly", JSONObject()
            .put("original_module", "memory_browser").put("dataset_count", 2)
            .put("registered_person_query_and_detail", true)
            .put("governance_unchanged", true).put("paid_calls", 0)
            .put("permission_mutation_validated", false).put("admin_management_validated", false))
        onMain { repeat(4) { click("nav:back") } }
        SocialDirectoryViewProbe.verify(current(), this, report, ::screenshot)
        inspectReadOnly()
    }

    private fun accessNodes(node: AccessibilityNodeInfo): Sequence<AccessibilityNodeInfo> = sequence {
        yield(node)
        for (index in 0 until node.childCount) node.getChild(index)?.let { yieldAll(accessNodes(it)) }
    }

    private val testAutomation: android.app.UiAutomation
        get() = getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)

    private fun dialogText(value: String): AccessibilityNodeInfo? = testAutomation.rootInActiveWindow?.let { root ->
        accessNodes(root).firstOrNull { it.isVisibleToUser && it.text?.toString() == value }
    }

    private fun dismissDeviceDialog() {
        val close = dialogText("关闭") ?: dialogText("确定")
        checkSafe(close != null && close.performAction(AccessibilityNodeInfo.ACTION_CLICK), "device_dialog_close_missing")
        waitForIdleSync()
    }

    private fun verifyDevicePermissions() {
        status("device_permission_ui")
        val vault = MobileIdentitySecretStore(targetContext, "channels")
        val reference = "channel.test." + output.name.replace("-", "")
        val expected = "synthetic-test-only-not-a-provider-key".toByteArray(Charsets.UTF_8)
        try {
            val input = expected.copyOf()
            checkSafe(vault.storeNew(reference, input) == 0, "channel_keystore_store_failed")
            checkSafe(input.all { it == 0.toByte() }, "channel_plaintext_input_not_cleared")
            val restored = MobileIdentitySecretStore(targetContext, "channels").loadSecret(reference)
            try { checkSafe(restored.contentEquals(expected), "channel_keystore_readback_mismatch") }
            finally { restored.fill(0) }
            checkSafe(MobileIdentitySecretStore(targetContext).loadSecretResult(reference).secret == null, "channel_identity_vault_not_isolated")
            report.put("channel_keystore", JSONObject(vault.protectionInfo()))
        } finally {
            expected.fill(0)
            checkSafe(vault.deleteSecret(reference) == 0, "channel_keystore_test_cleanup_failed")
        }
        onMain { click("nav:home"); click("nav:settings"); click("setting:framework"); click("setting:device") }
        val grantedBefore = targetContext.checkSelfPermission(android.Manifest.permission.READ_MEDIA_IMAGES) == android.content.pm.PackageManager.PERMISSION_GRANTED
        report.put("images_granted_before", grantedBefore)
        if (!grantedBefore) {
            onMain { click("device:grant-images") }
            var allow: AccessibilityNodeInfo? = null
            await(15, "system_images_dialog_not_shown") {
                allow = testAutomation.rootInActiveWindow?.let { root -> accessNodes(root).firstOrNull {
                    it.viewIdResourceName?.endsWith(":id/permission_allow_all_button") == true && it.isVisibleToUser
                } }
                allow != null
            }
            screenshot("system-images-authorization")
            checkSafe(allow!!.performAction(AccessibilityNodeInfo.ACTION_CLICK), "system_images_grant_click_failed")
        }
        await(10, "images_permission_not_granted") {
            targetContext.checkSelfPermission(android.Manifest.permission.READ_MEDIA_IMAGES) == android.content.pm.PackageManager.PERMISSION_GRANTED
        }
        await(10, "image_state_not_refreshed") {
            onMain { (tag("device:images-state") as TextView).text.toString() == "允许读取全部图片" }
        }
        screenshot("device-permissions-page")
        onMain { click("device:browse-images") }
        await(15, "authorized_gallery_not_opened") { dialogText("已授权图片") != null }
        checkSafe(dialogText("无法读取，请检查当前系统授权") == null, "gallery_query_failed")
        report.put("authorized_gallery_query", true)
        screenshot("authorized-gallery")
        val expectedPhoto = dialogText("yichen-permission-fixture.png")
        if (expectedPhoto != null) {
            checkSafe(expectedPhoto.performAction(AccessibilityNodeInfo.ACTION_CLICK), "gallery_fixture_selection_failed")
            await(15, "gallery_preview_not_ready") { dialogText("关闭") != null }
            checkSafe(dialogText("图片读取失败，请检查授权") == null, "gallery_fixture_read_failed")
            screenshot("authorized-photo-preview")
            report.put("fixture_photo_read", true)
        } else report.put("fixture_photo_read", false)
        dismissDeviceDialog()
        onMain { click("device:grant-directory") }
        await(15, "system_directory_picker_not_shown") {
            testAutomation.rootInActiveWindow?.packageName?.toString()?.contains("documentsui") == true
        }
        screenshot("directory-system-picker")
        // Cancellation must not add grants or manufacture a readable directory.
        testAutomation.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK)
        waitForIdleSync()
        report.put("directory_picker_cancelled", true)
        inspectReadOnly()
    }

    private fun verifyDrawerFixes() {
        val fixture = File(output, "search-fixture").apply { checkSafe(mkdirs(), "search_fixture_directory_failed") }
        val isolated = object : ContextWrapper(targetContext) {
            override fun getFilesDir(): File = fixture
        }
        val store = ConversationStore(isolated)
        val checks = ArrayList<String>()
        fun check(value: Boolean, name: String) { checkSafe(value, name); checks.add(name) }
        try {
            val named = store.create("关键词[%_'星辰]")
            val body = store.create("正文记录")
            store.append(body.sessionId, listOf(ChatMessage(MessageRole.USER, "字面词[%_'星辰] Alpha", false, false),
                ChatMessage(MessageRole.HUB, "字面词[%_'星辰] 第二次", false, false)))
            val hidden = store.create("关键词[%_'星辰] 已隐藏")
            store.append(hidden.sessionId, listOf(ChatMessage(MessageRole.USER, "字面词[%_'星辰]", false, false)))
            store.hide(hidden.sessionId, "新对话")
            store.saveViewport(named.sessionId, "draft-only-marker", 0, true)
            check(store.searchVisible("[%_'星辰]").items.map { it.sessionId }.toSet() == setOf(named.sessionId, body.sessionId), "literal_title_and_body_visible_only")
            check(store.searchVisible("字面词").count == 1L, "matching_messages_do_not_duplicate_conversation")
            check(store.searchVisible("alpha").count == 0L && store.searchVisible("Alpha").count == 1L, "literal_case_sensitive")
            check(store.searchVisible("不存在关键词").count == 0L, "no_fuzzy_or_semantic_match")
            check(store.searchVisible("draft-only-marker").count == 0L, "drafts_not_searched")
            check(runCatching { store.searchVisible(" ") }.isFailure, "blank_not_search_query")
            check(runCatching { store.searchVisible("x".repeat(257)) }.isFailure, "query_length_bounded")
            repeat(101) { store.create("分页标记 $it") }
            val first = store.searchVisible("分页标记")
            val second = store.searchVisible("分页标记", offset = 100)
            check(first.count == 101L && first.items.size == 100 && second.items.size == 1 &&
                first.items.none { it.sessionId == second.items.single().sessionId }, "all_visible_conversations_paginated")
            check(store.searchVisible("分页标记", offset = 99900).offset == 100L, "out_of_range_page_clamped")
            check(store.selected().sessionId == first.items.first().sessionId, "search_does_not_change_selected_conversation")
            store.rename(named.sessionId, "更名后")
            check(store.searchVisible("关键词").count == 0L && store.searchVisible("更名后").count == 1L, "rename_uses_current_display_name")
        } finally { store.close() }
        report.put("isolated_store_checks", org.json.JSONArray(checks)).put("user_store_fixture_written", false)
        val bridge = Python.getInstance().getModule("android_bridge")
        val sidebar = JSONObject(bridge.callAttr("planning_sidebar", java.time.LocalDate.now().toString(),
            java.util.TimeZone.getDefault().id).toString())
        File(output, "planning-sidebar-snapshot.json").writeText(sidebar.toString(), Charsets.UTF_8)
        report.put("planning_read_only_snapshot", true)
        onMain {
            click("nav:home")
            check(descendants(tag("home:plans")).filterIsInstance<TextView>().none {
                it.text.toString() == targetContext.getString(R.string.ui_unavailable)
            }, "planning_home_false_unavailable_label")
            click("nav:back"); click("nav:drawer")
        }
        await(30, "drawer_planning_missing") { js(currentWeb(), "!!document.querySelector('.planning-compact')") == true }
        val rowsBefore = onMain { conversationRowIds() }
        check(rowsBefore.isNotEmpty(), "normal_conversation_list_present")
        val rowId = rowsBefore.first()
        val name = onMain { tag("conversation:$rowId").contentDescription.toString() }
        val editor = onMain { tag("drawer:search") as EditText }
        onMain { editor.setText(name) }
        await(20, "literal_search_ui_missing") {
            onMain { property(current(), "drawerSearchPending") == false &&
                conversationRowIds().contains(rowId) &&
                descendants(tag("drawer:conversations")).filterIsInstance<TextView>()
                    .any { it.text.toString() == targetContext.getString(R.string.ui_search_results) } }
        }
        val oldEditor = onMain { tag("drawer:search") }
        onMain { editor.setText("no-match-${output.name}") }
        await(20, "no_match_ui_missing") { onMain { property(current(), "drawerSearchPending") == false &&
            conversationRowIds().isEmpty() && tag("drawer:search-status") is TextView } }
        onMain { click("drawer:search-clear") }
        check(onMain { conversationRowIds() == rowsBefore && tag("drawer:search") === oldEditor }, "clear_restores_list_without_replacing_input")
        onMain { editor.setText(name); editor.setText("") }
        SystemClock.sleep(700)
        check(onMain { conversationRowIds() == rowsBefore && property(current(), "drawerSearchQuery") == "" }, "late_search_cannot_replace_cleared_list")
        report.put("ui_name_search_passed", true).put("clear_restores_normal_list", true)
            .put("no_match_and_stale_callbacks_passed", true).put("planning_labels_correct", true)
        screenshot("drawer-search-cleared")
        inspectReadOnly()
    }

    private fun openPlanningProjectionSection(label: String, section: String, tab: String): WebView {
        val sidebar = currentWeb()
        val selector = "[aria-label='$label']"
        await(30, "planning_sidebar_button_missing_$section") {
            js(sidebar, "!!document.querySelector(" + JSONObject.quote(selector) + ")") == true
        }
        clickWeb(sidebar, selector)
        await(30, section + "_navigation_missing") { onMain { (property(current(), "navigation") as List<*>).last() == "planning" } }
        val page = currentWeb()
        await(20, section + "_navigation_wrong_section") {
            js(page, "document.querySelector('.planning-page-tabs [aria-current=page]')?.textContent.trim()") == tab
        }
        return page
    }

    private fun verifyReleasePlanningSidebarNavigation() {
        status("release_020_real_planning_sidebar_navigation")
        for ((view, label, tab) in listOf(Triple("plans", "打开计划", "计划"),
            Triple("tasks", "打开任务", "任务"), Triple("finance", "打开记账", "收支"))) {
            onMain { click("nav:drawer") }
            val page = openPlanningProjectionSection(label, view, tab)
            checkSafe(js(page, "window.yichenPlanningTarget?.view") == view, "release_020.planning_target_lost")
            if (view == "finance") checkSafe(js(page, "window.yichenPlanningTarget?.financeSection") == "records",
                "finance_records_target_lost")
            onMain { click("nav:back") }
            await(20, "release_020.planning_back_missing") { onMain { (property(current(), "navigation") as List<*>).last() != "planning" } }
        }
        report.put("planning_real_sidebar_sections_opened", true)
    }

    private fun verifyPlanningProjections() {
        val bridge = Python.getInstance().getModule("android_bridge")
        val snapshot = JSONObject(bridge.callAttr("planning_sidebar", java.time.LocalDate.now().toString(),
            java.util.TimeZone.getDefault().id).toString())
        File(output, "planning-sidebar-snapshot.json").writeText(snapshot.toString(), Charsets.UTF_8)
        for (bad in listOf(JSONObject().put("kind", "task"), JSONObject().put("view", "invalid"),
            JSONObject().put("view", "tasks").put("owner", "other"), JSONObject().put("seriesId", "unknown").put("occurrenceId", "unknown"))) {
            checkSafe(runCatching { PlanningNavigation.resolve(bad, snapshot) }.isFailure, "unsafe_navigation_accepted")
        }
        onMain { click("nav:drawer") }
        val sidebar = currentWeb()
        await(30, "three_projections_missing") { js(sidebar, "document.querySelectorAll('.projection-section').length===3") == true }
        checkSafe(js(sidebar, "Array.from(document.querySelectorAll('.projection-section')).map(e=>e.getAttribute('aria-label')).join(',')") == "计划,任务,记账", "projection_order_wrong")
        checkSafe(onMain { descendants(tag("drawer:personal")).filterIsInstance<TextView>().none { it.text.toString() == "易辰" } }, "wasted_brand_header_present")
        val progress = snapshot.getJSONObject("tasks").getJSONArray("task_progress")
        for (index in 0 until progress.length()) {
            val row = progress.getJSONObject(index)
            val actual = js(sidebar, "document.querySelector('[data-task-id=\"${row.getString("task_id")}\"] [role=progressbar]')?.getAttribute('aria-valuenow')")
            val leaves = row.getInt("total_leaf_tasks")
            val expected = if (leaves == 0) JSONObject.NULL else Math.round(100.0 * row.getInt("completed_leaf_tasks") / leaves).toString()
            checkSafe(actual == expected, "sidebar_progress_not_domain_progress")
        }
        screenshot("drawer-projections")
        val tasks = snapshot.getJSONObject("tasks").getJSONArray("items")
        if (tasks.length() > 0) {
            val task = tasks.getJSONObject(0)
            clickWeb(sidebar, "[data-task-id='${task.getString("item_id")}']")
            await(30, "task_navigation_missing") { onMain { (property(current(), "navigation") as List<*>).last() == "planning" } }
            val page = currentWeb()
            await(30, "task_navigation_wrong_item") { js(page, "document.querySelector('.planning-editor input')?.value") == task.getString("title") }
            checkSafe(js(page, "document.querySelector('.planning-page-tabs [aria-current=page]')?.textContent.trim()") == "任务", "task_navigation_wrong_view")
            screenshot("drawer-task-target")
            clickWeb(page, "[aria-label='关闭详情']")
            await(10, "task_editor_not_closed") { js(page, "!document.querySelector('.planning-editor')") == true }
            onMain { click("nav:back"); click("nav:drawer") }
            await(20, "sidebar_return_missing") { js(currentWeb(), "!!document.querySelector('.projection-plan-row') || !!document.querySelector('.plan-scroll')") == true }
            report.put("task_click_exact_original_item_and_view", true)
        }
        val occurrences = snapshot.getJSONObject("recurrences").getJSONArray("occurrences")
        if (occurrences.length() > 0) {
            val occurrence = occurrences.getJSONObject(0)
            val id = "occurrence:${occurrence.getString("series_id")}:${occurrence.getString("occurrence_id")}"
            val web = currentWeb()
            if (js(web, "!!document.querySelector('[data-item-id=\"$id\"]')") == true) {
                clickWeb(web, "[data-item-id='$id']")
                await(30, "occurrence_navigation_missing") { onMain { (property(current(), "navigation") as List<*>).last() == "planning" } }
                val page = currentWeb()
                await(30, "occurrence_navigation_wrong_item") { js(page, "document.querySelector('[aria-label=\"本次发生详情\"] h2')?.textContent") == occurrence.getString("title") }
                checkSafe(js(page, "window.yichenPlanningTarget.occurrence.occurrence_id") == occurrence.getString("occurrence_id"), "occurrence_identity_lost")
                clickWeb(page, "[aria-label='关闭本次详情']")
                await(10, "occurrence_editor_not_closed") { js(page, "!document.querySelector('[aria-label=\"本次发生详情\"]')") == true }
                onMain { click("nav:back"); click("nav:drawer") }
                report.put("occurrence_click_exact_original_instance", true)
            }
        }
        val finance = openPlanningProjectionSection("打开记账", "finance", "收支")
        checkSafe(js(finance, "window.yichenPlanningTarget.financeSection") == "records", "finance_records_target_lost")
        onMain { click("nav:back"); click("nav:drawer") }
        verifyProjectionFixture(snapshot)
        report.put("three_projections_same_read_service", true).put("user_planning_data_written", false)
            .put("navigation_input_closed_read_only", true).put("finance_click_correct_section", true)
        inspectReadOnly()
    }

    private fun verifyProjectionFixture(snapshot: JSONObject) {
        // Layout-only memory fixture. Never install it into the domain service or registered store.
        val fixture = JSONObject(snapshot.toString())
        val today = snapshot.getJSONObject("range").getString("start_date")
        val events = org.json.JSONArray()
        repeat(12) { index -> events.put(JSONObject().put("item_id", "layout_event_$index").put("title", "日程排版示例 ${index + 1}")
            .put("kind", "event").put("task_status", JSONObject.NULL).put("notes_preview", "")
            .put("schedule", JSONObject().put("kind", "all_day").put("start_date", today).put("end_date", java.time.LocalDate.parse(today).plusDays(1).toString()))) }
        fixture.getJSONObject("calendar").put("items", events)
        fixture.getJSONObject("recurrences").put("series", org.json.JSONArray()).put("occurrences", org.json.JSONArray())
        val tasks = org.json.JSONArray(); val progress = org.json.JSONArray()
        repeat(8) { index ->
            tasks.put(JSONObject().put("item_id", "layout_task_$index").put("title", "事件任务排版示例 ${index + 1}").put("task_status", "in_progress"))
            progress.put(JSONObject().put("task_id", "layout_task_$index").put("total_leaf_tasks", 3).put("completed_leaf_tasks", 2))
        }
        fixture.getJSONObject("tasks").put("items", tasks).put("task_progress", progress)
        fixture.getJSONObject("finance").getJSONObject("statistics").put("totals", org.json.JSONArray(listOf("CNY", "USD", "JPY").map {
            JSONObject().put("currency", it).put("income", "300.00").put("expense", "100.00").put("net", "200.00")
        }))
        val real = currentWeb()
        val holder = onMain { real.parent as ViewGroup }
        val originalParams = onMain { real.layoutParams }
        val surface = onMain { ComponentWebSurface(targetContext, "planning", 100,
            invoke = { operation, _, reply -> when (operation) {
                "presentation.sidebar" -> reply(fixture, null)
                "presentation.binding" -> reply(JSONObject().put("scope_key", "projection-fixture:1")
                    .put("workspace_id", "projection-fixture"), null)
                else -> reply(JSONObject(), null)
            } },
            onFailure = { throw Failure("fixture_webview_failed") }, mode = "sidebar",
            currentScope = { "projection-fixture:1" }).also {
            holder.removeView(real); it.attach(current()); holder.addView(it.view, android.widget.LinearLayout.LayoutParams(originalParams))
            it.setForeground(true)
            it.setDisplayPercent(150)
        } }
        try {
            await(30, "fixture_projection_missing") { js(surface.view, "document.querySelectorAll('.projection-plan-row').length===12") == true }
            await(10, "display_change_during_load_lost") { js(surface.view, "document.querySelector('#component').dataset.displayPercent") == "150" }
            report.put("display_change_during_load_replayed", true)
            val layouts = org.json.JSONArray()
            for (percent in listOf(50, 75, 100, 125, 150)) {
                onMain {
                    surface.setDisplayPercent(percent)
                    surface.view.layoutParams = android.widget.LinearLayout.LayoutParams(originalParams).apply {
                        height = (UiDisplayProfile.resolve(percent).drawerProjectionHeight * targetContext.resources.displayMetrics.density).toInt()
                    }
                }
                val metrics = js(surface.view, "(() => { const p=document.querySelector('.plan-scroll'),t=document.querySelector('.task-scroll');const fits=(parent,selector,n)=>Array.from(parent.querySelectorAll(selector)).slice(0,n).every(e=>e.getBoundingClientRect().bottom<=parent.getBoundingClientRect().bottom+1); return {percent:$percent,width:innerWidth,scroll:document.documentElement.scrollWidth,threePlans:fits(p,'.projection-plan-row',3),twoTasks:fits(t,'.projection-task-row',2),pie:!!document.querySelector('.money-pie'),chartWidth:document.querySelector('.money-chart').getBoundingClientRect().width,summaryHeight:document.querySelector('.planning-compact').getBoundingClientRect().height,sections:document.querySelectorAll('.projection-section').length}; })()") as JSONObject
                checkSafe(metrics.getInt("scroll") <= metrics.getInt("width") + 1 && metrics.getBoolean("threePlans") && metrics.getBoolean("twoTasks"), "projection_layout_clipped_$percent")
                checkSafe(metrics.getDouble("chartWidth") == (if (percent == 150) 56.0 else if (percent == 125) 52.0 else 48.0), "finance_chart_not_halved_$percent")
                checkSafe(metrics.getDouble("summaryHeight") <= UiDisplayProfile.resolve(percent).drawerProjectionHeight + 1, "summary_exceeds_compact_container_$percent")
                layouts.put(metrics)
            }
            report.put("layout_only_memory_fixture", true).put("projection_display_profiles", layouts)
            onMain { surface.setDisplayPercent(100); surface.view.layoutParams = originalParams }
            screenshot("drawer-projections-fixture")
            val scrolled = org.json.JSONArray()
            for (selector in listOf(".plan-scroll", ".task-scroll", ".money-scroll")) {
                val box = js(surface.view, "(() => {const e=document.querySelector('$selector');e.scrollTop=0;const r=e.getBoundingClientRect();return {x:r.x+r.width/2,top:r.top,bottom:r.bottom};})()") as JSONObject
                val location = IntArray(2)
                onMain { surface.view.getLocationOnScreen(location) }
                val density = targetContext.resources.displayMetrics.density
                val x = location[0] + box.getDouble("x").toFloat() * density
                val from = location[1] + (box.getDouble("bottom").toFloat() - 12f) * density
                val to = location[1] + (box.getDouble("top").toFloat() + 12f) * density
                val down = SystemClock.uptimeMillis()
                val outerBefore = onMain { (property(current(), "drawerScroll") as android.widget.ScrollView).scrollY }
                repeat(10) { index ->
                    val action = if (index == 0) android.view.MotionEvent.ACTION_DOWN else if (index == 9) android.view.MotionEvent.ACTION_UP else android.view.MotionEvent.ACTION_MOVE
                    val event = android.view.MotionEvent.obtain(down, down + index * 30, action, x, from + (to - from) * index / 9, 0)
                    event.source = android.view.InputDevice.SOURCE_TOUCHSCREEN
                    checkSafe(testAutomation.injectInputEvent(event, true), "projection_touch_not_injected")
                    event.recycle()
                    SystemClock.sleep(30)
                }
                await(5, "projection_touch_scroll_lost_$selector") { (js(surface.view, "document.querySelector('$selector').scrollTop") as Number).toInt() > 0 }
                checkSafe(onMain { (property(current(), "drawerScroll") as android.widget.ScrollView).scrollY } == outerBefore, "outer_drawer_stole_projection_touch")
                scrolled.put(selector)
            }
            report.put("layout_only_memory_fixture", true).put("projection_display_profiles", layouts).put("finger_scrolled_three_sections", scrolled)
            val outer = onMain { property(current(), "drawerScroll") as android.widget.ScrollView }
            fun drag(selector: String) {
                val box = js(surface.view, "(() => {const r=document.querySelector('$selector').getBoundingClientRect();return {x:r.x+r.width/2,top:r.top,bottom:r.bottom};})()") as JSONObject
                val location = IntArray(2)
                onMain { surface.view.getLocationOnScreen(location) }
                val density = targetContext.resources.displayMetrics.density
                val x = location[0] + box.getDouble("x").toFloat() * density
                val from = location[1] + (box.getDouble("bottom").toFloat() - 10f) * density
                val to = location[1] + (box.getDouble("top").toFloat() + 10f) * density
                val down = SystemClock.uptimeMillis()
                repeat(12) { index ->
                    val y = from + (to - from) * index.coerceAtMost(8) / 8
                    val action = if (index == 0) android.view.MotionEvent.ACTION_DOWN else if (index == 11) android.view.MotionEvent.ACTION_UP else android.view.MotionEvent.ACTION_MOVE
                    val event = android.view.MotionEvent.obtain(down, SystemClock.uptimeMillis(), action, x, y, 0)
                    event.source = android.view.InputDevice.SOURCE_TOUCHSCREEN
                    checkSafe(testAutomation.injectInputEvent(event, true), "outer_touch_not_injected")
                    event.recycle(); SystemClock.sleep(40)
                }
            }
            onMain { outer.scrollTo(0, 0) }
            drag(".projection-section header")
            await(5, "header_cannot_scroll_outer_drawer") { onMain { outer.scrollY > 0 } }
            report.put("header_hands_touch_to_outer_drawer", true)
            onMain { outer.scrollTo(0, 0) }
            waitForIdleSync()
            js(surface.view, "document.querySelector('.plan-scroll').scrollTop=document.querySelector('.plan-scroll').scrollHeight; true")
            drag(".plan-scroll")
            await(5, "list_edge_cannot_scroll_outer_drawer") { onMain { outer.scrollY > 0 } }
            report.put("list_edge_hands_touch_to_outer_drawer", true)
        } finally {
            onMain { surface.dispose(); holder.addView(real, originalParams); (property(current(), "drawerScroll") as android.widget.ScrollView).scrollTo(0, 0) }
        }
    }

    private fun conversationRowIds(): List<String> = descendants(tag("drawer:conversations"))
        .mapNotNull { it.tag?.toString() }.filter { it.startsWith("conversation:") && !it.startsWith("conversation:menu:") }
        .map { it.removePrefix("conversation:") }.toList()

    private fun verifyLogout() {
        onMain { click("nav:home"); click("nav:settings"); click("setting:identity"); click("identity:lock") }
        await(30, "explicit_logout_failed") { onMain { !identity().optBoolean("authenticated") } }
        val state = onMain { identity() }
        checkSafe(!state.optJSONObject("remembered_login")!!.optBoolean("enabled"), "explicit_logout_did_not_revoke_grant")
        report.put("explicit_logout_revoked_grant", true)
        screenshot("explicit-logout")
    }

    private fun verifyLiveInspiration() {
        checkSafe(liveApproved && Regex("cache/component-live-[a-f0-9-]{36}\\.json").matches(configPath), "live_consent_or_input_invalid")
        val python = Python.getInstance()
        for (name in listOf("live_channel_smoke.py", "business_chains_probe.py", "component_live_probe.py")) {
            context.assets.open(name).use { source -> File(output, name).outputStream().use { source.copyTo(it) } }
        }
        liveProbe = python.getModule("runpy").callAttr("run_path", File(output, "component_live_probe.py").absolutePath)
        val config = consumeLiveInput()
        val installed = JSONObject(liveProbe!!.callAttr("get", "install_guard").callAttr("__call__", config.toString(), output.canonicalPath).toString())
        report.put("guard_install", installed)
        checkSafe(installed.optBoolean("ok"), "live_guard_not_installed")
        onMain {
            val type = Class.forName("com.yichen.android.ModelConfig")
            val constructor = type.getDeclaredConstructor(String::class.java, String::class.java, String::class.java, Boolean::class.javaPrimitiveType).apply { isAccessible = true }
            ownerCall("configure", constructor.newInstance(config.getString("base_url"), config.getString("model_id"), config.getString("api_key"), true))
        }
        config.remove("api_key")
        await(90, "live_workbench_connect_failed") { onMain {
            val state = ownerCall("snapshot")!!
            property(state, "ready") == true && property(state, "runtimeConnected") == true
        } }
        onMain { click("nav:home"); clickDescription(R.string.ui_inspiration) }
        val web = currentWeb()
        await(30, "live_inspiration_view_missing") { js(web, "!!document.querySelector('.ig-settings-fieldset')") == true }
        clickWeb(web, "[aria-label='复制当前模板']")
        await(10, "template_copy_not_applied") { js(web, "document.querySelector('.ig-template-panel input').value.endsWith('副本')") == true }
        fillWeb(web, ".ig-template-panel input", "安卓组件验收 ${output.name.take(8)}")
        while ((js(web, "document.querySelectorAll('.ig-row-editor').length") as Number).toInt() > 2) {
            clickWebLast(web, ".ig-row-editor", "button[aria-label^='删除行条目']")
            SystemClock.sleep(100)
        }
        while ((js(web, "document.querySelectorAll('.ig-field-editor').length") as Number).toInt() > 3) {
            clickWebLast(web, ".ig-field-editor", "button[aria-label^='删除字段']")
            SystemClock.sleep(100)
        }
        fillWeb(web, ".ig-template-panel textarea", "为每一行设计一个虚构角色，全部字段使用简短中文。不调用其他工具。")
        fillWeb(web, "[aria-label='组合方案']", "{角色名}｜{文化原型}\n年龄：{年龄阶段}\n身份：{身份与职业}")
        fillWeb(web, "[aria-label='连续轮数']", "2")
        clickWebText(web, "保存模板")
        status("live_original_two_rounds")
        clickWebText(web, "生成 2 轮")
        await(420, "live_rounds_not_complete") {
            val state = js(web, "window.yichenComponent.getSnapshot()") as JSONObject
            val session = state.optJSONObject("session") ?: return@await false
            checkSafe(!session.has("last_error") || session.optString("last_error").isEmpty(), "live_generation_error")
            session.optString("phase") == "completed" &&
                state.optJSONObject("delivery_timing")?.optBoolean("ack_committed") == true
        }
        val first = js(web, "window.yichenComponent.getSnapshot()") as JSONObject
        val firstSummary = liveSummary(first)
        checkSafe(firstSummary.optInt("round_count") == 2 && firstSummary.optInt("template_row_count") == 2 &&
            firstSummary.optInt("template_field_count") == 3 && firstSummary.optInt("valid_rows") == 4 &&
            firstSummary.optInt("execution_count") == 2, "original_two_round_shape_mismatch")
        report.put("first_generation", firstSummary)
        val revisionBefore = firstSummary.optInt("maximum_candidate_revision")
        status("live_original_reject_and_regenerate")
        clickWebText(web, "否决并重生")
        await(240, "live_regeneration_not_complete") {
            val state = js(web, "window.yichenComponent.getSnapshot()") as JSONObject
            val session = state.optJSONObject("session") ?: return@await false
            checkSafe(session.optString("last_error").isEmpty(), "live_regeneration_error")
            session.optString("phase") == "completed" &&
                state.optJSONObject("delivery_timing")?.optBoolean("ack_committed") == true &&
                js(web, "(() => { const s=window.yichenComponent.getSnapshot().session; return s.rounds.some(r=>r.rows.some(row=>row.candidate_revision>$revisionBefore)); })()") == true
        }
        clickWebText(web, "进入组合")
        await(20, "combined_export_missing") { js(web, "!!document.querySelector('.ig-mobile-save')") == true }
        val final = js(web, "window.yichenComponent.getSnapshot()") as JSONObject
        val finalSummary = liveSummary(final)
        checkSafe(finalSummary.optInt("execution_count") == 3 && finalSummary.optInt("valid_rows") == 4 &&
            finalSummary.optInt("rejected_history_count") > firstSummary.optInt("rejected_history_count") &&
            finalSummary.optInt("maximum_candidate_revision") > revisionBefore &&
            finalSummary.optInt("combined_rows") == 4, "original_regeneration_or_combination_mismatch")
        report.put("final_generation", finalSummary)
        val rows = final.getJSONObject("session").getJSONArray("rounds")
        val combined = ArrayList<String>()
        for (roundIndex in 0 until rows.length()) {
            val candidates = rows.getJSONObject(roundIndex).getJSONArray("rows")
            for (rowIndex in 0 until candidates.length()) {
                val row = candidates.getJSONObject(rowIndex)
                if (row.optString("status") == "valid" && row.optString("combined_text").isNotBlank())
                    combined.add(row.getString("combined_text"))
            }
        }
        checkSafe(combined.size == 4, "full_combination_rows_missing")
        val expectedExport = combined.joinToString("\n\n")
        screenshot("live-combination")
        fillWeb(web, "[aria-label='TXT 文件名']", "yichen-component-${output.name.take(8)}")
        status("waiting_for_system_txt_save")
        clickWebText(web, "保存 TXT")
        val capturedPayload = AtomicReference<JSONObject?>()
        await(20, "native_save_request_missing") { onMain {
            val request = property(ownerObject(), "componentDocument") ?: return@onMain false
            capturedPayload.set(JSONObject((property(request, "payload") as JSONObject).toString()))
            true
        } }
        val payload = capturedPayload.get() ?: throw Failure("native_save_payload_missing")
        checkSafe(payload.getString("text") == expectedExport, "txt_not_full_original_combination")
        report.put("export_matches_all_original_combined_rows", true)
        val digest = java.security.MessageDigest.getInstance("SHA-256").digest(payload.getString("text").toByteArray(Charsets.UTF_8))
        report.put("export_sha256", digest.joinToString("") { "%02x".format(it.toInt() and 255) })
            .put("export_utf8_bytes", payload.getString("text").toByteArray(Charsets.UTF_8).size)
        await(180, "system_txt_save_timeout") { js(web, "Array.from(document.querySelectorAll('.ig-mobile-save [role=status]')).some(e=>e.textContent.startsWith('已保存'))") == true }
        screenshot("live-txt-saved")
        report.put("real_system_txt_saved", true)
        inspectReadOnly()
    }

    private fun liveSummary(snapshot: JSONObject): JSONObject {
        var result = JSONObject()
        await(15, "original_workbench_physical_completion_timeout") {
            result = JSONObject(liveProbe!!.callAttr("get", "inspect_snapshot").callAttr("__call__", snapshot.toString()).toString())
            checkSafe(result.optBoolean("ok"), "original_workbench_diagnostic_failed")
            val tasks = result.getJSONArray("tasks")
            tasks.length() > 0 && (0 until tasks.length()).all { tasks.getJSONObject(it).optBoolean("physical_done") }
        }
        checkSafe(result.optBoolean("ok") && result.optBoolean("controller_ack_committed") &&
            !result.optBoolean("active_execution_present"), "original_workbench_result_or_ack_mismatch")
        val tasks = result.getJSONArray("tasks")
        checkSafe(tasks.length() > 0, "original_workbench_tasks_missing")
        for (index in 0 until tasks.length()) {
            val task = tasks.getJSONObject(index)
            checkSafe(task.optString("lifecycle_state") == "terminal" && task.optBoolean("physical_done") &&
                task.optString("terminal_disposition") == "completed" && task.optBoolean("terminal_acked") &&
                task.optString("ack_disposition") == "accepted" && task.optInt("error_count") == 0 &&
                task.optBoolean("rich_schema_closed") && task.optBoolean("rich_identity_matches"),
                "original_workbench_task_contract_failed")
        }
        return result
    }

    private fun verifyDocumentExport() {
        onMain { click("nav:home"); clickDescription(R.string.ui_inspiration) }
        val web = currentWeb()
        await(30, "document_component_not_ready") { js(web, "!!document.querySelector('.ig-settings-fieldset')") == true }
        val filename = "yichen-txt-check-${output.name.take(8)}.txt"
        val text = "安卓导出验证｜第一行\n年龄：青年\n身份：研究者\n\n第二行｜Unicode ✓\n保留换行和全部组合内容。"
        val payload = JSONObject().put("suggested_name", filename).put("text", text)
        val response = AtomicReference<JSONObject?>()
        val error = AtomicReference<String?>()
        fun request() = onMain {
            val callback: (JSONObject?, String?) -> Unit = { value, code -> response.set(value); error.set(code) }
            ownerObject().javaClass.declaredMethods.single { it.name == "componentRequest" && it.parameterCount == 4 }
                .apply { isAccessible = true }.invoke(ownerObject(), "inspiration", "file_export.save_text", payload, callback)
        }
        fun pickerReady(): Boolean {
            val root = testAutomation.rootInActiveWindow ?: return false
            return root.packageName?.toString() == "com.google.android.documentsui" &&
                root.findAccessibilityNodeInfosByViewId("android:id/title").any { it.text?.toString() == filename }
        }
        request()
        await(20, "cancel_picker_missing") { pickerReady() }
        sendKeyDownUpSync(KeyEvent.KEYCODE_BACK)
        await(20, "cancel_callback_missing") { response.get() != null || error.get() != null }
        checkSafe(error.get() == null && response.get()?.optBoolean("saved") == false, "cancel_did_not_return_unsaved")
        checkSafe(js(web, "!!document.querySelector('.ig-settings-fieldset')") == true, "cancel_destroyed_component")
        report.put("system_cancel_unsaved", true)
        response.set(null); error.set(null)
        request()
        await(20, "save_picker_missing") { pickerReady() }
        val root = testAutomation.rootInActiveWindow ?: throw Failure("save_picker_inaccessible")
        checkSafe(root.findAccessibilityNodeInfosByViewId("com.google.android.documentsui:id/breadcrumb_text")
            .any { it.text?.toString() == "Downloads" }, "save_directory_not_test_downloads")
        val button = root.findAccessibilityNodeInfosByViewId("android:id/button1")
            .singleOrNull { it.isEnabled && it.isClickable } ?: throw Failure("save_button_missing")
        checkSafe(button.performAction(AccessibilityNodeInfo.ACTION_CLICK), "save_button_not_clicked")
        await(30, "save_callback_missing") { response.get() != null || error.get() != null }
        val result = response.get()
        checkSafe(error.get() == null && result?.optBoolean("saved") == true &&
            result.optString("display_name") == filename, "real_system_save_failed")
        val bytes = text.toByteArray(Charsets.UTF_8)
        report.put("real_system_txt_saved", true).put("export_display_name", filename)
            .put("export_utf8_bytes", bytes.size)
            .put("export_sha256", java.security.MessageDigest.getInstance("SHA-256").digest(bytes)
                .joinToString("") { "%02x".format(it.toInt() and 255) })
            .put("scope_note", "offline_native_authorized_export_not_model_generation")
        screenshot("document-save-completed")
        inspectReadOnly()
    }

    private fun clickWebLast(web: WebView, group: String, selector: String) {
        checkSafe(js(web, "(() => { const items=Array.from(document.querySelectorAll(${JSONObject.quote(group)})); const e=items.at(-1)?.querySelector(${JSONObject.quote(selector)}); if(!e||e.disabled)return false; e.click();return true; })()") == true, "web_last_control_missing")
    }

    private fun consumeLiveInput(): JSONObject {
        val file = File(targetContext.dataDir, configPath)
        checkSafe(file.parentFile!!.canonicalFile == targetContext.cacheDir.canonicalFile, "live_input_outside_cache")
        val before = Os.lstat(file.absolutePath)
        val descriptor = Os.open(file.absolutePath, OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW or OsConstants.O_CLOEXEC or OsConstants.O_NONBLOCK, 0)
        try {
            val stat = Os.fstat(descriptor)
            checkSafe(OsConstants.S_ISREG(stat.st_mode) && stat.st_uid == Process.myUid() && stat.st_nlink == 1L &&
                (stat.st_mode and 0x1ff) == 0x180 && stat.st_size in 1L..16384L && stat.st_dev == before.st_dev && stat.st_ino == before.st_ino, "unsafe_live_input")
            checkSafe(file.delete(), "live_input_unlink_failed")
            FileInputStream(descriptor).use { input ->
                val bytes = input.readNBytes(16385)
                try { checkSafe(bytes.size.toLong() == stat.st_size, "live_input_changed"); return JSONObject(String(bytes, Charsets.UTF_8)) }
                finally { bytes.fill(0) }
            }
        } finally { runCatching { Os.close(descriptor) } }
    }

    private fun clickWeb(web: WebView, selector: String) {
        checkSafe(js(web, "(() => { const e=document.querySelector(${JSONObject.quote(selector)}); if(!e||e.disabled)return false; e.click();return true; })()") == true, "web_control_unavailable")
    }
    private fun clickWebText(web: WebView, text: String) {
        checkSafe(js(web, "(() => { const e=Array.from(document.querySelectorAll('button')).find(e=>e.textContent.trim()===${JSONObject.quote(text)} && !e.disabled); if(!e)return false;e.click();return true; })()") == true, "web_command_unavailable")
    }
    private fun fillWeb(web: WebView, selector: String, value: String) {
        checkSafe(js(web, "(() => { const e=document.querySelector(${JSONObject.quote(selector)}); if(!e)return false; const p=e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype; Object.getOwnPropertyDescriptor(p,'value').set.call(e,${JSONObject.quote(value)});e.dispatchEvent(new Event('input',{bubbles:true}));return true; })()") == true, "web_field_missing")
        SystemClock.sleep(100)
    }
    private fun ownerObject(): Any = property(current(), "owner")!!
    private fun ownerCall(name: String, vararg args: Any): Any? {
        checkSafe(name in setOf("configure", "snapshot"), "test_owner_method_forbidden")
        val owner = ownerObject()
        return owner.javaClass.declaredMethods.single { it.name == name && it.parameterCount == args.size }
            .apply { isAccessible = true }.invoke(owner, *args)
    }
    private fun property(value: Any, name: String): Any? = value.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(value)

    private fun verifyLayout() {
        onMain { click("nav:home"); clickDescription(R.string.ui_calendar) }
        val planning = currentWeb()
        await(30, "planning_layout_not_ready") { js(planning, "!!document.querySelector('.planning-page-tabs')") == true }
        screenshot("planning-settled")
        onMain { click("nav:back"); clickDescription(R.string.ui_inspiration) }
        val inspiration = currentWeb()
        await(30, "inspiration_layout_not_ready") { js(inspiration, "!!document.querySelector('.ig-settings-fieldset')") == true }
        screenshot("inspiration-settled")
        for (percent in listOf(50, 75, 100, 125, 150)) {
            js(inspiration, "window.yichenComponent.setDisplayPercent($percent); true")
            val metrics = js(inspiration, "({width:innerWidth,scroll:document.documentElement.scrollWidth,font:getComputedStyle(document.querySelector('#component')).fontSize})") as JSONObject
            checkSafe(metrics.getInt("scroll") <= metrics.getInt("width") + 2, "layout_overflow_$percent")
            report.put("display_$percent", metrics)
        }
        js(inspiration, "window.yichenComponent.setDisplayPercent(100); true")
        report.put("layout_after_compositor_commit", true)
    }

    private fun currentWeb(): WebView = onMain {
        descendants(current().window.decorView).filterIsInstance<WebView>().firstOrNull { it.isShown }
            ?: throw Failure("visible_component_webview_missing")
    }
    private fun js(web: WebView, code: String): Any? {
        val answer = AtomicReference<String>()
        val latch = CountDownLatch(1)
        onMain { web.evaluateJavascript(code) { answer.set(it); latch.countDown() } }
        checkSafe(latch.await(10, TimeUnit.SECONDS), "webview_response_timeout")
        return JSONTokener(answer.get() ?: "null").nextValue()
    }
    private fun screenshot(name: String) {
        val web = onMain { descendants(current().window.decorView).filterIsInstance<WebView>().firstOrNull { it.isShown } }
        if (web != null) {
            val committed = CountDownLatch(1)
            onMain { web.postVisualStateCallback(System.nanoTime(), object : WebView.VisualStateCallback() {
                override fun onComplete(requestId: Long) { web.invalidate(); committed.countDown() }
            }) }
            checkSafe(committed.await(10, TimeUnit.SECONDS), "webview_compositor_timeout")
            waitForIdleSync()
            SystemClock.sleep(300)
        }
        val bitmap = testAutomation.takeScreenshot() ?: throw Failure("screenshot_unavailable")
        File(output, "$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        bitmap.recycle()
    }
    private fun identity(): JSONObject {
        val owner = current().javaClass.getDeclaredField("owner").apply { isAccessible = true }.get(current())
        return owner.javaClass.getDeclaredMethod("currentIdentity").apply { isAccessible = true }.invoke(owner) as JSONObject
    }
    private fun current() = activity.get() ?: throw Failure("activity_missing")
    private fun descendants(view: View): Sequence<View> = sequence {
        yield(view)
        if (view is ViewGroup) for (index in 0 until view.childCount) yieldAll(descendants(view.getChildAt(index)))
    }
    private fun tag(value: String) = descendants(current().window.decorView).firstOrNull { it.isShown && it.tag == value }
        ?: throw Failure("control_missing_$value")
    private fun click(value: String) { val view = tag(value); checkSafe(view.isEnabled && view.performClick(), "control_disabled_$value") }
    private fun clickDescription(resource: Int) {
        val view = descendants(current().window.decorView).firstOrNull {
            it.isShown && it.isClickable && it.contentDescription?.toString() == targetContext.getString(resource)
        } ?: throw Failure("module_entry_missing")
        checkSafe(view.performClick(), "module_entry_disabled")
    }
    private fun starReadOnlyFailureMetadata(): JSONObject {
        val evidence = JSONObject().put("source", "test_only_existing_owner_metadata")
            .put("user_content_recorded", false).put("frame_locals_recorded", false)
            .put("source_lines_recorded", false).put("full_paths_recorded", false)
        evidence.put("native", try {
            onMain {
                val page = descendants(current().window.decorView).filterIsInstance<FormalMemoryPage>()
                    .firstOrNull { it.isShown }
                JSONObject().put("page_present", page != null).apply {
                    if (page != null) {
                        for (name in listOf("pending", "loaded", "needsReconcile", "foreground")) {
                            put(name, (property(page, name) as? Boolean) ?: JSONObject.NULL)
                        }
                        val notice = property(page, "notice") as? String
                        put("notice_code", when (notice) {
                            null -> JSONObject.NULL
                            targetContext.getString(R.string.ui_formal_response_unknown) -> "mobile.formal.ui.response_unknown"
                            targetContext.getString(R.string.ui_formal_invalid_response) -> "mobile.formal.ui.invalid_response"
                            else -> "other_notice"
                        })
                        val manual = property(page, "manual") as? JSONObject
                        put("manual_present", manual != null)
                        if (manual != null) {
                            val readiness = JSONObject()
                            for (name in listOf("ready", "coordinator_initialized", "automatic_organizing")) {
                                readiness.put(name, manual.opt(name).let { if (it is Boolean) it else JSONObject.NULL })
                            }
                            val reason = manual.optString("reason_code")
                            readiness.put("reason_code", when {
                                manual.isNull("reason_code") -> JSONObject.NULL
                                reason in setOf("xingshi.formal.runtime_not_configured", "xingshi.formal.runtime_not_running",
                                    "xingshi.formal.model_runtime_not_running") -> reason
                                else -> "other_reason"
                            })
                            val kinds = manual.optJSONArray("supported_manual_kinds")
                            readiness.put("supported_kind_count", kinds?.length() ?: JSONObject.NULL)
                                .put("supported_kinds_match", kinds != null && kinds.length() == 6 &&
                                    (0 until kinds.length()).map { kinds.optString(it) }.toSet() == FormalMemoryUiContract.kinds.toSet())
                            put("manual_readiness", readiness)
                        }
                    }
                }
            }
        } catch (_: Throwable) {
            JSONObject().put("capture_failed", true)
        })
        evidence.put("python", try {
            if (!Python.isStarted()) JSONObject().put("capture_failed", true).put("python_started", false)
            else {
                val probe = RegisteredMaintenanceProbe(this) { current() }
                RegisteredMaintenanceProbe::class.java.getDeclaredMethod("blockedThreadMetadata")
                    .apply { isAccessible = true }.invoke(probe) as JSONObject
            }
        } catch (_: Throwable) {
            JSONObject().put("capture_failed", true)
        })
        return evidence
    }

    private fun <T> onMain(block: () -> T): T {
        val value = AtomicReference<T>(); val error = AtomicReference<Throwable?>()
        runOnMainSync { try { value.set(block()) } catch (failure: Throwable) { error.set(failure) } }
        error.get()?.let { throw it }
        return value.get()
    }
    private fun await(seconds: Long, code: String, condition: () -> Boolean) {
        val until = SystemClock.elapsedRealtime() + seconds * 1000
        while (SystemClock.elapsedRealtime() < until) { if (condition()) return; SystemClock.sleep(250) }
        throw Failure(code)
    }
    private fun checkSafe(value: Boolean, code: String) { if (!value) throw Failure(code) }
    private fun status(value: String) { sendStatus(0, Bundle().apply { putString("phase", value) }) }
}
