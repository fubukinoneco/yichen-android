package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.accessibilityservice.AccessibilityServiceInfo
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Rect
import android.graphics.Typeface
import android.os.Build
import android.os.Bundle
import android.os.Parcel
import android.os.Process
import android.os.SystemClock
import android.text.SpannableString
import android.text.Spanned
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import android.text.method.LinkMovementMethod
import android.text.style.ClickableSpan
import android.util.Log
import android.util.TypedValue
import android.view.KeyEvent
import android.view.View
import android.view.ViewGroup
import android.view.accessibility.AccessibilityNodeInfo
import android.view.inspector.WindowInspector
import android.widget.CheckBox
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.TextView
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.math.BigInteger
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

/** A separate, model-free runner; it never configures, submits, or cancels a Run. */
class UiShellInstrumentation : Instrumentation() {
    private val completed = AtomicBoolean(false)
    private val current = AtomicReference<Activity?>()
    private val liveActivities = LinkedHashSet<Activity>()
    private val lifecycleLock = Any()
    private val lifecycleEvents = JSONArray()
    private val saveCount = AtomicInteger(0)
    private val secretSaved = AtomicBoolean(false)
    private val layoutFailure = AtomicReference<JSONObject?>()
    private val checks = JSONArray()
    private val screenshots = JSONObject()
    private val conversationEvidence = JSONObject()
    private val displayCases = JSONArray()
    private var conversationSandbox: UiConversationSandbox? = null
    private var layoutOnly = false
    @Volatile private var stage = "runner_start"
    @Volatile private var operation = "runner_start"
    @Volatile private var operationStarted = SystemClock.uptimeMillis()
    @Volatile private var currentDisplayPercent = 100
    @Volatile private var runDirectory: File? = null
    private var originalOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        layoutOnly = arguments?.getString("layoutOnly")?.equals("true", true) == true
        start()
    }

    override fun callActivityOnCreate(activity: Activity, icicle: Bundle?) {
        super.callActivityOnCreate(activity, icicle)
        if (activity is MainActivity) {
            liveActivities.add(activity)
            recordLifecycle("created", activity)
        }
    }

    override fun callActivityOnResume(activity: Activity) {
        super.callActivityOnResume(activity)
        if (activity is MainActivity) {
            if (!activity.isFinishing && !activity.isDestroyed) current.set(activity)
            recordLifecycle("resumed", activity)
        }
    }

    override fun callActivityOnDestroy(activity: Activity) {
        super.callActivityOnDestroy(activity)
        if (activity is MainActivity) {
            liveActivities.remove(activity)
            current.compareAndSet(activity, null)
            recordLifecycle("destroyed", activity)
        }
    }

    override fun callActivityOnSaveInstanceState(activity: Activity, outState: Bundle) {
        super.callActivityOnSaveInstanceState(activity, outState)
        if (activity !is MainActivity) return
        saveCount.incrementAndGet()
        val parcel = Parcel.obtain()
        try {
            parcel.writeBundle(outState)
            val bytes = parcel.marshall()
            if (contains(bytes, TEST_SECRET.toByteArray(Charsets.UTF_8)) ||
                contains(bytes, TEST_SECRET.toByteArray(Charsets.UTF_16LE))) {
                secretSaved.set(true)
            }
        } finally {
            parcel.recycle()
        }
    }

    override fun onStart() {
        val watchdog = Executors.newSingleThreadScheduledExecutor { task ->
            Thread(task, "yichen-ui-watchdog").apply { isDaemon = true }
        }
        watchdog.schedule({
            complete(false, JSONObject()
                .put("stage", "runner_timeout")
                .put("last_stage", stage)
                .put("last_operation", operation)
                .put("display_percent", currentDisplayPercent)
                .put("operation_elapsed_ms", SystemClock.uptimeMillis() - operationStarted)
                .put("thread_diagnostics", threadDiagnostics())
                .put("error", "UI instrumentation exceeded $TOTAL_TIMEOUT_SECONDS seconds"))
        }, TOTAL_TIMEOUT_SECONDS, TimeUnit.SECONDS)
        var passed = false
        var failure: Throwable? = null
        var cleanupFailure: Throwable? = null
        var failureScreenshotError: Throwable? = null
        try {
            val sandbox = File(targetContext.cacheDir, "ui-shell-tests").canonicalFile
            val directory = File(sandbox, UUID.randomUUID().toString()).canonicalFile
            check(directory.parentFile == sandbox && directory.mkdirs()) { "Cannot create UI test evidence directory" }
            runDirectory = directory
            check(!Python.isStarted()) { "The UI-only process already initialized Python" }
            val businessBefore = businessStorage()
            val presentationBefore = businessStorage(File(targetContext.filesDir, "ui"))
            val preferencesDirectory = File(targetContext.applicationInfo.dataDir, "shared_prefs")
            val preferencesBefore = businessStorage(preferencesDirectory)
            val isolated = UiConversationSandbox(targetContext, directory)
            conversationSandbox = isolated
            onMain { isolated.install() }
            val isolatedBusinessBefore = businessStorage(File(isolated.files, "beichen"))
            conversationEvidence.put("isolated_root", isolated.root.relativeTo(targetContext.cacheDir.canonicalFile).invariantSeparatorsPath)
                .put("isolation", "Test APK injects a real HubOwner with its own filesDir; no production test switch")
            verifySelectableTextClassification()
            verifyLayoutAssertionContracts()
            uiAutomation.serviceInfo = uiAutomation.serviceInfo.apply {
                flags = flags or AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS
            }
            stage = "cold_start"
            sendStatus(1, Bundle().apply { putString("stream", "Starting model-free native UI navigation tests\n") })
            val activity = launchIsolatedActivity()
            originalOrientation = onMain { activity.requestedOrientation }
            assertPage("chat")
            check(isolated.readStore().metadata["display_percent"] == "100") {
                "A fresh isolated UI store did not persist the confirmed default display profile 100"
            }
            assertChatDisplayTokens(100)
            record("display_default_100", "The empty isolated presentation store and actual chat font/touch tokens used the confirmed default 100")
            screenshot("chat", "chat")
            record("cold_start_chat", "Cold launch entered the native chat page before opening any management page")
            if (layoutOnly) {
                visitLayouts()
                verifyDisplayLayouts()
            } else {
                verifyNavigation()
                verifyConversations()
                verifyDisplayChoicesAndPersistence()
            }
            stage = "no_business_side_effects"
            isolated.assertModelFree()
            check(businessStorage() == businessBefore) { "Management navigation changed files/beichen" }
            check(businessStorage(File(targetContext.filesDir, "ui")) == presentationBefore) {
                "Isolated UI tests changed the user's conversation storage"
            }
            check(businessStorage(preferencesDirectory) == preferencesBefore) {
                "Display settings changed the user's SharedPreferences"
            }
            check(businessStorage(File(isolated.files, "beichen")) == isolatedBusinessBefore) {
                "Conversation management changed isolated business storage"
            }
            record("model_free_navigation", "Python/bridge/worker remained uninitialized; user and isolated business storage were unchanged")
            record("user_conversations_untouched", "All session writes were isolated; the user's files/ui inventory and bytes were unchanged")
            check(!secretSaved.get()) { "The saved Activity state contained the test-only secret" }
            passed = true
        } catch (error: Throwable) {
            failure = error
            try {
                if (!completed.get() && current.get() != null) {
                    onMain {
                        descendants(decor()).filterIsInstance<EditText>()
                            .filter { it.tag == "model:api_key" }.forEach { it.text.clear() }
                    }
                    waitForIdleSync()
                    captureScreenshot("failure")
                }
            } catch (captureError: Throwable) {
                failureScreenshotError = captureError
            }
        } finally {
            try {
                finishIsolatedActivities("all test Activities to finish", restoreOrientation = true)
            } catch (error: Throwable) {
                cleanupFailure = error
                passed = false
            }
            try {
                onMain {
                    check(liveActivities.isEmpty()) { "Cannot restore the owner while a test Activity is still alive" }
                    conversationSandbox?.restore()
                }
            } catch (error: Throwable) {
                cleanupFailure?.addSuppressed(error) ?: run { cleanupFailure = error }
                passed = false
            }
            watchdog.shutdownNow()
        }
        val report = JSONObject()
            .put("stage", if (passed) "complete" else stage)
            .put("last_operation", operation)
            .put("mode", if (layoutOnly) "layout_only" else "navigation")
            .put("android_api", Build.VERSION.SDK_INT)
            .put("android_abis", JSONArray(Build.SUPPORTED_ABIS.toList()))
            .put("process_id", Process.myPid())
            .put("target_package", targetContext.packageName)
            .put("checks", checks)
            .put("screenshots", screenshots)
            .put("activity_save_count", saveCount.get())
            .put("secret_in_saved_state", secretSaved.get())
            .put("layout_failure", layoutFailure.get() ?: JSONObject.NULL)
            .put("conversation_evidence", conversationEvidence)
            .put("display_cases", displayCases).put("display_percent", currentDisplayPercent)
            .put("business_scope", "No backend was started and no send, connection, or cancellation control was invoked")
            .put("limitations", JSONArray()
                .put("No real active Run, paged history, or IME-back scenario is exercised")
                .put("Synthetic poll/accepted fixtures prove Kotlin projection routing only, not live Xingshi/model/interaction execution")
                .put("Fresh-owner reopening is in-process; it is not Android process-death testing")
                .put("The >100-row paging boundary and maximum-length session ID exhaustion are not exercised")
                .apply { if (layoutOnly) put("Lifecycle contracts are exercised only by navigation mode") })
        failure?.let { report.put("error_type", it.javaClass.name).put("error", Log.getStackTraceString(it)) }
        cleanupFailure?.let { report.put("cleanup_error", Log.getStackTraceString(it)) }
        failureScreenshotError?.let { report.put("failure_screenshot_error", Log.getStackTraceString(it)) }
        complete(passed, report)
    }

    private fun visitLayouts() {
        stage = "layout_pages"
        clickDescription("打开对话栏")
        assertDrawer()
        screenshot("drawer", "drawer")
        clickDescription("打开设置")
        assertSettings()
        screenshot("settings", "settings")
        clickLabel("易辰框架")
        screenshot("framework", "framework")
        backButton("settings")
        visitModel()
        backButton("furnace")
        backButton("beichen")
        backButton("settings")
        backButton("drawer")
        clickDescription("关闭对话栏")
        assertPage("chat")
        clickDescription("打开易辰主页")
        assertHome()
        screenshot("home", "home")
        clickLabel("灵感生成")
        assertInspiration()
        screenshot("inspiration", "inspiration")
        backButton("home")
        backButton("chat")
        record("responsive_page_layouts", "Visible controls were within their page; screenshots cover the native page tree")
    }

    private fun verifyNavigation() {
        val initial = current.get()
        setField("chat:input", TEST_DRAFT)
        stage = "drawer_navigation"
        clickDescription("打开对话栏")
        assertDrawer()
        screenshot("drawer", "drawer")
        clickTag("conversation:${isolated().readStore().selected}")
        assertPage("chat")
        assertField("chat:input", TEST_DRAFT)
        clickDescription("打开对话栏")
        clickDescription("打开设置")
        assertSettings()
        screenshot("settings", "settings")
        clickLabel("易辰框架")
        assertPage("framework")
        screenshot("framework", "framework")
        clickLabel(targetContext.getString(R.string.ui_appearance))
        assertPage("appearance")
        systemBack("framework")
        backButton("settings")
        systemBack("drawer")
        assertDrawer()
        clickDescription("关闭对话栏")
        assertPage("chat")
        assertField("chat:input", TEST_DRAFT)
        record("drawer_settings_return_source", "Both toolbar and system Back returned through the framework group to the original drawer")

        stage = "home_navigation"
        clickDescription("打开易辰主页")
        assertHome()
        screenshot("home", "home")
        clickDescription("打开设置")
        assertSettings()
        visitModel()
        backButton("furnace")
        systemBack("beichen")
        backButton("settings")
        backButton("home")
        assertHome()
        clickLabel("灵感生成")
        assertInspiration()
        screenshot("inspiration", "inspiration")
        systemBack("home")
        backButton("chat")
        assertField("chat:input", TEST_DRAFT)
        check(current.get() === initial) { "Ordinary management navigation replaced the Activity" }
        record("home_settings_return_source", "Nested Beichen pages returned to the originating home without replacing the chat Activity")
        record("draft_survives_navigation", "The unsent chat draft survived drawer, home, settings, and inspiration navigation")

        stage = "rotation_and_recreation"
        clickDescription("打开对话栏")
        clickDescription("打开设置")
        visitModel(capture = false)
        setField("model:base_url", TEST_URL)
        setField("model:model_id", TEST_MODEL)
        onMain { required<CheckBox>("model:allow_nonlocal").isChecked = true }
        setField("model:api_key", TEST_SECRET)
        rotate(Configuration.ORIENTATION_LANDSCAPE, ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE)
        assertModelDraft()
        screenshot("model-landscape", "model")
        rotate(Configuration.ORIENTATION_PORTRAIT, ActivityInfo.SCREEN_ORIENTATION_PORTRAIT)
        assertModelDraft()
        setField("model:api_key", TEST_SECRET)
        val savesBefore = saveCount.get()
        recreate()
        assertPage("model")
        assertModelDraft()
        check(saveCount.get() > savesBefore) { "Activity.recreate did not exercise saved instance state" }
        check(!secretSaved.get()) { "Activity state serialized the test-only secret" }
        screenshot("model-recreated", "model")
        backButton("furnace")
        systemBack("beichen")
        backButton("settings")
        systemBack("drawer")
        clickDescription("关闭对话栏")
        assertPage("chat")
        assertField("chat:input", TEST_DRAFT)
        record("model_draft_lifecycle", "Rotation and Activity.recreate retained non-secret fields and navigation while clearing the secret")
        record("drawer_source_after_recreation", "Recreated nested settings returned to the drawer and retained the chat draft")

        stage = "home_source_recreation"
        clickDescription("打开易辰主页")
        clickDescription("打开设置")
        recreate()
        assertSettings()
        systemBack("home")
        assertHome()
        backButton("chat")
        assertField("chat:input", TEST_DRAFT)
        record("home_source_after_recreation", "Recreated settings retained the independent home return source")
    }

    private fun verifyDisplayLayouts() {
        stage = "display_layout_prepare"
        val id = newConversation()
        renameConversation(id, TEST_LONG_TITLE)
        selectConversation(id)
        setField("chat:input", TEST_DISPLAY_DRAFT)
        injectPoll(listOf(syntheticDelivery("ui-test-display-response", id, TEST_DISPLAY_MESSAGE)))
        DISPLAY_EXPECTED.forEach { expected ->
            val started = SystemClock.uptimeMillis()
            stage = "display_${expected.percent}_layout"
            openAppearance(fromDrawer = false)
            chooseDisplayProfile(expected.percent)
            screenshot("display-${expected.percent}-appearance", "appearance")
            backButton("framework")
            backButton("settings")
            backButton("home")
            assertContentInset("home", expected)
            screenshot("display-${expected.percent}-home", "home")
            backButton("chat")
            assertChatDisplayTokens(expected.percent)
            assertField("chat:input", TEST_DISPLAY_DRAFT)
            assertChatMessage(TEST_DISPLAY_MESSAGE, true)
            screenshot("display-${expected.percent}-chat", "chat")
            openDrawer()
            assertConversationTitle(id)
            onMain { assertDp(required<View>("conversation:$id").minimumHeight,
                expected.conversationRowDp, "conversation row minimum height") }
            screenshot("display-${expected.percent}-drawer", "drawer")
            val beforeCancel = isolated().readStore()
            openConversationMenu(id, R.string.ui_delete_conversation)
            awaitDialog(R.string.ui_delete_conversation_confirm)
            screenshotDialog("display-${expected.percent}-delete-confirm")
            clickDialogButton("button2")
            assertDrawer()
            check(isolated().readStore() == beforeCancel) { "A display-layout confirmation check changed its test conversation" }
            clickDescription("关闭对话栏")
            assertPage("chat")
            openModelForDisplay()
            assertModelDisplayTokens(expected)
            screenshot("display-${expected.percent}-model", "model")
            returnModelToChat()
            assertField("chat:input", TEST_DISPLAY_DRAFT)
            isolated().assertModelFree()
            val elapsed = SystemClock.uptimeMillis() - started
            check(elapsed <= DISPLAY_CASE_BUDGET_MS) { "Display ${expected.percent} exceeded its bounded layout-case budget: ${elapsed}ms" }
            displayCases.put(JSONObject().put("kind", "layout").put("percent", expected.percent)
                .put("elapsed_ms", elapsed).put("passed", true)
                .put("pages", JSONArray(listOf("appearance", "home", "chat", "drawer", "delete_confirmation", "model")))
                .put("viewport", viewportEvidence()))
        }
        openAppearance(fromDrawer = false)
        chooseDisplayProfile(100)
        returnAppearanceToChat(fromDrawer = false)
        record("display_five_preset_layouts", "All five native choices were checked across six representative surfaces with a long title, selectable response and cancellable confirmation")
    }

    private fun verifyDisplayChoicesAndPersistence() {
        stage = "display_choices_and_persistence"
        setField("chat:input", TEST_DISPLAY_DRAFT)
        openAppearance(fromDrawer = true)
        assertDisplayChoices(100)
        DISPLAY_EXPECTED.forEach { expected ->
            val started = SystemClock.uptimeMillis()
            chooseDisplayProfile(expected.percent)
            displayCases.put(JSONObject().put("kind", "choice").put("percent", expected.percent)
                .put("elapsed_ms", SystemClock.uptimeMillis() - started).put("passed", true))
        }
        val savesBefore = saveCount.get()
        recreate()
        assertPage("appearance")
        assertDisplayChoices(150)
        check(saveCount.get() > savesBefore) { "Display settings recreation did not save the navigation state" }
        returnAppearanceToChat(fromDrawer = true)
        assertField("chat:input", TEST_DISPLAY_DRAFT)
        assertChatDisplayTokens(150)
        val beforeReopen = isolated().readStore()
        restartIsolatedOwner()
        check(isolated().readStore() == beforeReopen && isolated().displayPercent() == 150) {
            "A fresh owner did not retain the committed display setting and conversations"
        }
        assertChatDisplayTokens(150)
        assertField("chat:input", TEST_DISPLAY_DRAFT)
        record("display_profile_persistence", "Native choices wrote only presentation metadata; Activity recreation and a fresh owner retained 150, the drawer return source and draft")

        stage = "display_model_secret_boundary"
        openModelForDisplay()
        setField("model:base_url", TEST_URL)
        setField("model:model_id", TEST_MODEL)
        onMain { required<CheckBox>("model:allow_nonlocal").isChecked = true }
        setField("model:api_key", TEST_SECRET)
        recreate()
        assertModelDraft()
        backButton("furnace")
        backButton("beichen")
        backButton("settings")
        clickLabel("易辰框架")
        clickLabel(targetContext.getString(R.string.ui_appearance))
        chooseDisplayProfile(100)
        backButton("framework")
        backButton("settings")
        visitModel(capture = false)
        assertModelDraft()
        assertModelDisplayTokens(displayExpected(100))
        check(!secretSaved.get() && !isolated().readStore().toJson().toString().contains(TEST_SECRET)) {
            "A display/lifecycle change persisted the test-only model secret"
        }
        screenshot("display-model-restored", "model")
        returnModelToChat()
        assertField("chat:input", TEST_DISPLAY_DRAFT)
        assertChatDisplayTokens(100)
        record("display_model_secret_boundary", "Changing display preset retained non-secret model draft and chat input; recreated credentials stayed empty and absent from Bundle/SQLite")
    }

    private fun openAppearance(fromDrawer: Boolean) {
        if (fromDrawer) openDrawer() else {
            clickDescription("打开易辰主页")
            assertHome()
        }
        clickDescription("打开设置")
        assertSettings()
        clickLabel("易辰框架")
        assertPage("framework")
        clickLabel(targetContext.getString(R.string.ui_appearance))
        assertPage("appearance")
    }

    private fun returnAppearanceToChat(fromDrawer: Boolean) {
        systemBack("framework")
        backButton("settings")
        systemBack(if (fromDrawer) "drawer" else "home")
        if (fromDrawer) clickDescription("关闭对话栏") else backButton("chat")
        assertPage("chat")
    }

    private fun openModelForDisplay() {
        clickDescription("打开易辰主页")
        assertHome()
        clickDescription("打开设置")
        assertSettings()
        visitModel(capture = false)
    }

    private fun returnModelToChat() {
        backButton("furnace")
        backButton("beichen")
        backButton("settings")
        backButton("home")
        backButton("chat")
    }

    private fun chooseDisplayProfile(percent: Int) {
        stage = "display_${percent}_choice"
        val before = isolated().readStore()
        val environment = onMain { Pair(decor().resources.displayMetrics.density, decor().resources.configuration.fontScale) }
        currentDisplayPercent = percent
        clickTag("display:profile:$percent")
        assertPage("appearance")
        assertDisplayChoices(percent)
        val after = isolated().readStore()
        check(after.metadata["display_percent"] == percent.toString() &&
            after.copy(metadata = after.metadata - "display_percent") == before.copy(metadata = before.metadata - "display_percent")) {
            "A display choice changed session IDs, drafts, messages, counters or unrelated metadata"
        }
        onMain { check(environment == Pair(decor().resources.displayMetrics.density, decor().resources.configuration.fontScale)) {
            "A fixed display preset changed Android density or fontScale"
        } }
        isolated().assertModelFree()
    }

    private fun assertDisplayChoices(percent: Int) {
        val expected = displayExpected(percent)
        onMain {
            val group = required<RadioGroup>("display:profiles")
            val choices = descendants(group).filterIsInstance<RadioButton>().toList()
            check(choices.map { it.tag }.toSet() == DISPLAY_EXPECTED.map { "display:profile:${it.percent}" }.toSet() && choices.size == 5) {
                "The native display group did not expose exactly five fixed choices"
            }
            check(choices.filter { it.isChecked }.map { it.tag } == listOf("display:profile:$percent")) {
                "The native radio selection did not match persisted display percentage"
            }
            choices.forEach { choice ->
                assertFont(choice, expected.choiceSp, "display choice")
                assertDp(choice.minimumHeight, expected.touchDp, "display choice minimum touch height")
            }
            check(required<TextView>("display:summary").text.toString() ==
                targetContext.getString(R.string.ui_display_size_summary, percent)) { "The appearance summary did not follow its selected preset" }
        }
        assertContentInset("appearance", expected)
    }

    private fun assertChatDisplayTokens(percent: Int) {
        val expected = displayExpected(percent)
        val stored = isolated().readStore()
        val titleText = stored.row(stored.selected).label
        onMain {
            assertFont(required<EditText>("chat:input"), expected.bodySp, "chat input")
            val title = descendants(required<View>("page:chat")).filterIsInstance<TextView>()
                .firstOrNull { it.text.toString() == titleText } ?: error("Missing current conversation title")
            assertFont(title, expected.titleSp, "chat title")
            descendants(required<View>("chat:messages")).filterIsInstance<TextView>()
                .filter { it.isTextSelectable }.forEach { assertFont(it, expected.bodySp, "selectable transcript") }
            listOf("nav:drawer", "nav:home").forEach { tag ->
                val control = required<ImageButton>(tag)
                assertDp(control.width, expected.touchDp, "$tag touch width")
                assertDp(control.height, expected.touchDp, "$tag touch height")
                assertDp(control.paddingLeft, expected.toolbarPaddingDp, "$tag icon padding")
            }
        }
    }

    private fun assertModelDisplayTokens(expected: DisplayExpected) {
        onMain {
            listOf("model:base_url", "model:model_id", "model:api_key").forEach {
                assertFont(required<EditText>(it), expected.bodySp, it)
            }
            assertFont(required<CheckBox>("model:allow_nonlocal"), expected.auxiliarySp, "model checkbox")
        }
        assertContentInset("model", expected)
    }

    private fun assertContentInset(page: String, expected: DisplayExpected) = onMain {
        required<View>("content:$page").let {
            val inset = managedContentInsetDp(expected.outerInsetDp, it.resources.configuration.screenWidthDp)
            assertDp(it.paddingLeft, inset, "$page fixed inset plus wide-screen centering")
            assertDp(it.paddingRight, inset, "$page fixed inset plus wide-screen centering")
        }
    }

    private fun managedContentInsetDp(outerInset: Int, screenWidth: Int): Int =
        outerInset + ((screenWidth - 840) / 2).coerceAtLeast(0)

    private fun assertFont(view: TextView, expectedSp: Float, description: String) {
        val pixels = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, expectedSp, view.resources.displayMetrics)
        check(kotlin.math.abs(view.textSize - pixels) <= 1f) {
            "$description did not use its fixed sp token: actualPx=${view.textSize}, expectedSp=$expectedSp, expectedPx=$pixels"
        }
    }

    private fun assertDp(actual: Int, expectedDp: Int, description: String) {
        val pixels = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, expectedDp.toFloat(), decor().resources.displayMetrics)
        check(kotlin.math.abs(actual - pixels) <= 1f) {
            "$description did not use its fixed dp token: actualPx=$actual, expectedDp=$expectedDp, expectedPx=$pixels"
        }
    }

    private fun viewportEvidence(): JSONObject = onMain {
        val configuration = decor().resources.configuration
        JSONObject().put("width_dp", configuration.screenWidthDp).put("height_dp", configuration.screenHeightDp)
            .put("font_scale", configuration.fontScale).put("density", decor().resources.displayMetrics.density)
    }

    private fun verifyConversations() {
        val sandbox = isolated()
        val baseline = sandbox.readStore()
        check(baseline.rows.size == 1 && baseline.visible.size == 1) {
            "The isolated UI store did not start from its own single legacy row"
        }
        conversationEvidence.put("initial_store", baseline.toJson())
        stage = "conversation_create_and_drafts"
        val a = newConversation()
        setField("chat:input", TEST_CONVERSATION_DRAFT_A)
        val b = newConversation()
        assertField("chat:input", "")
        setField("chat:input", TEST_CONVERSATION_DRAFT_B)
        selectConversation(a)
        assertField("chat:input", TEST_CONVERSATION_DRAFT_A)
        selectConversation(b)
        assertField("chat:input", TEST_CONVERSATION_DRAFT_B)
        val drafts = sandbox.readStore()
        check(drafts.row(a).draft == TEST_CONVERSATION_DRAFT_A && drafts.row(b).draft == TEST_CONVERSATION_DRAFT_B) {
            "Session switching did not persist independent drafts"
        }
        record("conversation_new_and_drafts", "The native new button allocated distinct increasing IDs; switching restored each SQLite-backed draft")
        verifyAcceptedDraftLifecycle(a, b)

        stage = "conversation_rename_and_cancel"
        val renameBefore = sandbox.readStore()
        renameConversation(a, TEST_LONG_TITLE)
        val renamed = sandbox.readStore()
        check(renamed.rows.keys == renameBefore.rows.keys && renamed.nextSequence == renameBefore.nextSequence &&
            renamed.row(a).sequence == renameBefore.row(a).sequence && renamed.selected == b &&
            renamed.row(a).label == TEST_LONG_TITLE) { "Display renaming changed the session identity or selection" }
        assertConversationTitle(a)
        screenshot("conversation-long-title", "drawer")
        val cancelBefore = sandbox.readStore()
        openConversationMenu(a, R.string.ui_delete_conversation)
        awaitDialog(R.string.ui_delete_conversation_confirm)
        screenshotDialog("conversation-delete-confirm")
        clickDialogButton("button2")
        assertDrawer()
        check(sandbox.readStore() == cancelBefore) { "Cancelling deletion mutated the conversation store" }
        record("conversation_rename_identity", "Renaming only changed the display label; the ID, sequence, counter, and current session stayed unchanged")
        record("conversation_delete_cancel", "The native confirmation's Cancel button left the complete logical SQLite snapshot unchanged")
        clickDescription("关闭对话栏")
        assertPage("chat")

        stage = "conversation_synthetic_delivery_routing"
        val deliveryA = syntheticDelivery("ui-test-response-a", a, TEST_RESPONSE_A)
        val deliveryB = syntheticDelivery("ui-test-response-b", b, TEST_RESPONSE_B)
        injectPoll(listOf(deliveryA, deliveryB))
        var routed = sandbox.readStore()
        check(routed.text(a) == listOf(TEST_RESPONSE_A) && routed.text(b) == listOf(TEST_RESPONSE_B) &&
            routed.deliveries["ui-test-response-a"] == a && routed.deliveries["ui-test-response-b"] == b) {
            "Delivery reply_target routing mixed the two persisted conversations"
        }
        assertChatMessage(TEST_RESPONSE_B, true)
        assertChatMessage(TEST_RESPONSE_A, false)
        selectConversation(a)
        assertField("chat:input", TEST_CONVERSATION_DRAFT_A)
        assertChatMessage(TEST_RESPONSE_A, true)
        assertChatMessage(TEST_RESPONSE_B, false)
        val beforeHide = sandbox.readStore()
        hideConversation(a)
        routed = sandbox.readStore()
        check(routed.selected == b && routed.row(a) == beforeHide.row(a).copy(hidden = true) &&
            routed.messages[a] == beforeHide.messages[a] && routed.nextSequence == beforeHide.nextSequence) {
            "Hiding an active list item deleted its ID, transcript, draft, or allocated an unnecessary replacement"
        }
        assertField("chat:input", TEST_CONVERSATION_DRAFT_B)
        assertHiddenInDrawer(a)
        val bBeforeLate = sandbox.readStore().messages[b]
        val lateA = syntheticDelivery("ui-test-response-a-late", a, TEST_RESPONSE_A_LATE)
        injectPoll(listOf(lateA))
        injectPoll(listOf(lateA))
        routed = sandbox.readStore()
        check(routed.selected == b && routed.row(a).hidden &&
            routed.text(a) == listOf(TEST_RESPONSE_A, TEST_RESPONSE_A_LATE) && routed.messages[b] == bBeforeLate &&
            routed.deliveries["ui-test-response-a-late"] == a) {
            "A late or duplicate hidden-session delivery changed B, duplicated A, or unhid the row"
        }
        assertChatMessage(TEST_RESPONSE_A_LATE, false)
        assertChatMessage(TEST_RESPONSE_B, true)
        conversationEvidence.put("after_hidden_late_delivery", routed.toJson())
        record("conversation_hide_retains_projection", "Confirm hid only A's row; its ID, draft, and accepted transcript remained in SQLite")
        record("synthetic_original_session_deliveries", "Test-only poll fixtures routed A/B and duplicate late hidden-A responses to their original sessions without starting a backend")

        stage = "conversation_hidden_task_navigation"
        injectPoll(runs = listOf(syntheticRun(a, "waiting_for_input")))
        check(sandbox.readStore().selected == b && sandbox.activeRunId() == TEST_RUN_ID) {
            "Recovering A's waiting task changed the current B conversation"
        }
        assertChatMessage(TEST_INTERACTION_PROMPT, false)
        clickTag("chat:active-task")
        assertPage("chat")
        check(sandbox.readStore().selected == a && sandbox.readStore().row(a).hidden &&
            sandbox.activeRunId() == TEST_RUN_ID) { "The global task entry lost its original hidden session or cancelled the task" }
        assertField("chat:input", TEST_CONVERSATION_DRAFT_A)
        assertChatMessage(TEST_INTERACTION_PROMPT, true)
        screenshot("conversation-hidden-task", "chat")
        assertHiddenInDrawer(a)
        clickDescription("打开易辰主页")
        assertHome()
        backButton("chat")
        check(sandbox.activeRunId() == TEST_RUN_ID) { "Ordinary management navigation cancelled the synthetic original task" }
        selectConversation(b)
        injectPoll(runs = listOf(syntheticRun(a, "completed")))
        check(sandbox.activeRunId() == null && sandbox.readStore().row(a).hidden) {
            "Completing the synthetic task unhid its conversation or failed to clear its projection"
        }
        record("synthetic_hidden_task_return", "The global task entry returned to hidden A without unhiding it; home navigation kept the original task ID")

        stage = "conversation_lifecycle_and_sqlite_reopen"
        rotate(Configuration.ORIENTATION_LANDSCAPE, ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE)
        assertPage("chat")
        assertField("chat:input", TEST_CONVERSATION_DRAFT_B)
        rotate(Configuration.ORIENTATION_PORTRAIT, ActivityInfo.SCREEN_ORIENTATION_PORTRAIT)
        val savesBefore = saveCount.get()
        recreate()
        assertPage("chat")
        check(saveCount.get() > savesBefore) { "Conversation recreation did not save Activity state" }
        assertField("chat:input", TEST_CONVERSATION_DRAFT_B)
        check(sandbox.readStore().selected == b) { "Activity recreation changed the selected conversation" }
        assertField("chat:input", TEST_CONVERSATION_DRAFT_B)
        val beforeReopen = sandbox.readStore()
        restartIsolatedOwner()
        val reopened = sandbox.readStore()
        check(reopened == beforeReopen) { "A fresh owner changed the committed SQLite conversation state" }
        assertField("chat:input", TEST_CONVERSATION_DRAFT_B)
        assertChatMessage(TEST_RESPONSE_B, true)
        injectPoll(listOf(lateA))
        check(sandbox.readStore() == reopened) { "Fresh-owner delivery replay bypassed durable response deduplication" }
        val c = newConversation()
        check(sandbox.readStore().row(c).sequence == beforeReopen.nextSequence) { "Reopening reused or reset the ID sequence" }
        conversationEvidence.put("after_fresh_owner_create", sandbox.readStore().toJson())
        screenshot("conversation-reopened", "chat")
        record("conversation_lifecycle_persistence", "Rotation, Activity.recreate, a fresh real owner, and independent read-only SQLite opens retained drafts, selection, and delivery deduplication")

        stage = "conversation_hide_last_replacement"
        val beforeEmpty = sandbox.readStore()
        val remaining = beforeEmpty.visible.filter { it.id != c }.map { it.id } + c
        remaining.forEach { id ->
            val before = sandbox.readStore()
            hideConversation(id)
            val after = sandbox.readStore()
            check(after.row(id).hidden && after.row(id).id == id) { "List hiding removed a permanent session identity" }
            if (before.visible.size > 1) check(after.nextSequence == before.nextSequence &&
                after.visible.size == before.visible.size - 1) { "Non-last hiding unexpectedly allocated a session" }
            else check(after.visible.size == 1 && after.selected !in before.rows &&
                after.row(after.selected).sequence == before.nextSequence && after.nextSequence == before.nextSequence + BigInteger.ONE) {
                "Hiding the last visible session did not atomically allocate one fresh page"
            }
        }
        val replacement = sandbox.readStore()
        check(beforeEmpty.rows.keys.all { replacement.row(it).hidden } && replacement.visible.size == 1) {
            "The isolated all-hidden scenario did not retain its original hidden rows"
        }
        assertField("chat:input", "")
        screenshot("conversation-last-hidden", "chat")
        restartIsolatedOwner()
        check(sandbox.readStore() == replacement) { "The last-row replacement was not durable" }
        val finalId = newConversation()
        val finalState = sandbox.readStore()
        check(finalState.row(finalId).sequence == replacement.nextSequence &&
            finalId !in replacement.rows && finalState.nextSequence == replacement.nextSequence + BigInteger.ONE) {
            "A subsequent creation reused a hidden or replacement session ID"
        }
        conversationEvidence.put("final_store", finalState.toJson())
        record("conversation_hide_last_and_nonreuse", "Only isolated test rows were hidden; the last-row transaction created a usable fresh page and the reopened counter never reused an ID")
    }

    private fun verifyAcceptedDraftLifecycle(a: String, b: String) {
        stage = "conversation_accepted_draft_lifecycle"
        val sandbox = isolated()
        selectConversation(a)
        setField("chat:input", TEST_ACCEPTED_DRAFT)
        persistCurrentDraft()
        recreate()
        assertPage("chat")
        assertField("chat:input", TEST_ACCEPTED_DRAFT)
        onMain { sandbox.acceptDraft(a, TEST_ACCEPTED_DRAFT.trim()) }
        assertField("chat:input", "")
        check(sandbox.readStore().row(a).draft.isEmpty() && sandbox.readStore().row(b).draft == TEST_CONVERSATION_DRAFT_B) {
            "An accepted original draft was not cleared after Activity recreation, or changed another session"
        }

        setField("chat:input", TEST_ACCEPTED_DRAFT)
        persistCurrentDraft()
        recreate()
        assertPage("chat")
        setField("chat:input", TEST_NEWER_DRAFT)
        onMain { sandbox.acceptDraft(a, TEST_ACCEPTED_DRAFT.trim()) }
        assertField("chat:input", TEST_NEWER_DRAFT)
        persistCurrentDraft()
        onMain { sandbox.acceptDraft(a, TEST_ACCEPTED_DRAFT.trim()) }
        assertField("chat:input", TEST_NEWER_DRAFT)
        check(sandbox.readStore().row(a).draft == TEST_NEWER_DRAFT) {
            "A stale accepted event overwrote newer input or its persisted draft"
        }

        setField("chat:input", TEST_ACCEPTED_DRAFT)
        selectConversation(b)
        recreate()
        assertPage("chat")
        onMain { sandbox.acceptDraft(a, TEST_ACCEPTED_DRAFT.trim()) }
        assertField("chat:input", TEST_CONVERSATION_DRAFT_B)
        check(sandbox.readStore().row(a).draft.isEmpty() && sandbox.readStore().selected == b) {
            "Accepting original A input changed the recreated B selection or failed to clear A"
        }
        selectConversation(a)
        assertField("chat:input", "")
        setField("chat:input", TEST_CONVERSATION_DRAFT_A)
        selectConversation(b)
        record("synthetic_accepted_draft_lifecycle", "The real accepted-draft helper cleared only original text after recreation; newer input and another session were preserved")
    }

    private fun persistCurrentDraft() {
        clickDescription("打开易辰主页")
        assertHome()
        backButton("chat")
    }

    private fun isolated(): UiConversationSandbox = conversationSandbox ?: error("No isolated conversation owner")

    private fun openDrawer() {
        if (!onMain { findTag("page:drawer")?.let(::visible) == true }) clickDescription("打开对话栏")
        assertDrawer()
    }

    private fun newConversation(): String {
        val before = isolated().readStore()
        openDrawer()
        clickTag("drawer:new-conversation")
        assertPage("chat")
        val after = isolated().readStore()
        check(after.selected == "android-local-${before.nextSequence}" && after.selected !in before.rows &&
            after.rows.keys == before.rows.keys + after.selected && after.row(after.selected).sequence == before.nextSequence &&
            after.nextSequence == before.nextSequence + BigInteger.ONE && !after.row(after.selected).hidden) {
            "The new-conversation button did not persist one unique monotonic session ID"
        }
        return after.selected
    }

    private fun selectConversation(id: String) {
        openDrawer()
        clickTag("conversation:$id")
        assertPage("chat")
        check(isolated().readStore().selected == id) { "The conversation row selected a different session" }
    }

    private fun renameConversation(id: String, title: String) {
        openDrawer()
        openConversationMenu(id, R.string.ui_rename_conversation)
        awaitDialog(R.string.ui_rename_conversation)
        var field: AccessibilityNodeInfo? = null
        await("the conversation-name dialog input") {
            field = accessibleNodes().firstOrNull { it.isEditable && it.isVisibleToUser }
            field != null
        }
        markOperation("dialog:conversation-name:set-text")
        check(field!!.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, title)
        })) { "The native rename dialog rejected text entry" }
        clickDialogButton("button1")
        assertDrawer()
        check(isolated().readStore().row(id).label == title) { "The native rename dialog did not save its label" }
    }

    private fun openConversationMenu(id: String, action: Int) {
        clickTag("conversation:menu:$id")
        clickAccessibleLabel(targetContext.getString(action))
    }

    private fun hideConversation(id: String) {
        check(isolated().readStore().row(id).hidden.not()) { "Test attempted to hide a non-visible isolated row" }
        openDrawer()
        openConversationMenu(id, R.string.ui_delete_conversation)
        awaitDialog(R.string.ui_delete_conversation_confirm)
        clickDialogButton("button1")
        assertPage("chat")
        check(isolated().readStore().row(id).hidden) { "The Delete confirmation did not hide its list row" }
    }

    private fun assertHiddenInDrawer(id: String) {
        openDrawer()
        onMain { check(findTag("conversation:$id") == null) { "A hidden conversation reappeared in the list" } }
        clickDescription("关闭对话栏")
        assertPage("chat")
    }

    private fun assertConversationTitle(id: String) {
        openDrawer()
        onMain { required<View>("conversation:$id").requestRectangleOnScreen(Rect(0, 0,
            required<View>("conversation:$id").width, required<View>("conversation:$id").height), true) }
        waitForIdleSync()
        onMain {
            val row = required<View>("conversation:$id")
            val title = descendants(row).filterIsInstance<TextView>().firstOrNull { it.text.toString() == TEST_LONG_TITLE }
                ?: error("The renamed row lost its long title")
            val available = title.width - title.compoundPaddingLeft - title.compoundPaddingRight
            val layout = title.layout ?: error("The long conversation title has no measured layout")
            requireLayout(layout.width <= available + 2 && layout.lineCount <= title.maxLines &&
                (0 until layout.lineCount).all { layout.getEllipsisCount(it) > 0 || layout.getLineWidth(it) <= available + 2f },
                "The long conversation title overflowed its allocated text area", title, required<View>("page:drawer"))
        }
        assertDrawer()
    }

    private fun assertChatMessage(text: String, expected: Boolean) {
        onMain { check(descendants(required<View>("chat:messages")).filterIsInstance<TextView>()
            .any { it.text.toString() == text } == expected) { "The chat projection mixed or lost a synthetic session message" } }
    }

    private fun restartIsolatedOwner() {
        onMain { check(current.get() != null) { "No isolated Activity to finish" } }
        finishIsolatedActivities("all isolated Activities to be destroyed before SQLite reopen")
        onMain { isolated().reopenOwner() }
        launchIsolatedActivity()
        assertPage("chat")
    }

    private fun launchIsolatedActivity(): Activity {
        markOperation("activity:start")
        val launched = startActivitySync(Intent(targetContext, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
        })
        onMain { recordLifecycle("start_returned", launched) }
        // The launch waiter can return an older instance after a lifecycle replacement.
        await("a live resumed isolated Activity") {
            onMain { current.get()?.let { !it.isFinishing && !it.isDestroyed &&
                it in liveActivities && it.window.decorView.isAttachedToWindow } == true }
        }
        return onMain { current.get() ?: error("The resumed Activity disappeared") }
    }

    private fun finishIsolatedActivities(description: String, restoreOrientation: Boolean = false) {
        val finishing = onMain {
            liveActivities.toList().also { activities ->
                activities.forEach { activity ->
                    recordLifecycle("finish_requested", activity)
                    if (restoreOrientation && !activity.isDestroyed) activity.requestedOrientation = originalOrientation
                    if (!activity.isFinishing && !activity.isDestroyed) activity.finish()
                    recordLifecycle("finish_returned", activity)
                    check(activity.isFinishing || activity.isDestroyed) { "Android did not accept finish for the isolated Activity" }
                }
            }
        }
        await(description) {
            onMain { finishing.all { it.isDestroyed } && liveActivities.isEmpty() && current.get() == null }
        }
    }

    private fun recordLifecycle(event: String, activity: Activity) {
        val entry = JSONObject().put("event", event).put("stage", stage)
            .put("uptime_ms", SystemClock.uptimeMillis())
            .put("activity_id", System.identityHashCode(activity))
            .put("current_id", current.get()?.let(System::identityHashCode) ?: JSONObject.NULL)
            .put("task_id", activity.taskId).put("finishing", activity.isFinishing)
            .put("destroyed", activity.isDestroyed).put("changing_configuration", activity.isChangingConfigurations)
            .put("window_attached", activity.window?.decorView?.isAttachedToWindow == true)
            .put("window_focus", activity.hasWindowFocus())
        synchronized(lifecycleLock) {
            if (lifecycleEvents.length() == 64) lifecycleEvents.remove(0)
            lifecycleEvents.put(entry)
        }
    }

    private fun syntheticDelivery(responseId: String, sessionId: String, text: String): JSONObject = JSONObject()
        .put("response_id", responseId).put("consumer_id", "ui-test-consumer").put("lease_id", "$responseId-test-lease")
        .put("response", JSONObject().put("response_id", responseId)
            .put("reply_target", JSONObject().put("address", JSONObject().put("session_id", sessionId)))
            .put("items", JSONArray().put(JSONObject().put("kind", "text").put("text", text))))

    private fun syntheticRun(sessionId: String, status: String): JSONObject = JSONObject()
        .put("run_id", TEST_RUN_ID).put("session_id", sessionId).put("status", status).put("created_at", "ui-test-0001")
        .apply { if (status == "waiting_for_input") put("pending_interaction", JSONObject()
            .put("interaction_id", "ui-test-input-interaction").put("kind", "input").put("prompt", TEST_INTERACTION_PROMPT)) }

    private fun injectPoll(deliveries: List<JSONObject> = emptyList(), runs: List<JSONObject> = emptyList()) {
        onMain { isolated().injectPoll(JSONObject().put("deliveries", JSONArray(deliveries)).put("runs", JSONArray(runs))) }
        waitForIdleSync()
        assertPage("chat")
    }

    private fun visitModel(capture: Boolean = true) {
        clickLabel("北辰中枢")
        assertPage("beichen")
        if (capture) {
            screenshot("beichen", "beichen")
            clickLabel("高风险实验")
            screenshot("experiments", "experiments")
            clickLabel("自动整理")
            assertPage("experimental_auto")
            screenshot("experimental-auto", "experimental_auto")
            backButton("experiments")
            clickLabel("北辰核心管理员资格")
            assertPage("experimental_core")
            screenshot("experimental-core", "experimental_core")
            backButton("experiments")
            backButton("beichen")
        }
        clickLabel("星核熔炉")
        assertPage("furnace")
        clickLabel("模型连接")
        assertPage("model")
        onMain {
            required<EditText>("model:api_key").let {
                check(it.text.isNullOrEmpty()) { "The model page unexpectedly displayed a credential" }
                check(!it.isSaveEnabled) { "The credential field enabled framework state saving" }
            }
        }
        if (capture) screenshot("model", "model")
    }

    private fun assertDrawer() {
        assertPage("drawer")
        onMain { listOf("drawer:personal", "drawer:plan", "drawer:conversations", "drawer:new-conversation")
            .forEach { required<View>(it) } }
    }

    private fun assertHome() {
        assertPage("home")
        onMain { listOf("home:user", "home:plans", "home:components").forEach { required<View>(it) } }
    }

    private fun assertSettings() {
        assertPage("settings")
        onMain { listOf("易辰框架", "北辰中枢").forEach { findLabel(it) } }
    }

    private fun assertInspiration() {
        assertPage("inspiration")
        onMain {
            check(descendants(required<View>("page:inspiration")).filterIsInstance<TextView>()
                .any { it.text.contains("尚未接入") }) { "Inspiration did not identify its unconnected state" }
        }
    }

    private fun assertModelDraft() {
        assertPage("model")
        assertField("model:base_url", TEST_URL)
        assertField("model:model_id", TEST_MODEL)
        assertField("model:api_key", "")
        onMain { check(required<CheckBox>("model:allow_nonlocal").isChecked) { "Non-secret model permission draft was lost" } }
    }

    private fun assertPage(page: String) {
        markOperation("page:$page:idle")
        waitForIdleSync()
        await("visible page $page") { onMain { findTag("page:$page")?.let(::visible) == true } }
        markOperation("page:$page:layout")
        onMain { checkLayout(required<View>("page:$page")) }
    }

    private fun backButton(expected: String) {
        clickDescription("返回")
        assertPage(expected)
    }

    private fun systemBack(expected: String) {
        sendKeyDownUpSync(KeyEvent.KEYCODE_BACK)
        assertPage(expected)
    }

    private fun clickDescription(description: String) {
        markOperation("description:$description:main-click")
        onMain {
            val view = descendants(decor()).firstOrNull { it.contentDescription?.toString() == description && visible(it) }
                ?: error("Missing visible control: $description")
            check(view.isEnabled && view.performClick()) { "Cannot activate control: $description" }
        }
        markOperation("description:$description:idle")
        waitForIdleSync()
    }

    private fun clickTag(tag: String) {
        markOperation("tag:$tag:main-scroll")
        onMain { required<View>(tag).let { it.requestRectangleOnScreen(Rect(0, 0, it.width, it.height), true) } }
        markOperation("tag:$tag:scroll-idle")
        waitForIdleSync()
        markOperation("tag:$tag:main-click")
        onMain {
            val view = required<View>(tag)
            check(visible(view) && view.isEnabled && view.isClickable) {
                "Cannot activate the native control: $tag"
            }
            val handled = view.performClick()
            if (view is RadioButton) {
                // CompoundButton toggles before returning the OnClickListener result.
                check(required<RadioButton>(tag).isChecked) { "The native radio control was not selected: $tag" }
            } else {
                check(handled) { "Cannot activate the native control: $tag" }
            }
        }
        markOperation("tag:$tag:click-idle")
        waitForIdleSync()
    }

    private fun accessibleNodes(root: AccessibilityNodeInfo? = uiAutomation.rootInActiveWindow): Sequence<AccessibilityNodeInfo> = sequence {
        if (root != null) {
            yield(root)
            for (index in 0 until root.childCount) yieldAll(accessibleNodes(root.getChild(index)))
        }
    }

    private fun clickAccessibleLabel(label: String) = clickAccessible("menu row $label") {
        it.text?.toString() == label && it.isVisibleToUser
    }

    private fun clickDialogButton(id: String) = clickAccessible("native dialog $id") {
        it.viewIdResourceName == "android:id/$id" && it.isVisibleToUser
    }

    private fun clickAccessible(description: String, predicate: (AccessibilityNodeInfo) -> Boolean) {
        var found: AccessibilityNodeInfo? = null
        await(description) {
            found = accessibleNodes().firstOrNull(predicate)
            found != null
        }
        var node = found ?: error("Missing native accessibility control: $description")
        while (!node.isClickable) node = node.parent ?: error("The native control is not clickable: $description")
        markOperation("accessibility:$description:click")
        check(node.isEnabled && node.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
            "Cannot activate the native accessibility control: $description"
        }
        markOperation("accessibility:$description:idle")
        waitForIdleSync()
    }

    private fun awaitDialog(title: Int) {
        val expected = targetContext.getString(title)
        await("the native $expected confirmation") {
            val nodes = accessibleNodes().toList()
            nodes.any { it.text?.toString() == expected && it.isVisibleToUser } &&
                nodes.any { it.viewIdResourceName == "android:id/button1" && it.isVisibleToUser }
        }
    }

    private fun screenshotDialog(name: String) {
        await("a visible native confirmation before capture") {
            accessibleNodes().any { it.viewIdResourceName == "android:id/button2" && it.isVisibleToUser }
        }
        onMain {
            val dialog = WindowInspector.getGlobalWindowViews().firstOrNull {
                it.tag == "dialog:delete-conversation" && visible(it)
            } ?: error("Missing native confirmation window for layout validation")
            checkLayout(dialog)
        }
        captureScreenshot(name)
    }

    private fun clickLabel(label: String) {
        onMain { findLabel(label).let { it.requestRectangleOnScreen(Rect(0, 0, it.width, it.height), true) } }
        waitForIdleSync()
        onMain {
            var view: View? = findLabel(label)
            while (view != null && !view.isClickable) view = view.parent as? View
            check(view != null && visible(view) && view.isEnabled && view.performClick()) { "Cannot activate row: $label" }
        }
        waitForIdleSync()
    }

    private fun setField(tag: String, value: String) = onMain { required<EditText>(tag).setText(value) }

    private fun assertField(tag: String, expected: String) {
        onMain { check(required<EditText>(tag).text.toString() == expected) { "Field did not retain the expected value: $tag" } }
    }

    private fun rotate(orientation: Int, requested: Int) {
        onMain { current.get()!!.requestedOrientation = requested }
        await("orientation $orientation") { onMain { current.get()?.resources?.configuration?.orientation == orientation } }
        waitForIdleSync()
    }

    private fun recreate() {
        val old = current.get() ?: error("No Activity to recreate")
        onMain { old.recreate() }
        await("a recreated Activity") { current.get()?.let { it !== old } == true }
        waitForIdleSync()
    }

    private fun screenshot(name: String, page: String) {
        assertPage(page)
        captureScreenshot(name)
    }

    private fun captureScreenshot(name: String) {
        markOperation("screenshot:$name")
        check(!completed.get()) { "Runner already timed out" }
        onMain { check(descendants(decor()).filterIsInstance<EditText>()
            .none { it.tag == "model:api_key" && visible(it) && it.text.isNotEmpty() }) {
            "Refusing to capture a model credential field with a non-empty value"
        } }
        uiAutomation.waitForIdle(100, 2_000)
        val bitmap = uiAutomation.takeScreenshot() ?: error("UiAutomation returned no screenshot: $name")
        val file = File(runDirectory ?: error("No evidence directory"), "$name.png")
        try {
            file.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)) { "Cannot encode screenshot: $name" } }
        } finally {
            bitmap.recycle()
        }
        screenshots.put(name, file.canonicalFile.relativeTo(targetContext.cacheDir.canonicalFile).invariantSeparatorsPath)
    }

    private fun checkLayout(root: View) {
        requireLayout(root.width > 0 && root.height > 0, "Page has no measured content", root, root)
        val rootBounds = Rect()
        requireLayout(root.getGlobalVisibleRect(rootBounds), "Page is outside the visible window", root, root)
        val density = root.resources.displayMetrics.density
        descendants(root).forEach { view ->
            val bounds = Rect()
            if (!view.isShown || !view.getGlobalVisibleRect(bounds)) return@forEach
            if (view.isClickable && view.isEnabled) {
                requireLayout(bounds.left >= rootBounds.left - 1 && bounds.right <= rootBounds.right + 1,
                    "A control escaped its page horizontally", view, root)
                requireLayout(bounds.width() + 1 >= view.width, "A visible control was clipped horizontally", view, root)
                if (!hasScrollParent(view, root)) requireLayout(bounds.height() + 1 >= view.height,
                    "A non-scrolling control was clipped vertically", view, root)
                if (!isPlainSelectableTranscript(view)) requireLayout(
                    view.width >= (44 * density).toInt() && view.height >= (44 * density).toInt(),
                    "A control has an undersized touch target", view, root)
            }
            if (view is TextView && view !is EditText && view.text.isNotEmpty() && view.ellipsize == null &&
                view.layout != null && view.width > 0) {
                val available = view.width - view.compoundPaddingLeft - view.compoundPaddingRight
                val layout = view.layout
                requireLayout((0 until layout.lineCount).all {
                    visibleLineFits(layout.getLineLeft(it), layout.getLineRight(it), available)
                },
                    "Text exceeded its available width", view, root)
            }
        }
    }

    private fun visibleLineFits(left: Float, right: Float, available: Int): Boolean =
        available >= 0 && left >= -2f && right >= left && right <= available + 2f

    private fun verifyLayoutAssertionContracts() {
        onMain {
            val paint = TextPaint().apply { textSize = 20f; typeface = Typeface.MONOSPACE }
            val text = "word next"
            val available = kotlin.math.ceil(paint.measureText("word").toDouble()).toInt()
            val layout = StaticLayout.Builder.obtain(text, 0, text.length, paint, available)
                .setAlignment(Layout.Alignment.ALIGN_NORMAL).setBreakStrategy(Layout.BREAK_STRATEGY_SIMPLE).build()
            // Native line width includes the wrapping space; visible edges do not.
            check(layout.lineCount == 2 && layout.getLineWidth(0) > available + 2f &&
                visibleLineFits(layout.getLineLeft(0), layout.getLineRight(0), available)) {
                "A native wrapping space was mistaken for visible text overflow"
            }
            check(!visibleLineFits(layout.getLineLeft(0), layout.getLineRight(0), available - 4) &&
                !visibleLineFits(-3f, 20f, 646) && !visibleLineFits(0f, 650.33f, 646)) {
                "Actual text overflow was exempted from the visible-edge checks"
            }
            check(visibleLineFits(0f, 643.33f, 646) &&
                managedContentInsetDp(10, 320) == 10 && managedContentInsetDp(10, 840) == 10 &&
                managedContentInsetDp(10, 842) == 11 && managedContentInsetDp(10, 1280) == 230 &&
                managedContentInsetDp(24, 1280) == 244) {
                "Compact text or fixed insets plus the existing wide-screen gutter were misclassified"
            }
        }
        record("native_layout_assertion_contracts", "Wrapping whitespace is not visible overflow; left/right overflow still fails, and fixed insets retain the 840dp wide-screen centering contract")
    }

    private fun isPlainSelectableTranscript(view: View): Boolean {
        if (view.javaClass != TextView::class.java || view !is TextView || !view.isTextSelectable ||
            view.hasOnClickListeners() || view.autoLinkMask != 0 || view.movementMethod is LinkMovementMethod ||
            clickableSpanCount(view) != 0) return false
        var parent = view.parent
        while (parent is View) {
            if (parent.tag == "chat:messages") return true
            parent = parent.parent
        }
        return false
    }

    private fun clickableSpanCount(view: TextView): Int = (view.text as? Spanned)
        ?.getSpans(0, view.text.length, ClickableSpan::class.java)?.size ?: 0

    private fun verifySelectableTextClassification() {
        onMain {
            val container = FrameLayout(targetContext).apply { tag = "chat:messages" }
            val text = TextView(targetContext).apply { text = "Test-only selectable transcript"; setTextIsSelectable(true) }
            container.addView(text)
            check(isPlainSelectableTranscript(text)) { "Plain transcript selection was treated as a command" }
            text.setOnClickListener { }
            check(!isPlainSelectableTranscript(text)) { "A real text command was exempted from touch-target checks" }
            text.setOnClickListener(null)
            text.text = SpannableString("Test-only clickable link").apply {
                setSpan(object : ClickableSpan() { override fun onClick(widget: View) = Unit },
                    0, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
            check(!isPlainSelectableTranscript(text)) { "A clickable link was exempted from touch-target checks" }
            text.text = "Test-only movement link"
            text.movementMethod = LinkMovementMethod.getInstance()
            check(!isPlainSelectableTranscript(text)) { "Link movement was exempted from touch-target checks" }
            val button = Button(targetContext).apply { setTextIsSelectable(true) }
            container.addView(button)
            check(!isPlainSelectableTranscript(button) && !isPlainSelectableTranscript(EditText(targetContext))) {
                "A button or editable control was exempted from touch-target checks"
            }
        }
        record("selectable_transcript_layout_contract", "Only plain selectable transcript text is exempt from command size; buttons, editors, click listeners and links are not")
    }

    private fun requireLayout(condition: Boolean, message: String, view: View, root: View) {
        if (condition) return
        val details = describeView(view, root)
        layoutFailure.compareAndSet(null, details)
        error("$message: $details")
    }

    private fun describeView(view: View, root: View): JSONObject {
        val bounds = Rect()
        view.getGlobalVisibleRect(bounds)
        val tags = JSONArray()
        var ancestor: View? = view
        while (ancestor != null) {
            ancestor.tag?.let { tags.put(it.toString()) }
            ancestor = ancestor.parent as? View
        }
        val details = JSONObject()
            .put("class", view.javaClass.name)
            .put("clickable", view.isClickable).put("long_clickable", view.isLongClickable)
            .put("has_click_listener", view.hasOnClickListeners())
            .put("plain_selectable_transcript", isPlainSelectableTranscript(view))
            .put("tag", view.tag?.toString().orEmpty())
            .put("ancestor_tags", tags)
            .put("page_tag", root.tag?.toString().orEmpty())
            .put("content_description", view.contentDescription?.toString().orEmpty())
            .put("width", view.width).put("height", view.height)
            .put("measured_width", view.measuredWidth).put("measured_height", view.measuredHeight)
            .put("padding_left", view.paddingLeft).put("padding_right", view.paddingRight)
            .put("padding_top", view.paddingTop).put("padding_bottom", view.paddingBottom)
            .put("visible_bounds", JSONArray(listOf(bounds.left, bounds.top, bounds.right, bounds.bottom)))
            .put("density", view.resources.displayMetrics.density)
            .put("font_scale", view.resources.configuration.fontScale)
        if (view is TextView) {
            details.put("text", if (view is EditText) "[input redacted]" else view.text.toString().take(256))
                .put("text_selectable", view.isTextSelectable).put("clickable_span_count", clickableSpanCount(view))
                .put("compound_padding_left", view.compoundPaddingLeft)
                .put("compound_padding_right", view.compoundPaddingRight)
                .put("compound_drawable_padding", view.compoundDrawablePadding)
                .put("available_text_width", view.width - view.compoundPaddingLeft - view.compoundPaddingRight)
                .put("text_size_px", view.textSize).put("letter_spacing", view.letterSpacing)
            val drawables = JSONArray()
            view.compoundDrawablesRelative.forEachIndexed { index, drawable ->
                drawables.put(if (drawable == null) JSONObject.NULL else JSONObject()
                    .put("position", listOf("start", "top", "end", "bottom")[index])
                    .put("intrinsic_width", drawable.intrinsicWidth).put("intrinsic_height", drawable.intrinsicHeight)
                    .put("bounds", JSONArray(listOf(drawable.bounds.left, drawable.bounds.top,
                        drawable.bounds.right, drawable.bounds.bottom))))
            }
            details.put("compound_drawables", drawables)
            view.layout?.let { layout ->
                details.put("layout_width", layout.width)
                    .put("line_widths", JSONArray((0 until layout.lineCount).map { layout.getLineWidth(it) }))
                    .put("line_lefts", JSONArray((0 until layout.lineCount).map { layout.getLineLeft(it) }))
                    .put("line_rights", JSONArray((0 until layout.lineCount).map { layout.getLineRight(it) }))
            }
        }
        return details
    }

    private fun hasScrollParent(view: View, root: View): Boolean {
        var parent = view.parent
        while (parent is View && parent !== root) {
            if (parent is ScrollView) return true
            parent = parent.parent
        }
        return false
    }

    private fun decor(): View = current.get()?.window?.decorView ?: error("No active Activity window")
    private fun findTag(tag: String): View? = descendants(decor()).firstOrNull { it.tag == tag }
    private inline fun <reified T : View> required(tag: String): T = findTag(tag) as? T ?: error("Missing view: $tag")
    private fun findLabel(label: String): TextView = descendants(decor()).filterIsInstance<TextView>()
        .firstOrNull { it.text.toString() == label && it.isShown } ?: error("Missing row label: $label")
    private fun visible(view: View): Boolean = view.isShown && view.width > 0 && view.height > 0 && view.getGlobalVisibleRect(Rect())

    private fun descendants(root: View): Sequence<View> = sequence {
        yield(root)
        if (root is ViewGroup) for (index in 0 until root.childCount) yieldAll(descendants(root.getChildAt(index)))
    }

    private fun <T> onMain(block: () -> T): T {
        val result = AtomicReference<T>()
        val error = AtomicReference<Throwable?>()
        runOnMainSync {
            try { result.set(block()) } catch (failure: Throwable) { error.set(failure) }
        }
        error.get()?.let { throw it }
        return result.get()
    }

    private fun await(description: String, condition: () -> Boolean) {
        markOperation("await:$description")
        val deadline = SystemClock.uptimeMillis() + STEP_TIMEOUT_MS
        do {
            check(!completed.get()) { "Runner already timed out" }
            if (condition()) return
            SystemClock.sleep(50)
        } while (SystemClock.uptimeMillis() < deadline)
        error("Timed out waiting for $description")
    }

    private fun markOperation(value: String) {
        operation = value
        operationStarted = SystemClock.uptimeMillis()
    }

    private fun threadDiagnostics(): JSONArray = try {
        JSONArray(Thread.getAllStackTraces().entries.filter { (thread, frames) ->
            thread.name == "main" || thread.name.startsWith("Instr:") ||
                frames.any { it.className.startsWith("com.yichen.android.UiShellInstrumentation") }
        }.sortedBy { it.key.name }.map { (thread, frames) -> JSONObject()
            .put("name", thread.name).put("state", thread.state.name)
            .put("stack", JSONArray(frames.take(40).map { it.toString() })) })
    } catch (error: Throwable) {
        JSONArray().put(JSONObject().put("diagnostic_error", error.javaClass.name))
    }

    private fun businessStorage(root: File = File(targetContext.filesDir, "beichen")): Map<String, String> {
        if (!root.exists()) return emptyMap()
        check(root.isDirectory) { "Storage root is not a directory: ${root.name}" }
        return root.walkTopDown().associate { file ->
            val path = file.relativeTo(root).invariantSeparatorsPath
            if (file.isDirectory) return@associate path to "directory"
            check(file.isFile) { "Business storage contains an unsupported entry" }
            val digest = MessageDigest.getInstance("SHA-256")
            file.inputStream().use { stream ->
                val buffer = ByteArray(8192)
                while (true) {
                    val length = stream.read(buffer)
                    if (length < 0) break
                    digest.update(buffer, 0, length)
                }
            }
            path to digest.digest().joinToString("") { "%02x".format(it) }
        }
    }

    private fun record(name: String, evidence: String) {
        checks.put(JSONObject().put("name", name).put("passed", true).put("evidence", evidence))
    }

    private fun complete(passed: Boolean, report: JSONObject) {
        if (!completed.compareAndSet(false, true)) return
        var success = passed
        report.put("passed", success)
        report.put("mode", if (layoutOnly) "layout_only" else "navigation")
        report.put("checks", checks).put("screenshots", screenshots).put("process_id", Process.myPid())
            .put("display_cases", displayCases).put("display_percent", currentDisplayPercent)
            .put("activity_lifecycle", synchronized(lifecycleLock) { JSONArray(lifecycleEvents.toString()) })
        val file = runDirectory?.let { File(it, "report.json") }
        if (file != null) {
            report.put("report_path", file.absolutePath)
            try { file.writeText(report.toString(), Charsets.UTF_8) } catch (error: Exception) {
                success = false
                report.put("passed", false).put("report_write_error", Log.getStackTraceString(error))
            }
        }
        finish(if (success) Activity.RESULT_OK else Activity.RESULT_CANCELED, Bundle().apply {
            putBoolean("passed", success)
            putString("report_json", report.toString())
            putString("stream", "UI shell ${if (success) "PASSED" else "FAILED"}\n")
        })
    }

    private fun contains(bytes: ByteArray, pattern: ByteArray): Boolean {
        if (pattern.size > bytes.size) return false
        for (start in 0..bytes.size - pattern.size) {
            if (pattern.indices.all { bytes[start + it] == pattern[it] }) return true
        }
        return false
    }

    private data class DisplayExpected(
        val percent: Int,
        val bodySp: Float,
        val titleSp: Float,
        val choiceSp: Float,
        val auxiliarySp: Float,
        val touchDp: Int,
        val toolbarPaddingDp: Int,
        val outerInsetDp: Int,
        val conversationRowDp: Int,
    )

    private fun displayExpected(percent: Int): DisplayExpected = DISPLAY_EXPECTED.first { it.percent == percent }

    companion object {
        private const val TOTAL_TIMEOUT_SECONDS = 150L
        private const val STEP_TIMEOUT_MS = 10_000L
        private const val DISPLAY_CASE_BUDGET_MS = 25_000L
        // Independent acceptance table from docs/DISPLAY_PRESETS.md, not a production lookup.
        private val DISPLAY_EXPECTED = listOf(
            DisplayExpected(50, 10f, 13f, 10f, 10f, 48, 16, 10, 48),
            DisplayExpected(75, 11f, 14f, 11f, 10f, 48, 15, 12, 52),
            DisplayExpected(100, 12f, 15f, 11f, 11f, 48, 14, 15, 52),
            DisplayExpected(125, 16f, 20f, 15f, 14f, 48, 12, 20, 64),
            DisplayExpected(150, 20f, 25f, 19f, 18f, 56, 14, 24, 76),
        )
        private const val TEST_DRAFT = "Unsent UI navigation draft\nSecond draft line"
        private const val TEST_URL = "https://ui-shell-test.invalid/v1"
        private const val TEST_MODEL = "ui-shell-unsaved-model"
        private const val TEST_SECRET = "ui-shell-test-only-not-a-credential"
        private const val TEST_CONVERSATION_DRAFT_A = "UI test A draft\nA second line"
        private const val TEST_CONVERSATION_DRAFT_B = "UI test B draft\nB second line"
        private const val TEST_ACCEPTED_DRAFT = "  UI test-only submitted original text  "
        private const val TEST_NEWER_DRAFT = "UI test-only newer unsent input"
        private const val TEST_RESPONSE_A = "Synthetic UI-only response for conversation A"
        private const val TEST_RESPONSE_B = "Synthetic UI-only response for conversation B"
        private const val TEST_RESPONSE_A_LATE = "Synthetic late UI-only response for hidden conversation A"
        private const val TEST_INTERACTION_PROMPT = "Synthetic UI-only original-session input prompt"
        private const val TEST_RUN_ID = "ui-shell-synthetic-original-run"
        private const val TEST_DISPLAY_DRAFT = "UI-only display preset draft\nKeep this unsent second line"
        private const val TEST_DISPLAY_MESSAGE = "UI-only selectable display response with enough text to wrap at compact widths.\nThe fixed preset must keep this transcript readable without creating a backend."
        private val TEST_LONG_TITLE = "会话标题".repeat(18) + "测试"
    }
}
