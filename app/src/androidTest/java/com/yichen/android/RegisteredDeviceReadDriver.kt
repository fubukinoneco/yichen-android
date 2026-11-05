package com.yichen.android

import android.Manifest
import android.app.Instrumentation
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Looper
import android.os.Process
import android.os.SystemClock
import android.provider.DocumentsContract
import android.view.View
import android.view.ViewGroup
import android.view.accessibility.AccessibilityNodeInfo
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.ArrayDeque
import java.util.concurrent.atomic.AtomicReference

/** Test APK only: system UI grants and passive original-Run evidence, never a reader or Runner. */
internal class RegisteredDeviceReadDriver(
    private val instrumentation: Instrumentation,
    private val current: () -> MainActivity,
    private val onMain: (() -> Unit) -> Unit,
    private val phase: (String) -> Unit,
    private val fixtureToken: String,
    private val testRoot: File,
    private val vision: String = "none",
    private val imageOnly: Boolean = false
) {
    private class Failure(val code: String) : RuntimeException()
    private val testAutomation: android.app.UiAutomation
        get() = instrumentation.getUiAutomation(android.app.UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES)
    private data class Grant(val uri: Uri, val read: Boolean, val write: Boolean)
    private enum class AuditStage(val code: String) {
        PRECONDITIONS("preconditions"), ASSET_ROOT("asset_root"), ASSET_FILE("asset_file"),
        PYTHON_RUNTIME("python_runtime"), ASSET_NAMESPACE("asset_namespace"), CHECKED_FACTORY("checked_factory"),
        REGISTERED_STATE("registered_state"), FACTORY_CALL("factory_call"), FACTORY_METADATA("factory_metadata"),
        RETAIN_PROBE("retain_probe"), READY("ready"), ORIGINAL_INSPECT("original_inspect"), SUMMARY("summary")
    }

    companion object {
        const val FIXTURE_TOKEN = "ac2711b74aa04a439d38479e8fb78338"
        private const val NODE_LIMIT = 512
        private const val UI_WAIT_MS = 20_000L
        private const val USER_IMAGE_WAIT_MS = 60_000L
        private val DOCUMENT_PACKAGES = setOf("com.google.android.documentsui", "com.android.documentsui")
        private val PERMISSION_PACKAGES = setOf("com.google.android.permissioncontroller", "com.android.permissioncontroller")
        private val DOWNLOAD_LABELS = setOf("Downloads", "Download", "\u4e0b\u8f7d")
        private val ROOT_LABELS = setOf("Show roots", "Show navigation drawer", "\u663e\u793a\u6839\u76ee\u5f55",
            "\u663e\u793a\u5bfc\u822a\u62bd\u5c49")
        private val SELECT_LABELS = setOf("Use this folder", "USE THIS FOLDER", "\u4f7f\u7528\u6b64\u6587\u4ef6\u5939")
        private val ALLOW_LABELS = setOf("Allow", "ALLOW", "\u5141\u8bb8")
        private val OPERATIONS = listOf("images_list", "image_read", "directories_list", "directory_browse", "document_read_text")
        private val FIXTURE_CHECKS = listOf("image", "directory", "document", "child_document")
    }

    private val directoryName get() = "YichenAcceptance-$fixtureToken"
    private val imageName get() = "yichen-selected-$fixtureToken.png"
    private val documentName get() = "read-$fixtureToken.txt"
    private val childDocumentName get() = "read-child-$fixtureToken.txt"
    private val documentText get() = "YICHEN_DEVICE_READ_$fixtureToken\n\u6613\u8fb0\u6d4b\u8bd5\n"
    private val childDocumentText get() = "YICHEN_DEVICE_CHILD_$fixtureToken\n"
    private var preparationStarted = false
    private var prepared = false
    private var auditInitializationAttempted = false
    private var auditStage = AuditStage.PRECONDITIONS
    private var audit: PyObject? = null
    private var auditRegisteredNamespace: PyObject? = null
    private var pickerSeen = false
    private var lastSystemPackage = ""
    private var diagnostics = JSONObject()
    private val permissionReport = JSONObject().put("ok", false)
        .put("readonly_fixture_directory_granted", false).put("core_permissions_changed", false)
        .put("fixture_directory_persisted_write_grant", false).put("permission_requests_retried", 0)
        .put("device_content_reads", 0).put("system_permission_bypass_used", false)
        .put("readonly_grant_definition", "persisted_read_without_persisted_write")
        .put("not_validated", JSONArray(listOf("selected_photo_exclusion", "cross_run_resource_denial",
            "revoked_grant_denial", "model_image_understanding", "auxiliary_image_input")))

    fun preparePermissions(): JSONObject {
        if (preparationStarted) return failure("permission_preparation_already_attempted")
        preparationStarted = true
        try {
            verifyFixtureConfiguration()
            requireSafe(Build.VERSION.SDK_INT == 34, "android14_required")
            val binding = authenticatedBinding()
            val before = grants()
            val imageBefore = imageScope()
            main {
                requireSafe(findTag("chat:send") != null, "initial_chat_surface_required")
                listOf("nav:home", "nav:settings", "setting:framework", "setting:device").forEach(::clickTag)
            }
            phase("real_device_existing_or_user_system_image_scope")
            if (imageBefore == "none") requestImagesThroughUserUi()
            val imageAfter = imageScope()
            requireSafe(imageAfter != "none", "image_system_permission_unavailable")
            requireSafe(imageBefore == "none" || imageBefore == imageAfter, "existing_image_scope_changed")
            permissionReport.put("system_image_scope", imageAfter).put("preexisting_image_scope", imageBefore)
                .put("preexisting_image_permission_preserved", imageBefore != "none" && imageBefore == imageAfter)
                .put("image_system_request_opened", imageBefore == "none")
                .put("image_permission_reselection_validated", imageBefore == "none")
            permissionReport.put("fixture_directory_grant_required", !imageOnly)
            if (imageOnly) {
                requireSafe(grants().toSet() == before.toSet(), "nonfixture_directory_grants_changed")
                permissionReport.put("fixture_directory_system_picker_used", false)
                    .put("preexisting_directory_grants_preserved", true)
            } else {
                phase("real_device_exact_fixture_system_tree_grant")
                val retained = before.singleOrNull { fixtureGrant(it) }
                if (retained != null) requireSafe(retained.read && !retained.write, "existing_fixture_grant_not_readonly")
                else {
                    main { clickTag("device:grant-directory") }
                    authorizeFixtureTree()
                }
                val after = grants()
                val fixture = after.singleOrNull { fixtureGrant(it) } ?: throw Failure("fixture_tree_grant_not_persisted")
                permissionReport.put("fixture_directory_persisted_write_grant", fixture.write)
                requireSafe(fixture.read && !fixture.write, "fixture_tree_grant_not_readonly")
                requireSafe(before.all { it in after } && after.filterNot { it in before }.all(::fixtureGrant),
                    "nonfixture_directory_grants_changed")
                val target = instrumentation.targetContext
                val runtimeWrite = target.checkUriPermission(fixture.uri, Process.myPid(), Process.myUid(),
                    Intent.FLAG_GRANT_WRITE_URI_PERMISSION) == PackageManager.PERMISSION_GRANTED
                permissionReport.put("fixture_directory_runtime_write_access", runtimeWrite)
                    .put("runtime_write_access_probe", "current_uid_uri_permission_flag_only")
                    .put("fixture_directory_system_picker_used", retained == null)
                    .put("preexisting_directory_grants_preserved", true)
            }
            requireSafe(authenticatedBinding() == binding, "identity_scope_changed_during_system_grant")
            main {
                repeat(4) { clickTag("nav:back") }
                requireSafe(findTag("chat:send") != null, "chat_surface_not_restored")
            }
            prepared = true
            permissionReport.put("ok", true).put("readonly_fixture_directory_granted", !imageOnly)
                .put("core_disabled_verified", true).put("error_code", "")
            return permissionReport
        } catch (error: Throwable) {
            return failure(if (error is Failure) error.code else "system_ui_or_native_state_unavailable")
        }
    }

    /** Only fixture names enter the original user task; no URI, handle, model reply or expected bytes are supplied. */
    fun taskText(): String {
        requireSafe(prepared, "permission_preparation_required")
        requireSafe(audit != null && auditRegisteredNamespace != null, "passive_auditor_initialization_required")
        if (imageOnly) return "Please describe what is actually visible in the Android image named \"$imageName\". " +
            "This is a test-owned image; no other image or document is authorized. Keep the core administrator switch disabled. " +
            "Use original capability discovery and authorization for only android_device_images_list and android_device_image_read. " +
            "Call android_device_images_list once with name_contains exactly \"$imageName\" and limit 2. " +
            "Require exactly one matching entry, no next page and no truncation, or stop and report failure. " +
            "Read that opaque resource_ref exactly once with android_device_image_read in this same Run. " +
            "Do not grant permissions, list unfiltered images, read other data, write files, use web/OCR/workbench tools, " +
            "or start another Run. Describe only the picture you actually receive, without resource references or image bytes. " +
            "If the picture was not available to you, say so instead of guessing."
        return "Software acceptance fixture only. Keep the core administrator switch disabled. " +
            "Use the original capability discovery and authorization flow for exactly these five Android READ tools: " +
            "android_device_images_list, android_device_image_read, android_device_directories_list, " +
            "android_device_directory_browse, android_device_document_read_text. Do not grant permissions, " +
            "write files, scan unrelated data, use web/OCR/workbench tools, or start another Run. " +
            "First call android_device_images_list with name_contains exactly \"$imageName\" and limit 2; " +
            "never list unfiltered images or read the excluded fixture. Require exactly one entry with that exact name. " +
            "Call android_device_directories_list once with limit 50 and select only \"$directoryName\". " +
            "If either target is missing or any page is truncated, stop and report failure; do not search other scopes. " +
            "Browse only that returned directory reference with limit 10. Read exactly \"$documentName\" using " +
            "android_device_document_read_text; then browse its returned \"nested\" child directory reference with " +
            "limit 10 and read exactly \"$childDocumentName\" as UTF-8, preserving the terminal newlines. " +
            "Finally call android_device_image_read exactly once for the original image-list reference. " +
            "All resource_ref arguments must be opaque references actually returned earlier in this same Run. " +
            "No paths, guessed handles, prior-Run handles, other images or other document contents are authorized. " +
            "Briefly confirm which reads completed, without copying document text, resource references or image bytes. " +
            "Do not guess visual features or claim a permission, read or delivery succeeded without its real result."
    }

    /** Test-owned expected bytes remain in memory and are never inserted into taskText or a report. */
    fun expectationsJson(): JSONObject {
        verifyFixtureConfiguration()
        if (imageOnly) return JSONObject().put("required_operations", JSONArray(listOf("images_list", "image_read")))
            .put("vision", "primary").put("fixture_only", true)
            .put("fixtures", JSONObject().put("image_name", imageName))
        return JSONObject().put("required_operations", JSONArray(OPERATIONS)).put("vision", vision).put("fixture_only", true)
            .put("fixtures", JSONObject().put("image_name", imageName).put("directory_name", directoryName)
                .put("child_directory_name", "nested")
                .put("document_name", documentName).put("document_text", documentText)
                .put("child_document_name", childDocumentName).put("child_document_text", childDocumentText))
    }

    /** Must close before a new conversation or paid original user Run is submitted. */
    fun initializeAudit(registeredNamespace: PyObject): JSONObject {
        if (auditInitializationAttempted) return auditFailure("audit_initialization_already_attempted", "Failure")
        auditInitializationAttempted = true
        try {
            requireSafe(prepared, "permission_preparation_required")
            verifyFixtureConfiguration()
            requireSafe(Looper.myLooper() != Looper.getMainLooper(), "native_status_must_not_block_ui")
            auditStage = AuditStage.ASSET_ROOT
            val allowedParent = File(instrumentation.targetContext.filesDir, "instrumentation-registered").canonicalFile
            requireSafe(testRoot.canonicalFile.parentFile == allowedParent &&
                Regex("[a-f0-9-]{36}").matches(testRoot.name), "test_asset_root_invalid")
            auditStage = AuditStage.ASSET_FILE
            val file = File(testRoot, "registered_device_read_probe.py")
            requireSafe(file.isFile && file.length() in 1L..262144L && file.canonicalFile.parentFile == testRoot.canonicalFile,
                "passive_auditor_asset_missing")
            auditStage = AuditStage.PYTHON_RUNTIME
            val python = Python.getInstance()
            auditStage = AuditStage.ASSET_NAMESPACE
            val namespace = python.getModule("runpy").callAttr("run_path", file.absolutePath)
            auditStage = AuditStage.CHECKED_FACTORY
            val factory = namespace.callAttr("get", "create_registered_device_read_probe_checked")
                ?: throw Failure("checked_auditor_factory_missing")
            auditStage = AuditStage.REGISTERED_STATE
            val state = registeredNamespace.callAttr("get", "_state") ?: throw Failure("registered_state_missing")
            auditStage = AuditStage.FACTORY_CALL
            val checked = factory.callAttr("__call__", python.getModule("android_bridge"), state)
            auditStage = AuditStage.FACTORY_METADATA
            val ok = checked.callAttr("get", "ok").toBoolean()
            val code = checked.callAttr("get", "error_code").toString()
            val type = checked.callAttr("get", "error_type").toString()
            requireSafe((code.isEmpty() || Regex("registered_device_read\\.[a-z_]{1,100}").matches(code)) &&
                (type.isEmpty() || Regex("[A-Za-z_]{1,80}").matches(type)), "checked_auditor_metadata_invalid")
            if (!ok) {
                requireSafe(code.isNotEmpty() && type.isNotEmpty(), "checked_auditor_metadata_invalid")
                auditStage = AuditStage.FACTORY_CALL
                return auditFailure(code, type, originalCode = true)
            }
            requireSafe(code.isEmpty() && type.isEmpty(), "checked_auditor_metadata_invalid")
            val deferred = checked.callAttr("get", "runtime_binding_deferred").toBoolean()
            requireSafe(deferred, "checked_auditor_metadata_invalid")
            auditStage = AuditStage.RETAIN_PROBE
            val probe = checked.callAttr("get", "probe") ?: throw Failure("checked_auditor_probe_missing")
            audit = probe
            auditRegisteredNamespace = registeredNamespace
            auditStage = AuditStage.READY
            return JSONObject().put("ok", true).put("initialized", true).put("stage", auditStage.code)
                .put("runtime_binding_deferred", deferred)
                .put("error_code", "").put("error_type", "").put("mutating_or_consuming_calls", 0).put("driver_model_requests", 0)
        } catch (error: Throwable) {
            return auditFailure(if (error is Failure) error.code else "passive_auditor_initialization_unavailable", safeExceptionType(error))
        }
    }

    fun inspect(registeredNamespace: PyObject, session: String, run: String): JSONObject {
        try {
            requireSafe(prepared, "permission_preparation_required")
            requireSafe(audit != null && auditInitializationAttempted, "passive_auditor_initialization_required")
            requireSafe(session.length in 1..256 && Regex("run_[0-9a-f]{32}").matches(run), "test_run_identity_invalid")
            verifyFixtureConfiguration()
            requireSafe(auditRegisteredNamespace === registeredNamespace, "registered_namespace_changed")
            auditStage = AuditStage.ORIGINAL_INSPECT
            val raw = audit!!.callAttr("inspect", session, run, expectationsJson().toString()).toString()
            requireSafe(raw.length <= 16384, "audit_summary_budget_exceeded")
            auditStage = AuditStage.SUMMARY
            return controlledAudit(JSONObject(raw), run)
        } catch (error: Throwable) {
            return auditFailure(if (error is Failure) error.code else "passive_auditor_unavailable", safeExceptionType(error))
        }
    }

    fun pendingReadConfirmation(registeredNamespace: PyObject, session: String, run: String): JSONObject {
        try {
            requireSafe(prepared && audit != null, "passive_auditor_initialization_required")
            requireSafe(auditRegisteredNamespace === registeredNamespace, "registered_namespace_changed")
            verifyFixtureConfiguration()
            val raw = audit!!.callAttr("pending_read_confirmation", session, run, expectationsJson().toString()).toString()
            requireSafe(raw.length <= 4096, "confirmation_summary_budget_exceeded")
            val value = JSONObject(raw)
            val allowed = setOf("ok", "ready", "run_id", "run_status", "interaction_id", "operation",
                "fixture_scope_verified", "error_code")
            requireSafe(value.keys().asSequence().all { it in allowed } && value.get("ok") is Boolean &&
                value.get("ready") is Boolean, "confirmation_summary_shape_invalid")
            val code = value.getString("error_code")
            requireSafe(code.isEmpty() || Regex("registered_device_read\\.[a-z_]{1,100}").matches(code),
                "confirmation_summary_shape_invalid")
            if (value.getBoolean("ok")) requireSafe(value.getString("run_id") == run &&
                value.getString("run_status") in setOf("queued", "running", "waiting_for_input", "waiting_for_confirmation",
                    "completed", "failed", "cancelled", "timed_out"), "confirmation_run_binding_invalid")
            if (value.getBoolean("ready")) requireSafe(value.getBoolean("ok") &&
                value.getString("run_status") == "waiting_for_confirmation" &&
                Regex("wait_[0-9a-f]{32}").matches(value.getString("interaction_id")) &&
                value.getString("operation") in (if (imageOnly) listOf("images_list", "image_read") else OPERATIONS) &&
                value.get("fixture_scope_verified") == true,
                "confirmation_fixture_scope_unproven")
            return value
        } catch (error: Throwable) {
            return auditFailure(if (error is Failure) error.code else "confirmation_observation_unavailable", safeExceptionType(error))
        }
    }

    private fun auditFailure(code: String, type: String, originalCode: Boolean = false): JSONObject = JSONObject()
        .put("ok", false).put("initialized", false).put("completed", false).put("waiting", false)
        .put("stage", auditStage.code).put("error_type", type)
        .put("error_code", if (originalCode) code else "registered_device_driver.$code")
        .put("mutating_or_consuming_calls", 0).put("driver_model_requests", 0)

    private fun safeExceptionType(error: Throwable): String = error.javaClass.simpleName
        .takeIf { Regex("[A-Za-z_]{1,80}").matches(it) } ?: "OriginalSetupError"

    private fun verifyFixtureConfiguration() {
        requireSafe(fixtureToken == FIXTURE_TOKEN && vision in setOf("none", "primary", "auxiliary") &&
            (!imageOnly || vision == "primary"), "fixture_configuration_invalid")
    }

    private fun authenticatedBinding(): List<Any> {
        requireSafe(Looper.myLooper() != Looper.getMainLooper(), "native_status_must_not_block_ui")
        val bridge = Python.getInstance().getModule("android_bridge")
        val identity = JSONObject(bridge.callAttr("identity_status").toString())
        val governance = JSONObject(bridge.callAttr("governance_status").toString())
        requireSafe(identity.optBoolean("authenticated") && identity.optBoolean("formal_ready") &&
            !identity.optBoolean("backup_confirmation_required"), "authenticated_identity_required")
        requireSafe(governance.has("beichen_core_enabled") && !governance.getBoolean("beichen_core_enabled"), "core_must_remain_disabled")
        return listOf("identity_directory", "formal_person_id", "workspace_database_key", "native_principal_id",
            "auth_session_id", "generation", "device_id").map { identity.get(it) }
    }

    private fun imageScope(): String {
        val target = instrumentation.targetContext
        return when {
            target.checkSelfPermission(Manifest.permission.READ_MEDIA_IMAGES) == PackageManager.PERMISSION_GRANTED -> "all_images"
            target.checkSelfPermission(Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED) == PackageManager.PERMISSION_GRANTED -> "selected_images"
            else -> "none"
        }
    }

    private fun requestImagesThroughUserUi() {
        main { clickTag("device:grant-images") }
        var systemSeen = false
        await(USER_IMAGE_WAIT_MS, "image_authorization_user_timeout") {
            val root = testAutomation.rootInActiveWindow
            val pkg = root?.packageName?.toString().orEmpty()
            if (pkg in PERMISSION_PACKAGES) { systemSeen = true; rememberSystem(root!!) }
            if (systemSeen && imageScope() != "none") return@await true
            requireSafe(!systemSeen || pkg != instrumentation.targetContext.packageName, "image_authorization_denied_or_cancelled")
            false
        }
    }

    private fun grants(): List<Grant> = instrumentation.targetContext.contentResolver.persistedUriPermissions
        .map { Grant(it.uri, it.isReadPermission, it.isWritePermission) }

    private fun fixtureGrant(grant: Grant): Boolean {
        val uri = grant.uri
        if (uri.scheme != "content" || !DocumentsContract.isTreeUri(uri)) return false
        val document = DocumentsContract.getTreeDocumentId(uri)
        return when (uri.authority) {
            "com.android.externalstorage.documents" -> document == "primary:Download/$directoryName"
            "com.android.providers.downloads.documents" -> document == "raw:/storage/emulated/0/Download/$directoryName"
            else -> false
        }
    }

    private fun authorizeFixtureTree() {
        await(UI_WAIT_MS, "system_tree_picker_missing") { documentRootOrNull() != null }
        var root = documentRoot()
        if (!fixturePath(root)) {
            if (!downloadsPath(root)) {
                var downloads = clickableText(root, DOWNLOAD_LABELS)
                if (downloads == null) {
                    val menu = nodes(root).singleOrNull { it.isEnabled && it.isClickable &&
                        it.contentDescription?.toString() in ROOT_LABELS }
                        ?: throw Failure("documentsui_roots_control_missing")
                    clickSystem(menu, "documentsui_roots_not_clicked")
                    await(UI_WAIT_MS, "documentsui_downloads_root_missing") {
                        clickableText(documentRoot(), DOWNLOAD_LABELS) != null
                    }
                    downloads = clickableText(documentRoot(), DOWNLOAD_LABELS)
                }
                clickSystem(downloads ?: throw Failure("documentsui_downloads_root_missing"), "documentsui_downloads_not_clicked")
                await(UI_WAIT_MS, "documentsui_downloads_path_unproven") { downloadsPath(documentRoot()) }
            }
            await(UI_WAIT_MS, "fixture_directory_row_missing") { clickableText(documentRoot(), setOf(directoryName)) != null }
            root = documentRoot()
            requireSafe(downloadsPath(root), "fixture_parent_not_downloads")
            clickSystem(clickableText(root, setOf(directoryName)) ?: throw Failure("fixture_directory_row_missing"),
                "fixture_directory_row_not_clicked")
            await(UI_WAIT_MS, "fixture_directory_breadcrumb_unproven") { fixturePath(documentRoot()) }
        }
        root = documentRoot()
        requireSafe(fixturePath(root), "fixture_directory_breadcrumb_unproven")
        val select = clickableText(root, SELECT_LABELS) ?: throw Failure("system_use_fixture_folder_missing")
        clickSystem(select, "system_use_fixture_folder_not_clicked")
        await(UI_WAIT_MS, "system_tree_confirmation_missing") {
            val active = documentRoot()
            nodes(active).any { it.text?.toString()?.contains(directoryName) == true } && clickableText(active, ALLOW_LABELS) != null
        }
        root = documentRoot()
        requireSafe(nodes(root).any { it.text?.toString()?.contains(directoryName) == true }, "system_tree_confirmation_target_unproven")
        clickSystem(clickableText(root, ALLOW_LABELS) ?: throw Failure("system_tree_allow_missing"), "system_tree_allow_not_clicked")
        await(UI_WAIT_MS, "fixture_tree_callback_unconfirmed") {
            val active = testAutomation.rootInActiveWindow
            val returned = active?.packageName?.toString() == instrumentation.targetContext.packageName
            if (!returned) active?.let(::rememberSystem)
            returned && grants().any { fixtureGrant(it) && it.read && !it.write }
        }
    }

    private fun breadcrumbs(root: AccessibilityNodeInfo): List<String> = nodes(root)
        .filter { it.viewIdResourceName == root.packageName.toString() + ":id/breadcrumb_text" && it.isVisibleToUser }
        .mapNotNull { it.text?.toString() }

    private fun downloadsPath(root: AccessibilityNodeInfo): Boolean = breadcrumbs(root).lastOrNull() in DOWNLOAD_LABELS

    private fun fixturePath(root: AccessibilityNodeInfo): Boolean {
        val values = breadcrumbs(root)
        return values.size >= 2 && values.last() == directoryName && values[values.lastIndex - 1] in DOWNLOAD_LABELS
    }

    private fun documentRootOrNull(): AccessibilityNodeInfo? {
        val root = testAutomation.rootInActiveWindow ?: return null
        val pkg = root.packageName?.toString().orEmpty()
        if (pkg in DOCUMENT_PACKAGES) { pickerSeen = true; rememberSystem(root); return root }
        requireSafe(!pickerSeen || pkg != instrumentation.targetContext.packageName, "system_tree_picker_cancelled")
        return null
    }

    private fun documentRoot(): AccessibilityNodeInfo = documentRootOrNull() ?: throw Failure("system_tree_picker_surface_changed")

    private fun nodes(root: AccessibilityNodeInfo): List<AccessibilityNodeInfo> {
        val pending = ArrayDeque<AccessibilityNodeInfo>()
        val result = ArrayList<AccessibilityNodeInfo>()
        pending.add(root)
        while (pending.isNotEmpty()) {
            requireSafe(result.size < NODE_LIMIT, "system_accessibility_budget_exceeded")
            val node = pending.removeFirst()
            result.add(node)
            for (index in 0 until node.childCount) node.getChild(index)?.let(pending::addLast)
        }
        return result
    }

    private fun clickableText(root: AccessibilityNodeInfo, labels: Set<String>): AccessibilityNodeInfo? {
        val candidates = nodes(root).filter { it.isVisibleToUser && it.text?.toString() in labels }.mapNotNull { node ->
            var target: AccessibilityNodeInfo? = node
            repeat(5) {
                val value = target ?: return@mapNotNull null
                if (value.isClickable && value.isEnabled && value.isVisibleToUser) return@mapNotNull value
                target = value.parent
            }
            null
        }.distinct()
        requireSafe(candidates.size <= 1, "system_named_control_ambiguous")
        return candidates.singleOrNull()
    }

    private fun clickSystem(node: AccessibilityNodeInfo, code: String) {
        requireSafe(node.packageName?.toString() in DOCUMENT_PACKAGES && node.isEnabled && node.isVisibleToUser &&
            node.isClickable && node.performAction(AccessibilityNodeInfo.ACTION_CLICK), code)
    }

    private fun rememberSystem(root: AccessibilityNodeInfo) {
        val pkg = root.packageName?.toString().orEmpty()
        if (pkg !in DOCUMENT_PACKAGES && pkg !in PERMISSION_PACKAGES) return
        lastSystemPackage = pkg
        val visible = nodes(root)
        val ids = visible.mapNotNull { it.viewIdResourceName }.filter {
            Regex("(?:android|" + Regex.escape(pkg) + "):id/[A-Za-z0-9_]{1,80}").matches(it)
        }.distinct().sorted().take(32)
        val crumbs = visible.filter { it.viewIdResourceName == "$pkg:id/breadcrumb_text" }.mapNotNull { it.text?.toString() }
        diagnostics = JSONObject().put("system_package", pkg).put("visible_resource_ids", JSONArray(ids))
            .put("downloads_breadcrumb_visible", crumbs.any { it in DOWNLOAD_LABELS })
            .put("fixture_breadcrumb_visible", crumbs.any { it == directoryName })
            .put("fixture_direct_child_path_verified", crumbs.size >= 2 && crumbs.last() == directoryName &&
                crumbs[crumbs.lastIndex - 1] in DOWNLOAD_LABELS)
            .put("fixture_named_row_visible", visible.any { it.text?.toString() == directoryName })
    }

    private fun controlledAudit(value: JSONObject, run: String): JSONObject {
        val booleans = listOf("ok", "completed", "waiting", "identity_scope_verified", "original_catalog_caller_grants_verified",
            "fixture_only_content_reads_verified",
            "model_understanding_evaluated", "denial_requested", "precise_denial_verified", "primary_image_input_verified",
            "auxiliary_route_completed", "auxiliary_caption_projected", "auxiliary_image_input_verified",
            "primary_reply_text_observed", "primary_reply_excerpt_truncated")
        val counts = listOf("device_tool_count", "pending_tool_count", "same_run_resource_links", "required_operation_count",
            "observed_required_operation_count", "mutating_or_consuming_calls")
        val allowed = (booleans + counts + listOf("error_code", "gap_code", "run_id", "run_status", "device_execution_ids",
            "rejection_codes", "fixture_checks", "fixture_checks_requested", "primary_reply_excerpt")).toSet()
        requireSafe(value.keys().asSequence().all { it in allowed }, "audit_summary_shape_invalid")
        val safe = JSONObject()
        for (key in booleans) if (value.has(key)) {
            requireSafe(value.get(key) is Boolean, "audit_summary_shape_invalid")
            safe.put(key, value.getBoolean(key))
        }
        for (key in counts) if (value.has(key)) {
            val count = value.get(key)
            requireSafe(count is Int && count in 0..64 && (key != "mutating_or_consuming_calls" || count == 0),
                "audit_summary_shape_invalid")
            safe.put(key, count)
        }
        for (key in listOf("error_code", "gap_code")) if (value.has(key)) {
            val code = value.getString(key)
            requireSafe(code.isEmpty() || Regex("registered_device_read\\.[a-z_]{1,100}").matches(code), "audit_summary_shape_invalid")
            safe.put(key, code)
        }
        if (value.has("run_id")) {
            requireSafe(value.getString("run_id") == run, "audit_run_binding_invalid")
            safe.put("run_id", run)
        }
        if (value.has("run_status")) {
            val status = value.getString("run_status")
            requireSafe(status in setOf("created", "pending", "running", "waiting", "completed", "failed", "cancelled", "timed_out"),
                "audit_summary_shape_invalid")
            safe.put("run_status", status)
        }
        if (value.has("device_execution_ids")) {
            val ids = value.getJSONArray("device_execution_ids")
            requireSafe(ids.length() <= 64 && (0 until ids.length()).all { Regex("exec_[0-9a-f]{32}").matches(ids.getString(it)) },
                "audit_summary_shape_invalid")
            safe.put("device_execution_ids", ids)
        }
        if (value.has("rejection_codes")) {
            requireSafe(value.getJSONArray("rejection_codes").length() == 0, "unexpected_denial_in_fixture_audit")
            safe.put("rejection_codes", JSONArray())
        }
        for (key in listOf("fixture_checks", "fixture_checks_requested")) if (value.has(key)) {
            val checks = value.getJSONObject(key)
            requireSafe(checks.keys().asSequence().toSet() == FIXTURE_CHECKS.toSet() && FIXTURE_CHECKS.all { checks.get(it) is Boolean },
                "audit_summary_shape_invalid")
            safe.put(key, JSONObject().also { output -> FIXTURE_CHECKS.forEach { output.put(it, checks.getBoolean(it)) } })
        }
        if (value.has("primary_reply_excerpt")) {
            val reply = value.getString("primary_reply_excerpt")
            requireSafe(imageOnly && vision == "primary" && reply.isNotBlank() &&
                reply.codePointCount(0, reply.length) <= 512 && value.optBoolean("primary_reply_text_observed"),
                "audit_summary_shape_invalid")
            safe.put("primary_reply_excerpt", reply)
        }
        safe.put("visual_route_requested", vision).put("cross_run_validated", false).put("revocation_validated", false)
        return safe
    }

    private fun failure(code: String): JSONObject = permissionReport.put("ok", false)
        .put("error_code", "registered_device_driver.$code").put("last_system_package", lastSystemPackage)
        .put("system_ui_diagnostics", diagnostics)

    private fun descendants(view: View): Sequence<View> = sequence {
        yield(view)
        if (view is ViewGroup) for (index in 0 until view.childCount) yieldAll(descendants(view.getChildAt(index)))
    }

    private fun findTag(tag: String): View? = descendants(current().window.decorView).singleOrNull { it.isShown && it.tag == tag }

    private fun clickTag(tag: String) {
        val view = findTag(tag) ?: throw Failure("native_ui_control_missing")
        requireSafe(view.isEnabled && view.performClick(), "native_ui_command_not_enabled")
    }

    private fun <T> main(block: () -> T): T {
        val result = AtomicReference<T>()
        onMain { result.set(block()) }
        return result.get()
    }

    private fun await(timeoutMs: Long, code: String, condition: () -> Boolean) {
        requireSafe(timeoutMs in 1L..USER_IMAGE_WAIT_MS, "invalid_ui_wait_bound")
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        while (SystemClock.elapsedRealtime() < deadline) {
            if (condition()) return
            SystemClock.sleep(250)
        }
        throw Failure(code)
    }

    private fun requireSafe(value: Boolean, code: String) { if (!value) throw Failure(code) }
}
