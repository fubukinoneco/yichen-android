package com.yichen.android

import android.app.Activity
import android.app.Instrumentation
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.provider.DocumentsContract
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
import java.io.RandomAccessFile
import java.nio.file.Files
import java.security.MessageDigest
import java.time.Instant
import java.time.LocalDate
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/** Test APK only. Real OS Share entry plus a separate synthetic native authority/root. Never clicks Send. */
class ShareFileIngressInstrumentation : Instrumentation() {
    private var args = Bundle()
    private val activity = AtomicReference<MainActivity?>()
    private var creates = 0
    private var warmIntents = 0
    private val checks = JSONArray()
    private var fixtureWallStartedAt = 0L
    private var shareWallStartedAt = 0L

    override fun onCreate(arguments: Bundle?) { super.onCreate(arguments); args = arguments ?: Bundle(); start() }
    override fun callActivityOnCreate(activity: Activity, state: Bundle?) {
        super.callActivityOnCreate(activity, state)
        if (activity is MainActivity) { this.activity.set(activity); creates++ }
    }
    override fun callActivityOnNewIntent(activity: Activity, intent: Intent) {
        super.callActivityOnNewIntent(activity, intent)
        if (activity is MainActivity && AndroidShareIngress.isShare(intent)) warmIntents++
    }

