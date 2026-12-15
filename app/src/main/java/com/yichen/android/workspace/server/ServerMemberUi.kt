package com.yichen.android.workspace.server

import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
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
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import android.widget.ProgressBar
import com.yichen.android.ChatAppearanceValues
import com.yichen.android.LocalReplyDocument
import com.yichen.android.ChatChrome
import com.yichen.android.LocalChatScrollView
import com.yichen.android.Palette
import com.yichen.android.R
import com.yichen.android.ReplyComposer
import com.yichen.android.ReplyComposerEditText
import com.yichen.android.SettingsActionRow
import com.yichen.android.SettingsLayout
import com.yichen.android.UiDisplayProfile
import com.yichen.android.RemoteMessageContentView
import com.yichen.android.RemoteMessageMediaLoader
import com.yichen.android.RemoteMessageSaver
import com.yichen.android.RemoteConversationFilePicker
import com.yichen.android.RemoteConversationImagePicker
import com.yichen.android.FrameworkStickerLauncher
import com.yichen.android.workspace.ConversationDirectory
import com.yichen.android.workspace.OnlineSession
import com.yichen.android.workspace.OnlineSessionListView
import com.yichen.android.workspace.OnlineSessionTarget
import com.yichen.android.workspace.WorkspaceAvatarCache
import com.yichen.android.workspace.WorkspaceTextGroup
import com.yichen.android.workspace.boundWorkspaceInvitation
import com.yichen.android.workspace.pureText
import com.yichen.android.workspace.workspaceAvatar
import com.yichen.android.workspace.workspaceCompleteTextGroups
import com.yichen.android.workspace.workspaceMessageAuthorHeader
import java.text.DateFormat
import java.util.Date
import org.json.JSONObject

