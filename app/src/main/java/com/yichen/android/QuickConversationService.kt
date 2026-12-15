package com.yichen.android

import android.Manifest
import android.app.Notification
import android.app.Activity
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Rect
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.InsetDrawable
import android.graphics.drawable.RippleDrawable
import android.graphics.drawable.Drawable
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.text.InputFilter
import android.text.InputType
import android.text.TextUtils
import android.text.Editable
import android.text.TextWatcher
import android.view.ContextThemeWrapper
import android.view.SurfaceControl
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import android.view.WindowInsets
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.ImageButton
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.lang.ref.WeakReference
import org.json.JSONObject

internal data class QuickConversationState(val key: String, val title: String, val status: String,
    val ready: Boolean, val canSend: Boolean, val canRecord: Boolean, val recording: Boolean,
    val microphoneBusy: Boolean, val startedAt: Long, val messages: List<ChatMessage>, val confirmation: Boolean,
    val canCancel: Boolean = false, val canEdit: Boolean = true,
    val attachments: List<MobileUserAttachmentPort.Prepared> = emptyList(),
    val canAttach: Boolean = false, val canUseStickers: Boolean = false,
    val hasActiveTask: Boolean = canCancel, val liveId: String? = null, val liveText: String? = null)

internal interface QuickConversationHost {
    fun attach(visible: () -> Boolean, listener: (QuickConversationState) -> Unit)
    fun detach()
    fun state(): QuickConversationState
    fun mediaDisplayProfile() = UiDisplayProfile.resolve(100)
    fun mediaScope(key: String): String? = null
    fun mediaItem(key: String, message: ChatMessage, visible: () -> Boolean): ChatMediaItem? = null
    fun send(value: String, key: String, restore: () -> Unit, accepted: () -> Unit)
    fun reply(decision: String, key: String)
    fun microphone()
    fun cancel()
    fun beginAttachments(activity: Activity, key: String): Boolean
    fun finishAttachments(activity: Activity, key: String, requestCode: Int, resultCode: Int, data: Intent?)
    fun detachAttachments(activity: Activity)
    fun removeAttachment(token: String, key: String)
    fun stickerScope(key: String): String?
    fun requestSticker(key: String, operation: String, args: JSONObject, done: (JSONObject?, String?) -> Unit)
    fun decodeSticker(key: String, ticket: String, mime: String, done: (Drawable?, String?) -> Unit)
    fun sendSticker(key: String, id: String, done: (String?) -> Unit)
}

