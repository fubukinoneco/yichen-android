package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.app.Instrumentation.ActivityMonitor
import android.app.Instrumentation.ActivityResult
import android.content.ContentValues
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Rect
import android.net.Uri
import android.media.MediaPlayer
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.MediaStore
import android.view.View
import android.view.ViewGroup
import android.view.ContextThemeWrapper
import android.view.inspector.WindowInspector
import android.webkit.WebView
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.ScrollView
import android.widget.TextView
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

/** Test-APK-only native fixtures. The library backend and picker result are explicitly synthetic. */
class ChatMediaMaintenanceInstrumentation : Instrumentation() {
    private val completed = AtomicBoolean(false)
    private val reportLock = Any()
    private val checks = JSONArray()
    private val screenshots = JSONArray()
    private val report = JSONObject()
    private val cleanups = mutableListOf<() -> Unit>()
    private val activityRef = AtomicReference<MainActivity?>()
    private var arguments = Bundle()
    private var output: File? = null
    private var selectedUri: Uri? = null
    private val sourceLock = Any()
    private var monitor: ActivityMonitor? = null
    private val selectedIntents = mutableListOf<Intent>()
    private val createDocumentIntents = mutableListOf<Intent>()
    private var nativePicker: MobileMemeLibrary? = null
    private lateinit var png: ByteArray
    private lateinit var host: LinearLayout
    private lateinit var viewport: ScrollView
    private var originalOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
    @Volatile private var stage = "created"

    override fun onCreate(arguments: Bundle?) {
        super.onCreate(arguments)
        this.arguments = arguments ?: Bundle()
        start()
    }

    override fun onStart() {
        val watchdog = Executors.newSingleThreadScheduledExecutor { task ->
            Thread(task, "chat-media-fixture-watchdog").apply { isDaemon = true }
        }
        watchdog.schedule({
            runCatching { deleteOwnSource() }
            Handler(Looper.getMainLooper()).post { cleanupViews(); nativePicker?.release(); activityRef.get()?.finish() }
            complete(false, "chat_media_fixture.timeout", null)
        }, 180, TimeUnit.SECONDS)
        var passed = false
        var failure: Throwable? = null
        try {
            check(arguments.getString("synthetic_install") == "true") {
                "chat_media_fixture.requires_explicit_synthetic_install"
            }
            val base = targetContext.getExternalFilesDir(null) ?: error("chat_media_fixture.external_evidence_unavailable")
            output = File(base, "chat-media-maintenance/${UUID.randomUUID()}").canonicalFile.apply {
                check(mkdirs()) { "chat_media_fixture.evidence_create_failed" }
            }
            val info = targetContext.packageManager.getPackageInfo(targetContext.packageName, 0)
            check(info.versionName == arguments.getString("target_version_name", "0.1.67")) {
                "chat_media_fixture.wrong_target_version"
            }
            synchronized(reportLock) {
                report.put("fixture_source", "Real MainActivity with normal local identity initialization; Test APK constructor callbacks and generated PNG/WAV; no business-owner injection")
                    .put("target_package", targetContext.packageName).put("target_version", info.versionName)
                    .put("target_version_code", info.longVersionCode).put("api", Build.VERSION.SDK_INT)
                    .put("evidence_directory", output!!.absolutePath)
                    .put("boundaries", JSONArray(listOf(
                        "Synthetic isolated-install assertion supplied by the operator; never run on a personal install",
                        "Library catalog/manage/import callbacks are in-memory fixtures, not a real business backend",
                        "ACTION_OPEN_DOCUMENT is intercepted; its result uses only this run's newly created MediaStore URI",
                        "MobileMemeLibrary reads that content URI and Android ImageDecoder decodes its real PNG bytes",
                        "Normal local identity_status initialization and its Python runtime are allowed; no AI provider/model request, SAF export, real conversation mutation or remote-device test",
                        "setForeground exercises the real page visibility contract; intercepted picker does not pause the Activity"
                    )))
            }
            check(!Python.isStarted()) { "chat_media_fixture.python_already_started" }
            stage = "launch_unconfigured_main"
            val activity = startActivitySync(Intent(targetContext, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) as MainActivity
            activityRef.set(activity)
            waitForIdleSync()
            originalOrientation = onMain { activity.requestedOrientation }
            onMain {
                synchronized(reportLock) { report.put("startup_permissions", StartupPermissionTestSupport.chooseLaterIfShown(activity)) }
            }
            await("unconfigured_identity_initialized", timeoutMs = 45000) {
                assertUnconfiguredOwner(activity, allowInitializing = true).getBoolean("identity_idle")
            }
            onMain {
                record("unconfigured_model_free_owner_before", assertUnconfiguredOwner(activity))
                installHost(activity)
            }
            val grantsBefore = onMain { permissionSnapshot(activity) }
            png = makePng()
            createImageSource(png)
            installPickerMonitor()
            val sharedBefore = ownedMediaSnapshot()
            val cacheBefore = temporaryAudioInventory()
            verifyMemeImport(activity)
            verifyHumanImport(activity)
            verifyMedia(activity)
            verifyAttachmentPortPartialHandoff()
            check(ownedMediaSnapshot() == sharedBefore) { "chat_media_fixture.preview_changed_owned_shared_media" }
            check(targetContext.contentResolver.openInputStream(checkNotNull(selectedUri))!!.use { it.readBytes() }.contentEquals(png)) {
                "chat_media_fixture.preview_changed_synthetic_source"
            }
            check(temporaryAudioInventory() == cacheBefore) { "chat_media_fixture.audio_cache_not_released" }
            check(synchronized(createDocumentIntents) { createDocumentIntents.isEmpty() }) { "chat_media_fixture.preview_started_document_write" }
            onMain {
                record("unconfigured_model_free_owner_after", assertUnconfiguredOwner(activity))
                check(permissionSnapshot(activity) == grantsBefore) { "chat_media_fixture.permission_boundary_changed" }
            }
            record("model_free_native_fixture", JSONObject().put("python_started", Python.isStarted())
                .put("python_boundary", "Normal local identity initialization, not evidence of model execution")
                .put("authenticated", false).put("model_config_present", false).put("active_run", false)
                .put("business_callbacks", "synthetic only").put("permission_grants_requested", false))
            record("preview_no_additional_shared_persistence", JSONObject().put("own_media_store_inventory_unchanged", true)
                .put("fixture_source_bytes_unchanged", true).put("create_document_intents", 0).put("temporary_audio_inventory_restored", true)
                .put("fixture_media_store_source", "One generated PNG URI, excluded from product side effects; deleted by fixture cleanup")
                .put("boundary", "Native constructor-source preview and callback-save fixture, not real business receive/send or SAF export"))
            passed = true
        } catch (error: Throwable) {
            failure = error
            runCatching { capture("failure") }
        } finally {
            runCatching {
                onMain {
                    cleanupViews()
                    nativePicker?.release(); nativePicker = null
                    activityRef.get()?.let { activity ->
                        activity.requestedOrientation = originalOrientation
                        activity.finish()
                    }
                }
                waitForIdleSync()
            }.onFailure { cleanupError ->
                passed = false
                if (failure == null) failure = cleanupError else failure!!.addSuppressed(cleanupError)
            }
            monitor?.let { removeMonitor(it) }; monitor = null
            runCatching { deleteOwnSource() }.onFailure { error -> passed = false; if (failure == null) failure = error }
            watchdog.shutdownNow()
        }
        complete(passed, failure?.message, failure)
    }

    private fun installHost(activity: Activity, context: Context = activity, widthDp: Int? = null) {
        cleanupViews()
        val frame = FrameLayout(activity).apply { setBackgroundColor(Color.WHITE); tag = "fixture:chat-media-maintenance" }
        viewport = ScrollView(context).apply { isFillViewport = true; clipToPadding = false }
        host = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(context, 12), dp(context, 32), dp(context, 12), dp(context, 32))
        }
        viewport.addView(host, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        frame.addView(viewport, FrameLayout.LayoutParams(widthDp?.let { dp(context, it) }
            ?: ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT).apply { gravity = android.view.Gravity.TOP or android.view.Gravity.CENTER_HORIZONTAL })
        activity.setContentView(frame)
    }

    private fun installPickerMonitor() {
        monitor = object : ActivityMonitor() {
            override fun onStartActivity(intent: Intent): ActivityResult? {
                if (intent.action == Intent.ACTION_CREATE_DOCUMENT) {
                    synchronized(createDocumentIntents) { createDocumentIntents.add(Intent(intent)) }
                    return ActivityResult(Activity.RESULT_CANCELED, null)
                }
                if (intent.action != Intent.ACTION_OPEN_DOCUMENT) return null
                synchronized(selectedIntents) { selectedIntents.add(Intent(intent)) }
                return ActivityResult(Activity.RESULT_CANCELED, null)
            }
        }.also { addMonitor(it) }
    }