/** Native Server conversation and local participation controls; never manages the remote workspace. */
internal class ServerMemberUi(private val context: Context, private val owner: ServerMemberOwner,
    private val profile: UiDisplayProfile, private val back: () -> Unit, private val openHome: () -> Unit,
    private val changed: () -> Unit = {}, private val openWorkspaces: (() -> Unit)? = null,
    private val loadMedia: RemoteMessageMediaLoader? = null,
    private val openStickers: FrameworkStickerLauncher? = null,
    private val pickFiles: RemoteConversationFilePicker? = null, private val saveMedia: RemoteMessageSaver? = null,
    private val openDrawer: (() -> Unit)? = null, private val closeDrawer: () -> Unit = {},
    private val openLocal: () -> Unit = {}, private val pickImages: RemoteConversationImagePicker? = null) {
    val view = column().apply { tag = "page:server_member"; setBackgroundColor(Palette.background) }
    val directoryView = column().apply { tag = "server:directory" }
    private val directory = ConversationDirectory(context, profile)
    private val title = label("服务器", 20, true).apply {
        maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
    }
    private val source = label("", 13).apply {
        maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END; setTextColor(Palette.muted)
    }
    private val refreshStatus = ProgressBar(context, null, android.R.attr.progressBarStyleSmall).apply {
        isIndeterminate = true; visibility = View.GONE; contentDescription = "正在刷新"
        indeterminateTintList = ColorStateList.valueOf(Palette.accent)
    }
    private val workspaceMenuAnchor = column().apply {
        tag = "server:workspace-menu"
        minimumHeight = dp(profile.touchTarget); gravity = Gravity.CENTER_VERTICAL
        setPaddingRelative(gap(8), 0, gap(8), 0)
        addView(row().apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(title, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(refreshStatus, LinearLayout.LayoutParams(dp(18), dp(18)).apply { marginStart = gap(6) })
            addView(android.widget.ImageView(context).apply {
                setImageResource(R.drawable.ic_ui_chevron_down)
                imageTintList = ColorStateList.valueOf(Palette.muted)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LinearLayout.LayoutParams(dp(16), dp(16)).apply { marginStart = gap(4) })
        })
        addView(source)
        isFocusable = true
        setOnClickListener { showWorkspaceMenu() }
    }
    private val status = label("", 13)
    private val content = column()
    private val onlineSessions = OnlineSessionListView(context, profile, { workspaceSource(owner.snapshot()) },
        { "server\u0000${owner.snapshot().identity}\u0000${owner.snapshot().session?.source}" },
        { render() }, owner::onlineSessions, owner::mutateSession, owner::selectOnlineSession, { owner.snapshot().onlineSessionPage })
    private val onlineBack = icon(R.drawable.ic_ui_arrow_left, "返回") { handleBack() }
    private val newSession = icon(R.drawable.ic_ui_plus, "新建会话") { onlineSessions.create() }
    private val sessionMenu = ChatChrome.icon(context, profile, R.drawable.ic_ui_more_vertical, "会话操作").apply {
        setOnClickListener { anchor -> owner.snapshot().selected?.session?.let { onlineSessions.showMenu(anchor, it) } }
    }
    // The directory needs native scrolling, not a chat's bottom/reading anchor.
    private val directoryScroll = ScrollView(context).apply { isFillViewport = true; addView(content) }
    private val history = column()
    private val scroll = LocalChatScrollView(context).apply {
        isFillViewport = true; visibility = View.GONE; addView(history)
    }
    private val draftLimit = 4_000
    private val composer = input("消息", false, draftLimit, replyText = true).apply {
        tag = "server:composer"
        inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
        ChatChrome.editor(this, profile)
    }
    private val replyComposer = ReplyComposer(composer, profile, draftLimit, countCodePoints = true) {
        val current = owner.snapshot()
        visible && !released && !joining && view.isShown && !current.busy && owner.canCompose() &&
            composerScope(current) == renderedDraftScope
    }.apply { formatButton.tag = "server:format" }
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
    private val attachments = ChatChrome.icon(context, profile, R.drawable.ic_ui_plus, "添加附件").apply {
        tag = "server:attachment_add"
        setOnClickListener { anchor ->
            if (pickImages == null) chooseFiles()
            else PopupMenu(context, anchor).apply {
                menu.add(0, 1, 0, "图片").isEnabled = owner.snapshot().draftFiles == null
                if (pickFiles != null && owner.outgoingFileScope() != null)
                    menu.add(0, 2, 1, "文件").isEnabled = owner.snapshot().draftImages.isEmpty()
                setOnMenuItemClickListener { item ->
                    when (item.itemId) { 1 -> chooseImages(); 2 -> chooseFiles() }
                    true
                }
                show()
            }
        }
    }
    private fun chooseFiles() {
        val captured = owner.outgoingFileScope()
        if (captured != null) pickFiles?.invoke(owner::outgoingFileScope) {
            val error = owner.addFiles(it, captured)
            composer.error = if (error == "server_member.source_changed") "工作区已变化，文件未加入待发送" else error?.let(::notice)
        }
    }
    private fun chooseImages() {
        val caret = composer.selectionStart.takeIf { it >= 0 } ?: composer.length()
        owner.prepareImagePicker { captured ->
            pickImages?.invoke(owner::outgoingImageScope) { images ->
                composer.error = owner.addImages(images, captured, caret)?.let(::notice)
            }
        }
    }
    private val quotedDraft = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
    private val quotedDraftLabel = label("", 13).apply { setTextColor(Palette.muted); maxLines = 2; ellipsize = android.text.TextUtils.TruncateAt.END }
    private val cancelQuote = icon(R.drawable.ic_ui_x, "取消引用") { owner.cancelReply() }
    private val fileDraft = column()
    private var renderedFiles = ""
    private val composerRow = ChatChrome.composer(context, profile, composer,
        leading = listOf(attachments, microphone, replyComposer.formatButton), trailing = listOf(stickers, send)).apply {
        tag = "server:input-form"
    }
    private var appearance = ChatAppearanceValues()
    private val avatars = WorkspaceAvatarCache()
    private var visible = false
    private var released = false
    private var rendering = false
    private var renderedDraftScope: String? = null
    private var renderedContent: List<Any?>? = null
    private var renderedDirectory: List<Any?>? = null
    private var directorySource = ""
    private var directoryTab = 0
    private var directoryScrollReset = false
    private var overviewPosted = false
    private var overviewRevisit = false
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
    private var guestSettings: AlertDialog? = null
    private var membersRequested = false
    private var membersRevision = ""
    private val mediaContents = mutableListOf<RemoteMessageContentView>()
    private data class MessageRow(val message: ServerMessage, val kind: ServerActorKind, val avatarData: String?,
        val appearance: ChatAppearanceValues, val quote: ServerMessageQuote?, val progress: ServerResponseProgress?,
        val replyScope: ServerReplyScope?, val grouped: WorkspaceTextGroup<ServerMessage>?, val originalReplyable: Set<String>,
        val replyButton: View?, val view: View, val media: List<RemoteMessageContentView>)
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
        header.addView(workspaceMenuAnchor, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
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
        history.setPadding(gap(12), gap(4), gap(12), gap(12))
        view.addView(directoryScroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        view.addView(scroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        quotedDraft.setPadding(gap(12), 0, gap(8), 0)
        quotedDraft.addView(quotedDraftLabel, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        quotedDraft.addView(cancelQuote, target())
        view.addView(quotedDraft)
        view.addView(fileDraft)
        view.addView(composerRow)
        composer.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(value: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(value: CharSequence?, start: Int, before: Int, count: Int) {
                if (!rendering && !released) owner.setDraft(value?.toString().orEmpty(), start, before, count)
            }
            override fun afterTextChanged(value: Editable?) = Unit
        })
        unobserve = owner.observe { render() }
    }
    fun setVisible(value: Boolean) {
        if (visible != value) contactIntent++
        visible = value; owner.visible(value)
        if (value) render() else {
            scroll.setViewportActive(false)
            replyComposer.dismissTransientUi()
            replyComposer.syncAvailability()
            clearSecrets(); membersDialog?.dismiss(); membersDialog = null; membersRequested = false
            workspaceMenu?.dismiss(); workspaceMenu = null
            guestSettings?.dismiss()
        }
        mediaContents.forEach { it.syncVisibility() }
    }
    fun applyAppearance(value: ChatAppearanceValues) { appearance = value; renderedContent = null; render() }
    fun showWorkspace() { contactIntent++; joining = false; renderedContent = null; render() }
    fun onDrawerOpened() { scheduleOnlineOverview(revisit = true) }
    fun showJoinForm() {
        contactIntent++
        val value = owner.snapshot()
        invitationStage = value.session != null || (value.prepared == null && value.registration == null)
        joining = true; renderedContent = null; render()
    }
    fun handleBack(): Boolean {
        contactIntent++
        if (joining) {
            joining = false; renderedContent = null; render(); openWorkspaces?.invoke(); return true
        }
        if (owner.snapshot().selected == null) {
            if (!onlineSessions.active()) return false
            onlineSessions.reset(); renderedContent = null; render(); return true
        }
        membersRequested = false; membersDialog?.dismiss(); membersDialog = null
        owner.backToDirectory(); return true
    }
    fun release() {
        scroll.setViewportActive(false)
        replyComposer.close()
        released = true; visible = false; onlineSessions.release(); clearSecrets(); membersDialog?.dismiss()
        workspaceMenu?.dismiss(); guestSettings?.dismiss(); unobserve(); avatars.release()
        mediaContents.forEach { it.release() }; mediaContents.clear()
        messageRows.clear()
        directoryView.removeAllViews()
    }
    private fun clearSecrets() { passwordInput?.text?.clear(); joinPasswordInput?.text?.clear() }
    private fun render() {
        if (!released) changed()
        if (!visible || released) return
        val value = owner.snapshot()
        val scope = workspaceSource(value)
        if (directorySource != scope) {
            directorySource = scope; directoryTab = 0; directoryScrollReset = true
        }
        if (onlineSessions.title != null && !onlineSessions.active()) onlineSessions.reset()
        if (joining && !invitationStage && value.session != null) { joining = false; invitationStage = true }
        val sessionDirectory = !joining && value.selected == null && onlineSessions.active()
        if (workspaceMenuSource != scope) { workspaceMenu?.dismiss(); workspaceMenu = null }
        avatars.project(scope)
        val serverName = serverName(value)
        val displayedTitle = if (joining) "加入服务器" else value.selected?.title ?: onlineSessions.title ?: serverName ?: "服务器"
        val secondary = serverName?.takeUnless { it == displayedTitle || (joining && invitationStage) }
        title.text = displayedTitle
        source.text = secondary.orEmpty()
        source.visibility = if (secondary == null) View.GONE else View.VISIBLE
        workspaceMenuAnchor.contentDescription = listOfNotNull(displayedTitle, secondary, "服务器菜单").joinToString("，")
        onlineBack.visibility = if (onlineSessions.active()) View.VISIBLE else View.GONE
        newSession.visibility = if (sessionDirectory) View.VISIBLE else View.GONE
        sessionMenu.visibility = if (value.selected?.session?.let { it.rename || it.close } == true) View.VISIBLE else View.GONE
        refreshStatus.visibility = if (value.refreshing) View.VISIBLE else View.GONE
        view.findViewWithTag<View>("server:members")?.visibility = if (!joining && value.session != null && value.selected?.threadId != null) View.VISIBLE else View.GONE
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
        val nextDraftScope = composerScope(value)
        val changedDraftScope = renderedDraftScope != nextDraftScope
        renderedDraftScope = nextDraftScope
        val canCompose = !joining && owner.canCompose()
        replyComposer.bindScope(nextDraftScope.takeIf { canCompose })
        rendering = true
        if (changedDraftScope || composer.text.toString() != value.draft) {
            composer.setText(value.draft)
            composer.setSelection(composer.length())
        }
        rendering = false
        composer.isEnabled = !value.busy && canCompose
        replyComposer.syncAvailability()
        attachments.isEnabled = !value.busy && (owner.outgoingFileScope() != null && pickFiles != null ||
            owner.outgoingImageScope() != null && pickImages != null)
        val chosenQuote = value.replyDraft?.quote
        quotedDraft.visibility = if (!joining && chosenQuote != null) View.VISIBLE else View.GONE
        quotedDraftLabel.text = chosenQuote?.let(::quoteText).orEmpty()
        cancelQuote.isEnabled = !value.busy
        val filesKey = listOf(value.draftFiles, value.draftImages, workspaceSource(value), value.selected, value.busy).toString()
        if (filesKey != renderedFiles) {
            composer.error = null
            renderedFiles = filesKey; fileDraft.removeAllViews()
            value.draftFiles?.attachments?.forEach { file ->
                val id = file.getJSONObject("file_ref").getString("file_id")
                val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
                row.addView(label(file.getString("display_name"), 13), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                row.addView(icon(R.drawable.ic_ui_x, "\u79fb\u9664\u6587\u4ef6") { owner.removeFile(id) }.apply { isEnabled = !value.busy }, target())
                fileDraft.addView(row)
            }
            value.draftImages.forEach { position ->
                val location = if (position.offset == 0) "开头" else "第 ${value.draft.codePointCount(0, position.offset)} 字后"
                val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
                row.addView(label("${position.media.attachment.getString("display_name")} · $location", 13),
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                row.addView(icon(R.drawable.ic_ui_x, "移除图片") { owner.removeImage(position.media.mediaId) }.apply { isEnabled = !value.busy }, target())
                fileDraft.addView(row)
            }
        }
        fileDraft.visibility = if (!joining && value.session != null && value.selected != null &&
            (value.draftFiles != null || value.draftImages.isNotEmpty())) View.VISIBLE else View.GONE
        stickers.visibility = if (openStickers == null) View.GONE else View.VISIBLE
        stickers.isEnabled = composer.isEnabled && value.identity != null && value.session != null && value.selected != null
        send.isEnabled = value.session != null && value.selected != null && composer.isEnabled &&
            (value.draft.isNotBlank() || value.draftFiles != null || value.draftImages.isNotEmpty()) && !owner.draftHasPendingSend(value)
        val actorIds = (value.members.map { it.memberId } + value.threads.mapNotNull { it.peerMemberId } +
            value.onlineSessions.map { it.target.id } + value.guests.map { it.actorId }).distinct()
        val actorKinds = actorIds.map(owner::contactKind)
        val activeContact = actorIds.firstOrNull { onlineSessions.targets(OnlineSessionTarget("member", it)) }
        val directoryKey = listOf(scope, directoryTab, value.busy, value.members, value.guests, value.threads,
            value.selected, activeContact, value.onlineSessions, value.directoryNext, value.guestsNext, value.threadsNext,
            value.cachedSource, value.cachedThreads, actorKinds, value.onlineSessionPage?.next, onlineSessions.overviewError,
            onlineOverviewTarget(value))
        if (directoryKey != renderedDirectory) {
            renderedDirectory = directoryKey
            directoryView.removeAllViews()
            if (value.session != null) renderDirectory(value, directoryView)
            else if (value.cachedSourceLabel != null) renderCachedDirectory(value, directoryView)
            else directoryView.addView(directoryNotice("未连接服务器"))
        }
        val readingMessages = !joining && value.selected != null
        directoryScroll.visibility = if (readingMessages) View.GONE else View.VISIBLE
        scroll.visibility = if (readingMessages) View.VISIBLE else View.GONE
        scroll.setViewportActive(readingMessages)
        val key = if (readingMessages) listOf("messages", scope, value.cachedSource,
            value.selected, value.messages, value.messagesNext, value.intents.filter { it.target == value.selected?.target },
            owner.replyScope(value), value.replyReadIds, value.replyReadGeneration,
            value.messages.map { owner.actorKind(it.authorMemberId) }, value.guests, appearance) else
            listOf("directory", directoryKey, value.prepared?.ownerHandle, value.registration, value.registrationSubmitted,
                value.cachedSourceLabel, joining, invitationStage, sessionDirectory)
        if (key != renderedContent) {
            renderedContent = key
            val oldScroll = if (directoryScrollReset) 0 else directoryScroll.scrollY
            content.removeAllViews()
            if (readingMessages) renderMessages(value) else {
                directoryScrollReset = false
                releaseMessageRows()
                if (joining) renderConnection(value)
                else if (sessionDirectory) {
                    (onlineSessions.view.parent as? ViewGroup)?.removeView(onlineSessions.view)
                    content.addView(onlineSessions.view)
                }
                else if (value.session == null && value.cachedSourceLabel == null) {
                    addDirectoryHome(content, scope)
                    content.addView(directoryNotice("未连接服务器"))
                    content.addView(SettingsActionRow(context, profile).apply {
                        openWorkspaces?.let { open -> addView(command("管理连接", R.drawable.ic_ui_network, open).apply { isEnabled = !value.busy }) }
                        addView(command("加入服务器", R.drawable.ic_ui_plus) { showJoinForm() }.apply { isEnabled = !value.busy && value.identity != null })
                    })
                }
                else if (value.cachedSourceLabel != null && value.selected == null) renderCachedDirectory(value)
                else renderDirectory(value)
                directoryScroll.post {
                    if (visible && !released && renderedContent == key) directoryScroll.scrollTo(0, oldScroll)
                }
            }
        }
        connectionForm?.let { form -> setEnabled(form, !value.busy) }
        if (joining || sessionDirectory) setEnabled(content, !value.busy && value.identity != null)
        earlierMessages.isEnabled = !value.busy
        messageRows.values.forEach { it.replyButton?.isEnabled = !value.busy }
        resolveActions.forEach { it.isEnabled = !value.busy }
        if (membersRequested && !value.busy) renderMembers(value)
        scheduleOnlineOverview()
    }
    private fun onlineOverviewTarget(value: ServerMemberSnapshot): OnlineSessionTarget? {
        val session = value.session ?: return null
        if (session != owner.snapshot().session) return null
        // The verified target gates the read; the server page itself is scoped to this member and workspace.
        return (value.guests.asSequence().map { it.actorId } +
            value.members.asSequence().filterNot { it.isSelf }.map { it.memberId })
            .map { OnlineSessionTarget("member", it) }.firstOrNull(owner::canReadOnlineTarget)
    }
    private fun scheduleOnlineOverview(revisit: Boolean = false) {
        if (!visible || released || joining || directoryTab != 0 || onlineOverviewTarget(owner.snapshot()) == null) return
        overviewRevisit = overviewRevisit || revisit
        if (overviewPosted) return
        overviewPosted = true
        view.post {
            overviewPosted = false
            val explicit = overviewRevisit
            overviewRevisit = false
            val value = owner.snapshot()
            val fullDirectoryShown = value.selected == null && !onlineSessions.active() && directoryScroll.isShown
            if (visible && !released && !joining && directoryTab == 0 && (fullDirectoryShown || directoryView.isShown))
                onlineOverviewTarget(value)?.let { onlineSessions.ensureOverview(it, revisit = explicit) }
        }
    }
    private fun stickerScope(): String? = owner.snapshot().takeIf {
        visible && !released && view.isShown && it.identity != null && owner.canCompose()
    }?.let { "${it.identity}\u0000${it.scopeEpoch}\u0000${it.session?.ownerHandle}\u0000${it.selected?.target}" }

    private fun workspaceSource(value: ServerMemberSnapshot) =
        "${value.identity}\u0000${value.scopeEpoch}\u0000${value.session?.ownerHandle}\u0000${value.prepared?.ownerHandle}\u0000${value.registration?.ownerHandle}\u0000${value.cachedSource?.serverId}\u0000${value.cachedSource?.workspaceId}"

    private fun serverName(value: ServerMemberSnapshot) = value.session?.displayName ?: value.prepared?.displayName ?:
        value.registration?.displayName ?: value.cachedSourceLabel

    private fun memberName(value: ServerMemberSnapshot) = value.members.firstOrNull { it.isSelf }?.displayName ?:
        value.session?.memberDisplayName

    private fun currentDirectory(scope: String) = visible && !released && workspaceSource(owner.snapshot()) == scope

    private fun composerScope(value: ServerMemberSnapshot): String? {
        val identity = value.identity ?: return null
        val session = value.session ?: return null
        val target = value.selected?.target ?: return null
        return "$identity\u0000${value.scopeEpoch}\u0000${session.ownerHandle}\u0000${session.nativeGeneration}" +
            "\u0000${session.authentication?.generation}\u0000${target.json()}"
    }

    private fun showWorkspaceMenu() {
        if (!visible || released) return
        workspaceMenu?.dismiss()
        val shown = owner.snapshot()
        val captured = workspaceSource(shown)
        val rows = column().apply { setPadding(gap(12), 0, gap(12), gap(8)) }
        lateinit var dialog: AlertDialog
        fun item(title: String, glyph: Int, detail: String? = null, enabled: Boolean = true, destructive: Boolean = false,
            action: () -> Unit) {
            rows.addView(directory.item(title, glyph, detail, enabled = enabled, destructive = destructive) {
                if (workspaceMenu === dialog && currentDirectory(captured)) {
                    dialog.dismiss(); action()
                }
            })
        }
        if (shown.session != null) {
            item("我的服务器身份", R.drawable.ic_ui_user, memberName(shown)) { showServerIdentity() }
            rows.addView(directory.divider())
        }
        if (shown.session != null || shown.cachedSource != null) item("聊天列表", R.drawable.ic_ui_message) { showChatDirectory() }
        openWorkspaces?.let { open -> item("管理连接", R.drawable.ic_ui_network) { open() } }
        shown.guest?.let { item("本机北辰", R.drawable.ic_ui_sparkles, compactGuestStatus(it)) { showGuestSettings() } }
        if (shown.session != null || shown.prepared != null || shown.registration != null) {
            item("刷新", R.drawable.ic_ui_refresh, enabled = !shown.busy && !shown.refreshing) {
                if (owner.snapshot().session != null) owner.refreshProjection(latest = true) else owner.refresh(true)
            }
        }
        if (shown.session != null || shown.prepared != null || shown.registration != null) {
            rows.addView(directory.divider())
            item("断开服务器连接", R.drawable.ic_ui_x, destructive = true) { confirmDisconnect() }
        }
        if (rows.childCount == 0) return
        dialog = AlertDialog.Builder(context).setTitle(serverName(shown) ?: "服务器")
            .setView(SettingsLayout.dialogContent(context, rows)).setNegativeButton("关闭", null).create()
        showWorkspaceDialog(dialog, captured)
    }

    private fun showWorkspaceDialog(dialog: AlertDialog, scope: String) {
        workspaceMenu?.dismiss(); workspaceMenu = dialog; workspaceMenuSource = scope
        dialog.setOnDismissListener { if (workspaceMenu === dialog) workspaceMenu = null }
        dialog.show(); SettingsLayout.dialog(dialog, profile)
    }

    private fun showChatDirectory() {
        contactIntent++
        joining = false; clearSecrets(); onlineSessions.reset(); directoryTab = 0; directoryScrollReset = true
        renderedContent = null
        if (owner.snapshot().selected != null) owner.backToDirectory() else render()
    }

    private fun showServerIdentity() {
        val shown = owner.snapshot()
        val session = shown.session ?: return
        val scope = workspaceSource(shown)
        val accountId = shown.currentBusinessAccountId
        val rows = column().apply {
            setPadding(gap(20), 0, gap(20), gap(8))
            addView(label(memberName(shown) ?: "当前成员", 16, true))
            session.memberRoleDisplayName?.let { addView(label(it, 14)) }
            addView(section("虚拟 ID"))
            addView(label(accountId ?: "服务器未提供", 14).apply { setTextIsSelectable(accountId != null) })
        }
        val builder = AlertDialog.Builder(context).setTitle("我的服务器身份")
            .setView(SettingsLayout.dialogContent(context, rows)).setNegativeButton("关闭", null)
        if (accountId != null) builder.setPositiveButton("复制虚拟 ID") { _, _ ->
            if (currentDirectory(scope) && owner.snapshot().currentBusinessAccountId == accountId) {
                context.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("虚拟 ID", accountId))
            }
        }
        showWorkspaceDialog(builder.create(), scope)
    }

    private fun confirmDisconnect() {
        val shown = owner.snapshot()
        if (shown.session == null && shown.prepared == null && shown.registration == null) return
        val scope = workspaceSource(shown)
        val target = serverName(shown) ?: "此服务器"
        showWorkspaceDialog(AlertDialog.Builder(context).setTitle("断开服务器连接")
            .setMessage("将停止与「$target」收发消息，不会删除聊天记录。")
            .setNegativeButton("取消", null).setPositiveButton("断开连接") { _, _ ->
                if (currentDirectory(scope)) { owner.retire(); openLocal() }
            }.create(), scope)
    }

    private fun compactGuestStatus(value: ServerGuestSnapshot) = when (value.status) {
        ServerGuestStatus.DISABLED -> "未开启接收"
        ServerGuestStatus.ENABLED, ServerGuestStatus.IDLE -> "接收中"
        ServerGuestStatus.WORKING -> "正在处理消息"
        ServerGuestStatus.PREPARING, ServerGuestStatus.STARTING -> "正在开启接收"
        ServerGuestStatus.STOPPING, ServerGuestStatus.DRAINING -> "已暂停新接收"
        ServerGuestStatus.REVOKED -> "授权已结束"
        ServerGuestStatus.UNSUPPORTED -> "此服务器不支持"
        else -> "需要查看接收状态"
    }

    private fun showGuestSettings() {
        val shown = owner.snapshot()
        if (!visible || released || shown.guest == null) return
        val session = shown.session ?: return
        guestSettings?.dismiss()
        val captured = workspaceSource(shown)
        val toggle = Switch(context).apply {
            tag = "server:guest-receiving"; text = "在此服务器接收消息"
            SettingsLayout.text(this, profile, 14)
            minimumHeight = dp(maxOf(48, profile.touchTarget))
            setSingleLine(false)
            isSaveEnabled = false
        }
        val feedback = label("", 13).apply {
            tag = "server:guest-status"; setTextColor(Palette.muted)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        val rows = column().apply {
            setPadding(gap(20), gap(4), gap(20), gap(12))
            addView(label(session.displayName, 14, true))
            addView(toggle, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            addView(feedback)
        }
        val dialog = AlertDialog.Builder(context).setTitle("本机北辰")
            .setView(SettingsLayout.dialogContent(context, rows)).setNegativeButton("关闭", null).create()
        guestSettings = dialog
        fun paint() {
            val latest = owner.snapshot()
            val value = latest.guest
            if (!visible || released || value == null || workspaceSource(latest) != captured) {
                dialog.dismiss()
                return
            }
            toggle.isChecked = value.selected
            toggle.isEnabled = value.changeAllowed
            val detail = guestStatus(value)
            if (feedback.text != detail) feedback.text = detail
        }
        toggle.setOnClickListener {
            if (visible && !released && workspaceSource(owner.snapshot()) == captured)
                owner.setGuestEnabled(toggle.isChecked, shown.scopeEpoch)
            paint()
        }
        val unobserveGuest = owner.observe(::paint)
        dialog.setOnDismissListener {
            unobserveGuest()
            if (guestSettings === dialog) guestSettings = null
        }
        dialog.show()
        SettingsLayout.dialog(dialog, profile)
        paint()
    }
    private fun guestStatus(value: ServerGuestSnapshot): String {
        val summary = when (value.status) {
            ServerGuestStatus.PREPARING -> "正在准备本机北辰"
            ServerGuestStatus.PREPARE_FAILED -> "本机北辰未能启动。请检查模型渠道和本机运行状态。"
            ServerGuestStatus.PROBE_FAILED -> "未能确认服务器的北辰接入能力。请检查连接。"
            ServerGuestStatus.PROFILE_FAILED -> "无法读取本机北辰的名称。请检查北辰资料。"
            ServerGuestStatus.STORAGE_FAILED -> "无法读取或更新本机接收记录。请检查手机存储。"
            ServerGuestStatus.REGISTRATION_FAILED -> "服务器登记未完成。请检查连接后重新操作。"
            ServerGuestStatus.STARTING -> "正在开启接收"
            ServerGuestStatus.STOPPING -> "正在停止新接收"
            ServerGuestStatus.ENABLED, ServerGuestStatus.IDLE -> "接收中"
            ServerGuestStatus.DISABLED -> "已关闭"
            ServerGuestStatus.WORKING -> "正在处理聊天消息"
            ServerGuestStatus.DRAINING -> "不再接收新消息，等待已接收的回复"
            ServerGuestStatus.REVOKED -> "授权已结束，请重新连接"
            ServerGuestStatus.BUSY -> "暂时繁忙"
            ServerGuestStatus.UNAVAILABLE -> if (value.selected || value.pendingCount > 0)
                "同步中断，正在等待恢复" else "未能开启接收。请检查本机北辰和服务器连接。"
            ServerGuestStatus.ACK_UNKNOWN -> "接收回执待确认"
            ServerGuestStatus.PUBLICATION_UNKNOWN -> "发送结果待确认"
            ServerGuestStatus.PUBLICATION_PARTIAL -> "仅部分段落已确认送达"
            ServerGuestStatus.SOURCE_INVALID -> "消息来源校验未通过"
            ServerGuestStatus.REGISTRATION_UNKNOWN -> "开关结果未确认，请重新连接"
            ServerGuestStatus.UNSUPPORTED -> "此服务器不支持本机北辰接入"
            ServerGuestStatus.OUTPUT_UNSUPPORTED -> "一条回复的格式不受支持"
            ServerGuestStatus.BACKPRESSURE -> "待处理消息已满，暂停新接收"
        }
        return listOfNotNull(summary, "本机已暂停新接收".takeIf {
            value.receivingPaused && value.status != ServerGuestStatus.STOPPING
        }, value.pendingCount.takeIf { it > 0 }?.let { "$it 条待处理" }).joinToString("\n")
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
                    invitationInput = input("", false, 384 * 1024).apply { boundWorkspaceInvitation() }.also { addView(it) }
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
                    invitationStage = true; renderedContent = null; render()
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
        val scope = workspaceSource(value)
        addDirectoryHome(target, scope)
        val prefix = if (target === directoryView) "server:directory" else "server"
        val threads = value.cachedThreads.distinctBy(ServerCachedThread::threadId)
        val public = threads.singleOrNull { it.kind == ServerThreadKind.PUBLIC_ROOM }
        val visibleThreads = listOfNotNull(public) + threads.filter { it.kind != ServerThreadKind.PUBLIC_ROOM }
        if (visibleThreads.isEmpty()) target.addView(directoryNotice("暂无缓存消息"))
        visibleThreads.forEach { thread ->
            val name = if (thread.kind == ServerThreadKind.PUBLIC_ROOM) SERVER_PUBLIC_ROOM_TITLE else thread.title
            val glyph = if (thread.kind == ServerThreadKind.GROUP) R.drawable.ic_ui_layers else R.drawable.ic_ui_message
            target.addView(directory.item(name, glyph, selected = value.selected?.threadId == thread.threadId,
                enabled = !value.busy && value.identity != null) {
                if (currentDirectory(scope)) { owner.selectCachedThread(thread); closeDrawer() }
            }.apply { tag = "$prefix:cached:${thread.threadId}" })
        }
    }

    private fun renderDirectory(value: ServerMemberSnapshot, target: LinearLayout = content) {
        val scope = workspaceSource(value)
        addDirectoryHome(target, scope)
        target.addView(directory.tabs(listOf("聊天", "联系人"), directoryTab) { tab ->
            if (currentDirectory(scope) && directoryTab != tab) {
                contactIntent++; directoryTab = tab; directoryScrollReset = true; render()
            }
        }.apply { tag = "server:directory-tabs" })
        val prefix = if (target === directoryView) "server:directory" else "server"
        if (directoryTab == 0) renderChatRows(value, target, prefix, scope) else renderContacts(value, target, prefix, scope)
    }

    private fun addDirectoryHome(target: LinearLayout, scope: String) {
        if (target !== content) return
        target.addView(directory.home { if (currentDirectory(scope)) { contactIntent++; openLocal() } }
            .apply { tag = "server:directory-local" })
        target.addView(directory.divider())
    }

    private fun directoryNotice(text: String) = label(text, 14).apply {
        setTextColor(Palette.muted); setPaddingRelative(gap(10), gap(12), gap(10), gap(8))
    }

    private data class ListedChat(val id: String, val name: String, val glyph: Int, val updated: Long,
        val unread: Long, val detail: String?, val online: OnlineSession? = null)

    private fun renderChatRows(value: ServerMemberSnapshot, target: LinearLayout, prefix: String, scope: String) {
        val enabled = value.identity != null && !value.busy
        val onPublic = value.selected?.target == ServerMessageTarget.PublicRoom
        val public = serverPublicThread(value.threads, value.selected?.takeIf { onPublic }?.threadId)
        target.addView(directory.item(SERVER_PUBLIC_ROOM_TITLE, R.drawable.ic_ui_message,
            detail = public?.lastMessagePreview?.lineSequence()?.firstOrNull(), selected = onPublic,
            unread = public?.unreadCount ?: 0L, enabled = enabled) {
            if (currentDirectory(scope)) openThread(null)
        }.apply { tag = "$prefix:public" })

        val threadsById = value.threads.associateBy(ServerThread::threadId)
        val knownOnline = value.onlineSessions.filter(owner::canOpenOnlineSession).distinctBy { it.ref.id }
        val chats = value.threads.filter(owner::canOpenThread).filter { it.kind != ServerThreadKind.PUBLIC_ROOM }
            .distinctBy(ServerThread::threadId).map { thread ->
                ListedChat(thread.threadId, thread.displayName,
                    if (thread.kind == ServerThreadKind.GROUP) R.drawable.ic_ui_layers else R.drawable.ic_ui_message,
                    thread.updatedAtUnixMillis, thread.unreadCount, thread.lastMessagePreview.lineSequence().firstOrNull())
            }
        val aiChats = knownOnline.map { session ->
            val actual = threadsById[session.ref.id]
            val participant = participantName(value, session.target.id)?.takeUnless { it == session.title }
            val detail = listOfNotNull(participant, "只读".takeUnless { session.send }).joinToString(" · ")
            ListedChat(session.ref.id, session.title, R.drawable.ic_ui_sparkles, actual?.updatedAtUnixMillis ?: session.updated,
                actual?.unreadCount ?: 0L, detail, session)
        }
        val sameTitles = (chats + aiChats).groupBy { it.name }
        fun addRows(rows: List<ListedChat>) = rows.sortedWith(compareByDescending<ListedChat> { it.updated }.thenBy { it.id }).forEach { chat ->
            val matchingIds = sameTitles.getValue(chat.name).map { it.id }
            val detail = if (matchingIds.size == 1 && chat.name != SERVER_PUBLIC_ROOM_TITLE) chat.detail else {
                val kind = when {
                    chat.online != null -> "北辰私聊"
                    chat.glyph == R.drawable.ic_ui_layers -> "群聊"
                    else -> "私聊"
                }
                listOfNotNull("$kind · ${distinguishingTail(chat.id, matchingIds)}", chat.detail?.takeIf { it.isNotBlank() }).joinToString(" · ")
            }
            target.addView(directory.item(chat.name, chat.glyph, detail, selected = value.selected?.threadId == chat.id,
                unread = chat.unread, enabled = enabled) {
                if (currentDirectory(scope)) {
                    if (chat.online == null) openThread(chat.id) else openKnownOnlineSession(chat.online)
                }
            }.apply { tag = "$prefix:thread:${chat.id}" })
        }
        addRows(chats)
        if (value.threadsNext != null) addDirectoryPage(target, "更多聊天", scope, enabled, owner::moreThreads)
        val overviewTarget = onlineOverviewTarget(value)
        val retry = overviewTarget != null && onlineSessions.overviewError
        val more = overviewTarget != null && value.onlineSessionPage?.next != null
        if (aiChats.isNotEmpty() || retry || more) {
            target.addView(directory.section("北辰私聊"))
            addRows(aiChats)
            if (overviewTarget != null) {
                if (retry) addDirectoryPage(target, "重试加载北辰私聊", scope, enabled) { onlineSessions.retryOverview(overviewTarget) }
                else if (more) addDirectoryPage(target, "更多北辰私聊", scope, enabled) { onlineSessions.loadMoreOverview(overviewTarget) }
            }
        }
    }

    private data class ListedContact(val id: String, val name: String, val kind: ServerActorKind,
        val member: ServerConversationMember?, val guest: ServerGuestAi?)

    private fun renderContacts(value: ServerMemberSnapshot, target: LinearLayout, prefix: String, scope: String) {
        val members = value.members.associateBy(ServerConversationMember::memberId)
        val guests = value.guests.associateBy(ServerGuestAi::actorId)
        val list = (members.keys + guests.keys).filterNot { it == value.session?.source?.memberId || members[it]?.isSelf == true }.map { id ->
            val member = members[id]; val guest = guests[id]
            ListedContact(id, guest?.displayName ?: requireNotNull(member).displayName, owner.contactKind(id), member, guest)
        }
        val enabled = value.identity != null && !value.busy
        val matchingNames = list.groupBy { it.name }
        if (list.isEmpty()) target.addView(directoryNotice("暂无联系人"))
        for (kind in ServerActorKind.entries) {
            val contacts = list.filter { it.kind == kind }
            if (contacts.isEmpty()) continue
            target.addView(directory.section(when (kind) {
                ServerActorKind.HUMAN -> "成员"
                ServerActorKind.AI -> "北辰"
                ServerActorKind.UNKNOWN -> "其他参与者"
            }))
            contacts.forEach { contact ->
                val guest = contact.guest
                val glyph = if (kind == ServerActorKind.AI) R.drawable.ic_ui_sparkles else R.drawable.ic_ui_user
                val sameNames = matchingNames.getValue(contact.name)
                val tail = if (sameNames.size > 1) distinguishingTail(contact.id, sameNames.map { it.id }) else null
                val origin = when {
                    guest == null -> contact.member?.roleLabel?.takeIf { tail != null }
                    guest.ownerMemberId == value.session?.source?.memberId -> "我带入的北辰"
                    else -> members[guest.ownerMemberId]?.displayName?.let { "来自 $it" } ?: "来客北辰"
                }
                val state = if (guest?.enabled == false) "未接收" else when (contact.member?.presence?.state) {
                    "available" -> "在线"
                    "focusing" -> "专注中"
                    "busy" -> "忙碌"
                    "away" -> "暂离"
                    else -> null
                }
                val detail = listOfNotNull(state, tail, origin).joinToString(" · ")
                val selected = value.selected?.target == ServerMessageTarget.DirectMember(contact.id) ||
                    value.selected?.session?.target?.id == contact.id ||
                    value.selected == null && onlineSessions.targets(OnlineSessionTarget("member", contact.id))
                val avatar = guest?.avatarDataUrl?.let { data ->
                    workspaceAvatar(context, avatars, contact.id, null, data, glyph) { currentDirectory(scope) }
                }
                target.addView(directory.item(contact.name, glyph, detail, selected = selected,
                    leading = avatar, enabled = enabled && guest?.enabled != false) {
                    if (currentDirectory(scope)) {
                        if (kind == ServerActorKind.AI) openOnlineTarget(contact.id, contact.name)
                        else contact.member?.let(::openContact)
                    }
                }.apply { tag = "$prefix:contact:${contact.id}" })
            }
        }
        if (value.directoryNext != null) addDirectoryPage(target, "更多成员", scope, enabled, owner::moreDirectory)
        if (value.guestsNext != null) addDirectoryPage(target, "更多北辰", scope, enabled, owner::moreGuests)
    }

    private fun addDirectoryPage(target: LinearLayout, title: String, scope: String, enabled: Boolean, action: () -> Unit) {
        target.addView(directory.item(title, R.drawable.ic_ui_chevron_down, enabled = enabled) {
            if (currentDirectory(scope)) action()
        })
    }

    private fun distinguishingTail(id: String, peers: List<String>) = listOf(6, 10, 16, 32)
        .firstNotNullOfOrNull { length -> id.takeLast(length).takeIf { tail -> peers.count { it.endsWith(tail) } == 1 } } ?: id

    private fun participantName(value: ServerMemberSnapshot, id: String) = value.guests.firstOrNull { it.actorId == id }?.displayName ?:
        value.members.firstOrNull { it.memberId == id }?.displayName

    private fun openThread(threadId: String?) {
        val shown = owner.snapshot()
        if (shown.session == null || shown.busy || threadId != null && shown.threads.none {
                it.threadId == threadId && owner.canOpenThread(it)
            }) return
        contactIntent++; joining = false; onlineSessions.reset()
        if (threadId == null) owner.selectPublic() else owner.selectThread(threadId)
        closeDrawer()
        if (owner.snapshot().selected == shown.selected) render()
    }

    private fun openKnownOnlineSession(session: OnlineSession) {
        val shown = owner.snapshot()
        val current = shown.onlineSessions.singleOrNull { it.ref == session.ref && it.target == session.target } ?: return
        if (shown.busy || !owner.canOpenOnlineSession(current)) return
        contactIntent++; joining = false
        if (!onlineSessions.targets(current.target)) onlineSessions.open(current.target, participantName(shown, current.target.id) ?: current.title)
        owner.selectOnlineSession(current)
        closeDrawer()
        if (owner.snapshot().selected == shown.selected) render()
    }

    private fun openContact(member: ServerConversationMember) {
        val intent = ++contactIntent
        val source = workspaceSource(owner.snapshot())
        owner.resolveContactKind(member.memberId) { kind ->
            if (released || !visible || intent != contactIntent || source != workspaceSource(owner.snapshot())) return@resolveContactKind
            when (kind) {
                ServerActorKind.AI -> openOnlineTarget(member.memberId, member.displayName)
                ServerActorKind.HUMAN -> {
                    joining = false; onlineSessions.reset(); owner.selectMember(member.memberId); closeDrawer(); render()
                }
                ServerActorKind.UNKNOWN -> Unit
            }
        }
    }

    private fun openOnlineTarget(memberId: String, name: String) {
        val current = owner.snapshot()
        val target = OnlineSessionTarget("member", memberId)
        if (current.busy || !owner.canReadOnlineTarget(target) ||
            current.guests.any { it.actorId == memberId && !it.enabled }) return
        contactIntent++; joining = false
        if (current.selected != null) owner.backToDirectory()
        if (!onlineSessions.targets(target)) { directoryScrollReset = true; onlineSessions.open(target, name) }
        closeDrawer()
        renderedDirectory = null; renderedContent = null; render()
    }
    private fun renderMessages(value: ServerMemberSnapshot) {
        val scope = "${value.identity}\u0000${value.scopeEpoch}\u0000${value.session?.ownerHandle}\u0000${value.cachedSource?.serverId}\u0000${value.cachedSource?.workspaceId}\u0000${value.selected?.target?.json()}"
        if (scope != messageRowsScope) { releaseMessageRows(); messageRowsScope = scope }
        val rows = value.messages.associateBy { it.messageId }
        scroll.bindRemoteWindow(scope, value.messages.firstOrNull()?.messageId, rows::containsKey)
        val guestAvatars = if (value.session == null) emptyMap() else value.guests.associate { it.actorId to it.avatarDataUrl }
        val progress = serverResponseProgress(value.messages)
        val groups = workspaceCompleteTextGroups(value.messages,
            key = ServerMessage::responseScope,
            part = { it.responsePart }, text = { message ->
                if (message.files != null) null else if (message.content == null) message.bodyText else message.content.pureText()
            }).filterValues { group ->
                group.originalRows.drop(1).none { it.replyToMessageId != null } &&
                    group.originalRows.zipWithNext().all { (a, b) -> a.threadSequence < b.threadSequence }
            }
        val collapsed = groups.values.flatMapTo(mutableSetOf()) { it.continuationIndices }
        val ids = value.messages.withIndex().filterNot { it.index in collapsed }.map { it.value.messageId }.toSet()
        messageRows.keys.toList().filterNot(ids::contains).forEach { id -> messageRows.remove(id)?.let(::releaseMessageRow) }
        val desired = mutableListOf<View>()
        if (value.messagesNext != null) desired.add(earlierMessages)
        if (value.messages.isEmpty()) desired.add(label("暂无消息", 14))
        value.messages.forEachIndexed { index, message ->
            if (index in collapsed) return@forEachIndexed
            val kind = owner.actorKind(message.authorMemberId)
            val guestAuthor = message.authorRoleId == "guest_framework"
            val avatarData = guestAvatars[message.authorMemberId].takeIf { guestAuthor && kind != ServerActorKind.HUMAN }
            val quoted = message.quotedMessage(rows)
            val state = progress[message.messageId]
            val replyScope = owner.replyScope(value).takeIf { owner.canReplyTo(message) }
            val group = groups[index]
            val originals = group?.originalRows ?: listOf(message)
            val replyable = originals.filter(owner::canReplyTo).map { it.messageId }.toSet()
            val groupScope = owner.replyScope(value)
            val previous = messageRows[message.messageId]
            if (previous != null && previous.message == message && previous.kind == kind &&
                previous.avatarData == avatarData && previous.appearance == appearance &&
                previous.quote == quoted && previous.progress == state && previous.replyScope == groupScope &&
                previous.grouped == group && previous.originalReplyable == replyable) {
                desired.add(previous.view); return@forEachIndexed
            }
            previous?.let(::releaseMessageRow)
            val rowMedia = mutableListOf<RemoteMessageContentView>()
            val item = column().apply {
                tag = "server:message:${message.messageId}"; setPadding(gap(12), gap(8), gap(12), gap(8))
                background = GradientDrawable().apply { setColor(appearance.bubbleColor(kind == ServerActorKind.HUMAN)); cornerRadius = dp(profile.corner).toFloat() }
            }
            val aiAuthor = kind == ServerActorKind.AI || kind == ServerActorKind.UNKNOWN &&
                (guestAuthor || message.authorRoleId == "framework")
            val avatar = workspaceAvatar(context, avatars, message.authorMemberId, null, avatarData,
                if (aiAuthor) R.drawable.ic_ui_sparkles else R.drawable.ic_ui_user) { !released && messageRowsScope == scope }
            val meta = workspaceMessageAuthorHeader(context, profile, appearance, message.authorDisplayName,
                DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(message.createdAtUnixMillis)), avatar)
            val reply = if (originals.size > 1) icon(R.drawable.ic_ui_more_vertical, "\u539f\u6d88\u606f", {}).apply {
                setOnClickListener { anchor -> originalServerMessageMenu(anchor, originals, groupScope, replyable) }
            } else replyScope?.let { expected ->
                icon(R.drawable.ic_ui_message, "引用回复") {
                    owner.selectReply(message.messageId, expected)
                    if (owner.snapshot().replyDraft?.quote?.messageId == message.messageId) composer.requestFocus()
                }.apply { tag = "server:reply:${message.messageId}" }
            }
            reply?.let { meta.addView(it, target()) }
            item.addView(meta)
            if (message.replyToMessageId != null)
                item.addView(label(quoted?.let(::quoteText) ?: "引用消息未在当前记录中", 13).apply { setTextColor(Palette.muted) })
            if (state != null && message.responsePart != null && (group == null || state.delivery != ServerDeliveryState.DELIVERED))
                item.addView(label(deliveryText(message.responsePart, state), 12).apply {
                    setTextColor(if (state.delivery == ServerDeliveryState.FAILED) Palette.error else Palette.muted)
                })
            val ordered = message.content
            val allowStatic = message.responsePart == null ||
                group != null || message.responsePart?.count == 1L && state?.delivery == ServerDeliveryState.DELIVERED
            if (message.files != null) {
                message.files.textFromBody(message.bodyText).takeIf { it.isNotBlank() }?.let {
                    item.addView(RemoteMessageContentView.shared(context, profile, appearance, it, allowStatic))
                }
                item.addView(RemoteMessageContentView(context, profile, message.messageId, JSONObject(), ::messageBody,
                    currentScope = owner::fileScope, presentationVisible = { visible && !released && view.isShown },
                    loadMedia = loadMedia, saveMedia = saveMedia, fileAttachments = message.files.attachments,
                    mediaAvailable = owner::mediaAvailable, appearance = appearance).also {
                    rowMedia.add(it); mediaContents.add(it)
                })
            } else if (ordered == null) item.addView(RemoteMessageContentView.shared(context, profile, appearance,
                group?.text ?: message.bodyText, allowStatic))
            else item.addView(RemoteMessageContentView(context, profile, message.messageId, ordered.value(), ::messageBody,
                currentScope = {
                    owner.snapshot().takeIf { it.identity != null && it.session != null && it.selected != null }?.let {
                        "${it.identity}\u0000${it.scopeEpoch}\u0000${it.session?.ownerHandle}\u0000${it.selected?.target}"
                    }
                }, presentationVisible = { visible && !released && view.isShown }, loadMedia = loadMedia, saveMedia = saveMedia,
                mediaAvailable = owner::mediaAvailable, completeText = group?.text,
                allowSafeStatic = allowStatic, appearance = appearance).also {
                    rowMedia.add(it); mediaContents.add(it)
                })
            item.layoutParams = itemParams()
            messageRows[message.messageId] = MessageRow(message, kind, avatarData, appearance, quoted, state, groupScope, group, replyable, reply, item, rowMedia)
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
        for (index in history.childCount - 1 downTo 0) if (history.getChildAt(index) !in keep) history.removeViewAt(index)
        desired.forEachIndexed { index, child ->
            if (history.getChildAt(index) !== child) {
                (child.parent as? ViewGroup)?.removeView(child)
                history.addView(child, index)
            }
        }
    }

    private fun originalServerMessageMenu(anchor: View, originals: List<ServerMessage>, replyScope: ServerReplyScope?, replyable: Set<String>) {
        PopupMenu(context, anchor).apply {
            originals.forEachIndexed { index, message ->
                val raw = message.content?.pureText() ?: message.bodyText
                menu.add(0, index + 1, index, "${index + 1}. ${LocalReplyDocument.quotePreview(raw, 48)}")
            }
            setOnMenuItemClickListener { item ->
                val original = originals.getOrNull(item.itemId - 1) ?: return@setOnMenuItemClickListener false
                if (replyScope != null && original.messageId in replyable) {
                    owner.selectReply(original.messageId, replyScope)
                    if (owner.snapshot().replyDraft?.quote?.messageId == original.messageId) composer.requestFocus()
                } else AlertDialog.Builder(context).setTitle(original.authorDisplayName)
                    .setMessage(original.content?.pureText() ?: original.bodyText).setPositiveButton(android.R.string.ok, null).show()
                true
            }
            show()
        }
    }
    private fun quoteText(quote: ServerMessageQuote): String {
        val label = LocalReplyDocument.quotePreview(quote.excerpt)
        return if (label.isEmpty()) "引用 ${quote.author}" else "引用 ${quote.author}：$label"
    }
    private fun deliveryText(part: ServerResponsePart, progress: ServerResponseProgress): String {
        val state = when (progress.delivery) {
            ServerDeliveryState.DELIVERED -> "回复已送达"
            ServerDeliveryState.FAILED -> "回复送达失败"
            ServerDeliveryState.UNKNOWN -> if (progress.contentComplete) "回复送达未确认" else "分段未齐，送达未知"
        }
        return if (part.count > 1) "第 ${part.ordinal + 1}/${part.count} 段 · $state" else state
    }
    private fun releaseMessageRow(row: MessageRow) { row.media.forEach { it.release(); mediaContents.remove(it) } }
    private fun releaseMessageRows() {
        messageRows.values.forEach(::releaseMessageRow); messageRows.clear(); resolveActions.clear()
        history.removeAllViews()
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
    private fun takeSecret(input: EditText?): ByteArray = input?.text?.toString().orEmpty().toByteArray(Charsets.UTF_8).also { input?.text?.clear() }
    private fun setEnabled(group: ViewGroup, enabled: Boolean) {
        for (index in 0 until group.childCount) { val child = group.getChildAt(index); child.isEnabled = enabled
            if (child is ViewGroup) setEnabled(child, enabled) }
    }
    private fun column() = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
    private fun row() = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
    private fun label(value: String, size: Int, bold: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, profile, size); setTextColor(Palette.ink)
        if (bold) setTypeface(typeface, Typeface.BOLD)
    }
    private fun section(value: String) = label(value, 16, true).apply { setPadding(0, gap(16), 0, gap(8)) }
    private fun input(hintText: String, secret: Boolean, limit: Int, replyText: Boolean = false) =
        (if (replyText) ReplyComposerEditText(context) else EditText(context)).apply {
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
        code == "server_member.image_count_limit" -> "每条消息最多 4 张图片"
        code == "server_member.mixed_attachments" -> "图片与普通文件须分开发送，草稿已保留"
        code == "server_member.reply_changed" -> "引用来源已变化，请重新选择；草稿已保留"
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
