package com.yichen.android

import android.accessibilityservice.AccessibilityService
import android.app.Activity
import android.app.Instrumentation
import android.app.UiAutomation
import android.content.ClipData
import android.content.Context
import android.content.ContentValues
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.graphics.BitmapFactory
import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import android.net.ConnectivityManager
import android.net.Uri
import android.os.Build
import android.os.Debug
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.Process
import android.os.SystemClock
import android.os.UserManager
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.view.View
import android.view.ViewGroup
import android.view.accessibility.AccessibilityNodeInfo
import android.webkit.WebView
import android.widget.EditText
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.nio.CharBuffer
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference

/** F1: image import on explicitly synthetic Android installs only. */
internal object Verification022Images {
    private const val WIDTH = 4000
    private const val HEIGHT = 3000
    private const val COUNT = 8
    private val PICKERS = setOf("com.google.android.documentsui", "com.android.documentsui")
    private val DOWNLOADS = setOf("Downloads", "Download", "\u4e0b\u8f7d")
    private val ROOT_LABELS = setOf("Show roots", "Show navigation drawer",
        "\u663e\u793a\u6839\u76ee\u5f55", "\u663e\u793a\u5bfc\u822a\u62bd\u5c49")
    private val SELECT_ALL = setOf("Select all", "\u5168\u9009", "\u9078\u53d6\u5168\u90e8")
    private const val ADD_LABEL = "\u63d2\u5165\u56fe\u7247"
    private const val REMOVE_LABEL = "\u79fb\u9664"
    private const val EXTRA_LABEL = "\u989d\u5916\u63d0\u793a\u8bcd\uff08\u53ef\u9009\uff09"
    private val editorScript = "const editor=Array.from(document.querySelectorAll('.ig-rich-editor')).find(" +
        "e=>e.querySelector('.ig-editor-label')?.textContent.trim()===${JSONObject.quote(EXTRA_LABEL)});"

    fun run(instrumentation: Instrumentation, host: MainActivity): JSONObject = Probe(instrumentation, host).run()