    private fun verifyMemeImport(activity: MainActivity) {
        stage = "beichen_empty_category_import"
        val source = SyntheticLibrary(true, png)
        var scope: String? = "synthetic-beichen"
        val picker = MobileMemeLibrary(activity, 1951) { scope }.also { nativePicker = it }
        val page = onMain {
            MemeLibraryPage(activity, UiDisplayProfile.resolve(100), source::invoke, source::importMeme,
                picker::select, picker::decode, picker::decodeSelected, picker::decodeThumbnail, { scope }).also {
                host.addView(it); cleanups.add(it::release); it.setForeground(true); it.project(scope)
            }
        }
        settle(page, "beichen_ready_empty")
        check(onMain { required("memes:import").isEnabled }) { "chat_media_fixture.empty_category_import_disabled" }
        click("memes:import")
        check(intentCount() == 0 && source.imports.isEmpty()) { "chat_media_fixture.selected_before_category" }
        onMain { dialog("memes").let { root ->
            descendants(root).filterIsInstance<EditText>().single().setText("Synthetic category")
            positive(root).performClick()
        } }
        await("empty_category_continues_picker") { intentCount() == 1 }
        assertSelectIntent()
        onMain { picker.result(Activity.RESULT_OK, Intent().setData(selectedUri)) }
        await("beichen_decoded_preview") { find("memes:preview-image")?.let { (it as ImageView).drawable != null } == true }
        check(source.imports.isEmpty()) { "chat_media_fixture.auto_imported_picker_result" }
        onMain { descendants(dialog("memes")).filterIsInstance<EditText>().single().setText("Synthetic maintained name") }
        click("memes:edit-tags")
        settle(required("memes:tag-options"), "beichen_native_tag_picker")
        onMain {
            val list = required("memes:tag-options") as ListView
            check(list.performItemClick(list.getChildAt(0), 0, list.adapter.getItemId(0)))
            check(list.isItemChecked(0))
            (required("memes:new-tag-name") as EditText).setText("Synthetic new meaning")
        }
        click("memes:tag-create-inline")
        onMain {
            val list = required("memes:tag-options") as ListView
            check(list.count == 2 && list.isItemChecked(0) && list.isItemChecked(1))
            check((required("memes:new-tag-name") as EditText).text.isEmpty())
            positive(dialog("memes")).performClick()
        }
        await("beichen_tag_picker_closed") { find("memes:tag-options") == null }
        onMain {
            check(descendants(dialog("memes")).filterIsInstance<EditText>().single().text.toString() == "Synthetic maintained name") {
                "chat_media_fixture.name_not_preserved_after_tag_dialog"
            }
            check((required("memes:preview-image") as ImageView).drawable != null)
        }
        capture("beichen-empty-category-continued")
        onMain { positive(dialog("memes")).performClick() }
        check(source.imports.size == 1 && source.imports.single().optString("category_id") == "synthetic-category")
        check(source.imports.single().getString("name") == "Synthetic maintained name")
        check(source.imports.single().getJSONArray("tags").toString() == JSONArray(listOf("synthetic-old-tag", "synthetic-created-tag")).toString())
        check(source.manages.map { it.getString("operation") } == listOf("category.create", "tag.create"))
        record("beichen_empty_category_native_continuation", JSONObject().put("import_enabled", true)
            .put("created_category", true).put("picker_requests", intentCount()).put("explicit_saves", source.imports.size)
            .put("actual_page", page.javaClass.name).put("backend", "synthetic constructor callbacks"))
        record("beichen_inline_tag_creation", JSONObject().put("existing_tag_preserved", true)
            .put("created_id_read_back_and_selected", true).put("original_name_and_png_preserved", true)
            .put("import_received_existing_and_new_tag_ids", true).put("native_choice_control", ListView::class.java.name))

        stage = "beichen_existing_category_cancel_error_background_scope"
        var baseline = intentCount()
        click("memes:import")
        check(intentCount() == baseline + 1)
        onMain { picker.result(Activity.RESULT_CANCELED, null) }
        check(find("memes:edit-category") == null && source.imports.size == 1)
        click("memes:import")
        onMain { picker.result(Activity.RESULT_OK, Intent()) }
        await("beichen_picker_error") { required("memes:import").isEnabled }
        check(find("memes:edit-category") == null && source.imports.size == 1)
        click("memes:import")
        onMain { page.setForeground(false); picker.result(Activity.RESULT_OK, Intent().setData(selectedUri)) }
        await("beichen_background_result_delivered") { required("memes:import").isEnabled }
        check(find("memes:edit-category") == null && source.imports.size == 1)
        onMain { page.setForeground(true) }
        await("beichen_resume_editor") { find("memes:edit-category") != null }
        check(source.imports.size == 1)
        onMain { page.handleBack() }
        baseline = intentCount()
        click("memes:import")
        check(intentCount() == baseline + 1)
        onMain {
            scope = "synthetic-beichen-replaced"; page.project(scope); picker.refresh()
            picker.result(Activity.RESULT_OK, Intent().setData(selectedUri))
        }
        check(find("memes:edit-category") == null && source.imports.size == 1)
        record("beichen_import_cancel_error_background_scope", JSONObject().put("existing_category_direct_picker", true)
            .put("cancel_no_import", true).put("invalid_result_no_import", true)
            .put("background_no_editor_or_import", true).put("same_scope_resume_editor_only", true)
            .put("stale_scope_no_import", true).put("picker_result", "native MobileMemeLibrary with synthetic result"))
        onMain { page.release(); picker.release(); nativePicker = null; host.removeAllViews(); cleanups.clear() }

        stage = "beichen_taxonomy_cancel_and_failure"
        val failedSource = SyntheticLibrary(true, png).apply { failManage = true }
        var selectedCount = 0
        val failedPage = onMain {
            MemeLibraryPage(activity, UiDisplayProfile.resolve(100), failedSource::invoke, failedSource::importMeme,
                { selectedCount++ }, { _, _, _, reply -> reply(null, "synthetic.unused") },
                { _, _, reply -> reply(null, "synthetic.unused") }, { _, _, _, _, reply -> reply(null, "synthetic.unused") },
                { "synthetic-failure" }).also {
                host.addView(it); cleanups.add(it::release); it.setForeground(true); it.project("synthetic-failure")
            }
        }
        settle(failedPage, "beichen_failure_ready")
        click("memes:import")
        onMain { failedPage.handleBack() }
        check(selectedCount == 0 && failedSource.imports.isEmpty())
        click("memes:import")
        onMain {
            val root = dialog("memes")
            descendants(root).filterIsInstance<EditText>().single().setText("Synthetic rejected category")
            positive(root).performClick()
        }
        check(selectedCount == 0 && failedSource.imports.isEmpty())
        record("beichen_taxonomy_cancel_failure_no_import", JSONObject().put("cancelled", true).put("backend_error", true))
        onMain { cleanupViews(); host.removeAllViews() }
        verifyMemeDeferredScopeCallback(activity)
        verifyTagFailureBoundaries(activity)
    }

    private fun verifyMemeDeferredScopeCallback(activity: MainActivity) {
        stage = "beichen_page_stale_callback_guard"
        val source = SyntheticLibrary(true, png).apply {
            categories.put(JSONObject().put("id", "synthetic-category").put("name", "Synthetic category").put("enabled", true))
        }
        var scope: String? = "synthetic-deferred-a"
        var reply: ((MobileMemeLibrary.Selected?, String?) -> Unit)? = null
        val page = onMain {
            MemeLibraryPage(activity, UiDisplayProfile.resolve(100), source::invoke, source::importMeme,
                { callback -> reply = callback }, { _, _, _, _ -> error("chat_media_fixture.stale_preview_requested") },
                { _, _, _ -> error("chat_media_fixture.stale_selected_preview_requested") },
                { _, _, _, _, _ -> error("chat_media_fixture.unexpected_thumbnail") }, { scope }).also {
                host.addView(it); cleanups.add(it::release); it.setForeground(true); it.project(scope)
            }
        }
        settle(page, "beichen_deferred_source_ready")
        click("memes:import")
        check(reply != null)
        onMain {
            scope = "synthetic-deferred-b"; page.project(scope)
            reply!!(MobileMemeLibrary.Selected(png, "image/png", "Synthetic deferred"), null)
        }
        check(find("memes:edit-category") == null && source.imports.isEmpty())
        record("beichen_page_stale_constructor_callback", JSONObject().put("late_callback_delivered", true)
            .put("editor_and_import_suppressed", true).put("source", "explicit deferred constructor callback, not MobileMemeLibrary's own guard"))
        onMain { cleanupViews(); host.removeAllViews() }
    }

    private fun verifyTagFailureBoundaries(activity: MainActivity) {
        stage = "beichen_inline_tag_duplicate_readback_failure"
        val source = SyntheticLibrary(true, png).apply {
            categories.put(JSONObject().put("id", "synthetic-category").put("name", "Synthetic category").put("enabled", true))
            duplicateNextTag = true
        }
        val picker = MobileMemeLibrary(activity, 1953) { "synthetic-tags" }.also { nativePicker = it }
        val page = onMain {
            MemeLibraryPage(activity, UiDisplayProfile.resolve(100), source::invoke, source::importMeme,
                picker::select, picker::decode, picker::decodeSelected, picker::decodeThumbnail, { "synthetic-tags" }).also {
                host.addView(it); cleanups.add(it::release); it.setForeground(true); it.project("synthetic-tags")
            }
        }
        settle(page, "beichen_tag_failure_ready")
        click("memes:import")
        onMain { picker.result(Activity.RESULT_OK, Intent().setData(selectedUri)) }
        await("beichen_tag_failure_preview") { (find("memes:preview-image") as? ImageView)?.drawable != null }
        click("memes:edit-tags")
        onMain { (required("memes:new-tag-name") as EditText).setText("Synthetic old meaning") }
        click("memes:tag-create-inline")
        check(source.manages.size == 1 && source.tags.length() == 1 && source.imports.isEmpty())
        check(onMain { required("memes:tag-create-inline").isEnabled })
        source.failNextTagReadback = true
        onMain { (required("memes:new-tag-name") as EditText).setText("Synthetic accepted uncertain readback") }
        click("memes:tag-create-inline")
        check(source.manages.size == 2 && source.tags.length() == 2 && source.imports.isEmpty())
        onMain {
            check(!required("memes:tag-create-inline").isEnabled)
            check(!positive(dialog("memes")).isEnabled)
            check(!required("memes:tag-options").isEnabled)
        }
        waitForIdleSync()
        check(source.manages.size == 2) { "chat_media_fixture.tag_write_blind_retry" }
        capture("beichen-tag-readback-uncertain")
        record("beichen_tag_duplicate_and_unknown_readback", JSONObject().put("known_duplicate_no_automatic_retry", true)
            .put("accepted_write_failed_readback_blocks_retry", true).put("tag_writes_requested", 2)
            .put("imports", 0).put("backend", "explicit in-memory duplicate and accepted-write/readback-failure responses"))
        onMain { cleanupViews(); picker.release(); nativePicker = null; host.removeAllViews() }
    }