    private fun property(target: Any, name: String): Any? {
        var type: Class<*>? = target.javaClass
        while (type != null) {
            type.declaredFields.firstOrNull { it.name == name }?.let { return it.apply { isAccessible = true }.get(target) }
            type = type.superclass
        }
        error("share_fixture.field_missing")
    }
    private fun invoke(target: Any, name: String, vararg values: Any?): Any? =
        target.javaClass.declaredMethods.single { it.name.substringBefore('$') == name && it.parameterCount == values.size }
            .apply { isAccessible = true }.invoke(target, *values)
    private fun <T> main(work: () -> T): T {
        val result = AtomicReference<Result<T>>()
        runOnMainSync { result.set(runCatching(work)) }
        return result.get().getOrThrow()
    }
    private fun await(code: String, test: () -> Boolean) {
        val until = SystemClock.elapsedRealtime() + 45_000
        while (SystemClock.elapsedRealtime() < until) {
            if (test()) return
            Thread.sleep(100)
        }
        error("share_fixture.$code")
    }
    private fun note(name: String) { checks.put(JSONObject().put("check", name).put("passed", true)) }
    private fun fixture(mode: String) {
        if (mode != "grant_only") shareWallStartedAt = System.currentTimeMillis()
        targetContext.startActivity(Intent().setClassName(context.packageName, ShareFileFixtureActivity::class.java.name)
            .putExtra("fixture_mode", mode).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
    private fun fixtures(method: String, name: String? = null) = targetContext.contentResolver.call(
        android.net.Uri.parse("content://${ShareFileFixtureProvider.AUTHORITY}"), method, name, null)

    private fun ledgerBoundaryProbe(marker: String, report: JSONObject) {
        val evidence = JSONObject().put("passed", false).put("isolated_context", true).put("global_ledger_accessed", false)
        report.put("local_reference_ledger_boundary", evidence)
        val project = File(targetContext.filesDir.canonicalFile, "share-file-ledger-boundary/$marker")
        check(project.canonicalFile == project.absoluteFile && project.toPath().startsWith(targetContext.filesDir.canonicalFile.toPath()) &&
            !project.exists() && project.mkdirs()) { "share_fixture.ledger_probe_root_invalid" }
        val app = File(project, "app").apply { check(mkdir()) }
        val noBackup = File(app, "no_backup").apply { check(mkdir()) }
        val files = File(app, "files").apply { check(mkdir()) }
        File(app, "alias").apply { check(mkdir()) }
        fun registry(data: File, backup: File) = MobileLocalFileReferences(object : ContextWrapper(targetContext) {
            override fun getApplicationContext(): Context = this
            override fun getDataDir(): File = data
            override fun getNoBackupFilesDir(): File = backup
            override fun getFilesDir(): File = files
        }, { false }, { "synthetic-ledger-boundary" })
        fun rejected(value: MobileLocalFileReferences): Boolean {
            val error = runCatching { invoke(value, "grantLedger") }.exceptionOrNull() ?: return false
            val cause = generateSequence(error) { it.cause }.last()
            return cause is IllegalStateException && cause.message == "mobile.attachments.reference_invalid"
        }
        val expected = File(noBackup, "local_file_reference_grants.json")
        val aliased = registry(File(app, "."), File(app, "alias/../no_backup"))
        val ledger = invoke(aliased, "grantLedger") as android.util.AtomicFile
        check(ledger.baseFile == expected && ledger.baseFile.canonicalFile == ledger.baseFile.absoluteFile && !expected.exists()) {
            "share_fixture.ledger_trusted_alias_rejected"
        }
        evidence.put("canonical_context_alias_accepted", true)
        val outside = File(project, "app-escape").apply { check(mkdir()) }
        check(rejected(registry(app, outside))) { "share_fixture.ledger_outside_data_root_accepted" }
        evidence.put("outside_data_root_rejected", true)
        val destination = File(outside, "SYNTHETIC-ledger-link-target.json").apply { writeText("{}", Charsets.UTF_8) }
        try {
            Files.createSymbolicLink(expected.toPath(), destination.toPath())
            check(rejected(registry(app, noBackup))) { "share_fixture.ledger_child_symlink_accepted" }
            evidence.put("ledger_child_symlink_rejected", true)
        } finally { Files.deleteIfExists(expected.toPath()) }
        evidence.put("passed", true)
    }

    private fun currentShareBridgeFailure(): JSONObject {
        val result = JSONObject().put("found", false).put("error_code", "unknown").put("exception_class", "unknown")
        val exceptions = setOf("java.lang.IllegalStateException", "java.lang.IllegalArgumentException", "java.lang.SecurityException",
            "java.lang.NullPointerException", "java.lang.ClassCastException", "java.lang.UnsupportedOperationException",
            "java.io.FileNotFoundException", "java.io.IOException", "java.nio.file.FileSystemException",
            "android.os.OperationCanceledException", "android.os.DeadObjectException", "android.os.BadParcelableException",
            "org.json.JSONException", "com.chaquo.python.PyException", "java.util.concurrent.RejectedExecutionException",
            "android.database.SQLException", "android.database.sqlite.SQLiteException", "java.lang.AssertionError",
            "java.lang.NoSuchMethodError", "java.lang.NoClassDefFoundError")
        val codes = setOf("mobile.attachments.scope_changed", "mobile.attachments.reference_binding_invalid",
            "mobile.attachments.reference_changed", "mobile.attachments.reference_invalid", "mobile.attachments.reference_permission_expired",
            "mobile.attachments.reference_unavailable", "mobile.attachments.read_unavailable", "mobile.attachments.token_invalid",
            "mobile.attachments.count_limit", "mobile.attachments.file_limit", "mobile.attachments.foreground_required",
            "mobile.attachments.not_owned_upload", "mobile.attachments.picker_result_invalid", "mobile.attachments.request_invalid",
            "mobile.attachments.share_invalid", "mobile.attachments.storage_cleanup_busy", "mobile.chat_media.expired",
            "component.scope_changed", "component.identity_unavailable", "component.queue_full")
        try {
            val until = System.currentTimeMillis()
            val since = maxOf(fixtureWallStartedAt, shareWallStartedAt)
            if (fixtureWallStartedAt <= 0 || shareWallStartedAt <= 0 || since > until) return result
            val directory = File(targetContext.filesDir.canonicalFile, "diagnostic-logs")
            val file = File(directory, "${LocalDate.now()}.log")
            if (!directory.isDirectory || directory.canonicalFile != directory.absoluteFile ||
                !file.isFile || file.canonicalFile != file.absoluteFile || file.length() !in 1..4L * 1024 * 1024) return result
            val (offset, text) = RandomAccessFile(file, "r").use { input ->
                val size = input.length()
                check(size in 1..4L * 1024 * 1024)
                val start = maxOf(0L, size - 512L * 1024)
                input.seek(start)
                val bytes = ByteArray((size - start).toInt())
                input.readFully(bytes)
                start to bytes.toString(Charsets.UTF_8)
            }
            result.put("tail_truncated", offset > 0)
            val lines = (if (offset > 0) text.substringAfter('\n', "") else text).lines()
            val header = Regex("^(\\S+) level=([a-z]+) scope=([A-Za-z0-9_.-]+) ([A-Za-z0-9_.-]+)(?: (.*))?$")
            val metadata = Regex("^codes=([^\\s]*) exceptions=([^\\s]*) ids=[^\\s]*$")
            val frame = Regex("^com\\.yichen\\.android\\.(MobileUserAttachmentPort|MobileLocalFileReferences|HubOwner|MainActivity)" +
                "(?:\\$[A-Za-z0-9_\\$]+)*\\.[A-Za-z0-9_\\$<>-]+\\((MobileUserAttachmentPort|MobileLocalFileReferences|MainActivity)\\.kt:([0-9]{1,8})\\)$")
            var index = 0
            while (index < lines.size) {
                val match = header.matchEntire(lines[index])
                if (match == null) { index++; continue }
                var end = index + 1
                while (end < lines.size && header.matchEntire(lines[end]) == null) end++
                val timestamp = runCatching { Instant.parse(match.groupValues[1]).toEpochMilli() }.getOrNull()
                if (timestamp != null && timestamp in since..until && match.groupValues[2] == "error" &&
                    match.groupValues[3] == "system" && match.groupValues[4] == "bridge.failure") {
                    val details = metadata.matchEntire(match.groupValues[5])
                    val safeCodes = details?.groupValues?.get(1)?.split(',').orEmpty().filter { it in codes }.distinct().take(8)
                    val safeExceptions = details?.groupValues?.get(2)?.split(',').orEmpty().filter { it in exceptions }.distinct().take(4)
                    val frames = JSONArray()
                    var attachmentFrames = false
                    for (line in lines.subList(index + 1, minOf(end, index + 34))) {
                        val item = frame.matchEntire(line) ?: continue
                        val type = item.groupValues[1]
                        val source = item.groupValues[2]
                        if (source != if (type in setOf("HubOwner", "MainActivity")) "MainActivity" else type) continue
                        if (type in setOf("MobileUserAttachmentPort", "MobileLocalFileReferences")) attachmentFrames = true
                        if (frames.length() < 12) frames.put(JSONObject().put("class", type).put("file", "$source.kt")
                            .put("line", item.groupValues[3].toInt()))
                    }
                    result.put("found", true).put("matched_current_share_window", true)
                        .put("error_code", safeCodes.firstOrNull() ?: "unknown").put("error_codes", JSONArray(safeCodes))
                        .put("exception_class", safeExceptions.firstOrNull() ?: "unknown").put("exception_classes", JSONArray(safeExceptions))
                        .put("attachment_frames_present", attachmentFrames).put("frames", frames)
                }
                index = end
            }
        } catch (error: Throwable) {
            result.put("read_error_class", error.javaClass.name.takeIf { it in exceptions } ?: "unknown")
        }
        return result
    }

    /** Capture before cleanup changes the selected conversation. Never serialize private field values. */
    private fun ingressFailureSnapshot(owner: Any?, testSession: String?): JSONObject {
        val result = JSONObject().put("available", false)
        try {
            main {
                val host = activity.get()
                result.put("owner_present", owner != null).put("activity_present", host != null)
                if (owner == null || host == null) return@main
                val identity = invoke(owner, "currentIdentity") as JSONObject
                val selected = property(property(property(owner, "selectedProjection")!!, "metadata")!!, "sessionId")
                result.put("same_owner", property(host, "owner") === owner)
                    .put("foreground", property(owner, "foreground") == true)
                    .put("activity_foreground", property(host, "activityForeground") == true)
                    .put("chat_presentation_visible", invoke(owner, "chatPresentationVisible") == true)
                    .put("actual_chat_visible", (property(host, "chatPage") as? View)?.isShown == true)
                    .put("authenticated", identity.optBoolean("authenticated"))
                    .put("formal_ready", identity.optBoolean("formal_ready"))
                    .put("native_identity_unknown", identity.optBoolean("native_identity_unknown"))
                    .put("selected_matches_test", selected == testSession)
                val guards = JSONObject()
                for (name in listOf("busy", "closing", "identityBusy", "identityCheckPending", "userAttachmentBusy",
                    "microphoneBusy", "voiceWakeInputBusy")) guards.put(name, property(owner, name) == true)
                guards.put("channelMutationPending", invoke(owner, "getChannelMutationPending") == true)
                for (name in listOf("executionDemand", "userAttachmentSelection", "userAttachmentCopy", "submittedAttachmentBinding"))
                    guards.put("${name}_present", property(owner, name) != null)
                result.put("guards", guards)
                val pending = property(owner, "pendingUserShare")
                result.put("pending_present", pending != null)
                if (pending != null) {
                    val conversation = property(pending, "conversation")
                    result.put("pending_conversation_unbound", conversation == null)
                        .put("pending_conversation_matches_selected", conversation == selected)
                        .put("pending_conversation_matches_test", conversation == testSession)
                }
                val port = property(owner, "userAttachmentPort") as MobileUserAttachmentPort
                val portState = JSONObject()
                val lock = property(port, "lock") as java.util.concurrent.locks.ReentrantLock
                if (lock.tryLock()) try {
                    val binding = property(port, "binding")
                    val ready = property(port, "ready") as Map<*, *>
                    portState.put("binding_present", binding != null).put("ready_total", ready.size)
                        .put("ready_current_binding", ready.values.count { (it as? Pair<*, *>)?.first == binding })
                        .put("copies_in_progress", property(port, "copiesInProgress") as Int)
                        .put("admitted_copy_present", property(port, "admittedCopy") != null)
                        .put("picker_present", property(port, "picker") != null)
                        .put("cleanup_lease_present", property(port, "storageCleanupLease") != null)
                } finally { lock.unlock() } else portState.put("lock_busy", true)
                portState.put("projected_attachment_count", (invoke(owner, "userAttachments") as List<*>).size)
                result.put("port", portState)
                val draft = property(property(owner, "selectedProjection")!!, "draft") as? String
                result.put("draft_has_synthetic_marker", draft?.contains("SYNTHETIC_SHARE_DRAFT_DO_NOT_SEND") == true)
                val status = property(owner, "status") as? String
                result.put("status_kind", when (status) {
                    "分享已接收，等待本地会话草稿" -> "received"
                    "已加入本地会话草稿，尚未发送" -> "text_draft_added"
                    targetContext.getString(R.string.ui_attachment_copying) -> "copying"
                    targetContext.getString(R.string.ui_attachment_added) -> "added"
                    targetContext.getString(R.string.ui_attachment_failed) -> "failed"
                    targetContext.getString(R.string.ui_attachment_limit) -> "limit"
                    else -> "other"
                })
                val intentState = JSONObject()
                try {
                    val parsed = AndroidShareIngress.parse(host.intent)
                    intentState.put("parse_ok", true).put("unique_uri_count", parsed.uris.size)
                        .put("read_flag", parsed.grantFlags and Intent.FLAG_GRANT_READ_URI_PERMISSION != 0)
                        .put("persist_flag", parsed.grantFlags and Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION != 0)
                        .put("read_permission_granted", parsed.uris.isNotEmpty() && parsed.uris.all { uri ->
                            targetContext.checkUriPermission(uri, android.os.Process.myPid(), android.os.Process.myUid(),
                                Intent.FLAG_GRANT_READ_URI_PERMISSION) == android.content.pm.PackageManager.PERMISSION_GRANTED
                        })
                } catch (error: Throwable) {
                    intentState.put("parse_ok", false).put("error_type", error.javaClass.simpleName)
                }
                result.put("intent", intentState).put("available", true)
            }
        } catch (error: Throwable) { result.put("capture_error_type", error.javaClass.simpleName) }
        try {
            val stats = fixtures("stats")
            result.put("provider", JSONObject().put("available", stats != null)
                .put("opens", stats?.getInt("opens") ?: -1).put("writes", stats?.getInt("writes") ?: -1))
        } catch (error: Throwable) {
            result.put("provider", JSONObject().put("available", false).put("error_type", error.javaClass.simpleName))
        }
        try { result.put("bridge_failure", currentShareBridgeFailure()) }
        catch (_: Throwable) { result.put("bridge_failure", JSONObject().put("found", false).put("error_code", "unknown")) }
        return result
    }

    private fun views(view: View): List<View> = listOf(view) + if (view is ViewGroup)
        (0 until view.childCount).flatMap { views(view.getChildAt(it)) } else emptyList()

    private fun unlockExistingSeedThroughUi(host: MainActivity, owner: Any, report: JSONObject) {
        check(Python.isStarted()) { "share_fixture.bootstrap_python_not_initialized" }
        val python = Python.getInstance()
        val namespace = python.getModule("builtins").callAttr("dict")
        // Parse the already-shipped seed constants; never execute its seed/upgrade procedures.
        python.getModule("builtins").callAttr("exec", """
import ast
def seed_login_fields(source):
    values = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in {'ACCOUNT', 'PASSWORD', 'ACTIVE_USE_CAPTURE'}:
                values[name] = ast.literal_eval(node.value)
    account, password = values['ACCOUNT'], values['PASSWORD']
    nonce = values['ACTIVE_USE_CAPTURE']['fixture_nonce']
    if not all(isinstance(value, str) for value in (account, password, nonce)):
        raise ValueError('share_fixture.synthetic_seed_constants_invalid')
    return [account, password, nonce]
""".trimIndent(), namespace)
        val source = context.assets.open("upgrade_retention_probe.py").bufferedReader().use { it.readText() }
        val fields = namespace.callAttr("get", "seed_login_fields").callAttr("__call__", source).asList()
        val account = fields[0].toString()
        val secret = fields[1].toString().toCharArray()
        val nonce = fields[2].toString()
        try {
            check(account == "labelled-upgrade-retention" && nonce == "10f71e865c2649558aaf061e32c1c633" && secret.size in 1..256) {
                "share_fixture.synthetic_seed_constants_invalid"
            }
            val run = File(targetContext.filesDir, "instrumentation-upgrade-retention/$nonce").canonicalFile
            val baselineFile = File(run, "baseline.json")
            val seedReport = File(run, "report-seed.json")
            check(run.toPath().startsWith(targetContext.filesDir.canonicalFile.toPath()) &&
                baselineFile.isFile && baselineFile.length() in 1..32L * 1024 * 1024 &&
                seedReport.isFile && JSONObject(seedReport.readText()).optBoolean("passed")) { "share_fixture.existing_synthetic_seed_required" }
            val baseline = JSONObject(baselineFile.readText())
            val install = baseline.getJSONObject("install")
            val info = targetContext.packageManager.getPackageInfo(targetContext.packageName,
                android.content.pm.PackageManager.GET_SIGNING_CERTIFICATES)
            val signers = requireNotNull(info.signingInfo).apkContentsSigners
            check(signers.size == 1) { "share_fixture.synthetic_install_signer_count_changed" }
            val signing = MessageDigest.getInstance("SHA-256").digest(signers.single().toByteArray())
                .joinToString("") { "%02x".format(it.toInt() and 0xff) }
            check(baseline.getString("nonce") == nonce && install.getInt("uid") == targetContext.applicationInfo.uid &&
                install.getString("files_dir") == targetContext.filesDir.canonicalPath && install.getString("signing_sha256") == signing) {
                "share_fixture.synthetic_install_boundary_changed"
            }
            val identity = main { invoke(owner, "currentIdentity") as JSONObject }
            val local = identity.getJSONArray("local_identities")
            val index = (0 until local.length()).singleOrNull { local.getJSONObject(it).optString("account_name") == account }
                ?: error("share_fixture.exact_seed_account_missing")
            check(local.getJSONObject(index).optString("formal_person_id") == baseline.getJSONObject("identity").getString("formal_person_id") &&
                local.getJSONObject(index).optBoolean("backup_confirmed") && !identity.optBoolean("backup_confirmation_required")) {
                "share_fixture.exact_seed_identity_changed"
            }
            val beforeRemember = identity.getJSONObject("remembered_login")
            val proof = JSONObject().put("same_seed_install_verified", true).put("exact_existing_account_verified", true)
                .put("normal_ui_login", false).put("password_logged", false).put("identity_state_injected", false)
                .put("share_entry_scope", "new_MainActivity_same_normally_unlocked_process")
            report.put("identity_bootstrap", proof)
            if (!identity.optBoolean("authenticated")) {
                if (beforeRemember.opt("enabled") != false || beforeRemember.optString("state") !in setOf("disabled", "unavailable")) {
                    report.put("blocked", true)
                    error("share_fixture.remembered_login_preservation_required")
                }
                await("normal_seed_login_controls_unavailable") { main {
                    if (property(owner, "identityBusy") as Boolean) return@main false
                    val root = host.window.decorView
                    fun tagged(name: String) = views(root).singleOrNull { it.isShown && it.tag == name }
                    val mode = tagged("identity:mode:unlock") as? RadioButton ?: return@main false
                    if (!mode.isChecked) {
                        check(mode.isEnabled) { "share_fixture.normal_login_mode_unavailable" }
                        mode.performClick()
                        return@main false
                    }
                    val selector = tagged("identity:account") as? Spinner ?: return@main false
                    if (selector.selectedItemPosition != index) { selector.setSelection(index, false); return@main false }
                    if (property(host, "selectedIdentityAccount") != account) return@main false
                    val remember = tagged("identity:remember") as? CheckBox ?: return@main false
                    if (remember.isChecked) {
                        report.put("blocked", true)
                        error("share_fixture.remember_checkbox_preservation_required")
                    }
                    val password = tagged("identity:password") as? EditText ?: return@main false
                    val submit = tagged("identity:submit") ?: return@main false
                    if (!password.isEnabled || !submit.isEnabled) return@main false
                    try {
                        password.setText(java.nio.CharBuffer.wrap(secret))
                        check(tagged("identity:password") === password && password.text.length == secret.size &&
                            secret.indices.all { password.text[it] == secret[it] }) { "share_fixture.normal_login_input_changed" }
                        check(submit.performClick()) { "share_fixture.normal_login_submit_unavailable" }
                    } finally { password.text.clear() }
                    proof.put("normal_ui_login", true)
                    true
                } }
            }
            await("normal_seed_login_not_ready") { main {
                val current = invoke(owner, "currentIdentity") as JSONObject
                if (!(property(owner, "identityBusy") as Boolean) && (property(owner, "hasError") as Boolean))
                    error("share_fixture.normal_seed_login_failed")
                current.optBoolean("authenticated") && current.optBoolean("formal_ready") &&
                    !(property(owner, "identityBusy") as Boolean)
            } }
            val unlocked = main { invoke(owner, "currentIdentity") as JSONObject }
            check(unlocked.optString("account_name") == account && listOf("formal_person_id", "workspace_database_key",
                "native_principal_id", "device_id", "identity_directory").all {
                unlocked.optString(it) == baseline.getJSONObject("identity").getString(it)
            }) { "share_fixture.unlocked_identity_differs_from_seed" }
            val afterRemember = unlocked.getJSONObject("remembered_login")
            check(listOf("enabled", "policy", "duration_days", "issued_at_unix_ms", "expires_at_unix_ms").all {
                beforeRemember.opt(it) == afterRemember.opt(it)
            }) { "share_fixture.remember_setting_changed" }
            proof.put("identity_ids_match_seed", true).put("remember_setting_preserved", true)
        } finally { secret.fill('\u0000'); namespace.callAttr("clear") }
    }

    private data class ProbeDocument(val name: String, val mime: String, val size: Long?)

    private fun probeDocument(uri: Uri): ProbeDocument {
        val columns = arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME,
            DocumentsContract.Document.COLUMN_MIME_TYPE, DocumentsContract.Document.COLUMN_SIZE)
        return targetContext.contentResolver.query(uri, columns, null, null, null)?.use { cursor ->
            MobileSafDocuments.requireCompleteQuery(cursor)
            check(cursor.moveToFirst()) { "share_fixture.authorized_tree_document_missing" }
            ProbeDocument(cursor.getString(0), cursor.getString(1), if (cursor.isNull(2)) null else cursor.getLong(2))
        } ?: error("share_fixture.authorized_tree_document_missing")
    }

    private fun grantedTreeReferenceProbe(device: MobileDeviceReadPort, uploads: MobileUserAttachmentPort,
        registry: MobileLocalFileReferences, root: File, auth: String, marker: String, report: JSONObject) {
        val resolver = targetContext.contentResolver
        val benchName = "PhoneOperationBench-10f71e865c2649558aaf061e32c1c633"
        val benchId = "primary:Documents/$benchName"
        val evidence = JSONObject().put("phase", "locate_existing_grant").put("cleanup", false)
        report.put("authorized_tree_probe", evidence)
        // The user named this exact ExternalStorageProvider document. Provider parentage, not
        // URI-prefix matching, proves whether an existing persisted grant covers it.
        val bench = resolver.persistedUriPermissions.filter {
            it.isReadPermission && it.isWritePermission && DocumentsContract.isTreeUri(it.uri) &&
                it.uri.authority == "com.android.externalstorage.documents"
        }.firstNotNullOfOrNull { permission -> runCatching {
            val uri = DocumentsContract.buildDocumentUriUsingTree(permission.uri, benchId)
            MobileSafDocuments.requireWithin(targetContext, permission.uri, uri, write = true)
            val metadata = probeDocument(uri)
            check(metadata.name == benchName && metadata.mime == DocumentsContract.Document.MIME_TYPE_DIR)
            permission.uri to uri
        }.getOrNull() }
        if (bench == null) {
            report.put("blocked", true)
            error("share_fixture.authorized_tree_grant_missing")
        }
        val (tree, directory) = bench
        val originalName = "SYNTHETIC_ShareTree_${marker}.py"
        val renamedName = "SYNTHETIC_ShareTree_${marker}_renamed.py"
        val content = "# SYNTHETIC SHARE TREE $marker\nprint('folder-grant-inheritance')\n".toByteArray(Charsets.UTF_8)
        val run = "synthetic-tree-run-$marker"
        var cleanupUri: Uri? = null
        try {
            evidence.put("phase", "create_unique_file")
            MobileSafDocuments.requireWithin(targetContext, tree, directory, write = true)
            val created = DocumentsContract.createDocument(resolver, directory, "text/x-python", originalName)
                ?: error("share_fixture.authorized_tree_create_unavailable")
            cleanupUri = created
            check(probeDocument(created).name == originalName) { "share_fixture.authorized_tree_created_name_changed" }
            evidence.put("phase", "write_synthetic_source")
            val descriptor = resolver.openFileDescriptor(created, "w")
                ?: error("share_fixture.authorized_tree_write_unavailable")
            ParcelFileDescriptor.AutoCloseOutputStream(descriptor).use { output -> output.write(content); output.fd.sync() }
            val uploadNames = File(root, "documents/uploads").listFiles().orEmpty().map { it.name }.toSet()
            evidence.put("direct_authority", "system_canonicalize_existing_tree")
            val direct = resolver.canonicalize(created) ?: error("share_fixture.authorized_tree_canonicalization_unavailable")
            evidence.put("phase", "unified_reference_ingress")
            val request = main { uploads.beginShared(AndroidShareIngress.Selection(listOf(direct), "", Intent.FLAG_GRANT_READ_URI_PERMISSION)) }
            val prepared = uploads.copyPicked(request).single()
            check(prepared.isLocalReference && prepared.ownedFile == null && prepared.sha256.isEmpty()) {
                "share_fixture.authorized_tree_not_reference"
            }
            check(File(root, "documents/uploads").listFiles().orEmpty().map { it.name }.toSet() == uploadNames) {
                "share_fixture.authorized_tree_payload_copied"
            }
            val source = requireNotNull(prepared.localReference)
            evidence.put("phase", "actual_provider_path")
            val restored = registry.treePath(source) ?: error("share_fixture.authorized_tree_reference_path_missing")
            val path = DocumentsContract.findDocumentPath(resolver, restored.document)?.path
                ?: error("share_fixture.authorized_tree_find_path_unavailable")
            check(path.size in 2..9 && path.first() == DocumentsContract.getTreeDocumentId(restored.tree) &&
                path.last() == DocumentsContract.getDocumentId(created) && restored.names.last() == originalName &&
                restored.parent?.let { DocumentsContract.getDocumentId(it) } == path[path.lastIndex - 1]) {
                "share_fixture.authorized_tree_path_shape_invalid"
            }
            MobileSafDocuments.requireTree(targetContext, restored.tree, write = true)
            evidence.put("path_count", path.size).put("first_matches_tree", true).put("last_matches_source", true)
                .put("parent_matches_provider", true).put("write_granted", true).put("no_payload_copy", true)
            val tokens = JSONArray().put(prepared.token).toString()
            check(JSONObject(uploads.consumeAttachmentsJson(tokens, "synthetic-conversation", auth, 1)).optBoolean("ok")) {
                "share_fixture.authorized_tree_consume_failed"
            }
            check(JSONObject(device.bindLocalFileReferencesJson(auth, 1, run, "synthetic-conversation",
                JSONArray().put(source.resourceRef).toString())).optBoolean("ok")) { "share_fixture.authorized_tree_bind_failed" }
            val storage = requireNotNull(property(device, "workspaceStorage"))
            await("authorized_tree_workspace_protection_not_loaded") { invoke(storage, "directoryUiBinding", auth) != null }
            evidence.put("phase", "original_native_inspect")
            val inspected = JSONObject(device.agentReadJson(auth, run, "authorized_document_inspect",
                JSONObject().put("resource_ref", source.resourceRef).toString()))
            check(inspected.optString("status") == "succeeded") { "share_fixture.authorized_tree_inspect_failed" }
            val snapshot = inspected.getJSONObject("output")
            check(snapshot.optString("scope") == "authorized_saf_tree" && snapshot.getString("revision").matches(Regex("[0-9a-f]{64}"))) {
                "share_fixture.authorized_tree_revision_missing"
            }
            evidence.put("phase", "original_native_rename")
            val renamed = JSONObject(device.agentReadJson(auth, run, "authorized_document_rename",
                JSONObject().put("resource_ref", source.resourceRef).put("name", renamedName)
                    .put("expected_revision", snapshot.getString("revision")).toString()))
            check(renamed.optString("status") == "succeeded") { "share_fixture.authorized_tree_rename_failed" }
            val result = renamed.getJSONObject("output")
            val backend = requireNotNull(property(device, "backend"))
            val resources = property(backend, "agentResources") as Map<*, *>
            val issued = resources[result.getString("resource_ref")] ?: error("share_fixture.authorized_tree_rename_receipt_missing")
            cleanupUri = property(issued, "uri") as Uri
            check(result.optBoolean("renamed") && result.optString("display_name") == renamedName &&
                probeDocument(requireNotNull(cleanupUri)).name == renamedName) { "share_fixture.authorized_tree_rename_receipt_invalid" }
            evidence.put("rename_succeeded", true)
        } finally {
            if (!evidence.optBoolean("rename_succeeded")) evidence.put("failed_phase", evidence.optString("phase"))
            cleanupUri?.let { uri ->
                evidence.put("phase", "cleanup_own_file")
                MobileSafDocuments.requireWithin(targetContext, tree, uri, write = true)
                check(DocumentsContract.isChildDocument(resolver, directory, uri)) { "share_fixture.authorized_tree_cleanup_outside_bench" }
                val metadata = probeDocument(uri)
                check(metadata.name in setOf(originalName, renamedName) && metadata.name.contains(marker) &&
                    metadata.mime != DocumentsContract.Document.MIME_TYPE_DIR && (metadata.size ?: 0L) in 0..content.size.toLong()) {
                    "share_fixture.authorized_tree_cleanup_identity_changed"
                }
                val descriptor = resolver.openFileDescriptor(uri, "r") ?: error("share_fixture.authorized_tree_cleanup_read_unavailable")
                val actual = ParcelFileDescriptor.AutoCloseInputStream(descriptor).use { it.readNBytes(content.size + 1) }
                check(actual.size <= content.size && content.copyOf(actual.size).contentEquals(actual)) {
                    "share_fixture.authorized_tree_cleanup_content_changed"
                }
                check(DocumentsContract.deleteDocument(resolver, uri)) { "share_fixture.authorized_tree_cleanup_failed" }
                evidence.put("cleanup", true).put("phase", "complete")
            }
            device.cancelRun(auth, run)
        }
    }

    override fun onStart() {
        fixtureWallStartedAt = System.currentTimeMillis()
        val report = JSONObject().put("passed", false).put("test_only", true).put("model_calls", 0)
            .put("checks", checks).put("scope", "system_share_draft_and_native_file_authority")
        val marker = UUID.randomUUID().toString().replace("-", "")
        val root = File(targetContext.filesDir, "share-file-validation/$marker/runtime")
        var native: MobileDeviceReadPort? = null
        var owner: Any? = null
        var bootstrap: MainActivity? = null
        var originalSession: String? = null
        var syntheticSession: String? = null
        var port: MobileUserAttachmentPort? = null
        var success = false
        var failure = "share_fixture.unavailable"
        try {
            check(args.keySet() == setOf("synthetic_install") && args.getString("synthetic_install") == "true") {
                "share_fixture.requires_explicit_synthetic_install"
            }
            ledgerBoundaryProbe(marker, report)
            // The separate fixture provider can outlive a previous instrumentation run.
            ShareFileFixtureProvider.names.forEach { fixtures("restore", it) }
            main { targetContext.startActivity(Intent(Intent.ACTION_MAIN).setClass(targetContext, MainActivity::class.java)
                .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)) }
            await("bootstrap_main_missing") { activity.get() != null }
            val bootstrapMain = requireNotNull(activity.get())
            bootstrap = bootstrapMain
            owner = main { requireNotNull(property(bootstrapMain, "owner")) }
            val localOwner = requireNotNull(owner)
            await("bootstrap_identity_not_initialized") { main {
                property(localOwner, "identityInitialized") == true && property(localOwner, "identityBusy") == false &&
                    property(localOwner, "identityCheckPending") == false
            } }
            unlockExistingSeedThroughUi(bootstrapMain, localOwner, report)
            originalSession = main { property(property(localOwner, "selectedProjection")!!, "metadata")!! }
                .let { property(it, "sessionId") as String }
            check(main { invoke(localOwner, "newConversation") as Boolean }) { "share_fixture.new_conversation_unavailable" }
            syntheticSession = main { property(property(property(localOwner, "selectedProjection")!!, "metadata")!!, "sessionId") as String }
            main { invoke(localOwner, "renameConversation", syntheticSession, "SYNTHETIC Share draft $marker") }
            main { bootstrapMain.finish() }
            await("bootstrap_main_not_finished") { main { bootstrapMain.isDestroyed } }
            main { activity.set(null); creates = 0; warmIntents = 0 }
            fixture("send_single")
            await("cold_share_not_staged") { main {
                creates == 1 && activity.get() != null && (invoke(localOwner, "userAttachments") as List<*>).size == 1 &&
                    (property(localOwner, "userAttachmentBusy") as Boolean).not()
            } }
            val draft = main { property(property(localOwner, "selectedProjection")!!, "draft") as String }
            check(draft == "SYNTHETIC_SHARE_DRAFT_DO_NOT_SEND") { "share_fixture.cold_text_changed" }
            check(main { (invoke(localOwner, "userAttachments") as List<*>).single() as MobileUserAttachmentPort.Prepared }.isLocalReference)
            check(main { property(property(property(localOwner, "selectedProjection")!!, "metadata")!!, "sessionId") } == syntheticSession)
            note("real_system_SEND_onCreate_local_draft_no_send")
            fixture("send_multiple")
            await("warm_share_not_staged") { main {
                warmIntents >= 1 && (invoke(localOwner, "userAttachments") as List<*>).size == 3 &&
                    (property(localOwner, "userAttachmentBusy") as Boolean).not()
            } }
            fixture("send_duplicate")
            await("duplicate_share_not_deduplicated") { main {
                warmIntents >= 2 && (invoke(localOwner, "userAttachments") as List<*>).size == 4 &&
                    (property(localOwner, "userAttachmentBusy") as Boolean).not()
            } }
            fixture("send_invalid")
            await("invalid_share_not_received") { main { warmIntents >= 3 } }
            waitForIdleSync()
            check(main { (invoke(localOwner, "userAttachments") as List<*>).size } == 4)
            check(main { property(localOwner, "activeRunId") } == null) { "share_fixture.auto_sent" }
            note("real_system_warm_SEND_MULTIPLE_duplicates_invalid_no_automatic_run")

            fixture("grant_only")
            await("fixture_grant_missing") { runCatching {
                targetContext.contentResolver.openFileDescriptor(ShareFileFixtureProvider.uri("large.mp4"), "r")?.use { true } == true
            }.getOrDefault(false) }
            check(root.canonicalFile.toPath().startsWith(targetContext.filesDir.canonicalFile.toPath()) && root.mkdirs())
            val auth = "synthetic-native-share-$marker"
            val authNow = AtomicReference(auth)
            val device = MobileDeviceReadPort(targetContext, { true }, { authNow.get() })
            native = device
            val registry = property(property(device, "backend")!!, "localFiles") as MobileLocalFileReferences
            val uploads = MobileUserAttachmentPort(targetContext, { true }, { _, _, _ -> JSONObject().put("expired", false) }, registry)
            port = uploads
            main { invoke(device, "bindPrivateUploadRoot", root, auth, 1L); uploads.bind(root, MobileUserAttachmentPort.Scope(auth, "synthetic-conversation", 1)) }
            val selection = AndroidShareIngress.Selection(ShareFileFixtureProvider.names.map(ShareFileFixtureProvider::uri), "", Intent.FLAG_GRANT_READ_URI_PERMISSION)
            val request = main { uploads.beginShared(selection) }
            val prepared = uploads.copyPicked(request)
            val refs = prepared.filter { it.isLocalReference }
            val owned = prepared.filterNot { it.isLocalReference }
            check(refs.size == 2 && owned.map { it.filename }.toSet() == setOf("document.txt", "image.png"))
            check(refs.single { it.filename == "large.mp4" }.size == 512L * 1024 * 1024 && refs.all { it.ownedFile == null && it.sha256.isEmpty() })
            val files = File(root, "documents/uploads").listFiles().orEmpty()
            check(files.size == 2 && files.sumOf { it.length() } < 4096 && owned.all { it.file.isFile && it.sha256.length == 64 })
            note("512MiB_original_reference_zero_payload_copy_and_document_image_real_copies")
            val png = owned.single { it.filename == "image.png" }.file.readBytes()
            val sticker = JSONObject(uploads.registerSticker(png, "image/png", JSONObject().put("id", "st_" + "a".repeat(32))
                .put("tags", JSONArray().put("synthetic")).toString(), "synthetic-conversation", auth, 1))
            check(sticker.optBoolean("ok") && uploads.snapshot().single { it.isSticker }.ownedFile != null)
            note("framework_sticker_still_owned_not_reference")
            val refTokens = JSONArray(refs.map { it.token }).toString()
            check(!JSONObject(uploads.consumeAttachmentsJson(refTokens, "other-conversation", auth, 1)).optBoolean("ok"))
            val consumed = JSONObject(uploads.consumeAttachmentsJson(refTokens, "synthetic-conversation", auth, 1))
            check(consumed.optBoolean("ok") && !consumed.toString().contains("content://") && !consumed.toString().contains("sha256"))
            check(!JSONObject(uploads.consumeAttachmentsJson(refTokens, "synthetic-conversation", auth, 1)).optBoolean("ok"))
            val references = JSONArray(refs.map { it.localReference!!.resourceRef }).toString()
            check(!JSONObject(device.bindLocalFileReferencesJson(auth, 1, "synthetic-run", "other-conversation", references)).optBoolean("ok"))
            check(JSONObject(device.bindLocalFileReferencesJson(auth, 1, "synthetic-run", "synthetic-conversation", references)).optBoolean("ok"))
            check(JSONObject(device.bindLocalFileReferencesJson(auth, 1, "synthetic-run", "synthetic-conversation", references)).optBoolean("ok"))
            check(!JSONObject(device.bindLocalFileReferencesJson(auth, 1, "other-run", "synthetic-conversation", references)).optBoolean("ok"))
            val source = refs.single { it.filename == "source.py" }.localReference!!
            val readArguments = JSONObject().put("resource_ref", source.resourceRef).toString()
            val text = JSONObject(device.agentReadJson(auth, "synthetic-run", "document_read_text", readArguments))
            check(text.optString("status") == "succeeded" && text.getJSONObject("output").getString("text").contains("local-reference-only"))
            val denied = JSONObject(device.agentReadJson(auth, "synthetic-run", "authorized_document_rename",
                JSONObject(readArguments).put("name", "changed.py").put("expected_revision", "0".repeat(64)).toString()))
            check(denied.optString("status") == "failed" && denied.optString("error_code") == "file_permission_required")
            check(JSONObject(device.agentReadJson(auth, "other-run", "document_read_text", readArguments)).optString("status") == "failed")
            note("same_original_bounded_read_singleuse_and_cross_conversation_run_write_fences")
            grantedTreeReferenceProbe(device, uploads, registry, root, auth, marker, report)
            note("granted_tree_selected_reference_recovers_path_and_native_rename")
            fixtures("revoke", "source.py")
            check(JSONObject(device.agentReadJson(auth, "synthetic-run", "document_read_text", readArguments)).optString("status") == "failed")
            check(fixtures("stats")!!.getInt("writes") == 0)
            authNow.set("synthetic-other-auth")
            check(JSONObject(device.agentReadJson(auth, "synthetic-run", "document_read_text", readArguments)).optString("status") == "failed")
            note("revoked_read_and_identity_rejected_without_source_write_or_copy_fallback")
            success = true
        } catch (error: Throwable) {
            failure = generateSequence(error) { it.cause }.last().let { it.message?.takeIf { message -> message.startsWith("share_fixture.") } ?: "share_fixture.assertion_failed" }
            report.put("failure_type", generateSequence(error) { it.cause }.last().javaClass.simpleName)
            if (failure in setOf("share_fixture.cold_share_not_staged", "share_fixture.warm_share_not_staged",
                    "share_fixture.duplicate_share_not_deduplicated")) {
                try { report.put("ingress_failure_snapshot", ingressFailureSnapshot(owner, syntheticSession)) }
                catch (_: Throwable) { report.put("ingress_failure_snapshot", JSONObject().put("available", false)) }
            }
        } finally {
            runCatching {
                bootstrap?.let { host -> main { if (!host.isDestroyed) host.finish() } }
                val localOwner = owner
                if (localOwner != null && syntheticSession != null) main {
                    (invoke(localOwner, "userAttachments") as List<*>).map { (it as MobileUserAttachmentPort.Prepared).token }
                        .forEach { invoke(localOwner, "removeUserAttachment", it) }
                    invoke(localOwner, "saveViewport", "", 0, true)
                    invoke(localOwner, "hideConversation", syntheticSession)
                    originalSession?.let { invoke(localOwner, "selectConversation", it) }
                }
                port?.let { uploads -> main { uploads.snapshot().forEach { uploads.remove(it.token) }; uploads.bind(null, null) }; uploads.flushRetiredPayloads() }
                native?.let { main { invoke(it, "close") } }
                ShareFileFixtureProvider.names.forEach { fixtures("revoke", it) }
            }.onFailure { success = false; failure = "share_fixture.cleanup_failed" }
            report.put("passed", success).put("onCreate_share_count", creates).put("onNewIntent_share_count", warmIntents)
            if (!success) report.put("error_code", failure)
            val out = File(targetContext.getExternalFilesDir(null), "share-file-validation/$marker.json")
            out.parentFile!!.mkdirs(); out.writeText(report.toString(2), Charsets.UTF_8)
            finish(if (success) Activity.RESULT_OK else Activity.RESULT_CANCELED, Bundle().apply {
                putString("report_path", out.absolutePath); putString("passed", success.toString()); if (!success) putString("error_code", failure)
            })
        }
    }
}
