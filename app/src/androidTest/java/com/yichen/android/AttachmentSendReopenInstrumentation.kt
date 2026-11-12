package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.app.Instrumentation.ActivityMonitor
import android.app.Instrumentation.ActivityResult
import android.content.ClipData
import android.content.ContextWrapper
import android.content.Intent
import android.content.pm.PackageManager
import android.database.sqlite.SQLiteDatabase
import android.os.Bundle
import android.os.Process
import android.os.SystemClock
import android.view.ContextThemeWrapper
import android.view.View
import android.view.ViewGroup
import android.widget.CheckBox
import android.widget.EditText
import android.widget.RadioButton
import android.widget.Spinner
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Test APK only: original picker/submit/persist/render path, stopped before any Run admission. */
class AttachmentSendReopenInstrumentation : Instrumentation() {
    private var args = Bundle()
    private val activity = AtomicReference<MainActivity?>()
    private val nonce = "10f71e865c2649558aaf061e32c1c633"
    private val stateName = "hotfix-0177-attachment-regression.json"
    private val checks = JSONArray()
    private val report = JSONObject().put("passed", false).put("test_only", true).put("paid_model_calls", 0)
        .put("run_admission_tested", false).put("production_identity_injected", false)
        .put("channel_configuration_changed", false)
    private var stage = "created"
    private lateinit var identityRoot: File

