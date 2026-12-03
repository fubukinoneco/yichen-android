package com.yichen.android

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.PointF
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.drawable.AnimatedImageDrawable
import android.graphics.drawable.Drawable
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import android.text.TextUtils
import android.util.TypedValue
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.ViewGroup
import java.lang.ref.WeakReference
import java.io.FileInputStream
import java.io.OutputStream
import java.util.concurrent.Executors
import java.util.concurrent.Future
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.roundToInt

internal object MobilePetPresentation {
    private val sizes = mapOf(50 to 80, 75 to 88, 100 to 96, 125 to 112, 150 to 128)
    fun size(percent: Int): Int = sizes.getValue(percent)
    val breathingDurations = longArrayOf(900, 500, 500, 600, 600, 1100)
    fun frameDelay(column: Int, mode: MobilePetPowerMode): Long? = when (mode) {
        MobilePetPowerMode.PERFORMANCE -> breathingDurations[column]
        MobilePetPowerMode.SAVER -> breathingDurations[column] * 2
        MobilePetPowerMode.STILL -> null
    }
    const val BUBBLE_DURATION_MS = 6000L
    const val MAX_REPLY_CHARS = 160

    fun destination(width: Int, height: Int): RectF {
        val scale = minOf(width.coerceAtLeast(0) / 192f, height.coerceAtLeast(0) / 208f)
        val w = 192f * scale
        val h = 208f * scale
        return RectF((width - w) / 2f, (height - h) / 2f, (width + w) / 2f, (height + h) / 2f)
    }

    fun clampedPosition(parentWidth: Int, parentHeight: Int, width: Int, height: Int,
        x: Float, y: Float, inset: Int = 0): PointF {
        fun coordinate(parent: Int, child: Int, value: Float): Float {
            val maximum = (parent - child - inset).coerceAtLeast(0).toFloat()
            val minimum = inset.coerceAtLeast(0).toFloat().coerceAtMost(maximum)
            return (if (value.isFinite()) value else minimum).coerceIn(minimum, maximum)
        }
        return PointF(coordinate(parentWidth, width, x), coordinate(parentHeight, height, y))
    }

    data class BubbleSpace(val bounds: RectF, val above: Boolean = false)

    fun bubbleSpace(parentWidth: Int, parentHeight: Int, sprite: RectF,
        preferredWidth: Int, preferredHeight: Int, minimumHeight: Int, inset: Int, gap: Int): BubbleSpace? {
        val width = minOf(preferredWidth, parentWidth - inset * 2)
        if (width <= 0 || minimumHeight <= 0) return null
        val left = (sprite.centerX() - width / 2f).coerceIn(inset.toFloat(),
            (parentWidth - inset - width).toFloat())
        val above = (sprite.top - gap - inset).toInt().coerceAtLeast(0)
        val below = (parentHeight - inset - sprite.bottom - gap).toInt().coerceAtLeast(0)
        val useAbove = above >= preferredHeight || (below < preferredHeight && above >= below)
        val verticalHeight = if (useAbove) above else below
        if (verticalHeight >= minimumHeight) {
            val height = minOf(preferredHeight, verticalHeight)
            val top = if (useAbove) sprite.top - gap - height else sprite.bottom + gap
            return BubbleSpace(RectF(left, top, left + width, top + height), useAbove)
        }
        val leftWidth = (sprite.left - gap - inset).toInt().coerceAtLeast(0)
        val rightWidth = (parentWidth - inset - sprite.right - gap).toInt().coerceAtLeast(0)
        val sideWidth = minOf(preferredWidth, maxOf(leftWidth, rightWidth))
        val height = minOf(preferredHeight, parentHeight - inset * 2)
        if (sideWidth <= 0 || height < minimumHeight) return null
        val sideLeft = if (leftWidth > rightWidth) sprite.left - gap - sideWidth else sprite.right + gap
        val top = (sprite.centerY() - height / 2f).coerceIn(inset.toFloat(),
            (parentHeight - inset - height).toFloat())
        return BubbleSpace(RectF(sideLeft, top, sideLeft + sideWidth, top + height))
    }