    private fun verifyHumanImport(activity: MainActivity) {
        stage = "human_picker_return_preserves_tags"
        val source = SyntheticLibrary(false, png)
        var scope: String? = "synthetic-human"
        val picker = MobileMemeLibrary(activity, 1952) { scope }.also { nativePicker = it }
        val page = onMain {
            FrameworkStickerLibraryPage(activity, UiDisplayProfile.resolve(100), source::invoke, source::importSticker,
                picker::select, picker::decode, picker::decodeSelected, picker::decodeThumbnail, { scope }).also {
                host.addView(it); cleanups.add(it::release); it.setForeground(true); it.project(scope)
            }
        }
        settle(page, "human_ready")
        click("stickers:import")
        onMain {
            (required("stickers:tags-input") as EditText).setText("Synthetic meaning one\nSynthetic meaning two\nSynthetic meaning one")
            check(!required("stickers:save").isEnabled)
        }
        val before = intentCount()
        click("stickers:choose-image")
        check(intentCount() == before + 1)
        onMain { picker.result(Activity.RESULT_CANCELED, null) }
        check(onMain { (required("stickers:tags-input") as EditText).text.toString().contains("meaning two") })
        check(!onMain { required("stickers:save").isEnabled } && source.imports.isEmpty())
        click("stickers:choose-image")
        onMain { picker.result(Activity.RESULT_OK, Intent()) }
        await("human_selection_error") { required("stickers:choose-image").isEnabled }
        check(source.imports.isEmpty() && !onMain { required("stickers:save").isEnabled })
        click("stickers:choose-image")
        onMain { page.setForeground(false); picker.result(Activity.RESULT_OK, Intent().setData(selectedUri)) }
        await("human_background_result") { required("stickers:save").isEnabled }
        check(source.imports.isEmpty())
        onMain {
            check((required("stickers:tags-input") as EditText).text.toString().contains("meaning two"))
            page.setForeground(true)
        }
        await("human_native_decode") { (find("stickers:preview-image") as? ImageView)?.drawable != null }
        capture("human-picker-return-tags")
        click("stickers:save")
        check(source.imports.size == 1)
        check(source.imports.single().getJSONArray("tags").toString() == JSONArray(listOf("Synthetic meaning one", "Synthetic meaning two")).toString())
        record("human_import_choose_return_save", JSONObject().put("actual_page", page.javaClass.name)
            .put("cancel_and_error_preserve_tags", true).put("background_picker_return_preserves_editor", true)
            .put("native_png_decode", true).put("explicit_saves", 1).put("deduplicated_meaning_tags", true))
        onMain { cleanupViews(); picker.release(); nativePicker = null; host.removeAllViews() }

        stage = "human_read_only_guard"
        val readOnly = SyntheticLibrary(false, png).apply { state = "write_authorization_required"; existingSticker = true }
        val readOnlyPicker = MobileMemeLibrary(activity, 1954) { "synthetic-read-only" }.also { nativePicker = it }
        val locked = onMain {
            FrameworkStickerLibraryPage(activity, UiDisplayProfile.resolve(100), readOnly::invoke, readOnly::importSticker,
                { error("chat_media_fixture.read_only_opened_picker") }, readOnlyPicker::decode, readOnlyPicker::decodeSelected,
                readOnlyPicker::decodeThumbnail, { "synthetic-read-only" }).also {
                host.addView(it); cleanups.add(it::release); it.setForeground(true); it.project("synthetic-read-only")
            }
        }
        settle(locked, "human_read_only_ready")
        check(!onMain { required("stickers:import").isEnabled })
        check(!onMain { required("stickers:delete:synthetic-sticker").isEnabled })
        click("stickers:item:synthetic-sticker")
        check(!onMain { required("stickers:tags-input").isEnabled })
        check(!onMain { required("stickers:save").isEnabled })
        check(readOnly.imports.isEmpty() && readOnly.manages.isEmpty())
        record("human_read_only_native_controls", JSONObject().put("import_disabled", true)
            .put("delete_disabled", true).put("editor_read_only", true).put("writes", 0))
        onMain { cleanupViews(); readOnlyPicker.release(); nativePicker = null; host.removeAllViews() }
    }

    private fun verifyMedia(activity: MainActivity) {
        stage = "shared_native_media_order_and_details"
        onMain { installHost(activity, widthDp = 320) }
        var scope: String? = "synthetic-media"
        var visible = true
        var fileReads = 0
        var fileSaves = 0
        var audioReads = 0
        var audioSaves = 0
        val wav = makeWav()
        val items = listOf(
            ChatMediaItem(ChatMediaDescriptor("file-c", "Synthetic third.txt", "text/plain", 12),
                { reply -> fileReads++; reply(Result.success(ChatMediaPayload("text/plain", bytes = "synthetic".toByteArray()))) }),
            ChatMediaItem(ChatMediaDescriptor("audio-b", "Synthetic second.wav", "audio/wav", wav.size.toLong()),
                { reply -> audioReads++; reply(Result.success(ChatMediaPayload("audio/wav", bytes = wav))) }, { audioSaves++ }),
            ChatMediaItem(ChatMediaDescriptor("image-b", "Synthetic second.png", "image/png", png.size.toLong()),
                { reply -> reply(Result.success(ChatMediaPayload("image/png", bytes = png))) }),
            ChatMediaItem(ChatMediaDescriptor("file-a", "Synthetic first.pdf", "application/pdf", 13),
                { reply -> fileReads++; reply(Result.success(ChatMediaPayload("application/pdf", bytes = byteArrayOf(1, 2)))) }, { fileSaves++ }),
            ChatMediaItem(ChatMediaDescriptor("image-a", "Synthetic first.png", "image/png", png.size.toLong()),
                { reply -> reply(Result.success(ChatMediaPayload("image/png", bytes = png))) }),
            ChatMediaItem(ChatMediaDescriptor("audio-a", "Synthetic first.wav", "audio/wav", wav.size.toLong()),
                { reply -> audioReads++; reply(Result.success(ChatMediaPayload("audio/wav", bytes = wav))) }, { audioSaves++ })
        )
        val media = onMain {
            ChatMediaContentView(activity, UiDisplayProfile.resolve(100), items, { scope }, { visible }).also {
                host.addView(it); cleanups.add(it::release)
            }
        }
        settle(media, "media_native_mixed_layout")
        val expected = listOf("image-b", "image-a", "audio-b", "audio-a", "file-c", "file-a")
        val actual = onMain { descendants(media).mapNotNull { view ->
            view.tag?.toString()?.takeIf { it.startsWith("chat:media-image:") || it.startsWith("chat:media-file:") }
                ?.substringAfterLast(':')
        } }
        check(actual == expected) { "chat_media_fixture.mixed_order_changed:$actual" }
        onMain { assertQuietChatSurface(media) }
        check(fileReads == 0 && fileSaves == 0 && audioReads == 0 && audioSaves == 0)
        record("shared_media_native_stable_order", JSONObject().put("actual", JSONArray(actual)).put("native_class", media.javaClass.name)
            .put("source_order_preserved_within_type", true).put("chat_save_controls", 0).put("generic_attachment_labels", 0))

        click("chat:media-image:image-b")
        await("media_image_modal_pixels") {
            mediaDetails(media)?.let { dialog -> detailImage(dialog).drawable != null && detailImage(dialog).isShown } == true
        }
        val imageDialog = onMain { mediaDetails(media)!! }
        settle(onMain { imageDialog.window!!.decorView }, "media_image_modal_native_frame")
        capture("chat-image-expanded")
        onMain { closeMediaDetails(media) }
        check(mediaDetails(media) == null)
        record("shared_media_image_expansion", JSONObject().put("actual_dialog", imageDialog.javaClass.name)
            .put("decoded_android_image", true).put("explicit_save_only", true))

        onMain { required("chat:media-file:file-a").requestRectangleOnScreen(Rect(0, 0, 1, 1), true) }
        click("chat:media-file:file-a")
        await("ordinary_file_details") { mediaDetails(media)?.isShowing == true }
        check(fileReads == 0 && fileSaves == 0)
        click("chat:media-save")
        check(fileReads == 0 && fileSaves == 1)
        check(mediaDetails(media) == null && find("chat:media-save") == null)
        record("ordinary_file_explicit_save_contract", JSONObject().put("reads_after_open_and_save", fileReads)
            .put("saves_before_explicit_action", 0).put("saves_after_explicit_action", fileSaves))

        stage = "shared_native_wav_playback_and_release"
        onMain { required("chat:media-file:audio-a").requestRectangleOnScreen(Rect(0, 0, 1, 1), true) }
        click("chat:media-file:audio-a")
        await("wav_native_prepared") { find("chat:media-play")?.isEnabled == true && mediaDetails(media)?.let { nativePlayer(it) != null } == true }
        val audioDialog = onMain { mediaDetails(media)!! }
        val player = onMain { nativePlayer(audioDialog)!! }
        onMain {
            check(dialogField(audioDialog, "playerPrepared") == true && dialogField(audioDialog, "preparing") == false)
            check((dialogField(audioDialog, "seek") as android.widget.SeekBar).isEnabled)
            check(!player.isPlaying) { "chat_media_fixture.audio_started_without_explicit_action" }
        }
        val temporary = onMain { dialogField(audioDialog, "audioCache") as File? }
        check(temporary?.isFile == true && audioReads == 1 && audioSaves == 0)
        click("chat:media-play")
        await("wav_native_is_playing_and_advancing") { player.isPlaying && player.currentPosition > 0 }
        val position = onMain { player.currentPosition }
        check(onMain { required("chat:media-play").contentDescription.toString() == "暂停音频" })
        capture("chat-audio-playing")
        onMain { closeMediaDetails(media) }
        onMain {
            check(nativePlayer(audioDialog) == null && dialogField(audioDialog, "audioCache") == null)
            check(dialogField(audioDialog, "playerPrepared") == false && dialogField(audioDialog, "preparing") == false)
            check(!(dialogField(audioDialog, "seek") as android.widget.SeekBar).isEnabled)
            check(runCatching { player.isPlaying }.isFailure) { "chat_media_fixture.closed_player_not_released" }
        }
        check(!temporary!!.exists() && audioSaves == 0)
        record("native_wav_playback_and_release", JSONObject().put("native_player_class", player.javaClass.name)
            .put("generated_format", "RIFF/WAVE PCM16 mono 16000 Hz, two seconds")
            .put("position_ms_while_playing", position).put("released_on_close", true)
            .put("prepared_before_queries", true).put("explicit_action_before_playback", true).put("prepared_state_cleared_on_close", true)
            .put("temporary_audio_deleted", true).put("audio_save_callbacks", audioSaves))

        stage = "shared_native_decode_failure_fallback"
        onMain { cleanupViews(); host.removeAllViews() }
        val broken = onMain {
            ChatMediaContentView(activity, UiDisplayProfile.resolve(100), listOf(
                ChatMediaItem(ChatMediaDescriptor("broken", "Synthetic corrupt.png", "image/png", 4),
                    { reply -> reply(Result.success(ChatMediaPayload("image/png", bytes = byteArrayOf(1, 2, 3, 4)))) })
            ), { scope }, { visible }).also { host.addView(it); cleanups.add(it::release) }
        }
        await("bad_image_falls_back_to_native_file") { find("chat:media-file:broken") != null }
        settle(broken, "media_decode_failure_native_fallback")
        check(find("chat:media-image:broken") == null)
        record("shared_media_decode_failure_fallback", JSONObject().put("actual_file_card", required("chat:media-file:broken").javaClass.name))
        onMain { cleanupViews(); host.removeAllViews() }
        verifyLateMediaCallbacks(activity)
        verifyMediaReattachment(activity)
        verifyExpiredMedia(activity)
        verifyMediaGeometry(activity)
    }

