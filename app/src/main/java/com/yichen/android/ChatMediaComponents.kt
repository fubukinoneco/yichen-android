package com.yichen.android

import android.app.Dialog
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.ImageDecoder
import android.graphics.Rect
import android.graphics.drawable.AnimatedImageDrawable
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.media.MediaPlayer
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import android.view.Window
import android.view.WindowManager
import android.window.OnBackInvokedCallback
import android.window.OnBackInvokedDispatcher
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import java.io.File
import java.io.FileInputStream
import java.io.FileNotFoundException
import java.nio.ByteBuffer
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit

internal data class ChatMediaPayload(val mimeType: String, val bytes: ByteArray? = null, val file: File? = null)
internal class ChatMediaExpiredException : IllegalStateException("mobile.chat_media.expired")
internal data class ChatMediaAvailability(val available: Boolean, val verifiedMimeType: String? = null)
internal data class ChatMediaItem(val descriptor: ChatMediaDescriptor,
    val read: (((Result<ChatMediaPayload>) -> Unit) -> Unit)? = null, val save: ((String?) -> Unit)? = null,
    val availability: (((Result<ChatMediaAvailability>) -> Unit) -> Unit)? = null, val openInSystem: ChatMediaOpenReader? = null) {
    fun hasInlineImage() = descriptor.automaticImage && !descriptor.localReference && read != null &&
        ChatMediaDecoder.supportsImage(descriptor.previewMime)
}

internal fun ChatMessage.localChatMediaDescriptor(): ChatMediaDescriptor? {
    attachment?.let { return ChatMediaDescriptor("${it.responseId}:${it.attachmentId}", it.filename,
        it.documentMime(), it.sizeBytes ?: -1, compactImage = it.memeImageHint, imageHint = it.mediaType == "image") }
    userAttachment?.let { return ChatMediaDescriptor(it.token, it.filename, it.mimeType, it.sizeBytes,
        automaticImage = !it.localReference, localReference = it.localReference, imageHint = it.mediaType == "image") }
    sticker?.let { return ChatMediaDescriptor(it.token, it.filename, it.mimeType, it.sizeBytes, compactImage = true) }
    return null
}

internal class LocalChatMediaInsets(profile: UiDisplayProfile, screenWidthDp: Int) {
    val outer = profile.outerInset + ((screenWidthDp - 840) / 2).coerceAtLeast(0)
    val hubExtra = minOf(profile.spacing(8), (profile.outerInset - 6).coerceAtLeast(0))
    val bubble = profile.spacing(12)
    val userStart = if (screenWidthDp >= 360) profile.spacing(32) else 0
    fun imageWidth(screenWidth: Int, density: Float, fromUser: Boolean): Int {
        fun px(value: Int) = (value * density + .5f).toInt()
        return (screenWidth - 2 * (px(outer) + px(bubble)) + (if (fromUser) -px(userStart) else px(hubExtra))).coerceAtLeast(1)
    }
}

internal class QuickChatMediaPresentation(val displayBounds: () -> Rect, val normalImageWidth: (Int) -> Int,
    val statusTint: Int)

internal fun chatMediaImageSize(available: Int, normalAvailable: Int, screenWidth: Int, screenHeight: Int,
    ordinaryLimit: Int, ratio: Double, compact: Boolean, quick: Boolean): Pair<Int, Int> {
    val width = if (compact) minOf(normalAvailable, (screenWidth / 2 - 1).coerceAtLeast(1)) else normalAvailable
    val limit = if (compact) (screenHeight / 2 - 1).coerceAtLeast(1) else ordinaryLimit
    val height = minOf(limit, (width * ratio).toInt()).coerceAtLeast(1)
    val displayWidth = if (compact) (width * 2 / 3).coerceAtLeast(1) else width
    val displayHeight = if (compact) (height * 2 / 3).coerceAtLeast(1) else height
    if (!quick) return displayWidth to displayHeight
    // Measure the normal chat box first, including the existing sticker cap.
    val quickWidth = (displayWidth / 3).coerceAtLeast(1)
    val quickHeight = (displayHeight / 3).coerceAtLeast(1)
    val fittedWidth = minOf(available, quickWidth)
    val fittedHeight = (quickHeight.toLong() * fittedWidth / quickWidth).toInt().coerceAtLeast(1)
    return fittedWidth to fittedHeight
}