    fun replyPreview(parts: List<String>): String? {
        val value = parts.filter { it.isNotBlank() }.joinToString("\n")
        if (value.isBlank()) return null
        if (value.length <= MAX_REPLY_CHARS) return value
        val end = if (value[MAX_REPLY_CHARS - 1].isHighSurrogate()) MAX_REPLY_CHARS - 1 else MAX_REPLY_CHARS
        return value.take(end) + "\u2026"
    }
}

/** The original attachment owner supplies bounded, scope-checked decoding; no path or save grant is exposed. */
internal data class MobilePetReplyMedia(val id: String, val description: String,
    val load: (Int, () -> Boolean, (Result<Drawable>) -> Unit) -> Unit)

internal data class MobilePetReply(val responseId: String, val sessionId: String, val authScope: String,
    val generation: Long, val createdAtMs: Long, val text: String, val media: MobilePetReplyMedia? = null)

/** Ephemeral display events only. Never a message store or a model/voice entry point. */
internal class MobilePetReplyEvents {
    private var generation = 0L
    private var pending: MobilePetReply? = null
    fun peek(): MobilePetReply? = pending
    fun clear() { pending = null }

    fun offer(responseId: String, sessionId: String, authScope: String, parts: List<String>,
        now: Long, foreground: Boolean, observerAttached: Boolean, selectedSessionId: String,
        media: MobilePetReplyMedia? = null) {
        if (!foreground || !observerAttached || sessionId != selectedSessionId ||
            responseId.isBlank() || sessionId.isBlank() || authScope.isBlank()) return
        val text = MobilePetPresentation.replyPreview(parts) ?: if (media != null) "" else return
        pending = MobilePetReply(responseId, sessionId, authScope, ++generation, now, text, media)
    }
}

internal class MobilePetReplyConsumer {
    private var generation = 0L
    fun accept(reply: MobilePetReply?, sessionId: String, authScope: String, visible: Boolean, now: Long): MobilePetReply? {
        if (reply == null || reply.generation <= generation) return null
        generation = reply.generation
        if (!visible || reply.sessionId != sessionId || authScope.isBlank() || reply.authScope != authScope ||
            now - reply.createdAtMs !in 0 until MobilePetPresentation.BUBBLE_DURATION_MS) return null
        return reply
    }
}