/** One explicitly opened window, no idle timer, second owner or wake grant. */
class QuickConversationService : Service() {
    private lateinit var manager: WindowManager
    private lateinit var host: QuickConversationHost
    private lateinit var root: LinearLayout
    private lateinit var status: TextView
    private lateinit var input: EditText
    private lateinit var replyComposer: ReplyComposer
    private lateinit var scroll: ScrollView
    private lateinit var messages: LinearLayout
    private lateinit var liveRow: LinearLayout
    private var renderedFrame: Pair<String, String>? = null
    private lateinit var microphone: ImageButton
    private lateinit var attachment: ImageButton
    private lateinit var sticker: ImageButton
    private lateinit var inputShell: LinearLayout
    private lateinit var attachmentStrip: HorizontalScrollView
    private lateinit var attachmentItems: LinearLayout
    private lateinit var send: ImageButton
    private lateinit var confirmations: LinearLayout
    private lateinit var resizeControls: LinearLayout
    private lateinit var layout: WindowManager.LayoutParams
    private lateinit var appearancePreferences: SharedPreferences
    private var appearance = QuickConversationAppearanceValues()
    private var latestState: QuickConversationState? = null
    private var menu: PopupMenu? = null
    private var stickerPanel: FrameworkStickerPanel? = null
    private var keyboardPending = false
    private var renderedAttachments: List<MobileUserAttachmentPort.Prepared>? = null
    private data class PickerWindow(val key: String, val generation: Long, val alpha: Float, val flags: Int)
    private var pickerWindow: PickerWindow? = null
    private val windowFocusListener = ViewTreeObserver.OnWindowFocusChangeListener { focused ->
        if (focused && keyboardPending) input.post(::showPendingKeyboard)
    }
    private var hostAttached = false
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var attached = false
    private var microphoneService = false
    private var renderedKey = ""
    private var renderedMessages: List<ChatMessage>? = null
    private val renderedMedia = mutableListOf<ChatMediaContentView>()
    private val renderedBodies = mutableListOf<LocalReplyBody>()
    private var mediaDisplayBounds = Rect()
    private var mediaDisplayProfile = UiDisplayProfile.resolve(100)
    private val recordingTick = object : Runnable {
        override fun run() { if (attached) render(host.state()) }
    }
    private val appearanceChanged = Runnable { if (attached) applyAppearance() }
    private val preferenceListener = SharedPreferences.OnSharedPreferenceChangeListener { _, _ ->
        main.removeCallbacks(appearanceChanged)
        main.post(appearanceChanged)
    }
    private val ink get() = if (appearance.darkBackground) Color.rgb(248, 249, 249) else Palette.ink
    private val muted get() = if (appearance.darkBackground) Color.rgb(205, 210, 216) else Palette.muted
    private val accent get() = if (appearance.darkBackground) Color.rgb(141, 223, 197) else Palette.accent
    private val errorInk get() = if (appearance.darkBackground) Color.rgb(255, 171, 179) else Palette.error
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val generation = intent?.getLongExtra(EXTRA_GENERATION, -1) ?: -1
        if (!windowSession.isCurrent(generation)) {
            if (!attached) stopSelfResult(startId)
            return START_NOT_STICKY
        }
        if (attached) { windowSession.opened(generation); return START_NOT_STICKY }
        if (!Settings.canDrawOverlays(this)) {
            windowSession.abandon(generation); stopSelf(); return START_NOT_STICKY
        }
        try {
            manager = getSystemService(WindowManager::class.java)
            val ui = ContextThemeWrapper(this, R.style.Theme_Yichen)
            appearance = QuickConversationAppearance.read(this)
            build(ui)
            val prefs = getSharedPreferences("quick_conversation_window", MODE_PRIVATE)
            layout = WindowManager.LayoutParams(prefs.getInt("width", dp(280)), prefs.getInt("height", dp(220)),
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                    WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                PixelFormat.TRANSLUCENT).apply {
                gravity = Gravity.TOP or Gravity.LEFT
                x = dp(12); y = dp(80)
                softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE
            }
            constrain()
            manager.addView(root, layout)
            attached = true
            root.viewTreeObserver.addOnWindowFocusChangeListener(windowFocusListener)
            current = WeakReference(this)
            host = quickConversationHost(applicationContext)
            hostAttached = true
            host.attach({ attached && root.isAttachedToWindow && root.windowVisibility == View.VISIBLE }, ::render)
            appearancePreferences = QuickConversationAppearance.preferences(this)
            appearancePreferences.registerOnSharedPreferenceChangeListener(preferenceListener)
            windowSession.opened(generation)
        } catch (error: Exception) {
            windowSession.abandon(generation)
            MobileDiagnosticLog.record("quick.open_failed", error.javaClass.simpleName)
            stopSelf()
        }
        return START_NOT_STICKY
    }

    private fun build(ui: Context) {
        fun column() = LinearLayout(ui).apply { orientation = LinearLayout.VERTICAL }
        fun label(size: Float) = TextView(ui).apply { textSize = size; letterSpacing = 0f; setTextColor(ink) }
        fun icon(drawable: Int, description: Int, click: () -> Unit) = ImageButton(ui).apply {
            setImageResource(drawable); contentDescription = getString(description); tooltipText = contentDescription
            background = RippleDrawable(android.content.res.ColorStateList.valueOf(Palette.ripple), null,
                GradientDrawable().apply { setColor(Color.WHITE); shape = GradientDrawable.OVAL })
            imageTintList = android.content.res.ColorStateList.valueOf(ink)
            scaleType = android.widget.ImageView.ScaleType.FIT_CENTER
            minimumWidth = dp(24); minimumHeight = dp(24)
            setPadding(dp(7), dp(7), dp(7), dp(7)); setOnClickListener { click() }
        }
        root = column().apply {
            tag = "quick:window"
            setPadding(dp(4), 0, dp(4), 0)
            background = windowBackground()
            setOnTouchListener { _, event ->
                if (event.actionMasked == MotionEvent.ACTION_OUTSIDE) { closeStickerPanel(); unfocus(); true } else false
            }
            addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
                override fun onViewAttachedToWindow(view: View) = Unit
                override fun onViewDetachedFromWindow(view: View) {
                    if (attached) { attached = false; stopSelf() }
                }
            })
        }
        val header = LinearLayout(ui).apply { tag = "quick:header"; gravity = Gravity.CENTER_VERTICAL }
        status = label(11f).apply {
            tag = "quick:status"
            maxLines = 1; ellipsize = TextUtils.TruncateAt.END; setTextColor(muted)
            minimumHeight = dp(24); setPadding(dp(6), 0, dp(6), 0)
            gravity = Gravity.CENTER_VERTICAL
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        header.addView(status, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        gesture(status, false)
        val more = icon(R.drawable.ic_ui_more_vertical, R.string.ui_quick_more) {}.apply { tag = "quick:more" }
        more.setOnClickListener { showMenu(more) }
        header.addView(more, LinearLayout.LayoutParams(dp(24), dp(24)))
        root.addView(header)
        messages = column()
        liveRow = column().apply { tag = "quick:live" }
        renderedFrame = null
        val timeline = column().apply { addView(messages); addView(liveRow) }
        scroll = ScrollView(ui).apply { tag = "quick:messages"; addView(timeline); isFillViewport = true }
        root.addView(scroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        confirmations = LinearLayout(ui).apply {
            visibility = View.GONE
            listOf(R.string.reject_interaction to "rejected", R.string.approve_interaction to "accepted").forEach { (text, decision) ->
                addView(android.widget.Button(ui).apply {
                    setText(text); isAllCaps = false
                    textSize = appearance.fontSize.toFloat(); letterSpacing = 0f
                    minimumHeight = dp(48)
                    UiSemantics.command(this, UiDisplayProfile.resolve(100),
                        if (decision == "accepted") UiSemantics.CommandRole.PRIMARY else UiSemantics.CommandRole.SECONDARY)
                    setOnClickListener { host.reply(decision, renderedKey) }
                }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            }
        }
        root.addView(confirmations)
        resizeControls = LinearLayout(ui).apply {
            tag = "quick:resize-controls"; gravity = Gravity.CENTER_VERTICAL; visibility = View.GONE
            addView(label(12f).apply { setText(R.string.ui_quick_resize) },
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(icon(R.drawable.ic_ui_move_diagonal, R.string.ui_quick_resize) {}.also { gesture(it, true) },
                LinearLayout.LayoutParams(dp(24), dp(24)))
            addView(icon(R.drawable.ic_ui_check, R.string.ui_quick_resize_done) { visibility = View.GONE },
                LinearLayout.LayoutParams(dp(24), dp(24)))
        }
        root.addView(resizeControls)
        attachmentItems = LinearLayout(ui).apply { gravity = Gravity.CENTER_VERTICAL }
        attachmentStrip = HorizontalScrollView(ui).apply {
            tag = "quick:attachments"; visibility = View.GONE; isHorizontalScrollBarEnabled = false
            addView(attachmentItems)
        }
        root.addView(attachmentStrip, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(32)))
        input = ReplyComposerEditText(ui).apply {
            tag = "quick:input"
            setHint(R.string.message_hint); textSize = appearance.fontSize.toFloat(); letterSpacing = 0f
            setTextColor(ink); setHintTextColor(muted)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            minLines = 1; maxLines = 2
            minimumWidth = 0; minimumHeight = dp(32); setPadding(dp(8), dp(4), 0, dp(4))
            filters = arrayOf(InputFilter.LengthFilter(ConversationStore.MAX_DRAFT_CHARS))
            setBackgroundColor(Color.TRANSPARENT)
            setOnFocusChangeListener { _, _ -> inputShell.background = inputBackground() }
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(value: CharSequence?, start: Int, count: Int, after: Int) = Unit
                override fun onTextChanged(value: CharSequence?, start: Int, before: Int, count: Int) {
                    windowSession.rememberDraft(renderedKey, value?.toString().orEmpty())
                    latestState?.let(::renderCommands)
                }
                override fun afterTextChanged(value: Editable?) = Unit
            })
            setOnTouchListener { view, event ->
                if (event.actionMasked == MotionEvent.ACTION_DOWN) {
                    closeStickerPanel()
                    focusInput()
                }
                false
            }
        }
        replyComposer = ReplyComposer(input, UiDisplayProfile.resolve(100), ConversationStore.MAX_DRAFT_CHARS) {
            messageMediaVisible() && latestState?.canEdit == true && latestState?.key == renderedKey
        }
        val format = replyComposer.formatButton.apply {
            tag = "quick:format"
            minimumWidth = dp(24); minimumHeight = dp(24)
            setPadding(dp(7), dp(7), dp(7), dp(7))
            imageTintList = android.content.res.ColorStateList.valueOf(ink)
        }
        val controls = LinearLayout(ui).apply {
            tag = "quick:composer"; gravity = Gravity.CENTER_VERTICAL; setPadding(0, dp(2), 0, dp(2))
        }
        attachment = icon(R.drawable.ic_ui_plus, R.string.ui_attachment_add) { pickAttachments() }.apply {
            tag = "quick:attachment"; background = secondaryButtonBackground()
        }
        controls.addView(attachment, LinearLayout.LayoutParams(dp(24), dp(24)))
        inputShell = LinearLayout(ui).apply {
            tag = "quick:input-shell"; gravity = Gravity.CENTER_VERTICAL; background = inputBackground()
        }
        inputShell.addView(input, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        inputShell.addView(format, LinearLayout.LayoutParams(dp(24), dp(24)))
        sticker = icon(R.drawable.ic_ui_smile, R.string.ui_sticker_panel) { showStickerPanel() }.apply { tag = "quick:sticker" }
        inputShell.addView(sticker, LinearLayout.LayoutParams(dp(24), dp(24)))
        controls.addView(inputShell, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        microphone = icon(R.drawable.ic_ui_mic, R.string.ui_microphone_start) { closeStickerPanel(); toggleMicrophone() }.apply {
            background = secondaryButtonBackground()
        }
        microphone.tag = "quick:microphone"
        controls.addView(microphone, LinearLayout.LayoutParams(dp(24), dp(24)))
        send = icon(R.drawable.ic_ui_arrow_up, R.string.send_message) {
            val state = host.state()
            if (state.key != renderedKey) return@icon
            val action = primaryAction(state)
            if (!action.enabled) return@icon
            if (action.action == ComposerPrimaryAction.CANCEL) { host.cancel(); return@icon }
            val value = input.text.toString()
            val key = renderedKey
            if (value.isNotBlank() || state.attachments.isNotEmpty()) host.send(value, key, restore = {
                if (key == renderedKey && input.text.isEmpty()) input.text.append(value)
            }) {
                if (key == renderedKey && value == input.text.toString()) input.text.clear()
            }
        }
        send.tag = "quick:send-or-stop"
        controls.addView(send, LinearLayout.LayoutParams(dp(24), dp(24)))
        root.addView(controls)
    }

    private fun render(state: QuickConversationState) {
        if (!attached) return
        val normalProfile = host.mediaDisplayProfile()
        val mediaProfileChanged = mediaDisplayProfile != normalProfile
        mediaDisplayProfile = normalProfile
        latestState = state
        main.removeCallbacks(recordingTick)
        replyComposer.bindScope(state.key.takeIf { it.isNotBlank() })
        if (renderedKey != state.key) {
            closeStickerPanel()
            renderedKey = state.key
            liveRow.removeAllViews()
            renderedFrame = null
            input.setText(windowSession.draftFor(state.key))
            input.setSelection(input.length())
            renderedMessages = null
            renderedAttachments = null
        }
        status.text = if (state.recording) getString(R.string.ui_quick_recording,
            ((SystemClock.elapsedRealtime() - state.startedAt) / 1000).coerceAtLeast(0)) else state.status
        status.contentDescription = getString(R.string.ui_quick_title) + " " + state.title + " " + status.text
        if (renderedMessages != state.messages) {
            val bottom = !scroll.canScrollVertically(1)
            val scrollY = scroll.scrollY
            renderedMessages = state.messages
            releaseMessageMedia()
            renderedBodies.clear()
            messages.removeAllViews()
            val mediaVisible = { renderedMessages === state.messages && messageMediaVisible() }
            state.messages.forEach { message ->
                if (isConfirmationNotice(message)) {
                    messages.addView(ChatSystemNoticeView(root.context, UiDisplayProfile.resolve(100), message).apply {
                        fun size(view: View) {
                            if (view is TextView) view.textSize = appearance.fontSize.toFloat()
                            if (view is ViewGroup) for (index in 0 until view.childCount) size(view.getChildAt(index))
                        }
                        size(this)
                    },
                        LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                    return@forEach
                }
                val item = host.mediaItem(state.key, message, mediaVisible)
                if (item == null) {
                    val body = if (message.localChatMediaDescriptor()?.isImage == true)
                        getString(R.string.ui_meme_preview_unavailable) else message.text
                    val reply = LocalReplyBody(root.context, attachDetailWindow = true).apply {
                        setPadding(dp(6), 0, dp(6), dp(4))
                        setBackgroundColor(if (message.role == MessageRole.USER)
                            Color.argb(24, Color.red(accent), Color.green(accent), Color.blue(accent)) else Color.TRANSPARENT)
                        renderShared(body, if (message.isError) errorInk else ink, appearance.fontSize.toFloat(), 400)
                    }
                    renderedBodies.add(reply)
                    messages.addView(reply, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                } else {
                    val media = ChatMediaContentView(root.context, UiDisplayProfile.resolve(100), listOf(item),
                        currentScope = { if (attached) host.mediaScope(state.key) else null },
                        presentationVisible = mediaVisible,
                        quick = QuickChatMediaPresentation({ mediaDisplayBounds }, { width ->
                            val insets = LocalChatMediaInsets(mediaDisplayProfile, resources.configuration.screenWidthDp)
                            insets.imageWidth(width, resources.displayMetrics.density, message.role == MessageRole.USER)
                        }, muted)).apply { setPadding(dp(6), 0, dp(6), dp(4)) }
                    renderedMedia.add(media)
                    messages.addView(media, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                }
            }
            scroll.post { if (bottom) scroll.fullScroll(View.FOCUS_DOWN) else scroll.scrollTo(0, scrollY) }
        }
        val frame = if (state.liveId != null && state.liveText != null) state.liveId to state.liveText else null
        if (frame != renderedFrame) {
            val bottom = !scroll.canScrollVertically(1)
            if (frame?.first != renderedFrame?.first) liveRow.removeAllViews()
            renderedFrame = frame
            if (frame != null) {
                val body = liveRow.getChildAt(0) as? LocalReplyBody
                    ?: LocalReplyBody(root.context, attachDetailWindow = true).also { liveRow.addView(it) }
                body.render(frame.second, false, ink, appearance.fontSize.toFloat(), 400)
                if (bottom) scroll.post { scroll.fullScroll(View.FOCUS_DOWN) }
            }
        }
        if (mediaProfileChanged) renderedMedia.forEach { it.remeasureImages() }
        syncMessageMedia()
        // A local draft must not wait for the lazily started model runtime.
        input.isEnabled = state.canEdit
        replyComposer.syncAvailability()
        if (!state.canEdit && input.hasFocus()) unfocus()
        attachment.isEnabled = state.canAttach
        sticker.isEnabled = state.canUseStickers
        attachment.alpha = if (attachment.isEnabled) 1f else .4f
        sticker.alpha = if (sticker.isEnabled) 1f else .4f
        renderAttachments(state)
        stickerPanel?.refresh()
        renderCommands(state)
        microphone.isEnabled = state.canRecord || state.recording
        microphone.setImageResource(if (state.recording) R.drawable.ic_ui_square else R.drawable.ic_ui_mic)
        microphone.contentDescription = getString(if (state.recording) R.string.ui_microphone_complete else R.string.ui_microphone_start)
        microphone.tooltipText = microphone.contentDescription
        microphone.imageTintList = android.content.res.ColorStateList.valueOf(if (state.recording) errorInk else ink)
        microphone.alpha = if (microphone.isEnabled) 1f else .4f
        confirmations.visibility = if (state.confirmation) View.VISIBLE else View.GONE
        fitWindowBounds()
        if (state.recording) main.postDelayed(recordingTick, 1000)
        if (microphoneService && !state.microphoneBusy) { stopForeground(STOP_FOREGROUND_REMOVE); microphoneService = false }
    }

    private fun messageMediaVisible() = attached && pickerWindow == null && layout.alpha > 0f && root.alpha > 0f &&
        root.isAttachedToWindow && root.windowVisibility == View.VISIBLE && root.isShown

    private fun syncMessageMedia() {
        renderedMedia.forEach { it.syncVisibility() }
        if (!messageMediaVisible()) dismissReplyPresentation()
        if (::replyComposer.isInitialized) replyComposer.syncAvailability()
    }

    private fun dismissReplyPresentation() {
        if (::replyComposer.isInitialized) replyComposer.dismissTransientUi()
        renderedBodies.forEach { it.dismissTransientUi() }
    }
    private fun releaseMessageMedia() {
        renderedMedia.forEach { it.release() }
        renderedMedia.clear()
    }

    private fun primaryAction(state: QuickConversationState) = composerPrimaryAction(input.text,
        hasAttachments = state.attachments.isNotEmpty(), hasActiveTask = state.hasActiveTask,
        canSend = state.canSend, canCancel = state.canCancel)

    private fun renderCommands(state: QuickConversationState) {
        val action = primaryAction(state)
        val stopping = action.action == ComposerPrimaryAction.CANCEL
        send.setImageResource(if (stopping) R.drawable.ic_ui_square else R.drawable.ic_ui_arrow_up)
        send.contentDescription = getString(if (stopping) R.string.cancel_run else R.string.send_message)
        send.tooltipText = send.contentDescription
        send.isEnabled = action.enabled
        send.imageTintList = android.content.res.ColorStateList.valueOf(when {
            stopping -> errorInk
            send.isEnabled -> Color.WHITE
            else -> muted
        })
        val fill = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor(if (send.isEnabled && !stopping) Palette.accent else secondaryFill())
        }
        send.background = RippleDrawable(android.content.res.ColorStateList.valueOf(Palette.ripple),
            InsetDrawable(fill, dp(2)), GradientDrawable().apply { setColor(Color.WHITE); shape = GradientDrawable.OVAL })
    }

    private fun renderAttachments(state: QuickConversationState) {
        attachmentStrip.visibility = if (state.attachments.isEmpty()) View.GONE else View.VISIBLE
        if (renderedAttachments != state.attachments) {
            renderedAttachments = state.attachments
            attachmentItems.removeAllViews()
            state.attachments.forEach { item ->
                val key = state.key
                attachmentItems.addView(LinearLayout(root.context).apply {
                    gravity = Gravity.CENTER_VERTICAL
                    background = GradientDrawable().apply { setColor(secondaryFill()); cornerRadius = dp(8).toFloat() }
                    addView(TextView(context).apply {
                        text = item.filename + if (item.isLocalReference) " · 本地引用" else ""
                        textSize = appearance.fontSize.toFloat(); letterSpacing = 0f
                        setTextColor(ink); maxLines = 1; ellipsize = TextUtils.TruncateAt.MIDDLE
                        maxWidth = dp(152); setPadding(dp(8), 0, 0, 0)
                    }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                    addView(ImageButton(context).apply {
                        tag = "quick:remove-attachment"; setImageResource(R.drawable.ic_ui_x)
                        contentDescription = getString(R.string.ui_attachment_remove_named, item.filename)
                        tooltipText = contentDescription; imageTintList = android.content.res.ColorStateList.valueOf(ink)
                        background = secondaryButtonBackground(); setPadding(dp(7), dp(7), dp(7), dp(7))
                        setOnClickListener { host.removeAttachment(item.token, key) }
                    }, LinearLayout.LayoutParams(dp(24), dp(24)))
                }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(32)).apply { marginEnd = dp(4) })
            }
        }
        for (index in 0 until attachmentItems.childCount) {
            attachmentItems.getChildAt(index).findViewWithTag<View>("quick:remove-attachment")?.apply {
                isEnabled = state.canSend; alpha = if (isEnabled) 1f else .4f
            }
        }
    }

    private fun focusInput() {
        if (!attached || !input.isEnabled || pickerWindow != null) return
        keyboardPending = true
        layout.flags = layout.flags and WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE.inv()
        manager.updateViewLayout(root, layout)
        input.requestFocus()
        input.post(::showPendingKeyboard)
    }

    private fun showPendingKeyboard() {
        if (!keyboardPending || !attached || !input.isEnabled || !input.hasFocus() || !input.hasWindowFocus() ||
            layout.flags and WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE != 0) return
        keyboardPending = false
        getSystemService(InputMethodManager::class.java).showSoftInput(input, InputMethodManager.SHOW_IMPLICIT)
        input.windowInsetsController?.show(WindowInsets.Type.ime())
    }

    private fun pickAttachments() {
        val state = host.state()
        if (!state.canAttach) return
        closeStickerPanel(); unfocus()
        val generation = dismissalGeneration()
        if (!hideForAttachmentPicker(state.key, generation)) return
        try {
            startActivity(Intent(this, QuickConversationAttachmentActivity::class.java)
                .putExtra("quick_key", state.key).putExtra(EXTRA_GENERATION, generation)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_MULTIPLE_TASK or
                    Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS or Intent.FLAG_ACTIVITY_NO_ANIMATION))
        } catch (error: Exception) {
            restoreAfterAttachmentPicker(state.key, generation)
            MobileDiagnosticLog.record("quick.attachment_picker_failed", error.javaClass.simpleName)
            Toast.makeText(this, R.string.ui_attachment_unavailable, Toast.LENGTH_SHORT).show()
        }
    }

    private fun showStickerPanel() {
        if (stickerPanel != null) { closeStickerPanel(); return }
        val state = host.state()
        if (!state.canUseStickers || host.stickerScope(state.key) == null) return
        menu?.dismiss(); unfocus()
        val key = state.key
        val panel = FrameworkStickerPanel(root.context, UiDisplayProfile.resolve(100),
            invoke = { operation, args, done -> host.requestSticker(key, operation, args, done) },
            decode = { ticket, mime, done -> host.decodeSticker(key, ticket, mime, done) },
            currentScope = { if (attached && pickerWindow == null) host.stickerScope(key) else null },
            send = { id, done -> host.sendSticker(key, id, done) })
        stickerPanel = panel
        try {
            panel.show(WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY) {
                if (stickerPanel === panel) stickerPanel = null
            }
        } catch (error: Exception) {
            closeStickerPanel()
            MobileDiagnosticLog.record("quick.sticker_panel_failed", error.javaClass.simpleName)
            Toast.makeText(this, R.string.ui_sticker_unavailable, Toast.LENGTH_SHORT).show()
        }
    }

    private fun closeStickerPanel() {
        val panel = stickerPanel
        stickerPanel = null
        panel?.release()
    }

    private fun showMenu(anchor: View) {
        closeStickerPanel()
        menu?.dismiss()
        unfocus()
        menu = PopupMenu(root.context, anchor).apply {
            this.menu.add(0, 1, 0, R.string.ui_open_home).setIcon(R.drawable.ic_ui_home)
            this.menu.add(0, 2, 1, R.string.ui_quick_resize).setIcon(R.drawable.ic_ui_move_diagonal)
            if (host.state().canCancel) this.menu.add(0, 3, 2, R.string.cancel_run).setIcon(R.drawable.ic_ui_square)
            this.menu.add(0, 4, 3, R.string.ui_quick_close).setIcon(R.drawable.ic_ui_x)
            setOnMenuItemClickListener { item ->
                when (item.itemId) {
                    1 -> startActivity(Intent(this@QuickConversationService, MainActivity::class.java)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
                    2 -> { resizeControls.visibility = View.VISIBLE; fitWindowBounds() }
                    3 -> if (host.state().canCancel) host.cancel()
                    4 -> QuickConversationService.dismiss(this@QuickConversationService)
                }
                true
            }
            setOnDismissListener { this@QuickConversationService.menu = null }
            show()
        }
    }

    private fun windowBackground() = GradientDrawable().apply {
        setColor(appearance.backgroundArgb); cornerRadius = dp(8).toFloat()
        setStroke(dp(1), if (appearance.darkBackground) Color.rgb(99, 108, 117) else Palette.divider)
    }

    private fun inputBackground() = GradientDrawable().apply {
        setColor(secondaryFill()); cornerRadius = dp(16).toFloat()
        if (::input.isInitialized && input.hasFocus()) setStroke(dp(1), accent)
    }

    private fun secondaryFill() = if (appearance.darkBackground) Color.argb(26, 255, 255, 255) else Color.argb(15, 30, 36, 41)

    private fun secondaryButtonBackground() = RippleDrawable(android.content.res.ColorStateList.valueOf(Palette.ripple),
        InsetDrawable(GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(secondaryFill()) }, dp(2)),
        GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.WHITE) })

    private fun applyAppearance() {
        val next = QuickConversationAppearance.read(this)
        if (next == appearance) return
        appearance = next
        root.background = windowBackground()
        status.setTextColor(muted)
        input.textSize = appearance.fontSize.toFloat()
        input.setTextColor(ink); input.setHintTextColor(muted); inputShell.background = inputBackground()
        attachment.background = secondaryButtonBackground(); microphone.background = secondaryButtonBackground()
        attachment.imageTintList = android.content.res.ColorStateList.valueOf(ink)
        replyComposer.formatButton.imageTintList = android.content.res.ColorStateList.valueOf(ink)
        sticker.imageTintList = android.content.res.ColorStateList.valueOf(ink)
        root.findViewWithTag<ImageButton>("quick:more").imageTintList = android.content.res.ColorStateList.valueOf(ink)
        for (index in 0 until confirmations.childCount)
            (confirmations.getChildAt(index) as? TextView)?.textSize = appearance.fontSize.toFloat()
        for (index in 0 until resizeControls.childCount) {
            val view = resizeControls.getChildAt(index)
            if (view is TextView) view.setTextColor(ink)
            if (view is ImageButton) view.imageTintList = android.content.res.ColorStateList.valueOf(ink)
        }
        renderedMessages = null
        renderedAttachments = null
        render(host.state())
    }

    private fun toggleMicrophone() {
        if (!Settings.canDrawOverlays(this)) { stopSelf(); return }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            try { startActivity(launchIntent(this, requestMicrophone = true)) }
            catch (error: Exception) {
                MobileDiagnosticLog.record("quick.permission_failed", error.javaClass.simpleName)
                Toast.makeText(this, R.string.ui_quick_microphone_denied, Toast.LENGTH_LONG).show()
            }
            return
        }
        if (!microphoneService) {
            try {
                val notifications = getSystemService(NotificationManager::class.java)
                notifications.createNotificationChannel(NotificationChannel("quick_recording", getString(R.string.ui_quick_title), NotificationManager.IMPORTANCE_LOW))
                startForeground(4110, Notification.Builder(this, "quick_recording")
                    .setSmallIcon(android.R.drawable.ic_btn_speak_now).setContentTitle(getString(R.string.ui_speech_recording))
                    .setVisibility(Notification.VISIBILITY_PRIVATE).setOngoing(true).build(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
                microphoneService = true
            } catch (error: Exception) {
                MobileDiagnosticLog.record("quick.microphone_denied", error.javaClass.simpleName)
                Toast.makeText(this, R.string.ui_quick_microphone_denied, Toast.LENGTH_LONG).show()
                return
            }
        }
        host.microphone()
        render(host.state())
    }

    private fun unfocus() {
        keyboardPending = false
        dismissReplyPresentation()
        input.clearFocus()
        getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(input.windowToken, 0)
        layout.flags = layout.flags or WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
        if (attached) manager.updateViewLayout(root, layout)
    }

    private fun bounds(): Rect {
        val metrics = manager.maximumWindowMetrics
        val inset = metrics.windowInsets.getInsetsIgnoringVisibility(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
        return Rect(metrics.bounds.left + inset.left, metrics.bounds.top + inset.top,
            metrics.bounds.right - inset.right, metrics.bounds.bottom - inset.bottom)
    }
    private fun constrain() {
        val area = bounds()
        if (area != mediaDisplayBounds) {
            mediaDisplayBounds = area
            renderedMedia.forEach { it.remeasureImages() }
        }
        val composerHeight = maxOf(dp(32), input.lineHeight * 2 + input.compoundPaddingTop + input.compoundPaddingBottom) + dp(4)
        val extraHeight = (if (confirmations.visibility != View.GONE) dp(48) else 0) +
            (if (resizeControls.visibility != View.GONE) dp(24) else 0) +
            (if (attachmentStrip.visibility != View.GONE) dp(32) else 0)
        val minimumHeight = maxOf(dp(140), dp(24 + 48) + extraHeight + composerHeight)
        layout.width = layout.width.coerceIn(minOf(dp(240), area.width()), area.width())
        layout.height = layout.height.coerceIn(minOf(minimumHeight, area.height()), area.height())
        layout.x = layout.x.coerceIn(area.left, area.right - layout.width)
        layout.y = layout.y.coerceIn(area.top, area.bottom - layout.height)
    }
    private fun fitWindowBounds() {
        if (!attached) return
        val previous = listOf(layout.width, layout.height, layout.x, layout.y)
        constrain()
        if (previous != listOf(layout.width, layout.height, layout.x, layout.y)) manager.updateViewLayout(root, layout)
    }
    private fun gesture(view: View, resize: Boolean) {
        var x = 0f; var y = 0f; var initial = intArrayOf(0, 0, 0, 0)
        view.setOnTouchListener { target, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> { x = event.rawX; y = event.rawY; initial = intArrayOf(layout.x, layout.y, layout.width, layout.height); true }
                MotionEvent.ACTION_MOVE -> {
                    val dx = (event.rawX - x).toInt(); val dy = (event.rawY - y).toInt()
                    if (resize) { layout.width = initial[2] + dx; layout.height = initial[3] + dy }
                    else { layout.x = initial[0] + dx; layout.y = initial[1] + dy }
                    constrain(); manager.updateViewLayout(root, layout); true
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    if (resize) getSharedPreferences("quick_conversation_window", MODE_PRIVATE).edit()
                        .putInt("width", layout.width).putInt("height", layout.height).apply()
                    target.performClick(); true
                }
                else -> false
            }
        }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        if (attached) { constrain(); manager.updateViewLayout(root, layout) }
    }
    override fun onDestroy() {
        main.removeCallbacks(recordingTick)
        main.removeCallbacks(appearanceChanged)
        if (::appearancePreferences.isInitialized) appearancePreferences.unregisterOnSharedPreferenceChangeListener(preferenceListener)
        detachWindow()
        if (microphoneService) stopForeground(STOP_FOREGROUND_REMOVE)
        super.onDestroy()
    }

    private fun detachWindow() {
        if (::input.isInitialized && (attached || hostAttached)) windowSession.rememberDraft(renderedKey, input.text.toString())
        menu?.dismiss(); menu = null
        dismissReplyPresentation()
        if (::replyComposer.isInitialized) replyComposer.close()
        renderedBodies.clear()
        closeStickerPanel()
        keyboardPending = false
        pickerWindow = null
        if (::root.isInitialized && root.viewTreeObserver.isAlive)
            root.viewTreeObserver.removeOnWindowFocusChangeListener(windowFocusListener)
        attached = false
        releaseMessageMedia()
        if (current.get() === this) current.clear()
        if (hostAttached) { hostAttached = false; host.detach() }
        if (::root.isInitialized && root.isAttachedToWindow) runCatching { manager.removeView(root) }
    }

    companion object {
        private var current = WeakReference<QuickConversationService>(null)
        private val windowSession = QuickConversationWindowSession(ConversationStore.MAX_DRAFT_CHARS)
        internal const val EXTRA_GENERATION = "quick_dismissal_generation"
        internal fun dismissalGeneration(): Long = windowSession.dismissalGeneration

        internal fun launchIntent(context: Context, requestMicrophone: Boolean = false): Intent {
            val generation = if (current.get()?.attached == true) windowSession.dismissalGeneration else windowSession.requestOpen()
            return Intent(context, QuickConversationPermissionActivity::class.java)
                .putExtra(EXTRA_GENERATION, generation).putExtra("request_microphone", requestMicrophone)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or
                    Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS or Intent.FLAG_ACTIVITY_NO_ANIMATION)
        }

        internal fun startFromHandoff(context: Context, generation: Long): Boolean {
            if (!windowSession.isCurrent(generation)) return false
            if (current.get()?.attached == true) return windowSession.opened(generation)
            context.startService(Intent(context, QuickConversationService::class.java).putExtra(EXTRA_GENERATION, generation))
            return true
        }

        internal fun abandonOpen(generation: Long) = windowSession.abandon(generation)

        internal fun hideForAttachmentPicker(key: String, generation: Long): Boolean {
            val service = current.get() ?: return false
            if (!service.attached || generation != dismissalGeneration() || service.host.state().key != key) return false
            service.pickerWindow?.let { return it.key == key && it.generation == generation }
            service.unfocus()
            service.pickerWindow = PickerWindow(key, generation, service.layout.alpha, service.layout.flags)
            service.layout.alpha = 0f
            service.layout.flags = service.layout.flags or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
            service.syncMessageMedia()
            service.manager.updateViewLayout(service.root, service.layout)
            return true
        }

        internal fun restoreAfterAttachmentPicker(key: String, generation: Long) {
            val service = current.get() ?: return
            val hidden = service.pickerWindow ?: return
            if (!service.attached || hidden.key != key || hidden.generation != generation || generation != dismissalGeneration()) return
            service.pickerWindow = null
            service.layout.alpha = hidden.alpha
            service.layout.flags = hidden.flags or WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
            service.manager.updateViewLayout(service.root, service.layout)
            service.render(service.host.state())
        }

        /** Both pet projections use this entry; opening never brings MainActivity's task forward. */
        internal fun toggle(context: Context): Boolean {
            if (current.get()?.attached == true || windowSession.openPending) {
                dismiss(context)
                return true
            }
            return try { context.startActivity(launchIntent(context)); true }
            catch (error: Exception) {
                windowSession.abandon(windowSession.dismissalGeneration)
                MobileDiagnosticLog.record("quick.open_failed", error.javaClass.simpleName)
                Toast.makeText(context, R.string.ui_quick_unavailable, Toast.LENGTH_SHORT).show()
                false
            }
        }

        internal fun dismiss(context: Context) {
            windowSession.dismiss()
            current.get()?.detachWindow()
            context.stopService(Intent(context, QuickConversationService::class.java))
        }

        internal fun withoutWindow(action: (() -> Unit, () -> Boolean) -> Unit) {
            val service = current.get()
            if (service == null || !service.attached) { action({}, { current.get()?.attached != true }); return }
            // The document picker owns visibility until it returns; don't race its restore.
            if (service.pickerWindow != null) { action({}, { false }); return }
            service.menu?.dismiss()
            service.closeStickerPanel()
            val view = service.root
            val params = service.layout
            val generation = dismissalGeneration()
            val previousAlpha = view.alpha
            val previousWindowAlpha = params.alpha
            val previousTouchFlag = params.flags and WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
            var restored = false
            val sameWindow = { current.get() === service && service.attached && service.root === view &&
                service.layout === params && dismissalGeneration() == generation && view.isAttachedToWindow }
            val restore = {
                if (!restored) {
                    restored = true
                    if (sameWindow()) {
                        params.flags = (params.flags and WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE.inv()) or
                            previousTouchFlag or WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                        params.alpha = previousWindowAlpha
                        view.alpha = previousAlpha
                        service.manager.updateViewLayout(view, params)
                        service.syncMessageMedia()
                    }
                }
            }
            view.alpha = 0f
            service.input.clearFocus()
            service.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(service.input.windowToken, 0)
            // Window alpha, not only View alpha, controls untrusted-overlay touch blocking.
            params.alpha = 0f
            params.flags = params.flags or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
            service.syncMessageMedia()
            try { service.manager.updateViewLayout(view, params) }
            catch (error: Exception) { restore(); throw error }
            val unobstructed = { sameWindow() && params.alpha == 0f && view.alpha == 0f &&
                params.flags and WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE != 0 &&
                params.flags and WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE != 0 }
            var delivered = false
            var commits = 0
            val commitExecutor = java.util.concurrent.Executor { service.main.post(it) }
            lateinit var readinessTimeout: Runnable
            fun deliver(ready: Boolean) {
                if (delivered) return
                delivered = true
                service.main.removeCallbacks(readinessTimeout)
                action(restore, { ready && unobstructed() })
            }
            readinessTimeout = Runnable { deliver(false) }
            fun awaitCommittedDraw() {
                if (!unobstructed() || !view.isHardwareAccelerated) { deliver(false); return }
                val surface = view.rootSurfaceControl
                if (surface == null) { deliver(false); return }
                // Animation callbacks can precede relayout/input publication. Fence real draws instead.
                val scheduled = try {
                    SurfaceControl.Transaction().use { transaction ->
                        transaction.addTransactionCommittedListener(commitExecutor) {
                            if (!delivered) {
                                if (!unobstructed()) deliver(false)
                                else if (++commits == 2) deliver(true)
                                else awaitCommittedDraw()
                            }
                        }
                        surface.applyTransactionOnDraw(transaction)
                    }.also { if (it) view.invalidate() }
                } catch (_: Exception) { false }
                if (!scheduled) deliver(false)
            }
            service.main.postDelayed(readinessTimeout, 1000)
            awaitCommittedDraw()
        }
    }
}