/** Shared local/Human/Server presentation. The owner alone grants and resolves each source. */
internal class ChatMediaContentView(context: Context, private val profile: UiDisplayProfile,
    items: List<ChatMediaItem>, private val currentScope: () -> String?,
    private val presentationVisible: () -> Boolean, private val quick: QuickChatMediaPresentation? = null,
    private val preflightRemotePreview: Boolean = false) : LinearLayout(context) {
    private class Action(val item: ChatMediaItem, val scope: String) {
        @Volatile var pending = true
    }
    private val main = Handler(Looper.getMainLooper())
    private val entries = items.toMutableList()
    private val images = mutableListOf<ChatMediaImageView>()
    private val fallback = mutableSetOf<String>()
    private var details: ChatMediaDetailsDialog? = null
    private var actions: PopupMenu? = null
    private var actionsScope: String? = null
    private var action: Action? = null
    private var released = false
    private var initialized = false
    init { orientation = VERTICAL; tag = "chat:media-content"; render(); initialized = true }
    fun append(item: ChatMediaItem) { check(!released); entries.add(item); render() }
    fun replace(items: List<ChatMediaItem>) { check(!released); entries.clear(); entries.addAll(items); render() }
    private fun render() {
        actions?.dismiss()
        if (action?.item?.let { it !in entries } == true) cancelAction()
        images.forEach { it.release() }; images.clear(); removeAllViews()
        var grid: ChatMediaGrid? = null
        for (item in entries) {
            val descriptor = item.descriptor
            if (descriptor.id !in fallback && item.hasInlineImage()) {
                grid = null
                val view = ChatMediaImageView(context, profile, item, currentScope, presentationVisible, preflightRemotePreview,
                    open = { open(item) }, unsupported = {
                        if (!released && fallback.add(descriptor.id)) post { if (!released) render() }
                    }, quick = quick)
                view.setOnLongClickListener { showActions(it, item) }
                images.add(view)
                addView(view, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
            } else if (quick == null || descriptor.isImage) {
                val group = grid ?: ChatMediaGrid(context, profile).also { addView(it); grid = it }
                group.addView(ChatMediaFileCard(context, profile, descriptor,
                    opensInSystem = !descriptor.isImage && item.openInSystem != null) { open(item) }.apply {
                    setOnLongClickListener { showActions(it, item) }
                })
            }
        }
    }
    private fun open(item: ChatMediaItem) {
        if (item.descriptor.isImage || item.openInSystem == null) showDetails(item) else openInSystem(item)
    }
    private fun canAct(item: ChatMediaItem, scope: String?) = !released && scope != null && currentScope() == scope &&
        presentationVisible() && isAttachedToWindow && windowVisibility == VISIBLE && item in entries

    private fun showDetails(item: ChatMediaItem) {
        if (!canAct(item, currentScope())) return
        cancelAction()
        details?.dismiss()
        val dialog = ChatMediaDetailsDialog(context, profile, item, currentScope) { details = null }
        if (quick == null) {
            dialog.show()
            details = dialog
        } else if (dialog.showOverlay()) {
            details = dialog
        } else {
            Toast.makeText(context, R.string.ui_response_attachment_reference_unavailable, Toast.LENGTH_SHORT).show()
        }
    }
    private fun showActions(anchor: View, item: ChatMediaItem): Boolean {
        val scope = currentScope()
        if (!canAct(item, scope)) return false
        cancelAction()
        actions?.dismiss()
        actionsScope = scope
        val popup = PopupMenu(context, anchor)
        actions = popup
        popup.menu.add(0, 1, 0, if (item.descriptor.isImage || item.openInSystem != null)
            R.string.ui_chat_media_open else R.string.ui_chat_media_details)
        item.save?.let { popup.menu.add(0, 2, 1, R.string.ui_response_attachment_save_as) }
        if (item.openInSystem != null) popup.menu.add(0, 3, 2, if (item.descriptor.isImage)
            R.string.ui_chat_media_open_in_system else R.string.ui_chat_media_details)
        popup.setOnMenuItemClickListener { option ->
            if (!canAct(item, scope)) false
            else when (option.itemId) {
                1 -> { open(item); true }
                2 -> { save(item); true }
                3 -> { if (item.descriptor.isImage) openInSystem(item) else showDetails(item); true }
                else -> false
            }
        }
        popup.setOnDismissListener { if (actions === it) { actions = null; actionsScope = null } }
        popup.show()
        return true
    }
    private fun cancelAction() { action?.pending = false; action = null }
    private fun current(action: Action) = action.pending && canAct(action.item, action.scope)
    private fun withAvailability(item: ChatMediaItem, ready: (Action, String?) -> Unit) {
        val scope = currentScope() ?: return
        if (!canAct(item, scope) || action?.let { it.item === item && current(it) } == true) return
        cancelAction()
        val requested = Action(item, scope)
        action = requested
        var settled = false
        fun settle(result: Result<ChatMediaAvailability>) {
            if (settled || !current(requested)) return
            settled = true
            val receipt = result.getOrNull()
            when {
                receipt == null -> actionFailed(requested, result.exceptionOrNull())
                !receipt.available -> actionFailed(requested, ChatMediaExpiredException())
                else -> ready(requested, receipt.verifiedMimeType)
            }
        }
        val availability = item.availability ?: run { settle(Result.success(ChatMediaAvailability(true))); return }
        try { availability { result -> main.post { settle(result) } } }
        catch (error: Exception) { settle(Result.failure(error)) }
    }
    private fun actionFailed(requested: Action, error: Throwable?) {
        if (!current(requested)) return
        cancelAction()
        val savedNoteProblem = generateSequence(error) { it.cause }.take(8)
            .firstNotNullOfOrNull { savedNoteAttachmentProblem(it.message) }
        toast(savedNoteProblem ?: when {
            requested.item.descriptor.localReference -> R.string.ui_chat_media_reference_expired
            generateSequence(error) { it.cause }.take(8).any { it is ChatMediaExpiredException ||
                it is FileNotFoundException || it.message == "mobile.chat_media.expired" ||
                it.message == "mobile.response_attachment.source_missing" } -> R.string.ui_chat_media_expired
            else -> R.string.ui_chat_media_unavailable
        })
    }
    private fun openInSystem(item: ChatMediaItem) {
        val read = item.openInSystem ?: return
        withAvailability(item) { requested, verifiedMime ->
            val descriptor = verifiedMime?.let { item.descriptor.copy(mimeType = it) } ?: item.descriptor
            try { read({ requested.pending }) { result -> main.post {
                val source = result.getOrNull()
                if (!current(requested)) { source?.close(); return@post }
                if (source == null) { actionFailed(requested, result.exceptionOrNull()); return@post }
                cancelAction()
                try { ChatMediaOpenProvider.view(context, descriptor, source) }
                catch (_: ActivityNotFoundException) { toast(R.string.ui_chat_media_no_viewer) }
                catch (_: Exception) { toast(R.string.ui_chat_media_unavailable) }
            } } } catch (error: Exception) { actionFailed(requested, error) }
        }
    }
    private fun save(item: ChatMediaItem) {
        val save = item.save ?: return
        withAvailability(item) { _, verifiedMime ->
            cancelAction()
            try { save(verifiedMime) } catch (_: Exception) { toast(R.string.ui_chat_media_unavailable) }
        }
    }
    private fun toast(resource: Int) = Toast.makeText(context, resource, Toast.LENGTH_SHORT).show()

    fun syncVisibility() {
        if (released) return
        images.forEach { it.syncVisibility() }
        val scope = currentScope()
        if (action?.let { !current(it) } == true) cancelAction()
        if (!presentationVisible() || scope != actionsScope) actions?.dismiss()
        if (!presentationVisible() || scope == null) details?.dismiss() else details?.checkScope()
    }
    fun remeasureImages() { images.forEach { it.requestLayout() } }
    private fun suspendPresentation() {
        cancelAction(); actions?.dismiss(); images.forEach { it.suspendPixels() }; details?.dismiss(); details = null
    }
    fun release() { if (released) return; released = true; suspendPresentation(); images.forEach { it.release() } }
    override fun onWindowVisibilityChanged(visibility: Int) {
        super.onWindowVisibilityChanged(visibility)
        if (initialized && visibility != VISIBLE) suspendPresentation()
    }
    override fun onVisibilityAggregated(isVisible: Boolean) {
        super.onVisibilityAggregated(isVisible)
        if (initialized) { if (!isVisible) suspendPresentation() else post { syncVisibility() } }
    }
    override fun onDetachedFromWindow() { suspendPresentation(); super.onDetachedFromWindow() }
}

/** Keeps raw row accounting while presenting one contiguous, message-owned media batch. */
internal class ChatMediaMessageGroupView(context: Context, private val profile: UiDisplayProfile,
    val role: MessageRole, val groupKey: String, private val currentScope: () -> String?,
    private val presentationVisible: () -> Boolean) : LinearLayout(context) {
    private val entries = mutableListOf<ChatMediaItem>()
    private var content: ChatMediaContentView? = null
    private var inlineIds: Set<String> = emptySet()
    val recordCount get() = entries.size
    fun findItem(id: String) = entries.singleOrNull { it.descriptor.id == id }

    // Keep original record positions even when a verified item is displayed in the answer.
    fun placeInline(ids: Set<String>) {
        val matched = entries.mapNotNullTo(mutableSetOf()) { it.descriptor.id.takeIf(ids::contains) }
        if (inlineIds == matched) return
        inlineIds = matched
        project()
    }
    private fun project() {
        val remaining = entries.filterNot { it.descriptor.id in inlineIds }
        visibility = if (remaining.isEmpty()) GONE else VISIBLE
        content?.replace(remaining)
    }
    fun append(item: ChatMediaItem) {
        entries.add(item)
        val existing = content
        if (existing == null) {
            content = ChatMediaContentView(context, profile, entries, currentScope, presentationVisible).also {
                addView(it, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
            }
        } else if (inlineIds.isEmpty()) existing.append(item) else project()
    }
    fun removeOldest(): Int {
        val previous = height
        entries.removeAt(0); project()
        measure(MeasureSpec.makeMeasureSpec(width, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED))
        return (previous - measuredHeight).coerceAtLeast(0)
    }
    fun syncVisibility() { content?.syncVisibility() }
    fun release() { content?.release() }
}

/** Exactly three equal columns at the available width, including narrow windows. */
internal class ChatMediaGrid(context: Context, private val profile: UiDisplayProfile) : ViewGroup(context) {
    private val spacing get() = dp(profile.spacing(6))
    init { tag = "chat:media-grid" }
    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val width = MeasureSpec.getSize(widthMeasureSpec)
        val column = ((width - paddingLeft - paddingRight - 2 * spacing) / 3).coerceAtLeast(1)
        var height = paddingTop + paddingBottom
        for (start in 0 until childCount step 3) {
            var row = 0
            for (index in start until minOf(start + 3, childCount)) {
                getChildAt(index).measure(MeasureSpec.makeMeasureSpec(column, MeasureSpec.EXACTLY),
                    MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED))
                row = maxOf(row, getChildAt(index).measuredHeight)
            }
            height += row + if (start == 0) 0 else spacing
        }
        setMeasuredDimension(width, resolveSize(height, heightMeasureSpec))
    }
    override fun onLayout(changed: Boolean, l: Int, t: Int, r: Int, b: Int) {
        var y = paddingTop
        for (start in 0 until childCount step 3) {
            val row = (start until minOf(start + 3, childCount)).maxOf { getChildAt(it).measuredHeight }
            for (index in start until minOf(start + 3, childCount)) {
                val child = getChildAt(index)
                val x = paddingLeft + (index % 3) * (child.measuredWidth + spacing)
                child.layout(x, y, x + child.measuredWidth, y + row)
            }
            y += row + spacing
        }
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
}

internal class ChatMediaFileCard(context: Context, profile: UiDisplayProfile, descriptor: ChatMediaDescriptor,
    opensInSystem: Boolean = false, open: () -> Unit) : LinearLayout(context) {
    init {
        val label = descriptor.nameInTranscript ?: context.getString(
            if (descriptor.compactImage) R.string.ui_chat_media_sticker else R.string.ui_chat_media_image)
        orientation = VERTICAL; gravity = Gravity.CENTER_VERTICAL; tag = "chat:media-file:${descriptor.id}"
        minimumHeight = dp(maxOf(88, profile.touchTarget)); setPadding(dp(8), dp(8), dp(8), dp(8))
        background = GradientDrawable().apply { setColor(Palette.surface); cornerRadius = dp(6).toFloat() }
        addView(ImageView(context).apply {
            setImageResource(if (descriptor.mimeType.startsWith("audio/")) R.drawable.ic_ui_volume else R.drawable.ic_ui_file_text)
            setColorFilter(Palette.muted); importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        }, LayoutParams(dp(22), dp(22)))
        addView(TextView(context).apply {
            text = label; SettingsLayout.text(this, profile, 13); setTextColor(Palette.ink)
            maxLines = 2; ellipsize = TextUtils.TruncateAt.END; setPadding(0, dp(4), 0, 0)
        }, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        if (descriptor.localReference) addView(TextView(context).apply {
            text = "本地引用"; SettingsLayout.text(this, profile, 12); setTextColor(Palette.muted)
        }, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        contentDescription = if (opensInSystem) context.getString(R.string.ui_chat_media_open_label, label) else "$label，查看详情"
        tooltipText = label
        isFocusable = true; isClickable = true; setOnClickListener { open() }
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density + .5f).toInt()
}

internal object ChatMediaDecoder {
    const val MAX_BYTES = 32L * 1024 * 1024
    private const val MAX_PIXELS = 64L * 1024 * 1024
    private val main = Handler(Looper.getMainLooper())
    private val worker = ThreadPoolExecutor(1, 1, 30L, TimeUnit.SECONDS, ArrayBlockingQueue<Runnable>(8),
        { work -> Thread(work, "Yichen-chat-media").apply { isDaemon = true } }, ThreadPoolExecutor.AbortPolicy())
        .apply { allowCoreThreadTimeOut(true) }
    fun supportsImage(mime: String) = ChatMediaMime.canonical(mime).let { it.startsWith("image/") && ImageDecoder.isMimeTypeSupported(it) }
    fun execute(task: () -> Unit, failed: (Throwable) -> Unit) {
        try { worker.execute(task) } catch (error: java.util.concurrent.RejectedExecutionException) { main.post { failed(error) } }
    }
    fun image(payload: ChatMediaPayload, edge: Int, current: () -> Boolean, complete: (Result<Drawable>) -> Unit) {
        execute({
            val result = runCatching {
                check(current()) { "mobile.chat_media.scope_changed" }
                require(supportsImage(payload.mimeType) || ChatMediaMime.generic(payload.mimeType)) { "mobile.chat_media.unsupported" }
                val source = when {
                    payload.bytes != null && payload.file == null -> {
                        require(payload.bytes.size.toLong() in 1..MAX_BYTES)
                        ImageDecoder.createSource(ByteBuffer.wrap(payload.bytes))
                    }
                    payload.file != null && payload.bytes == null -> {
                        if (!payload.file.isFile) throw ChatMediaExpiredException()
                        require(payload.file.length() in 1..MAX_BYTES)
                        ImageDecoder.createSource(payload.file)
                    }
                    else -> error("mobile.chat_media.source_invalid")
                }
                ImageDecoder.decodeDrawable(source) { target, info, _ ->
                    check(current())
                    require(supportsImage(info.mimeType) &&
                        (ChatMediaMime.generic(payload.mimeType) || ChatMediaMime.equivalent(info.mimeType, payload.mimeType)) &&
                        info.size.width > 0 && info.size.height > 0 &&
                        info.size.width <= 32768 && info.size.height <= 32768 &&
                        info.size.width.toLong() * info.size.height <= MAX_PIXELS) { "mobile.chat_media.unsupported" }
                    val ratio = minOf(1.0, edge.toDouble() / maxOf(info.size.width, info.size.height))
                    target.setTargetSize(maxOf(1, (info.size.width * ratio).toInt()), maxOf(1, (info.size.height * ratio).toInt()))
                    target.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                }
            }
            main.post { if (current()) complete(result) else (result.getOrNull() as? AnimatedImageDrawable)?.stop() }
        }, { complete(Result.failure(it)) })
    }
}

private class ChatMediaImageView(context: Context, profile: UiDisplayProfile, private val item: ChatMediaItem,
    private val currentScope: () -> String?, private val presentationVisible: () -> Boolean,
    private val preflightRemotePreview: Boolean,
    open: () -> Unit, private val unsupported: () -> Unit, private val quick: QuickChatMediaPresentation?) : FrameLayout(context),
    ViewTreeObserver.OnScrollChangedListener, ViewTreeObserver.OnGlobalLayoutListener {
    @Volatile private var released = false
    @Volatile private var generation = 0L
    @Volatile private var active = false
    private var boundScope: String? = null
    private var loading = false
    private var readFailed = false
    private var drawing: Drawable? = null
    // A clipped row drops its pixels, not the aspect ratio that positions its neighbours.
    private var measuredRatio = 1.0
    private var initialized = false
    private val image = ImageView(context).apply { scaleType = ImageView.ScaleType.FIT_CENTER; contentDescription = "查看图片" }
    private val state = if (quick == null) TextView(context).apply {
        SettingsLayout.text(this, profile, 13); setTextColor(Palette.muted); gravity = Gravity.CENTER; text = "正在读取图片"
    } else null
    init {
        tag = "chat:media-image:${item.descriptor.id}"
        addView(image, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        state?.let { addView(it, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT)) }
        isClickable = true; isFocusable = true; contentDescription = "查看图片"; setOnClickListener { open() }
        initialized = true
    }
    private fun visibleNow() = !released && currentScope() != null && presentationVisible() && windowVisibility == VISIBLE &&
        isAttachedToWindow && isShown && getGlobalVisibleRect(Rect())
    fun syncVisibility() {
        if (released) return
        val scope = currentScope()
        if (scope != boundScope) {
            boundScope = scope
            invalidateImage()
            updateRatio(1.0)
        }
        if (!visibleNow()) { invalidateImage(); return }
        active = true
        if (drawing != null) return
        if (loading || readFailed || scope == null) return
        loading = true; showState("正在读取图片", R.drawable.ic_ui_clock)
        val ticket = ++generation
        fun current() = !released && active && ticket == generation && currentScope() == scope
        // A remote read can enqueue a transfer. An expired local copy is not a first download.
        val check = item.availability.takeIf { preflightRemotePreview }
        if (check == null) {
            readImage(::current)
            return
        }
        try {
            check { result -> post {
                if (!current()) return@post
                if (!visibleNow()) { invalidateImage(); return@post }
                when (result.getOrNull()?.available) {
                    true -> readImage(::current)
                    false -> readFailure(ChatMediaExpiredException())
                    null -> readFailure(result.exceptionOrNull())
                }
            } }
        } catch (error: Exception) { readFailure(error) }
    }
    private fun readImage(current: () -> Boolean) {
        try { item.read?.invoke { result -> post received@ {
            if (!current()) return@received
            if (!visibleNow()) { invalidateImage(); return@received }
            val payload = result.getOrNull()
            if (payload == null) { readFailure(result.exceptionOrNull()); return@received }
            if (!ChatMediaMime.equivalent(payload.mimeType, item.descriptor.mimeType)) { unsupportedImage(); return@received }
            ChatMediaDecoder.image(payload, 1024, current) { decoded ->
                if (!current()) return@image
                if (!visibleNow()) { invalidateImage(); return@image }
                loading = false
                val value = decoded.getOrNull()
                if (value == null) {
                    val error = decoded.exceptionOrNull()
                    if (error is java.util.concurrent.RejectedExecutionException || error is ChatMediaExpiredException) readFailure(error)
                    else unsupportedImage()
                }
                else {
                    drawing = value
                    if (value.intrinsicWidth > 0 && value.intrinsicHeight > 0)
                        updateRatio(value.intrinsicHeight.toDouble() / value.intrinsicWidth)
                    if (quick != null) {
                        image.clearColorFilter(); image.scaleType = ImageView.ScaleType.FIT_CENTER
                        contentDescription = "查看图片"; tooltipText = null
                    } else stateDescription = null
                    image.setImageDrawable(value); state?.visibility = GONE
                    (value as? AnimatedImageDrawable)?.start()
                }
            }
        } } } catch (error: Exception) { readFailure(error) }
    }
    private fun readFailure(error: Throwable?) {
        loading = false; readFailed = true
        val expired = generateSequence(error) { it.cause }.take(8).any {
            it is ChatMediaExpiredException || it.message == "mobile.chat_media.expired"
        }
        showState(context.getString(if (expired) R.string.ui_chat_media_expired else R.string.ui_chat_media_image_unavailable),
            R.drawable.ic_ui_info)
    }
    private fun unsupportedImage() {
        loading = false
        if (quick == null) unsupported() else {
            readFailed = true
            showState("此图片格式无法预览", R.drawable.ic_ui_info)
        }
    }
    private fun showState(label: String, icon: Int) {
        if (quick == null) {
            state?.visibility = VISIBLE
            state?.text = label
            stateDescription = label
        } else {
            image.scaleType = ImageView.ScaleType.CENTER_INSIDE
            image.setColorFilter(quick.statusTint)
            image.setImageResource(icon)
            contentDescription = label
            tooltipText = label
        }
    }
    private fun updateRatio(value: Double) {
        if (measuredRatio == value) return
        measuredRatio = value
        requestLayout()
    }
    private fun invalidateImage() {
        if (!active) return
        active = false; generation++; loading = false; readFailed = false
        (drawing as? AnimatedImageDrawable)?.stop()
        image.setImageDrawable(null); drawing = null
    }
    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val available = MeasureSpec.getSize(widthMeasureSpec).coerceAtLeast(1)
        val metrics = resources.displayMetrics
        val frame = quick?.displayBounds?.invoke() ?: Rect().also { getWindowVisibleDisplayFrame(it) }
        val screenWidth = frame.width().takeIf { it > 0 } ?: metrics.widthPixels
        val screenHeight = frame.height().takeIf { it > 0 } ?: metrics.heightPixels
        val normalAvailable = quick?.normalImageWidth?.invoke(screenWidth) ?: available
        val (displayWidth, displayHeight) = chatMediaImageSize(available, normalAvailable, screenWidth, screenHeight,
            (320 * metrics.density).toInt(), measuredRatio, item.descriptor.compactImage, quick != null)
        super.onMeasure(MeasureSpec.makeMeasureSpec(displayWidth, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(displayHeight, MeasureSpec.EXACTLY))
    }
    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        if (released) return
        viewTreeObserver.addOnScrollChangedListener(this); viewTreeObserver.addOnGlobalLayoutListener(this); post { syncVisibility() }
    }
    override fun onScrollChanged() { syncVisibility() }
    override fun onGlobalLayout() { syncVisibility() }
    override fun onWindowVisibilityChanged(visibility: Int) {
        super.onWindowVisibilityChanged(visibility)
        if (initialized) { if (visibility != VISIBLE) invalidateImage() else post { syncVisibility() } }
    }
    override fun onVisibilityAggregated(isVisible: Boolean) {
        super.onVisibilityAggregated(isVisible)
        if (initialized) { if (!isVisible) suspendPixels() else post { syncVisibility() } }
    }
    override fun onDetachedFromWindow() {
        if (viewTreeObserver.isAlive) { viewTreeObserver.removeOnScrollChangedListener(this); viewTreeObserver.removeOnGlobalLayoutListener(this) }
        suspendPixels(); super.onDetachedFromWindow()
    }
    fun suspendPixels() { invalidateImage() }
    fun release() {
        if (released) return
        released = true; suspendPixels()
        if (viewTreeObserver.isAlive) { viewTreeObserver.removeOnScrollChangedListener(this); viewTreeObserver.removeOnGlobalLayoutListener(this) }
    }
}

internal class ChatMediaDetailsDialog(context: Context, private val profile: UiDisplayProfile, private val item: ChatMediaItem,
    private val currentScope: () -> String?, private val closed: () -> Unit = {}) : Dialog(context) {
    private val scope = currentScope()
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var generation = 0L
    @Volatile private var stopped = false
    private var drawing: Drawable? = null
    private var player: MediaPlayer? = null
    // A player instance exists before prepareAsync permits playback or position queries.
    private var playerPrepared = false
    private var audioCache: File? = null
    private var preparing = false
    private var seeking = false
    private val state = TextView(context).apply {
        tag = "chat:media-state"; SettingsLayout.text(this, profile, 13); setTextColor(Palette.muted)
        accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
    }
    private var saveButton: View? = null
    private val preview = ScrollView(context)
    private val imageSlot = FrameLayout(context).apply { visibility = View.GONE }
    private val fullImage = FrameLayout(context).apply {
        tag = "chat:media-fullscreen"; visibility = View.GONE; setBackgroundColor(Color.BLACK)
    }
    private val image = ImageView(context).apply {
        tag = "chat:media-preview-image"; scaleType = ImageView.ScaleType.FIT_CENTER; isFocusable = true
        contentDescription = context.getString(R.string.ui_chat_media_expand); tooltipText = contentDescription
        setOnClickListener { if (current() && drawing != null) fullscreen(fullImage.visibility != View.VISIBLE) }
    }
    private val goBack = OnBackInvokedCallback { if (fullImage.visibility == View.VISIBLE) fullscreen(false) else cancel() }
    private val audio = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
    private val play = ChatChrome.icon(context, profile, android.R.drawable.ic_media_play, "播放音频").apply { tag = "chat:media-play"; isEnabled = false }
    private val seek = SeekBar(context).apply { max = 1000; contentDescription = "播放进度"; isEnabled = false }
    private val time = TextView(context).apply { SettingsLayout.text(this, profile, 12); setTextColor(Palette.muted) }
    private val pulse = object : Runnable {
        override fun run() {
            if (!current()) { dismiss(); return }
            preparedPlayer()?.let { value -> runCatching {
                if (!seeking && value.duration > 0) seek.progress = (value.currentPosition.toLong() * 1000 / value.duration).toInt()
                time.text = "${duration(value.currentPosition)} / ${duration(value.duration)}"
            }.onFailure { releasePlayer(); state.text = "此音频暂时无法播放" } }
            main.postDelayed(this, 250)
        }
    }
    init {
        requestWindowFeature(Window.FEATURE_NO_TITLE)
        window?.setBackgroundDrawableResource(android.R.color.transparent)
        val content = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL; tag = "chat:media-detail"; setPadding(dp(16), dp(12), dp(16), dp(16)); setBackgroundColor(Palette.background)
        }
        val title = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.TOP }
        title.addView(TextView(context).apply {
            text = item.descriptor.displayName; SettingsLayout.text(this, profile, 16); setTextColor(Palette.ink); setTextIsSelectable(true)
        }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        title.addView(ChatChrome.icon(context, profile, R.drawable.ic_ui_x, "关闭").apply { setOnClickListener { dismiss() } })
        content.addView(title)
        val edge = minOf(context.resources.displayMetrics.heightPixels * 2 / 3, context.resources.displayMetrics.widthPixels)
        imageSlot.addView(image, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        content.addView(imageSlot, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, edge))
        audio.addView(LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; addView(play)
            addView(time, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        })
        audio.addView(seek, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(48)))
        content.addView(audio)
        content.addView(TextView(context).apply {
            text = listOf(item.descriptor.mimeType, if (item.descriptor.byteLength >= 0)
                android.text.format.Formatter.formatFileSize(context, item.descriptor.byteLength)
                else context.getString(R.string.ui_response_attachment_size_unknown)).joinToString(" · ")
            SettingsLayout.text(this, profile, 12); setTextColor(Palette.muted); setPadding(0, dp(8), 0, dp(8))
        })
        if (item.descriptor.localReference) content.addView(TextView(context).apply {
            text = "本地原文件 · 未上传副本\n读取以原文件权限为准；修改需另有文件夹授权。" +
                if (item.save == null) "\n此文件超过本地另存上限或大小未知。" else ""
            SettingsLayout.text(this, profile, 12); setTextColor(Palette.muted); setPadding(0, 0, 0, dp(8))
        })
        content.addView(state)
        item.save?.let { save -> content.addView(ChatChrome.icon(context, profile, android.R.drawable.ic_menu_save,
            context.getString(R.string.ui_response_attachment_save_as)).apply {
            saveButton = this
            tag = "chat:media-save"
            setOnClickListener { button ->
                if (!button.isEnabled) return@setOnClickListener
                if (!current()) dismiss()
                else checkAvailability { verifiedMime ->
                    dismiss()
                    try { save(verifiedMime) }
                    catch (_: Exception) { Toast.makeText(context, R.string.ui_chat_media_save_failed, Toast.LENGTH_SHORT).show() }
                }
            }
        }) }
        preview.addView(content)
        fullImage.addView(ChatChrome.icon(context, profile, R.drawable.ic_ui_arrow_left,
            context.getString(R.string.ui_chat_media_exit_fullscreen)).apply {
            tag = "chat:media-exit-fullscreen"
            imageTintList = ColorStateList.valueOf(Color.WHITE); setBackgroundColor(0xCC202124.toInt())
            setOnClickListener { fullscreen(false) }
        }, FrameLayout.LayoutParams(dp(maxOf(48, profile.touchTarget)), dp(maxOf(48, profile.touchTarget)), Gravity.TOP or Gravity.START))
        setContentView(FrameLayout(context).apply {
            addView(preview, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            addView(fullImage, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        })
        play.setOnClickListener {
            if (!current()) { dismiss(); return@setOnClickListener }
            preparedPlayer()?.let { value -> runCatching {
                if (value.isPlaying) { value.pause(); play.contentDescription = "播放音频"; play.setImageResource(android.R.drawable.ic_media_play) }
                else { value.start(); play.contentDescription = "暂停音频"; play.setImageResource(android.R.drawable.ic_media_pause) }
            }.onFailure { releasePlayer(); state.text = "此音频暂时无法播放" } }
        }
        seek.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onStartTrackingTouch(view: SeekBar) { seeking = preparedPlayer() != null }
            override fun onStopTrackingTouch(view: SeekBar) {
                seeking = false
                preparedPlayer()?.let { value -> runCatching { value.seekTo((value.duration.toLong() * view.progress / 1000).toInt()) }
                    .onFailure { releasePlayer(); state.text = "此音频暂时无法播放" } }
            }
            override fun onProgressChanged(view: SeekBar, progress: Int, fromUser: Boolean) {}
        })
    }
    private fun current() = !stopped && isShowing && scope != null && currentScope() == scope
    private fun preparedPlayer() = player?.takeIf { playerPrepared && current() }
    fun checkScope() { if (currentScope() != scope) dismiss() }
    fun showOverlay(): Boolean {
        val overlay = window ?: return false
        if (!Settings.canDrawOverlays(context)) return false
        overlay.setType(WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY)
        return try { show(); true }
        catch (error: RuntimeException) {
            if (error !is WindowManager.BadTokenException && error !is SecurityException) throw error
            stopPresentation()
            MobileDiagnosticLog.record("quick.media_preview_failed", error.javaClass.simpleName)
            false
        }
    }
    override fun onStart() {
        super.onStart(); stopped = false
        layoutPreviewWindow(false)
        onBackInvokedDispatcher.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, goBack)
        main.post(pulse); load()
    }
    private fun layoutPreviewWindow(full: Boolean) {
        val match = ViewGroup.LayoutParams.MATCH_PARENT
        window?.setLayout(if (full) match else (context.resources.displayMetrics.widthPixels - dp(24)).coerceAtLeast(dp(200)),
            if (full) match else ViewGroup.LayoutParams.WRAP_CONTENT)
    }
    private fun fullscreen(full: Boolean) {
        if ((fullImage.visibility == View.VISIBLE) == full) return
        (image.parent as ViewGroup).removeView(image)
        (if (full) fullImage else imageSlot).addView(image, 0,
            FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        image.contentDescription = context.getString(if (full) R.string.ui_chat_media_exit_fullscreen else R.string.ui_chat_media_expand)
        image.tooltipText = image.contentDescription
        preview.visibility = if (full) View.GONE else View.VISIBLE
        fullImage.visibility = if (full) View.VISIBLE else View.GONE
        layoutPreviewWindow(full)
    }
    private fun load() {
        checkAvailability { loadPreview() }
    }
    private fun checkAvailability(ready: (String?) -> Unit) {
        val check = item.availability ?: run { ready(null); return }
        state.text = "正在读取"
        updateSaveAvailability(blockedBy = state.text)
        val ticket = ++generation
        try { check { result -> main.post {
            if (!current() || ticket != generation) return@post
            val receipt = result.getOrNull()
            when {
                receipt == null -> unavailable(result.exceptionOrNull())
                !receipt.available -> unavailable(ChatMediaExpiredException())
                else -> { updateSaveAvailability(blockedBy = null); state.text = ""; ready(receipt.verifiedMimeType) }
            }
        } } } catch (error: Exception) { unavailable(error) }
    }
    private fun updateSaveAvailability(blockedBy: CharSequence?) {
        saveButton?.apply { isEnabled = blockedBy == null; stateDescription = blockedBy }
    }
    private fun unavailable(error: Throwable?) {
        val savedNoteProblem = generateSequence(error) { it.cause }.take(8)
            .firstNotNullOfOrNull { savedNoteAttachmentProblem(it.message) }
        val expired = generateSequence(error) { it.cause }.take(8).any {
            it is ChatMediaExpiredException || it.message == "mobile.chat_media.expired"
        }
        state.setText(savedNoteProblem ?: when {
            item.descriptor.localReference -> R.string.ui_chat_media_reference_expired
            expired -> R.string.ui_chat_media_expired
            saveButton != null -> R.string.ui_chat_media_save_source_unavailable
            else -> R.string.ui_chat_media_unavailable
        })
        updateSaveAvailability(blockedBy = state.text)
        (drawing as? AnimatedImageDrawable)?.stop(); drawing = null
        fullscreen(false)
        image.setImageDrawable(null); imageSlot.visibility = View.GONE
        releasePlayer(); audio.visibility = View.GONE
    }
    private fun loadPreview() {
        val mime = item.descriptor.previewMime
        if (!ChatMediaDecoder.supportsImage(mime) && !mime.startsWith("audio/")) {
            state.text = if (item.descriptor.isImage) "此图片格式无法预览" else ""; return
        }
        val read = item.read ?: run { state.text = "当前无法预览原始文件"; return }
        state.text = "正在读取"
        val ticket = ++generation
        try { read { result -> main.post received@ {
            if (!current() || ticket != generation) return@received
            val payload = result.getOrNull()
            if (payload == null) { unavailable(result.exceptionOrNull()); return@received }
            if (!ChatMediaMime.equivalent(payload.mimeType, item.descriptor.mimeType)) { state.text = "暂时无法预览原始文件"; return@received }
            if (mime.startsWith("audio/")) prepareAudio(payload, ticket)
            else ChatMediaDecoder.image(payload, 2048, { current() && generation == ticket }) { decoded ->
                if (!current() || ticket != generation) return@image
                val value = decoded.getOrNull()
                if (value == null) {
                    if (decoded.exceptionOrNull() is ChatMediaExpiredException) unavailable(decoded.exceptionOrNull())
                    else state.text = "此图片格式无法预览"
                }
                else { drawing = value; image.setImageDrawable(value); imageSlot.visibility = View.VISIBLE; state.text = ""; (value as? AnimatedImageDrawable)?.start() }
            }
        } } } catch (error: Exception) { unavailable(error) }
    }
    private fun prepareAudio(payload: ChatMediaPayload, ticket: Long) {
        if (preparing || player != null) return
        preparing = true
        ChatMediaDecoder.execute({
            var temporary: File? = null
            val prepared = runCatching {
                check(current() && generation == ticket)
                when {
                    payload.file != null && payload.bytes == null -> payload.file.also {
                        if (!it.isFile) throw ChatMediaExpiredException()
                        require(it.length() in 1..ChatMediaDecoder.MAX_BYTES)
                    }
                    payload.bytes != null && payload.file == null -> {
                        require(payload.bytes.size.toLong() in 1..ChatMediaDecoder.MAX_BYTES)
                        File.createTempFile("chat-audio-", ".bin", context.cacheDir).also { file ->
                            temporary = file; file.outputStream().use { it.write(payload.bytes) }
                        }
                    }
                    else -> error("mobile.chat_media.source_invalid")
                }
            }
            main.post {
                if (!current() || ticket != generation) { temporary?.delete(); return@post }
                val file = prepared.getOrNull()
                if (file == null) {
                    preparing = false
                    temporary?.delete()
                    if (prepared.exceptionOrNull() is ChatMediaExpiredException) unavailable(prepared.exceptionOrNull())
                    else state.text = "此音频暂时无法播放"
                    return@post
                }
                audioCache = temporary
                val value = MediaPlayer(); player = value
                try {
                    FileInputStream(file).use { value.setDataSource(it.fd) }
                    value.setOnPreparedListener {
                        if (player !== value) return@setOnPreparedListener
                        if (!current() || ticket != generation) { releasePlayer(); return@setOnPreparedListener }
                        playerPrepared = true; preparing = false
                        audio.visibility = View.VISIBLE; play.isEnabled = true; seek.isEnabled = true
                        state.text = ""; time.text = "0:00 / ${duration(value.duration)}"
                    }
                    value.setOnCompletionListener {
                        if (ticket == generation && preparedPlayer() === value) {
                            play.setImageResource(android.R.drawable.ic_media_play); play.contentDescription = "播放音频"
                        }
                    }
                    value.setOnErrorListener { _, _, _ ->
                        if (player === value) {
                            val showError = current() && ticket == generation
                            releasePlayer()
                            if (showError) state.text = "此音频格式无法播放"
                        }
                        true
                    }
                    value.prepareAsync()
                } catch (_: Exception) { releasePlayer(); if (current() && ticket == generation) state.text = "此音频格式无法播放" }
            }
        }, { if (current() && ticket == generation) { preparing = false; state.text = "此音频暂时无法播放" } })
    }
    private fun releasePlayer() {
        playerPrepared = false; preparing = false; seeking = false
        val value = player; player = null
        play.isEnabled = false; seek.isEnabled = false
        play.setImageResource(android.R.drawable.ic_media_play); play.contentDescription = "播放音频"
        try {
            value?.let {
                it.setOnPreparedListener(null); it.setOnCompletionListener(null); it.setOnErrorListener(null)
                runCatching { it.reset() }; it.release()
            }
        } finally { audioCache?.delete(); audioCache = null }
    }
    private fun stopPresentation() {
        stopped = true; generation++; main.removeCallbacks(pulse); (drawing as? AnimatedImageDrawable)?.stop(); image.setImageDrawable(null); drawing = null
        releasePlayer()
    }
    override fun onStop() {
        onBackInvokedDispatcher.unregisterOnBackInvokedCallback(goBack)
        fullscreen(false)
        stopPresentation(); super.onStop(); closed()
    }
    private fun duration(value: Int): String { val seconds = value.coerceAtLeast(0) / 1000; return "${seconds / 60}:${(seconds % 60).toString().padStart(2, '0')}" }
    private fun dp(value: Int) = (value * context.resources.displayMetrics.density + .5f).toInt()
}