    fun requireOfflineDebugUser(context: Context) {
        check(Build.HARDWARE in setOf("ranchu", "goldfish") && Build.VERSION.SDK_INT == 34 &&
            Build.SUPPORTED_ABIS.firstOrNull() == "x86_64")
        check((context.applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0)
        check(!context.getSystemService(UserManager::class.java).isSystemUser)
        check(context.getSystemService(ConnectivityManager::class.java).activeNetwork == null)
    }

    fun runFresh(instrumentation: Instrumentation, host: MainActivity, useClipData: Boolean): JSONObject =
        Probe(instrumentation, host, fresh = true, useClipData = useClipData).run()

    private class Probe(
        private val instrumentation: Instrumentation, private val host: MainActivity,
        private val fresh: Boolean = false, private val useClipData: Boolean = false
    ) {
        private val automation: UiAutomation by lazy {
            instrumentation.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
        }
        private val report = JSONObject().put("test_only", true).put("passed", false)
        private val pickerReport = JSONObject()
        private val resolver = host.contentResolver
        private val folder = "YichenF1-" + UUID.randomUUID().toString().replace("-", "").take(12)
        private val names = (1..COUNT).map { "$folder-$it.jpg" }
        private val media = mutableListOf<Uri>()
        private val handler = Handler(Looper.getMainLooper())
        private var stage = "fixture"
        private var web: WebView? = null
        private var originalStage: String? = null
        private var confirmAttempted = false
        private var measure = false
        private var mainMax = 0L
        private var webMax = 0L
        private var maxHeap = 0L
        private var maxNative = 0L
        private var memorySamples = 0
        private var baselineHeap = 0L
        private var baselineNative = 0L

        fun run(): JSONObject {
            try {
                requireFixture()
                report.put("fixture_verified", true).put("picker", pickerReport)
                    .put("selection_path", if (useClipData) "instrumentation_clipdata_result" else "android_documentsui")
                stage = "seed_owned_media_store_jpegs"
                report.put("source_jpegs", seed())
                stage = "navigate_inspiration"
                val browser = openEditor()
                web = browser
                stage = "real_insert_picture_control"
                val initial = DocumentsContract.buildDocumentUri(
                    "com.android.externalstorage.documents", "primary:Download/$folder")
                val clip = if (useClipData) ClipData.newUri(resolver, "F1 owned fixtures", media.first()).apply {
                    media.drop(1).forEach { addItem(ClipData.Item(it)) }
                } else null
                val injectedAt = AtomicLong(-1L)
                val monitor = object : Instrumentation.ActivityMonitor() {
                    override fun onStartActivity(intent: Intent): Instrumentation.ActivityResult? {
                        if (intent.action != Intent.ACTION_OPEN_DOCUMENT || intent.type != "image/*" ||
                            !intent.getBooleanExtra(Intent.EXTRA_ALLOW_MULTIPLE, false)) return null
                        pickerReport.put("real_open_document_request", true)
                        if (clip != null) {
                            if (!injectedAt.compareAndSet(-1L, SystemClock.elapsedRealtime())) {
                                return Instrumentation.ActivityResult(Activity.RESULT_CANCELED, null)
                            }
                            return Instrumentation.ActivityResult(Activity.RESULT_OK, Intent().apply {
                                clipData = clip
                                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                            })
                        }
                        intent.putExtra(DocumentsContract.EXTRA_INITIAL_URI, initial)
                        pickerReport.put("test_only_initial_directory_hint", true)
                        return null
                    }
                }
                val runtime = Runtime.getRuntime()
                baselineHeap = runtime.totalMemory() - runtime.freeMemory()
                baselineNative = Debug.getNativeHeapAllocatedSize()
                instrumentation.addMonitor(monitor)
                val confirmTime = try {
                    check(inEditor(browser, """
                    const button=editor?.querySelector(${JSONObject.quote("button[aria-label=\"$ADD_LABEL\"]")});
                    if(!button || button.disabled || !window.yichenComponent || window.yichenComponent.isBusy()) return false;
                    button.click(); return true;
                    """.trimIndent()) == true)
                    if (useClipData) {
                        val time = waitFor("real_pending_document_request", 8_000) { injectedAt.get().takeIf { it >= 0L } }
                        confirmAttempted = true
                        pickerReport.put("synthetic_clipdata_result", true).put("requested_count", media.size)
                            .put("system_window_observed", false)
                        time
                    } else {
                        waitFor<AccessibilityNodeInfo>("documentsui_initial_hint", 8_000) { picker() }
                        selectActualDocuments()
                    }
                } finally { instrumentation.removeMonitor(monitor) }
                measure = true
                sampleMemory()
                val pid = Process.myPid()
                val snapshot = awaitRender(browser)
                report.put("rendered", snapshot)
                    .put(if (useClipData) "clipdata_delivery_to_eight_previews_ms" else "picker_confirm_to_eight_previews_ms",
                        SystemClock.elapsedRealtime() - confirmTime)
                stage = "webview_visual_commit"
                val visible = CountDownLatch(1)
                main {
                    val nativeState = nativeWebViewState(browser)
                    report.put("visual_commit_host", nativeState)
                    check(nativeState.getBoolean("visible_component_webview") &&
                        (useClipData || nativeState.getBoolean("window_focused")))
                    browser.postVisualStateCallback(confirmTime, object : WebView.VisualStateCallback() {
                        override fun onComplete(requestId: Long) { visible.countDown() }
                    })
                }
                check(visible.await(5, TimeUnit.SECONDS) && Process.myPid() == pid)
                check(inEditor(browser, "return !!editor && !window.yichenComponent.isBusy();") == true)
                report.put("webview_visual_commit", true).put("app_responsive_same_process_after_import", true)
                    .put("passed", true)
            } catch (failure: Exception) {
                report.put("failure_stage", stage).put("failure_type", failure.javaClass.simpleName)
                if (stage.startsWith("documentsui_")) runCatching { recordPickerState() }
            } finally {
                measure = false
                if (confirmAttempted) report.put("samples", JSONObject()
                    .put("max_main_dispatch_ms", mainMax).put("max_javascript_round_trip_ms", webMax)
                    .put("java_heap_before_request_bytes", baselineHeap).put("native_heap_before_request_bytes", baselineNative)
                    .put("app_process_heap_samples", memorySamples)
                    .put("sampled_java_heap_peak_bytes", maxHeap).put("sampled_native_heap_peak_bytes", maxNative))
                if (media.isNotEmpty()) cleanup()
            }
            return report
        }

        private fun requireFixture() {
            check(Looper.myLooper() != Looper.getMainLooper() && instrumentation is AttachmentSendReopenInstrumentation)
            check(Build.HARDWARE in setOf("ranchu", "goldfish"))
            val info = host.packageManager.getPackageInfo(host.packageName, 0)
            check(info.versionName == "0.2.2" && info.longVersionCode == 85L)
            if (fresh) {
                registerFreshFixture()
                return
            }
            val fixture = File(host.filesDir, "instrumentation-upgrade-retention/10f71e865c2649558aaf061e32c1c633/baseline.json")
            val baseline = JSONObject(fixture.readText(Charsets.UTF_8)).getJSONObject("identity")
            main {
                val identity = identity(owner())
                val local = identity.getJSONArray("local_identities")
                check(!host.isDestroyed && identity.optBoolean("authenticated") && identity.optBoolean("formal_ready") &&
                    identity.optString("auth_method") == "password" && local.length() == 1 &&
                    local.getJSONObject(0).getString("account_name") == "labelled-upgrade-retention" &&
                    listOf("formal_person_id", "identity_directory", "workspace_database_key").all {
                        baseline.getString(it).isNotBlank() && baseline.getString(it) == identity.getString(it)
                    })
            }
        }

        private fun owner() = checkNotNull(host.javaClass.getDeclaredField("owner").apply { isAccessible = true }.get(host))
        private fun identity(owner: Any) = owner.javaClass.getDeclaredMethod("currentIdentity")
            .apply { isAccessible = true }.invoke(owner) as JSONObject

        private fun registerFreshFixture() {
            stage = "fresh_images_offline_debug_user"
            requireOfflineDebugUser(host)
            val owner = main {
                val owner = owner()
                val state = identity(owner)
                check(!state.optBoolean("authenticated") && state.getJSONArray("local_identities").length() == 0)
                StartupPermissionTestSupport.chooseLaterIfShown(host)
                owner
            }
            val account = "images-f1-" + UUID.randomUUID().toString().take(8)
            val password = ("LABELLED device-only " + UUID.randomUUID()).toCharArray()
            try {
                waitFor("fresh_images_registration", 45_000) {
                    main {
                        val accountInput = tagged("identity:account") as? EditText ?: return@main null
                        val submit = tagged("identity:submit")?.takeIf { it.isEnabled } ?: return@main null
                        accountInput.setText(account)
                        (tagged("identity:name") as EditText).setText("LABELLED F1 fixture")
                        (tagged("identity:password") as EditText).setText(CharBuffer.wrap(password))
                        (tagged("identity:password-confirm") as EditText).setText(CharBuffer.wrap(password))
                        press(submit)
                        true
                    }
                }
            } finally { password.fill('\u0000') }
            val pending = waitFor("fresh_images_backup_pending", 60_000) {
                main { identity(owner) }.takeIf { state ->
                    state.optBoolean("backup_confirmation_required") && state.getJSONArray("local_identities").let {
                        it.length() == 1 && it.getJSONObject(0).getString("account_name") == account
                    }
                }
            }
            val backup = File.createTempFile("images-f1-", ".yid", host.cacheDir)
            try {
                main {
                    owner.javaClass.getDeclaredMethod("backupIdentity", Uri::class.java, JSONObject::class.java)
                        .apply { isAccessible = true }.invoke(owner, Uri.fromFile(backup), pending)
                }
                waitFor("fresh_images_authenticated", 60_000) {
                    main { identity(owner) }.takeIf {
                        it.optBoolean("authenticated") && it.optBoolean("formal_ready") &&
                            !it.optBoolean("backup_confirmation_required") &&
                            !it.getJSONObject("remembered_login").optBoolean("enabled")
                    }
                }
            } finally { check(backup.delete()) }
            main { StartupPermissionTestSupport.chooseLaterIfShown(host) }
            report.put("fresh_identity_registered", true).put("identity_export_copy_removed", true)
        }

        private fun seed(): JSONObject {
            val store = MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
            val path = "Download/$folder/"
            val yuv = ByteArray(WIDTH * HEIGHT * 3 / 2)
            val sizes = mutableListOf<Long>()
            for ((index, name) in names.withIndex()) {
                var random = index + 201
                for (y in 0 until HEIGHT) for (x in 0 until WIDTH) {
                    random = random * 1664525 + 1013904223
                    val luminance = 40 + (((x shr 4) + (y shr 4) + index * 11) and 127) + (random ushr 28) * 3
                    yuv[y * WIDTH + x] = luminance.toByte()
                }
                for (offset in WIDTH * HEIGHT until yuv.size step 2) {
                    yuv[offset] = (116 + index * 3).toByte()
                    yuv[offset + 1] = (142 - index * 4).toByte()
                }
                val uri = checkNotNull(resolver.insert(store, ContentValues().apply {
                    put(MediaStore.MediaColumns.DISPLAY_NAME, name)
                    put(MediaStore.MediaColumns.RELATIVE_PATH, path)
                    put(MediaStore.MediaColumns.MIME_TYPE, "image/jpeg")
                    put(MediaStore.MediaColumns.IS_PENDING, 1)
                }))
                media.add(uri)
                checkNotNull(resolver.openOutputStream(uri, "w")).use {
                    check(YuvImage(yuv, ImageFormat.NV21, WIDTH, HEIGHT, null)
                        .compressToJpeg(Rect(0, 0, WIDTH, HEIGHT), 89, it))
                }
                check(resolver.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) },
                    null, null) == 1)
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                checkNotNull(resolver.openInputStream(uri)).use { BitmapFactory.decodeStream(it, null, bounds) }
                check(bounds.outWidth == WIDTH && bounds.outHeight == HEIGHT && bounds.outMimeType == "image/jpeg")
                val size = checkNotNull(resolver.query(uri, arrayOf(MediaStore.MediaColumns.DISPLAY_NAME,
                    MediaStore.MediaColumns.SIZE), null, null, null)).use {
                    check(it.moveToFirst() && it.getString(0) == name)
                    it.getLong(1)
                }
                check(size in 1..ComponentDocuments.MAX_IMAGE_BYTES.toLong())
                sizes.add(size)
            }
            return JSONObject().put("count", sizes.size).put("width", WIDTH).put("height", HEIGHT)
                .put("bytes_total", sizes.sum()).put("bytes_each_min", sizes.min()).put("bytes_each_max", sizes.max())
        }

        private fun openEditor(): WebView {
            repeat(6) {
                val atChat = main {
                    if (tagged("page:drawer") != null) clickTag("drawer:scrim")
                    if (tagged("nav:home") != null) true else { clickTag("nav:back"); false }
                }
                if (atChat) return enterFromChat()
            }
            error("022_images_chat_navigation")
        }

        private fun enterFromChat(): WebView {
            main {
                host.javaClass.getDeclaredMethod("navigate", String::class.java).apply { isAccessible = true }
                    .invoke(host, "inspiration")
            }
            val browser = waitFor("inspiration_real_webview", 30_000) { main { displayedBrowser() } }
            val initial = waitFor("inspiration_real_presentation", 30_000) {
                (js(browser, "window.yichenComponent?.getPresentation?.().selectedStage") as? String)
                    ?.takeIf { it in setOf("setup", "results", "combine") }
            }
            originalStage = initial
            if (initial != "setup") main { clickTag("inspiration:stage:setup") }
            waitFor("inspiration_real_image_editor", 15_000) {
                (inEditor(browser, "return !!editor?.querySelector(${JSONObject.quote("button[aria-label=\"$ADD_LABEL\"]")});") as? Boolean)
                    ?.takeIf { it }
            }
            return browser
        }

        private fun selectActualDocuments(): Long {
            val end = SystemClock.elapsedRealtime() + 35_000
            fun <T : Any> needed(code: String, find: () -> T?): T = until(code, end, find)
            needed("documentsui_foreground", ::picker)
            pickerReport.put("system_window_observed", true)
            automation.waitForIdle(100, 2_000)
            if (!fixtureFolder() && !downloadsRoot()) {
                val parent = breadcrumbs().singleOrNull { it.text?.toString() in DOWNLOADS }?.parent
                if (parent?.isEnabled == true && parent.isVisibleToUser) touch(parent)
                else {
                    if (systemList("roots_list") == null) {
                        val home = needed("documentsui_show_roots") {
                            systemView("toolbar")?.let { toolbar ->
                                (0 until toolbar.childCount).mapNotNull(toolbar::getChild).singleOrNull {
                                    it.isEnabled && it.isClickable && it.contentDescription?.toString() in ROOT_LABELS
                                }
                            }
                        }
                        check(home.performAction(AccessibilityNodeInfo.ACTION_CLICK))
                    }
                    val downloads = needed("documentsui_downloads_root") {
                        titles(systemList("roots_list")).singleOrNull { it.text?.toString() in DOWNLOADS }
                    }
                    touch(downloads)
                }
            }
            if (!fixtureFolder()) {
                needed("documentsui_downloads_path") { downloadsRoot().takeIf { it } }
                automation.waitForIdle(100, 2_000)
                stage = "documentsui_exact_fixture_directory"
                action(seek(folder, end, ::downloadsRoot))
            }
            needed("documentsui_exact_folder_breadcrumb") { fixtureFolder().takeIf { it } }
            pickerReport.put("owned_fixture_folder_opened", true)
            automation.waitForIdle(100, 2_000)

            stage = "documentsui_first_fixture_row"
            val first = seek(names.first(), end, ::fixtureFolder)
            stage = "documentsui_first_long_press"
            pickerReport.put("multiple_selection_gesture", longPress(first))
            needed("documentsui_multiple_select_toolbar", ::selectButton)
            pickerReport.put("multiple_selection_entered", true)
            val exactScreen = titles(systemList("dir_list")).map { it.text?.toString() }.toSet() == names.toSet()
            val all = if (exactScreen) selectAllButton() else null
            if (all != null) {
                stage = "documentsui_select_all_fixture_only"
                check(fixtureFolder())
                action(all)
                pickerReport.put("selection_method", "select_all_exact_visible_fixture")
            } else {
                stage = "documentsui_select_named_fixtures"
                for (name in names.drop(1)) action(seek(name, end, ::fixtureFolder))
                pickerReport.put("selection_method", "individual_exact_names")
            }
            val select = needed("documentsui_confirm_enabled", ::selectButton)
            check(fixtureFolder())
            stage = "documentsui_confirm_once"
            confirmAttempted = true
            val confirmed = SystemClock.elapsedRealtime()
            action(select)
            pickerReport.put("confirm_actions", 1).put("requested_count", COUNT)
            return confirmed
        }

        private fun awaitRender(browser: WebView): JSONObject = waitFor("eight_exact_blob_thumbnails", 35_000) {
            sampleMemory()
            if (!useClipData && picker() != null) return@waitFor null
            // Observe DOM progress independently of Android's focus event. The final native visual
            // commit still requires the same attached, visible component WebView.
            val nativeState = main { nativeWebViewState(browser) }
            report.put("last_native_webview_sample", nativeState)
            if (!nativeState.getBoolean("webview_attached")) return@waitFor null
            val state = inEditor(browser, """
                if (!editor) return null;
                const names=${JSONArray(names)};
                const selected=Array.from(editor.querySelectorAll('.ig-media-chip')).filter(chip=>
                    Array.from(chip.querySelectorAll('button')).some(b=>names.some(n=>b.getAttribute('aria-label')===${JSONObject.quote(REMOVE_LABEL)}+n)));
                const images=selected.map(chip=>chip.querySelector('img')).filter(Boolean);
                const ready=images.filter(i=>i.complete && i.currentSrc.startsWith('blob:') &&
                    i.naturalWidth>0 && i.naturalHeight>0 && i.getBoundingClientRect().width>0 &&
                    i.getBoundingClientRect().height>0 && i.parentElement.dataset.state==='ready');
                const exact=names.filter(n=>selected.some(chip=>Array.from(chip.querySelectorAll('button')).some(
                    b=>b.getAttribute('aria-label')===${JSONObject.quote(REMOVE_LABEL)}+n))).length;
                return { exact, chips:selected.length, decoded:ready.length, unique_sources:new Set(ready.map(i=>i.currentSrc)).size,
                    preview_width_min:Math.min(...ready.map(i=>i.naturalWidth)),
                    preview_width_max:Math.max(...ready.map(i=>i.naturalWidth)),
                    preview_height_min:Math.min(...ready.map(i=>i.naturalHeight)),
                    preview_height_max:Math.max(...ready.map(i=>i.naturalHeight)) };
            """.trimIndent()) as? JSONObject ?: return@waitFor null
            report.put("last_render_sample", state)
            state.takeIf { it.getInt("exact") == COUNT && it.getInt("chips") == COUNT &&
                it.getInt("decoded") == COUNT && it.getInt("unique_sources") == COUNT &&
                it.getInt("preview_width_max") <= 512 && it.getInt("preview_height_max") <= 512 }
        }

        private fun sampleMemory() {
            val runtime = Runtime.getRuntime()
            memorySamples++
            maxHeap = maxOf(maxHeap, runtime.totalMemory() - runtime.freeMemory())
            maxNative = maxOf(maxNative, Debug.getNativeHeapAllocatedSize())
        }

        private fun cleanup() {
            val result = JSONObject()
            fun recordFailure(error: Exception) { result.put("failure_type", error.javaClass.simpleName) }
            var safeToDelete = !confirmAttempted
            try {
                if (pickerReport.optBoolean("system_window_observed") && picker() != null) {
                    repeat(5) {
                        if (picker() != null) {
                            check(automation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK))
                            SystemClock.sleep(200)
                        }
                    }
                    check(picker() == null)
                }
                web?.let { browser ->
                    val selector = JSONObject.quote("button[aria-label=\"$ADD_LABEL\"]")
                    if (inEditor(browser, "return editor?.querySelector($selector)?.getAttribute('aria-busy') === 'false';") == true) {
                        safeToDelete = true
                        for (name in names) {
                            val remove = JSONObject.quote("button[aria-label=\"$REMOVE_LABEL$name\"]")
                            if (inEditor(browser, "const b=editor?.querySelector($remove); if(!b)return false; b.click(); return true;") == true) {
                                waitFor("cleanup_image_chip", 3_000) {
                                    (inEditor(browser, "return !!editor && !editor.querySelector($remove);") as? Boolean)?.takeIf { it }
                                }
                            }
                        }
                        result.put("synthetic_ui_attachments_cleared", true)
                    }
                    originalStage?.takeIf { it != "setup" }?.let { main { clickTag("inspiration:stage:$it") } }
                    main { if (tagged("page:inspiration") != null) clickTag("nav:back") }
                    main { if (tagged("page:home") != null) clickTag("nav:back") }
                }
            } catch (error: Exception) { recordFailure(error) }
            var removed = 0
            if (safeToDelete) for (uri in media) {
                try { removed += resolver.delete(uri, null, null) }
                catch (error: Exception) { recordFailure(error) }
            }
            result.put("media_store_rows_removed", removed).put("media_store_rows_created", media.size)
                .put("media_cleanup_deferred_during_unsettled_import", !safeToDelete)
            report.put("cleanup", result)
        }

        private fun displayedBrowser(): WebView? = tagged("page:inspiration")?.let { root ->
            views(root).filterIsInstance<WebView>().singleOrNull { it.isShown }
        }

        private fun nativeWebViewState(browser: WebView): JSONObject {
            val attached = !host.isDestroyed && browser.isAttachedToWindow
            return JSONObject().put("webview_attached", attached).put("window_focused", host.hasWindowFocus())
                .put("visible_component_webview", attached && browser === displayedBrowser() &&
                    browser.windowVisibility == View.VISIBLE && browser.getGlobalVisibleRect(Rect()))
        }

        private fun inEditor(browser: WebView, action: String) = js(browser, "(() => { $editorScript $action })()")

        private fun js(browser: WebView, script: String): Any? {
            val result = AtomicReference<String?>()
            val done = CountDownLatch(1)
            val start = SystemClock.elapsedRealtime()
            main { browser.evaluateJavascript(script) { result.set(it); done.countDown() } }
            val completed = done.await(5, TimeUnit.SECONDS)
            if (measure) webMax = maxOf(webMax, SystemClock.elapsedRealtime() - start)
            check(completed)
            return result.get()?.let { JSONArray("[$it]").opt(0) }
        }

        private fun picker() = automation.rootInActiveWindow?.takeIf { it.packageName?.toString() in PICKERS }
        private fun systemView(id: String) = picker()?.let { root ->
            root.findAccessibilityNodeInfosByViewId("${root.packageName}:id/$id").singleOrNull { it.isVisibleToUser }
        }
        private fun systemList(id: String) = systemView(id)
        private fun titles(list: AccessibilityNodeInfo?) = list?.findAccessibilityNodeInfosByViewId("android:id/title")
            ?.filter { it.isVisibleToUser }.orEmpty()
        private fun breadcrumbs() = picker()?.let { root ->
            root.findAccessibilityNodeInfosByViewId("${root.packageName}:id/breadcrumb_text").filter { it.isVisibleToUser }
        }.orEmpty()
        private fun downloadsRoot() = systemList("roots_list") == null && systemList("dir_list") != null &&
            breadcrumbs().lastOrNull()?.text?.toString() in DOWNLOADS
        private fun fixtureFolder() = systemList("roots_list") == null && systemList("dir_list") != null &&
            (breadcrumbs().lastOrNull()?.text?.toString() == folder ||
                titles(systemList("dir_list")).count { it.text?.toString() in names } >= 2)
        private fun selectButton() = systemView("action_menu_select")?.takeIf { it.isEnabled && it.isClickable }
        private fun selectAllButton() = systemView("action_menu_select_all")?.takeIf {
            it.isEnabled && it.isClickable && (it.contentDescription?.toString() in SELECT_ALL ||
                it.text?.toString() in SELECT_ALL)
        }

        private fun rows(list: AccessibilityNodeInfo, title: String) = nodes(list).filter {
            it.isVisibleToUser && (it.text?.toString() == title || it.contentDescription?.toString() == title)
        }

        private fun recordPickerState() {
            val list = systemList("dir_list") ?: return
            pickerReport.put("known_fixture_labels_in_directory", names.count { rows(list, it).any() })
                .put("android_title_fixture_labels_in_directory", titles(list).count { it.text?.toString() in names })
                .put("fixture_breadcrumb_verified", fixtureFolder())
        }

        private fun seek(title: String, deadline: Long, within: () -> Boolean): AccessibilityNodeInfo {
            for (direction in listOf(AccessibilityNodeInfo.ACTION_SCROLL_FORWARD, AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD)) {
                for (attempt in 0..5) {
                    check(SystemClock.elapsedRealtime() < deadline && within())
                    val list = checkNotNull(systemList("dir_list"))
                    titles(list).firstOrNull { it.text?.toString() == title }?.let { return it }
                    rows(list, title).firstOrNull()?.let { return it }
                    val scroller = nodes(list).firstOrNull { it.isVisibleToUser && it.isScrollable }
                    if (scroller?.performAction(direction) != true) break
                    SystemClock.sleep(130)
                }
            }
            error("022_images_exact_row_unavailable")
        }

        private fun action(node: AccessibilityNodeInfo) {
            var candidate: AccessibilityNodeInfo? = node
            repeat(5) {
                val value = candidate ?: return@repeat
                if (value.isEnabled && value.isVisibleToUser && value.isClickable) {
                    check(value.packageName?.toString() in PICKERS && picker() != null)
                    check(value.performAction(AccessibilityNodeInfo.ACTION_CLICK))
                    return
                }
                candidate = value.parent
            }
            touch(node)
        }

        private fun longPress(node: AccessibilityNodeInfo): String {
            val row = generateSequence(node) { it.parent }.take(5).firstOrNull {
                it.packageName?.toString() in PICKERS && it.isEnabled && it.isVisibleToUser && it.isLongClickable
            }
            if (row != null && fixtureFolder() && row.performAction(AccessibilityNodeInfo.ACTION_LONG_CLICK)) return "accessibility"
            touch(node, longPress = true)
            return "touch"
        }

        private fun touch(node: AccessibilityNodeInfo, longPress: Boolean = false) {
            check(picker() != null && node.packageName?.toString() in PICKERS && node.isVisibleToUser && node.isEnabled)
            val bounds = Rect().also(node::getBoundsInScreen)
            check(!bounds.isEmpty)
            val x = bounds.centerX()
            val y = bounds.centerY()
            val command = if (longPress) "input touchscreen swipe $x $y $x $y 750" else "input touchscreen tap $x $y"
            ParcelFileDescriptor.AutoCloseInputStream(automation.executeShellCommand(command)).use {
                val buffer = ByteArray(256)
                while (it.read(buffer) != -1) { /* Gesture completion is witnessed in the real picker. */ }
            }
        }

        private fun nodes(root: AccessibilityNodeInfo): Sequence<AccessibilityNodeInfo> = sequence {
            yield(root)
            for (i in 0 until root.childCount) root.getChild(i)?.let { yieldAll(nodes(it)) }
        }

        private fun views(root: View): Sequence<View> = sequence {
            yield(root)
            if (root is ViewGroup) for (i in 0 until root.childCount) yieldAll(views(root.getChildAt(i)))
        }

        private fun tagged(tag: String) = views(host.window.decorView).firstOrNull { it.isShown && it.tag == tag }
        private fun clickTag(tag: String) = press(checkNotNull(tagged(tag)))
        private fun press(view: View) { check(view.isShown && view.isEnabled && view.isClickable && view.performClick()) }

        private fun <T : Any> waitFor(code: String, timeout: Long, read: () -> T?): T =
            until(code, SystemClock.elapsedRealtime() + timeout, read)

        private fun <T : Any> until(code: String, deadline: Long, read: () -> T?): T {
            stage = code
            do {
                read()?.let { return it }
                SystemClock.sleep(100)
            } while (SystemClock.elapsedRealtime() < deadline)
            error("022_images_wait_timeout")
        }

        private fun <T> main(action: () -> T): T {
            val read = AtomicReference<Result<T>>()
            val done = CountDownLatch(1)
            val start = SystemClock.elapsedRealtime()
            val work = Runnable { read.set(runCatching(action)); done.countDown() }
            check(handler.post(work))
            val completed = done.await(5, TimeUnit.SECONDS)
            if (measure) mainMax = maxOf(mainMax, SystemClock.elapsedRealtime() - start)
            if (!completed) handler.removeCallbacks(work)
            check(completed)
            return read.get().getOrThrow()
        }
    }
}