    private fun verifyAttachmentPortPartialHandoff() {
        stage = "native_attachment_port_partial_handoff"
        check(Looper.myLooper() != Looper.getMainLooper())
        val filesRoot = targetContext.filesDir.canonicalFile
        val fixture = File(filesRoot, "chat-media-port-${UUID.randomUUID()}").canonicalFile
        check(fixture.parentFile == filesRoot && fixture.mkdir())
        val workspace = File(fixture, "workspace").canonicalFile
        val documents = File(workspace, "documents")
        val uploads = File(documents, "uploads")
        val ownedFiles = linkedSetOf<File>()
        val cleanupLock = Any()
        fun track(file: File) = synchronized(cleanupLock) {
            check(file.absoluteFile == file.canonicalFile && file.parentFile.canonicalFile == uploads.canonicalFile)
            ownedFiles.add(file)
        }
        val cleanupFixture: () -> Unit = {
            synchronized(cleanupLock) {
                for (file in ownedFiles) {
                    check(file.absoluteFile == file.canonicalFile && file.parentFile.canonicalFile == uploads.canonicalFile)
                    if (file.exists()) check(file.delete()) { "chat_media_fixture.port_source_cleanup_failed" }
                }
                for (directory in listOf(uploads, documents, workspace, fixture)) {
                    check(directory.canonicalFile.toPath().startsWith(fixture.toPath()))
                    if (directory.exists()) check(directory.isDirectory && directory.delete()) {
                        "chat_media_fixture.port_fixture_directory_not_empty"
                    }
                }
            }
        }
        onMain { cleanups.add(cleanupFixture) }
        val proof = JSONObject()
        try {
            check(workspace.mkdir())
            val isolatedContext = object : ContextWrapper(targetContext) {
                override fun getApplicationContext(): Context = this
                override fun getFilesDir(): File = fixture
            }
            val scope = MobileUserAttachmentPort.Scope("synthetic-port-auth", "synthetic-port-session", 7)
            val drafts = linkedMapOf<String, String>()
            val handoffs = linkedMapOf<String, String>()
            val released = mutableListOf<String>()
            var bindIndex = 0
            var bindCalls = 0
            var idempotentBinds = 0
            var failSecondBind = false
            var faultCount = 0
            val fault = "mobile.attachments.synthetic_second_bind_fault"
            // This callback is deliberately in-memory; it is not the native payload ledger or admission.
            val cache: (JSONObject, String, Long) -> JSONObject = { command, auth, generation ->
                check(Looper.myLooper() != Looper.getMainLooper())
                check(auth == scope.authSessionId && generation == scope.generation)
                when (command.getString("action")) {
                    "reserve" -> {
                        val path = command.getString("path")
                        val lease = command.getString("lease")
                        check(path.matches(Regex("uploads/[0-9a-f]{32}\\.png")))
                        check(lease == "draft:${path.substringAfter('/').substringBefore('.')}")
                        check(command.getString("scope") == "local:${scope.sessionId}" && !drafts.containsKey(lease))
                        drafts[lease] = path
                    }
                    "commit" -> check(drafts[command.getString("lease")] == command.getString("path"))
                    "bind" -> {
                        bindIndex++; bindCalls++
                        if (failSecondBind && bindIndex == 2) { faultCount++; throw IllegalStateException(fault) }
                        val path = command.getString("path")
                        val draft = command.getString("lease")
                        val handoff = command.getString("next_lease")
                        check(draft.startsWith("draft:") && handoff == "handoff:${draft.substringAfter(':')}")
                        check(command.getString("scope") == "local:${scope.sessionId}")
                        if (handoffs[handoff] == path) idempotentBinds++
                        else {
                            check(drafts[draft] == path)
                            handoffs[handoff] = path; drafts.remove(draft)
                        }
                    }
                    "release" -> {
                        val lease = command.getString("lease")
                        released.add(lease); drafts.remove(lease); handoffs.remove(lease)
                    }
                    else -> error("chat_media_fixture.unexpected_port_cache_action")
                }
                JSONObject().put("ok", true)
            }
            val port = MobileUserAttachmentPort(isolatedContext, { true }, cache)
            onMain { port.bind(workspace, scope) }
            fun register(digit: Char, meaning: String): MobileUserAttachmentPort.Prepared {
                val descriptor = JSONObject().put("id", "st_${digit.toString().repeat(32)}").put("tags", JSONArray(listOf(meaning)))
                val result = JSONObject(port.registerSticker(png, "image/png", descriptor.toString(), scope.sessionId, scope.authSessionId, scope.generation))
                check(result.getBoolean("ok")) { "chat_media_fixture.port_sticker_register_failed" }
                val token = result.getJSONObject("data").getString("token")
                return port.snapshot().single { it.token == token }.also { track(it.file) }
            }
            fun consume(items: List<MobileUserAttachmentPort.Prepared>): JSONObject = JSONObject(port.consumeAttachmentsJson(
                JSONArray(items.map { it.token }).toString(), scope.sessionId, scope.authSessionId, scope.generation))
            try {
                val pair = listOf(register('1', "Synthetic first port sticker"), register('2', "Synthetic second port sticker"))
                check(pair.map { it.token }.distinct().size == 2)
                failSecondBind = true; bindIndex = 0
                val failed = consume(pair)
                check(!failed.getBoolean("ok") && failed.getString("error_code") == fault)
                check(port.snapshot().map { it.token }.toSet() == pair.map { it.token }.toSet()) {
                    "chat_media_fixture.partial_bind_lost_ready_handle"
                }
                check(pair.all { it.file.isFile && it.file.readBytes().contentEquals(png) })
                check(handoffs.containsKey("handoff:${pair[0].token}") && drafts.containsKey("draft:${pair[1].token}"))
                failSecondBind = false; bindIndex = 0
                val retried = consume(pair)
                check(retried.getBoolean("ok") && port.snapshot().isEmpty() && idempotentBinds == 1)
                val attachments = retried.getJSONArray("attachments")
                check(attachments.length() == 2 && pair.indices.all { index ->
                    attachments.getJSONObject(index).getString("attachment_id") == "att_${pair[index].token}"
                })
                val releasesAfterConsume = released.size
                onMain { pair.forEach { port.remove(it.token) } }
                port.flushRetiredPayloads()
                check(released.size == releasesAfterConsume && pair.all { it.file.isFile })

                val removable = listOf(register('3', "Synthetic removable first"), register('4', "Synthetic removable second"))
                failSecondBind = true; bindIndex = 0
                val removableFailure = consume(removable)
                check(!removableFailure.getBoolean("ok") && removableFailure.getString("error_code") == fault)
                check(port.snapshot().map { it.token }.toSet() == removable.map { it.token }.toSet())
                onMain { port.remove(removable[0].token) }
                port.flushRetiredPayloads()
                check(released.takeLast(2) == listOf("draft:${removable[0].token}", "handoff:${removable[0].token}"))
                check(!removable[0].file.exists() && removable[1].file.isFile && port.snapshot().single().token == removable[1].token)
                check(!drafts.containsKey("draft:${removable[0].token}") && !handoffs.containsKey("handoff:${removable[0].token}"))
                onMain { port.remove(removable[1].token) }
                port.flushRetiredPayloads()
                check(released.takeLast(2) == listOf("draft:${removable[1].token}", "handoff:${removable[1].token}"))
                check(port.snapshot().isEmpty() && !removable[1].file.exists() && faultCount == 2)
                proof.put("port_class", port.javaClass.name).put("fixture_root", fixture.relativeTo(filesRoot).invariantSeparatorsPath)
                    .put("failed_batch_ready_handles", 2).put("failed_batch_source_bytes_preserved", true)
                    .put("retry_ok_ready_empty", true).put("synthetic_cache_idempotent_handoff_binds", idempotentBinds)
                    .put("synthetic_cache_bind_calls", bindCalls).put("injected_fault", fault)
                    .put("consumed_token_remove_has_no_effect", true).put("failed_ready_remove_flushes_draft_and_handoff", true)
                    .put("admission_or_model_calls", 0).put("boundary", "Real Android port and files with an explicit in-memory cache callback; not native-ledger or admission end-to-end evidence")
            } finally {
                onMain {
                    port.snapshot().forEach { item -> track(item.file); port.remove(item.token) }
                    port.bind(null, null)
                }
                port.flushRetiredPayloads()
            }
        } finally {
            cleanupFixture()
            onMain { cleanups.remove(cleanupFixture) }
        }
        check(!fixture.exists())
        record("native_attachment_port_partial_handoff", proof.put("known_source_and_empty_directory_cleanup", true))
    }

