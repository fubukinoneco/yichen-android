package com.yichen.android.workspace

import android.app.AlertDialog
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.SystemClock
import android.text.Editable
import android.text.TextWatcher
import android.text.TextUtils
import android.text.InputFilter
import android.text.SpannableString
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.RelativeSizeSpan
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import com.yichen.android.ChatAppearanceValues
import com.yichen.android.ChatChrome
import com.yichen.android.CircularAvatarView
import com.yichen.android.Palette
import com.yichen.android.R
import com.yichen.android.SettingsChoiceGroup
import com.yichen.android.SettingsActionRow
import com.yichen.android.SettingsLayout
import com.yichen.android.UiDisplayProfile
import com.yichen.android.RemoteMessageContentView
import com.yichen.android.RemoteMessageMediaLoader
import com.yichen.android.RemoteMessageSaver
import com.yichen.android.RemoteConversationFilePicker
import com.yichen.android.FrameworkStickerLauncher
import com.yichen.android.workspace.server.ServerMemberOwner
import com.yichen.android.workspace.server.ServerMemberSelection
import com.yichen.android.workspace.server.ServerMemberSnapshot
import org.json.JSONObject
import java.text.DateFormat
import java.util.Date
import java.util.UUID
import kotlin.math.ceil

/** Native remote projection only. The host keeps local chat, plans, insets, navigation and identity gates. */
internal class WorkspaceUi(private val context: Context, private val owner: WorkspaceClientOwner,
    private val displayProfile: UiDisplayProfile, private val openDrawer: () -> Unit, private val changed: () -> Unit,
    private val openHome: () -> Unit,
    private val openServer: (() -> Unit)? = null,
    private val loadMedia: RemoteMessageMediaLoader? = null,
    private val openStickers: FrameworkStickerLauncher? = null,
    private val pickFiles: RemoteConversationFilePicker? = null,
    private val saveMedia: RemoteMessageSaver? = null,
    private val serverSelected: () -> Boolean = { false },
    private val serverWorkspaces: (() -> ServerMemberOwner)? = null,
    private val joinServer: (() -> Unit)? = null) {
    val chatView = vertical().apply { tag = "workspace:chat"; setBackgroundColor(Palette.background) }
    val contactListView = vertical().apply { tag = "workspace:contacts" }
    private val avatarCache = WorkspaceAvatarCache()
    private val title = text("", 20, bold = true).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END }
    private val online = text("待确认", 13).apply { maxLines = 1 }
    private val source = text("", 13).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END }
    private val state = text("", 13).apply { tag = "workspace:status" }
    private val messages = vertical()
    private val scroll = ScrollView(context).apply { tag = "workspace:history"; isFillViewport = true; addView(messages) }
    private val composer = EditText(context).apply {
        tag = "workspace:composer"; hint = "消息"
        inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE or
            android.text.InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
        ChatChrome.editor(this, displayProfile)
        isSaveEnabled = false
    }
    private val send = ChatChrome.icon(context, displayProfile, R.drawable.ic_ui_arrow_up, "发送", primary = true).apply { tag = "workspace:send" }
    private val stickers = icon(R.drawable.ic_ui_smile, context.getString(R.string.ui_sticker_panel)).apply { tag = "workspace:stickers" }
    private val microphone = ChatChrome.unopenedMicrophone(context, displayProfile, "workspace:microphone")
    private val attachments = icon(R.drawable.ic_ui_plus, "\u6dfb\u52a0\u6587\u4ef6").apply { tag = "workspace:attachment_add" }
    private val fileDraft = vertical()
    private var renderedFiles = ""
    private val groupInfo = icon(R.drawable.ic_ui_info, "群成员").apply { tag = "workspace:group-info" }
    private val directoryBack = icon(R.drawable.ic_ui_arrow_left, "返回").apply { setOnClickListener { handleBack() } }
    private val drawer = icon(R.drawable.ic_ui_menu, "打开侧栏").apply { setOnClickListener { openDrawer() } }
    private val newSession = icon(R.drawable.ic_ui_plus, "新建会话").apply { setOnClickListener { sessionList.create() } }
    private val sessionMenu = icon(R.drawable.ic_ui_more_vertical, "会话操作").apply {
        setOnClickListener { anchor -> owner.snapshot().selectedSession?.let { sessionList.showMenu(anchor, it) } }
    }
    private val targets = vertical()
    private val sessionList = OnlineSessionListView(context, displayProfile, { sourceScope() }, ::durableSourceScope,
        { render() }, owner::onlineSessions, owner::mutateSession, owner::selectOnlineSession)
    private val directoryScroll = ScrollView(context).apply {
        addView(vertical().apply { addView(targets); addView(sessionList.view) })
        visibility = View.GONE
    }
    private lateinit var input: View
    private var targetSource: String? = null
    private var appearance = ChatAppearanceValues()
    private var rendering = false
    private var closed = false
    private var scope = ""
    private var renderedMessages = ""
    private var renderedContacts = ""
    private var dialog: AlertDialog? = null
    private var importDialog: AlertDialog? = null
    private var importPeerId: String? = null
    private var sourceActionDialog: AlertDialog? = null
    private var groupDialog: AlertDialog? = null
    private var groupDialogSource = ""
    private var sending = false
    private var stickerSending = false
    private val mediaContents = mutableListOf<RemoteMessageContentView>()
    private val unobserve: () -> Unit

    init {
        val toolbar = ChatChrome.toolbar(context, displayProfile)
        toolbar.addView(directoryBack, targetParams())
        toolbar.addView(drawer, targetParams())
        val identity = vertical().apply {
            minimumHeight = dp(displayProfile.touchTarget)
            gravity = Gravity.CENTER_VERTICAL
            setPadding(gap(8), 0, gap(8), 0)
            addView(title)
            val line = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            line.addView(online)
            line.addView(source, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = gap(8) })
            addView(line)
            contentDescription = "选择工作区"; isClickable = true
            setOnClickListener { showWorkspaceDialog() }
        }
        toolbar.addView(identity, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        toolbar.addView(groupInfo.apply { setOnClickListener { owner.snapshot().selectedGroup?.let(::showGroupMembers) } }, targetParams())
        toolbar.addView(newSession, targetParams())
        toolbar.addView(sessionMenu, targetParams())
        toolbar.addView(icon(R.drawable.ic_ui_home, context.getString(R.string.ui_open_home)).apply {
            tag = "workspace:home"; setOnClickListener { openHome() }
        }, targetParams())
        chatView.addView(toolbar)
        chatView.addView(View(context).apply { setBackgroundColor(Palette.divider) },
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(1)))
        state.setPadding(gap(12), gap(4), gap(12), gap(8)); chatView.addView(state)
        messages.setPadding(gap(12), gap(4), gap(12), gap(12))
        chatView.addView(scroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        chatView.addView(directoryScroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        chatView.addView(fileDraft)
        input = ChatChrome.composer(context, displayProfile, composer, leading = listOf(attachments, microphone), trailing = listOf(stickers, send)).apply {
            tag = "workspace:input-form"
        }
        chatView.addView(input)
        attachments.setOnClickListener {
            val captured = owner.fileScope() ?: return@setOnClickListener
            pickFiles?.invoke({ owner.fileScope() }) { selected -> owner.addFiles(selected, captured) }
        }
        stickers.setOnClickListener {
            val captured = stickerScope() ?: return@setOnClickListener
            openStickers?.invoke(::stickerScope) { prepared ->
                if (captured != stickerScope() || stickerSending) return@invoke
                stickerSending = true; updateSend()
                owner.sendSticker(prepared) { accepted, error ->
                    if (closed || captured != stickerIdentityScope()) return@sendSticker
                    stickerSending = false
                    if (!accepted && error != null) composer.error = notice(error)
                    updateSend()
                }
            }
        }
        composer.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                if (!rendering && !closed) owner.setDraft(s?.toString() ?: "")
                updateSend()
            }
            override fun afterTextChanged(s: Editable?) = Unit
        })
        send.setOnClickListener {
            val before = composer.text.toString(); val capturedScope = scope
            if (before.isBlank() && snapshotFiles() == null || sending) return@setOnClickListener
            sending = true; updateSend()
            owner.submit(before) { accepted, error ->
                if (closed || scope != capturedScope) return@submit
                sending = false
                if (accepted && scope == capturedScope && composer.text.toString() == before) {
                    rendering = true; composer.setText(""); rendering = false
                }
                if (!accepted && error != null) composer.error = notice(error)
                updateSend()
            }
        }
        unobserve = owner.observe { render() }
        render()
    }

    fun applyAppearance(value: ChatAppearanceValues) {
        if (appearance == value) return
        appearance = value; renderedMessages = ""; render()
    }

    fun handleBack(): Boolean {
        if (!chatView.isShown || targetSource != sourceScope()) return false
        when {
            owner.snapshot().selectedSession != null -> owner.leaveOnlineSession()
            sessionList.active() -> { owner.leaveOnlineSession(); sessionList.reset() }
            else -> targetSource = null
        }
        render()
        return true
    }

    private fun showOnlineTargets() {
        targetSource = sourceScope(); sessionList.reset()
        owner.leaveOnlineSession()
        render(); changed()
    }

    private fun openExisting(conversation: String) {
        targetSource = null; sessionList.reset()
        owner.selectContact(conversation); render(); changed()
    }

    private fun showTarget(contact: WorkspaceContact) {
        val actor = contact.actorId ?: return
        targetSource = sourceScope()
        owner.leaveOnlineSession()
        sessionList.open(OnlineSessionTarget("actor", actor), contact.name)
        render(); changed()
    }

    fun render() {
        if (closed) return
        val snapshot = owner.snapshot()
        if (targetSource != null && targetSource != sourceScope(snapshot)) {
            targetSource = null; sessionList.reset()
        }
        val managed = snapshot.selectedSession
        if (managed != null && targetSource == null) {
            targetSource = sourceScope(snapshot)
            sessionList.open(managed.target, snapshot.selectedContact?.name ?: "联网北辰")
        }
        val onlineDirectory = targetSource != null && (managed == null || !sessionList.targets(managed.target))
        val onlineTargetList = onlineDirectory && !sessionList.active()
        val onlineSessionList = onlineDirectory && !onlineTargetList
        directoryBack.visibility = if (targetSource != null) View.VISIBLE else View.GONE
        drawer.visibility = if (targetSource == null || onlineTargetList) View.VISIBLE else View.GONE
        newSession.visibility = if (onlineSessionList) View.VISIBLE else View.GONE
        sessionMenu.visibility = if (snapshot.selectedSession?.let { it.rename || it.close } == true) View.VISIBLE else View.GONE
        directoryScroll.visibility = if (onlineDirectory) View.VISIBLE else View.GONE
        targets.visibility = if (onlineTargetList) View.VISIBLE else View.GONE
        sessionList.view.visibility = if (onlineSessionList) View.VISIBLE else View.GONE
        scroll.visibility = if (onlineDirectory) View.GONE else View.VISIBLE
        input.visibility = if (onlineDirectory) View.GONE else View.VISIBLE
        if (onlineTargetList) {
            targets.removeAllViews()
            val contacts = snapshot.contacts.filterNot { it.public }
            if (contacts.isEmpty()) targets.addView(text(if (snapshot.busy) "正在加载" else "暂无联网北辰", 14).apply {
                setPadding(gap(12), gap(8), gap(12), gap(8))
            })
            contacts.forEach { contact -> targets.addView(onlineDirectoryRow(context, displayProfile,
                R.drawable.ic_ui_sparkles, contact.name, contactPresence(snapshot, contact)) { showTarget(contact) }) }
            if (snapshot.directoryHasMore) targets.addView(command("更多北辰", R.drawable.ic_ui_chevron_down) { owner.loadMoreContacts() })
        }
        val nextScope = "${sourceScope(snapshot)}\u0000${snapshot.selectedConversationId}"
        if (groupDialogSource != sourceScope(snapshot)) {
            groupDialog?.dismiss(); groupDialog = null
        }
        avatarCache.project("${snapshot.identity}\u0000${snapshot.scopeEpoch}")
        if (scope != nextScope) {
            scope = nextScope; renderedMessages = ""; composer.error = null; stickerSending = false; sending = false
            rendering = true; composer.setText(snapshot.draft); composer.setSelection(composer.length()); rendering = false
        }
        val peer = snapshot.peers.find { it.id == snapshot.selectedPeerId }
        title.text = when {
            onlineTargetList -> "联网北辰"
            onlineSessionList -> sessionList.title ?: "会话"
            else -> snapshot.selectedConversationName ?: peer?.label ?: "工作区"
        }
        val presenceLabel = contactPresence(snapshot, snapshot.selectedContact)
        val connected = presenceLabel == "在线"
        online.text = snapshot.selectedGroup?.let { "群聊 · ${it.memberCount} 人" } ?: presenceLabel
        online.setTextColor(if (connected) Palette.accent else Palette.muted)
        online.setCompoundDrawablesRelativeWithIntrinsicBounds(if (snapshot.selectedGroup != null) R.drawable.ic_ui_layers else
            if (connected) R.drawable.ic_ui_check else R.drawable.ic_ui_network, 0, 0, 0)
        online.compoundDrawableTintList = ColorStateList.valueOf(if (connected) Palette.accent else Palette.muted)
        online.compoundDrawablePadding = gap(4)
        source.text = peer?.let { "远端 · ${it.label}" } ?: ""
        title.contentDescription = listOfNotNull(snapshot.selectedConversationName, source.text.takeIf { it.isNotEmpty() }).joinToString("，")
        source.contentDescription = peer?.let { "远端工作区 ${it.label}，来源设备 ${it.deviceId}" }
        state.text = snapshot.error?.let(::notice) ?: if (snapshot.selectedCachedConversation != null) "\u79bb\u7ebf\u7f13\u5b58" else if (snapshot.contacts.isEmpty() && peer != null && !snapshot.busy)
            "尚未取得来源工作区的联系人" else ""
        state.setTextColor(if (snapshot.error?.contains("incompatible") == true) Palette.muted else Palette.error)
        state.visibility = if (state.text.isEmpty()) View.GONE else View.VISIBLE
        groupInfo.visibility = if (snapshot.selectedGroup != null) View.VISIBLE else View.GONE
        composer.isEnabled = !onlineDirectory && snapshot.identity != null && snapshot.canSend
        attachments.isEnabled = composer.isEnabled && !sending && !snapshot.busy && pickFiles != null
        val filesKey = snapshot.draftFiles?.json.orEmpty() + scope
        if (filesKey != renderedFiles) {
            renderedFiles = filesKey; fileDraft.removeAllViews()
            snapshot.draftFiles?.attachments?.forEach { file ->
                val id = file.getJSONObject("file_ref").getString("file_id")
                val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
                row.addView(text(file.getString("display_name"), 13), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                row.addView(icon(R.drawable.ic_ui_x, "\u79fb\u9664\u6587\u4ef6").apply { setOnClickListener { owner.removeFile(id) } }, targetParams())
                fileDraft.addView(row)
            }
        }
        fileDraft.visibility = if (onlineDirectory || snapshot.draftFiles == null) View.GONE else View.VISIBLE
        updateSend()
        val messageKey = snapshot.messages.joinToString("|") { it.id + ":" + it.author.avatar.hashCode() + ":" + it.content?.json.hashCode() + ":" + it.files?.json.hashCode() } +
            snapshot.pending.joinToString("|") { it.mutationId + ":" + it.state + ":" + it.error } + ":" + snapshot.historyHasMore +
            snapshot.contacts.filterNot { it.public }.joinToString("|") { it.key + ":" + it.revision + ":" + it.name + ":" + it.avatar.hashCode() }
        if (messageKey != renderedMessages) {
            renderedMessages = messageKey
            renderMessages(snapshot)
        }
        val contactKey = snapshot.contacts.joinToString("|") { it.key + ":" + it.revision + ":" + it.name + ":" + it.avatar.hashCode() + ":" + contactPresence(snapshot, it) } +
            snapshot.groups.joinToString("|") { it.conversationId + ":" + it.name + ":" + it.memberCount } +
            snapshot.groupPending.joinToString("|") { it.mutationId + ":" + it.state + ":" + it.error } +
            ":" + snapshot.selectedConversationId + ":" + snapshot.directoryHasMore + ":" + snapshot.groupsHasMore + ":" + snapshot.error + ":" + snapshot.cachedConversations
        if (contactKey != renderedContacts) { renderedContacts = contactKey; renderContacts(snapshot) }
    }

    private fun renderMessages(snapshot: WorkspaceSnapshot) {
        val oldY = scroll.scrollY
        val follow = messages.height <= oldY + scroll.height + dp(32)
        mediaContents.forEach { it.release() }; mediaContents.clear()
        messages.removeAllViews()
        if (snapshot.historyHasMore && snapshot.selectedCachedConversation == null) messages.addView(command("更早消息", R.drawable.ic_ui_chevron_down) { owner.loadMoreHistory() })
        if (snapshot.messages.isEmpty() && snapshot.pending.isEmpty()) messages.addView(text(
            if (snapshot.selectedConversationId == null) "等待来源目录" else "暂无消息", 14).apply { setPadding(0, gap(16), 0, gap(16)) })
        for (message in snapshot.messages) {
            val human = message.author.kind == "human"
            val row = bubble(human).apply { tag = "workspace:message:${message.id}" }
            val aiContact = snapshot.contacts.find { !it.public && it.key == message.author.key }
            val identity = authorRow(message.author.name,
                if (human) message.author.avatar else aiContact?.avatar,
                message.author.key, if (human) workspaceHash(message.author.avatar ?: "") else aiContact?.revision,
                DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(message.createdAtMillis)))
            row.addView(identity)
            val ordered = message.content
            if (message.files != null) {
                message.files.textFromBody(message.body).takeIf { it.isNotBlank() }?.let { row.addView(body(it)) }
                row.addView(RemoteMessageContentView(context, displayProfile, message.id, JSONObject(), ::body,
                    currentScope = { owner.snapshot().receivedFileScope }, presentationVisible = { !closed && chatView.isShown },
                    loadMedia = loadMedia, saveMedia = saveMedia, mediaAvailable = owner::mediaAvailable,
                    fileAttachments = message.files.attachments).also(mediaContents::add))
            } else if (ordered == null) row.addView(body(message.body))
            else row.addView(RemoteMessageContentView(context, displayProfile, message.id, ordered.value(), ::body,
                currentScope = {
                    owner.snapshot().takeIf { it.identity != null && it.selectedPeerId != null && it.selectedConversationId != null }
                        ?.let { "${sourceScope(it)}\u0000${it.selectedConversationId}" }
                }, presentationVisible = { !closed && chatView.isShown }, loadMedia = loadMedia, saveMedia = saveMedia,
                mediaAvailable = owner::mediaAvailable).also(mediaContents::add))
            messages.addView(row, itemParams())
        }
        for (pending in snapshot.pending) {
            val row = bubble(true).apply { tag = "workspace:pending:${pending.mutationId}" }
            row.addView(authorRow(pending.author.name, pending.author.avatar, pending.author.key,
                workspaceHash(pending.author.avatar ?: ""), ""))
            val label = when (pending.state) {
                WorkspacePublication.PENDING_MANUAL -> "待发送"
                WorkspacePublication.ATTEMPTING -> "发送中"
                WorkspacePublication.PUBLICATION_UNCERTAIN -> "发布待确认"
                WorkspacePublication.CONFIRMED -> "已发布"
            }
            row.addView(text(label, 12).apply { setTextColor(Palette.muted) })
            row.addView(body(pending.body))
            row.addView(command("再次发送", R.drawable.ic_ui_refresh) { owner.retry(pending.mutationId) }.apply {
                tag = "workspace:retry:${pending.mutationId}"
                isEnabled = pending.state != WorkspacePublication.ATTEMPTING && snapshot.receivePeerId == snapshot.selectedPeerId
            })
            messages.addView(row, itemParams())
        }
        scroll.post {
            if (!closed) if (follow) scroll.fullScroll(View.FOCUS_DOWN) else scroll.scrollTo(0, oldY)
        }
    }

    private fun renderContacts(snapshot: WorkspaceSnapshot) {
        contactListView.removeAllViews()
        if (snapshot.contacts.isEmpty()) {
            contactListView.addView(text(snapshot.error?.let(::notice) ?: "尚未取得来源联系人", 14).apply {
                setPadding(gap(12), gap(12), gap(12), gap(12))
            })
        }
        fun contactRow(contact: WorkspaceContact) {
            val row = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                minimumHeight = dp(maxOf(48, displayProfile.conversationRowMin))
                setPadding(gap(12), gap(8), gap(12), gap(8))
                tag = "workspace:contact:${contact.key}"
                isSelected = snapshot.selectedContact?.conversationId == contact.conversationId
                setBackgroundColor(if (isSelected) Palette.accentSoft else Palette.surface)
                contentDescription = "${contact.name}，${contact.deviceId}，${contact.workspaceId}"
                setOnClickListener {
                    if (contact.public) openExisting(contact.conversationId)
                    else showTarget(contact)
                }
            }
            val edge = avatarEdge()
            row.addView(avatar(contact.key, contact.revision, contact.avatar), LinearLayout.LayoutParams(edge, edge))
            val labels = vertical().apply {
                addView(text(contact.name + " · " + contactPresence(snapshot, contact), 15, true).apply {
                    maxLines = 2; ellipsize = TextUtils.TruncateAt.END; contentDescription = contact.name
                })
                addView(text(if (contact.public) "公共对话" else "AI 私聊 · ${contact.deviceId.take(12)}", 12).apply {
                    maxLines = 1; ellipsize = TextUtils.TruncateAt.END; setTextColor(Palette.muted)
                    contentDescription = "来源设备 ${contact.deviceId}，工作区 ${contact.workspaceId}"
                })
            }
            row.addView(labels, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = gap(8) })
            contactListView.addView(row)
        }
        snapshot.contacts.filter { it.public }.forEach(::contactRow)
        snapshot.cachedConversations.filter { cached -> snapshot.contacts.none { it.conversationId == cached.conversationId } &&
            snapshot.groups.none { it.conversationId == cached.conversationId } }.forEach { cached ->
            contactListView.addView(command("${cached.title} · \u7f13\u5b58", R.drawable.ic_ui_message) { openExisting(cached.conversationId) })
        }
        val groupHeader = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(gap(12), gap(4), gap(4), 0)
            addView(text("群聊", 14, true), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        }
        contactListView.addView(groupHeader)
        snapshot.groups.forEach { group ->
            val row = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                minimumHeight = dp(maxOf(48, displayProfile.conversationRowMin)); setPadding(gap(12), gap(8), gap(12), gap(8))
                tag = "workspace:group:${group.conversationId}"; isSelected = snapshot.selectedGroup?.conversationId == group.conversationId
                setBackgroundColor(if (isSelected) Palette.accentSoft else Palette.surface)
                contentDescription = "${group.name}，群聊，${group.memberCount} 人"
                setOnClickListener { openExisting(group.conversationId) }
            }
            row.addView(android.widget.ImageView(context).apply {
                setImageResource(R.drawable.ic_ui_layers); imageTintList = ColorStateList.valueOf(Palette.muted)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LinearLayout.LayoutParams(avatarEdge(), avatarEdge()))
            row.addView(vertical().apply {
                addView(text(group.name, 15, true).apply { maxLines = 2; ellipsize = TextUtils.TruncateAt.END })
                addView(text("${group.memberCount} 人", 12).apply { setTextColor(Palette.muted) })
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = gap(8) })
            contactListView.addView(row)
        }
        snapshot.groupPending.forEach { pending ->
            val label = when (val request = pending.request) {
                is WorkspaceGroupRequest.Create -> "创建 ${request.displayName}"
                is WorkspaceGroupRequest.Dissolve -> "解散 ${snapshot.groups.find { it.conversationId == request.conversationId }?.name ?: "群聊"}"
            }
            contactListView.addView(vertical().apply {
                setPadding(gap(12), gap(4), gap(12), gap(8)); tag = "workspace:group-pending:${pending.mutationId}"
                addView(text(label, 14, true))
                addView(text(when (pending.state) {
                    WorkspacePublication.ATTEMPTING -> "旧结果待核对"
                    WorkspacePublication.PUBLICATION_UNCERTAIN -> "结果待确认"
                    else -> "历史记录待核对"
                }, 12).apply { setTextColor(Palette.muted) })
                addView(command("核对旧回执", R.drawable.ic_ui_refresh) { owner.reconcileGroup(pending.mutationId) }.apply {
                    tag = "workspace:group-reconcile:${pending.mutationId}"
                    isEnabled = pending.state != WorkspacePublication.ATTEMPTING && snapshot.receivePeerId == snapshot.selectedPeerId
                })
            })
        }
        if (snapshot.groupsHasMore) contactListView.addView(command("更多群聊", R.drawable.ic_ui_chevron_down) { owner.loadMoreGroups() })
        contactListView.addView(text("私聊", 14, true).apply { setPadding(gap(12), gap(12), gap(12), gap(4)) })
        if (snapshot.selectedPeerId != null) contactListView.addView(onlineDirectoryRow(context, displayProfile,
            R.drawable.ic_ui_sparkles, "联网北辰", "") { showOnlineTargets() })
        snapshot.contacts.filterNot { it.public }.forEach(::contactRow)
        if (snapshot.directoryHasMore) contactListView.addView(command("更多联系人", R.drawable.ic_ui_chevron_down) { owner.loadMoreContacts() })
    }

    private fun sourceScope(snapshot: WorkspaceSnapshot = owner.snapshot()) =
        "${snapshot.identity}\u0000${snapshot.scopeEpoch}\u0000${snapshot.selectedPeerId}"

    private fun durableSourceScope(): String = owner.snapshot().let { snapshot ->
        val peer = snapshot.peers.find { it.id == snapshot.selectedPeerId }
        "personal\u0000${snapshot.identity}\u0000${peer?.id}\u0000${peer?.deviceId}\u0000${peer?.workspaceId}"
    }

    private fun participantLabel(participant: WorkspaceParticipant) = participant.name ?:
        "${if (participant.ref.kind == "ai") "AI" else "人类"} ${participant.ref.actorId.take(8)}"

    private fun showGroupMembers(group: WorkspaceGroup) {
        if (closed) return
        groupDialog?.dismiss()
        val captured = sourceScope(); groupDialogSource = captured
        val contents = vertical().apply { setPadding(gap(12), gap(4), gap(12), gap(12)) }
        val members = vertical(); contents.addView(members)
        val feedback = text("读取中", 12); contents.addView(feedback)
        val seen = LinkedHashMap<String, WorkspaceParticipant>()
        val cursors = HashSet<String>()
        var next: String? = null
        var reading = false
        lateinit var popup: AlertDialog
        lateinit var more: Button
        fun alive() = !closed && groupDialog === popup && popup.isShowing && sourceScope() == captured
        fun load(cursor: String?) {
            if (reading || !alive()) return
            reading = true; more.isEnabled = false; feedback.text = "读取中"
            owner.readGroupMembers(group.conversationId, cursor) { value, error ->
                if (!alive()) return@readGroupMembers
                reading = false
                if (value == null) {
                    feedback.text = error?.let(::notice) ?: "成员读取失败"
                    more.text = "重试"; more.isEnabled = true; return@readGroupMembers
                }
                if (WorkspaceParticipantRef.from(value.getJSONObject("creator")) != group.creator) {
                    feedback.text = "群来源数据不一致"; return@readGroupMembers
                }
                val rows = value.getJSONArray("participants")
                more.text = "更多成员"
                for (index in 0 until rows.length()) {
                    val participant = WorkspaceParticipant.from(rows.getJSONObject(index)); seen[participant.ref.key] = participant
                }
                if (seen.size > 100) { feedback.text = "群成员数据无效"; return@readGroupMembers }
                next = workspaceOptionalString(value, "next_cursor", 32)
                if (next != null && !cursors.add(next!!)) { next = null; feedback.text = "成员分页无效" } else feedback.text = ""
                members.removeAllViews()
                seen.values.forEach { participant ->
                    members.addView(vertical().apply {
                        setPadding(0, gap(8), 0, gap(8))
                        addView(text(participantLabel(participant) + if (participant.ref == group.creator) " · 创建者" else "", 15, true))
                        addView(text("${if (participant.ref.kind == "ai") "AI" else "人类"} · ${participant.ref.deviceId.take(12)}", 12).apply { setTextColor(Palette.muted) })
                    })
                }
                more.visibility = if (next != null) View.VISIBLE else View.GONE; more.isEnabled = next != null
            }
        }
        more = command("更多成员", R.drawable.ic_ui_chevron_down) { load(next) }; contents.addView(more)
        val builder = AlertDialog.Builder(context).setTitle(group.name).setView(SettingsLayout.dialogContent(context, contents))
            .setNegativeButton("关闭", null)
        popup = builder.create(); groupDialog = popup; popup.show(); SettingsLayout.dialog(popup, displayProfile)
        load(null)
    }

    fun showWorkspaceDialog() {
        if (closed) return
        dialog?.dismiss()
        val snapshot = owner.snapshot()
        val serverVisible = serverSelected()
        val servers = serverWorkspaces?.invoke()
        val serverIdentity = servers?.snapshot()?.identity
        lateinit var popup: AlertDialog
        val contents = vertical().apply { setPadding(gap(12), gap(4), gap(12), gap(12)) }
        fun workspaceRow(target: LinearLayout, label: String, detail: String, selected: Boolean,
            description: String = "$label，$detail", actions: List<View> = emptyList(), enabled: Boolean = true, action: () -> Unit) {
            val row = SettingsActionRow(context, displayProfile).apply { gravity = Gravity.END or Gravity.CENTER_VERTICAL }
            val button = RadioButton(context).apply {
                SettingsLayout.text(this, displayProfile, 16)
                text = SpannableString("$label\n$detail").apply {
                    setSpan(ForegroundColorSpan(Palette.muted), label.length + 1, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                    setSpan(RelativeSizeSpan(displayProfile.font(13) / displayProfile.font(16)),
                        label.length + 1, length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
                isChecked = selected; contentDescription = description
                isEnabled = enabled
                minimumHeight = dp(displayProfile.touchTarget)
                setOnClickListener { action() }
            }
            row.addView(vertical().apply {
                minimumWidth = dp(112)
                addView(button, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            if (actions.isNotEmpty()) row.addView(LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                actions.forEach { addView(it, targetParams()) }
            }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            target.addView(row)
        }
        contents.addView(text("本机", 14, true))
        workspaceRow(contents, "本机", "本机个人工作区", !serverVisible && snapshot.selectedPeerId == null) {
            owner.selectLocal(); popup.dismiss(); changed()
        }
        contents.addView(text("个人设备", 14, true).apply { setPadding(0, gap(12), 0, gap(4)) })
        snapshot.peers.forEach { peer ->
            val detail = "设备 ${peer.deviceId.take(12)} · " + if (snapshot.online && snapshot.receivePeerId == peer.id) "已连接" else "未连接"
            workspaceRow(contents, peer.label, detail, !serverVisible && peer.id == snapshot.selectedPeerId,
                "${peer.label}，设备 ${peer.deviceId}，工作区 ${peer.workspaceId}",
                listOf(icon(R.drawable.ic_ui_pencil, "编辑地址").apply { setOnClickListener { popup.dismiss(); showImport(peer) } })) {
                owner.selectPeer(peer.id); popup.dismiss(); changed()
            }
        }
        if (snapshot.receivePeerId != null) contents.addView(SettingsActionRow(context, displayProfile).apply {
            addView(icon(R.drawable.ic_ui_refresh, "刷新个人设备").apply {
                tag = "workspace:refresh"; isEnabled = !snapshot.busy
                setOnClickListener { owner.refresh() }
            }, targetParams())
            addView(icon(R.drawable.ic_ui_x, "断开个人设备收信").apply {
                setOnClickListener { owner.disconnect(); popup.dismiss() }
            }, targetParams())
        })
        val personalFrequency = vertical().also(contents::addView)
        contents.addView(text("服务器", 14, true).apply { setPadding(0, gap(12), 0, gap(4)) })
        val serverRows = vertical().also(contents::addView)
        fun matches(source: ServerMemberSelection, serverId: String?, workspaceId: String?) =
            source.serverId == serverId && source.workspaceId == workspaceId
        fun active(value: ServerMemberSnapshot, source: ServerMemberSelection) =
            matches(source, value.session?.source?.serverId, value.session?.source?.workspaceId) ||
                matches(source, value.prepared?.serverId, value.prepared?.workspaceId) ||
                matches(source, value.registration?.serverId, value.registration?.workspaceId)
        fun cached(value: ServerMemberSnapshot, source: ServerMemberSelection) =
            value.cachedSource?.let { matches(source, it.serverId, it.workspaceId) } == true
        fun fresh(source: ServerMemberSelection, allowBusy: Boolean = false): ServerMemberSelection? {
            val value = servers?.snapshot() ?: return null
            if (closed || dialog !== popup || !popup.isShowing || serverIdentity == null ||
                value.identity != serverIdentity || value.busy && !allowBusy) return null
            return value.savedSources.firstOrNull { matches(source, it.serverId, it.workspaceId) }
        }
        fun refresh(source: ServerMemberSelection) {
            val current = fresh(source) ?: return
            val server = servers ?: return
            val value = server.snapshot()
            if (!active(value, current)) return
            if (value.session != null) server.refreshProjection(latest = true) else server.refresh(true)
        }
        fun showCache(source: ServerMemberSelection) {
            val current = fresh(source) ?: return
            fun openCache() {
                val selected = fresh(current) ?: return
                val before = servers!!.snapshot()
                servers.showCachedSource(selected)
                val after = servers.snapshot()
                if (before.scopeEpoch == after.scopeEpoch) return
                popup.dismiss(); openServer?.invoke()
            }
            val value = servers!!.snapshot()
            if (value.session == null && value.prepared == null && value.registration == null && owner.snapshot().receivePeerId == null) openCache()
            else {
                sourceActionDialog?.dismiss()
                sourceActionDialog = AlertDialog.Builder(context).setTitle("查看本机缓存")
                    .setMessage("将先断开当前连接，仅查看本机缓存。账号、注册资料和消息保持不变。")
                    .setNegativeButton("取消", null).setPositiveButton("查看缓存") { _, _ -> openCache() }
                    .create().also { it.show(); SettingsLayout.dialog(it, displayProfile) }
            }
        }
        fun disconnect(source: ServerMemberSelection) {
            val current = fresh(source, allowBusy = true) ?: return
            if (!active(servers!!.snapshot(), current)) return
            servers.retire()
            popup.dismiss(); owner.selectLocal(); changed()
        }
        fun clearCache(source: ServerMemberSelection) {
            val current = fresh(source) ?: return
            sourceActionDialog?.dismiss()
            sourceActionDialog = AlertDialog.Builder(context).setTitle("清理本机缓存")
                .setMessage("仅清理“${current.label}”的本机展示缓存。账号、注册资料、待发送内容、服务器消息及已保存的文件均保留。")
                .setNegativeButton("取消", null).setPositiveButton("清理") { _, _ ->
                    val selected = fresh(current) ?: return@setPositiveButton
                    val server = servers ?: return@setPositiveButton
                    server.clearCachedSource(selected) { result ->
                        if (closed || dialog !== popup || server.snapshot().identity != serverIdentity) return@clearCachedSource
                        val message = if (result.isSuccess) "已清理本机缓存" else if ((result.exceptionOrNull() as? com.yichen.android.workspace.server.ServerMemberException)?.code == "server_member.busy")
                            "当前连接正在处理，请稍后清理" else "清理未完成，请核对当前工作区"
                        android.widget.Toast.makeText(context, message, android.widget.Toast.LENGTH_SHORT).show()
                    }
                }.create().also {
                    it.show(); SettingsLayout.dialog(it, displayProfile, com.yichen.android.UiSemantics.CommandRole.DANGER)
                }
        }
        var serverRowsKey = ""
        fun renderServers() {
            val value = servers?.snapshot()
            val key = listOf(value?.identity, value?.scopeEpoch, value?.savedSources, value?.session?.source,
                value?.prepared, value?.registration, value?.busy, value?.cachedSource).hashCode().toString()
            if (key == serverRowsKey) return
            serverRowsKey = key; serverRows.removeAllViews()
            if (value == null || value.identity != serverIdentity || value.savedSources.isEmpty()) {
                serverRows.addView(text("暂无已加入的服务器", 13).apply { setTextColor(Palette.muted) }); return
            }
            value.savedSources.forEach { source ->
                val connected = matches(source, value.session?.source?.serverId, value.session?.source?.workspaceId)
                val pending = matches(source, value.prepared?.serverId, value.prepared?.workspaceId)
                val registering = matches(source, value.registration?.serverId, value.registration?.workspaceId)
                val status = when {
                    connected -> "已连接"
                    registering -> when (value.registration?.state) {
                        "approved" -> "申请已批准"; "rejected" -> "申请未获批准"; "expired" -> "申请已过期"
                        "withdrawn" -> "申请已撤回"; else -> "等待服务器审批"
                    }
                    pending -> "待登录"
                    cached(value, source) -> "本机缓存"
                    else -> "未连接"
                }
                val actions = mutableListOf<View>()
                if (active(value, source)) actions.add(icon(R.drawable.ic_ui_x, "断开连接").apply {
                    tag = "workspace:server-disconnect:${source.serverId}:${source.workspaceId}"
                    imageTintList = ColorStateList.valueOf(Palette.error)
                    setOnClickListener { disconnect(source) }
                })
                actions.add(icon(R.drawable.ic_ui_more_vertical, "服务器操作").apply {
                    isEnabled = !value.busy
                    setOnClickListener { anchor ->
                        if (fresh(source) == null) return@setOnClickListener
                        val server = servers ?: return@setOnClickListener
                        PopupMenu(context, anchor).apply {
                            menu.add(0, 1, 0, "刷新").isEnabled = active(server.snapshot(), source) && !server.snapshot().refreshing
                            menu.add(0, 2, 1, "查看本机缓存")
                            menu.add(0, 3, 2, "清理本机缓存").isEnabled = !server.snapshot().refreshing
                            setOnMenuItemClickListener { item ->
                                when (item.itemId) { 1 -> refresh(source); 2 -> showCache(source); 3 -> clearCache(source); else -> return@setOnMenuItemClickListener false }
                                true
                            }
                        }.show()
                    }
                })
                val disambiguation = if (value.savedSources.count { it.label == source.label } > 1)
                    " · ${source.serverId.take(8)} / ${source.workspaceId.take(8)}" else ""
                workspaceRow(serverRows, source.label, status + disambiguation,
                    serverSelected() && (active(value, source) || cached(value, source)),
                    "${source.label}，$status，服务器 ${source.serverId}，工作区 ${source.workspaceId}", actions, !value.busy) {
                    val current = fresh(source) ?: return@workspaceRow
                    val latest = servers!!.snapshot()
                    if (!active(latest, current) && !cached(latest, current)) servers.restore(current.serverId, current.workspaceId)
                    popup.dismiss(); openServer?.invoke()
                }
            }
        }
        renderServers()
        contents.addView(command("加入", R.drawable.ic_ui_plus) {
            val anchor = contents.findViewWithTag<View>("workspace:join") ?: return@command
            PopupMenu(context, anchor).apply {
                menu.add(0, 1, 0, "个人设备")
                menu.add(0, 2, 1, "服务器").isEnabled = joinServer != null
                setOnMenuItemClickListener { item ->
                    popup.dismiss()
                    when (item.itemId) { 1 -> showImport(null); 2 -> joinServer?.invoke(); else -> return@setOnMenuItemClickListener false }
                    true
                }
            }.show()
        }.apply { tag = "workspace:join" }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        val receiving = Switch(context).apply {
            tag = "workspace:ai-receiving"; text = "本机北辰接收工作区消息"
            SettingsLayout.text(this, displayProfile, 14)
            minimumHeight = dp(maxOf(48, displayProfile.touchTarget))
            isSaveEnabled = false; isEnabled = false
        }
        val receiveFeedback = text("", 12).apply { setTextColor(Palette.error); visibility = View.GONE }
        var projecting = false
        var receiveRevision = -1L
        var savedEnabled = false
        fun projectReceiving(value: JSONObject?, error: String?) {
            if (closed || dialog !== popup || !popup.isShowing) return
            if (value != null && value.opt("join_connected_servers") is Boolean) {
                receiveRevision = value.getLong("revision")
                savedEnabled = value.getBoolean("join_connected_servers")
            }
            projecting = true; receiving.isChecked = savedEnabled; projecting = false
            receiving.isEnabled = receiveRevision >= 0
            receiveFeedback.text = error?.let(::notice) ?: ""
            receiveFeedback.visibility = if (error == null) View.GONE else View.VISIBLE
        }
        receiving.setOnCheckedChangeListener { _, enabled ->
            if (!projecting && receiveRevision >= 0) {
                receiving.isEnabled = false
                owner.setReceivingEnabled(enabled, receiveRevision) { value, error ->
                    projectReceiving(value, error)
                    if (error == "workspace.receive_settings_conflict") owner.readReceivingSettings(::projectReceiving)
                }
            }
        }
        contents.addView(receiving)
        contents.addView(receiveFeedback)
        personalFrequency.addView(text("个人设备通信频率", 14, true).apply { setPadding(0, gap(12), 0, gap(4)) })
        val choices = SettingsChoiceGroup(context, displayProfile)
        listOf(WorkspacePowerMode.NORMAL to "标准", WorkspacePowerMode.SAVING to "省电").forEach { (mode, label) ->
            choices.addView(RadioButton(context).apply {
                id = View.generateViewId(); SettingsLayout.text(this, displayProfile, 14); text = label
                minimumHeight = dp(displayProfile.touchTarget); isChecked = snapshot.mode == mode
                setOnClickListener { owner.setPowerMode(mode) }
            })
        }
        personalFrequency.addView(choices)
        popup = AlertDialog.Builder(context).setTitle("工作区").setView(SettingsLayout.dialogContent(context, contents))
            .setNegativeButton("关闭", null).create().also { it.show(); SettingsLayout.dialog(it, displayProfile) }
        dialog = popup
        val unobserveServers = servers?.observe { if (dialog === popup && popup.isShowing) renderServers() }
        popup.setOnDismissListener { unobserveServers?.invoke(); if (dialog === popup) dialog = null }
        owner.readReceivingSettings(::projectReceiving)
    }

    private fun showImport(peer: WorkspacePeer?) {
        val key = peer?.id ?: ""
        importDialog?.takeIf { importPeerId == key }?.let { it.show(); SettingsLayout.dialog(it, displayProfile); return }
        val previous = importDialog; importDialog = null; previous?.dismiss()
        importPeerId = key
        val form = vertical().apply { setPadding(gap(16), gap(8), gap(16), gap(8)) }
        fun field(label: String, hintText: String, initial: String = "", lines: Int = 1, limit: Int): EditText {
            form.addView(text(label, 14))
            return EditText(context).apply {
                SettingsLayout.input(this, displayProfile); setText(initial); minLines = lines; maxLines = maxOf(lines, 4)
                hint = hintText; setHintTextColor(Palette.muted)
                filters = arrayOf(InputFilter.LengthFilter(limit))
                isSaveEnabled = false; form.addView(this)
            }
        }
        val locator = field("连接地址", "例如 https://my-pc.example.com:28450", peer?.locator ?: "", limit = 512)
        val invitation = if (peer == null) field("签名连接资料", "粘贴对方工作区导出的完整连接资料，不是登录密码", lines = 4, limit = 96 * 1024) else null
        val feedback = text("", 13).apply { setTextColor(Palette.error) }; form.addView(feedback)
        importDialog = AlertDialog.Builder(context).setTitle(if (peer == null) "加入个人设备" else "编辑个人设备")
            .setView(SettingsLayout.dialogContent(context, form)).setNegativeButton("返回", null).setPositiveButton("验证并保存", null)
            .create().also { popup ->
                popup.show(); SettingsLayout.dialog(popup, displayProfile)
                popup.setOnDismissListener { if (!closed && importDialog === popup) showWorkspaceDialog() }
                popup.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                    val invitationText = invitation?.text?.toString()?.trim()
                    if (invitationText != null && invitationText.toByteArray(Charsets.UTF_8).size > 96 * 1024) {
                        feedback.text = "连接资料不能超过96 KiB"; return@setOnClickListener
                    }
                    val raw = runCatching {
                        (peer?.json() ?: JSONObject().put("id", UUID.randomUUID().toString()).put("invitation",
                            invitationText))
                            .put("locator", locator.text.toString().trim())
                    }.getOrElse { feedback.text = "连接资料格式无效"; return@setOnClickListener }
                    popup.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = false
                    owner.addPeer(raw) { error ->
                        if (closed || importDialog !== popup) return@addPeer
                        popup.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = true
                        if (error == null) { importDialog = null; popup.dismiss(); dialog?.dismiss(); showWorkspaceDialog() }
                        else feedback.text = notice(error)
                    }
                }
            }
    }

    fun release() {
        if (closed) return
        closed = true; unobserve(); sessionList.release(); dialog?.dismiss(); importDialog?.dismiss(); sourceActionDialog?.dismiss(); groupDialog?.dismiss(); avatarCache.release()
        mediaContents.forEach { it.release() }; mediaContents.clear()
    }
    private fun stickerIdentityScope(): String? = owner.snapshot().takeIf {
        !closed && it.identity != null && it.selectedPeerId != null && it.canSend && directoryScroll.visibility != View.VISIBLE
    }?.let { "${sourceScope(it)}\u0000${it.selectedConversationId}" }

    private fun stickerScope(): String? = stickerIdentityScope()?.takeIf { chatView.isShown }

    private fun updateSend() {
        send.isEnabled = !closed && !sending && !stickerSending && composer.isEnabled && (composer.text.isNotBlank() || snapshotFiles() != null)
        stickers.visibility = if (openStickers == null) View.GONE else View.VISIBLE
        stickers.isEnabled = !sending && !stickerSending && stickerIdentityScope() != null
    }
    private fun snapshotFiles() = owner.snapshot().draftFiles
    private fun contactPresence(snapshot: WorkspaceSnapshot, contact: WorkspaceContact?): String {
        if (contact == null) return if (snapshot.busy) "连接中" else "待确认"
        val peer = snapshot.peers.find { it.id == snapshot.selectedPeerId }
        if (contact.public && peer != null && contact.deviceId == peer.deviceId && contact.workspaceId == peer.workspaceId)
            return if (snapshot.online && snapshot.receivePeerId == snapshot.selectedPeerId) "在线" else "离线"
        return if (contact.sourcePresence == null) "待确认" else if (
            SystemClock.elapsedRealtime() < contact.acceptedPresenceUntilElapsedMillis) "在线" else "离线"
    }
    private fun bubble(human: Boolean) = vertical().apply {
        setPadding(gap(12), gap(8), gap(12), gap(8))
        background = GradientDrawable().apply { setColor(appearance.bubbleColor(human)); cornerRadius = dp(displayProfile.corner).toFloat() }
    }
    private fun body(value: String) = text(value, 16).apply {
        setTextColor(appearance.textColor()); textSize = appearance.textSize(displayProfile.font(16))
        typeface = Typeface.create(Typeface.SANS_SERIF, appearance.fontWeight, false); setTextIsSelectable(true)
        setPadding(0, gap(6), 0, 0)
    }
    private fun authorRow(name: String, data: String?, key: String, revision: String?, time: String): LinearLayout =
        LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            val edge = avatarEdge()
            addView(avatar(key, revision, data), LinearLayout.LayoutParams(edge, edge))
            addView(text(name, 16, true).apply {
                textSize = appearance.textSize(displayProfile.font(16)); maxLines = 2; ellipsize = TextUtils.TruncateAt.END
                contentDescription = name
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = gap(8) })
            addView(text(time, 12).apply { setTextColor(Palette.muted) }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { marginStart = gap(8) })
        }
    private fun avatarEdge(): Int {
        val paint = android.text.TextPaint().apply {
            textSize = appearance.textSize(displayProfile.font(16)) * context.resources.displayMetrics.scaledDensity
            typeface = Typeface.create(Typeface.SANS_SERIF, appearance.fontWeight, false)
        }
        return ceil((paint.fontMetricsInt.descent - paint.fontMetricsInt.ascent + paint.fontMetricsInt.leading) * 1.75)
            .toInt().coerceAtLeast(dp(24))
    }
    private fun avatar(key: String, revision: String?, data: String?): CircularAvatarView = CircularAvatarView(context).apply {
        setImageResource(R.drawable.ic_ui_user); setPadding(dp(6), dp(6), dp(6), dp(6))
        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        val captured = scope
        avatarCache.request(key, revision, data, { !closed && scope == captured }) { image ->
            if (image != null) { setPadding(0, 0, 0, 0); setImageBitmap(image) }
        }
    }
    private fun vertical() = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
    private fun text(value: String, baseline: Int, bold: Boolean = false) = TextView(context).apply {
        text = value; SettingsLayout.text(this, displayProfile, baseline); setTextColor(Palette.ink)
        if (bold) setTypeface(typeface, Typeface.BOLD)
    }
    private fun icon(resource: Int, label: String) = ChatChrome.icon(context, displayProfile, resource, label)
    private fun command(label: String, resource: Int, action: () -> Unit) = Button(context).apply {
        text = label; SettingsLayout.command(this, displayProfile, resource)
        setOnClickListener { action() }
    }
    private fun targetParams() = LinearLayout.LayoutParams(dp(maxOf(48, displayProfile.touchTarget)), dp(maxOf(48, displayProfile.touchTarget)))
    private fun itemParams() = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = gap(8) }
    private fun dp(value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
    private fun gap(value: Int) = dp(displayProfile.spacing(value))
    private fun notice(code: String): String = when {
        code == "conversation.target_offline" -> "\u5bf9\u65b9\u5317\u8fb0\u5df2\u79bb\u7ebf\uff0c\u5185\u5bb9\u5df2\u4fdd\u7559\uff0c\u672a\u52a0\u5165\u8865\u6295\u961f\u5217"
        code == "conversation.files_target_unsupported" -> "\u5f53\u524d\u5317\u8fb0\u79c1\u804a\u6682\u4e0d\u652f\u6301\u666e\u901a\u9644\u4ef6\uff0c\u5185\u5bb9\u5df2\u4fdd\u7559"
        code == "workspace.file_count_limit" -> "\u6bcf\u6761\u6d88\u606f\u6700\u591a 4 \u4e2a\u6587\u4ef6"
        code == "workspace.device_approval_pending" -> "等待电脑端批准此设备"
        code == "workspace.rate_limited" -> "请求受限或来源正忙，连接已暂缓"
        code == "workspace.group_creator_required" -> "仅群创建者可解散此群"
        code.contains("receipt_mismatch") || code.contains("idempotency_conflict") -> "提交内容与原记录不一致，未重发"
        code == "workspace.receive_settings_conflict" -> "收信设置已变化，请确认当前状态后重试"
        code == "workspace.receive_disabled" -> "本机北辰的新收件已关闭，已接纳输出继续回传"
        code == "workspace.peer_stop_unconfirmed" -> "已停止本机收信，对端状态未确认"
        code == "workspace.execution_owner_unavailable" -> "本机北辰尚未就绪，源端待取消息已保留"
        code.contains("alias") && code.contains("conflict") -> "本人身份关联冲突，未接纳源端消息"
        code.contains("incompatible") || code.contains("unsupported") -> "需升级电脑端以支持个人工作区聊天"
        code.contains("pending_capacity") -> "待发暂存已满，正文已保留"
        code.contains("message_too_large") -> "消息不能超过4000字或16000字节，正文已保留"
        code.contains("storage") -> "暂存不可用，未确认发送"
        code.contains("identity") || code.contains("scope") -> "身份已锁定或变更"
        code.contains("trust") || code.contains("revok") -> "设备信任不可用，请核对授权"
        code.contains("pin") || code.contains("certificate") -> "对端身份验证未通过"
        code.contains("invalid") -> "连接资料或来源数据无效"
        else -> "连接未完成，待发消息不会自动发送"
    }
}
