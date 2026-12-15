package com.yichen.android.workspace

import android.app.AlertDialog
import android.content.Context
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.SystemClock
import android.text.Editable
import android.text.TextWatcher
import android.text.TextUtils
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.PopupMenu
import android.widget.ScrollView
import com.yichen.android.LocalChatScrollView
import com.yichen.android.LocalReplyDocument
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import android.window.OnBackInvokedCallback
import android.window.OnBackInvokedDispatcher
import com.yichen.android.ChatAppearanceValues
import com.yichen.android.ChatChrome
import com.yichen.android.CircularAvatarView
import com.yichen.android.Palette
import com.yichen.android.R
import com.yichen.android.ReplyComposer
import com.yichen.android.ReplyComposerEditText
import com.yichen.android.SettingsChoiceGroup
import com.yichen.android.SettingsLayout
import com.yichen.android.UiDisplayProfile
import com.yichen.android.UiSemantics
import com.yichen.android.RemoteMessageContentView
import com.yichen.android.RemoteMessageMediaLoader
import com.yichen.android.RemoteMessageSaver
import com.yichen.android.RemoteConversationFilePicker
import com.yichen.android.RemoteConversationImagePicker
import com.yichen.android.FrameworkStickerLauncher
import com.yichen.android.workspace.server.ServerMemberException
import com.yichen.android.workspace.server.ServerMemberOwner
import com.yichen.android.workspace.server.ServerMemberSelection
import com.yichen.android.workspace.server.ServerMemberSnapshot
import org.json.JSONObject
import java.text.DateFormat
import java.util.Date
import java.util.UUID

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
    private val joinServer: (() -> Unit)? = null,
    private val pickImages: RemoteConversationImagePicker? = null) {
    val chatView = vertical().apply { tag = "workspace:chat"; setBackgroundColor(Palette.background) }
    private val directory = ConversationDirectory(context, displayProfile)
    private val contactTabs = vertical()
    private val contactRows = vertical()
    val contactListView = vertical().apply { tag = "workspace:contacts"; addView(contactTabs); addView(contactRows) }
    private val avatarCache = WorkspaceAvatarCache()
    private val title = text("", 20, bold = true).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END }
    private val source = text("", 13).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END; setTextColor(Palette.muted) }
    private val headerIdentity = vertical()
    private val state = text("", 13).apply { tag = "workspace:status" }
    private val messages = vertical()
    private val scroll = LocalChatScrollView(context).apply { tag = "workspace:history"; isFillViewport = true; addView(messages) }
    private val composer = ReplyComposerEditText(context).apply {
        tag = "workspace:composer"; hint = "消息"
        inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE or
            android.text.InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
        filters = arrayOf(InputFilter.LengthFilter(WorkspaceStore.MAX_CHARS))
        ChatChrome.editor(this, displayProfile)
        isSaveEnabled = false
    }
    private val replyComposer = ReplyComposer(composer, displayProfile, WorkspaceStore.MAX_CHARS) {
        val current = owner.snapshot()
        !closed && chatView.isShown && current.identity != null && current.selectedPeerId != null &&
            current.canSend && composerScope(current) == scope
    }.apply { formatButton.tag = "workspace:format" }
    private val send = ChatChrome.icon(context, displayProfile, R.drawable.ic_ui_arrow_up, "发送", primary = true).apply { tag = "workspace:send" }
    private val stickers = icon(R.drawable.ic_ui_smile, context.getString(R.string.ui_sticker_panel)).apply { tag = "workspace:stickers" }
    private val microphone = ChatChrome.unopenedMicrophone(context, displayProfile, "workspace:microphone")
    private val attachments = icon(R.drawable.ic_ui_plus, "\u6dfb\u52a0\u9644\u4ef6").apply { tag = "workspace:attachment_add" }
    private val fileDraft = vertical()
    private val quoteDraft = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
    private val quoteDraftText = text("", 13).apply { maxLines = 2; ellipsize = TextUtils.TruncateAt.END; setTextColor(Palette.muted) }
    private var lastDraftProjection: WorkspaceSnapshot? = null
    private var renderedFiles = ""
    private val groupInfo = icon(R.drawable.ic_ui_info, "群成员").apply { tag = "workspace:group-info" }
    private val directoryBack = icon(R.drawable.ic_ui_arrow_left, "返回").apply { setOnClickListener { handleBack() } }
    private val drawer = icon(R.drawable.ic_ui_menu, "打开对话栏").apply { setOnClickListener { openDrawer() } }
    private val newSession = icon(R.drawable.ic_ui_plus, "新建会话").apply { setOnClickListener { sessionList.create() } }
    private val sessionMenu = icon(R.drawable.ic_ui_more_vertical, "会话操作").apply {
        setOnClickListener { anchor -> owner.snapshot().selectedSession?.let { sessionList.showMenu(anchor, it) } }
    }
    private val sessionList = OnlineSessionListView(context, displayProfile, { sourceScope() }, ::durableSourceScope,
        { render() }, owner::onlineSessions, owner::mutateSession, owner::selectOnlineSession) { owner.snapshot().onlineSessionPage }
    private val directoryScroll = ScrollView(context).apply {
        addView(sessionList.view)
        visibility = View.GONE
    }
    private lateinit var input: View
    private var targetSource: String? = null
    private var fromChatList = false
    private var appearance = ChatAppearanceValues()
    private var rendering = false
    private var closed = false
    private var scope = ""
    private var renderedMessages = ""
    private var renderedContacts: List<Any?>? = null
    private var directoryPeer: String? = null
    private var directoryTab = 0
    private var drawnDirectoryTab = -1
    private var workspaceDialog: WorkspaceSwitchDialog? = null
    private var importDialog: AlertDialog? = null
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
        headerIdentity.apply {
            minimumHeight = dp(displayProfile.touchTarget)
            gravity = Gravity.CENTER_VERTICAL
            setPadding(gap(8), 0, gap(8), 0)
            addView(title)
            addView(source)
            isClickable = true
            setOnClickListener { showWorkspaceDialog() }
        }
        toolbar.addView(headerIdentity, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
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
        quoteDraft.addView(quoteDraftText, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        quoteDraft.addView(icon(R.drawable.ic_ui_x, "\u53d6\u6d88\u5f15\u7528").apply {
            setOnClickListener { owner.cancelReply(owner.snapshot()) }
        }, targetParams())
        chatView.addView(quoteDraft)
        chatView.addView(fileDraft)
        input = ChatChrome.composer(context, displayProfile, composer,
            leading = listOf(attachments, microphone, replyComposer.formatButton), trailing = listOf(stickers, send)).apply {
            tag = "workspace:input-form"
        }
        chatView.addView(input)
        attachments.setOnClickListener { attachmentMenu() }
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
                if (!rendering && !closed) owner.setDraft(s?.toString() ?: "", start, before, count)
                updateSend()
            }
            override fun afterTextChanged(s: Editable?) = Unit
        })
        send.setOnClickListener {
            val before = composer.text.toString(); val capturedScope = scope
            if (before.isBlank() && !hasDraftAttachments() || sending) return@setOnClickListener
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

    private fun attachmentMenu() {
        fun chooseFiles() {
            val captured = owner.fileScope() ?: return
            pickFiles?.invoke({ owner.fileScope() }) { owner.addFiles(it, captured) }
        }
        if (pickImages == null) { chooseFiles(); return }
        val shown = owner.snapshot()
        PopupMenu(context, attachments).apply {
            menu.add(0, 1, 0, "\u56fe\u7247").isEnabled = shown.draftFiles == null && shown.draftImages.size < 4
            menu.add(0, 2, 1, "\u6587\u4ef6").isEnabled = shown.draftImages.isEmpty() && pickFiles != null
            setOnMenuItemClickListener { item ->
                when (item.itemId) {
                    1 -> {
                        val source = scope
                        val offset = composer.selectionEnd.takeIf { it >= 0 } ?: composer.length()
                        owner.prepareImagePicker { token ->
                            if (!closed && scope == source && chatView.isShown) pickImages.invoke(
                                { owner.outgoingImageScope().takeIf { !closed && scope == source && chatView.isShown } },
                                { images -> owner.addImages(images, token, offset) })
                        }
                    }
                    2 -> chooseFiles()
                }
                true
            }
            show()
        }
    }

    fun applyAppearance(value: ChatAppearanceValues) {
        if (appearance == value) return
        appearance = value; renderedMessages = ""; render()
    }

    fun handleBack(): Boolean {
        if (!chatView.isShown || targetSource != sourceScope()) return false
        if (fromChatList && owner.snapshot().selectedSession != null) {
            openDrawer()
            return true
        }
        if (owner.snapshot().selectedSession != null) owner.leaveOnlineSession()
        else {
            owner.leaveOnlineSession()
            targetSource = null; sessionList.reset()
            openDrawer()
        }
        render()
        return true
    }

    private fun openExisting(conversation: String) {
        targetSource = null; sessionList.reset()
        owner.selectContact(conversation); changed()
    }

    private fun showTarget(contact: WorkspaceContact) {
        val actor = contact.actorId ?: return
        targetSource = sourceScope()
        fromChatList = false
        owner.leaveOnlineSession()
        sessionList.open(OnlineSessionTarget("actor", actor), contact.name)
        render(); changed()
    }

    private fun openChat(session: OnlineSession, captured: String) {
        val snapshot = owner.snapshot()
        if (closed || sourceScope(snapshot) != captured || snapshot.busy) return
        val current = snapshot.onlineSessionPage?.sessions?.singleOrNull {
            it.ref == session.ref && it.target == session.target
        } ?: return
        val contact = snapshot.contacts.singleOrNull { !it.public && it.actorId == current.target.id } ?: return
        targetSource = captured
        fromChatList = true
        sessionList.open(current.target, contact.name)
        owner.selectOnlineSession(current)
        changed()
    }

    private fun directoryTarget(snapshot: WorkspaceSnapshot): OnlineSessionTarget? {
        if (closed || !snapshot.online || snapshot.selectedPeerId == null ||
            snapshot.selectedPeerId != snapshot.receivePeerId) return null
        return snapshot.contacts.firstOrNull { !it.public && it.actorId != null && !snapshot.isLocal(it) }
            ?.actorId?.let { OnlineSessionTarget("actor", it) }
    }

    fun onDrawerOpened() {
        if (directoryTab == 0) directoryTarget(owner.snapshot())?.let { sessionList.ensureOverview(it, revisit = true) }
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
            fromChatList = true
            sessionList.open(managed.target, snapshot.selectedContact?.name ?: "联网北辰")
        }
        val onlineDirectory = targetSource != null && (managed == null || !sessionList.targets(managed.target))
        val shownContact = if (onlineDirectory) snapshot.contacts.singleOrNull { contact ->
                contact.actorId?.let { sessionList.targets(OnlineSessionTarget("actor", it)) } == true
            } else snapshot.selectedContact
        directoryBack.visibility = if (targetSource != null) View.VISIBLE else View.GONE
        drawer.visibility = if (targetSource == null) View.VISIBLE else View.GONE
        newSession.visibility = if (onlineDirectory && shownContact != null && !snapshot.isLocal(shownContact) &&
            snapshot.selectedPeerId == snapshot.receivePeerId &&
            (snapshot.roster == null || snapshot.rosterEntry(shownContact)?.accepting == true)) View.VISIBLE else View.GONE
        sessionMenu.visibility = if (snapshot.selectedSession?.let { it.rename || it.close } == true) View.VISIBLE else View.GONE
        directoryScroll.visibility = if (onlineDirectory) View.VISIBLE else View.GONE
        scroll.visibility = if (onlineDirectory) View.GONE else View.VISIBLE
        scroll.setViewportActive(!onlineDirectory)
        input.visibility = if (onlineDirectory) View.GONE else View.VISIBLE
        val nextScope = composerScope(snapshot)
        replyComposer.bindScope(nextScope.takeIf {
            !onlineDirectory && snapshot.identity != null && snapshot.selectedPeerId != null && snapshot.canSend
        })
        if (groupDialogSource != sourceScope(snapshot)) {
            groupDialog?.dismiss(); groupDialog = null
        }
        avatarCache.project("${snapshot.identity}\u0000${snapshot.scopeEpoch}")
        if (scope != nextScope) {
            scope = nextScope; renderedMessages = ""; composer.error = null; stickerSending = false; sending = false
            rendering = true; composer.setText(snapshot.draft); composer.setSelection(composer.length()); rendering = false
        }
        val peer = snapshot.peers.find { it.id == snapshot.selectedPeerId }
        title.text = if (onlineDirectory) sessionList.title ?: "会话" else snapshot.selectedConversationName ?: peer?.label ?: "个人设备"
        val status = when {
            !onlineDirectory && snapshot.selectedCachedConversation != null -> "离线缓存"
            !onlineDirectory && snapshot.selectedGroup != null -> "群聊 · ${snapshot.selectedGroup.memberCount} 人"
            shownContact != null -> contactPresence(snapshot, shownContact)
            else -> null
        }
        val targetOrigin = shownContact?.takeUnless { it.public }?.let { contactOrigin(snapshot, it) }
        source.text = listOfNotNull("个人设备", targetOrigin, status ?: peer?.label).joinToString(" · ")
        headerIdentity.contentDescription = listOfNotNull(title.text, source.text, peer?.label?.takeIf { status != null },
            shownContact?.takeUnless { it.public }?.let { contactDeviceName(snapshot, it) }, "切换工作区").joinToString("，")
        state.text = snapshot.error?.let(::notice).orEmpty()
        state.setTextColor(if (snapshot.error?.contains("incompatible") == true) Palette.muted else Palette.error)
        state.visibility = if (state.text.isEmpty()) View.GONE else View.VISIBLE
        groupInfo.visibility = if (!onlineDirectory && snapshot.selectedGroup != null) View.VISIBLE else View.GONE
        quoteDraftText.text = snapshot.reply?.let(::quoteText).orEmpty()
        quoteDraft.visibility = if (onlineDirectory || snapshot.reply == null) View.GONE else View.VISIBLE
        lastDraftProjection?.takeIf { it.scopeEpoch == snapshot.scopeEpoch && it.identity == snapshot.identity &&
            it.selectedPeerId == snapshot.selectedPeerId && it.selectedConversationId == snapshot.selectedConversationId &&
            (it.draftImages.isNotEmpty() && snapshot.draftImages.isEmpty() || it.reply != null && snapshot.reply == null) &&
            it.draft != snapshot.draft && composer.text.toString() == it.draft }?.let {
            rendering = true; composer.setText(snapshot.draft); composer.setSelection(composer.length()); rendering = false
        }
        lastDraftProjection = snapshot
        composer.isEnabled = !onlineDirectory && snapshot.identity != null && snapshot.canSend
        replyComposer.syncAvailability()
        attachments.isEnabled = composer.isEnabled && !sending && !snapshot.busy && (pickFiles != null || pickImages != null)
        val filesKey = snapshot.draftFiles?.json.orEmpty() + snapshot.draftImages.joinToString { it.media.mediaId } + scope
        if (filesKey != renderedFiles) {
            renderedFiles = filesKey; fileDraft.removeAllViews()
            snapshot.draftFiles?.attachments?.forEach { file ->
                val id = file.getJSONObject("file_ref").getString("file_id")
                val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
                row.addView(text(file.getString("display_name"), 13), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                row.addView(icon(R.drawable.ic_ui_x, "\u79fb\u9664\u6587\u4ef6").apply { setOnClickListener { owner.removeFile(id) } }, targetParams())
                fileDraft.addView(row)
            }
            snapshot.draftImages.forEach { item ->
                val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
                row.addView(text(item.media.attachment.getString("display_name"), 13), LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                row.addView(icon(R.drawable.ic_ui_x, "\u79fb\u9664\u56fe\u7247").apply {
                    setOnClickListener { if (!sending) owner.removeImage(item.media.mediaId) }
                }, targetParams())
                fileDraft.addView(row)
            }
        }
        fileDraft.visibility = if (onlineDirectory || !hasDraftAttachments(snapshot)) View.GONE else View.VISIBLE
        updateSend()
        val messageKey = snapshot.messages.joinToString("|") { it.id + ":" + it.author.hashCode() + ":" + it.content?.json.hashCode() + ":" +
            it.files?.json.hashCode() + ":" + it.replyToMessageId + ":" + it.responsePart.hashCode() } + ":" + snapshot.replyableIds +
            snapshot.pending.joinToString("|") { it.mutationId + ":" + it.state + ":" + it.error } + ":" + snapshot.historyHasMore +
            snapshot.contacts.filterNot { it.public }.joinToString("|") { it.key + ":" + it.revision + ":" + it.name + ":" + it.avatar.hashCode() }
        if (messageKey != renderedMessages) {
            renderedMessages = messageKey
            renderMessages(snapshot)
        }
        val peerKey = durableSourceScope(snapshot)
        if (directoryPeer != peerKey) { directoryPeer = peerKey; directoryTab = 0 }
        if (directoryTab == 0 && contactListView.isShown && !snapshot.busy)
            directoryTarget(snapshot)?.let { sessionList.ensureOverview(it) }
        val contactKey = listOf(sourceScope(snapshot), directoryTab, shownContact?.key?.takeIf { targetSource != null },
            snapshot.receivePeerId, snapshot.busy, snapshot.online,
            snapshot.contacts.map { listOf(it.key, it.conversationId, it.revision, it.name, it.avatar.hashCode(),
                contactPresence(snapshot, it), contactOrigin(snapshot, it), contactDeviceName(snapshot, it)) }, snapshot.roster?.host,
            snapshot.groups, snapshot.groupPending, snapshot.selectedConversationId, snapshot.selectedSession, snapshot.directoryHasMore,
            snapshot.groupsHasMore, snapshot.error, snapshot.cachedConversations, snapshot.onlineSessionPage, sessionList.overviewError)
        if (contactKey != renderedContacts) { renderedContacts = contactKey; renderContacts(snapshot) }
    }

    private fun renderMessages(snapshot: WorkspaceSnapshot) {
        scroll.bindRemoteWindow(composerScope(snapshot), snapshot.messages.firstOrNull()?.id) { old ->
            snapshot.messages.any { it.id == old }
        }
        mediaContents.forEach { it.release() }; mediaContents.clear()
        messages.removeAllViews()
        if (snapshot.historyHasMore && snapshot.selectedCachedConversation == null) messages.addView(command("更早消息", R.drawable.ic_ui_chevron_down) { owner.loadMoreHistory() })
        if (snapshot.messages.isEmpty() && snapshot.pending.isEmpty()) messages.addView(text(
            if (snapshot.selectedConversationId == null) "等待来源目录" else "暂无消息", 14).apply { setPadding(0, gap(16), 0, gap(16)) })
        val original = snapshot.messages.withIndex().associateBy { it.value.id }
        val authors = snapshot.contacts.filterNot { it.public }.associateBy { it.key }
        val groups = workspaceCompleteTextGroups(snapshot.messages,
            key = { message -> message.author.key.takeIf { message.author.kind == "ai" }?.let { message.conversationId to it } },
            part = { it.responsePart }, text = { message ->
                if (message.files != null) null else if (message.content == null) message.body else message.content.pureText()
            }).filterValues { group ->
                group.originalRows.drop(1).none { it.replyToMessageId != null }
            }
        val collapsed = groups.values.flatMapTo(mutableSetOf()) { it.continuationIndices }
        val evidence = snapshot.messages.filter { it.author.kind == "ai" && it.responsePart != null }
            .groupBy { Triple(it.conversationId, it.author.key, requireNotNull(it.responsePart).responseId) }.values
            .flatMap { rows -> workspaceResponseEvidence(rows.map { requireNotNull(it.responsePart) }).let { state -> rows.map { it.id to state } } }.toMap()
        for ((index, message) in snapshot.messages.withIndex()) {
            if (index in collapsed) continue
            val human = message.author.kind == "human"
            val row = bubble(human).apply { tag = "workspace:message:${message.id}" }
            val aiContact = if (human) null else authors[message.author.key]
            val identity = authorRow(message.author.name,
                if (human) message.author.avatar else aiContact?.avatar,
                message.author.key, aiContact?.revision,
                DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(message.createdAtMillis)), human)
            row.addView(identity)
            val group = groups[index]
            val originalRows = group?.originalRows ?: listOf(message)
            if (originalRows.size > 1) {
                row.addView(icon(R.drawable.ic_ui_more_vertical, "\u539f\u6d88\u606f").apply {
                    setOnClickListener { anchor -> originalMessageMenu(anchor, originalRows, snapshot) }
                }, targetParams())
            } else if (message.id in snapshot.replyableIds) {
                row.addView(icon(R.drawable.ic_ui_message, "\u5f15\u7528\u56de\u590d").apply {
                    tag = "workspace:reply:${message.id}"
                    setOnClickListener { owner.selectReply(message.id, snapshot); composer.requestFocus() }
                }, targetParams())
            }
            message.replyToMessageId?.let { id ->
                val target = original[id]?.takeIf { it.index < index && it.value.conversationId == message.conversationId }?.value
                row.addView(text(target?.replyQuote()?.let(::quoteText) ?: "\u5f15\u7528\u6d88\u606f\u672a\u5728\u5f53\u524d\u8bb0\u5f55\u4e2d", 13)
                    .apply { setTextColor(Palette.muted) })
            }
            if (message.responsePart != null && evidence[message.id]?.delivery != WorkspaceDeliveryState.DELIVERED) {
                row.addView(text("\u5206\u6bb5\u4ea4\u4ed8\u672a\u786e\u8ba4", 12).apply { setTextColor(Palette.muted) })
            }
            val ordered = message.content
            val allowStatic = message.responsePart == null || group != null
            if (message.files != null) {
                message.files.textFromBody(message.body).takeIf { it.isNotBlank() }?.let {
                    row.addView(RemoteMessageContentView.shared(context, displayProfile, appearance, it, allowStatic))
                }
                row.addView(RemoteMessageContentView(context, displayProfile, message.id, JSONObject(), ::body,
                    currentScope = { owner.snapshot().receivedFileScope }, presentationVisible = { !closed && chatView.isShown },
                    loadMedia = loadMedia, saveMedia = saveMedia, mediaAvailable = owner::mediaAvailable,
                    fileAttachments = message.files.attachments, appearance = appearance).also(mediaContents::add))
            } else if (ordered == null) row.addView(RemoteMessageContentView.shared(context, displayProfile, appearance,
                group?.text ?: message.body, allowStatic))
            else row.addView(RemoteMessageContentView(context, displayProfile, message.id, ordered.value(), ::body,
                currentScope = {
                    owner.snapshot().takeIf { it.identity != null && it.selectedPeerId != null && it.selectedConversationId != null }
                        ?.let { "${sourceScope(it)}\u0000${it.selectedConversationId}" }
                }, presentationVisible = { !closed && chatView.isShown }, loadMedia = loadMedia, saveMedia = saveMedia,
                mediaAvailable = owner::mediaAvailable, completeText = group?.text,
                allowSafeStatic = allowStatic, appearance = appearance)
                .also(mediaContents::add))
            messages.addView(row, itemParams())
        }
        for (pending in snapshot.pending) {
            val row = bubble(true).apply { tag = "workspace:pending:${pending.mutationId}" }
            row.addView(authorRow(pending.author.name, pending.author.avatar, pending.author.key, null, "", true))
            val label = when (pending.state) {
                WorkspacePublication.PENDING_MANUAL -> "待发送"
                WorkspacePublication.ATTEMPTING -> "发送中"
                WorkspacePublication.PUBLICATION_UNCERTAIN -> "发布待确认"
                WorkspacePublication.CONFIRMED -> "已发布"
            }
            row.addView(text(label, 12).apply { setTextColor(Palette.muted) })
            pending.replyToMessageId?.let { id ->
                row.addView(text(original[id]?.value?.takeIf { it.conversationId == pending.conversationId }?.replyQuote()?.let(::quoteText)
                    ?: "\u5f15\u7528\u6d88\u606f\u672a\u5728\u5f53\u524d\u8bb0\u5f55\u4e2d", 13).apply { setTextColor(Palette.muted) })
            }
            row.addView(body(pending.body))
            row.addView(command(if (pending.state == WorkspacePublication.PUBLICATION_UNCERTAIN) "\u6838\u5bf9\u53d1\u9001\u7ed3\u679c" else "\u518d\u6b21\u53d1\u9001",
                R.drawable.ic_ui_refresh) { owner.retry(pending.mutationId) }.apply {
                tag = "workspace:retry:${pending.mutationId}"
                isEnabled = pending.state != WorkspacePublication.ATTEMPTING && snapshot.receivePeerId == snapshot.selectedPeerId
            })
            messages.addView(row, itemParams())
        }
    }

    private fun quoteText(quote: WorkspaceReplyQuote): String {
        val label = LocalReplyDocument.quotePreview(quote.excerpt)
        return if (label.isEmpty()) "引用 ${quote.author}" else "引用 ${quote.author}：$label"
    }

    private fun originalMessageMenu(anchor: View, rows: List<WorkspaceMessage>, snapshot: WorkspaceSnapshot) {
        PopupMenu(context, anchor).apply {
            rows.forEachIndexed { index, message ->
                val raw = message.content?.pureText() ?: message.body
                menu.add(0, index + 1, index, "${index + 1}. ${LocalReplyDocument.quotePreview(raw, 48)}")
            }
            setOnMenuItemClickListener { item ->
                val message = rows.getOrNull(item.itemId - 1) ?: return@setOnMenuItemClickListener false
                if (message.id in snapshot.replyableIds) { owner.selectReply(message.id, snapshot); composer.requestFocus() }
                else AlertDialog.Builder(context).setTitle(message.author.name).setMessage(message.content?.pureText() ?: message.body)
                    .setPositiveButton(android.R.string.ok, null).show()
                true
            }
            show()
        }
    }

    private fun renderContacts(snapshot: WorkspaceSnapshot) {
        contactRows.removeAllViews()
        if (snapshot.selectedPeerId == null) {
            drawnDirectoryTab = -1; contactTabs.removeAllViews(); return
        }
        if (drawnDirectoryTab != directoryTab) {
            drawnDirectoryTab = directoryTab
            contactTabs.removeAllViews()
            contactTabs.addView(directory.tabs(listOf("聊天", "联系人"), directoryTab) { index ->
                if (!closed && directoryTab != index) { directoryTab = index; render() }
            })
        }
        val captured = sourceScope(snapshot)
        fun current() = !closed && captured == sourceScope()
        val peer = snapshot.peers.find { it.id == snapshot.selectedPeerId }
        fun isHost(contact: WorkspaceContact) = peer != null && contact.deviceId == peer.deviceId && contact.workspaceId == peer.workspaceId
        val contacts = snapshot.contacts.filterNot { it.public }
        fun labelKey(contact: WorkspaceContact) = Triple(contact.name, contactOrigin(snapshot, contact), contactDeviceName(snapshot, contact))
        val duplicateLabels = contacts.groupingBy(::labelKey).eachCount()
        fun contactRow(contact: WorkspaceContact) {
            val status = contactPresence(snapshot, contact)
            val key = labelKey(contact)
            val (_, origin, device) = key
            val detail = when {
                contact.public -> status
                (duplicateLabels[key] ?: 0) > 1 -> "$origin · ${contact.deviceId.takeLast(4)}/${contact.workspaceId.takeLast(4)} · $status"
                else -> listOfNotNull(origin, status, device.takeUnless { it == origin }).joinToString(" · ")
            }
            val row = directory.item(contact.name, if (contact.public) R.drawable.ic_ui_message else R.drawable.ic_ui_sparkles,
                detail = detail, selected = if (contact.public) snapshot.selectedConversationId == contact.conversationId else
                    contact.actorId?.let { sessionList.targets(OnlineSessionTarget("actor", it)) } == true,
                leading = contact.takeUnless { it.public }?.let { avatar(it.key, it.revision, it.avatar, R.drawable.ic_ui_sparkles) }) {
                if (current() && owner.snapshot().contacts.any { it.key == contact.key && it.conversationId == contact.conversationId }) {
                    if (contact.public) openExisting(contact.conversationId)
                    else showTarget(contact)
                }
            }.apply { tag = "workspace:contact:${contact.key}" }
            contactRows.addView(row)
        }
        if (directoryTab == 1) {
            if (snapshot.roster?.host?.let { it.actorId == null } == true) contactRows.addView(unregisteredHost())
            if (contacts.isEmpty() && contactRows.childCount == 0) contactRows.addView(directoryStatus(
                snapshot.error?.let(::notice) ?: if (snapshot.busy) "正在读取联系人" else "暂无北辰联系人"))
            contacts.sortedBy { when { snapshot.isLocal(it) -> 2; isHost(it) -> 0; else -> 1 } }.forEach(::contactRow)
            if (snapshot.directoryHasMore) contactRows.addView(directory.item("更多联系人", R.drawable.ic_ui_chevron_down,
                enabled = !snapshot.busy) { if (current()) owner.loadMoreContacts() })
            return
        }

        snapshot.contacts.filter { it.public }.forEach(::contactRow)
        snapshot.groups.forEach { group ->
            contactRows.addView(directory.item(group.name, R.drawable.ic_ui_layers, "群聊 · ${group.memberCount} 人",
                selected = snapshot.selectedGroup?.conversationId == group.conversationId) {
                if (current() && owner.snapshot().groups.any { it.conversationId == group.conversationId }) openExisting(group.conversationId)
            }.apply { tag = "workspace:group:${group.conversationId}" })
        }
        if (snapshot.groupsHasMore) contactRows.addView(directory.item("更多群聊", R.drawable.ic_ui_chevron_down,
            enabled = !snapshot.busy) { if (current()) owner.loadMoreGroups() })

        val target = directoryTarget(snapshot)
        val privateChats = snapshot.onlineSessionPage?.sessions.orEmpty().mapNotNull { session ->
            val contact = contacts.singleOrNull { it.actorId == session.target.id } ?: return@mapNotNull null
            if (session.ref.workspace == peer?.workspaceId && session.ref.authority == "personal" &&
                session.target.kind == "actor" && session.state == "open") session to contact else null
        }
        val repeated = privateChats.groupingBy { it.first.title }.eachCount()
        privateChats.forEach { (session, contact) ->
            val origin = contactOrigin(snapshot, contact)
            val suffix = if (repeated.getValue(session.title) > 1) " · ${session.ref.id.takeLast(6)}" else ""
            val kind = if (!session.send || snapshot.rosterEntry(contact)?.accepting == false) "只读" else "私聊"
            contactRows.addView(directory.item(session.title, R.drawable.ic_ui_sparkles,
                "$kind$suffix · $origin · ${contact.name}", selected = snapshot.selectedSession?.ref == session.ref,
                enabled = !snapshot.busy) { openChat(session, captured) })
        }
        if (target != null && sessionList.overviewError)
            contactRows.addView(directory.item("重试加载北辰私聊", R.drawable.ic_ui_refresh, enabled = !snapshot.busy) {
                if (current()) sessionList.retryOverview(target)
            })
        else if (target != null && snapshot.onlineSessionPage?.next != null)
            contactRows.addView(directory.item("更多北辰私聊", R.drawable.ic_ui_chevron_down, enabled = !snapshot.busy) {
                if (current()) sessionList.loadMoreOverview(target)
            })

        val listedIds = snapshot.contacts.mapTo(HashSet()) { it.conversationId }
        snapshot.groups.mapTo(listedIds) { it.conversationId }
        privateChats.mapTo(listedIds) { it.first.ref.id }
        snapshot.cachedConversations.filterNot { it.conversationId in listedIds }.forEach { cached ->
            val type = when (cached.kind) { "group" -> "群聊"; "public" -> "公屏"; else -> "私聊" }
            contactRows.addView(directory.item(cached.title,
                if (cached.kind == "group") R.drawable.ic_ui_layers else R.drawable.ic_ui_message,
                "$type · 离线缓存", selected = snapshot.selectedCachedConversation?.conversationId == cached.conversationId) {
                if (current() && owner.snapshot().cachedConversations.any { it.conversationId == cached.conversationId }) openExisting(cached.conversationId)
            })
        }
        if (contactRows.childCount == 0) contactRows.addView(directoryStatus(snapshot.error?.let(::notice)
            ?: if (snapshot.busy) "正在读取聊天" else "暂无聊天"))
        snapshot.groupPending.forEach { pending ->
            val label = when (val request = pending.request) {
                is WorkspaceGroupRequest.Create -> "创建 ${request.displayName}"
                is WorkspaceGroupRequest.Dissolve -> "解散 ${snapshot.groups.find { it.conversationId == request.conversationId }?.name ?: "群聊"}"
            }
            val detail = when (pending.state) {
                WorkspacePublication.ATTEMPTING -> "旧结果待核对"
                WorkspacePublication.PUBLICATION_UNCERTAIN -> "结果待确认"
                else -> "历史记录待核对"
            }
            val reconcile = icon(R.drawable.ic_ui_refresh, "核对旧回执").apply {
                tag = "workspace:group-reconcile:${pending.mutationId}"
                isEnabled = pending.state != WorkspacePublication.ATTEMPTING && snapshot.receivePeerId == snapshot.selectedPeerId
                setOnClickListener { if (current()) owner.reconcileGroup(pending.mutationId) }
            }
            contactRows.addView(withTrailing(directory.item(label, R.drawable.ic_ui_layers, detail), reconcile).apply {
                tag = "workspace:group-pending:${pending.mutationId}"
            })
        }
    }

    private fun sourceScope(snapshot: WorkspaceSnapshot = owner.snapshot()) =
        "${snapshot.identity}\u0000${snapshot.scopeEpoch}\u0000${snapshot.selectedPeerId}"

    private fun composerScope(snapshot: WorkspaceSnapshot) =
        "${sourceScope(snapshot)}\u0000${snapshot.selectedConversationId}"

    private fun durableSourceScope(): String = durableSourceScope(owner.snapshot())

    private fun durableSourceScope(snapshot: WorkspaceSnapshot): String {
        val peer = snapshot.peers.find { it.id == snapshot.selectedPeerId }
        return "personal\u0000${snapshot.identity}\u0000${peer?.id}\u0000${peer?.deviceId}\u0000${peer?.workspaceId}"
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

    fun showWorkspaceDialog() = showWorkspaceDialog(WorkspacePanel.Overview)

    private fun showWorkspaceDialog(panel: WorkspacePanel) {
        if (closed) return
        workspaceDialog?.dismiss()
        WorkspaceSwitchDialog(panel).also { workspaceDialog = it; it.show() }
    }

    private sealed interface WorkspacePanel {
        data object Overview : WorkspacePanel
        data class Personal(val source: WorkspacePeer) : WorkspacePanel
        data class Server(val source: ServerMemberSelection) : WorkspacePanel
        data object PersonalSettings : WorkspacePanel
    }

    private inner class WorkspaceSwitchDialog(initial: WorkspacePanel) {
        private val servers = serverWorkspaces?.invoke()
        private val identity = owner.snapshot().identity
        private val serverIdentity = servers?.snapshot()?.identity
        private val contents = vertical().apply { setPadding(gap(8), gap(4), gap(8), gap(8)) }
        private val scroller = SettingsLayout.dialogContent(context, contents)
        private val popup = AlertDialog.Builder(context).setTitle("工作区").setView(scroller)
            .setNeutralButton("返回", null).setNegativeButton("关闭", null).create()
        private var panel = initial
        private var actionDialog: AlertDialog? = null
        private var projection: List<Any?>? = null
        private val back = OnBackInvokedCallback {
            if (panel == WorkspacePanel.Overview) dismiss() else moveTo(WorkspacePanel.Overview)
        }

        fun show() {
            popup.show()
            SettingsLayout.dialog(popup, displayProfile)
            popup.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener { moveTo(WorkspacePanel.Overview) }
            popup.onBackInvokedDispatcher.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, back)
            val unobservePersonal = owner.observe { if (alive()) render() else dismiss() }
            val unobserveServers = servers?.observe { if (alive()) render() }
            popup.setOnDismissListener {
                popup.onBackInvokedDispatcher.unregisterOnBackInvokedCallback(back)
                unobservePersonal(); unobserveServers?.invoke()
                actionDialog?.dismiss()
                if (workspaceDialog === this) workspaceDialog = null
            }
            render()
        }

        fun dismiss() = popup.dismiss()

        private fun alive() = !closed && workspaceDialog === this && popup.isShowing && owner.snapshot().identity == identity
        private fun moveTo(value: WorkspacePanel) {
            if (!alive()) return
            panel = value; projection = null
            render(resetScroll = true)
        }

        private fun personal(source: WorkspacePeer) = owner.snapshot().peers.firstOrNull {
            alive() && it.id == source.id && it.deviceId == source.deviceId && it.workspaceId == source.workspaceId
        }

        private fun matches(source: ServerMemberSelection, serverId: String?, workspaceId: String?) =
            source.serverId == serverId && source.workspaceId == workspaceId

        private fun active(value: ServerMemberSnapshot, source: ServerMemberSelection) =
            matches(source, value.session?.source?.serverId, value.session?.source?.workspaceId) ||
                matches(source, value.prepared?.serverId, value.prepared?.workspaceId) ||
                matches(source, value.registration?.serverId, value.registration?.workspaceId)

        private fun cached(value: ServerMemberSnapshot, source: ServerMemberSelection) =
            value.cachedSource?.let { matches(source, it.serverId, it.workspaceId) } == true

        private fun fresh(source: ServerMemberSelection, allowBusy: Boolean = false): ServerMemberSelection? {
            val value = servers?.snapshot() ?: return null
            if (!alive() || serverIdentity == null || value.identity != serverIdentity || value.busy && !allowBusy) return null
            return value.savedSources.firstOrNull { matches(source, it.serverId, it.workspaceId) }
        }

        private fun personalStatus(value: WorkspaceSnapshot, source: WorkspacePeer) = when {
            value.receivePeerId != source.id -> "未连接"
            value.online -> "已连接"
            value.error == "workspace.device_approval_pending" -> "待设备审批"
            value.error?.let { it.contains("revok") || it.contains("trust") } == true -> "需核对信任"
            value.busy -> "连接中"
            else -> "未连接"
        }

        private fun serverStatus(value: ServerMemberSnapshot, source: ServerMemberSelection) = when {
            matches(source, value.session?.source?.serverId, value.session?.source?.workspaceId) -> "已连接"
            matches(source, value.registration?.serverId, value.registration?.workspaceId) -> when (value.registration?.state) {
                "approved" -> "申请已批准"
                "rejected" -> "申请未获批准"
                "expired" -> "申请已过期"
                "withdrawn" -> "申请已撤回"
                else -> "等待服务器审批"
            }
            matches(source, value.prepared?.serverId, value.prepared?.workspaceId) -> "待登录"
            cached(value, source) -> "本机缓存"
            else -> "未连接"
        }

        private fun render(resetScroll: Boolean = false) {
            if (!alive()) return
            val value = owner.snapshot()
            val server = servers?.snapshot()?.takeIf { serverIdentity != null && it.identity == serverIdentity }
            val visible = serverSelected()
            val key = if (panel == WorkspacePanel.PersonalSettings) listOf(panel) else listOf(panel, value.selectedPeerId,
                value.receivePeerId, value.peers, value.online, value.busy, value.error, visible, server?.savedSources,
                server?.session?.source, server?.prepared?.serverId, server?.prepared?.workspaceId,
                server?.registration?.serverId, server?.registration?.workspaceId, server?.registration?.state,
                server?.busy, server?.refreshing, server?.cachedSource)
            if (projection == key) return
            projection = key
            contents.removeAllViews()
            popup.getButton(AlertDialog.BUTTON_NEUTRAL).visibility = if (panel == WorkspacePanel.Overview) View.GONE else View.VISIBLE
            when (val selected = panel) {
                WorkspacePanel.Overview -> { popup.setTitle("工作区"); renderOverview(value, server, visible) }
                WorkspacePanel.PersonalSettings -> { popup.setTitle("个人设备设置"); renderPersonalSettings(value) }
                is WorkspacePanel.Personal -> renderPersonalSource(value, selected.source)
                is WorkspacePanel.Server -> renderServerSource(server, selected.source)
            }
            if (resetScroll) scroller.scrollTo(0, 0)
        }

        private fun renderOverview(value: WorkspaceSnapshot, server: ServerMemberSnapshot?, serverVisible: Boolean) {
            contents.addView(directory.item("本机北辰中枢", R.drawable.ic_category_beichen,
                selected = !serverVisible && value.selectedPeerId == null) {
                if (alive()) { owner.selectLocal(); dismiss(); changed() }
            })
            contents.addView(directory.divider())
            contents.addView(directory.section("个人设备"))
            val duplicatePeers = value.peers.groupingBy { it.label }.eachCount()
            value.peers.forEach { peer ->
                val status = personalStatus(value, peer)
                val detail = if ((duplicatePeers[peer.label] ?: 0) > 1)
                    "${peer.deviceId.takeLast(4)}/${peer.workspaceId.takeLast(4)} · $status" else status
                val row = directory.item(peer.label, R.drawable.ic_ui_network, detail,
                    selected = !serverVisible && peer.id == value.selectedPeerId) {
                    val current = personal(peer) ?: return@item
                    owner.selectPeer(current.id); dismiss(); changed()
                }
                contents.addView(withTrailing(row, icon(R.drawable.ic_ui_more_vertical, "管理个人设备：${peer.label}").apply {
                    setOnClickListener { if (personal(peer) != null) moveTo(WorkspacePanel.Personal(peer)) }
                }))
            }
            contents.addView(directory.item("添加个人设备", R.drawable.ic_ui_plus, "使用同一份身份凭证") {
                if (alive()) { dismiss(); showImport(null) }
            }.apply { tag = "workspace:join" })
            contents.addView(directory.item("个人设备设置", R.drawable.ic_ui_settings) { moveTo(WorkspacePanel.PersonalSettings) })
            contents.addView(directory.divider())
            contents.addView(directory.section("服务器"))
            val duplicateServers = server?.savedSources.orEmpty().groupingBy { it.label }.eachCount()
            server?.savedSources.orEmpty().forEach { source ->
                val state = server ?: return@forEach
                val status = serverStatus(state, source)
                val detail = if ((duplicateServers[source.label] ?: 0) > 1)
                    "${source.serverId.takeLast(4)}/${source.workspaceId.takeLast(4)} · $status" else status
                val row = directory.item(source.label, R.drawable.ic_ui_layers, detail,
                    selected = serverVisible && (active(state, source) || cached(state, source)),
                    enabled = !state.busy) { openSavedServer(source) }
                contents.addView(withTrailing(row, icon(R.drawable.ic_ui_more_vertical, "管理服务器：${source.label}").apply {
                    setOnClickListener { if (fresh(source, allowBusy = true) != null) moveTo(WorkspacePanel.Server(source)) }
                }))
            }
            if (joinServer != null) contents.addView(directory.item("加入服务器", R.drawable.ic_ui_plus, "使用服务器成员账号") {
                if (alive()) { dismiss(); joinServer.invoke() }
            }.apply { tag = "workspace:join-server" })
        }

        private fun renderPersonalSource(value: WorkspaceSnapshot, source: WorkspacePeer) {
            popup.setTitle(source.label)
            val peer = personal(source) ?: run { contents.addView(directoryStatus("此个人设备已不可用")); return }
            contents.addView(directoryStatus("个人设备 · ${personalStatus(value, peer)}"))
            contents.addView(directory.item("编辑连接地址", R.drawable.ic_ui_pencil) {
                val current = personal(peer) ?: return@item
                dismiss(); showImport(current)
            })
            if (value.receivePeerId == peer.id) {
                contents.addView(directory.item("刷新连接", R.drawable.ic_ui_refresh, enabled = !value.busy) {
                    if (personal(peer) != null && owner.snapshot().receivePeerId == peer.id && !owner.snapshot().busy) owner.refresh()
                }.apply { tag = "workspace:refresh" })
                contents.addView(directory.item("断开个人设备连接", R.drawable.ic_ui_x, destructive = true) {
                    confirmDisconnect(peer.label) {
                        if (personal(peer) != null && owner.snapshot().receivePeerId == peer.id) { owner.disconnect(); dismiss() }
                    }
                })
            }
            contents.addView(directory.divider())
            contents.addView(directory.section("连接资料"))
            detail("连接地址", peer.locator)
            detail("设备 ID", peer.deviceId)
            detail("工作区 ID", peer.workspaceId)
        }

        private fun openSavedServer(source: ServerMemberSelection, forceRestore: Boolean = false) {
            val current = fresh(source) ?: return
            val server = servers ?: return
            val value = server.snapshot()
            if (forceRestore || !active(value, current) && !cached(value, current))
                server.restore(current.serverId, current.workspaceId)
            dismiss(); openServer?.invoke()
        }

        private fun refresh(source: ServerMemberSelection) {
            val current = fresh(source) ?: return
            val server = servers ?: return
            val value = server.snapshot()
            if (!active(value, current) || value.refreshing) return
            if (value.session != null) server.refreshProjection(latest = true) else server.refresh(true)
        }

        private fun showCache(source: ServerMemberSelection) {
            val current = fresh(source) ?: return
            val server = servers ?: return
            fun openCache() {
                val latest = fresh(current) ?: return
                val previousEpoch = server.snapshot().scopeEpoch
                server.showCachedSource(latest)
                if (previousEpoch != server.snapshot().scopeEpoch) { dismiss(); openServer?.invoke() }
            }
            val value = server.snapshot()
            if (value.session == null && value.prepared == null && value.registration == null && owner.snapshot().receivePeerId == null) openCache()
            else {
                actionDialog?.dismiss()
                actionDialog = AlertDialog.Builder(context).setTitle("查看本机缓存")
                    .setMessage("将先断开当前连接，仅查看本机缓存。账号、注册资料和消息保持不变。")
                    .setNegativeButton("取消", null).setPositiveButton("查看缓存") { _, _ -> openCache() }
                    .create().also { it.show(); SettingsLayout.dialog(it, displayProfile) }
            }
        }

        private fun confirmDisconnect(name: String, action: () -> Unit) {
            if (!alive() || actionDialog?.isShowing == true) return
            actionDialog = AlertDialog.Builder(context).setTitle("断开连接")
                .setMessage("将停止与「$name」收发消息，不会删除聊天记录。")
                .setNegativeButton("取消", null).setPositiveButton("断开连接") { _, _ ->
                    if (alive()) action()
                }.create().also { it.show(); SettingsLayout.dialog(it, displayProfile, UiSemantics.CommandRole.DANGER) }
        }

        private fun disconnect(source: ServerMemberSelection) {
            val current = fresh(source, allowBusy = true) ?: return
            val servers = servers ?: return
            if (!active(servers.snapshot(), current)) return
            servers.retire()
            dismiss(); owner.selectLocal(); changed()
        }

        private fun clearCache(source: ServerMemberSelection) {
            val current = fresh(source) ?: return
            actionDialog?.dismiss()
            actionDialog = AlertDialog.Builder(context).setTitle("清理本机缓存")
                .setMessage("仅清理“${current.label}”的本机展示缓存。账号、注册资料、待发送内容、服务器消息及已保存的文件均保留。")
                .setNegativeButton("取消", null).setPositiveButton("清理") { _, _ ->
                    val selected = fresh(current) ?: return@setPositiveButton
                    val server = servers ?: return@setPositiveButton
                    server.clearCachedSource(selected) { result ->
                        if (!alive() || server.snapshot().identity != serverIdentity) return@clearCachedSource
                        val message = when {
                            result.isSuccess -> "已清理本机缓存"
                            (result.exceptionOrNull() as? ServerMemberException)?.code == "server_member.busy" -> "当前连接正在处理，请稍后清理"
                            else -> "清理未完成，请核对当前工作区"
                        }
                        Toast.makeText(context, message, Toast.LENGTH_SHORT).show()
                    }
                }.create().also { it.show(); SettingsLayout.dialog(it, displayProfile, UiSemantics.CommandRole.DANGER) }
        }

        private fun renderServerSource(value: ServerMemberSnapshot?, source: ServerMemberSelection) {
            popup.setTitle(source.label)
            val saved = fresh(source, allowBusy = true)
            if (value == null || saved == null) { contents.addView(directoryStatus("此服务器已不可用")); return }
            contents.addView(directoryStatus("服务器 · ${serverStatus(value, saved)}"))
            val active = active(value, saved)
            val cached = cached(value, saved)
            contents.addView(directory.item(when { active -> "打开服务器"; cached -> "恢复连接"; else -> "连接服务器" },
                R.drawable.ic_ui_network, enabled = !value.busy) { openSavedServer(saved, forceRestore = cached && !active) })
            if (active) contents.addView(directory.item("刷新连接", R.drawable.ic_ui_refresh,
                enabled = !value.busy && !value.refreshing) { refresh(saved) })
            contents.addView(directory.item("查看本机缓存", R.drawable.ic_ui_file_text, enabled = !value.busy) { showCache(saved) })
            contents.addView(directory.item("清理本机缓存", R.drawable.ic_ui_trash,
                enabled = !value.busy && !value.refreshing, destructive = true) { clearCache(saved) })
            if (active) contents.addView(directory.item("断开服务器连接", R.drawable.ic_ui_x, destructive = true) {
                val epoch = value.scopeEpoch
                confirmDisconnect(saved.label) {
                    if (servers?.snapshot()?.scopeEpoch == epoch) disconnect(saved)
                }
            }.apply { tag = "workspace:server-disconnect:${saved.serverId}:${saved.workspaceId}" })
            contents.addView(directory.divider())
            contents.addView(directory.section("连接资料"))
            detail("服务器 ID", saved.serverId)
            detail("工作区 ID", saved.workspaceId)
        }

        private fun detail(label: String, value: String) {
            contents.addView(text("$label · $value", 13).apply {
                setTextColor(Palette.muted); setTextIsSelectable(true)
                setPadding(gap(12), gap(6), gap(12), gap(6))
            })
        }

        private fun renderPersonalSettings(snapshot: WorkspaceSnapshot) {
            val receiving = Switch(context).apply {
                tag = "workspace:ai-receiving"; text = "本机北辰接收个人设备消息"
                SettingsLayout.text(this, displayProfile, 14)
                minimumHeight = dp(maxOf(48, displayProfile.touchTarget))
                setPadding(gap(12), gap(4), gap(12), gap(4))
                isSaveEnabled = false; isEnabled = false
            }
            val feedback = directoryStatus("正在读取接收设置")
            var projecting = false
            var receiveRevision = -1L
            var savedEnabled = false
            fun here() = alive() && panel == WorkspacePanel.PersonalSettings && receiving.parent === contents
            fun projectReceiving(value: JSONObject?, error: String?) {
                if (!here()) return
                if (value != null && value.opt("join_connected_servers") is Boolean) {
                    receiveRevision = value.getLong("revision")
                    savedEnabled = value.getBoolean("join_connected_servers")
                }
                projecting = true; receiving.isChecked = savedEnabled; projecting = false
                receiving.isEnabled = receiveRevision >= 0
                feedback.text = error?.let(::notice).orEmpty()
                feedback.visibility = if (error == null) View.GONE else View.VISIBLE
            }
            receiving.setOnCheckedChangeListener { _, enabled ->
                if (!projecting && here() && receiveRevision >= 0) {
                    receiving.isEnabled = false
                    owner.setReceivingEnabled(enabled, receiveRevision) { value, error ->
                        if (error == "workspace.receive_settings_conflict") receiveRevision = -1L
                        projectReceiving(value, error)
                        if (here() && error == "workspace.receive_settings_conflict") owner.readReceivingSettings(::projectReceiving)
                    }
                }
            }
            contents.addView(receiving)
            contents.addView(feedback)
            contents.addView(directory.divider())
            contents.addView(text("个人设备通信频率", 14, true).apply { setPadding(gap(12), gap(8), gap(12), gap(4)) })
            contents.addView(SettingsChoiceGroup(context, displayProfile).apply {
                setPadding(gap(12), 0, gap(12), 0)
                listOf(WorkspacePowerMode.NORMAL to "标准", WorkspacePowerMode.SAVING to "省电").forEach { (mode, label) ->
                    addView(RadioButton(context).apply {
                        id = View.generateViewId(); SettingsLayout.text(this, displayProfile, 14); text = label
                        minimumHeight = dp(maxOf(48, displayProfile.touchTarget)); isChecked = snapshot.mode == mode
                        setOnClickListener { if (here()) owner.setPowerMode(mode) }
                    })
                }
            })
            owner.readReceivingSettings(::projectReceiving)
        }
    }

    private fun showImport(peer: WorkspacePeer?) {
        if (closed) return
        val identity = owner.snapshot().identity
        val previous = importDialog; importDialog = null; previous?.dismiss()
        val back = peer?.let { WorkspacePanel.Personal(it) } ?: WorkspacePanel.Overview
        val form = vertical().apply { setPadding(gap(16), gap(8), gap(16), gap(8)) }
        fun field(label: String, hintText: String, initial: String = "", limit: Int): EditText {
            form.addView(text(label, 14))
            return EditText(context).apply {
                SettingsLayout.input(this, displayProfile); setText(initial); minLines = 1; maxLines = 4
                hint = hintText; setHintTextColor(Palette.muted)
                filters = arrayOf(InputFilter.LengthFilter(limit))
                isSaveEnabled = false; form.addView(this)
            }
        }
        val locator = field("连接地址", "例如 https://my-pc.example.com:28450", peer?.locator ?: "", limit = 512).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            isSingleLine = true
        }
        val invitation = if (peer == null) field("个人设备邀请代码", "粘贴同身份设备的完整邀请代码，不是登录密码", limit = 96 * 1024)
            .apply { boundWorkspaceInvitation() } else null
        val feedback = text("", 13).apply { setTextColor(Palette.error) }; form.addView(feedback)
        val popup = AlertDialog.Builder(context).setTitle(if (peer == null) "添加个人设备" else "编辑个人设备")
            .setView(SettingsLayout.dialogContent(context, form)).setNegativeButton("返回", null).setPositiveButton("验证并保存", null)
            .create()
        importDialog = popup
        popup.setOnDismissListener {
            if (importDialog === popup) {
                importDialog = null
                if (!closed && owner.snapshot().identity == identity) showWorkspaceDialog(back)
            }
        }
        popup.show(); SettingsLayout.dialog(popup, displayProfile)
        popup.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val current = owner.snapshot()
            if (closed || importDialog !== popup || current.identity != identity || peer != null && current.peers.none {
                    it.id == peer.id && it.deviceId == peer.deviceId && it.workspaceId == peer.workspaceId }) {
                feedback.text = "来源设备已变化，请返回核对"; return@setOnClickListener
            }
            val invitationText = invitation?.text?.toString()?.trim()
            if (invitationText != null && invitationText.toByteArray(Charsets.UTF_8).size > 96 * 1024) {
                feedback.text = "连接资料不能超过96 KiB"; return@setOnClickListener
            }
            val raw = runCatching {
                (peer?.json() ?: JSONObject().put("id", UUID.randomUUID().toString()).put("invitation", invitationText))
                    .put("locator", locator.text.toString().trim())
            }.getOrElse { feedback.text = "连接资料格式无效"; return@setOnClickListener }
            popup.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = false
            owner.addPeer(raw) { error ->
                if (closed || importDialog !== popup || !popup.isShowing || owner.snapshot().identity != identity) return@addPeer
                popup.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = true
                if (error == null) popup.dismiss() else feedback.text = notice(error)
            }
        }
    }

    fun release() {
        if (closed) return
        scroll.setViewportActive(false)
        replyComposer.close()
        closed = true; unobserve(); sessionList.release(); workspaceDialog?.dismiss(); importDialog?.dismiss(); groupDialog?.dismiss(); avatarCache.release()
        mediaContents.forEach { it.release() }; mediaContents.clear()
    }
    private fun stickerIdentityScope(): String? = owner.snapshot().takeIf {
        !closed && it.identity != null && it.selectedPeerId != null && it.canSend && directoryScroll.visibility != View.VISIBLE
    }?.let { "${sourceScope(it)}\u0000${it.selectedConversationId}" }

    private fun stickerScope(): String? = stickerIdentityScope()?.takeIf { chatView.isShown }

    private fun updateSend() {
        send.isEnabled = !closed && !sending && !stickerSending && composer.isEnabled && (composer.text.isNotBlank() || hasDraftAttachments())
        stickers.visibility = if (openStickers == null) View.GONE else View.VISIBLE
        stickers.isEnabled = !sending && !stickerSending && stickerIdentityScope() != null
    }
    private fun hasDraftAttachments(shown: WorkspaceSnapshot = owner.snapshot()) = shown.draftFiles != null || shown.draftImages.isNotEmpty()
    private fun unregisteredHost() = directoryStatus("来源主机尚未登记北辰")
    private fun directoryStatus(value: String) = text(value, 13).apply {
        setPadding(gap(12), gap(6), gap(12), gap(6)); setTextColor(Palette.muted)
    }
    private fun withTrailing(item: View, action: View) = LinearLayout(context).apply {
        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        addView(item, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        addView(action, targetParams())
    }
    private fun contactOrigin(snapshot: WorkspaceSnapshot, contact: WorkspaceContact): String {
        if (contact.public) return "公屏"
        val peer = snapshot.peers.find { it.id == snapshot.selectedPeerId }
        return when {
            snapshot.isLocal(contact) -> "本机"
            peer != null && contact.deviceId == peer.deviceId && contact.workspaceId == peer.workspaceId -> "来源主机"
            else -> "其他设备"
        }
    }
    private fun contactDeviceName(snapshot: WorkspaceSnapshot, contact: WorkspaceContact): String =
        snapshot.rosterEntry(contact)?.deviceName ?: snapshot.peers.find {
            it.id == snapshot.selectedPeerId && it.deviceId == contact.deviceId && it.workspaceId == contact.workspaceId
        }?.label ?: contact.deviceId.take(8)
    private fun contactPresence(snapshot: WorkspaceSnapshot, contact: WorkspaceContact?): String {
        if (contact == null) return if (snapshot.busy) "连接中" else "待确认"
        val peer = snapshot.peers.find { it.id == snapshot.selectedPeerId }
        if (contact.public && peer != null && contact.deviceId == peer.deviceId && contact.workspaceId == peer.workspaceId)
            return if (snapshot.online && snapshot.receivePeerId == snapshot.selectedPeerId) "在线" else "离线"
        val entry = snapshot.rosterEntry(contact)
        if (entry?.accepting == false) return "未接收"
        if (entry != null && snapshot.online && snapshot.selectedPeerId == snapshot.receivePeerId) return "接收中"
        return if (contact.sourcePresence == null && contact.sourceConnection == null) "接收状态未知" else if (
            SystemClock.elapsedRealtime() < contact.acceptedPresenceUntilElapsedMillis) "设备在线" else "设备离线"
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
    private fun authorRow(name: String, data: String?, key: String, revision: String?, time: String, human: Boolean): LinearLayout =
        workspaceMessageAuthorHeader(context, displayProfile, appearance, name, time, avatar(key, revision, data,
            if (human) R.drawable.ic_ui_user else R.drawable.ic_ui_sparkles))
    private fun avatar(key: String, revision: String?, data: String?, fallback: Int = R.drawable.ic_ui_user): CircularAvatarView {
        val captured = scope
        return workspaceAvatar(context, avatarCache, key, revision, data, fallback) { !closed && scope == captured }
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
        code == "workspace.image_count_limit" -> "\u6bcf\u6761\u6d88\u606f\u6700\u591a 4 \u5f20\u56fe\u7247"
        code == "workspace.media_publication_unsupported" -> "\u6b64\u4f1a\u8bdd\u6682\u4e0d\u80fd\u53d1\u9001\u56fe\u7247\uff0c\u8349\u7a3f\u5df2\u4fdd\u7559"
        code == "workspace.media_publication_pending" -> "\u56fe\u6587\u53d1\u9001\u5c1a\u672a\u786e\u8ba4\uff0c\u8bf7\u67e5\u539f\u6d88\u606f\u56de\u6267"
        code == "workspace.reply_unsupported" -> "\u6765\u6e90\u5c1a\u672a\u542f\u7528\u5f15\u7528\uff0c\u672a\u53d1\u9001"
        code == "workspace.reply_changed" -> "\u5f15\u7528\u5df2\u5931\u6548\uff0c\u8bf7\u5237\u65b0\u4f1a\u8bdd\u540e\u91cd\u9009"
        code == "workspace.reply_publication_pending" || code == "workspace.receipt_unavailable" ->
            "\u539f\u6d88\u606f\u53d1\u9001\u5c1a\u672a\u786e\u8ba4\uff0c\u672a\u91cd\u53d1"
        code == "workspace.device_approval_pending" -> "等待电脑端批准此设备"
        code == "workspace.rate_limited" -> "请求受限或来源正忙，连接已暂缓"
        code == "workspace.group_creator_required" -> "仅群创建者可解散此群"
        code.contains("receipt_mismatch") || code.contains("idempotency_conflict") -> "提交内容与原记录不一致，未重发"
        code == "workspace.receive_settings_conflict" -> "收信设置已变化，请确认当前状态后重试"
        code == "workspace.receive_disabled" -> "本机北辰的新收件已关闭，已接纳输出继续回传"
        code == "workspace.ai_publication_unconfirmed" -> "本机北辰的回复尚未确认，只核对原回执，不自动重发"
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

internal fun workspaceMessageAuthorHeader(context: Context, profile: UiDisplayProfile, appearance: ChatAppearanceValues,
    name: String, time: String, avatar: CircularAvatarView) = LinearLayout(context).apply {
    orientation = LinearLayout.HORIZONTAL
    gravity = Gravity.CENTER_VERTICAL
    val edge = workspaceUiDp(context, profile.conversationIconBox)
    addView(avatar, LinearLayout.LayoutParams(edge, edge))
    val labels = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        addView(TextView(context).apply {
            SettingsLayout.text(this, profile, 18)
            text = name
            textSize = maxOf(appearance.textSize(profile.font(18)), profile.font(12) + 2f)
            setTextColor(appearance.textColor())
            typeface = Typeface.create(Typeface.SANS_SERIF, maxOf(600, appearance.fontWeight), false)
            maxLines = 2
            ellipsize = TextUtils.TruncateAt.END
        })
        if (time.isNotEmpty()) addView(TextView(context).apply {
            SettingsLayout.text(this, profile, 12)
            text = time
            setTextColor(appearance.textColor())
        })
    }
    addView(labels, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
        marginStart = workspaceUiDp(context, profile.spacing(8))
    })
}

internal fun workspaceAvatar(context: Context, cache: WorkspaceAvatarCache, actorKey: String, revision: String?,
    data: String?, fallback: Int, current: () -> Boolean) = CircularAvatarView(context).apply {
    val inset = workspaceUiDp(context, 6)
    setPadding(inset, inset, inset, inset)
    setImageResource(fallback)
    importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
    cache.request(actorKey, revision, data, current) { image ->
        if (image != null) { setPadding(0, 0, 0, 0); setImageBitmap(image) }
    }
}

internal fun EditText.boundWorkspaceInvitation() {
    inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
    gravity = Gravity.TOP or Gravity.START
    setHorizontallyScrolling(false)
    minLines = 4
    maxLines = 4
    isVerticalScrollBarEnabled = true
    setOnTouchListener { target, event ->
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_MOVE -> target.parent?.requestDisallowInterceptTouchEvent(
                target.canScrollVertically(-1) || target.canScrollVertically(1))
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> target.parent?.requestDisallowInterceptTouchEvent(false)
        }
        false
    }
}

private fun workspaceUiDp(context: Context, value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