    private fun verifyExpiredMedia(activity: MainActivity) {
        stage = "shared_media_expired_availability_and_read"
        val expiredMessage = "附件已过期或已清理"
        var fileReads = 0
        var fileSaves = 0
        var fileAvailability = 0
        val file = onMain {
            ChatMediaContentView(activity, UiDisplayProfile.resolve(100), listOf(
                ChatMediaItem(ChatMediaDescriptor("expired-file", "Synthetic expired document.pdf", "application/pdf", 200),
                    read = { reply -> fileReads++; reply(Result.success(ChatMediaPayload("application/pdf", bytes = byteArrayOf(1)))) },
                    save = { fileSaves++ }, availability = { reply -> fileAvailability++; reply(Result.success(false)) })
            ), { "synthetic-expired-file" }, { true }).also { host.addView(it); cleanups.add(it::release) }
        }
        settle(file, "expired_file_native_card")
        check(fileAvailability == 0 && fileReads == 0 && fileSaves == 0)
        click("chat:media-file:expired-file")
        await("expired_file_exact_native_message") { (find("chat:media-state") as? TextView)?.text?.toString() == expiredMessage }
        val fileDialog = onMain { mediaDetails(file)!! }
        settle(onMain { fileDialog.window!!.decorView }, "expired_file_native_details")
        onMain { check(!required("chat:media-save").isEnabled) }
        check(fileAvailability == 1 && fileReads == 0 && fileSaves == 0)
        capture("media-expired-file")
        onMain { closeMediaDetails(file) }
        record("shared_media_expired_file_availability", JSONObject().put("native_dialog", fileDialog.javaClass.name)
            .put("exact_message", expiredMessage).put("availability_calls", fileAvailability)
            .put("read_callbacks", fileReads).put("save_callbacks", fileSaves).put("save_disabled", true))
        onMain { cleanupViews(); host.removeAllViews() }

        var imageReads = 0
        var imageSaves = 0
        val image = onMain {
            ChatMediaContentView(activity, UiDisplayProfile.resolve(100), listOf(
                ChatMediaItem(ChatMediaDescriptor("expired-image", "Synthetic expired image.png", "image/png", png.size.toLong()),
                    read = { reply -> imageReads++; reply(Result.failure(ChatMediaExpiredException())) }, save = { imageSaves++ })
            ), { "synthetic-expired-image" }, { true }).also { host.addView(it); cleanups.add(it::release) }
        }
        await("expired_image_native_file_fallback") { find("chat:media-file:expired-image") != null }
        settle(image, "expired_image_fallback_native_frame")
        check(imageReads == 1 && imageSaves == 0)
        click("chat:media-file:expired-image")
        await("expired_image_exact_native_message") { (find("chat:media-state") as? TextView)?.text?.toString() == expiredMessage }
        val imageDialog = onMain { mediaDetails(image)!! }
        settle(onMain { imageDialog.window!!.decorView }, "expired_image_native_details")
        drainMediaDecoder()
        onMain {
            check(!required("chat:media-save").isEnabled)
            check(detailImage(imageDialog).drawable == null)
            check(descendants(imageDialog.window!!.decorView).filterIsInstance<TextView>().none {
                it.text.toString() == "此图片格式无法预览" || it.text.toString() == "暂时无法预览原始文件"
            })
        }
        check(imageReads == 2 && imageSaves == 0) { "chat_media_fixture.expired_image_automatically_retried_or_saved" }
        record("shared_media_expired_image_read", JSONObject().put("exact_message", expiredMessage)
            .put("automatic_preview_reads", 1).put("explicit_detail_reads", 1).put("total_read_callbacks", imageReads)
            .put("automatic_retries", 0).put("save_callbacks", imageSaves).put("save_disabled", true)
            .put("expired_not_reported_as_unsupported", true))
        onMain { closeMediaDetails(image); cleanupViews(); host.removeAllViews() }

        stage = "shared_media_late_availability_scope_guard"
        var scope: String? = "synthetic-availability-a"
        var lateReads = 0
        var lateSaves = 0
        val availabilityReplies = mutableListOf<(Result<Boolean>) -> Unit>()
        val late = onMain {
            ChatMediaContentView(activity, UiDisplayProfile.resolve(100), listOf(
                ChatMediaItem(ChatMediaDescriptor("late-availability", "Synthetic deferred availability.png", "image/png", png.size.toLong(), automaticImage = false),
                    read = { reply -> lateReads++; reply(Result.success(ChatMediaPayload("image/png", bytes = png))) },
                    save = { lateSaves++ }, availability = { reply -> availabilityReplies.add(reply) })
            ), { scope }, { true }).also { host.addView(it); cleanups.add(it::release) }
        }
        settle(late, "deferred_availability_native_card")
        click("chat:media-file:late-availability")
        await("old_scope_availability_pending") { availabilityReplies.size == 1 }
        val oldDialog = onMain { mediaDetails(late)!! }
        val oldReply = onMain { availabilityReplies.single() }
        onMain { scope = "synthetic-availability-b"; late.syncVisibility() }
        check(!onMain { oldDialog.isShowing } && mediaDetails(late) == null)
        click("chat:media-file:late-availability")
        await("new_scope_availability_pending") { availabilityReplies.size == 2 }
        val newDialog = onMain { mediaDetails(late)!! }
        onMain { oldReply(Result.success(true)) }
        drainMediaDecoder()
        onMain {
            check(!oldDialog.isShowing && mediaDetails(late) === newDialog)
            check(!required("chat:media-save").isEnabled)
            check((required("chat:media-state") as TextView).text.toString() == "正在读取")
        }
        check(lateReads == 0 && lateSaves == 0)
        onMain { availabilityReplies.last()(Result.success(false)) }
        await("new_scope_expiry_uses_own_availability") { (find("chat:media-state") as? TextView)?.text?.toString() == expiredMessage }
        onMain { check(!required("chat:media-save").isEnabled) }
        check(availabilityReplies.size == 2 && lateReads == 0 && lateSaves == 0)
        record("shared_media_late_availability_scope_isolation", JSONObject().put("old_scope_late_true_ignored", true)
            .put("new_dialog_not_mutated_by_old_reply", true).put("new_scope_false_expired", true)
            .put("availability_calls", availabilityReplies.size).put("read_callbacks", lateReads).put("save_callbacks", lateSaves)
            .put("source", "Explicit synthetic availability callbacks; no automatic retrieval or business-owner mutation"))
        onMain { closeMediaDetails(late); cleanupViews(); host.removeAllViews() }
    }

