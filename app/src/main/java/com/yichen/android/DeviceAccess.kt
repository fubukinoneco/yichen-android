package com.yichen.android

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.ContentUris
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.os.CancellationSignal
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.provider.Settings
import android.view.ViewGroup
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.TextView
import java.util.concurrent.Executors

/** System grants only. Agent authorization remains a separate business gate. */
internal class DeviceAccess(private val activity: Activity, private val profile: () -> UiDisplayProfile,
    private val authenticated: () -> Boolean, private val identitySession: () -> String) {
    companion object {
        const val IMAGE_PERMISSION_REQUEST = 1801
        const val DIRECTORY_REQUEST = 1802
        private const val PAGE_SIZE = 50
    }
    private val startupGuide = DevicePermissionStartupGuide(activity, profile)
    private val worker = Executors.newSingleThreadExecutor()
    @Volatile private var disposed = false
    private var dialog: AlertDialog? = null
    private var guideDialog: AlertDialog? = null
    private var guideSession: String? = null
    private val requestHistory = activity.getSharedPreferences("device_permission_requests", Activity.MODE_PRIVATE)
    private var permissionNotice: TextView? = null
    private var imagesButton: Button? = null
    private var directoryNotice: TextView? = null
    private var controlNotice: TextView? = null
    private var querying = false
    private var pendingPermission = false
    private var pendingDirectorySession: String? = null
    private var pendingDirectoryWrite = false
    private var pendingWorkspaceDirectory = false
    private var pendingDirectoryTree: Uri? = null
    private var pendingWorkspaceEpoch = 0L
    @Volatile private var readBackend: MobileDeviceReadBackend? = null
    @Volatile private var workspaceStorage: MobileWorkspaceStorage? = null

    fun close() {
        disposed = true
        readBackend = null
        workspaceStorage = null
        guideDialog?.dismiss(); guideDialog = null
        dialog?.dismiss()
        worker.shutdownNow()
    }

    internal fun bindReadBackend(backend: MobileDeviceReadBackend) { if (!disposed) readBackend = backend }

    internal fun unbindReadBackend(backend: MobileDeviceReadBackend) {
        if (readBackend === backend) readBackend = null
    }

    internal fun bindWorkspaceStorage(storage: MobileWorkspaceStorage) { if (!disposed) workspaceStorage = storage }
    internal fun unbindWorkspaceStorage(storage: MobileWorkspaceStorage) {
        if (workspaceStorage === storage) workspaceStorage = null
    }

    fun invalidate() {
        guideSession?.let { DEVICE_PERMISSION_STARTUP_GATE.finish(it) }
        guideDialog?.dismiss(); guideDialog = null; guideSession = null
        dialog?.dismiss(); dialog = null
        pendingDirectorySession = null; pendingDirectoryWrite = false
        pendingWorkspaceDirectory = false; pendingDirectoryTree = null
        readBackend?.invalidate()
    }

    fun guideIfNeeded() {
        if (!available() || dialog?.isShowing == true) return
        // OnDismiss owns cleanup even after the window stops showing.
        if (guideDialog != null) {
            if (guideDialog?.isShowing == true) refresh()
            return
        }
        val session = identitySession()
        if (session.isBlank()) return
        val directoryGranted = workspaceStorage?.workFolderGranted() ?: return
        val pending = DEVICE_PERMISSION_STARTUP_GATE.pending(session)
        if (pending == null && !DEVICE_PERMISSION_STARTUP_GATE.claim()) return
        val imagesGranted = imagesGranted()
        val state = DeviceControlGrantState.read(activity)
        val plan = pending ?: DevicePermissionGuidePolicy.plan(imagesGranted, directoryGranted, state)
        if (!plan.needed) return
        DEVICE_PERMISSION_STARTUP_GATE.begin(session, plan)
        val popup = startupGuide.create(plan, state,
            { available() && identitySession() == session },
            images = { requestImages() }, directory = { chooseWorkFolder() },
            control = { openControlAuthorization(session) })
        popup.setOnDismissListener {
            if (guideDialog === popup) {
                if (!disposed) DEVICE_PERMISSION_STARTUP_GATE.finish(session)
                guideDialog = null; guideSession = null
            }
        }
        guideDialog = popup; guideSession = session
        try { popup.show(); refresh() }
        catch (_: RuntimeException) { if (guideDialog === popup) { guideDialog = null; guideSession = null } }
    }

    private fun imagesGranted(): Boolean? = runCatching {
        granted(Manifest.permission.READ_MEDIA_IMAGES) || granted(Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED)
    }.getOrNull()

    fun imagesState(): String = when {
        granted(Manifest.permission.READ_MEDIA_IMAGES) -> "允许读取全部图片"
        granted(Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED) -> "仅允许读取选定图片"
        else -> "未授权相册读取"
    }

    private fun granted(permission: String) = activity.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    fun requestImages(reselect: Boolean = false) {
        if (!available() || pendingPermission) return
        val session = identitySession()
        if (imagesGranted() == true && !reselect) { refresh(); return }
        if (granted(Manifest.permission.READ_MEDIA_IMAGES)) { refresh(); return }
        val shouldExplain = activity.shouldShowRequestPermissionRationale(Manifest.permission.READ_MEDIA_IMAGES)
        if (imagesGranted() == false && requestHistory.getBoolean("images_requested", false) && !shouldExplain) {
            notice("系统可能不再显示相册授权弹窗，请在应用权限中更改。仅选定图片不会开放全部相册。")
            openImageSettings(); return
        }
        if (shouldExplain && guideDialog?.isShowing != true) {
            AlertDialog.Builder(activity).setTitle("相册读取授权")
                .setMessage(activity.getString(R.string.ui_device_guide_images_description))
                .setNegativeButton("取消", null).setPositiveButton("继续授权") { _, _ -> launchImageRequest(session) }.show()
            return
        }
        launchImageRequest(session)
    }

    private fun launchImageRequest(session: String) {
        if (!available() || identitySession() != session || session.isBlank() ||
            pendingPermission || granted(Manifest.permission.READ_MEDIA_IMAGES)) return
        pendingPermission = true
        // Request history only; grants are always checked against Android live state.
        guideDialog?.let { startupGuide.feedback(it, "") }
        refresh()
        try {
            activity.requestPermissions(arrayOf(Manifest.permission.READ_MEDIA_IMAGES,
                Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED), IMAGE_PERMISSION_REQUEST)
            requestHistory.edit().putBoolean("images_requested", true).apply()
        } catch (_: Exception) { pendingPermission = false; refresh(); notice("无法打开系统图片授权") }
    }

    fun permissionResult() {
        pendingPermission = false; readBackend?.invalidate(); refresh()
        if (imagesGranted() == false) notice("相册读取未获授权。可保留其他权限；需要时再授权，或在系统应用权限中更改。")
    }

    private fun openImageSettings() {
        if (!available()) return
        try {
            activity.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${activity.packageName}")))
        } catch (_: RuntimeException) { notice("无法打开应用权限，请在系统设置中查找易辰。") }
    }

    fun requestDirectory(writeAccess: Boolean = true, expectedTree: Uri? = null) {
        if (!available() || pendingDirectorySession != null) return
        pendingDirectorySession = identitySession()
        pendingDirectoryWrite = writeAccess
        pendingDirectoryTree = expectedTree
        refresh()
        try {
            activity.startActivityForResult(Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION or
                    if (writeAccess) Intent.FLAG_GRANT_WRITE_URI_PERMISSION else 0)
                expectedTree?.let { putExtra(DocumentsContract.EXTRA_INITIAL_URI, it) }
            }, DIRECTORY_REQUEST)
        } catch (_: Exception) {
            pendingDirectorySession = null; pendingDirectoryWrite = false
            pendingWorkspaceDirectory = false; pendingDirectoryTree = null
            refresh()
            notice("系统文件选择器不可用")
        }
    }

    fun directoryResult(data: Intent?) {
        val session = pendingDirectorySession
        val writeAccess = pendingDirectoryWrite
        val workspaceDirectory = pendingWorkspaceDirectory
        val expectedTree = pendingDirectoryTree
        val workspaceEpoch = pendingWorkspaceEpoch
        pendingDirectorySession = null
        pendingDirectoryWrite = false
        pendingWorkspaceDirectory = false; pendingDirectoryTree = null
        refresh()
        if (!authenticated() || session == null || session != identitySession() || data?.data == null) return
        if (workspaceDirectory && workspaceStorage?.isSelectionCurrent(session, workspaceEpoch) != true) {
            notice("目录选择所属身份或授权状态已变化，未保存这次系统授权。请重新选择。"); return
        }
        val uri = data.data!!
        if (expectedTree != null && !MobileSafDocuments.sameTree(expectedTree, uri)) {
            notice("请在系统选择器中选择原文件夹补充授权；未保存本次授权，北辰工作文件夹未更改。"); return
        }
        if (uri.scheme != "content" || !DocumentsContract.isTreeUri(uri) ||
            data.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION == 0) {
            notice("未获得目录读取权限"); return
        }
        try {
            val flags = Intent.FLAG_GRANT_READ_URI_PERMISSION or if (writeAccess &&
                data.flags and Intent.FLAG_GRANT_WRITE_URI_PERMISSION != 0) Intent.FLAG_GRANT_WRITE_URI_PERMISSION else 0
            activity.contentResolver.takePersistableUriPermission(uri, flags)
            readBackend?.invalidate()
            val writable = activity.contentResolver.persistedUriPermissions.any {
                MobileSafDocuments.sameTree(it.uri, uri) && it.isReadPermission && it.isWritePermission }
            if (workspaceDirectory) {
                workspaceStorage?.confirmTree(uri, session, workspaceEpoch) { error ->
                    refresh()
                    notice(if (error == null) "北辰工作文件夹已就绪，工作文档和手写日志使用其独立目录。表情库保存在软件内部。"
                        else workspaceError(error))
                }
            } else {
                workspaceStorage?.systemGrantsChanged()
                val workState = if (workspaceStorage?.directoryUiBinding(session)?.tree == null)
                    "北辰工作文件夹尚未设置。" else "北辰工作文件夹未更改。"
                notice(when {
                    writeAccess && !writable -> "原资料文件夹仍只有读取授权。可在“已授权文件夹”详情补充读写。$workState"
                    writeAccess -> "资料文件夹的读写授权已保存。$workState"
                    else -> "资料文件夹的读取授权已保存。$workState"
                })
            }
            refresh()
        } catch (_: Exception) { notice("目录授权未保存，请重新选择") }
    }

    private fun trees() = activity.contentResolver.persistedUriPermissions
        .filter { it.isReadPermission && DocumentsContract.isTreeUri(it.uri) }.map { it.uri }

    internal fun chooseWorkspaceDirectory(storage: MobileWorkspaceStorage, session: String, boundTree: Uri?, selectionEpoch: Long) {
        if (!available() || session != identitySession() || workspaceStorage !== storage || pendingDirectorySession != null) return
        if (boundTree == null || directoryPermission(boundTree)?.let { it.isReadPermission && it.isWritePermission } != true)
            requestWorkspaceDirectory(boundTree, selectionEpoch)
        else showDirectoryDetails(DirectoryEntry(boundTree, DocumentsContract.getTreeDocumentId(boundTree)))
    }

    private fun requestWorkspaceDirectory(expected: Uri?, selectionEpoch: Long) {
        if (!available() || pendingDirectorySession != null) return
        if (workspaceStorage?.isSelectionCurrent(identitySession(), selectionEpoch) != true) {
            notice("当前身份或目录状态已变化，请重新打开文件夹详情。"); return
        }
        pendingWorkspaceDirectory = true; pendingWorkspaceEpoch = selectionEpoch
        requestDirectory(writeAccess = true, expectedTree = expected)
    }

    private fun workspaceError(code: String) = when (code) {
        "system_write_permission_denied" -> "北辰工作文件夹没有写入权限，请到框架权限为原文件夹补充读写授权。原绑定未更改。"
        "directory_name_conflict" -> "beichendata 模块目录存在同名文件、重复目录或名称冲突；未更改已有内容。请先在文件管理器中处理。"
        "scope_changed" -> "当前身份已变化，未继续操作原目录。"
        "safe_update_unsupported" -> "此目录不支持所需的安全文件操作；不会改用无备份覆盖。"
        else -> "北辰工作文件夹暂不可用，请到框架权限检查原文件夹与系统授权（$code）。已有内容未自动迁移或清理。"
    }

    internal fun workspaceInitializationFailed(code: String) { if (available()) notice(workspaceError(code)) }

    private fun directoriesState(): String {
        val permissions = activity.contentResolver.persistedUriPermissions
            .filter { DocumentsContract.isTreeUri(it.uri) && (it.isReadPermission || it.isWritePermission) }
        val binding = workspaceStorage?.directoryUiBinding(identitySession())
        val working = binding?.tree?.let(::directoryPermission)
        val state = when {
            binding == null -> "工作文件夹加载中"
            binding.tree == null -> "未设置北辰工作文件夹"
            working?.isReadPermission == true && working.isWritePermission -> "工作文件夹已读写授权"
            working?.isReadPermission == true -> "工作文件夹只读，待补权"
            else -> "工作文件夹授权已失效"
        }
        return "$state；已授权文件夹 ${permissions.size} 个"
    }

    private fun directoryPermission(tree: Uri) = activity.contentResolver.persistedUriPermissions
        .firstOrNull { MobileSafDocuments.sameTree(it.uri, tree) }

    fun refresh() {
        permissionNotice?.let { UiSemantics.status(it, profile(), imagesState(),
            if (imagesGranted() == true) UiSemantics.Tone.SUCCESS else UiSemantics.Tone.ATTENTION) }
        imagesButton?.text = when {
            granted(Manifest.permission.READ_MEDIA_IMAGES) -> "更改图片读取范围"
            granted(Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED) -> "重新选择授权图片"
            else -> "授权图片读取"
        }
        directoryNotice?.let { UiSemantics.status(it, profile(), directoriesState(),
            if (runCatching { trees().isNotEmpty() }.getOrDefault(false)) UiSemantics.Tone.INFO else UiSemantics.Tone.NEUTRAL) }
        imagesButton?.isEnabled = !pendingPermission
        if (controlNotice == null && guideDialog == null) return
        val controlState = DeviceControlGrantState.read(activity)
        controlNotice?.let { UiSemantics.status(it, profile(), activity.getString(controlState.labelResource()),
            if (controlState.needsSettingsHelp) UiSemantics.Tone.ATTENTION else UiSemantics.Tone.INFO) }
        guideDialog?.let { popup ->
            startupGuide.refresh(popup, imagesState(), imagesGranted(), directoriesState(),
                workspaceStorage?.workFolderGranted(), controlState,
                pendingPermission, pendingDirectorySession != null)
        }
    }

    private fun controlState(): String = activity.getString(DeviceControlGrantState.read(activity).labelResource())

    private fun available() = !disposed && !activity.isFinishing && !activity.isDestroyed && authenticated()

    private fun openControlAuthorization(session: String) {
        if (!available() || identitySession() != session || session.isBlank()) return
        if (guideDialog?.isShowing == true && !DeviceControlGrantState.read(activity).needsSettingsHelp) {
            refresh(); return
        }
        try {
            activity.startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        } catch (_: ActivityNotFoundException) {
            notice(activity.getString(R.string.ui_device_control_settings_unavailable))
        } catch (_: SecurityException) {
            notice(activity.getString(R.string.ui_device_control_settings_unavailable))
        } catch (_: RuntimeException) {
            notice(activity.getString(R.string.ui_device_control_settings_unavailable))
        }
    }

    private fun showControlAuthorization() {
        if (!available() || dialog?.isShowing == true || guideDialog != null) return
        val session = identitySession()
        if (session.isBlank()) return
        val state = DeviceControlGrantState.read(activity)
        if (state != DeviceControlGrantState.NOT_GRANTED) {
            openControlAuthorization(session)
            return
        }
        val popup = startupGuide.create(DevicePermissionGuidePlan(false, false, true),
            state, { available() && identitySession() == session },
            images = {}, directory = {}, control = { openControlAuthorization(session) },
            laterLabel = R.string.ui_device_guide_cancel)
        popup.setOnDismissListener { if (guideDialog === popup) guideDialog = null }
        guideDialog = popup
        try { popup.show(); refresh() }
        catch (_: RuntimeException) { if (guideDialog === popup) guideDialog = null }
    }

    fun build(parent: LinearLayout) {
        permissionNotice = section(parent, "相册", imagesState(), "device:images-state")
        val imageActions = actions(parent)
        imagesButton = button(imageActions, "授权图片读取", "device:grant-images") {
            if (granted(Manifest.permission.READ_MEDIA_IMAGES)) openImageSettings() else requestImages(reselect = true)
        }
        button(imageActions, "浏览已授权相册", "device:browse-images") { showImages(null) }
        directoryNotice = section(parent, "文件目录", directoriesState(), "device:directories-state")
        val directoryActions = actions(parent)
        button(directoryActions, "授权文件夹", "device:grant-directory") { showDirectoryAuthorization() }
        button(directoryActions, "已授权文件夹", "device:browse-directories") { showAuthorizedDirectories() }
        controlNotice = section(parent, "系统权限", controlState(), "device:control-state")
        val systemActions = actions(parent)
        button(systemActions, "手机操作系统授权", "device:accessibility-settings") {
            showControlAuthorization()
        }
        button(systemActions, "打开系统应用权限", "device:system-settings") {
            activity.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${activity.packageName}")))
        }
        refresh()
    }

    private data class Entry(val id: String, val name: String, val directory: Boolean = false, val detailName: String? = null)
    private data class DirectoryEntry(val tree: Uri, val name: String)

    private fun chooseWorkFolder() {
        if (workspaceStorage?.requestDirectorySelection(identitySession()) != true)
            notice("请先完成当前身份加载，再到框架权限授权北辰工作文件夹。永久内容不会改用内部缓存。")
    }

    private fun showDirectoryAuthorization() {
        if (!available() || pendingDirectorySession != null) return
        val session = identitySession()
        val storage = workspaceStorage
        val binding = storage?.directoryUiBinding(session)
            ?: run { notice("工作文件夹状态正在加载，请稍后重试。"); return }
        val body = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        val options = RadioGroup(activity).apply { orientation = RadioGroup.VERTICAL }
        val work = RadioButton(activity).apply {
            id = android.view.View.generateViewId()
            text = if (binding.tree == null) "北辰工作文件夹（读写）" else "更换北辰工作文件夹（读写）"
            tag = "device:directory-purpose-work"
            SettingsLayout.text(this, profile(), 15); minimumHeight = dp(48)
        }
        val reference = RadioButton(activity).apply {
            id = android.view.View.generateViewId(); text = "额外资料文件夹（只读）"
            tag = "device:directory-purpose-reference"
            SettingsLayout.text(this, profile(), 15); minimumHeight = dp(48)
        }
        options.addView(work); options.addView(reference)
        options.check(if (binding.tree == null) work.id else reference.id)
        body.addView(options)
        binding.tree?.let { tree ->
            body.addView(UiSemantics.labelValue(activity, profile(), "当前北辰工作文件夹",
                "${DocumentsContract.getTreeDocumentId(tree)}\n更换工作文件夹不会迁移或删除原目录内容。"))
        }
        dialog = AlertDialog.Builder(activity).setTitle("授权文件夹")
            .setView(SettingsLayout.dialogContent(activity, body)).setNegativeButton("取消", null)
            .setPositiveButton("选择文件夹") { _, _ ->
                if (workspaceStorage !== storage || !available() || identitySession() != session ||
                    !storage.isSelectionCurrent(session, binding.epoch)) {
                    notice("当前身份或目录状态已变化，请重新打开授权入口。"); return@setPositiveButton
                }
                if (work.isChecked) requestWorkspaceDirectory(null, binding.epoch)
                else requestDirectory(writeAccess = false)
            }.create().also { it.show() }
    }

    private fun directoryName(tree: Uri): String = runCatching {
        val root = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        activity.contentResolver.query(root, arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0)?.takeIf { name -> name.isNotBlank() && name.none(Char::isISOControl) } else null
        }
    }.getOrNull() ?: DocumentsContract.getTreeDocumentId(tree)

    private fun directoryGrantState(tree: Uri): String {
        val permission = directoryPermission(tree)
        return when {
            permission?.isReadPermission == true && permission.isWritePermission -> "系统读写授权"
            permission?.isReadPermission == true -> "系统只读授权"
            permission?.isWritePermission == true -> "仅有写入授权，缺少读取"
            else -> "系统授权已失效"
        }
    }

    private fun showAuthorizedDirectories(offset: Int = 0) {
        if (!available()) return
        val session = identitySession()
        val binding = workspaceStorage?.directoryUiBinding(session)
            ?: run { notice("工作文件夹状态正在加载，请稍后重试。"); return }
        val roots = ArrayList<Uri>()
        activity.contentResolver.persistedUriPermissions.filter {
            DocumentsContract.isTreeUri(it.uri) && (it.isReadPermission || it.isWritePermission)
        }.forEach { permission -> if (roots.none { MobileSafDocuments.sameTree(it, permission.uri) }) roots.add(permission.uri) }
        binding.tree?.let { tree -> if (roots.none { MobileSafDocuments.sameTree(it, tree) }) roots.add(tree) }
        query("已授权文件夹", {
            roots.drop(offset).take(PAGE_SIZE + 1).map { tree ->
                val name = directoryName(tree)
                val role = if (binding.tree?.let { MobileSafDocuments.sameTree(it, tree) } == true)
                    "北辰工作文件夹" else "资料文件夹"
                Entry(tree.toString(), "$name\n${directoryGrantState(tree)} · $role", detailName = name)
            }
        }, { entry -> showDirectoryDetails(DirectoryEntry(Uri.parse(entry.id), entry.detailName ?: entry.name)) },
            { showAuthorizedDirectories(offset + PAGE_SIZE) })
    }

    private fun showDirectoryDetails(entry: DirectoryEntry) {
        if (!available() || pendingDirectorySession != null) return
        val session = identitySession()
        val storage = workspaceStorage
        val binding = storage?.directoryUiBinding(session)
            ?: run { notice("工作文件夹状态正在加载，请稍后重试。"); return }
        val isWork = binding.tree?.let { MobileSafDocuments.sameTree(it, entry.tree) } == true
        val permission = directoryPermission(entry.tree)
        val readable = permission?.isReadPermission == true
        val writable = readable && permission?.isWritePermission == true
        fun current(): Boolean {
            if (workspaceStorage === storage && available() && identitySession() == session &&
                storage.isSelectionCurrent(session, binding.epoch)) return true
            notice("当前身份或目录状态已变化，请重新打开文件夹详情。"); return false
        }
        val body = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
        body.addView(UiSemantics.labelValue(activity, profile(), "系统授权", directoryGrantState(entry.tree)))
        body.addView(UiSemantics.labelValue(activity, profile(), "用途", if (isWork) "北辰工作文件夹" else "资料文件夹"))
        body.addView(UiSemantics.labelValue(activity, profile(), "范围", DocumentsContract.getTreeDocumentId(entry.tree)))
        if (!isWork && binding.tree != null) body.addView(UiSemantics.labelValue(activity, profile(), "当前北辰工作文件夹",
            "${DocumentsContract.getTreeDocumentId(binding.tree)}\n设为工作文件夹会更换当前目录；原内容不迁移、不删除。"))
        val commands = actions(body)
        if (readable) button(commands, "浏览", "device:directory-browse") {
            if (current()) { dialog?.dismiss(); showDirectory(entry.tree, DocumentsContract.getTreeDocumentId(entry.tree), 0) }
        }
        if (!writable) button(commands, if (isWork) "补充读写授权" else "仅补充资料目录读写", "device:directory-write") {
            if (current()) {
                dialog?.dismiss()
                if (isWork) requestWorkspaceDirectory(entry.tree, binding.epoch)
                else requestDirectory(writeAccess = true, expectedTree = entry.tree)
            }
        }
        if (!isWork) button(commands, if (writable) "用作北辰工作文件夹" else "设为工作文件夹并补充读写", "device:directory-use-workspace") {
            if (current()) {
                dialog?.dismiss()
                if (!writable) requestWorkspaceDirectory(entry.tree, binding.epoch)
                else storage.confirmTree(entry.tree, session, binding.epoch) { error ->
                    refresh(); notice(if (error == null) "北辰工作文件夹已设置。原目录内容未迁移或删除。" else workspaceError(error))
                }
            }
        }
        if (permission != null && (permission.isReadPermission || permission.isWritePermission))
            button(commands, "撤销授权", "device:revoke-directories") {
                if (current()) {
                    dialog?.dismiss()
                    dialog = AlertDialog.Builder(activity).setTitle("撤销文件夹授权")
                        .setMessage("撤销“${entry.name}”的系统授权？文件不会删除，北辰工作文件夹绑定也不会被自动替换。")
                        .setNegativeButton("取消", null).setPositiveButton("撤销授权") { _, _ ->
                            if (!current()) return@setPositiveButton
                            val live = directoryPermission(entry.tree)
                            if (live == null) { notice("此文件夹当前没有可撤销的系统授权。"); return@setPositiveButton }
                            try {
                                val flags = (if (live.isReadPermission) Intent.FLAG_GRANT_READ_URI_PERMISSION else 0) or
                                    (if (live.isWritePermission) Intent.FLAG_GRANT_WRITE_URI_PERMISSION else 0)
                                activity.contentResolver.releasePersistableUriPermission(live.uri, flags)
                                readBackend?.invalidate(); storage.systemGrantsChanged(); refresh()
                                notice("文件夹授权已撤销，原文件保留。")
                            } catch (_: Exception) { notice("撤销失败，请在系统设置中检查。"); refresh() }
                        }.create().also { it.show() }
                }
            }
        dialog = AlertDialog.Builder(activity).setTitle(entry.name).setView(SettingsLayout.dialogContent(activity, body))
            .setNegativeButton("关闭", null).create().also { it.show() }
    }

    private fun showImages(before: Long?) {
        if (!authenticated()) return
        if (!granted(Manifest.permission.READ_MEDIA_IMAGES) && !granted(Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED)) {
            requestImages(); return
        }
        query("已授权图片", {
            val rows = ArrayList<Entry>()
            val args = Bundle().apply {
                putString(android.content.ContentResolver.QUERY_ARG_SQL_SORT_ORDER, "${MediaStore.Images.Media._ID} DESC")
                putInt(android.content.ContentResolver.QUERY_ARG_LIMIT, PAGE_SIZE + 1)
                if (before != null) {
                    putString(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION, "${MediaStore.Images.Media._ID} < ?")
                    putStringArray(android.content.ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS, arrayOf(before.toString()))
                }
            }
            activity.contentResolver.query(MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
                arrayOf(MediaStore.Images.Media._ID, MediaStore.Images.Media.DISPLAY_NAME), args, CancellationSignal())?.use { cursor ->
                while (rows.size <= PAGE_SIZE && cursor.moveToNext()) rows.add(Entry(cursor.getLong(0).toString(), cursor.getString(1) ?: "图片"))
            }
            rows
        }, { entry -> preview(ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, entry.id.toLong())) },
            { rows -> showImages(rows[PAGE_SIZE - 1].id.toLong()) })
    }

    private fun showDirectory(tree: Uri, documentId: String, offset: Int) {
        query("文件目录", {
            val rows = ArrayList<Entry>()
            val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, documentId)
            activity.contentResolver.query(children, arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE), null, null, null)?.use { cursor ->
                if (offset > 0) cursor.moveToPosition(offset - 1)
                while (rows.size <= PAGE_SIZE && cursor.moveToNext()) rows.add(Entry(cursor.getString(0),
                    cursor.getString(1) ?: "文件", cursor.getString(2) == DocumentsContract.Document.MIME_TYPE_DIR))
            }
            rows
        }, { entry ->
            if (entry.directory) showDirectory(tree, entry.id, 0)
            else notice(entry.name)
        }, { showDirectory(tree, documentId, offset + PAGE_SIZE) })
    }

    private fun query(title: String, load: () -> List<Entry>, choose: (Entry) -> Unit, next: (List<Entry>) -> Unit) {
        if (!authenticated() || disposed || querying) return
        val session = identitySession()
        querying = true
        worker.execute {
            val result = runCatching(load)
            activity.runOnUiThread {
                querying = false
                if (disposed || !authenticated() || session != identitySession() || activity.isFinishing) return@runOnUiThread
                refresh()
                val rows = result.getOrNull()
                if (rows == null) { notice("无法读取，请检查当前系统授权"); return@runOnUiThread }
                val visible = rows.take(PAGE_SIZE)
                val names = visible.map { if (it.directory) "▸ ${it.name}" else it.name }.toMutableList()
                if (rows.size > PAGE_SIZE) names.add("下一页")
                val builder = AlertDialog.Builder(activity).setTitle(title).setNegativeButton("关闭", null)
                if (rows.isEmpty()) builder.setMessage("此范围暂无内容")
                else builder.setItems(names.toTypedArray()) { _, index -> if (index < visible.size) choose(visible[index]) else next(rows) }
                dialog = builder.create().also { it.show() }
            }
        }
    }

    private fun preview(uri: Uri) {
        if (!authenticated() || disposed || querying) return
        val session = identitySession()
        querying = true
        worker.execute {
            val bitmap = runCatching { activity.contentResolver.loadThumbnail(uri, android.util.Size(720, 720), CancellationSignal()) }.getOrNull()
            activity.runOnUiThread {
                querying = false
                if (disposed || !authenticated() || session != identitySession() || activity.isFinishing) { bitmap?.recycle(); return@runOnUiThread }
                if (bitmap == null) { notice("图片读取失败，请检查授权"); return@runOnUiThread }
                val image = ImageView(activity).apply { setImageBitmap(bitmap); adjustViewBounds = true }
                dialog = AlertDialog.Builder(activity).setView(image).setNegativeButton("关闭", null).create().also {
                    it.setOnDismissListener { image.setImageDrawable(null); bitmap.recycle() }; it.show()
                }
            }
        }
    }

    private fun section(parent: LinearLayout, title: String, state: String, key: String): TextView {
        val heading = SettingsActionRow(activity, profile()).apply {
            gravity = android.view.Gravity.CENTER_VERTICAL
            setPadding(0, dp(profile().spacing(16)), 0, dp(profile().spacing(6)))
        }
        heading.addView(TextView(activity).apply {
            text = title
            UiSemantics.section(this, profile())
            setPadding(0, 0, 0, 0)
        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        val status = TextView(activity).apply { text = state; tag = key }
        heading.addView(status, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        parent.addView(heading)
        return status
    }

    private fun actions(parent: LinearLayout) = SettingsActionRow(activity, profile()).also { parent.addView(it) }
    private fun button(parent: LinearLayout, value: String, key: String, action: () -> Unit): Button {
        val result = Button(activity).apply {
            text = value; tag = key
            SettingsLayout.command(this, profile(), role = if (key == "device:revoke-directories")
                UiSemantics.CommandRole.DANGER else UiSemantics.CommandRole.SECONDARY)
            setOnClickListener { if (authenticated()) action() }
        }
        parent.addView(result, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        return result
    }
    private fun notice(value: String) {
        if (disposed || activity.isFinishing) return
        guideDialog?.takeIf { it.isShowing }?.let { startupGuide.feedback(it, value); return }
        dialog = AlertDialog.Builder(activity).setMessage(value).setPositiveButton("确定", null).create().also { it.show() }
    }
    private fun dp(value: Int) = (value * activity.resources.displayMetrics.density).toInt()
}
