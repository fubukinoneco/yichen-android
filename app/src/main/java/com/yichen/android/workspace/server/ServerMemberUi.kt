package com.yichen.android.workspace.server

import com.yichen.android.workspace.OnlineSessionListView
import com.yichen.android.workspace.OnlineSessionTarget
import com.yichen.android.workspace.onlineDirectoryRow

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.Editable
import android.text.InputFilter
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.ProgressBar
import com.yichen.android.ChatAppearanceValues
import com.yichen.android.ChatChrome
import com.yichen.android.CircularAvatarView
import com.yichen.android.Palette
import com.yichen.android.R
import com.yichen.android.SettingsActionRow
import com.yichen.android.SettingsLayout
import com.yichen.android.UiDisplayProfile
import com.yichen.android.RemoteMessageContentView
import com.yichen.android.RemoteMessageMediaLoader
import com.yichen.android.RemoteMessageSaver
import com.yichen.android.RemoteConversationFilePicker
import com.yichen.android.FrameworkStickerLauncher
import com.yichen.android.workspace.WorkspaceAvatarCache
import java.text.DateFormat
import java.util.Date
import org.json.JSONObject

/** Lazy native Human surface. No Web/model bridge, fabricated local history or management controls. */
internal class ServerMemberUi(private val context: Context, private val owner: ServerMemberOwner,
    private val profile: UiDisplayProfile, private val back: () -> Unit, private val openHome: () -> Unit,
    private val changed: () -> Unit = {}, private val openWorkspaces: (() -> Unit)? = null,
    private val loadMedia: RemoteMessageMediaLoader? = null,
    private val openStickers: FrameworkStickerLauncher? = null,
    private val pickFiles: RemoteConversationFilePicker? = null, private val saveMedia: RemoteMessageSaver? = null,
    private val openDrawer: (() -> Unit)? = null, private val closeDrawer: () -> Unit = {},
    private val openLocal: () -> Unit = {}) {
    val view = column().apply { tag = "page:server_member"; setBackgroundColor(Palette.background) }
    val directoryView = column().apply { tag = "server:directory" }
    private val title = label("服务器工作区", 20, true).apply {
        maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
    }
    private val source = label("", 13).apply {
        maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END; setTextColor(Palette.muted)
    }
    private val refreshStatus = ProgressBar(context, null, android.R.attr.progressBarStyleSmall).apply {
        isIndeterminate = true; visibility = View.GONE; contentDescription = "正在刷新"
        indeterminateTintList = ColorStateList.valueOf(Palette.accent)
    }
    private val refresh = icon(R.drawable.ic_ui_refresh, "刷新") {
        if (owner.snapshot().session != null) owner.refreshProjection(latest = true) else owner.refresh(true)
    }
    private val disconnect = icon(R.drawable.ic_ui_x, "断开连接") { owner.retire(); openLocal() }
    private val status = label("", 13)
    private val content = column()
    private val onlineSessions = OnlineSessionListView(context, profile, { workspaceSource(owner.snapshot()) },
        { "server\u0000${owner.snapshot().identity}\u0000${owner.snapshot().session?.source}" },
        { render() }, owner::onlineSessions, owner::mutateSession, owner::selectOnlineSession)
    private val onlineBack = icon(R.drawable.ic_ui_arrow_left, "返回") { handleBack() }
    private val newSession = icon(R.drawable.ic_ui_plus, "新建会话") { onlineSessions.create() }
    private val sessionMenu = ChatChrome.icon(context, profile, R.drawable.ic_ui_more_vertical, "会话操作").apply {
        setOnClickListener { anchor -> owner.snapshot().selected?.session?.let { onlineSessions.showMenu(anchor, it) } }
    }
    private val scroll = ScrollView(context).apply { isFillViewport = true; addView(content) }
    private val composer = input("消息", false, 4_000).apply {
        tag = "server:composer"
        inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
        ChatChrome.editor(this, profile)
    }
    private val send = ChatChrome.icon(context, profile, R.drawable.ic_ui_arrow_up, "发送", primary = true).apply {
        tag = "server:send"; setOnClickListener { owner.submit() }
    }
    private val stickers = icon(R.drawable.ic_ui_smile, context.getString(R.string.ui_sticker_panel)) {
        val captured = stickerScope()
        if (captured != null) openStickers?.invoke(::stickerScope) { prepared ->
            if (captured == stickerScope()) owner.sendSticker(prepared)
        }
    }.apply { tag = "server:stickers" }
    private val microphone = ChatChrome.unopenedMicrophone(context, profile, "server:microphone")
    private val attachments = icon(R.drawable.ic_ui_plus, "\u6dfb\u52a0\u6587\u4ef6") {
        val captured = owner.outgoingFileScope()
        if (captured != null) pickFiles?.invoke(owner::outgoingFileScope) {
            val error = owner.addFiles(it, captured)
            composer.error = if (error == "server_member.source_changed") "工作区已变化，文件未加入待发送" else error?.let(::notice)
        }
    }.apply { tag = "server:attachment_add" }
    private val fileDraft = column()
    private var renderedFiles = ""
    private val composerRow = ChatChrome.composer(context, profile, composer, leading = listOf(attachments, microphone), trailing = listOf(stickers, send)).apply {
        tag = "server:input-form"
    }
    private var appearance = ChatAppearanceValues()
    private val avatars = WorkspaceAvatarCache()
    private var visible = false
    private var released = false
    private var rendering = false
    private var renderedContent = ""
    private var renderedDirectory = ""
    private var contactIntent = 0L
    private var formScope = ""
    private var connectionForm: LinearLayout? = null
    private var invitationForm: LinearLayout? = null
    private var invitationIdentity: String? = null
    private var joining = false
    private var invitationStage = true
    private var invitationInput: EditText? = null
    private var locatorInput: EditText? = null
    private var accountInput: EditText? = null
    private var passwordInput: EditText? = null
    private var joinPasswordInput: EditText? = null
    private var membersDialog: AlertDialog? = null
    private var workspaceMenu: AlertDialog? = null
    private var workspaceMenuSource = ""
    private var membersRequested = false
    private var membersRevision = ""
    private val mediaContents = mutableListOf<RemoteMessageContentView>()
    private data class MessageRow(val message: ServerMessage, val kind: ServerActorKind,
        val appearance: ChatAppearanceValues, val view: View, val media: List<RemoteMessageContentView>)
    private val messageRows = linkedMapOf<String, MessageRow>()
    private var messageRowsScope = ""
    private val earlierMessages = command("更早消息", R.drawable.ic_ui_chevron_down) { owner.loadMessages(true) }
    private val resolveActions = mutableListOf<Button>()
    private val unobserve: () -> Unit
    init {
        val header = ChatChrome.toolbar(context, profile)
        header.addView(onlineBack, target())
        header.addView(icon(if (openDrawer == null) R.drawable.ic_ui_arrow_left else R.drawable.ic_ui_menu,
            if (openDrawer == null) "返回" else context.getString(R.string.ui_open_drawer)) {
            val open = openDrawer
            if (open != null) open() else if (!handleBack()) back()
        }.apply { tag = if (openDrawer == null) "server:back" else "server:drawer" }, target())
        val identity = column().apply {
            minimumHeight = dp(profile.touchTarget); gravity = Gravity.CENTER_VERTICAL
            setPadding(gap(8), 0, gap(8), 0)
            addView(row().apply {
                gravity = Gravity.CENTER_VERTICAL
                addView(title, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                addView(refreshStatus, LinearLayout.LayoutParams(dp(18), dp(18)).apply { marginStart = gap(6) })
            })
            addView(source)
            contentDescription = "工作区菜单"; isFocusable = true
            setOnClickListener { showWorkspaceMenu() }
        }
        header.addView(identity, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        header.addView(icon(R.drawable.ic_ui_info, "会话成员") { membersRequested = true; owner.loadMembers() }.apply {
            tag = "server:members"
        }, target())
        header.addView(newSession, target())
        header.addView(sessionMenu, target())
        header.addView(icon(R.drawable.ic_ui_home, context.getString(R.string.ui_open_home)) { openHome() }.apply {
            tag = "server:home"
        }, target())
        view.addView(header)
        view.addView(View(context).apply { setBackgroundColor(Palette.divider) },
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(1)))
        status.setPadding(gap(12), gap(4), gap(12), gap(8)); view.addView(status)
        content.setPadding(gap(12), gap(4), gap(12), gap(12))
        view.addView(scroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        view.addView(fileDraft)
        view.addView(composerRow)
        composer.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(value: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(value: CharSequence?, start: Int, before: Int, count: Int) {
                if (!rendering && !released) owner.setDraft(value?.toString().orEmpty())
            }
            override fun afterTextChanged(value: Editable?) = Unit
        })
        unobserve = owner.observe { render() }
    }
    fun setVisible(value: Boolean) {
        if (visible != value) contactIntent++
        visible = value; owner.visible(value)
        if (value) render() else {
            clearSecrets(); membersDialog?.dismiss(); membersDialog = null; membersRequested = false
            workspaceMenu?.dismiss(); workspaceMenu = null
        }
        mediaContents.forEach { it.syncVisibility() }
    }
    fun applyAppearance(value: ChatAppearanceValues) { appearance = value; renderedContent = ""; render() }
    fun showWorkspace() { contactIntent++; joining = false; renderedContent = ""; render() }
    fun showJoinForm() {
        contactIntent++
        val value = owner.snapshot()
        invitationStage = value.session != null || (value.prepared == null && value.registration == null)
        joining = true; renderedContent = ""; render()
    }
    fun handleBack(): Boolean {
        contactIntent++
        if (joining) {
            joining = false; renderedContent = ""; render(); openWorkspaces?.invoke(); return true
        }
        if (owner.snapshot().selected == null) {
            if (!onlineSessions.active()) return false
            onlineSessions.reset(); renderedContent = ""; render(); return true
        }
        membersRequested = false; membersDialog?.dismiss(); membersDialog = null
        owner.backToDirectory(); return true
    }
    fun release() {
        released = true; visible = false; onlineSessions.release(); clearSecrets(); membersDialog?.dismiss(); workspaceMenu?.dismiss(); unobserve(); avatars.release()
        mediaContents.forEach { it.release() }; mediaContents.clear()
        messageRows.clear()
        directoryView.removeAllViews()
    }
    private fun clearSecrets() { passwordInput?.text?.clear(); joinPasswordInput?.text?.clear() }
    private fun render() {
        if (!released) changed()
        if (!visible || released) return
        val value = owner.snapshot()
        if (onlineSessions.title != null && !onlineSessions.active()) onlineSessions.reset()
        val sessionDirectory = !joining && value.selected == null && onlineSessions.active()
        if (joining && !invitationStage && value.session != null) { joining = false; invitationStage = true }
        if (workspaceMenuSource != workspaceSource(value)) { workspaceMenu?.dismiss(); workspaceMenu = null }
        avatars.project("${value.identity}:${value.scopeEpoch}")
        title.text = if (joining) "加入服务器" else value.selected?.title ?: onlineSessions.title ?: value.session?.displayName ?: value.prepared?.displayName ?: value.cachedSourceLabel ?: "服务器工作区"
        onlineBack.visibility = if (onlineSessions.active()) View.VISIBLE else View.GONE
        newSession.visibility = if (sessionDirectory) View.VISIBLE else View.GONE
        sessionMenu.visibility = if (value.selected?.session?.let { it.rename || it.close } == true) View.VISIBLE else View.GONE
        val sourceName = if (joining && invitationStage) null else value.session?.displayName ?: value.prepared?.displayName ?: value.registration?.displayName ?: value.cachedSourceLabel
        source.text = sourceName?.let { "远端 · $it" } ?: ""
        source.visibility = if (sourceName == null) View.GONE else View.VISIBLE
        refresh.isEnabled = !value.busy && !value.refreshing && (value.session != null || value.prepared != null || value.registration != null)
        refreshStatus.visibility = if (value.refreshing) View.VISIBLE else View.GONE
        disconnect.visibility = if (value.session != null || value.prepared != null || value.registration != null || value.cachedSourceLabel != null) View.VISIBLE else View.GONE
        view.findViewWithTag<View>("server:members")?.visibility = if (value.session != null && value.selected?.threadId != null) View.VISIBLE else View.GONE
        val businessStatus = when {
            value.error != null -> if (value.appearanceError != null) "工作区：${notice(value.error)}" else notice(value.error)
            value.identity == null -> "身份尚未就绪"
            value.busy -> "处理中"
            value.cachedSourceLabel != null -> "本机缓存"
            value.registration?.limited == true -> "提交过于频繁，暂未提交申请，请稍后手动重试"
            value.registration != null -> registrationLabel(value.registration.state)
            value.registrationSubmitted && value.session == null -> "申请结果待确认"
            value.session != null -> ""
            else -> "未连接"
        }
        status.text = listOfNotNull(businessStatus.takeIf { it.isNotEmpty() },
            value.appearanceError?.let { "外观同步：${notice(it, appearance = true)}" }).joinToString("\n")
        status.setTextColor(if (value.error != null || value.appearanceError != null) Palette.error else Palette.muted)
        status.visibility = if (status.text.isEmpty()) View.GONE else View.VISIBLE
        composerRow.visibility = if (!joining && value.session != null && value.selected != null) View.VISIBLE else View.GONE
        rendering = true
        if (composer.text.toString() != value.draft) { composer.setText(value.draft); composer.setSelection(composer.length()) }
        rendering = false
        composer.isEnabled = !value.busy && owner.canCompose()
        attachments.isEnabled = !value.busy && owner.outgoingFileScope() != null && pickFiles != null
        val filesKey = value.draftFiles?.json.orEmpty() + workspaceSource(value) + value.selected
        if (filesKey != renderedFiles) {
            composer.error = null
            renderedFiles = filesKey; fileDraft.removeAllViews()
            value.draftFiles?.attachments?.forEach { file ->
                val id = file.getJSONObject("file_ref").getString("file_id")
                val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
                row.addView(label(file.getString("display_name"), 13), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                row.addView(icon(R.drawable.ic_ui_x, "\u79fb\u9664\u6587\u4ef6") { owner.removeFile(id) }, target())
                fileDraft.addView(row)
            }
        }
        fileDraft.visibility = if (!joining && owner.outgoingFileScope() != null && value.draftFiles != null) View.VISIBLE else View.GONE
        stickers.visibility = if (openStickers == null) View.GONE else View.VISIBLE
        stickers.isEnabled = composer.isEnabled && value.identity != null && value.session != null && value.selected != null
        val unresolvedDraft = value.intents.any { it.target == value.selected?.target && it.body == value.draft &&
            it.state in setOf(ServerSendState.UNKNOWN, ServerSendState.ATTEMPTING) }
        send.isEnabled = value.session != null && value.selected != null && composer.isEnabled && (value.draft.isNotBlank() || value.draftFiles != null) && !unresolvedDraft
        val actorKinds = (value.members.map { it.memberId } + value.threads.mapNotNull { it.peerMemberId })
            .distinct().map(owner::contactKind)
        val directoryKey = listOf(value.scopeEpoch, value.identity, value.session?.ownerHandle, value.session?.displayName,
            value.session?.memberDisplayName, value.members, value.guests, value.threads, value.selected,
            value.directoryNext, value.guestsNext, value.threadsNext, value.currentBusinessAccountId,
            value.cachedSource, value.cachedThreads, actorKinds).hashCode().toString()
        if (directoryKey != renderedDirectory) {
            renderedDirectory = directoryKey
            directoryView.removeAllViews()
            if (value.session != null) renderDirectory(value, directoryView)
            else if (value.cachedSourceLabel != null) renderCachedDirectory(value, directoryView)
            else directoryView.addView(label("未连接工作区", 14))
        }
        val readingMessages = !joining && value.selected != null
        val key = if (readingMessages) listOf(value.identity, value.scopeEpoch, value.session?.ownerHandle, value.cachedSource,
            value.selected, value.messages, value.messagesNext, value.intents.filter { it.target == value.selected?.target },
            value.messages.map { owner.actorKind(it.authorMemberId) }, appearance).hashCode().toString() else listOf(value.scopeEpoch, value.session?.ownerHandle, value.prepared?.ownerHandle, value.registration,
            value.savedSources, value.members, value.guests, value.threads, value.selected, value.messages, value.intents,
            value.directoryNext, value.guestsNext, value.threadsNext, value.messagesNext, value.currentBusinessAccountId,
            value.registrationSubmitted, value.cachedSourceLabel, value.cachedThreads, joining, invitationStage, sessionDirectory,
            actorKinds).hashCode().toString()
        if (key != renderedContent) {
            renderedContent = key
            val oldScroll = scroll.scrollY
            if (readingMessages) renderMessages(value) else {
            releaseMessageRows()
            content.removeAllViews()
            if (joining) renderConnection(value)
            else if (sessionDirectory) {
                (onlineSessions.view.parent as? ViewGroup)?.removeView(onlineSessions.view)
                content.addView(onlineSessions.view)
            }
            else if (value.session == null && value.cachedSourceLabel == null) {
                content.addView(label("未连接服务器", 14))
                content.addView(SettingsActionRow(context, profile).apply {
                    addView(command("选择工作区", R.drawable.ic_ui_menu) { openWorkspaces?.invoke() })
                    addView(command("加入服务器", R.drawable.ic_ui_plus) { showJoinForm() })
                })
            }
            else if (value.cachedSourceLabel != null && value.selected == null) renderCachedDirectory(value)
            else renderDirectory(value)
            }
            scroll.post { if (visible && !released) scroll.scrollTo(0, oldScroll) }
        }
        connectionForm?.let { form -> setEnabled(form, !value.busy) }
        if (!readingMessages) setEnabled(content, !value.busy && value.identity != null)
        earlierMessages.isEnabled = !value.busy
        resolveActions.forEach { it.isEnabled = !value.busy }
        setEnabled(directoryView, !value.busy && value.identity != null)
        if (membersRequested && !value.busy) renderMembers(value)
    }
    private fun stickerScope(): String? = owner.snapshot().takeIf {
        visible && !released && view.isShown && it.identity != null && owner.canCompose()
    }?.let { "${it.identity}\u0000${it.scopeEpoch}\u0000${it.session?.ownerHandle}\u0000${it.selected?.target}" }

    private fun workspaceSource(value: ServerMemberSnapshot) =
        "${value.identity}\u0000${value.scopeEpoch}\u0000${value.session?.ownerHandle}\u0000${value.prepared?.ownerHandle}\u0000${value.registration?.ownerHandle}\u0000${value.cachedSource?.serverId}\u0000${value.cachedSource?.workspaceId}"

    private fun showWorkspaceMenu() {
        if (!visible || released) return
        workspaceMenu?.dismiss()
        workspaceMenuSource = workspaceSource(owner.snapshot())
        val captured = workspaceMenuSource
        val commands = mutableListOf<Pair<String, () -> Unit>>()
        if (openDrawer != null) commands.add((if (owner.snapshot().selected == null) "返回" else "返回会话目录") to {
            if (!handleBack()) back()
        })
        openWorkspaces?.let { open -> commands.add("工作区连接" to open) }
        if (refresh.isEnabled) commands.add("刷新工作区" to { if (refresh.isEnabled) refresh.performClick(); Unit })
        if (disconnect.visibility == View.VISIBLE) commands.add("断开连接" to { disconnect.performClick(); Unit })
        if (commands.isEmpty()) return
        workspaceMenu = AlertDialog.Builder(context).setTitle("工作区")
            .setItems(commands.map { it.first }.toTypedArray()) { _, index ->
                if (visible && !released && workspaceSource(owner.snapshot()) == captured) commands[index].second()
            }.setNegativeButton("关闭", null).create().also { it.show(); SettingsLayout.dialog(it, profile) }
    }

    private fun renderConnection(value: ServerMemberSnapshot) {
        if (!invitationStage && value.prepared == null && value.registration != null) {
            content.addView(label(registrationLabel(value.registration.state), 14))
            content.addView(command("查询申请状态", R.drawable.ic_ui_refresh) { owner.refresh(true) })
            return
        }
        if (invitationStage || value.prepared == null) {
            if (invitationForm == null || invitationIdentity != value.identity) {
                invitationIdentity = value.identity
                invitationForm = column().apply {
                    addView(label("邀请码", 14))
                    invitationInput = input("", false, 384 * 1024).also { addView(it) }
                    addView(label("连接地址（可选）", 14))
                    locatorInput = input("https://server.example.com:28450", false, 512).also { addView(it) }
                    addView(label("邀请码中的签名资料用于核对服务器身份，不是账户密码或私钥。连接地址仅用于定位；留空使用邀请码内的候选地址。", 12).apply {
                        setTextColor(Palette.muted); setPadding(0, gap(4), 0, gap(8))
                    })
                    addView(command("读取服务器", R.drawable.ic_ui_network) {
                        invitationStage = false
                        owner.prepare(invitationInput?.text.toString(), locatorInput?.text?.toString()?.trim()?.takeIf { it.isNotEmpty() })
                    })
                }
            }
            invitationForm?.let { (it.parent as? ViewGroup)?.removeView(it); content.addView(it) }
            return
        }
        val prepared = value.prepared ?: return
        val scope = "${value.scopeEpoch}:${prepared.ownerHandle}:${value.registrationSubmitted}"
        if (scope != formScope || connectionForm == null) {
            clearSecrets(); formScope = scope
            connectionForm = column().apply {
                addView(command("重新填写邀请码", R.drawable.ic_ui_arrow_left) {
                    invitationStage = true; renderedContent = ""; render()
                })
                addView(label("账户名", 14)); accountInput = input("", false, 64).also { addView(it) }
                addView(label("账户密码", 14)); passwordInput = input("", true, 128).also { addView(it) }
                val actions = SettingsActionRow(context, profile)
                actions.addView(command("登录", R.drawable.ic_ui_check) {
                        val password = takeSecret(passwordInput); owner.password(accountInput?.text.toString(), password)
                    })
                actions.addView(command("恢复登录", R.drawable.ic_ui_refresh) { clearSecrets(); owner.refresh() })
                    addView(actions)
                    if (value.registrationSubmitted) {
                        addView(command("查询申请状态", R.drawable.ic_ui_refresh) { clearSecrets(); owner.refresh(true) })
                    } else {
                        addView(section("注册申请"))
                        val answers = linkedMapOf<String, EditText>()
                         prepared.policy.fields.forEach { field ->
                            addView(label(field.title + if (field.required) " *" else "", 14))
                            if (field.description.isNotEmpty()) addView(label(field.description, 12).apply { setTextColor(Palette.muted) })
                            answers[field.id] = input("", false, if (field.longText) 2_000 else 256).also {
                                it.minLines = if (field.longText) 3 else 1; it.maxLines = if (field.longText) 6 else 1
                                if (field.longText) it.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
                                addView(it)
                            }
                        }
                         if (prepared.policy.passwordRequired) {
                            addView(label("加入密码", 14)); joinPasswordInput = input("", true, 256).also { addView(it) }
                        }
                        addView(command("提交注册申请", R.drawable.ic_ui_arrow_up) {
                            val password = takeSecret(passwordInput); val joinPassword = takeSecret(joinPasswordInput)
                            owner.register(accountInput?.text.toString(), answers.mapValues { it.value.text.toString() }, password, joinPassword)
                        })
                    }
            }
        }
        connectionForm?.let { (it.parent as? ViewGroup)?.removeView(it); content.addView(it) }
    }
    private fun renderCachedDirectory(value: ServerMemberSnapshot, target: LinearLayout = content) {
        val prefix = if (target === directoryView) "server:directory" else "server"
        if (value.cachedThreads.isEmpty()) target.addView(label("\u6682\u65e0\u7f13\u5b58\u6d88\u606f", 14))
        value.cachedThreads.forEach { thread -> target.addView(conversation(thread.title, R.drawable.ic_ui_message,
            value.selected?.threadId == thread.threadId) { owner.selectCachedThread(thread) }.apply { tag = "$prefix:cached:${thread.threadId}" }) }
    }
    private fun renderDirectory(value: ServerMemberSnapshot, target: LinearLayout = content) {
        val prefix = if (target === directoryView) "server:directory" else "server"
        val selfName = value.members.firstOrNull { it.isSelf }?.displayName ?: value.session?.memberDisplayName
        selfName?.let { target.addView(label(it, 16, true)) }
        value.currentBusinessAccountId?.let { target.addView(label("当前虚拟 ID · $it", 14).apply { setTextIsSelectable(true) }) }
        target.addView(conversation("公屏", R.drawable.ic_ui_message, value.selected?.target == ServerMessageTarget.PublicRoom) {
            contactIntent++
            onlineSessions.reset()
            owner.selectPublic()
        }.apply { tag = "$prefix:public" })
        target.addView(section("会话"))
        if (value.threads.isEmpty()) target.addView(label("暂无会话", 14))
        value.threads.filter(owner::canOpenThread)
            .forEach { thread -> target.addView(conversation(thread.displayName + if (thread.unreadCount > 0) " · ${thread.unreadCount}" else "",
            if (thread.kind == ServerThreadKind.GROUP) R.drawable.ic_ui_layers else R.drawable.ic_ui_message,
            value.selected?.threadId == thread.threadId) {
                contactIntent++
                if (owner.canOpenThread(thread)) { onlineSessions.reset(); owner.selectThread(thread.threadId) }
            }.apply { tag = "$prefix:thread:${thread.threadId}" }) }
        if (value.threadsNext != null) target.addView(command("更多会话", R.drawable.ic_ui_chevron_down) { owner.moreThreads() })
        target.addView(section("联系人"))
        value.members.filterNot { it.isSelf }.forEach { member ->
            val guest = value.guests.find { it.actorId == member.memberId }
            val kind = owner.contactKind(member.memberId)
            val name = member.displayName + when (kind) { ServerActorKind.AI -> " · 北辰"; ServerActorKind.UNKNOWN -> " · 参与者"; else -> "" }
            val action = conversation(name, if (kind == ServerActorKind.AI) R.drawable.ic_ui_sparkles else R.drawable.ic_ui_user,
                value.selected?.target == ServerMessageTarget.DirectMember(member.memberId)) {
                openContact(member)
            }.apply { tag = "$prefix:contact:${member.memberId}"; isEnabled = !value.busy && guest?.enabled != false
                if (guest?.enabled == false) tag = "server:disabled" }
            if (guest == null) target.addView(action) else target.addView(guestRow(guest, action, value.scopeEpoch))
        }
        if (value.directoryNext != null) target.addView(command("更多联系人", R.drawable.ic_ui_chevron_down) { owner.moreDirectory() })
        val unmatched = value.guests.filter { actor -> value.members.none { it.memberId == actor.actorId } }
        if (unmatched.isNotEmpty()) {
            target.addView(section("可见北辰"))
            unmatched.forEach { actor -> target.addView(guestRow(actor,
                if (actor.enabled) onlineDirectoryRow(context, profile, R.drawable.ic_ui_sparkles, actor.displayName, "北辰") {
                    openOnlineTarget(actor.actorId, actor.displayName)
                } else label(actor.displayName + " · 已停用", 14), value.scopeEpoch)) }
        }
        if (value.guestsNext != null) target.addView(command("更多北辰", R.drawable.ic_ui_chevron_down) { owner.moreGuests() })
    }

    private fun openContact(member: ServerConversationMember) {
        val intent = ++contactIntent
        val source = workspaceSource(owner.snapshot())
        owner.resolveContactKind(member.memberId) { kind ->
            if (released || !visible || intent != contactIntent || source != workspaceSource(owner.snapshot())) return@resolveContactKind
            when (kind) {
                ServerActorKind.AI -> openOnlineTarget(member.memberId, member.displayName)
                ServerActorKind.HUMAN -> { onlineSessions.reset(); owner.selectMember(member.memberId) }
                ServerActorKind.UNKNOWN -> Unit
            }
        }
    }

    private fun openOnlineTarget(memberId: String, name: String) {
        val current = owner.snapshot()
        if (current.session == null || current.busy || !owner.isAiTarget(memberId) ||
            current.guests.any { it.actorId == memberId && !it.enabled }) return
        contactIntent++
        owner.backToDirectory()
        onlineSessions.open(OnlineSessionTarget("member", memberId), name)
        closeDrawer?.invoke()
        renderedContent = ""; render()
    }
    private fun renderMessages(value: ServerMemberSnapshot) {
        val scope = "${value.identity}\u0000${value.scopeEpoch}\u0000${value.session?.ownerHandle}\u0000${value.cachedSource?.serverId}\u0000${value.cachedSource?.workspaceId}\u0000${value.selected?.target?.json()}"
        if (scope != messageRowsScope) { releaseMessageRows(); messageRowsScope = scope }
        val ids = value.messages.map { it.messageId }.toSet()
        messageRows.keys.toList().filterNot(ids::contains).forEach { id -> messageRows.remove(id)?.let(::releaseMessageRow) }
        val desired = mutableListOf<View>()
        if (value.messagesNext != null) desired.add(earlierMessages)
        if (value.messages.isEmpty()) desired.add(label("暂无消息", 14))
        value.messages.forEach { message ->
            val kind = owner.actorKind(message.authorMemberId)
            val previous = messageRows[message.messageId]
            if (previous != null && previous.message == message && previous.kind == kind && previous.appearance == appearance) {
                desired.add(previous.view); return@forEach
            }
            previous?.let(::releaseMessageRow)
            val rowMedia = mutableListOf<RemoteMessageContentView>()
            val item = column().apply {
                tag = "server:message:${message.messageId}"; setPadding(gap(12), gap(8), gap(12), gap(8))
                background = GradientDrawable().apply { setColor(appearance.bubbleColor(kind == ServerActorKind.HUMAN)); cornerRadius = dp(profile.corner).toFloat() }
            }
            item.addView(label(message.authorDisplayName + " · " + DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(message.createdAtUnixMillis)), 12))
            val ordered = message.content
            if (message.files != null) {
                message.files.textFromBody(message.bodyText).takeIf { it.isNotBlank() }?.let { item.addView(messageBody(it)) }
                item.addView(RemoteMessageContentView(context, profile, message.messageId, JSONObject(), ::messageBody,
                    currentScope = owner::fileScope, presentationVisible = { visible && !released && view.isShown },
                    loadMedia = loadMedia, saveMedia = saveMedia, fileAttachments = message.files.attachments,
                    mediaAvailable = owner::mediaAvailable).also {
                    rowMedia.add(it); mediaContents.add(it)
                })
            } else if (ordered == null) item.addView(messageBody(message.bodyText))
            else item.addView(RemoteMessageContentView(context, profile, message.messageId, ordered.value(), ::messageBody,
                currentScope = {
                    owner.snapshot().takeIf { it.identity != null && it.session != null && it.selected != null }?.let {
                        "${it.identity}\u0000${it.scopeEpoch}\u0000${it.session?.ownerHandle}\u0000${it.selected?.target}"
                    }
                }, presentationVisible = { visible && !released && view.isShown }, loadMedia = loadMedia, saveMedia = saveMedia,
                mediaAvailable = owner::mediaAvailable).also {
                    rowMedia.add(it); mediaContents.add(it)
                })
            item.layoutParams = itemParams()
            messageRows[message.messageId] = MessageRow(message, kind, appearance, item, rowMedia)
            desired.add(item)
        }
        resolveActions.clear()
        value.intents.filter { it.target == value.selected?.target && it.state != ServerSendState.CONFIRMED }.forEach { intent ->
            val state = when (intent.state) {
                ServerSendState.ATTEMPTING -> "发送中"
                ServerSendState.UNKNOWN -> "发送结果未知，未重发"
                ServerSendState.NO_EFFECT -> "发送未生效"
                ServerSendState.CONFIRMED -> "已发送"
            }
            desired.add(label(state, 13).apply { setTextColor(Palette.muted) })
            desired.add(label(intent.body, 16).apply { setTextIsSelectable(true) })
            if (intent.state == ServerSendState.UNKNOWN) desired.add(command("核对发送结果", R.drawable.ic_ui_refresh) {
                owner.resolve(intent.mutationId)
            }.also(resolveActions::add))
        }
        val keep = desired.toSet()
        for (index in content.childCount - 1 downTo 0) if (content.getChildAt(index) !in keep) content.removeViewAt(index)
        desired.forEachIndexed { index, child ->
            if (content.getChildAt(index) !== child) {
                (child.parent as? ViewGroup)?.removeView(child)
                content.addView(child, index)
            }
        }
    }
    private fun releaseMessageRow(row: MessageRow) { row.media.forEach { it.release(); mediaContents.remove(it) } }
    private fun releaseMessageRows() {
        messageRows.values.forEach(::releaseMessageRow); messageRows.clear(); resolveActions.clear()
    }
    private fun messageBody(text: String) = label(text, 16).apply {
        textSize = appearance.textSize(profile.font(16)); setTextColor(appearance.textColor())
        typeface = Typeface.create(Typeface.SANS_SERIF, appearance.fontWeight, false); setTextIsSelectable(true)
    }
    private fun renderMembers(value: ServerMemberSnapshot) {
        val members = value.threadMembers ?: return
        val key = "${value.scopeEpoch}:${members.threadId}:${members.members.map { it.memberId }}"
        if (key == membersRevision && membersDialog?.isShowing == true) return
        membersRevision = key; membersDialog?.dismiss()
        val rows = column().apply { setPadding(gap(16), gap(8), gap(16), gap(12)) }
        members.members.forEach { rows.addView(label("${it.displayName} · ${it.roleLabel}", 14)) }
        if (members.nextAfterMemberId != null) rows.addView(command("更多成员", R.drawable.ic_ui_chevron_down) { owner.loadMembers() })
        membersDialog = AlertDialog.Builder(context).setTitle("会话成员").setView(SettingsLayout.dialogContent(context, rows))
            .setNegativeButton("关闭") { _, _ -> membersRequested = false }.create().also {
                it.setOnCancelListener { membersRequested = false }; it.show(); SettingsLayout.dialog(it, profile)
            }
    }
    private fun registrationLabel(state: String) = when (state) {
        "submitted" -> "申请已提交"; "pending_review" -> "等待服务器审批"; "approved" -> "申请已批准"
        "rejected" -> "申请未获批准"; "expired" -> "申请已过期"; "withdrawn" -> "申请已撤回"; else -> "申请状态不可用"
    }
    private fun guestRow(guest: ServerGuestAi, detail: View, epoch: Long) = row().apply {
        gravity = Gravity.CENTER_VERTICAL
        val image = CircularAvatarView(context).apply {
            setImageResource(R.drawable.ic_ui_sparkles); importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        addView(image, LinearLayout.LayoutParams(dp(32), dp(32)).apply { marginEnd = gap(8) })
        addView(detail, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        contentDescription = "${guest.displayName}，北辰，来源工作区 ${guest.sourceWorkspaceId}"
        avatars.request(guest.actorId, null, guest.avatarDataUrl,
            { !released && visible && owner.snapshot().scopeEpoch == epoch }) { bitmap -> bitmap?.let(image::setImageBitmap) }
    }
    private fun takeSecret(input: EditText?): ByteArray = input?.text?.toString().orEmpty().toByteArray(Charsets.UTF_8).also { input?.text?.clear() }
    private fun setEnabled(group: ViewGroup, enabled: Boolean) {
        for (index in 0 until group.childCount) { val child = group.getChildAt(index); child.isEnabled = enabled && child.tag != "server:disabled"
            if (child is ViewGroup) setEnabled(child, enabled) }
    }
    private fun column() = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
    private fun row() = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
    private fun label(value: String, size: Int, bold: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile, size); setTextColor(Palette.ink)
        if (bold) setTypeface(typeface, Typeface.BOLD)
    }
    private fun section(value: String) = label(value, 16, true).apply { setPadding(0, gap(16), 0, gap(8)) }
    private fun input(hintText: String, secret: Boolean, limit: Int) = EditText(context).apply {
        hint = hintText; SettingsLayout.input(this, profile); background = SettingsLayout.fieldBackground(context, profile)
        isSaveEnabled = false
        filters = arrayOf(InputFilter { source, start, end, dest, dstart, dend ->
            val room = limit - Character.codePointCount(dest, 0, dest.length) + Character.codePointCount(dest, dstart, dend)
            if (Character.codePointCount(source, start, end) <= room) null else if (room <= 0) "" else
                source.subSequence(start, Character.offsetByCodePoints(source, start, room))
        })
        if (secret) inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
    }
    private fun command(value: String, resource: Int, action: () -> Unit) = Button(context).apply {
        text = value; SettingsLayout.command(this, profile, resource); setOnClickListener { action() }
    }
    private fun conversation(value: String, resource: Int, selected: Boolean, action: () -> Unit) =
        command(value, resource) { joining = false; action(); closeDrawer() }.apply {
            isSelected = selected
            gravity = Gravity.START or Gravity.CENTER_VERTICAL
            setTextColor(Palette.ink)
            backgroundTintList = null
            background = RippleDrawable(ColorStateList.valueOf(Palette.ripple), GradientDrawable().apply {
                setColor(if (selected) Palette.accentSoft else Palette.surface)
                cornerRadius = dp(profile.corner).toFloat()
            }, null)
        }
    private fun icon(resource: Int, value: String, action: () -> Unit) = ChatChrome.icon(context, profile, resource, value).apply {
        setOnClickListener { action() }
    }
    private fun target() = LinearLayout.LayoutParams(dp(maxOf(48, profile.touchTarget)), dp(maxOf(48, profile.touchTarget)))
    private fun itemParams() = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = gap(8) }
    private fun dp(value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
    private fun gap(value: Int) = dp(profile.spacing(value))
    private fun notice(code: String, appearance: Boolean = false) = when {
        code == "server_member.busy" -> "当前操作尚未完成，文件未加入待发送，请稍后再试"
        code == "server_member.actor_kind_unavailable" -> "\u6682\u65e0\u6cd5\u786e\u8ba4\u8054\u7cfb\u4eba\u7c7b\u578b\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5"
        code == "conversation.target_offline" -> "\u5bf9\u65b9\u5317\u8fb0\u5df2\u79bb\u7ebf\uff0c\u5185\u5bb9\u5df2\u4fdd\u7559\uff0c\u672a\u52a0\u5165\u8865\u6295\u961f\u5217"
        code == "conversation.files_target_unsupported" -> "\u5f53\u524d\u5317\u8fb0\u79c1\u804a\u6682\u4e0d\u652f\u6301\u666e\u901a\u9644\u4ef6\uff0c\u5185\u5bb9\u5df2\u4fdd\u7559"
        code == "workspace.file_count_limit" -> "\u6bcf\u6761\u6d88\u606f\u6700\u591a 4 \u4e2a\u6587\u4ef6"
        code == "server_member.account_name_invalid" -> "账户名须为3至64位小写英文字母、数字、下划线、短横线或点"
        code == "server_member.nickname_invalid" -> "昵称须为1至128个可见字符"
        code == "server_member.registration_field_required" -> "请填写全部必填注册资料"
        code == "server_member.registration_field_too_long" -> "注册资料过长，请缩短后重新提交"
        code == "server_member.registration_field_invalid" -> "注册资料字段无效，请断开后重新读取服务器"
        code == "server.registration_policy_changed" -> "注册要求已变化，请断开后重新读取服务器"
        code == "server.join_password_rejected" -> "加入密码未通过，请核对后重新提交"
        code == "server.account.credentials_rejected" -> "账户验证未通过，请核对账户名和密码"
        code == "server.account.name_unavailable" -> "账户名不可用，请更换后重新提交"
        code.contains("unknown") || code.contains("uncertain") -> "结果未知，未自动重试"
        code.contains("password") || code.contains("login") -> if (appearance) "同步未完成" else "请核对账户和密码后登录"
        code.contains("pending") -> if (appearance) "同步待完成" else "等待服务器审批"
        code.contains("selection_capacity") -> "已加入工作区已达16个"
        code.contains("capacity") -> "暂存已满，未发送"
        code.contains("scope") || code.contains("identity") || code.contains("source_changed") -> "身份或工作区已变化"
        code.contains("denied") || code.contains("forbidden") -> "服务器未允许此操作"
        code.contains("invalid") -> "资料或服务器响应无效"
        else -> if (appearance) "同步未完成" else "操作未完成，请核对当前连接"
    }
}