    private fun verifyMediaReattachment(activity: MainActivity) {
        stage = "shared_media_cached_row_detach_reattach"
        val replies = mutableListOf<(Result<ChatMediaPayload>) -> Unit>()
        val media = onMain {
            ChatMediaContentView(activity, UiDisplayProfile.resolve(100), listOf(
                ChatMediaItem(ChatMediaDescriptor("reattach", "Synthetic cached row.png", "image/png", png.size.toLong()),
                    { reply -> replies.add(reply) })
            ), { "synthetic-fixed-reattach-scope" }, { true }).also { host.addView(it); cleanups.add(it::release) }
        }
        await("reattach_initial_read_started") { replies.isNotEmpty() }
        val image = onMain { descendants(media).filterIsInstance<ImageView>().single() }
        val oldReply = onMain { replies.single() }
        onMain {
            host.removeView(media)
            check(!media.isAttachedToWindow && image.drawable == null)
            oldReply(Result.success(ChatMediaPayload("image/png", bytes = png)))
            host.addView(media)
        }
        await("reattach_same_instance_new_read") { replies.size >= 2 }
        drainMediaDecoder()
        onMain {
            check(image.drawable == null) { "chat_media_fixture.detached_old_reply_rendered" }
            replies.last()(Result.success(ChatMediaPayload("image/png", bytes = png)))
        }
        await("reattach_native_png_decoded") { image.drawable != null }
        settle(media, "media_cached_row_first_native_reattach")
        val readsBeforeSecond = onMain { replies.size }
        onMain {
            host.removeView(media)
            check(!media.isAttachedToWindow && image.drawable == null)
            host.addView(media)
        }
        await("reattach_decoded_row_restarts_read") { replies.size > readsBeforeSecond }
        onMain { replies.last()(Result.success(ChatMediaPayload("image/png", bytes = png))) }
        await("reattach_repeated_native_png_decoded") { image.drawable != null }
        settle(media, "media_cached_row_repeated_native_reattach")
        capture("media-cached-row-reattached")
        val readsBeforeRelease = onMain { replies.size }
        onMain {
            media.release()
            check(image.drawable == null)
            host.removeView(media); host.addView(media)
            media.syncVisibility()
        }
        settle(media, "media_explicit_release_remains_terminal_after_reattach")
        drainMediaDecoder()
        onMain {
            check(replies.size == readsBeforeRelease && image.drawable == null) {
                "chat_media_fixture.explicit_release_restarted_media"
            }
        }
        record("shared_media_cached_row_reattachment", JSONObject().put("same_native_instance", true)
            .put("instance_identity", System.identityHashCode(media)).put("scope_unchanged", true)
            .put("detach_attach_cycles", 2).put("detached_late_callback_not_rendered", true)
            .put("png_decoded_after_each_reattach", true).put("source_reads_before_explicit_release", readsBeforeRelease)
            .put("explicit_release_terminal_after_reattach", true)
            .put("boundary", "Real native content cached-row reordering contract; not a ServerMemberUi transport/history fetch"))
        onMain { cleanupViews(); host.removeAllViews() }
    }

    private fun drainMediaDecoder() {
        // Flush View.post delivery first, then the real decoder worker and its posted completion.
        waitForIdleSync()
        val drained = CountDownLatch(1)
        val failure = AtomicReference<Throwable?>()
        ChatMediaDecoder.execute({ drained.countDown() }, { error -> failure.set(error); drained.countDown() })
        check(drained.await(8, TimeUnit.SECONDS)) { "chat_media_fixture.decoder_fence_timeout" }
        failure.get()?.let { throw it }
        waitForIdleSync()
    }

    private fun verifyLateMediaCallbacks(activity: MainActivity) {
        stage = "shared_media_stale_callbacks"
        var scope: String? = "synthetic-late-a"
        var visible = true
        val replies = mutableListOf<Pair<String?, (Result<ChatMediaPayload>) -> Unit>>()
        val media = onMain {
            ChatMediaContentView(activity, UiDisplayProfile.resolve(100), listOf(
                ChatMediaItem(ChatMediaDescriptor("late", "Synthetic deferred.png", "image/png", png.size.toLong()),
                    { reply -> replies.add(scope to reply) })
            ), { scope }, { visible }).also { host.addView(it); cleanups.add(it::release) }
        }
        await("late_image_source_started") { replies.any { it.first == "synthetic-late-a" } }
        val oldReply = onMain { replies.first { it.first == "synthetic-late-a" }.second }
        onMain { scope = "synthetic-late-b"; media.syncVisibility() }
        await("replacement_scope_source_started") { replies.any { it.first == "synthetic-late-b" } }
        onMain { oldReply(Result.success(ChatMediaPayload("image/png", bytes = png))) }
        settle(media, "old_scope_late_reply_ignored")
        onMain { check(descendants(media).filterIsInstance<ImageView>().all { it.drawable == null }) }
        val backgroundReply = onMain { replies.last().second }
        onMain { visible = false; media.syncVisibility(); backgroundReply(Result.success(ChatMediaPayload("image/png", bytes = png))) }
        waitForIdleSync()
        onMain { check(descendants(media).filterIsInstance<ImageView>().all { it.drawable == null }) }
        val count = onMain { replies.size }
        onMain { visible = true; media.syncVisibility() }
        await("resumed_source_started") { replies.size > count }
        onMain { media.release(); replies.last().second(Result.success(ChatMediaPayload("image/png", bytes = png))) }
        waitForIdleSync()
        onMain { check(descendants(media).filterIsInstance<ImageView>().all { it.drawable == null }); host.removeAllViews(); cleanups.clear() }

        var audioReply: ((Result<ChatMediaPayload>) -> Unit)? = null
        val audio = onMain {
            ChatMediaContentView(activity, UiDisplayProfile.resolve(100), listOf(
                ChatMediaItem(ChatMediaDescriptor("late-audio", "Synthetic deferred.wav", "audio/wav", 64044),
                    { reply -> audioReply = reply })
            ), { scope }, { visible }).also { host.addView(it); cleanups.add(it::release) }
        }
        settle(audio, "late_audio_native_file")
        click("chat:media-file:late-audio")
        await("late_audio_read_started") { audioReply != null }
        val dialog = onMain { mediaDetails(audio)!! }
        onMain { scope = null; audio.syncVisibility(); audioReply!!(Result.success(ChatMediaPayload("audio/wav", bytes = makeWav()))) }
        waitForIdleSync()
        onMain { check(!dialog.isShowing && nativePlayer(dialog) == null && dialogField(dialog, "audioCache") == null) }
        record("shared_media_scope_visibility_release_late_callbacks", JSONObject()
            .put("old_scope_image_not_rendered", true).put("hidden_image_not_rendered", true)
            .put("released_image_not_rendered", true).put("closed_scope_audio_no_player", true))
        onMain { cleanupViews(); host.removeAllViews() }
    }

    private fun verifyMediaGeometry(activity: MainActivity) {
        stage = "shared_media_display_geometry"
        val tallPng = makePng(64, 512)
        val cases = listOf(
            Triple("portrait-narrow", ActivityInfo.SCREEN_ORIENTATION_PORTRAIT, 100),
            Triple("portrait-large-font", ActivityInfo.SCREEN_ORIENTATION_PORTRAIT, 150),
            Triple("landscape-large-font", ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE, 150)
        )
        for ((name, orientation, percent) in cases) {
            onMain { activity.requestedOrientation = orientation }
            await("orientation_$name") {
                activity.resources.configuration.orientation == if (orientation == ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE)
                    Configuration.ORIENTATION_LANDSCAPE else Configuration.ORIENTATION_PORTRAIT
            }
            val context = onMain {
                ContextThemeWrapper(activity, android.R.style.Theme_Material_Light_NoActionBar).apply {
                    applyOverrideConfiguration(Configuration().apply { if (percent == 150) fontScale = 1.3f })
                }.also { installHost(activity, it, if (orientation == ActivityInfo.SCREEN_ORIENTATION_PORTRAIT) 320 else null) }
            }
            val items = listOf(
                ChatMediaItem(ChatMediaDescriptor("geometry-c", "Synthetic_long_third_document.pdf", "application/pdf", 300)),
                ChatMediaItem(ChatMediaDescriptor("geometry-compact", "Synthetic tall sticker.png", "image/png", tallPng.size.toLong(), compactImage = true),
                    { reply -> reply(Result.success(ChatMediaPayload("image/png", bytes = tallPng))) }),
                ChatMediaItem(ChatMediaDescriptor("geometry-a", "Synthetic_long_first_document.txt", "text/plain", 100)),
                ChatMediaItem(ChatMediaDescriptor("geometry-b", "Synthetic_long_second_document.zip", "application/zip", 200))
            )
            val media = onMain {
                ChatMediaContentView(context, UiDisplayProfile.resolve(percent), items, { "synthetic-geometry" }, { true }).also {
                    host.addView(it); cleanups.add(it::release)
                }
            }
            await("compact_native_pixels_$name") {
                (find("chat:media-image:geometry-compact") as? ViewGroup)?.let {
                    descendants(it).filterIsInstance<ImageView>().any { image -> image.drawable != null }
                } == true
            }
            settle(media, "media_geometry_$name")
            val geometry = onMain {
                val compact = required("chat:media-image:geometry-compact")
                val grid = required("chat:media-grid") as ViewGroup
                val cards = (0 until grid.childCount).map { grid.getChildAt(it) }
                check(cards.size == 3 && cards.map { it.top }.distinct().size == 1 && cards.map { it.bottom }.distinct().size == 1)
                check(cards.map { it.width }.distinct().size == 1 && cards.all { it.width > 0 && it.height > 0 })
                check(cards.zipWithNext().all { (left, right) -> left.right <= right.left })
                check(cards.first().left >= 0 && cards.last().right <= grid.width)
                for (card in cards) {
                    val shown = Rect()
                    check(card.getGlobalVisibleRect(shown) && shown.width() == card.width && shown.height() == card.height)
                }
                for (card in cards) for (text in descendants(card).filterIsInstance<TextView>()) {
                    check(text.width > 0 && text.height > 0 && text.left >= 0 && text.right <= card.width)
                    check(text.layout != null && text.layout.lineCount <= text.maxLines)
                }
                val decor = Rect().also { check(activity.window.decorView.getGlobalVisibleRect(it)) }
                val usable = Rect().also { activity.window.decorView.getWindowVisibleDisplayFrame(it) }
                check(usable.width() > 0 && usable.height() > 0 && compact.width * 2 < usable.width() && compact.height * 2 < usable.height()) {
                    "chat_media_fixture.compact_exceeds_half_visible_window:$name"
                }
                assertQuietChatSurface(media)
                JSONObject().put("display_case", name).put("profile_percent", percent)
                    .put("font_scale", context.resources.configuration.fontScale.toDouble())
                    .put("orientation", activity.resources.configuration.orientation)
                    .put("decor_visible_px", rectJson(decor)).put("system_bar_excluded_frame_px", rectJson(usable))
                    .put("metrics_width_px", context.resources.displayMetrics.widthPixels).put("metrics_height_px", context.resources.displayMetrics.heightPixels)
                    .put("compact_px", rectJson(Rect(compact.left, compact.top, compact.right, compact.bottom)))
                    .put("three_columns", JSONArray(cards.map { rectJson(Rect(it.left, it.top, it.right, it.bottom)) }))
                    .put("grid_native_class", grid.javaClass.name).put("chat_save_controls", 0)
            }
            capture("media-$name")
            record("shared_media_geometry", geometry)
        }
        onMain { cleanupViews(); host.removeAllViews() }
    }

