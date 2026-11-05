package com.yichen.android

import android.app.Activity
import android.app.AlertDialog
import android.app.Instrumentation
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Rect
import android.os.Build
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Test APK only. No registered identity, production owner, model or user content. */
class MaintenanceInstrumentation : Instrumentation() {
    private val resumed = AtomicReference<MaintenanceFixtureActivity>()
    private val scope = "TEST_ONLY_MAINTENANCE_UI"
    private val availableSections = listOf("persona", "cognition", "settings", "preferences", "background", "tts", "phone", "phone_navigation", "pet", "settings_windows", "manual_cache", "zip_paging", "submission_preview", "formal_progress_view", "pet_modes_power", "chat_progress_compact", "document_delete_files", "library_semantics", "object_composition", "authored_component_pages", "journal_titles", "workbench_completion", "channels_callbacks")
    private var requestedSections: String? = null
    private var settingsCase: String? = null
    private var objectCase: String? = null
    private var preparePhonePermissions = false
    private var activeSection: String? = null
    private lateinit var evidence: File
    private val sectionResults = JSONObject()
    private val snapshots = JSONObject()
    private val fixtureAutomation get() = checkNotNull(getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES))
    private val report = JSONObject().put("passed", false).put("paid_calls", 0)
        .put("registered_identity", false).put("user_content_read", false)
        .put("coverage", "actual_android_views_synthetic_transport_and_native_phone_fixture")

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        check(arguments?.getString("allowNativeFixture") == "true")
        requestedSections = arguments?.getString("sections")
        settingsCase = arguments?.getString("settingsCase")
        objectCase = arguments?.getString("objectCase")
        preparePhonePermissions = arguments?.getString("preparePhonePermissions") == "true"
        start()
    }

    override fun callActivityOnResume(activity: Activity) {
        super.callActivityOnResume(activity)
        if (activity is MaintenanceFixtureActivity) resumed.set(activity)
    }

    override fun callActivityOnPause(activity: Activity) {
        if (activity is MaintenanceFixtureActivity) resumed.compareAndSet(activity, null)
        super.callActivityOnPause(activity)
    }

    private fun <T> main(action: () -> T): T {
        val result = AtomicReference<T>(); val failure = AtomicReference<Throwable>()
        runOnMainSync { try { result.set(action()) } catch (error: Throwable) { failure.set(error) } }
        failure.get()?.let { throw it }
        return result.get()
    }

    override fun onStart() {
        // The user explicitly permits existing accessibility/overlay grants in this emulator.
        fixtureAutomation
        evidence = File(targetContext.filesDir, "maintenance-validation/" + UUID.randomUUID()).apply {
            check(!exists() && mkdirs())
        }
        try {
            val sections = requestedSections?.split(',')?.map(String::trim)?.filter(String::isNotEmpty)?.toSet()
                ?: availableSections.toSet()
            check(sections.isNotEmpty() && sections.all { it in availableSections }) { "fixture_sections_invalid" }
            report.put("requested_sections", JSONArray(availableSections.filter { it in sections }))
                .put("skipped_sections", JSONArray(availableSections.filter { it !in sections }))
                .put("validation_scope", "requested_sections_only").put("full_suite_passed", false)
                .put("section_results", sectionResults).put("snapshots", snapshots)
            main {
                targetContext.startActivity(Intent(targetContext, MaintenanceFixtureActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            }
            awaitActivity()
            fun section(name: String, verify: () -> Unit) {
                if (name !in sections) { sectionResults.put(name, "skipped"); return }
                activeSection = name; sectionResults.put(name, "running")
                verify()
                sectionResults.put(name, "passed"); activeSection = null
            }
            section("persona") { verifyPersona(awaitActivity()) }
            section("cognition") { verifyCognition(awaitActivity()) }
            section("settings") { SettingsAdaptationDeviceProbe.verifyNativeFixture(awaitActivity(), this, report, evidence, settingsCase) }
            section("preferences") { NativePreferencesPublicationProbe.verify(awaitActivity(), report) }
            section("background") { ChatBackgroundDeviceProbe.verifyNativeFixture(awaitActivity(), this, report, evidence) }
            section("tts") { TtsVoiceDeviceProbe.verifyNativeFixture(awaitActivity(), this, report) }
            section("phone") {
                if (preparePhonePermissions) prepareEmulatorPhonePermissions()
                PhoneControlDeviceProbe.verifyNativeFixture(awaitActivity(), this, report, verifyQuickWindow = true)
                val phone = report.getJSONObject("phone_control_system")
                check(phone.optBoolean("actual_single_tap") && phone.optBoolean("actual_back_closed_only_test_dialog") &&
                    phone.optBoolean("actual_four_direction_swipes") && phone.optBoolean("actual_home_observed") &&
                    phone.optBoolean("same_fixture_restored_after_home") && phone.optBoolean("actual_recents_left_fixture") &&
                    phone.optBoolean("same_fixture_restored_after_recents") &&
                    phone.optBoolean("physical_operation_idle_after_fixture")) { "native_phone_positive_gate_incomplete" }
            }
            section("settings_windows") { verifyWindowAdaptation() }
            section("library_semantics") {
                report.put("library_semantics", NativeLibrarySemanticsProbe.verify(awaitActivity(), this))
            }
            section("object_composition") { verifyObjectComposition() }
            section("authored_component_pages") { AuthoredComponentPageProbe.verify(awaitActivity(), this, report, evidence) }
            section("journal_titles") { report.put("journal_titles", JournalTitleViewProbe.verify(awaitActivity(), this)) }
            section("workbench_completion") { report.put("workbench_completion", WorkbenchCompletionDeviceProbe.verify(awaitActivity(), this)) }
            section("channels_callbacks") { ChannelsCallbackViewProbe.verify(awaitActivity(), this, report) }
            section("manual_cache") { ManualCacheDeviceProbe.verify(awaitActivity(), this, report, evidence) }
            section("zip_paging") { ManualCacheDeviceProbe.verifyZip(this, report, evidence) }
            section("submission_preview") { SubmissionPreviewDeviceProbe.verify(this, report, evidence) }
            section("formal_progress_view") {
                report.put("formal_progress_view", FormalMemoryProgressViewProbe.verify(awaitActivity(), this,
                    File(evidence, "formal-active.png")))
            }
            section("phone_navigation") {
                if (preparePhonePermissions) prepareEmulatorPhonePermissions()
                PhoneControlDeviceProbe.verifyNavigationNativeFixture(awaitActivity(), this, report)
                val phone = report.getJSONObject("phone_control_system")
                check(phone.optBoolean("actual_back_closed_only_test_dialog") && phone.optBoolean("actual_home_observed") &&
                    phone.optBoolean("same_fixture_restored_after_home") && phone.optBoolean("actual_recents_left_fixture") &&
                    phone.optBoolean("same_fixture_restored_after_recents") &&
                    phone.optBoolean("physical_operation_idle_after_fixture")) { "native_navigation_positive_gate_incomplete" }
            }
            section("pet") { PetImportDeviceProbe.verifyNativeFixture(awaitActivity(), this, report, evidence) }
            section("pet_modes_power") {
                report.put("pet_modes_power", MobilePetModeProbe.run(awaitActivity(), this,
                    { name -> capture(name) }, exerciseActualBackground = true))
            }
            section("chat_progress_compact") {
                ChatProgressCompactViewProbe.verifyNativeFixture(awaitActivity(), this, report, evidence)
            }
            section("document_delete_files") {
                if (!Python.isStarted()) Python.start(AndroidPlatform(targetContext))
                val isolated = File(targetContext.filesDir, "component-validation/" + UUID.randomUUID())
                check(!isolated.exists() && isolated.mkdirs())
                val asset = File(evidence, "document_files_probe.py")
                context.assets.open(asset.name).use { source -> asset.outputStream().use { source.copyTo(it) } }
                val namespace = Python.getInstance().getModule("runpy").callAttr("run_path", asset.absolutePath)
                val library = File(targetContext.applicationInfo.nativeLibraryDir, "libyichen_identity_bridge.so")
                check(library.isFile)
                val result = JSONObject(namespace.callAttr("get", "run_delete_json").callAttr("__call__",
                    File(isolated, "ordinary-documents").absolutePath, library.absolutePath).toString())
                report.put("document_delete_files", result)
                check(result.optBoolean("passed") && result.optInt("paid_calls", -1) == 0 &&
                    !result.optBoolean("registered_identity_opened", true) &&
                    !result.optBoolean("user_content_read", true) &&
                    result.optBoolean("single_file_delete_readback") &&
                    result.optBoolean("changed_delete_candidate_preserved") &&
                    result.optBoolean("delete_directory_link_missing_escape_denied"))
            }
            report.put("full_suite_passed", sections == availableSections.toSet() && settingsCase == null && objectCase == null)
            report.put("passed", true)
        } catch (error: Throwable) {
            activeSection?.let { sectionResults.put(it, "failed"); report.put("failure_section", it) }
            report.put("failure_type", error.javaClass.simpleName)
                .put("failure_message", safeFailureMessage(error))
                .put("failure_location", error.stackTrace.take(8).joinToString("\n"))
            SettingsAdaptationDeviceProbe.failureDetails(error)?.let { report.put("failure_view", it) }
        } finally {
            File(evidence, "report.json").writeText(report.toString(2))
            if (report.optJSONObject("phone_control_system")?.optString("fixture_cleanup") ==
                "opaque_dialog_retained_pending_physical_callback") {
                sendStatus(Activity.RESULT_CANCELED, Bundle().apply {
                    putString("reportPath", evidence.absolutePath)
                    putString("pending", "physical_callback_keep_opaque_fixture")
                })
                return
            }
            resumed.get()?.let { main { it.finish() } }
            finish(if (report.getBoolean("passed")) Activity.RESULT_OK else Activity.RESULT_CANCELED,
                Bundle().apply { putString("reportPath", evidence.absolutePath); putBoolean("passed", report.getBoolean("passed")) })
        }
    }

    private fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
        (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()

    private fun snapshot(name: String, root: View) {
        try {
            val frame = MaintenanceNativeFrames.await(this, root, name)
            snapshots.put(name, frame.put("passed", false))
            main {
                val texts = descendants(root).filterIsInstance<TextView>()
                    .filter { it.isShown && it.width > 0 && it.height > 0 }
                check(texts.isNotEmpty()) { "fixture_no_laid_out_text:$name" }
                frame.put("text_geometry", SettingsAdaptationDeviceProbe.verifyTextViewport(root, allowBoundedPreviews = true))
            }
            capture(name)
            frame.put("passed", true).put("window_screenshot", "$name.png")
        } catch (error: Throwable) {
            snapshots.put(name, main { MaintenanceNativeFrames.describe(root) }.put("passed", false)
                .put("failure_message", safeFailureMessage(error)))
            SettingsAdaptationDeviceProbe.failureDetails(error)?.let { snapshots.getJSONObject(name).put("failure_view", it) }
            if (main { root.isAttachedToWindow && root.hasWindowFocus() }) runCatching { capture("$name-failure") }
            throw error
        }
    }

    private fun capture(name: String) {
        val bitmap = checkNotNull(fixtureAutomation.takeScreenshot())
        try {
            val colors = HashSet<Int>()
            for (y in 0 until bitmap.height step 8) for (x in 0 until bitmap.width step 8)
                colors.add(bitmap.getPixel(x, y))
            check(colors.size > 6) { "fixture_screenshot_blank" }
            File(evidence, "$name.png").outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) }
        } finally { bitmap.recycle() }
    }

    private fun awaitActivity(orientation: Int? = null): MaintenanceFixtureActivity {
        val deadline = SystemClock.elapsedRealtime() + 10000
        while (SystemClock.elapsedRealtime() < deadline) {
            val activity = resumed.get()
            if (activity != null && main { !activity.isDestroyed && !activity.isFinishing &&
                    (orientation == null || activity.resources.configuration.orientation == orientation) }) return activity
            SystemClock.sleep(50)
        }
        error("fixture_activity_resume_timeout")
    }

    private fun safeFailureMessage(error: Throwable): String {
        val message = error.message?.trim()?.take(500) ?: return "no_message"
        // Fixture tags/codes are useful evidence; arbitrary JSON, paths and user strings are not.
        val safe = Regex("[A-Za-z0-9_ .:#()=-]{1,240}")
        val prefixes = listOf("fixture_", "settings_", "native_", "mobile.speech.", "TTS fixture failed:", "background blank")
        return if (safe.matches(message) && (prefixes.any(message::startsWith) ||
                message in listOf("Check failed.", "Required value was null."))) message
            else "redacted_non_fixture_detail"
    }

    private fun prepareEmulatorPhonePermissions() {
        check(Build.HARDWARE in setOf("ranchu", "goldfish")) { "fixture_phone_permissions_emulator_only" }
        val component = "com.yichen.android/com.yichen.android.YichenAccessibilityService"
        fun shell(command: String): String {
            val output = ParcelFileDescriptor.AutoCloseInputStream(fixtureAutomation.executeShellCommand(command)).use {
                it.bufferedReader().readText()
            }
            check(!output.contains("error", ignoreCase = true) && !output.contains("exception", ignoreCase = true)) {
                "fixture_phone_permissions_shell_rejected"
            }
            return output
        }
        shell("settings put secure accessibility_enabled 0")
        shell("settings delete secure enabled_accessibility_services")
        // Settings observers are asynchronous; a rapid delete/re-add can retain the crashed service.
        val deadline = SystemClock.elapsedRealtime() + 5000
        while (shell("dumpsys accessibility").lineSequence().any {
                it.contains("Crashed services:") && it.contains("YichenAccessibilityService")
            }) {
            check(SystemClock.elapsedRealtime() < deadline) { "fixture_phone_crashed_service_reset_timeout" }
            SystemClock.sleep(100)
        }
        shell("settings put secure enabled_accessibility_services $component")
        shell("settings put secure accessibility_enabled 1")
        report.put("phone_permission_preparation", JSONObject().put("explicit_flag", true).put("emulator_only", true)
            .put("removed_crashed_enabled_component_before_readding", true)
            .put("new_permission_or_production_authority", false).put("baseline_restored_by_mainline", false))
    }

    private fun verifyObjectComposition() {
        val cases = JSONArray()
        var failures = 0
        val result = JSONObject().put("passed", false).put("cases", cases)
            .put("coverage", "actual_attached_android_pages_literal_transport_no_business_execution")
            .put("registered_identity", false).put("business_writes", 0).put("paid_calls", 0)
            .put("system_permissions", "read_current_grant_state_only_no_changes")
            .put("requested_case", objectCase ?: "all")
        report.put("object_composition", result)
        val activity = awaitActivity()
        for (percent in listOf(100, 150)) {
            val profile = UiDisplayProfile.resolve(percent)
            val fixtures = main {
                val devicePage = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
                val device = DeviceAccess(activity, { profile }, { false }, { "" })
                device.build(devicePage)
                LibraryObjectCompositionFixtures.cases(activity, profile) +
                    OperationalObjectCompositionFixtures.cases(activity, profile) +
                    PersonaDrawnLayoutFixtures.cases(activity, profile) +
                    AdditionalHeaderFixtures.cases(activity, profile) +
                    DrawerPersonalHeaderFixtures.cases(activity, profile) +
                    ObjectCompositionCase("device-access", devicePage, close = device::close)
            }
            check(fixtures.map { it.name }.distinct().size == fixtures.size) { "fixture_object_case_names_duplicate" }
            val remaining = fixtures.toMutableList()
            try {
                for (fixture in fixtures) {
                    val name = "object-${fixture.name}-$percent"
                    if (objectCase != null && objectCase != name && !name.startsWith("$objectCase-") && !name.startsWith("${objectCase}_")) continue
                    check(Regex("[a-z0-9_-]+").matches(name)) { "fixture_object_case_name_invalid" }
                    val case = JSONObject().put("name", name).put("percent", percent).put("passed", false)
                    cases.put(case)
                    try {
                        val composed = main {
                            val panel = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
                            val header = LinearLayout(activity).apply {
                                orientation = LinearLayout.HORIZONTAL; gravity = android.view.Gravity.CENTER_VERTICAL
                                tag = "settings-header:fixture"
                            }
                            header.addView(android.widget.ImageButton(activity).apply {
                                tag = "fixture:back"; contentDescription = "返回"; setImageResource(R.drawable.ic_ui_arrow_left)
                                setBackgroundColor(android.graphics.Color.TRANSPARENT); SettingsLayout.icon(this, profile)
                            }, LinearLayout.LayoutParams(dp(activity, profile.touchTarget), dp(activity, profile.touchTarget)))
                            val title = TextView(activity).apply {
                                setText(when (fixture.page) {
                                    is PersonaPage -> R.string.ui_persona
                                    is NotebookPage -> R.string.ui_notebook_read_title
                                    is SocialGovernancePage -> R.string.ui_social_title
                                    is MemoryBrowserPage -> R.string.ui_social_directory_title
                                    is SharedChannelsPage -> R.string.ui_beichen_channels
                                    is RuntimePolicyPage -> R.string.ui_policy_title
                                    is WorkbenchPage -> R.string.ui_workbench
                                    is AutomaticTasksPage -> R.string.ui_automation
                                    is FormalAutomaticSettingsPage -> R.string.ui_auto_organize
                                    is StorageDetailsPage -> R.string.ui_storage
                                    is SequencePage -> R.string.ui_sequence_title
                                    else -> R.string.ui_device_permissions
                                })
                                SettingsLayout.text(this, profile, 20)
                            }
                            header.addView(title, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                            panel.addView(header); panel.addView(fixture.page)
                            val holder = android.widget.FrameLayout(activity)
                            // 150% exercises a narrow 320dp content column in the real window.
                            holder.addView(panel, android.widget.FrameLayout.LayoutParams(
                                if (percent == 150) dp(activity, 320) else ViewGroup.LayoutParams.MATCH_PARENT,
                                ViewGroup.LayoutParams.WRAP_CONTENT))
                            activity.showFixture(holder)
                            fixture.open()
                            (fixture.page as? SettingsPageHeaderProvider)?.let {
                                SettingsPageHeader.merge(header, title, it, profile)
                            }
                            fixture.afterHeader()
                            panel
                        }
                        waitForIdleSync()
                        main { fixture.verify() }
                        snapshot(name, composed)
                        main { SettingsAdaptationDeviceProbe.verifyAttachedWindow(composed, profile, allowBoundedPreviews = true) }
                        case
                            .put("content_width_px", main { fixture.page.width })
                            .put("header_height_px", main { (composed as ViewGroup).getChildAt(0).height })
                            .put("header", "shared_production_merge_fixture_not_full_MainActivity")
                            .put("font_scale", main { fixture.page.resources.configuration.fontScale })
                            .put("screenshot", "$name.png").put("passed", true)
                    } catch (error: Throwable) {
                        failures++
                        case.put("failure_type", error.javaClass.simpleName).put("failure_message", safeFailureMessage(error))
                        SettingsAdaptationDeviceProbe.failureDetails(error)?.let { case.put("failure_view", it) }
                        case.put("failure_location", error.stackTrace.take(5).joinToString("\n"))
                    } finally {
                        remaining.remove(fixture)
                        main { fixture.close() }
                    }
                }
            } finally { main { remaining.forEach { it.close() } } }
        }
        check(cases.length() > 0) { "fixture_object_case_not_found" }
        result.put("failed_cases", failures)
        report.put("persona_display_store", main { PersonaDisplayInfoStoreProbe.verify(activity) })
        check(failures == 0) { "fixture_object_cases_failed:$failures" }
        result.put("passed", true)
    }

    private fun verifyWindowAdaptation() {
        check(Build.VERSION.SDK_INT >= 30) { "fixture_ime_platform_required" }
        val original = awaitActivity()
        val requested = main { original.requestedOrientation }
        val orientation = main { original.resources.configuration.orientation }
        val cases = JSONArray()
        val result = JSONObject().put("passed", false).put("cases", cases)
            .put("coverage", "actual_fixture_window_portrait_landscape_and_system_ime")
            .put("registered_identity", false).put("paid_calls", 0).put("business_writes", 0)
        report.put("settings_windows", result)
        try {
            for ((request, expected, label) in listOf(
                Triple(ActivityInfo.SCREEN_ORIENTATION_PORTRAIT, Configuration.ORIENTATION_PORTRAIT, "portrait"),
                Triple(ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE, Configuration.ORIENTATION_LANDSCAPE, "landscape"))) {
                val previous = awaitActivity()
                main { previous.requestedOrientation = request }
                val activity = awaitActivity(expected)
                for (percent in listOf(100, 150)) {
                    val profile = UiDisplayProfile.resolve(percent)
                    val page = main {
                        activity.window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
                        PersonaPage(activity, profile, { operation, _, reply ->
                            check(operation == "snapshot") { "fixture_window_must_not_write:$operation" }
                            reply(personaSnapshot(), null)
                        }, { scope }).also { activity.showFixture(it); it.project(scope) }
                    }
                    val name = "settings-window-$label-$percent"
                    try {
                        main { activity.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(page.windowToken, 0) }
                        MaintenanceNativeFrames.await(this, page, name) {
                            page.rootWindowInsets?.isVisible(WindowInsets.Type.ime()) == false
                        }
                        snapshot(name, page)
                        main { SettingsAdaptationDeviceProbe.verifyAttachedWindow(page, profile) }
                        val composition = main {
                            val avatar = checkNotNull(page.findViewWithTag<View>("persona:avatar-preview"))
                            val edit = checkNotNull(page.findViewWithTag<View>("persona:avatar-choose"))
                            val clear = checkNotNull(page.findViewWithTag<View>("persona:avatar-clear"))
                            val nameField = checkNotNull(page.findViewWithTag<View>("persona:name"))
                            val personality = checkNotNull(page.findViewWithTag<View>("persona:personality"))
                            fun bounds(view: View): Rect {
                                val origin = IntArray(2).also(view::getLocationOnScreen)
                                return Rect(origin[0], origin[1], origin[0] + view.width, origin[1] + view.height)
                            }
                            check(avatar.width > edit.width && avatar.height > edit.height) { "identity_subject_smaller_than_tool" }
                            check(edit.width >= dp(activity, profile.touchTarget) && clear.width >= dp(activity, profile.touchTarget)) { "identity_tool_target_shrunk" }
                            check(edit.width - edit.paddingLeft - edit.paddingRight <= dp(activity, profile.toolbarGlyph)) { "identity_tool_glyph_dominates" }
                            val identity = checkNotNull(page.findViewWithTag<View>("persona:identity"))
                            val birthday = checkNotNull(page.findViewWithTag<View>("persona:display-birthday"))
                            val remark = checkNotNull(page.findViewWithTag<View>("persona:display-remark"))
                            val identityBounds = bounds(identity)
                            check(listOf(nameField, birthday, remark).all { identityBounds.contains(bounds(it)) && bounds(it).left >= bounds(avatar).right }) {
                                "fixture_identity_right_fields_not_grouped:identity=$identityBounds,avatar=${bounds(avatar)}," +
                                    listOf(nameField, birthday, remark).joinToString { "${it.tag}=${bounds(it)}" }
                            }
                            check(personality.parent === identity.parent && bounds(personality).top >= identityBounds.bottom) {
                                "personality_not_full_width_below_identity"
                            }
                            check(!Rect.intersects(bounds(avatar), bounds(edit)) && !Rect.intersects(bounds(avatar), bounds(personality)) &&
                                !Rect.intersects(bounds(edit), bounds(clear))) { "identity_composite_overlap" }
                            JSONObject().put("avatar_side_px", avatar.width).put("tool_target_px", edit.width)
                                .put("tool_glyph_px", edit.width - edit.paddingLeft - edit.paddingRight)
                                .put("group_orientation", (identity as LinearLayout).orientation)
                                .put("meaningful_group_verified", true)
                        }
                        val editor = main { checkNotNull(page.findViewWithTag<EditText>("persona:personality")) }
                        main {
                            check(editor.requestFocus()) { "fixture_ime_focus_rejected" }
                            val manager = activity.getSystemService(InputMethodManager::class.java)
                            check(manager.showSoftInput(editor, InputMethodManager.SHOW_IMPLICIT)) { "fixture_ime_request_rejected" }
                        }
                        MaintenanceNativeFrames.await(this, page, "$name-ime") {
                            page.rootWindowInsets?.isVisible(WindowInsets.Type.ime()) == true
                        }
                        main { editor.requestRectangleOnScreen(Rect(0, 0, editor.width, minOf(editor.height, dp(activity, profile.touchTarget))), true) }
                        MaintenanceNativeFrames.await(this, page, "$name-ime-editor-visible") {
                            val visible = Rect(); val viewport = Rect()
                            activity.window.decorView.getWindowVisibleDisplayFrame(viewport)
                            val origin = IntArray(2).also(editor::getLocationOnScreen)
                            val screen = Rect(origin[0], origin[1], origin[0] + editor.width, origin[1] + editor.height)
                            page.rootWindowInsets?.isVisible(WindowInsets.Type.ime()) == true &&
                                editor.getGlobalVisibleRect(visible) && screen.intersect(viewport) &&
                                screen.height() >= minOf(editor.lineHeight, dp(activity, profile.touchTarget)) &&
                                visible.height() >= minOf(editor.lineHeight, dp(activity, profile.touchTarget))
                        }
                        snapshot("$name-ime", page)
                        val ime = main {
                            val bounds = Rect(); val viewport = Rect()
                            activity.window.decorView.getWindowVisibleDisplayFrame(viewport)
                            val origin = IntArray(2).also(editor::getLocationOnScreen)
                            val screen = Rect(origin[0], origin[1], origin[0] + editor.width, origin[1] + editor.height)
                            check(editor.getGlobalVisibleRect(bounds) && screen.intersect(viewport) &&
                                screen.height() >= minOf(editor.lineHeight, dp(activity, profile.touchTarget)) &&
                                bounds.height() >= minOf(editor.lineHeight, dp(activity, profile.touchTarget))) { "fixture_ime_editor_occluded" }
                            JSONObject().put("visible", true).put("viewport_height_px", viewport.height())
                                .put("editor_visible_height_px", bounds.height())
                        }
                        val command = main { checkNotNull(page.findViewWithTag<View>("persona:create")) }
                        main {
                            val scroll = generateSequence(command.parent) { it.parent }
                                .filterIsInstance<android.widget.ScrollView>().firstOrNull()
                                ?: error("fixture_ime_scroll_parent_missing")
                            // Exercise the actual scroll range, without stealing editor focus or pressing the command.
                            scroll.scrollTo(0, scroll.getChildAt(0).bottom + scroll.paddingBottom)
                        }
                        snapshot("$name-ime-command", page)
                        main {
                            val bounds = Rect(); val viewport = Rect()
                            activity.window.decorView.getWindowVisibleDisplayFrame(viewport)
                            val visible = command.getGlobalVisibleRect(bounds)
                            val origin = IntArray(2).also(command::getLocationOnScreen)
                            val screen = Rect(origin[0], origin[1], origin[0] + command.width, origin[1] + command.height)
                            val rootOrigin = IntArray(2).also(command.rootView::getLocationOnScreen)
                            val scroll = generateSequence(command.parent) { it.parent }.filterIsInstance<android.widget.ScrollView>().firstOrNull()
                            result.put("command_geometry", JSONObject().put("orientation", label).put("percent", percent)
                                .put("visible", visible).put("bounds", bounds.toShortString()).put("viewport", viewport.toShortString())
                                .put("bounds_coordinate_space", "root_view").put("screen_bounds", screen.toShortString())
                                .put("root_screen_origin", JSONArray(rootOrigin.toList()))
                                .put("width", command.width).put("height", command.height).put("scroll_y", scroll?.scrollY)
                                .put("scroll_height", scroll?.height).put("content_height", scroll?.getChildAt(0)?.height))
                            // Visible clipping is root-relative; display frame and
                            // getLocationOnScreen use the same SCREEN coordinates.
                            check(visible && viewport.contains(screen) &&
                                bounds.width() >= command.width && bounds.height() >= command.height) { "fixture_ime_command_unreachable" }
                            check(command.width >= dp(activity, profile.touchTarget) && command.height >= dp(activity, profile.touchTarget)) {
                                "fixture_ime_command_touch_target"
                            }
                        }
                        cases.put(JSONObject().put("orientation", label).put("percent", percent)
                            .put("actual_window_width_px", main { activity.window.decorView.width })
                            .put("ime", ime).put("composition", composition).put("command_reachable_without_execution", true).put("passed", true))
                    } finally {
                        main {
                            activity.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(page.windowToken, 0)
                            page.release()
                        }
                    }
                }
            }
            result.put("passed", true)
        } finally {
            val activity = awaitActivity()
            main { activity.requestedOrientation = requested }
            awaitActivity(orientation)
            result.put("activity_orientation_restored", true)
        }
    }

    private fun dp(activity: Activity, value: Int) = (value * activity.resources.displayMetrics.density + .5f).toInt()

    private fun personaSnapshot() = JSONObject()
        .put("appearance", JSONObject().put("ai_name", "北辰（界面样本）"))
        .put("personality", "保持独立思考，认真理解用户的意图；需要确认时明确提问，未知结果不重复执行。")
        .put("work_modes", JSONArray()
            .put(JSONObject().put("mode_id", 1).put("title", "日常陪伴").put("prompt", "自然交流，保持清晰与真诚。"))
            .put(JSONObject().put("mode_id", 3).put("title", "专注工作").put("prompt", "先核实事实，再完成当前任务。")))
        .put("work_mode_selection", JSONObject().put("mode_id", 3)).put("expected_base_revision", 1)

    private fun proposal(history: Boolean) = JSONObject().put("proposal_id", if (history) "fixture-history" else "fixture-active")
        .put("reason", if (history) "历史人格修改样本" else "完善日常陪伴的表达与工作状态")
        .put("state", if (history) "rejected" else "pending")
        .put("created_at_unix_ms", 1791676800000L).put("deadline_at_unix_ms", 1792281600000L)
        .put("voters", JSONArray().put(JSONObject().put("principal_kind", "person").put("principal_id", "fixture-person")))
        .put("votes", JSONArray()).put("required_approvals", 1)

    private fun verifyPersona(activity: MaintenanceFixtureActivity) {
        val page = main {
            PersonaPage(activity, UiDisplayProfile.resolve(100), { operation, payload, reply ->
                val response = when (operation) {
                    "snapshot", "candidate" -> personaSnapshot()
                    "proposals" -> JSONObject().put("total", 1).put("records", JSONArray()
                        .put(proposal(payload.getString("collection") == "history")))
                    "proposal" -> proposal(payload.getString("proposal_id") == "fixture-history")
                    else -> error("fixture_must_not_write:$operation")
                }
                reply(response, null)
            }, { scope }, { "fixture-person" }).also { activity.showFixture(it); it.project(scope) }
        }
        snapshot("persona-editor", page)
        main { check(page.findViewWithTag<View>("persona:tab:active").performClick()) }
        snapshot("persona-active", page)
        main { check(page.findViewWithTag<View>("persona:proposal:fixture-active").performClick()) }
        waitForIdleSync()
        val dialog = main { PersonaPage::class.java.getDeclaredField("dialog").apply { isAccessible = true }.get(page) as AlertDialog }
        main {
            check(dialog.window!!.decorView.findViewWithTag<View>("persona:vote-yes") != null)
            check(dialog.window!!.decorView.findViewWithTag<View>("persona:vote-no") != null)
        }
        snapshot("persona-vote", main { dialog.window!!.decorView })
        main { dialog.dismiss(); check(page.findViewWithTag<View>("persona:tab:history").performClick()) }
        snapshot("persona-history", page)
        main { check(page.findViewWithTag<View>("persona:proposal:fixture-history") != null); page.release() }
        report.put("persona_editor_active_history_votes_actual_views", true)
    }

    private fun verifyCognition(activity: MaintenanceFixtureActivity) {
        var automaticOpened = false
        var ingestBlocked = true
        val manual = main {
            FormalMemoryPage(activity, UiDisplayProfile.resolve(100), { operation, _, reply ->
                check(operation == "snapshot") { "fixture_must_not_execute_formal:$operation" }
                reply(JSONObject().put("manual", JSONObject().put("ready", true).put("automatic_organizing", false)
                    .put("coordinator_initialized", true).put("reason_code", JSONObject.NULL)
                    .put("supported_manual_kinds", JSONArray(FormalMemoryUiContract.kinds))
                    .put("deferred_manual_kinds", JSONArray()).put("checked_at_unix_ms", System.currentTimeMillis())
                    .put("chains", JSONArray(FormalMemoryUiContract.kinds.map { kind ->
                        JSONObject().put("task_kind", kind).put("period_key", when (kind) {
                            "weekly_journal" -> "2026-W40"
                            "monthly_journal" -> "2026-09"
                            "yearly_journal" -> "2026"
                            else -> "2026-10-11"
                        }).put("eligible", true).put("reason_code", JSONObject.NULL)
                            .put("last_completed_at_unix_ms", JSONObject.NULL).put("organized_through_unix_ms", JSONObject.NULL)
                    })))
                    .put("health", JSONObject().put("status", "available").put("formal_business_status", "available")
                        .put("m01_watermark", 0).put("memory_ingest_block", if (ingestBlocked)
                            JSONObject().put("diagnostic_schema_version", 1)
                                .put("code", "mobile.memory.logical_material_exceeds_budget")
                                .put("last_attempt_only", true).put("stage", "m01_ingest")
                                .put("budget", "projection_aggregate").put("actual_bytes", 18878974)
                                .put("limit_bytes", 16777216) else JSONObject.NULL)), null)
            }, { scope }, onAutomaticSettings = { automaticOpened = true }).also {
                activity.showFixture(it); it.project(scope); it.setForeground(true)
            }
        }
        snapshot("cognition-ingest-blocked", manual)
        main {
            check(descendants(manual).filterIsInstance<TextView>().any {
                it.isShown && it.text == activity.getString(R.string.ui_formal_memory_ingest_blocked)
            }) { "fixture_ingest_notice_not_visible" }
            ingestBlocked = false
            val refresh = FormalMemoryPage::class.java.getDeclaredField("refresh").apply { isAccessible = true }.get(manual) as View
            check(refresh.isShown && refresh.isEnabled && refresh.performClick())
        }
        snapshot("cognition-current", manual)
        main { check(descendants(manual).filterIsInstance<TextView>().none {
            it.isShown && it.text == activity.getString(R.string.ui_formal_memory_ingest_blocked)
        }) }
        report.put("memory_ingest_block_notice_and_clear_actual_view_synthetic_health", true)
        main {
            check(descendants(manual).none { it is EditText })
            check(FormalMemoryUiContract.kinds.all { kind ->
                manual.findViewWithTag<View>("formal:start:$kind")?.isEnabled == true
                    && manual.findViewWithTag<View>("formal:through:$kind") != null
            }) { "fixture_six_manual_entries_missing" }
            val automatic = descendants(manual).first { it.tag == "formal:automatic" }
            check(automatic.performClick() && automaticOpened)
            manual.release()
        }
        val automatic = main {
            FormalAutomaticSettingsPage(activity, UiDisplayProfile.resolve(100), { operation, _, reply ->
                check(operation == "automatic.status") { "fixture_must_not_enable_automatic:$operation" }
                val chains = JSONObject().apply { FormalMemoryUiContract.kinds.forEach { put(it, true) } }
                reply(JSONObject().put("enabled", false).put("driver_bound", true).put("revision", 1)
                    .put("chains", chains).put("timezone_name", "Asia/Hong_Kong"), null)
            }, { scope }).also { activity.showFixture(it); it.setForeground(true) }
        }
        snapshot("cognition-automatic", automatic)
        main { automatic.release() }
        report.put("cognition_no_time_input_same_automatic_navigation_actual_views", true)
    }
}