    override fun onCreate(arguments: Bundle?) { super.onCreate(arguments); args = arguments ?: Bundle(); start() }
    override fun callActivityOnCreate(value: Activity, state: Bundle?) {
        super.callActivityOnCreate(value, state)
        if (value is MainActivity) activity.set(value)
    }
    private fun field(target: Any, name: String) = target.javaClass.getDeclaredField(name).apply { isAccessible = true }
    private fun value(target: Any, name: String): Any? = field(target, name).get(target)
    private fun invoke(target: Any, name: String, vararg arguments: Any?): Any? {
        val candidates = target.javaClass.declaredMethods.filter { it.parameterCount == arguments.size }
        val method = candidates.singleOrNull { it.name == name } ?: candidates.single {
            !it.isSynthetic && it.name.substringBefore('$') == name
        }
        return method.apply { isAccessible = true }.invoke(target, *arguments)
    }
    private fun <T> main(block: () -> T): T {
        val result = AtomicReference<Result<T>>()
        runOnMainSync { result.set(runCatching(block)) }
        return result.get().getOrThrow()
    }
    private fun await(name: String, block: () -> Boolean) {
        stage = name
        val deadline = SystemClock.elapsedRealtime() + 60_000
        while (SystemClock.elapsedRealtime() < deadline) { if (block()) return; Thread.sleep(100) }
        error("attachment_regression.$name")
    }
    private fun note(name: String) { checks.put(JSONObject().put("name", name).put("passed", true)) }
    private fun views(view: View): List<View> = listOf(view) + if (view is ViewGroup)
        (0 until view.childCount).flatMap { views(view.getChildAt(it)) } else emptyList()
    private fun digest(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { "%02x".format(it.toInt() and 255) }
    private fun stateFile() = File(targetContext.filesDir, stateName)
    private fun originalBaseline(): JSONObject {
        val directory = File(targetContext.filesDir, "instrumentation-upgrade-retention/$nonce")
        check(JSONObject(File(directory, "report-seed.json").readText()).getBoolean("passed"))
        val baseline = JSONObject(File(directory, "baseline.json").readText())
        val info = targetContext.packageManager.getPackageInfo(targetContext.packageName, PackageManager.GET_SIGNING_CERTIFICATES)
        val signers = requireNotNull(info.signingInfo).apkContentsSigners
        check(signers.size == 1)
        val signer = digest(signers.single().toByteArray())
        val install = baseline.getJSONObject("install")
        check(baseline.getString("nonce") == nonce && install.getInt("uid") == targetContext.applicationInfo.uid &&
            install.getString("files_dir") == targetContext.filesDir.canonicalPath && install.getString("signing_sha256") == signer)
        report.put("target_uid", targetContext.applicationInfo.uid).put("signing_sha256", signer)
            .put("same_seed_install_verified", true)
        return baseline
    }
    private fun rawAttachments(session: String, scoped: Boolean = true): String {
        val file = File(if (scoped) identityRoot else targetContext.filesDir, "ui/conversations.sqlite3")
        return SQLiteDatabase.openDatabase(file.path, null, SQLiteDatabase.OPEN_READONLY).use { db ->
            db.query("ui_messages", arrayOf("attachment_projection"), "session_id=? AND attachment_projection IS NOT NULL",
                arrayOf(session), null, null, "position ASC").use { cursor ->
                JSONArray().apply { while (cursor.moveToNext()) put(cursor.getString(0)) }.toString()
            }
        }
    }
    private fun legacy() {
        check(!stateFile().exists()) { "attachment_regression.preserve_existing_legacy_fixture" }
        val token = UUID.randomUUID().toString().replace("-", "")
        val attachment = UserAttachmentProjection(token, "", "SYNTHETIC-legacy.mp4", "video/mp4", "video",
            512L * 1024 * 1024, "", token, true)
        stage = "original_076_renderer"
        val failure = main { runCatching {
            ChatMediaContentView(ContextThemeWrapper(targetContext, android.R.style.Theme_Material_Light_NoActionBar),
                UiDisplayProfile.resolve(100), listOf(ChatMediaItem(ChatMediaDescriptor(token, attachment.filename,
                    attachment.mimeType, attachment.sizeBytes, automaticImage = false, localReference = true))),
                { "synthetic" }, { true })
        }.exceptionOrNull() }
        check(failure is NoSuchElementException && failure.message == "Key 11 is missing in the map.") {
            "attachment_regression.expected_original_font11_failure_missing"
        }
        report.put("original_exception_class", failure.javaClass.name).put("original_exception_message", failure.message)
            .put("original_stack", JSONArray(failure.stackTrace.map { it.toString() }))
        note("old_076_real_local_reference_mp4_card_reproduces_font11_exception")
        stage = "persist_original_format_fixture"
        val store = ConversationStore(targetContext)
        val state = try {
            val original = store.selected().sessionId
            val session = store.create("SYNTHETIC hotfix .76 local reference regression").sessionId
            try {
                store.acceptSubmissionPreview(session, "", listOf(ChatMessage(MessageRole.USER,
                    "SYNTHETIC legacy mp4 local reference", userAttachment = attachment)))
            } finally { store.select(original) }
            JSONObject().put("schema", "attachment_send_reopen_0177_v1").put("legacy_session", session)
                .put("original_session", original).put("legacy_raw", rawAttachments(session, false))
                .put("legacy_process_id", Process.myPid()).put("legacy_version_code", 77)
        } finally { store.close() }
        check(stateFile().createNewFile()); stateFile().writeText(state.toString(), Charsets.UTF_8)
        report.put("legacy_session", state.getString("legacy_session"))
            .put("legacy_raw_sha256", digest(state.getString("legacy_raw").toByteArray(Charsets.UTF_8)))
            .put("original_selection_restored", true)
        note("old_format_row_durably_preserved_without_deleting_or_rewriting_user_rows")
    }
    private fun launch(): MainActivity {
        main { targetContext.startActivity(Intent(Intent.ACTION_MAIN).setClass(targetContext, MainActivity::class.java)
            .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)) }
        await("main_activity_ready") { activity.get()?.let { !it.isDestroyed } == true }
        val host = requireNotNull(activity.get())
        await("identity_initialized") { main {
            val owner = requireNotNull(value(host, "owner"))
            value(owner, "identityInitialized") == true && value(owner, "identityBusy") == false &&
                value(owner, "identityCheckPending") == false
        } }
        return host
    }
    private fun unlock(host: MainActivity, owner: Any, baseline: JSONObject) {
        check(Python.isStarted())
        val python = Python.getInstance()
        val namespace = python.getModule("builtins").callAttr("dict")
        python.getModule("builtins").callAttr("exec", """
import ast
def labelled_login(source):
    values = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in {'ACCOUNT', 'PASSWORD'}:
                values[node.targets[0].id] = ast.literal_eval(node.value)
    return [values['ACCOUNT'], values['PASSWORD']]
""".trimIndent(), namespace)
        val source = context.assets.open("upgrade_retention_probe.py").bufferedReader().use { it.readText() }
        val fields = namespace.callAttr("get", "labelled_login").callAttr("__call__", source).asList()
        val account = fields[0].toString(); val password = fields[1].toString().toCharArray()
        try {
            check(account == "labelled-upgrade-retention" && password.size in 1..256)
            val identity = main { invoke(owner, "currentIdentity") as JSONObject }
            val local = identity.getJSONArray("local_identities")
            val index = (0 until local.length()).single { local.getJSONObject(it).optString("account_name") == account }
            check(local.getJSONObject(index).getString("formal_person_id") == baseline.getJSONObject("identity").getString("formal_person_id"))
            val remembered = identity.getJSONObject("remembered_login")
            if (!identity.optBoolean("authenticated")) {
                // The original explicit lock revokes remembered login, even when it was already disabled.
                check(!remembered.getBoolean("enabled") && remembered.optString("state") in setOf("disabled", "unavailable", "revoked"))
                await("normal_labelled_identity_ui_login") { main {
                    if (value(owner, "identityBusy") == true) return@main false
                    fun tagged(tag: String) = views(host.window.decorView).singleOrNull { it.isShown && it.tag == tag }
                    val mode = tagged("identity:mode:unlock") as? RadioButton ?: return@main false
                    if (!mode.isChecked) { check(mode.performClick()); return@main false }
                    val selector = tagged("identity:account") as? Spinner ?: return@main false
                    if (selector.selectedItemPosition != index) { selector.setSelection(index, false); return@main false }
                    if (value(host, "selectedIdentityAccount") != account) return@main false
                    val remember = tagged("identity:remember") as? CheckBox ?: return@main false
                    check(!remember.isChecked)
                    val input = tagged("identity:password") as? EditText ?: return@main false
                    val submit = tagged("identity:submit") ?: return@main false
                    if (!input.isEnabled || !submit.isEnabled) return@main false
                    try { input.setText(java.nio.CharBuffer.wrap(password)); check(submit.performClick()) }
                    finally { input.text.clear() }
                    true
                } }
            }
            await("normal_identity_authenticated") { main {
                val current = invoke(owner, "currentIdentity") as JSONObject
                current.optBoolean("authenticated") && current.optBoolean("formal_ready") && value(owner, "identityBusy") == false
            } }
            val after = main { invoke(owner, "currentIdentity") as JSONObject }
            check(listOf("formal_person_id", "workspace_database_key", "native_principal_id", "device_id", "identity_directory").all {
                after.optString(it) == baseline.getJSONObject("identity").optString(it)
            })
            check(listOf("enabled", "policy", "duration_days", "issued_at_unix_ms", "expires_at_unix_ms").all {
                remembered.opt(it) == after.getJSONObject("remembered_login").opt(it)
            })
        } finally { password.fill('\u0000'); namespace.callAttr("clear") }
        report.put("normal_existing_identity_ui_authentication", true).put("remembered_login_preserved", true)
    }
    private fun showSession(host: MainActivity, owner: Any, session: String) {
        main {
            invoke(host, "showChatWorkspace")
            val store = value(owner, "conversationStore") as ConversationStore
            if (args.getString("release_020") == "true" && store.find(session)?.hidden == true) {
                // The previous completed test deliberately hid its synthetic rows.
                // Render their original projection without un-hiding or rewriting them.
                field(owner, "selectedProjection").set(owner, store.projection(session))
                invoke(owner, "publish")
                report.put("hidden_synthetic_rows_rendered_via_test_projection", true)
                report.put("hidden_rows_restored_to_user_navigation", false)
            } else check(invoke(owner, "selectConversation", session) == true)
        }
        await("real_main_file_card_missing") { main { views(host.window.decorView).any { it is ChatMediaFileCard } } }
    }
    private fun verify(baseline: JSONObject, coldOnly: Boolean) {
        val state = JSONObject(stateFile().readText())
        check(state.getString("schema") == "attachment_send_reopen_0177_v1")
        check(rawAttachments(state.getString("legacy_session"), false) == state.getString("legacy_raw"))
        report.put("legacy_076_global_raw_unchanged_after_upgrade", true)
            .put("identity_fixture_created_after_upgrade", true).put("identity_fixture_cross_version_claimed", false)
        if (!state.has("legacy_identity_session")) {
            check(!coldOnly)
            val scoped = object : ContextWrapper(targetContext) { override fun getFilesDir() = identityRoot }
            val store = ConversationStore(scoped)
            try {
                val original = store.selected().sessionId
                val session = store.create("SYNTHETIC .76 raw-format identity fixture, created after upgrade").sessionId
                try {
                    val raw = JSONArray(state.getString("legacy_raw"))
                    check(raw.length() == 1)
                    store.acceptSubmissionPreview(session, "", listOf(ChatMessage(MessageRole.USER,
                        "SYNTHETIC legacy mp4 local reference", userAttachment = requireNotNull(UserAttachmentProjection.fromStored(raw.getString(0))))))
                    check(rawAttachments(session) == state.getString("legacy_raw"))
                } finally { store.select(original) }
                state.put("legacy_identity_session", session).put("original_identity_session", original)
                stateFile().writeText(state.toString(), Charsets.UTF_8)
            } finally { store.close() }
        }
        val legacy = state.getString("legacy_identity_session")
        check(rawAttachments(legacy) == state.getString("legacy_raw"))
        report.put("legacy_raw_sha256", digest(state.getString("legacy_raw").toByteArray(Charsets.UTF_8)))
            .put("legacy_session", legacy)
        var host = launch()
        val owner = main { requireNotNull(value(host, "owner")) }
        unlock(host, owner, baseline)
        showSession(host, owner, legacy)
        note("retained_076_raw_local_reference_row_renders_after_normal_077_authentication")
        if (coldOnly) {
            check(state.getInt("verify_process_id") != Process.myPid())
            val session = state.getString("send_session")
            check(rawAttachments(session) == state.getString("send_raw"))
            showSession(host, owner, session)
            report.put("send_raw_sha256", digest(state.getString("send_raw").toByteArray(Charsets.UTF_8)))
                .put("send_session", session)
            note("fresh_process_normal_login_reopens_exact_old_and_new_attachment_json")
            main {
                check(invoke(owner, "selectConversation", state.getString("original_identity_session")) == true)
                check(invoke(owner, "hideConversation", session) == true)
                check(invoke(owner, "hideConversation", legacy) == true)
            }
            report.put("synthetic_rows_hidden_not_deleted", true).put("original_selection_restored", true)
            main { host.finish() }
            return
        }
        stage = "normal_picker_generated_sources"
        main {
            check(invoke(owner, "newConversation") == true)
        }
        val store = main { value(owner, "conversationStore") as ConversationStore }
        val session = main { store.selected().sessionId }
        main { check(invoke(owner, "renameConversation", session, "SYNTHETIC .77 picker send regression") == true) }
        ShareFileFixtureProvider.names.forEach { targetContext.contentResolver.call(
            android.net.Uri.parse("content://${ShareFileFixtureProvider.AUTHORITY}"), "restore", it, null) }
        targetContext.startActivity(Intent().setClassName(context.packageName, ShareFileFixtureActivity::class.java.name)
            .putExtra("fixture_mode", "grant_only").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        await("fixture_grant_ready") { runCatching { targetContext.contentResolver.openFileDescriptor(
            ShareFileFixtureProvider.uri("large.mp4"), "r")?.use { true } == true }.getOrDefault(false) }
        await("main_foreground_after_fixture_grant") { main { value(owner, "foreground") == true } }
        var pickerCount = 0
        val monitor = object : ActivityMonitor() {
            override fun onStartActivity(intent: Intent): ActivityResult? {
                if (intent.action != Intent.ACTION_OPEN_DOCUMENT) return null
                check(intent.type == "*/*" && intent.getBooleanExtra(Intent.EXTRA_ALLOW_MULTIPLE, false))
                pickerCount++
                val names = listOf("large.mp4", "document.txt", "image.png")
                val clip = ClipData.newRawUri("SYNTHETIC attachment regression", ShareFileFixtureProvider.uri(names.first()))
                names.drop(1).forEach { clip.addItem(ClipData.Item(ShareFileFixtureProvider.uri(it))) }
                return ActivityResult(Activity.RESULT_OK, Intent().apply { clipData = clip; addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION) })
            }
        }
        addMonitor(monitor)
        try { main { invoke(owner, "pickUserAttachments", host) }
            await("real_picker_attachments_prepared") { main {
                (invoke(owner, "userAttachments") as List<*>).size == 3 && value(owner, "userAttachmentBusy") == false
            } }
        } finally { removeMonitor(monitor) }
        check(pickerCount == 1)
        @Suppress("UNCHECKED_CAST")
        val prepared = main { invoke(owner, "userAttachments") as List<MobileUserAttachmentPort.Prepared> }
        val reference = prepared.single { it.filename == "large.mp4" }
        check(reference.isLocalReference && reference.ownedFile == null && reference.sha256.isEmpty() && reference.size == 512L * 1024 * 1024)
        check(prepared.filterNot { it.isLocalReference }.map { it.filename }.toSet() == setOf("document.txt", "image.png"))
        check(prepared.filterNot { it.isLocalReference }.all { it.file.isFile && it.sha256.length == 64 })
        note("original_app_picker_real_mp4_reference_and_document_png_copies")
        var accepted = 0
        var admission: String? = null
        val closing = field(owner, "closing")
        check(main { !closing.getBoolean(owner) && value(owner, "activeRunId") == null })
        stage = "original_submit_durable_preview_and_main_render"
        main {
            try {
                invoke(owner, "submit", "SYNTHETIC .77 original picker durable preview", null,
                    { accepted++; closing.setBoolean(owner, true); Unit }, { true },
                    { run: String?, error: String? -> check(run == null); admission = error; Unit },
                    prepared.map { it.token }, false)
            } finally { closing.setBoolean(owner, false) }
        }
        check(accepted == 1 && admission != null)
        check(main { value(owner, "activeRunId") == null && value(owner, "executionDemand") == null })
        val raw = rawAttachments(session)
        val stored = JSONArray(raw)
        check(stored.length() == 3)
        val projections = (0 until stored.length()).map { UserAttachmentProjection.fromStored(stored.getString(it))!! }
        check(projections.single { it.localReference }.filename == "large.mp4" &&
            projections.filterNot { it.localReference }.map { it.filename }.toSet() == setOf("document.txt", "image.png"))
        check(main { views(host.window.decorView).count { it is ChatMediaFileCard } >= 2 })
        note("original_submit_accepts_persists_and_renders_before_test_only_closing_admission_fence")
        report.put("send_accept_count", accepted).put("admission_blocked_before_model", true)
            .put("picker_dispatch_count", pickerCount).put("prepared_reference_count", 1).put("prepared_copy_count", 2)
        main { host.recreate() }
        val old = host
        await("activity_recreated") { activity.get()?.let { it !== old && old.isDestroyed } == true }
        host = requireNotNull(activity.get())
        await("recreated_main_real_cards") { main { views(host.window.decorView).count { it is ChatMediaFileCard } >= 2 } }
        check(rawAttachments(session) == raw)
        note("activity_recreation_reloads_the_same_raw_attachment_rows")
        main { invoke(owner, "lockIdentity") }
        await("normal_identity_locked") { main {
            !(invoke(owner, "currentIdentity") as JSONObject).optBoolean("authenticated") && value(owner, "identityBusy") == false
        } }
        unlock(host, owner, baseline)
        showSession(host, owner, session)
        check(rawAttachments(legacy) == state.getString("legacy_raw") && rawAttachments(session) == raw)
        note("normal_lock_unlock_reloads_retained_local_reference_and_copy_rows_without_mutation")
        state.put("send_session", session).put("send_raw", raw).put("verify_process_id", Process.myPid())
        stateFile().writeText(state.toString(), Charsets.UTF_8)
        report.put("legacy_raw_sha256", digest(state.getString("legacy_raw").toByteArray(Charsets.UTF_8)))
            .put("send_raw_sha256", digest(raw.toByteArray(Charsets.UTF_8)))
            .put("send_session", session).put("legacy_session", legacy)
        main { host.finish() }
    }
    override fun onStart() {
        val mode = args.getString("mode")
        report.put("mode", mode).put("checks", checks).put("process_id", Process.myPid())
        var success = false
        try {
            val release020 = args.getString("release_020") == "true"
            check(args.getString("synthetic_install") == "true" && mode in setOf("legacy", "verify", "reopen") &&
                args.keySet() == (setOf("mode", "synthetic_install") + if (release020) setOf("release_020") else emptySet()))
            check(!release020 || mode == "reopen")
            val info = targetContext.packageManager.getPackageInfo(targetContext.packageName, 0)
            check(info.versionName == if (release020) "0.2.0" else if (mode == "legacy") "0.1.76" else "0.1.77")
            check(info.longVersionCode == if (release020) 83L else if (mode == "legacy") 77L else 78L)
            report.put("target_version_name", info.versionName).put("target_version_code", info.longVersionCode)
            val baseline = originalBaseline()
            identityRoot = File(baseline.getJSONObject("identity").getString("identity_directory")).canonicalFile
            check(identityRoot.isDirectory && identityRoot.toPath().startsWith(targetContext.filesDir.canonicalFile.toPath()))
            if (mode == "legacy") legacy() else verify(baseline, mode == "reopen")
            success = true
        } catch (error: Throwable) {
            val failure = generateSequence(error) { it.cause }.last()
            report.put("failure_type", failure.javaClass.name)
                .put("failure_code", failure.message?.takeIf { it.startsWith("attachment_regression.") } ?: "attachment_regression.assertion_failed")
                .put("failure_stack", JSONArray(failure.stackTrace.map { it.toString() }))
        } finally {
            report.put("passed", success).put("stage", stage)
            val output = File(requireNotNull(targetContext.getExternalFilesDir(null)), "hotfix-0177/${mode}-${UUID.randomUUID()}.json")
            check(output.parentFile!!.isDirectory || output.parentFile!!.mkdirs())
            output.writeText(report.toString(), Charsets.UTF_8)
            finish(if (success) Activity.RESULT_OK else Activity.RESULT_CANCELED,
                Bundle().apply { putString("report_path", output.absolutePath); putString("passed", success.toString()) })
        }
    }
}