    private fun assertQuietChatSurface(media: View) {
        check(descendants(media).none { it is WebView || it.tag == "chat:media-save" })
        check(descendants(media).filterIsInstance<TextView>().none {
            val value = it.text.toString().trim()
            value in setOf("附件", "保存", "另存为") || value.startsWith("附件 ") || value.startsWith("附件：")
        })
    }
    private fun mediaDetails(media: ChatMediaContentView): ChatMediaDetailsDialog? = onMain {
        media.javaClass.getDeclaredField("details").apply { isAccessible = true }.get(media) as? ChatMediaDetailsDialog
    }
    private fun dialogField(dialog: ChatMediaDetailsDialog, field: String): Any? =
        dialog.javaClass.getDeclaredField(field).apply { isAccessible = true }.get(dialog)
    private fun nativePlayer(dialog: ChatMediaDetailsDialog): MediaPlayer? = dialogField(dialog, "player") as? MediaPlayer
    private fun detailImage(dialog: ChatMediaDetailsDialog): ImageView = dialogField(dialog, "image") as ImageView
    private fun closeMediaDetails(media: ChatMediaContentView) {
        val dialog = mediaDetails(media) ?: error("chat_media_fixture.no_media_dialog")
        val close = descendants(dialog.window!!.decorView).filterIsInstance<ImageView>().single { it.contentDescription?.toString() == "关闭" }
        check(close.performClick())
        check(!dialog.isShowing)
    }
    private fun rectJson(rect: Rect) = JSONObject().put("left", rect.left).put("top", rect.top)
        .put("width", rect.width()).put("height", rect.height())

    private fun makeWav(): ByteArray {
        val samples = 32000
        val output = ByteArrayOutputStream(44 + samples * 2)
        fun text(value: String) { output.write(value.toByteArray(Charsets.US_ASCII)) }
        fun little(value: Int, bytes: Int) { repeat(bytes) { index -> output.write(value ushr (index * 8) and 255) } }
        text("RIFF"); little(36 + samples * 2, 4); text("WAVEfmt "); little(16, 4)
        little(1, 2); little(1, 2); little(16000, 4); little(32000, 4); little(2, 2); little(16, 2)
        text("data"); little(samples * 2, 4)
        repeat(samples) { index -> little((kotlin.math.sin(index * 2.0 * Math.PI * 330 / 16000) * 1000).toInt(), 2) }
        return output.toByteArray()
    }