/** One original standing row, with no animation callback at all in the still mode. */
internal class MobilePetView(context: Context) : View(context) {
    private val handler = Handler(Looper.getMainLooper())
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val bubblePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Palette.surface }
    private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Palette.divider; style = Paint.Style.STROKE; strokeWidth = dp(1).toFloat()
    }
    private val textPaint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { color = Palette.ink }
    private val spriteRect = RectF()
    private val bubbleRect = RectF()
    private var atlas: Bitmap? = null
    private var source: MobilePetSource? = MobilePetSource("builtin", "")
    private var attached = false
    private var loading = false
    private var pendingDecode: Future<*>? = null
    private var generation = 0
    private var enabledByUser = false
    private var foregroundVisible = false
    private var powerMode = MobilePetPowerMode.PERFORMANCE
    private var breathingColumn = 0
    private var step: Runnable? = null
    private var bubbleExpiry: Runnable? = null
    private var bubbleText: String? = null
    private var bubbleMedia: MobilePetReplyMedia? = null
    private var bubbleImage: Drawable? = null
    private val bubbleImageRect = RectF()
    private var bubbleLayout: StaticLayout? = null
    private var bubbleGeneration = 0L
    private var spriteSize = dp(MobilePetPresentation.size(100))
    private val bubblePadding = dp(10)
    private var draggable = false
    private var dragPointer = -1
    private var downRawX = 0f
    private var downRawY = 0f
    private var downX = 0f
    private var downY = 0f
    private var dragging = false
    private var dragFrame: Runnable? = null
    private val touchSlop = ViewConfiguration.get(context).scaledTouchSlop
    private var doubleTapAction: (() -> Unit)? = null
    private var holdAction: (() -> Unit)? = null
    private var holdTask: Runnable? = null
    private val holdMillis = 2_000L
    private var doubleTapPending = false
    private val tapDetector = GestureDetector(context, object : GestureDetector.SimpleOnGestureListener() {
        override fun onDown(event: MotionEvent) = true
        override fun onSingleTapConfirmed(event: MotionEvent): Boolean {
            if (doubleTapAction != null && usable()) performClick()
            return true
        }
        override fun onDoubleTap(event: MotionEvent): Boolean {
            doubleTapPending = true
            return true
        }
        override fun onDoubleTapEvent(event: MotionEvent): Boolean {
            // The second DOWN is not yet a tap: it may become a drag.
            if (event.actionMasked == MotionEvent.ACTION_UP) {
                val activate = doubleTapPending && !dragging && dragPointer != -1 && usable()
                doubleTapPending = false
                if (activate) doubleTapAction?.invoke()
            }
            return true
        }
    }, handler).apply { setIsLongpressEnabled(false) }
    private var placedX: Float? = null
    private var placedY: Float? = null
    private var availableWidth = 0
    private var availableHeight = 0
    private val layoutOrigin = PointF()
    private val visualBounds = RectF()
    private var parentView: ViewGroup? = null
    private var windowViewport: PointF? = null
    private var windowGeometryListener: (() -> Unit)? = null
    private val parentLayoutListener = OnLayoutChangeListener { _, left, top, right, bottom, oldLeft, oldTop, oldRight, oldBottom ->
        if (right - left != oldRight - oldLeft || bottom - top != oldBottom - oldTop) clampToParent()
    }
    val isPlaying: Boolean get() = step != null
    val hasReply: Boolean get() = bubbleText != null || bubbleMedia != null

    fun setPowerMode(value: MobilePetPowerMode) {
        if (powerMode == value) return
        powerMode = value
        stopBreathing()
        startBreathing()
        invalidate()
    }

    fun setWindowViewport(width: Int, height: Int, onGeometryChanged: () -> Unit) {
        windowViewport = PointF(width.coerceAtLeast(1).toFloat(), height.coerceAtLeast(1).toFloat())
        windowGeometryListener = onGeometryChanged
        draggable = true
        clampToParent()
    }

    fun windowBounds() = RectF(visualBounds)

    fun windowPlacement(): PointF? {
        if (windowViewport == null || availableWidth <= 0 || availableHeight <= 0) return null
        val x = placedX ?: return null
        val y = placedY ?: return null
        return PointF(x, y)
    }

    fun restoreWindowPlacement(value: PointF) {
        if (!value.x.isFinite() || !value.y.isFinite()) return
        placedX = value.x; placedY = value.y
        clampToParent()
    }

    init {
        tag = "pet:xiaochen"
        contentDescription = context.getString(R.string.ui_pet_name)
        isClickable = true
        isFocusable = true
        setDisplayProfile(UiDisplayProfile.resolve(100))
    }

    private fun usable() = attached && enabledByUser && foregroundVisible && windowVisibility == VISIBLE && isShown &&
        source?.current?.invoke() == true

    fun setSource(value: MobilePetSource?) {
        val changed = source?.key != value?.key || source?.file != value?.file || source?.sha256 != value?.sha256
        source = value
        if (changed || value == null) release()
        contentDescription = if (hasReply) context.getString(R.string.ui_pet_selected_reply_accessibility, petName(),
            listOfNotNull(bubbleText, bubbleMedia?.description).joinToString("\n"))
            else petName()
        if (usable()) load()
    }

    private fun petName() = source?.name?.takeIf { it.isNotBlank() } ?: context.getString(R.string.ui_pet_name)

    fun setDisplayProfile(profile: UiDisplayProfile) {
        spriteSize = dp(MobilePetPresentation.size(profile.percent))
        textPaint.textSize = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP,
            profile.font(13), resources.displayMetrics)
        updateGeometry()
        requestLayout()
        invalidate()
        windowGeometryListener?.invoke()
    }

    fun setDraggable(enabled: Boolean) {
        cancelDragUpdate()
        cancelTapGesture()
        draggable = enabled
        dragPointer = -1
        dragging = false
        if (enabled) clampToParent()
    }

    fun setOnDoubleTapListener(action: (() -> Unit)?) {
        cancelTapGesture()
        doubleTapAction = action
    }

    fun setOnHoldListener(action: (() -> Unit)?) {
        cancelTapGesture()
        holdAction = action
    }

    fun setForegroundVisible(visible: Boolean) {
        if (foregroundVisible == visible) return
        foregroundVisible = visible
        if (usable()) load() else release()
    }

    fun setPresentationEnabled(enabled: Boolean) {
        enabledByUser = enabled
        visibility = if (enabled) VISIBLE else GONE
        if (usable()) load() else release()
    }

    fun showReply(reply: MobilePetReply): Boolean {
        if (!usable() || (reply.text.isBlank() && reply.media == null) ||
            SystemClock.elapsedRealtime() - reply.createdAtMs !in 0 until MobilePetPresentation.BUBBLE_DURATION_MS) return false
        // Replace the envelope once: clearing first briefly moved the outside window to the sprite-only edge.
        bubbleExpiry?.let { handler.removeCallbacks(it) }
        releaseBubbleImage()
        bubbleText = MobilePetPresentation.replyPreview(listOf(reply.text))
        bubbleMedia = reply.media
        val token = ++bubbleGeneration
        contentDescription = context.getString(R.string.ui_pet_selected_reply_accessibility, petName(),
            listOfNotNull(bubbleText, reply.media?.description).joinToString("\n"))
        updateGeometry()
        requestLayout()
        invalidate()
        windowGeometryListener?.invoke()
        bubbleExpiry = Runnable { if (bubbleGeneration == token) clearReply() }.also {
            handler.postDelayed(it, MobilePetPresentation.BUBBLE_DURATION_MS -
                (SystemClock.elapsedRealtime() - reply.createdAtMs).coerceAtLeast(0L))
        }
        reply.media?.let { media ->
            val current = { usable() && bubbleGeneration == token && bubbleMedia === media &&
                SystemClock.elapsedRealtime() - reply.createdAtMs in 0 until MobilePetPresentation.BUBBLE_DURATION_MS }
            try { media.load(dp(180), current) { result -> handler.post {
                if (!current()) return@post
                result.getOrNull()?.let { image ->
                    bubbleImage = image; image.callback = this
                    updateGeometry(); requestLayout(); invalidate(); windowGeometryListener?.invoke()
                    (image as? AnimatedImageDrawable)?.start()
                }
            } } } catch (_: Exception) { /* The original attachment remains available in the conversation. */ }
        }
        return true
    }

    fun clearReply() {
        bubbleGeneration++
        bubbleExpiry?.let { handler.removeCallbacks(it) }
        bubbleExpiry = null
        if (!hasReply) return
        bubbleText = null
        bubbleMedia = null
        releaseBubbleImage()
        bubbleLayout = null
        bubbleRect.setEmpty()
        contentDescription = petName()
        updateGeometry()
        requestLayout()
        invalidate()
        windowGeometryListener?.invoke()
    }

    private fun releaseBubbleImage() {
        (bubbleImage as? AnimatedImageDrawable)?.stop()
        bubbleImage?.callback = null
        bubbleImage = null; bubbleImageRect.setEmpty()
    }

    override fun verifyDrawable(who: Drawable) = who === bubbleImage || super.verifyDrawable(who)

    private fun startBreathing() {
        if (!usable() || atlas == null || step != null || powerMode == MobilePetPowerMode.STILL) return
        val delay = MobilePetPresentation.frameDelay(breathingColumn, powerMode) ?: return
        val token = generation
        step = Runnable {
            step = null
            if (generation != token || !usable() || atlas == null || powerMode == MobilePetPowerMode.STILL) return@Runnable
            breathingColumn = (breathingColumn + 1) % MobilePetPresentation.breathingDurations.size
            invalidate()
            startBreathing()
        }.also { handler.postDelayed(it, delay) }
    }

    private fun stopBreathing() {
        step?.let { handler.removeCallbacks(it) }
        step = null
        breathingColumn = 0
    }

    private fun load() {
        if (atlas != null || loading || !usable()) return
        loading = true
        val token = ++generation
        val reference = WeakReference(this)
        val assets = context.applicationContext.assets
        val selected = source ?: return
        pendingDecode = decoder.submit {
            val bitmap = runCatching {
                check(selected.current()) { "mobile.pet.scope_changed" }
                selected.file?.let { file ->
                    require(file == file.canonicalFile && file.isFile && file.length() == selected.sizeBytes)
                    MobilePetPackage.webpDimensions(file)
                    FileInputStream(file).use { input ->
                        val measured = BoundedAttachmentCopy.copy(input, OutputStream.nullOutputStream(), selected.sizeBytes, selected.current)
                        require(measured.bytes == selected.sizeBytes && measured.sha256 == selected.sha256) { "mobile.pet.file_invalid" }
                    }
                }
                val input = selected.file?.let { FileInputStream(it) }
                    ?: assets.open("desktop-pet/xiaochen/default/spritesheet.webp")
                input.use {
                    BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply {
                        inSampleSize = 2
                        inPreferredConfig = Bitmap.Config.ARGB_8888
                    })
                }
            }.getOrNull()
            main.post {
                val view = reference.get()
                if (view == null || view.generation != token || !view.usable()) {
                    bitmap?.recycle()
                } else {
                    view.loading = false
                    view.pendingDecode = null
                    if (bitmap?.width == 768 && bitmap.height == 1144) view.atlas = bitmap
                    else bitmap?.recycle()
                    view.startBreathing()
                    view.invalidate()
                }
            }
        }
    }

    private fun release() {
        cancelDragUpdate()
        cancelTapGesture()
        generation++
        loading = false
        pendingDecode?.cancel(false)
        pendingDecode = null
        stopBreathing()
        clearReply()
        dragPointer = -1
        dragging = false
        atlas?.recycle()
        atlas = null
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        attached = true
        parentView = parent as? ViewGroup
        parentView?.addOnLayoutChangeListener(parentLayoutListener)
        clampToParent()
        load()
    }
    override fun onDetachedFromWindow() {
        attached = false
        parentView?.removeOnLayoutChangeListener(parentLayoutListener)
        parentView = null
        release()
        super.onDetachedFromWindow()
    }
    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (attached) { if (usable()) load() else release() }
    }
    override fun onWindowVisibilityChanged(visibility: Int) {
        super.onWindowVisibilityChanged(visibility)
        if (attached) { if (usable()) load() else release() }
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val bitmap = atlas ?: return
        val source = Rect(breathingColumn * 96, 0, (breathingColumn + 1) * 96, 104)
        canvas.save()
        canvas.clipRect(0, 0, width, height)
        if (!bubbleRect.isEmpty) {
            canvas.drawRoundRect(bubbleRect, dp(8).toFloat(), dp(8).toFloat(), bubblePaint)
            canvas.drawRoundRect(bubbleRect, dp(8).toFloat(), dp(8).toFloat(), borderPaint)
            bubbleImage?.takeIf { !bubbleImageRect.isEmpty }?.let { image ->
                val scale = minOf(bubbleImageRect.width() / image.intrinsicWidth.coerceAtLeast(1),
                    bubbleImageRect.height() / image.intrinsicHeight.coerceAtLeast(1))
                val w = image.intrinsicWidth.coerceAtLeast(1) * scale
                val h = image.intrinsicHeight.coerceAtLeast(1) * scale
                val left = bubbleImageRect.centerX() - w / 2f
                val top = bubbleImageRect.centerY() - h / 2f
                image.setBounds(left.roundToInt(), top.roundToInt(), (left + w).roundToInt(), (top + h).roundToInt())
                image.draw(canvas)
            }
            bubbleLayout?.let { layout ->
                if (bubbleText == null && bubbleImage != null) return@let
                canvas.save()
                canvas.translate(bubbleRect.left + bubblePadding,
                    if (bubbleImageRect.isEmpty) bubbleRect.top + bubblePadding else bubbleImageRect.bottom + dp(4))
                layout.draw(canvas)
                canvas.restore()
            }
        }
        canvas.drawBitmap(bitmap, source, spriteRect, paint)
        canvas.restore()
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        if (draggable) {
            availableWidth = windowViewport?.x?.toInt() ?: View.MeasureSpec.getSize(widthMeasureSpec).takeIf { it > 0 }
                ?: parentView?.width?.takeIf { it > 0 } ?: spriteSize
            availableHeight = windowViewport?.y?.toInt() ?: View.MeasureSpec.getSize(heightMeasureSpec).takeIf { it > 0 }
                ?: parentView?.height?.takeIf { it > 0 } ?: (spriteSize * 208f / 192f).roundToInt()
            updateGeometry()
            setMeasuredDimension(visualBounds.width().toInt(), visualBounds.height().toInt())
            return
        }
        val lineHeight = ceil(textPaint.fontSpacing).toInt().coerceAtLeast(1)
        val desiredWidth = if (hasReply) maxOf(spriteSize, dp(220)) else spriteSize
        val desiredHeight = (spriteSize * 208f / 192f).roundToInt() +
            if (hasReply) lineHeight * 3 + bubblePadding * 2 + dp(6) + mediaHeight() else 0
        setMeasuredDimension(resolveSize(desiredWidth, widthMeasureSpec), resolveSize(desiredHeight, heightMeasureSpec))
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        updateGeometry()
        if (draggable && windowViewport == null) { x = layoutOrigin.x; y = layoutOrigin.y }
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        super.onLayout(changed, left, top, right, bottom)
        if (draggable && windowViewport == null) { x = layoutOrigin.x; y = layoutOrigin.y }
    }

    private fun updateGeometry() {
        if (draggable) { updateAnchoredGeometry(); return }
        val spriteWidth = minOf(spriteSize, width).coerceAtLeast(0)
        val spriteHeight = minOf((spriteSize * 208f / 192f).roundToInt(), height).coerceAtLeast(0)
        spriteRect.set(MobilePetPresentation.destination(spriteWidth, spriteHeight))
        spriteRect.offset(if (draggable || hasReply) (width - spriteWidth).toFloat() else (width - spriteWidth) / 2f,
            if (draggable || hasReply) (height - spriteHeight).toFloat() else (height - spriteHeight) / 2f)
        bubbleLayout = null
        bubbleRect.setEmpty()
        bubbleImageRect.setEmpty()
        val text = bubbleText ?: bubbleMedia?.description ?: return
        val lineHeight = ceil(textPaint.fontSpacing).toInt().coerceAtLeast(1)
        val availableHeight = (spriteRect.top - dp(6) - bubblePadding * 2).toInt()
        val availableWidth = width - bubblePadding * 2
        if (availableHeight < lineHeight || availableWidth <= 0) return
        val imageHeight = mediaHeight().coerceAtMost((availableHeight - lineHeight).coerceAtLeast(0))
        bubbleLayout = StaticLayout.Builder.obtain(text, 0, text.length, textPaint, availableWidth)
            .setAlignment(Layout.Alignment.ALIGN_NORMAL).setIncludePad(false)
            .setMaxLines(((availableHeight - imageHeight) / lineHeight).coerceIn(1, 3))
            .setEllipsize(TextUtils.TruncateAt.END).build()
        val bubbleHeight = bubbleLayout!!.height + bubblePadding * 2 + imageHeight
        val bottom = spriteRect.top - dp(6)
        bubbleRect.set(0f, bottom - bubbleHeight, width.toFloat(), bottom)
        if (imageHeight > 0) bubbleImageRect.set(bubblePadding.toFloat(), bubbleRect.top + bubblePadding,
            width - bubblePadding.toFloat(), bubbleRect.top + bubblePadding + imageHeight - dp(4))
    }

    private fun updateAnchoredGeometry() {
        if (availableWidth <= 0 || availableHeight <= 0) return
        val spriteWidth = minOf(spriteSize, availableWidth)
        val spriteHeight = minOf((spriteSize * 208f / 192f).roundToInt(), availableHeight)
        // Clamp only the sprite anchor, never the larger reply envelope.
        val anchor = MobilePetPresentation.clampedPosition(availableWidth, availableHeight, spriteWidth, spriteHeight,
            placedX ?: (availableWidth - spriteWidth).toFloat(), placedY ?: (availableHeight - spriteHeight).toFloat(), dp(4))
        placedX = anchor.x; placedY = anchor.y
        visualBounds.set(anchor.x, anchor.y, anchor.x + spriteWidth, anchor.y + spriteHeight)
        spriteRect.set(MobilePetPresentation.destination(spriteWidth, spriteHeight))
        spriteRect.offset(anchor.x, anchor.y)
        bubbleLayout = null
        bubbleRect.setEmpty()
        bubbleImageRect.setEmpty()
        (bubbleText ?: bubbleMedia?.description)?.let { text ->
            val lineHeight = ceil(textPaint.fontSpacing).toInt().coerceAtLeast(1)
            val preferredWidth = if (bubbleMedia != null) dp(200) else
                minOf(dp(220), maxOf(dp(60), ceil(Layout.getDesiredWidth(text, textPaint)).toInt() + bubblePadding * 2))
            val space = MobilePetPresentation.bubbleSpace(availableWidth, availableHeight, visualBounds,
                preferredWidth, lineHeight * 3 + bubblePadding * 2 + mediaHeight(), lineHeight + bubblePadding * 2, dp(4), dp(6))
            if (space != null && space.bounds.width() > bubblePadding * 2) {
                val contentHeight = space.bounds.height().toInt() - bubblePadding * 2
                val imageHeight = mediaHeight().coerceAtMost((contentHeight - lineHeight).coerceAtLeast(0))
                val availableHeight = contentHeight - imageHeight
                var lines = (availableHeight / lineHeight).coerceIn(1, 3)
                while (lines > 0) {
                    val layout = StaticLayout.Builder.obtain(text, 0, text.length, textPaint,
                        space.bounds.width().toInt() - bubblePadding * 2)
                        .setAlignment(Layout.Alignment.ALIGN_NORMAL).setIncludePad(false)
                        .setMaxLines(lines).setEllipsize(TextUtils.TruncateAt.END).build()
                    if (layout.height <= availableHeight) { bubbleLayout = layout; break }
                    lines--
                }
                bubbleLayout?.let { layout ->
                    val bubbleHeight = layout.height + bubblePadding * 2 + imageHeight
                    val top = if (space.above) space.bounds.bottom - bubbleHeight else space.bounds.top
                    bubbleRect.set(space.bounds.left, top, space.bounds.right, top + bubbleHeight)
                    if (imageHeight > 0) bubbleImageRect.set(bubbleRect.left + bubblePadding, top + bubblePadding,
                        bubbleRect.right - bubblePadding, top + bubblePadding + imageHeight - dp(4))
                    visualBounds.union(bubbleRect)
                }
            }
        }
        val originX = floor(visualBounds.left)
        val originY = floor(visualBounds.top)
        visualBounds.set(originX, originY, ceil(visualBounds.right), ceil(visualBounds.bottom))
        layoutOrigin.set(originX, originY)
        spriteRect.offset(-originX, -originY)
        if (!bubbleRect.isEmpty) bubbleRect.offset(-originX, -originY)
        if (!bubbleImageRect.isEmpty) bubbleImageRect.offset(-originX, -originY)
    }

    private fun mediaHeight() = if (bubbleMedia == null) 0 else dp(132)

    private fun clampToParent() {
        if (!draggable) return
        val viewport = windowViewport
        val container = parentView
        availableWidth = viewport?.x?.toInt() ?: container?.width ?: return
        availableHeight = viewport?.y?.toInt() ?: container?.height ?: return
        if (availableWidth <= 0 || availableHeight <= 0) return
        val oldWidth = visualBounds.width().toInt()
        val oldHeight = visualBounds.height().toInt()
        updateGeometry()
        if (viewport == null) { x = layoutOrigin.x; y = layoutOrigin.y }
        if (visualBounds.width().toInt() != oldWidth || visualBounds.height().toInt() != oldHeight) requestLayout()
        invalidate()
        windowGeometryListener?.invoke()
    }

    private fun scheduleDragUpdate() {
        if (dragFrame != null) return
        val token = generation
        lateinit var frame: Runnable
        frame = Runnable {
            if (dragFrame !== frame) return@Runnable
            dragFrame = null
            if (generation == token && draggable && usable()) clampToParent()
        }
        dragFrame = frame
        postOnAnimation(frame)
    }

    private fun cancelDragUpdate() {
        dragFrame?.let { removeCallbacks(it) }
        dragFrame = null
    }

    private fun flushDragUpdate() {
        if (dragFrame == null) return
        cancelDragUpdate()
        if (draggable && usable()) clampToParent()
    }

    private fun cancelTapGesture() {
        holdTask?.let { removeCallbacks(it) }
        holdTask = null
        doubleTapPending = false
        val now = SystemClock.uptimeMillis()
        val cancel = MotionEvent.obtain(now, now, MotionEvent.ACTION_CANCEL, 0f, 0f, 0)
        try { tapDetector.onTouchEvent(cancel) } finally { cancel.recycle() }
    }

    private fun scheduleHold() {
        val action = holdAction ?: return
        holdTask?.let { removeCallbacks(it) }
        val task = Runnable {
            if (dragPointer != -1 && !dragging && usable()) {
                cancelTapGesture()
                dragPointer = -1
                action()
            } else holdTask = null
        }
        holdTask = task
        postDelayed(task, holdMillis)
    }

    private fun dispatchTapGesture(event: MotionEvent) {
        // Reply envelopes can rebase this view/window between taps; physical screen distance must stay stable.
        val absolute = MotionEvent.obtain(event)
        absolute.setLocation(event.rawX, event.rawY)
        try { tapDetector.onTouchEvent(absolute) } finally { absolute.recycle() }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (!draggable || !usable()) return super.onTouchEvent(event)
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                flushDragUpdate()
                dragPointer = event.getPointerId(0)
                downRawX = event.rawX; downRawY = event.rawY
                downX = placedX ?: x; downY = placedY ?: y; dragging = false
                doubleTapPending = false
                if (doubleTapAction != null) dispatchTapGesture(event)
                scheduleHold()
                return true
            }
            MotionEvent.ACTION_MOVE -> {
                if (dragPointer == -1 || event.getPointerId(0) != dragPointer) return true
                val dx = event.rawX - downRawX
                val dy = event.rawY - downRawY
                if (!dragging && dx * dx + dy * dy > touchSlop * touchSlop) {
                    dragging = true
                    cancelTapGesture()
                    parent?.requestDisallowInterceptTouchEvent(true)
                }
                if (dragging) {
                    placedX = downX + dx; placedY = downY + dy
                    scheduleDragUpdate()
                } else if (doubleTapAction != null) dispatchTapGesture(event)
                return true
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                flushDragUpdate()
                val dx = event.rawX - downRawX
                val dy = event.rawY - downRawY
                val click = event.actionMasked == MotionEvent.ACTION_UP && dragPointer != -1 && !dragging &&
                    event.pointerCount == 1 && event.getPointerId(0) == dragPointer &&
                    dx * dx + dy * dy <= touchSlop * touchSlop
                if (click) {
                    holdTask?.let { removeCallbacks(it) }
                    holdTask = null
                    if (doubleTapAction == null) performClick() else dispatchTapGesture(event)
                } else cancelTapGesture()
                dragPointer = -1; dragging = false
                parent?.requestDisallowInterceptTouchEvent(false)
                return true
            }
            MotionEvent.ACTION_POINTER_DOWN -> {
                flushDragUpdate()
                cancelTapGesture()
                dragPointer = -1; dragging = false
                parent?.requestDisallowInterceptTouchEvent(false)
                return true
            }
            MotionEvent.ACTION_POINTER_UP -> {
                cancelTapGesture()
                if (event.getPointerId(event.actionIndex) == dragPointer) {
                    flushDragUpdate()
                    dragPointer = -1; dragging = false
                    parent?.requestDisallowInterceptTouchEvent(false)
                }
                return true
            }
        }
        return true
    }

    override fun performClick(): Boolean {
        super.performClick()
        clearReply()
        return true
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + 0.5f).toInt()

    companion object {
        private val decoder = Executors.newSingleThreadExecutor { task ->
            Thread(task, "yichen-pet-decode").apply { isDaemon = true }
        }
        private val main = Handler(Looper.getMainLooper())
    }
}