    private fun createImageSource(bytes: ByteArray): Uri {
        val values = ContentValues().apply {
            put(MediaStore.Images.Media.DISPLAY_NAME, "yichen-synthetic-${UUID.randomUUID()}.png")
            put(MediaStore.Images.Media.MIME_TYPE, "image/png")
            put(MediaStore.Images.Media.RELATIVE_PATH, "Pictures/YichenSyntheticFixture")
            put(MediaStore.Images.Media.IS_PENDING, 1)
        }
        val resolver = targetContext.contentResolver
        val uri = resolver.insert(MediaStore.Images.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), values)
            ?: error("chat_media_fixture.synthetic_uri_create_failed")
        synchronized(sourceLock) { selectedUri = uri }
        resolver.openOutputStream(uri, "w")!!.use { it.write(bytes) }
        check(resolver.update(uri, ContentValues().apply { put(MediaStore.Images.Media.IS_PENDING, 0) }, null, null) == 1)
        synchronized(reportLock) { report.put("synthetic_content_uri", uri.toString()).put("synthetic_png_bytes", bytes.size) }
        return uri
    }

    private fun deleteOwnSource() {
        val uri = synchronized(sourceLock) { selectedUri.also { selectedUri = null } } ?: return
        check(targetContext.contentResolver.delete(uri, null, null) == 1) { "chat_media_fixture.synthetic_source_cleanup_failed" }
        synchronized(reportLock) { report.put("synthetic_content_uri_deleted", true) }
    }

    private fun ownedMediaSnapshot(): List<String> {
        val rows = mutableListOf<String>()
        targetContext.contentResolver.query(MediaStore.Files.getContentUri(MediaStore.VOLUME_EXTERNAL),
            arrayOf(MediaStore.Files.FileColumns._ID, MediaStore.Files.FileColumns.MIME_TYPE),
            "${MediaStore.MediaColumns.OWNER_PACKAGE_NAME} = ?", arrayOf(targetContext.packageName), null)?.use { cursor ->
            while (cursor.moveToNext()) rows.add("${cursor.getLong(0)}:${cursor.getString(1)}")
        } ?: error("chat_media_fixture.own_media_snapshot_unavailable")
        return rows.sorted()
    }

    private fun temporaryAudioInventory(): List<String> = targetContext.cacheDir.listFiles().orEmpty()
        .filter { it.name.startsWith("chat-audio-") }.map { "${it.name}:${it.length()}" }.sorted()

    private fun makePng(width: Int = 144, height: Int = 96): ByteArray {
        val image = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        return try {
            val canvas = Canvas(image)
            canvas.drawColor(Color.rgb(28, 164, 154))
            val paint = android.graphics.Paint().apply { color = Color.rgb(245, 194, 54) }
            canvas.drawRect(width / 8f, height / 6f, width * 7 / 8f, height * 5 / 6f, paint)
            ByteArrayOutputStream().also { check(image.compress(Bitmap.CompressFormat.PNG, 100, it)) }.toByteArray()
        } finally { image.recycle() }
    }

    private fun assertSelectIntent() {
        val intent = synchronized(selectedIntents) { selectedIntents.last() }
        check(intent.action == Intent.ACTION_OPEN_DOCUMENT && intent.type == "image/*")
        check(intent.hasCategory(Intent.CATEGORY_OPENABLE))
        check(!intent.getBooleanExtra(Intent.EXTRA_ALLOW_MULTIPLE, true))
        check(intent.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION != 0)
        check(intent.flags and Intent.FLAG_GRANT_WRITE_URI_PERMISSION == 0)
        check(intent.getStringArrayExtra(Intent.EXTRA_MIME_TYPES)?.toSet() ==
            setOf("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"))
    }

    private fun assertUnconfiguredOwner(activity: MainActivity, allowInitializing: Boolean = false): JSONObject {
        // Read-only assertions: never substitute an owner, inject a projection or invoke a business operation.
        val owner = activity.javaClass.getDeclaredField("owner").apply { isAccessible = true }.get(activity)
        fun field(name: String) = owner.javaClass.getDeclaredField(name).apply { isAccessible = true }.get(owner)
        val identity = field("identityState") as JSONObject
        val queues = field("requestQueues")!!
        val executors = synchronized(queues) {
            (queues.javaClass.getDeclaredField("executors").apply { isAccessible = true }.get(queues) as Map<*, *>)
                .values.map { it as java.util.concurrent.ThreadPoolExecutor }
        }
        val queued = executors.sumOf { it.queue.size }
        val active = executors.sumOf { it.activeCount }
        val idle = field("identityInitialized") == true && field("identityBusy") == false &&
            field("identityCheckPending") == false && field("outstandingCalls") == 0 && queued == 0 && active == 0
        val snapshot = JSONObject().put("authenticated", identity.optBoolean("authenticated"))
            .put("identity_state", identity.optString("state")).put("identity_initialized", field("identityInitialized"))
            .put("identity_busy", field("identityBusy")).put("identity_check_pending", field("identityCheckPending"))
            .put("identity_idle", idle).put("model_config_present", field("config") != null)
            .put("ready", field("ready")).put("execution_demand", field("executionDemand") != null)
            .put("active_run", field("activeRunId") != null).put("outstanding_calls", field("outstandingCalls"))
            .put("queued_calls", queued).put("active_queue_tasks", active)
            .put("bridge_initialized", field("bridge") != null).put("python_started", Python.isStarted())
        val alarmPending = field("automaticAlarmPending")
        check(!identity.optBoolean("authenticated") && field("config") == null && field("ready") == false &&
            field("executionDemand") == null && field("activeRunId") == null && field("busy") == false &&
            field("executionNeedsPoll") == false && field("workbenchBusy") == false &&
            field("workbenchObservationPending") == false && field("workbenchMaintenancePending") == null &&
            (alarmPending == null || alarmPending == false) && field("componentBusy") == false && field("componentTasksPending") == false) {
            "chat_media_fixture.unconfigured_model_free_install_required:$snapshot"
        }
        check(allowInitializing || idle) { "chat_media_fixture.owner_not_idle:$snapshot" }
        return snapshot
    }

    private fun permissionSnapshot(activity: Activity): List<Any> = listOf(
        activity.checkSelfPermission(android.Manifest.permission.READ_MEDIA_IMAGES),
        activity.checkSelfPermission(android.Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED),
        activity.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO),
        DeviceControlGrantState.read(activity),
        activity.contentResolver.persistedUriPermissions.map { Triple(it.uri.toString(), it.isReadPermission, it.isWritePermission) }.sortedBy { it.first }
    )

    private fun intentCount() = synchronized(selectedIntents) { selectedIntents.size }
    private fun click(tag: String) = onMain {
        required(tag).let { check(it.isShown && it.isEnabled) { "chat_media_fixture.disabled_or_hidden:$tag" }; check(it.performClick()) }
    }
    private fun positive(root: View): TextView = root.findViewById(android.R.id.button1)
        ?: error("chat_media_fixture.dialog_positive_missing")
    private fun dialog(prefix: String): View = WindowInspector.getGlobalWindowViews().lastOrNull { root ->
        root.isShown && descendants(root).any { it.tag == "$prefix:dialog-status" }
    } ?: error("chat_media_fixture.dialog_missing:$prefix")
    private fun find(tag: String): View? = onMain {
        WindowInspector.getGlobalWindowViews().asReversed().asSequence().flatMap { descendants(it).asSequence() }
            .firstOrNull { it.tag == tag && it.isShown }
    }
    private fun required(tag: String): View = find(tag) ?: error("chat_media_fixture.view_missing:$tag")
    private fun descendants(view: View): List<View> = listOf(view) + if (view is ViewGroup)
        (0 until view.childCount).flatMap { descendants(view.getChildAt(it)) } else emptyList()
    private fun settle(root: View, name: String) {
        val frame = MaintenanceNativeFrames.await(this, root, name)
        onMain { check(descendants(root).none { it is WebView }) { "chat_media_fixture.webview_in_fixture" } }
        record(name, frame.put("web_views", 0))
    }
    private fun await(name: String, timeoutMs: Long = 8000, condition: () -> Boolean) {
        val end = SystemClock.elapsedRealtime() + timeoutMs
        while (!onMain(condition)) {
            check(SystemClock.elapsedRealtime() < end) { "chat_media_fixture.wait_timeout:$name" }
            SystemClock.sleep(25)
        }
        waitForIdleSync()
    }
    private fun capture(name: String) {
        if (output == null || activityRef.get() == null) return
        waitForIdleSync()
        val image = uiAutomation.takeScreenshot() ?: error("chat_media_fixture.screenshot_missing:$name")
        try { File(output, "$name.png").outputStream().use { check(image.compress(Bitmap.CompressFormat.PNG, 100, it)) } }
        finally { image.recycle() }
        synchronized(reportLock) { screenshots.put("$name.png") }
    }
    private fun cleanupViews() {
        cleanups.asReversed().forEach { runCatching(it) }
        cleanups.clear()
    }
    private fun record(name: String, evidence: JSONObject = JSONObject()) {
        synchronized(reportLock) { checks.put(evidence.put("check", name).put("passed", true)) }
    }
    private fun complete(passed: Boolean, message: String?, failure: Throwable?) {
        if (!completed.compareAndSet(false, true)) return
        val snapshot = synchronized(reportLock) {
            JSONObject(report.toString()).put("passed", passed).put("stage", stage)
                .put("checks", checks).put("screenshots", screenshots)
                .put("error", message ?: JSONObject.NULL).put("error_type", failure?.javaClass?.name ?: JSONObject.NULL)
                .put("failure_frames", JSONArray(failure?.stackTrace?.take(12)?.map { it.toString() } ?: emptyList<String>()))
        }
        runCatching { output?.let { File(it, "results.json").writeText(snapshot.toString(2)) } }
        finish(if (passed) Activity.RESULT_OK else Activity.RESULT_CANCELED, Bundle().apply {
            putString("chat_media_result", snapshot.toString())
            putString("evidence_directory", output?.absolutePath.orEmpty())
            putString("stream", "Chat media fixture ${if (passed) "PASSED" else "FAILED"}; evidence=${output?.absolutePath}\n")
        })
    }
    private fun <T> onMain(block: () -> T): T {
        if (Looper.myLooper() == Looper.getMainLooper()) return block()
        val result = AtomicReference<Result<T>>()
        runOnMainSync { result.set(runCatching(block)) }
        return result.get().getOrThrow()
    }
    private fun dp(context: Context, value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()

    /** The fake boundary stops at callbacks; the page, URI reads, decoding and Android Views are real. */
    private class SyntheticLibrary(private val meme: Boolean, private val png: ByteArray) {
        var state = "ready"
        var revision = 1L
        var failManage = false
        var existingSticker = false
        var duplicateNextTag = false
        var failNextTagReadback = false
        private var failCatalog = false
        val categories = JSONArray()
        val tags = JSONArray().apply { if (meme) put(JSONObject().put("id", "synthetic-old-tag").put("name", "Synthetic old meaning").put("enabled", true)) }
        val imports = mutableListOf<JSONObject>()
        val manages = mutableListOf<JSONObject>()

        fun invoke(operation: String, arguments: JSONObject, reply: (JSONObject?, String?) -> Unit) {
            val result = when (operation) {
                "status" -> JSONObject().put("state", state)
                "catalog" -> {
                    if (failCatalog) { failCatalog = false; reply(null, "synthetic.accepted_tag_readback_unavailable"); return }
                    JSONObject().put("revision", revision).put("categories", JSONArray(categories.toString()))
                        .put("tags", JSONArray(tags.toString())).put("command_profile", JSONObject().put("prefix", "synthetic")
                            .put("category", "category").put("tags", "tags").put("id", "id").put("separator", ":"))
                }
                "query" -> JSONObject().put("revision", revision).put("total", if (existingSticker) 1 else 0)
                    .put("items", JSONArray().apply { if (existingSticker) put(JSONObject().put("id", "synthetic-sticker")
                        .put("tags", JSONArray(listOf("Synthetic read only meaning"))).put("small_ready", false)) })
                "manage" -> {
                    manages.add(JSONObject(arguments.toString()))
                    if (failManage) { reply(null, "synthetic.category_write_failed"); return }
                    check(meme)
                    check(arguments.getLong("expected_revision") == revision)
                    val tag = arguments.getString("operation") == "tag.create"
                    check(tag || arguments.getString("operation") == "category.create")
                    if (tag && duplicateNextTag) {
                        duplicateNextTag = false
                        reply(JSONObject().put("_host_error", JSONObject().put("code", "synthetic.tag_name_duplicate")
                            .put("outcome_unknown", false)), null)
                        return
                    }
                    val id = if (tag) "synthetic-created-tag" else "synthetic-category"
                    (if (tag) tags else categories).put(JSONObject().put("id", id).put("name", arguments.getString("name")).put("enabled", true))
                    revision++
                    if (tag && failNextTagReadback) { failNextTagReadback = false; failCatalog = true }
                    JSONObject().put("revision", revision).put("id", id)
                }
                "preview", "thumbnail" -> JSONObject().put("content_base64", android.util.Base64.encodeToString(png, android.util.Base64.NO_WRAP))
                    .put("mime_type", "image/png")
                else -> error("chat_media_fixture.unexpected_synthetic_operation:$operation")
            }
            reply(result, null)
        }

        fun importMeme(selected: MobileMemeLibrary.Selected, name: String, category: String?, tags: List<String>,
            expected: Long, reply: (JSONObject?, String?) -> Unit) {
            check(meme && state == "ready" && expected == revision && selected.bytes.contentEquals(png))
            imports.add(JSONObject().put("name", name).put("category_id", category).put("tags", JSONArray(tags)))
            revision++; reply(JSONObject().put("revision", revision), null)
        }

        fun importSticker(selected: MobileMemeLibrary.Selected, tags: List<String>, expected: Long,
            reply: (JSONObject?, String?) -> Unit) {
            check(!meme && state == "ready" && expected == revision && selected.bytes.contentEquals(png))
            imports.add(JSONObject().put("tags", JSONArray(tags)))
            revision++; reply(JSONObject().put("revision", revision), null)
        }
    }
}
